"""The `jobhunter on/off/status/setup` command (deploy/jobhunter).

It runs against a fake `systemctl` that only writes down what it was asked,
so these tests never start or stop the real services on this laptop.
"""

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "jobhunter"
ALL = ["job-hunter-web.service", "job-hunter-bot.service", "job-hunter-tick.timer"]
CHECK = "job-hunter-tick.service"

FAKE_SYSTEMCTL = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$2" in
  enable) shift 3; for u; do echo "$u" >> "$FAKE_ON"; done ;;
  disable|stop)
    [ "$2" = disable ] && shift 3 || shift 2
    for u; do grep -vx "$u" "$FAKE_ON" > "$FAKE_ON.t"; mv "$FAKE_ON.t" "$FAKE_ON"; done ;;
  is-active|is-enabled) grep -qx "$4" "$FAKE_ON"; exit $? ;;
esac
exit 0
"""

FAKE_NOTIFY = """#!/bin/sh
echo "$*" >> "$FAKE_NOTES"
"""


def setup_fakes(tmp_path, on=(), installed=True):
    home = tmp_path / "home"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name, text in (("systemctl", FAKE_SYSTEMCTL), ("notify-send", FAKE_NOTIFY)):
        (fake_bin / name).write_text(text)
        (fake_bin / name).chmod(0o755)
    units = home / ".config" / "systemd" / "user"
    units.mkdir(parents=True)
    if installed:
        for u in ALL + [CHECK]:
            (units / u).write_text("")
    (tmp_path / "on").write_text("".join(u + "\n" for u in on))
    env = {
        "HOME": str(home),
        "PATH": f"{fake_bin}:/usr/bin:/bin",
        "FAKE_LOG": str(tmp_path / "log"),
        "FAKE_ON": str(tmp_path / "on"),
        "FAKE_NOTES": str(tmp_path / "notes"),
    }
    return home, env


def run(env, *args):
    return subprocess.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True)


def calls(tmp_path):
    log = tmp_path / "log"
    return log.read_text().splitlines() if log.exists() else []


def test_off_stops_all_three_and_a_running_check(tmp_path):
    _, env = setup_fakes(tmp_path, on=ALL + [CHECK])
    r = run(env, "off")
    assert r.returncode == 0
    assert "Job Hunter is OFF." in r.stdout
    log = calls(tmp_path)
    disable = log.index("--user disable --now job-hunter-tick.timer job-hunter-bot.service "
                        "job-hunter-web.service")
    stop = log.index(f"--user stop {CHECK}")
    assert disable < stop  # the timer is off before the running check is stopped
    assert (tmp_path / "on").read_text() == ""


def test_on_starts_all_three(tmp_path):
    _, env = setup_fakes(tmp_path)
    r = run(env, "start")
    assert r.returncode == 0
    assert "Job Hunter is ON." in r.stdout
    assert "--user enable --now " + " ".join(ALL) in calls(tmp_path)


def test_on_refuses_when_services_are_not_installed(tmp_path):
    _, env = setup_fakes(tmp_path, installed=False)
    r = run(env, "on")
    assert r.returncode == 1
    assert "deploy/install.sh" in r.stdout
    assert not any("enable" in c for c in calls(tmp_path))


def test_status_says_partly_on(tmp_path):
    _, env = setup_fakes(tmp_path, on=["job-hunter-tick.timer"])
    r = run(env, "status")
    assert "partly on" in r.stdout
    assert "15-minute check: on" in r.stdout
    assert "Telegram bot: off" in r.stdout


def test_notify_only_when_asked(tmp_path):
    _, env = setup_fakes(tmp_path, on=ALL)
    run(env, "off")
    assert not (tmp_path / "notes").exists()
    run(env, "on", "--notify")
    assert "Job Hunter is ON." in (tmp_path / "notes").read_text()


def test_unknown_word_does_nothing(tmp_path):
    _, env = setup_fakes(tmp_path, on=ALL)
    r = run(env, "of")
    assert r.returncode == 2
    assert calls(tmp_path) == []


def test_setup_adds_command_and_two_buttons(tmp_path):
    home, env = setup_fakes(tmp_path)
    r = run(env, "setup")
    assert r.returncode == 0
    link = home / ".local" / "bin" / "jobhunter"
    assert link.is_symlink() and link.resolve() == SCRIPT.resolve()
    apps = home / ".local" / "share" / "applications"
    on = (apps / "job-hunter-on.desktop").read_text()
    off = (apps / "job-hunter-off.desktop").read_text()
    assert f'Exec="{SCRIPT.resolve()}" on --notify' in on
    assert f'Exec="{SCRIPT.resolve()}" off --notify' in off
    assert "Name=Job Hunter Off" in off
    assert calls(tmp_path) == []  # setup never starts or stops anything
    assert run(env, "setup").returncode == 0  # running it again is fine


def test_setup_leaves_someone_elses_file_alone(tmp_path):
    home, env = setup_fakes(tmp_path)
    other = home / ".local" / "bin" / "jobhunter"
    other.parent.mkdir(parents=True)
    other.write_text("not ours")
    r = run(env, "setup")
    assert r.returncode == 1
    assert other.read_text() == "not ours"
    assert not os.path.islink(other)
