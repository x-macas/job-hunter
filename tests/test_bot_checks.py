"""A site that shows the form filler a bot check is left alone: the filler never tries to get past one."""

import importlib.util
import json
import time
from pathlib import Path

import pytest

from jobhunter import formfill

browser_needed = pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None
    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
    reason="Playwright browser not installed")

SMARTRECRUITERS = ("We detected unusual activity from your device or network.\nReasons may include:\n"
                   "Rapid taps or clicks\nJavaScript disabled or not working\n"
                   "Automated (bot) activity on your network (IP 203.0.113.9)\nUse of developer or inspection tools\n"
                   "Need help? Submit feedback.\nID: 0000")


def page(text, title="Apply", boxes=0, size=None, **k):
    return {"title": title, "text": text, "size": len(text) if size is None else size, "boxes": boxes} | k


def test_pages_that_are_only_a_bot_check():
    assert formfill.bot_check(page(SMARTRECRUITERS)) == "We detected unusual activity from your device or network."
    said = formfill.bot_check(page("Reasons: Automated (bot) activity on your network (IP 203.0.113.9)"))
    assert "Automated (bot) activity" in said and "203.0" not in said          # never your IP address
    assert formfill.bot_check(page("example.com\nVerify you are human by completing the action below.\n"
                                   "example.com needs to review the security of your connection.",
                                   title="Just a moment..."))
    assert formfill.bot_check(page("Before we continue...\nPress & Hold to confirm you are a human (and not a bot)."))
    assert formfill.bot_check(page("Access Denied\nYou don't have permission to access \"http://x.test/\" on this "
                                   "server.\nReference #18.1"))
    assert formfill.bot_check(page("", title="Sorry, you have been blocked"))
    assert formfill.bot_check(page("", title="x.test", captcha=True)) == "a captcha page"


def test_real_pages_are_not_bot_checks():
    # a real form with a captcha box at the end has many boxes
    assert formfill.bot_check(page("First name\nEmail\nPhone\nI'm not a robot\nSubmit", boxes=6)) == ""
    # a long job post that happens to say these words
    assert formfill.bot_check(page("We detected unusual activity " + "x" * 9000, size=9000)) == ""
    # "access denied" alone (a closed job, a sign-in page) isn't a bot check
    assert formfill.bot_check(page("Access denied. Please sign in to see this job.")) == ""
    assert formfill.bot_check(page("Leave this empty if you're human")) == ""
    assert formfill.bot_check(None) == "" and formfill.bot_check({}) == ""


def _job(**k):
    return {"id": 5, "source": "sitemap", "url": "https://jobs.example.test/job/5", "apply_url": None} | k


def test_sites_that_showed_a_bot_check_are_left_alone():
    assert formfill.blocked_for(_job(), 30) is None
    formfill.note_bot_check(["apply.example.test", "job:5"], "apply.example.test", "We detected unusual activity.")
    assert formfill.BLOCKED_FILE.stat().st_mode & 0o777 == 0o600
    b = formfill.blocked_for(_job(), 30)                       # this job led there
    assert b["where"] == "apply.example.test" and b["until"] - b["at"] == 30 * 86400
    other = _job(id=6, url="https://apply.example.test/company/x/123")   # another job on that site
    assert formfill.blocked_for(other, 30)["where"] == "apply.example.test"
    assert formfill.blocked_for(_job(id=7, url="https://other.example.test/1"), 30) is None
    assert formfill.blocked_for(other, 0) is None               # 0 days: try that site again next time
    note = formfill.blocked_note(b)
    assert "bot check" in note and "We detected unusual activity." in note and "your own browser" in note
    # after the days in Settings, it's tried again
    data = json.loads(formfill.BLOCKED_FILE.read_text())
    for v in data.values():
        v["at"] = time.time() - 31 * 86400
    formfill.BLOCKED_FILE.write_text(json.dumps(data))
    assert formfill.blocked_for(other, 30) is None and formfill.blocked_for(other, 40) is not None


BLOCK_PAGE = """<!doctype html><html><head><title>Easy apply</title></head><body>
<h1>We detected unusual activity from your device or network.</h1>
<p>Reasons may include:</p><ul><li>Rapid taps or clicks</li><li>JavaScript disabled or not working</li>
<li>Automated (bot) activity on your network (IP 203.0.113.9)</li><li>Use of developer or inspection tools</li></ul>
<p>Need help? <label for="em">Email</label><input id="em"> Submit feedback.</p><p>ID: 0000</p>
<script>
setInterval(() => fetch('/report', {method: 'POST', body: JSON.stringify({
  em: document.getElementById('em').value,
  marks: document.querySelectorAll('[data-jh], [data-jh-seen], [data-jh-add]').length,
  panel: !!document.getElementById('jh-review')})}), 400);
</script></body></html>"""


@browser_needed
def test_the_filler_stops_at_a_bot_check(app, tmp_path, monkeypatch):
    from jobhunter import config, profile_store, tailor
    from jobhunter.db import connect
    from test_tailor import _job as saved_job
    from test_workday_form import PROFILE
    job_id = saved_job(app)                       # its link is on example.com
    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    for k, v in PROFILE.items():
        profile_store.put(conn, k, v)
    conn.commit()
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(tailor, "resume_for", lambda job_id: tmp_path / "no-resume.pdf")
    monkeypatch.setattr(formfill, "HEADLESS", True)
    monkeypatch.setattr(formfill, "WAIT_FOR_YOU", 4)
    monkeypatch.setattr(formfill, "LOOK_EVERY_MS", 300)
    monkeypatch.setattr(formfill, "STOP", [False])
    reports = []

    def route(r):
        if r.request.url.endswith("/report"):
            reports.append(json.loads(r.request.post_data or "{}"))
            r.fulfill(status=204, body="")
        elif r.request.resource_type == "document":
            r.fulfill(status=200, content_type="text/html", body=BLOCK_PAGE)
        else:
            r.fulfill(status=404, body="")
    monkeypatch.setattr(formfill, "ROUTE", route)

    msg = formfill.run(job_id)
    assert reports, "the page never reported"
    assert all(r["em"] == "" and r["marks"] == 0 and not r["panel"] for r in reports)   # nothing touched
    assert msg.startswith("example.com showed a bot check (\"We detected unusual activity from your device or "
                          "network.\"), so the filler stopped") and "your own browser" in msg
    assert conn.execute("SELECT text FROM job_notes WHERE job_id = ? AND kind = 'fill_log'",
                        (job_id,)).fetchone()[0] == msg
    assert "Form filler stopped: example.com showed a bot check" in \
        conn.execute("SELECT message FROM activity ORDER BY id DESC").fetchone()[0]
    seen = json.loads(formfill.BLOCKED_FILE.read_text())
    assert set(seen) == {"example.com", f"job:{job_id}"}
    # Fill again: it doesn't even open the window now
    reports.clear()
    again = formfill.run(job_id)
    assert again.startswith("On ") and "won't open this form again until" in again and reports == []
    conn.close()


def test_apply_page_when_the_site_showed_a_bot_check(logged_in, app, monkeypatch):
    from conftest import csrf_from
    from test_tailor import _job as saved_job
    job_id = saved_job(app)
    started = []
    monkeypatch.setattr(formfill, "status", lambda: {"ready": True, "why": ""})
    monkeypatch.setattr(formfill, "busy", lambda: False)
    monkeypatch.setattr(formfill, "start", lambda j: started.append(j))
    formfill.note_bot_check(["example.com"], "example.com", "We detected unusual activity.")
    html = logged_in.get(f"/job/{job_id}/apply").get_data(as_text=True)
    assert "won't open this form for now" in html and "example.com showed the form filler a bot check" in html
    assert "disabled>Fill the form for me" in html
    token = csrf_from(logged_in, f"/job/{job_id}/apply")
    r = logged_in.post(f"/job/{job_id}/fill", data={"csrf": token}, follow_redirects=True)
    assert started == [] and "doesn" in r.get_data(as_text=True)
    # with 0 days in Settings it opens again
    from jobhunter import settings_store
    from jobhunter.db import get_db
    with app.app_context():
        settings_store.put(get_db(), "form_bot_check_days", 0)
        get_db().commit()
    logged_in.post(f"/job/{job_id}/fill", data={"csrf": token})
    assert started == [job_id]
