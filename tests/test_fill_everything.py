"""'Fill everything': every kind of box gets read and filled, tick boxes too, and the open window keeps
working (fill again, sign-in kept across a restart). The last test runs the whole filler on a test page."""
import importlib.util
import json
import re
import threading
import time
from pathlib import Path

import pytest

from jobhunter import formfill
from test_workday_form import PROFILE

browser_needed = pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None
    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
    reason="Playwright browser not installed")

WIDGETS = """<!doctype html><html><head><title>Apply</title></head><body><main><h2>My Information</h2>
<form onsubmit="document.title='SUBMITTED'; return false;">
<div><label for="fn">First Name*</label><input id="fn" required></div>
<div><label for="pre">City</label><input id="pre" value="Bhopal"></div>
<my-field label="Current city"></my-field>
<div role="radiogroup" aria-label="Preferred work mode">
  <div role="radio" aria-checked="false" tabindex="0">Office</div>
  <div role="radio" aria-checked="false" tabindex="0">Remote</div></div>
<div><span id="t18">I am at least 18</span>
  <div role="checkbox" aria-checked="false" aria-labelledby="t18" tabindex="0" style="width:16px;height:16px;border:1px solid"></div></div>
<div><span id="nw">Notice</span><div id="cb" role="combobox" aria-labelledby="nw" aria-haspopup="listbox" tabindex="0">Select an option</div></div>
<div><label id="cl">Cover letter</label><div id="rich" contenteditable="true" aria-labelledby="cl" style="min-height:40px"></div></div>
<div><label><input type="checkbox" id="ck"> Accept performance cookies</label></div>
<div><label for="sw">Dark mode</label><input type="checkbox" role="switch" id="sw"></div>
<button type="submit">Submit</button>
</form></main>
<script>
customElements.define('my-field', class extends HTMLElement {
  constructor() { super(); const r = this.attachShadow({mode: 'open'});
    r.innerHTML = '<label for="in">' + this.getAttribute('label') + '</label><input id="in">'; }
});
document.querySelectorAll('[role=radio]').forEach(r => r.addEventListener('click', () => {
  r.parentElement.querySelectorAll('[role=radio]').forEach(x => x.setAttribute('aria-checked', 'false'));
  r.setAttribute('aria-checked', 'true'); }));
document.querySelectorAll('[role=checkbox]').forEach(c => c.addEventListener('click', () =>
  c.setAttribute('aria-checked', c.getAttribute('aria-checked') === 'true' ? 'false' : 'true')));
document.getElementById('cb').addEventListener('click', e => {
  const ul = document.createElement('ul'); ul.setAttribute('role', 'listbox');
  ['Immediate', '30 days'].forEach(o => { const li = document.createElement('li'); li.setAttribute('role', 'option');
    li.textContent = o; li.addEventListener('click', () => { e.target.textContent = o; ul.remove(); }); ul.appendChild(li); });
  document.body.appendChild(ul); });
</script></body></html>"""


@browser_needed
def test_reads_and_fills_every_kind_of_box(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "w.html"
    f.write_text(WIDGETS)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        by = {x["label"]: x for x in fields}
        assert "Dark mode" not in by                                       # switches are never read
        assert by["First Name*"]["filled"] is False and by["City"]["filled"] is True
        assert by["Current city"]["kind"] == "text"                        # inside a web component
        assert by["Preferred work mode"]["kind"] == "radio" and by["Preferred work mode"]["options"] == ["Office", "Remote"]
        assert by["I am at least 18"]["kind"] == "checkbox" and not by["I am at least 18"]["filled"]
        assert by["Notice"]["kind"] == "listbutton" and not by["Notice"]["filled"]
        assert by["Cover letter"]["kind"] == "rich"
        assert all(x["step"].startswith("Apply | My Information") for x in fields)
        # a second normal read finds nothing new; a full read finds the same boxes with the same marks
        assert page.evaluate(formfill.READ_FIELDS_JS, "jh2x") == []
        again = page.evaluate(formfill.READ_FIELDS_JS, {"prefix": "jh3x", "all": True})
        assert sorted(x["id"] for x in again) == sorted(x["id"] for x in fields)

        actions = [{"id": by["Preferred work mode"]["id"], "kind": "radio", "value": "Remote", "label": "m", "from": "t"},
                   {"id": by["I am at least 18"]["id"], "kind": "checkbox", "value": "check", "label": "a", "from": "t"},
                   {"id": by["Notice"]["id"], "kind": "listbutton", "value": "Immediate", "alts": ["Immediate"],
                    "label": "n", "from": "t"},
                   {"id": by["Cover letter"]["id"], "kind": "rich", "value": "My note.", "label": "c", "from": "t"},
                   {"id": by["Current city"]["id"], "kind": "text", "value": "Bhopal", "label": "cc", "from": "t"}]
        n, missed = formfill.apply_actions(page.main_frame, fields, actions)
        assert missed == [] and n == 5
        assert page.get_attribute("[role=radio]:nth-child(2)", "aria-checked") == "true"
        assert page.get_attribute("[role=checkbox]", "aria-checked") == "true"
        assert page.inner_text("#cb") == "Immediate" and page.inner_text("#rich") == "My note."
        assert page.evaluate("() => document.querySelector('my-field').shadowRoot.querySelector('input').value") == "Bhopal"
        # filled now: a full read says so, and the empty-box check agrees
        now = {x["label"]: x for x in page.evaluate(formfill.READ_FIELDS_JS, {"prefix": "jh4x", "all": True})}
        assert all(now[k]["filled"] for k in ("Preferred work mode", "I am at least 18", "Notice", "Cover letter"))
        assert formfill._still_empty(page.main_frame, by["Notice"]) is None
        # looking without marking leaves a new box unmarked
        page.evaluate("() => document.querySelector('form').insertAdjacentHTML('beforeend', '<label for=nb>New</label><input id=nb>')")
        peek = page.evaluate(formfill.READ_FIELDS_JS, {"prefix": "jh5x", "all": True, "mark": False})
        assert "New" not in [x["label"] for x in peek] and page.get_attribute("#nb", "data-jh") is None
        assert page.title() != "SUBMITTED"
        browser.close()


def test_consent_cookie_and_tick_boxes():
    fields = [{"id": "a", "kind": "checkbox", "label": "I agree to the privacy policy"},
              {"id": "b", "kind": "checkbox", "label": "Accept performance cookies"},
              {"id": "c", "kind": "checkbox", "label": "I am at least 18 years old"},
              {"id": "d", "kind": "checkbox", "label": "I agree to the terms", "filled": True}]
    ask = []
    actions, _, left = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, False, ask=ask, tick_consent=True)
    assert [(a["id"], a["from"]) for a in actions] == [("a", "consent")]
    assert left == [] and [f["id"] for f in ask] == ["c"]          # Claude decides "18 years old"; cookies never
    actions, _, left = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, False)
    assert actions == [] and left == ["I agree to the privacy policy"]   # Settings off: left for you


def test_no_second_resume_and_filled_boxes_left_alone(tmp_path):
    resume = tmp_path / "r.pdf"
    resume.write_bytes(b"%PDF")
    box = [{"id": "r", "kind": "file", "label": "Resume/CV Upload a file"}]
    assert formfill.plan(box, PROFILE, [], "", "A", "B", 0.6, True, resume)[0]
    assert formfill.plan(box, PROFILE, [], "", "A", "B", 0.6, True, resume, resume_shown=True)[0] == []
    fields = [{"id": "g", "kind": "text", "label": "Local Given Name(s)", "filled": True, "value": "Ravi Kumar"},
              {"id": "q", "kind": "radio", "label": "Have you worked here before?", "options": ["Yes", "No"], "filled": True},
              {"id": "x", "kind": "text", "label": "Favourite food", "filled": True, "value": "Dosa"},
              {"id": "p", "kind": "text", "label": "Phone Number*", "filled": True, "value": "+91 98765 43210"},
              {"id": "ok", "kind": "text", "label": "Mobile", "filled": True, "value": "98765 43210"},
              # the site's resume reader split the name its own way: your Profile wins
              {"id": "n", "kind": "text", "label": "Given Name(s)*", "filled": True, "value": "Ravi"},
              {"id": "c", "kind": "listbutton", "label": "Country*", "current": "India", "filled": True},
              {"id": "s", "kind": "listbutton", "label": "State*", "current": "Maharashtra", "filled": True},
              {"id": "h", "kind": "listbutton", "label": "How Did You Hear About Us?*", "current": "LinkedIn", "filled": True}]
    ask = []
    actions, unanswered, _ = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, False, ask=ask)
    got = {a["id"]: a for a in actions}
    assert sorted(got) == ["n", "p", "s"]               # what's already right, or not yours to change, stays
    assert got["n"]["value"] == "Ravi Kumar" and got["n"]["replace"]
    assert not got["p"]["replace"] and got["s"]["value"] == "Madhya Pradesh"   # the phone: only the +91 goes
    assert unanswered == [] and ask == []


def test_claude_gets_the_block_a_box_is_in():
    fields = [{"id": "l", "kind": "text", "label": "Location", "section": "Work Experience 2"},
              {"id": "o", "kind": "text", "label": "Company", "section": ""},
              {"id": "s", "kind": "text", "label": "Start date", "section": ""}]
    ask = []
    formfill.plan(fields, PROFILE | {"job1_location": ""}, [], "", "A", "B", 0.6, False, ask=ask)
    assert [(f["id"], f["section"]) for f in ask] == [("l", "Work Experience 2")]   # job 2 has no location


def test_languages_and_websites_blocks():
    fields = [{"id": "lang", "kind": "combobox", "label": "Language*", "section": "Languages 1", "prompt": True},
              {"id": "flu", "kind": "checkbox", "label": "I am fluent in this language.", "section": "Languages 1"},
              {"id": "rd", "kind": "listbutton", "label": "Reading*", "section": "Languages 1", "current": "Select One"},
              {"id": "l2", "kind": "combobox", "label": "Language*", "section": "Languages 2"},
              {"id": "w1", "kind": "text", "label": "URL*", "section": "Websites 1"},
              {"id": "w2", "kind": "text", "label": "URL*", "section": "Websites 2"},
              {"id": "w3", "kind": "text", "label": "URL*", "section": "Websites 3"}]
    prof = PROFILE | {"github_url": "https://github.com/ravi", "portfolio_url": "https://ravi.dev"}
    saved = [{"id": 1, "question": "Language", "answer": "English"}]
    actions, unanswered, _ = formfill.plan(fields, prof, saved, "", "A", "B", 0.6, False)
    got = {a["id"]: a for a in actions}
    assert got["lang"]["value"] == "English" and got["flu"]["value"] == "check"
    assert got["rd"]["alts"][0] == "Fluent" and "Native" not in got["rd"]["alts"]   # never claims native English
    assert got["w1"]["value"] == "https://github.com/ravi" and got["w2"]["value"] == "https://ravi.dev"
    assert "l2" not in got and "w3" not in got and unanswered == []


ADD_PAGE = """<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
<h3>Languages</h3><div id="langs"></div><button type="button" id="al">Add</button>
<h3>Websites</h3><div id="webs"></div><button type="button" id="aw" aria-label="Add Websites">Add</button>
<h3>Other things</h3><button type="button" id="ao">Add</button>
<button type="submit">Submit</button></form>
<script>
let nl = 0, nw = 0, no = 0;
document.getElementById('al').onclick = () => document.getElementById('langs').insertAdjacentHTML('beforeend', `<h4>Languages ${++nl}</h4>`);
document.getElementById('aw').onclick = () => document.getElementById('webs').insertAdjacentHTML('beforeend', `<h4>Websites ${++nw}</h4>`);
document.getElementById('ao').onclick = () => { no++; document.title = 'OTHER ' + no; };
</script></body></html>"""


@browser_needed
def test_add_buttons_for_languages_and_websites(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "add.html"
    f.write_text(ADD_PAGE)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        clicks = {}
        for _ in range(5):                                  # one press per kind per look
            formfill.add_blocks(page.main_frame, {"job": 0, "edu": 0, "lang": 1, "web": 2}, clicks)
        assert page.inner_text("#langs") == "Languages 1"
        assert page.inner_text("#webs").split("\n") == ["Websites 1", "Websites 2"]
        assert not page.title().startswith(("OTHER", "SUBMITTED"))     # nothing else was pressed
        browser.close()


def test_window_bookkeeping(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(formfill, "PID_FILE", tmp_path / "pid")
    formfill.PID_FILE.write_text(json.dumps({"pid": os.getpid(), "job": 5, "started": 1}))
    assert formfill.running_info() is None                  # this test isn't our form filler
    formfill.ask_again(5)
    assert formfill.AGAIN_FILE.stat().st_mode & 0o777 == 0o600
    assert formfill._take_again(5) and not formfill._take_again(5)   # used once
    formfill.ask_again(7)
    assert not formfill._take_again(5) and not formfill.AGAIN_FILE.exists()
    assert formfill.code_changed_since(0) and not formfill.code_changed_since(time.time() + 60)


class FakeContext:
    def __init__(self, cookies):
        self._cookies, self.added = cookies, []

    def cookies(self):
        return self._cookies

    def add_cookies(self, cookies):
        self.added.extend(cookies)


def test_sign_in_kept_only_across_a_restart():
    ctx = FakeContext([{"name": "sid", "value": "1", "domain": "x.test", "path": "/", "expires": -1},
                       {"name": "keep", "value": "2", "domain": "x.test", "path": "/", "expires": 9999999999}])
    formfill._save_session(ctx)
    assert formfill.SESSION_FILE.stat().st_mode & 0o777 == 0o600
    nxt = FakeContext([])
    formfill._restore_session(nxt)
    assert [c["name"] for c in nxt.added] == ["sid"]           # only the session cookie (the rest stays in the profile)
    assert not formfill.SESSION_FILE.exists()                   # used once, then gone
    formfill.SESSION_FILE.write_text(json.dumps({"saved": time.time() - 4 * 3600, "cookies": ctx._cookies}))
    old = FakeContext([])
    formfill._restore_session(old)
    assert old.added == [] and not formfill.SESSION_FILE.exists()   # too old: not used


# ---------- the whole filler, start to end ----------

FORM = """<!doctype html><html><head><title>Apply</title></head><body><main><h2>Application</h2>
<form onsubmit="document.title='SUBMITTED'; return false;">
<div><label for="fn">First Name*</label><input id="fn" required></div>
<div><label for="a1">Address Line 1*</label><input id="a1" required></div>
<div><label for="why">Why do you want to work here?</label><textarea id="why"></textarea></div>
<div><label><input type="checkbox" id="agree"> I agree to the privacy policy</label></div>
<div><label><input type="checkbox" id="ck"> Accept performance cookies</label></div>
<div><label><input type="checkbox" id="adult"> I am at least 18 years old</label></div>
<div role="radiogroup" aria-label="Preferred work mode">
  <div role="radio" aria-checked="false" tabindex="0">Office</div>
  <div role="radio" aria-checked="false" tabindex="0">Remote</div></div>
<my-field label="Current city"></my-field>
<div><label for="hp">Leave this empty if you're human</label><input id="hp"></div>
<div id="later"></div>
<button type="submit">Submit</button>
</form></main>
<script>
document.cookie = 'sid=abc; path=/';
customElements.define('my-field', class extends HTMLElement {
  constructor() { super(); const r = this.attachShadow({mode: 'open'});
    r.innerHTML = '<label for="in">' + this.getAttribute('label') + '</label><input id="in">'; }
});
document.querySelectorAll('[role=radio]').forEach(r => r.addEventListener('click', () => {
  r.parentElement.querySelectorAll('[role=radio]').forEach(x => x.setAttribute('aria-checked', 'false'));
  r.setAttribute('aria-checked', 'true'); report(); }));
// a box that shows up later, like the next part of a form
setTimeout(() => document.getElementById('later').innerHTML = '<label for="np">Notice period</label><input id="np">', 1500);
const report = () => {
  const v = id => (document.getElementById(id) || {}).value || '';
  fetch('/report', {method: 'POST', body: JSON.stringify({
    fn: v('fn'), a1: v('a1'), why: v('why'), hp: v('hp'), np: v('np'),
    agree: document.getElementById('agree').checked, ck: document.getElementById('ck').checked,
    adult: document.getElementById('adult').checked,
    mode: [...document.querySelectorAll('[role=radio]')].filter(r => r.getAttribute('aria-checked') === 'true').map(r => r.textContent)[0] || '',
    city: document.querySelector('my-field').shadowRoot.querySelector('input').value,
    panel: (document.getElementById('jh-review') || {}).textContent || ''})});
};
document.addEventListener('input', report, true);
document.addEventListener('change', report, true);
setTimeout(() => setInterval(report, 700), 3000);      // later on, also the corner note
</script></body></html>"""


@browser_needed
def test_the_whole_filler(app, tmp_path, monkeypatch):
    from jobhunter import ai, answers, config, profile_store, tailor
    from jobhunter.db import connect
    from test_tailor import _job
    job_id = _job(app)
    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    for k, v in (PROFILE | {"address_line1": "", "notice_period": "Immediate", "city": "Bhopal"}).items():
        profile_store.put(conn, k, v)
    conn.commit()
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(tailor, "resume_for", lambda job_id: tmp_path / "no-resume.pdf")
    monkeypatch.setattr(formfill, "HEADLESS", True)
    monkeypatch.setattr(formfill, "WAIT_FOR_YOU", 14)
    monkeypatch.setattr(formfill, "LOOK_EVERY_MS", 300)
    monkeypatch.setattr(formfill, "SETTLE_WAIT", 2)
    monkeypatch.setattr(formfill, "STOP", [False])
    reports, asked = [], []

    def route(r):
        if r.request.url.endswith("/report"):
            reports.append(json.loads(r.request.post_data or "{}"))
            r.fulfill(status=204, body="")
        elif r.request.resource_type == "document":
            r.fulfill(status=200, content_type="text/html", body=FORM)
        else:
            r.fulfill(status=404, body="")
    monkeypatch.setattr(formfill, "ROUTE", route)

    def fake_claude(system, prompt, schema, model="sonnet", timeout=0):
        boxes = json.loads(re.search(r"<form_boxes>\nPage: [^\n]*\n(.*)\n</form_boxes>", prompt, re.S).group(1))
        asked.extend(b["question"] for b in boxes)
        said = {"Why do you want to work here?": "I like the work you do.", "I am at least 18 years old": "Yes",
                "Preferred work mode": "Remote"}
        return {"answers": [{"id": b["id"], "value": said.get(b["question"], "")} for b in boxes]}
    monkeypatch.setattr(ai, "ask_json", fake_claude)

    def later():      # you add your address on the Profile page, then press Fill again
        c = connect(db_path)
        profile_store.put(c, "address_line1", "12 Lake Road")
        c.commit()
        c.close()
        formfill.ask_again(job_id)
    threading.Timer(5, later).start()
    threading.Timer(10, lambda: formfill.STOP.__setitem__(0, True)).start()   # the website closes the window

    msg = formfill.run(job_id)
    last = reports[-1]
    assert last["fn"] == "Ravi Kumar" and last["city"] == "Bhopal" and last["np"] == "Immediate"
    assert last["agree"] is True and last["ck"] is False                    # consent ticked, cookies never
    assert last["why"] == "I like the work you do." and last["adult"] is True and last["mode"] == "Remote"
    assert last["a1"] == "12 Lake Road"                                     # filled after Fill again
    assert last["hp"] == ""                                                 # the robot trap stays empty
    assert asked.count("Why do you want to work here?") == 1               # each question asked once
    assert asked.count("Address Line 1*") == 1       # after Fill again your Profile had it: not asked again
    assert "Claude filled 3" in msg and "Ticked for you" in msg
    unanswered = conn.execute("SELECT text FROM job_notes WHERE job_id = ? AND kind = 'unanswered'",
                              (job_id,)).fetchone()[0]
    assert "Address Line 1*" not in unanswered                               # it got filled in the end
    saved = json.loads(formfill.SESSION_FILE.read_text())                   # sign-in kept for the next window
    assert [c["name"] for c in saved["cookies"]] == ["sid"]
    layout = json.loads((formfill.PAGES_DIR / f"job-{job_id}.json").read_text())
    assert {"label": "First Name*", "outcome": "profile"}.items() <= next(x for x in layout if x["label"] == "First Name*").items()
    assert not any("12 Lake Road" in json.dumps(x) for x in layout)          # the layout never holds your answers
    assert "Nothing was submitted" in last["panel"] and "Filled" in last["panel"]
    went = {(r["label"], r["from"]): r["value"] for r in formfill.filled_values(job_id)}
    assert went[("First Name*", "profile")] == "Ravi Kumar"
    assert went[("Why do you want to work here?", "Claude")] == "I like the work you do."
    assert went[("I agree to the privacy policy", "consent")] == "ticked"
    conn.close()


PAUSE_FORM = """<!doctype html><html><head><title>Apply</title></head><body><main><h2>Application</h2>
<form onsubmit="return false;">
<div><label for="fn">First Name*</label><input id="fn"></div>
<div><label for="em">Email*</label><input id="em" type="email"></div>
<div id="more"></div>
</form></main>
<script>
const val = id => (document.getElementById(id) || {}).value;
const report = stage => fetch('/report', {method: 'POST', body: JSON.stringify({stage, fn: val('fn'),
  city: val('city'), phone: val('ph'), button: (document.getElementById('jh-pause') || {}).textContent})});
const wait = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  while (!(document.getElementById('jh-pause') && val('fn'))) await wait(100);
  document.getElementById('jh-pause').click();                     // you press Pause
  await wait(1000);
  document.getElementById('more').innerHTML = '<div><label for="city">City</label><input id="city"></div>' +
    '<div><label for="ph">Phone Number</label><input id="ph"></div>';  // the next part of the form shows up
  await wait(1000);
  const city = document.getElementById('city');                    // you type your own city
  city.value = 'Pune';
  city.dispatchEvent(new Event('input', {bubbles: true}));
  await wait(1000);
  report('paused');
  document.getElementById('jh-pause').click();                     // you press Resume
  await wait(2500);
  report('resumed');
})();
</script></body></html>"""


@browser_needed
def test_pause_and_fill_it_yourself(app, tmp_path, monkeypatch):
    """You press Pause: the filler touches nothing, even new boxes. You fill some yourself and press Resume:
    it fills only what's still empty, and what you typed stays (your city isn't changed to the Profile's)."""
    from jobhunter import ai, config, profile_store, tailor
    from jobhunter.db import connect
    from test_tailor import _job
    job_id = _job(app)
    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    for k, v in PROFILE.items():
        profile_store.put(conn, k, v)
    conn.commit()
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(tailor, "resume_for", lambda job_id: tmp_path / "no-resume.pdf")
    monkeypatch.setattr(formfill, "HEADLESS", True)
    monkeypatch.setattr(formfill, "WAIT_FOR_YOU", 30)
    monkeypatch.setattr(formfill, "LOOK_EVERY_MS", 300)
    monkeypatch.setattr(formfill, "SETTLE_WAIT", 2)
    monkeypatch.setattr(formfill, "STOP", [False])
    monkeypatch.setattr(ai, "ask_json", lambda *a, **k: {"answers": []})
    reports = {}

    def route(r):
        if r.request.url.endswith("/report"):
            got = json.loads(r.request.post_data or "{}")
            reports[got["stage"]] = got
            r.fulfill(status=204, body="")
        elif r.request.resource_type == "document":
            r.fulfill(status=200, content_type="text/html", body=PAUSE_FORM)
        else:
            r.fulfill(status=404, body="")
    monkeypatch.setattr(formfill, "ROUTE", route)
    threading.Timer(9, lambda: formfill.STOP.__setitem__(0, True)).start()

    formfill.run(job_id)
    paused, resumed = reports["paused"], reports["resumed"]
    assert paused["fn"] == "Ravi Kumar"                       # filled before you pressed Pause
    assert paused["button"].startswith("Paused")
    assert paused["phone"] == ""                              # paused: the new box was left alone
    assert resumed["phone"] == "9876543210"                   # after Resume: filled
    assert resumed["city"] == "Pune"                          # what you typed stays
    assert resumed["button"] == "Pause the filler"
    conn.close()


@browser_needed
def test_pause_in_the_middle_of_a_fill(tmp_path):
    """Pause pressed while boxes are being filled: the rest wait, and count as neither filled nor missed."""
    from playwright.sync_api import sync_playwright
    f = tmp_path / "p.html"
    f.write_text('<!doctype html><html><body><form><label for="a">First Name</label><input id="a">'
                 '<label for="b">Last Name</label><input id="b"><label for="c">Email</label><input id="c">'
                 '</form></body></html>')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        actions = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, False)[0]
        assert len(actions) == 3
        asked = []
        done, missed = formfill.apply_actions(page, fields, actions, stop=lambda: asked.append(1) or len(asked) > 1)
        assert (done, missed) == (1, [])
        assert [a.get("skipped", False) for a in actions] == [False, True, True]
        assert page.eval_on_selector_all("input", "els => els.map(e => e.value)") == ["Ravi Kumar", "", ""]
        # The button: a click is only written down; the filler takes it once, then shows its own state
        assert page.evaluate(formfill.PAUSE_JS, {"paused": False, "take": True}) is None
        page.click("#jh-pause")
        assert page.evaluate(formfill.WANT_JS) == "pause"
        assert page.evaluate(formfill.PAUSE_JS, {"paused": False, "take": True}) == "pause"
        assert page.evaluate(formfill.WANT_JS) is None
        page.evaluate(formfill.PAUSE_JS, {"paused": True, "take": False})
        assert page.inner_text("#jh-pause").startswith("Paused")
        browser.close()


HIDDEN = """<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
<fieldset><legend>Do you need a visa?</legend>
 <input type="radio" name="v" id="v1" value="y" style="display:none"><label for="v1" class="pill">Yes</label>
 <input type="radio" name="v" id="v2" value="n" style="display:none"><label for="v2" class="pill">No</label></fieldset>
<input type="checkbox" id="t" style="display:none"><label for="t">I can work night shifts</label>
<button type="submit">Submit</button></form></body></html>"""


@browser_needed
def test_radio_buttons_hidden_behind_styled_labels(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "h.html"
    f.write_text(HIDDEN)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        by = {x["label"]: x for x in page.evaluate(formfill.READ_FIELDS_JS, "jh1x")}
        assert by["Do you need a visa?"]["options"] == ["Yes", "No"]
        assert by["I can work night shifts"]["kind"] == "checkbox"
        n, missed = formfill.apply_actions(page.main_frame, list(by.values()), [
            {"id": by["Do you need a visa?"]["id"], "kind": "radio", "value": "No", "label": "v", "from": "t"},
            {"id": by["I can work night shifts"]["id"], "kind": "checkbox", "value": "check", "label": "t", "from": "t"}])
        assert missed == [] and page.is_checked("#v2") and page.is_checked("#t")
        assert page.title() != "SUBMITTED"
        browser.close()


def test_apply_page_warns_about_missing_profile_details(logged_in, app):
    from test_tailor import _job
    job_id = _job(app)
    html = logged_in.get(f"/job/{job_id}/apply").get_data(as_text=True)
    assert "your Profile doesn&#39;t have them yet" in html or "your Profile doesn't have them yet" in html
    assert "Address line 1" in html and "PIN code" in html


def test_fill_again_keeps_the_open_window(logged_in, app, monkeypatch):
    from conftest import csrf_from
    from test_tailor import _job
    job_id = _job(app)
    started = []
    monkeypatch.setattr(formfill, "status", lambda: {"ready": True, "why": ""})
    monkeypatch.setattr(formfill, "busy", lambda: True)
    monkeypatch.setattr(formfill, "start", lambda j: started.append(j))
    monkeypatch.setattr(formfill, "stop_running", lambda wait_s=8.0: True)
    # the open window is this job's, and its code is current: it's asked to fill again, not closed
    monkeypatch.setattr(formfill, "running_info", lambda: {"pid": 1, "job": job_id, "started": time.time() + 60})
    token = csrf_from(logged_in, f"/job/{job_id}/apply")
    r = logged_in.post(f"/job/{job_id}/fill", data={"csrf": token}, follow_redirects=True)
    assert "fills every box that" in r.get_data(as_text=True) and started == []
    assert formfill._take_again(job_id)
    # the filler was updated since that window opened: it restarts (and keeps your sign-in)
    monkeypatch.setattr(formfill, "running_info", lambda: {"pid": 1, "job": job_id, "started": 0})
    r = logged_in.post(f"/job/{job_id}/fill", data={"csrf": token}, follow_redirects=True)
    assert started == [job_id] and "sign-in to the job site is kept" in r.get_data(as_text=True)


def test_blocks_the_site_filled_are_matched_to_your_jobs():
    """Workday's resume reader made the blocks in its own order: details never cross from one job to another."""
    prof = PROFILE | {"job3_title": "Intern", "job3_company": "Gamma", "job3_location": "Noida", "job3_from": "12/2024",
                      "job3_to": "02/2025"}
    block = lambda n, **have: [
        {"id": f"t{n}", "kind": "text", "label": "Job Title*", "section": f"Work Experience {n}",
         "filled": "title" in have, "value": have.get("title", "")},
        {"id": f"c{n}", "kind": "text", "label": "Company*", "section": f"Work Experience {n}",
         "filled": "company" in have, "value": have.get("company", "")},
        {"id": f"l{n}", "kind": "text", "label": "Location", "section": f"Work Experience {n}"}]
    fields = (block(1, title="Software Engineer", company="Beta Labs Pvt Ltd")   # your job 2, first on the page
              + block(2, title="Founder", company="My Side Thing")                 # not one of your jobs
              + block(3))                                                          # an empty block you added
    actions, _, _ = formfill.plan(fields, prof, [], "", "A", "B", 0.6, False)
    got = {a["id"]: a["value"] for a in actions}
    assert "l1" not in got                    # job 2 has no location in the Profile: nothing from another job
    assert not any(k.endswith("2") for k in got)                    # the block that isn't yours: left alone
    assert got["t3"] == "Data Trainer" and got["c3"] == "Acme AI" and got["l3"] == "Remote"   # job 1
    # the same page read box by box (a later look sees only the new block): the map still holds
    later, _, _ = formfill.plan(block(3), prof, [], "", "A", "B", 0.6, False, context=fields)
    assert {a["id"]: a["value"] for a in later}["c3"] == "Acme AI"


def test_education_block_that_is_not_your_college():
    edu = lambda n, school="": [
        {"id": f"s{n}", "kind": "combobox", "label": "School or University*", "section": f"Education {n}",
         "prompt": True, "filled": bool(school), "current": school},
        {"id": f"g{n}", "kind": "text", "label": "Overall Result (GPA)", "section": f"Education {n}"}]
    actions, _, _ = formfill.plan(edu(1, "Delhi Public School") + edu(2), PROFILE, [], "", "A", "B", 0.6, False)
    got = {a["id"]: a["value"] for a in actions}
    assert "g1" not in got and got["g2"] == "7.1"        # your GPA goes to your college's block only


def test_how_did_you_hear_never_matches_a_sentence():
    alts = formfill._heard_alts("I found it on the Acme careers page", "Acme")
    assert "I found it on the Acme careers page" not in alts and alts[0] == "Career Site" and "Acme Careers" in alts
    assert formfill._heard_alts("LinkedIn", "Acme")[0] == "LinkedIn"     # a short saved answer goes first


@browser_needed
def test_review_panel_and_red_outlines(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "r.html"
    f.write_text("""<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
<div><label for="a1">Address Line 1*</label><input id="a1"></div><div><label for="c">City</label><input id="c"></div>
<button type="submit">Submit</button></form></body></html>""")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        by = {x["label"]: x for x in page.evaluate(formfill.READ_FIELDS_JS, "jh1x")}
        a1 = by["Address Line 1*"]["id"]
        page.evaluate(formfill.OUTLINE_JS, {"red": [[a1, "your Profile has no Address line 1"]], "clear": []})
        assert "dashed" in page.eval_on_selector("#a1", "e => e.style.outline")
        assert "Profile has no Address line 1" in page.get_attribute("#a1", "title")
        page.evaluate(formfill.PANEL_JS, {"head": "Filled 1 boxes.", "empty": ["Address Line 1*: your Profile has no Address line 1"]})
        panel = page.inner_text("#jh-review")
        assert "Still empty" in panel and "Address Line 1*" in panel and "Nothing was submitted" in panel
        assert page.evaluate(formfill.READ_FIELDS_JS, "jh2x") == []        # the note adds no boxes of its own
        page.fill("#a1", "12 Lake Road")
        page.evaluate(formfill.OUTLINE_JS, {"red": [], "clear": [a1]})
        assert page.eval_on_selector("#a1", "e => e.style.outline") == ""
        page.click("#jh-review button")                                    # you can close it
        page.evaluate(formfill.PANEL_JS, {"head": "x", "empty": []})
        assert page.locator("#jh-review").count() == 0 and page.title() != "SUBMITTED"
        browser.close()


def test_what_went_into_each_box():
    path = formfill.PAGES_DIR / "job-9.values.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{"label": "City", "section": "", "value": "Bhopl", "from": "profile"},
                                {"label": "City", "section": "", "value": "Bhopal", "from": "profile"},
                                {"label": "Why us?", "section": "", "value": "I like it.", "from": "Claude"}]))
    rows = formfill.filled_values(9)
    assert [(r["label"], r["value"]) for r in rows] == [("City", "Bhopal"), ("Why us?", "I like it.")]
    assert formfill.filled_values(10) == []
    entry = formfill._typed_entry({"kind": "listbutton", "label": "State*", "value": "MP", "picked": "Madhya Pradesh",
                                   "from": "profile", "replace": True}, {"section": ""})
    assert entry["value"] == "Madhya Pradesh" and "replaced" in entry["from"]


def test_apply_page_lists_what_went_in(logged_in, app):
    from test_tailor import _job
    job_id = _job(app)
    path = formfill.PAGES_DIR / f"job-{job_id}.values.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{"label": "City", "section": "", "value": "Bhopal", "from": "profile"},
                                {"label": "Why us?", "section": "", "value": "<b>I like it.</b>", "from": "Claude"}]))
    html = logged_in.get(f"/job/{job_id}/apply").get_data(as_text=True)
    assert "What went into each box (2)" in html and "Bhopal" in html
    assert "<b>I like it.</b>" not in html and "&lt;b&gt;I like it.&lt;/b&gt;" in html    # shown as text, never as HTML
