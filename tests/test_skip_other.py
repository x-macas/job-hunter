"""Skipping a job with "Other": a box to write the reason in."""

import json
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from conftest import csrf_from

from jobhunter import collect, ranking, scoring, settings_store
from jobhunter.db import get_db, init_db
from test_fill_everything import browser_needed
from test_phase1 import raw, settings


def add_card(app):
    """One job on the Today page, id 1."""
    with app.app_context():
        db = get_db()
        s = settings()
        collect.save(db, [raw(1, company="Paylane", title="Backend Engineer")], s)
        collect.apply_rules(db, s, log=lambda m: None)
        db.execute("UPDATE jobs SET ai_score = 88, ai_json = ?", (json.dumps({"why": "fits"}),))
        db.commit()
        ranking.pick_today(db, s)


def skip(client, **form):
    token = csrf_from(client, "/")
    return client.post("/job/1/skip", data={"csrf": token, **form}, follow_redirects=True)


def saved_skips(app):
    with app.app_context():
        return [dict(r) for r in get_db().execute("SELECT reason, note FROM skips")]


def test_today_page_has_hidden_box_for_other(app, logged_in):
    add_card(app)
    html = logged_in.get("/").get_data(as_text=True)
    assert 'data-other="n-1"' in html
    assert '<input id="n-1" name="note" maxlength="200" placeholder="Write the reason" hidden>' in html


@browser_needed
def test_box_shows_only_for_other_in_a_real_browser(app, logged_in):
    """The real Today page with the real app.js and style.css, in a headless browser."""
    from playwright.sync_api import sync_playwright
    add_card(app)
    html = logged_in.get("/").get_data(as_text=True)
    static = Path(__file__).resolve().parent.parent / "jobhunter" / "static"
    files = {"/": (html, "text/html"),
             "/static/app.js": ((static / "app.js").read_text(), "text/javascript"),
             "/static/style.css": ((static / "style.css").read_text(), "text/css")}

    def serve(route):
        path = urlsplit(route.request.url).path
        body, kind = files.get(path, ("", "text/plain"))
        route.fulfill(status=200 if path in files else 404, body=body, content_type=kind)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.route("**/*", serve)
        page.goto("http://jobhunter.test/")
        assert page.is_hidden("#n-1")
        page.select_option("#r-1", "Other")
        assert page.is_visible("#n-1")
        assert page.evaluate("document.activeElement.id") == "n-1"
        assert page.evaluate("document.querySelector('form.skip').checkValidity()") is False  # empty box
        page.fill("#n-1", "Too far")
        assert page.evaluate("document.querySelector('form.skip').checkValidity()") is True
        page.select_option("#r-1", "Location")
        assert page.is_hidden("#n-1")
        assert page.evaluate("document.getElementById('n-1').required") is False
        browser.close()


def test_other_with_reason_is_saved(app, logged_in):
    add_card(app)
    page = skip(logged_in, reason="Other", note="  Needs   a car to reach the office  ").get_data(as_text=True)
    assert "Skipped Paylane." in page
    assert saved_skips(app) == [{"reason": "Other", "note": "Needs a car to reach the office"}]
    with app.app_context():
        log = get_db().execute("SELECT message FROM activity ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert log == "Skipped Backend Engineer at Paylane: Needs a car to reach the office."


def test_other_without_reason_is_refused(app, logged_in):
    add_card(app)
    page = skip(logged_in, reason="Other", note="   ").get_data(as_text=True)
    assert "Write why you" in page
    assert saved_skips(app) == []
    with app.app_context():
        assert get_db().execute("SELECT status FROM jobs WHERE id = 1").fetchone()[0] == "new"


def test_note_ignored_for_other_reasons_and_cut_to_200(app, logged_in):
    add_card(app)
    skip(logged_in, reason="Too senior", note="should not be kept")
    assert saved_skips(app) == [{"reason": "Too senior", "note": ""}]
    with app.app_context():
        db = get_db()
        db.execute("UPDATE jobs SET status = 'new' WHERE id = 1")
        db.commit()
    skip(logged_in, reason="Other", note="x" * 500)
    assert saved_skips(app)[1]["note"] == "x" * 200


def test_claude_and_stats_see_what_you_wrote(app, logged_in, monkeypatch):
    add_card(app)
    skip(logged_in, reason="Other", note="<b>Night shifts only</b>")
    monkeypatch.setattr(scoring, "resume_text", lambda: "")
    with app.app_context():
        db = get_db()
        block = scoring.candidate_block(db, settings_store.get_all(db))
    assert "- Backend Engineer at Paylane: <b>Night shifts only</b>" in block
    html = logged_in.get("/stats").get_data(as_text=True)
    assert "What you wrote for" in html and "&lt;b&gt;Night shifts only&lt;/b&gt;" in html


def test_old_database_gets_the_note_column(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE skips (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL, "
                 "reason TEXT NOT NULL, ts REAL NOT NULL)")
    conn.execute("INSERT INTO skips (job_id, reason, ts) VALUES (7, 'Location', 1.0)")
    conn.commit()
    conn.close()
    init_db(path)
    init_db(path)  # a second start changes nothing
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT job_id, reason, note FROM skips").fetchall() == [(7, "Location", "")]
    conn.close()
