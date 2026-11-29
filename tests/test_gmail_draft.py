"""Saving a Gmail draft: it goes to the Drafts folder with the resume, and nothing is sent."""
import email

import pytest

from jobhunter import gmail


class FakeBox:
    def __init__(self):
        self.appended = []

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"']

    def append(self, folder, flags, when, data):
        self.appended.append((folder, flags, data))
        return "OK", [b"APPEND completed"]

    def logout(self):
        pass


def test_draft_goes_to_drafts_with_resume_and_is_not_sent(monkeypatch, tmp_path):
    box = FakeBox()
    monkeypatch.setattr(gmail, "load", lambda: {"email": "me@gmail.com", "app_password": "x" * 16})
    monkeypatch.setattr(gmail, "_imap", lambda a, p: box)
    monkeypatch.setattr(gmail.smtplib, "SMTP_SSL", lambda *a, **k: pytest.fail("a draft must never be sent"))
    gmail.save_draft("", "Can't select my college", "Hi team,\n\nThanks.", ("Me_Resume.pdf", b"%PDF-1.4 x"))
    folder, flags, data = box.appended[0]
    assert folder == '"[Gmail]/Drafts"' and flags == "(\\Draft)"
    msg = email.message_from_bytes(data, policy=email.policy.default)
    assert msg["Subject"] == "Can't select my college" and msg["To"] is None     # you add the address
    files = [p.get_filename() for p in msg.iter_attachments()]
    assert files == ["Me_Resume.pdf"]


def test_draft_needs_gmail_connected(monkeypatch):
    monkeypatch.setattr(gmail, "load", lambda: {})
    with pytest.raises(gmail.GmailError, match="isn't connected"):
        gmail.save_draft("", "s", "b")


def test_reply_draft_sits_in_the_thread(monkeypatch):
    box = FakeBox()
    monkeypatch.setattr(gmail, "load", lambda: {"email": "me@gmail.com", "app_password": "x" * 16})
    monkeypatch.setattr(gmail, "_imap", lambda a, p: box)
    gmail.save_draft("help@example.com", "Re: SR 1 - help", "Thanks.", in_reply_to="<abc@example.com>")
    msg = email.message_from_bytes(box.appended[0][2], policy=email.policy.default)
    assert msg["In-Reply-To"] == "<abc@example.com>" and msg["References"] == "<abc@example.com>"
    assert msg["To"] == "help@example.com"
