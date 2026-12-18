from jobhunter import ai


def test_claude_is_found_in_local_bin_without_path(tmp_path, monkeypatch):
    """A service can start with a bare PATH. claude in ~/.local/bin must still be found."""
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "claude"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o700)
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(ai.shutil, "which", lambda name: None)
    monkeypatch.setattr(ai.Path, "home", classmethod(lambda cls: tmp_path))
    assert ai.claude_path() == str(fake)
    assert ai.available()


def test_no_claude_anywhere(tmp_path, monkeypatch):
    monkeypatch.setattr(ai.shutil, "which", lambda name: None)
    monkeypatch.setattr(ai.Path, "home", classmethod(lambda cls: tmp_path))
    assert ai.claude_path() is None
    assert not ai.available()
