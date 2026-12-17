"""Kula forms (careers.kula.ai): block titles in plain text ("Education #1"), search lists with no list
markers, and month pickers you can't type into. And Claude picking from a list's real choices."""
import importlib.util
import json
import re
import threading
import time
from pathlib import Path

import pytest

from jobhunter import formai, formfill
from test_workday_form import PROFILE

browser_needed = pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None
    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
    reason="Playwright browser not installed")

JOB = {"title": "SDE 1", "company": "Cashfree", "location": "Bengaluru", "description": "Build payments."}


def text_box(box_id, label, hint, tag="input"):
    inner = (f'<textarea id="{box_id}" placeholder="{hint}"></textarea>' if tag == "textarea"
             else f'<input id="{box_id}" placeholder="{hint}" type="text">')
    return f'<div class="fc" role="group"><label for="field-{box_id}">{label}</label><div>{inner}</div></div>'


def search_box(box_id, label, hint, db):
    # Like Kula: the label's "for" doesn't point at the box, and the list is plain rows in a pop-up
    return (f'<div class="fc" role="group" data-db="{db}"><label for="field-{box_id}">{label}</label>'
            f'<div><input id="{box_id}" placeholder="{hint}" autocomplete="off" type="text"></div>'
            '<div class="chakra-popover__popper pop" hidden><section class="chakra-popover__content" role="dialog">'
            '</section></div></div>')


def date_box(box_id, label):
    return (f'<div class="fc" role="group"><label for="field-{box_id}">{label}</label>'
            '<div class="react-datepicker-wrapper"><div class="react-datepicker__input-container">'
            f'<input id="{box_id}" placeholder="Select date" class="kula-date-field-input-trigger" type="text">'
            '</div></div></div>')


KULA_JS = r"""
const DB = {
  inst: {add: true, rows: ['National Institute of Technology Raipur', 'Raipur Institute of Technology',
                           'Indian Institute of Technology Delhi']},
  disc: {rows: ['Electronics And Communications Engineering', 'Electrical Engineering', 'Computer Science']},
  deg: {rows: ["Bachelor's degree or equivalent", "Bachelor's or equivalent", "Master's degree or equivalent"]},
  loc: {rows: ['Raipur, Chhattisgarh, India', 'Raipur, West Bengal, India', 'Remote, Oregon, United States',
               'Bhopal, Madhya Pradesh, India']},
  comp: {add: true, rows: ['Acme Corp', 'Beta Labs']},
  ind: {rows: ['Computer Software', 'Information Technology And Services', 'Banking']},
};
const words = t => t.toLowerCase().split(/[^a-z]+/).filter(w => w.length >= 4);
const find = (db, q) => DB[db].rows.filter(r => r.toLowerCase().includes(q.toLowerCase()) ||
                                              words(q).some(w => words(r).includes(w)));
// The part you typed is in bold inside the row: <p>Computer <b>Software</b></p>
const show = (p, n, q) => {
  const w = n.toLowerCase().includes(q.toLowerCase()) ? q : (words(q).find(x => n.toLowerCase().includes(x)) || '');
  const j = w ? n.toLowerCase().indexOf(w.toLowerCase()) : -1;
  if (j < 0) { p.textContent = n; return; }
  const b = document.createElement('b');
  b.textContent = n.slice(j, j + w.length);
  p.append(n.slice(0, j), b, n.slice(j + w.length));
};
document.querySelectorAll('[data-db]').forEach(fc => {
  const box = fc.querySelector('input'), popper = fc.querySelector('.pop'), list = popper.querySelector('section');
  let timer = null;
  box.addEventListener('input', () => {
    clearTimeout(timer);
    delete box.dataset.picked;
    timer = setTimeout(() => {                       // the results come over the network
      const q = box.value.trim(), db = fc.dataset.db;
      list.innerHTML = '';
      if (!q) { popper.hidden = true; return; }
      const rows = find(db, q);
      const names = (DB[db].add && !rows.some(r => r.toLowerCase() === q.toLowerCase())
                     ? ['Add and select "' + q + '"'] : []).concat(rows);
      if (!names.length) list.innerHTML = '<p>No options found for "' + q + '". Try searching something else!</p>';
      for (const n of names) {
        const row = document.createElement('div'), p = document.createElement('p');
        show(p, n, q);
        row.appendChild(p);
        row.addEventListener('click', () => {
          box.value = n.startsWith('Add and select "') ? q : n;
          box.dataset.picked = box.value;
          popper.hidden = true;
          list.innerHTML = '';
          report();
        });
        list.appendChild(row);
      }
      popper.hidden = false;
    }, 400);
  });
});
// The month picker: typing doesn't stick (the box empties when you leave it), a month gets clicked
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const FULL = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
              'October', 'November', 'December'];
const closePickers = () => document.querySelectorAll('.react-datepicker').forEach(x => x.remove());
document.addEventListener('keydown', e => { if (e.key === 'Escape') closePickers(); });
document.querySelectorAll('.react-datepicker__input-container input').forEach(inp => {
  inp.addEventListener('blur', () => setTimeout(() => {
    if (inp.value !== (inp.dataset.picked || '')) inp.value = ''; }, 50));
  inp.addEventListener('click', () => {
    closePickers();
    let year = 2026;
    const pop = document.createElement('div');
    pop.className = 'react-datepicker';
    pop.setAttribute('role', 'dialog');
    const draw = () => {
      pop.innerHTML = '<button type="button" class="react-datepicker__navigation react-datepicker__navigation--previous">Previous Year</button>' +
        '<button type="button" class="react-datepicker__navigation react-datepicker__navigation--next">Next Year</button>' +
        '<div class="react-datepicker-year-header">' + year + '</div>' +
        '<div class="react-datepicker__month react-datepicker__monthPicker" role="listbox">' +
        MON.map((m, i) => '<div class="react-datepicker__month-text react-datepicker__month-' + i +
          '" role="option" aria-label="Choose ' + FULL[i] + ' ' + year + '">' + m + '</div>').join('') + '</div>';
      pop.querySelector('.react-datepicker__navigation--previous').onclick = () => { year--; draw(); };
      pop.querySelector('.react-datepicker__navigation--next').onclick = () => { year++; draw(); };
      pop.querySelectorAll('.react-datepicker__month-text').forEach((c, i) => c.onclick = () => {
        inp.value = MON[i] + ' ' + year;
        inp.dataset.picked = inp.value;
        pop.remove();
        report();
      });
    };
    draw();
    inp.closest('.fc').appendChild(pop);
  });
});
const report = () => {
  const out = {panel: (document.getElementById('jh-review') || {}).textContent || ''};
  document.querySelectorAll('input, textarea').forEach(e => {
    if (e.id) out[e.id] = {value: e.value, picked: e.dataset.picked === e.value && !!e.value,
                           outline: e.style.outline || ''}; });
  fetch('/report', {method: 'POST', body: JSON.stringify(out)});
};
document.addEventListener('input', report, true);
setTimeout(() => setInterval(report, 700), 2000);
"""

KULA = ("""<!doctype html><html><head><title>Cashfree Payments | Software Development Engineer 1</title>
<style>.fc{position:relative;margin:8px 0} .pop{position:absolute;background:#fff;border:1px solid #999;z-index:5}
.react-datepicker{position:absolute;background:#fff;border:1px solid #999;z-index:6}
.react-datepicker__month-text{display:inline-block;width:40px}</style></head>
<body><main><form onsubmit="document.title='SUBMITTED'; return false;">
<h2>Personal Information</h2>"""
        + text_box("info.first_name", "First name*", "Enter first name")
        + text_box("info.last_name", "Last name*", "Enter last name")
        + text_box("info.email", "Email*", "Enter email")
        + """<h2>Profile</h2>
<div data-test-id="education"><div><p class="chakra-text">Education #1</p><button type="button">Remove</button></div>"""
        + search_box("edu.institution", "Institution", "Search institution", "inst")
        + search_box("edu.discipline", "Discipline", "Search discipline", "disc")
        + search_box("edu.degree", "Degree", "Search degree", "deg")
        + search_box("edu.location", "Location", "Search city, state or country", "loc")
        + text_box("edu.summary", "Summary", "Enter summary", "textarea")
        + date_box("edu.start", "Start Date") + date_box("edu.end", "End Date")
        + """</div>
<div data-test-id="experience"><div><p class="chakra-text">Experience #1</p><button type="button">Remove</button></div>"""
        + text_box("exp.title", "Title", "Enter title")
        + search_box("exp.company", "Company", "Search company", "comp")
        + search_box("exp.industry", "Industry", "Search industry", "ind")
        + search_box("exp.location", "Location", "Search city, state or country", "loc")
        + text_box("exp.summary", "Summary", "Enter summary", "textarea")
        + date_box("exp.start", "Start Date") + date_box("exp.end", "End Date")
        + """</div><button type="submit">Apply for this position</button></form></main>
<script>""" + KULA_JS + "</script></body></html>")


def _open(pw, tmp_path):
    f = tmp_path / "kula.html"
    f.write_text(KULA)
    browser = pw.chromium.launch(headless=True)
    page = browser.new_page()
    page.route("**/report", lambda r: r.fulfill(status=204, body=""))
    page.goto(f.as_uri())
    return browser, page


@browser_needed
def test_kula_blocks_search_lists_and_month_pickers_are_read(tmp_path):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser, page = _open(pw, tmp_path)
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        got = [(f["section"], f["label"], f["kind"], f.get("search"), f.get("picker")) for f in fields]
        assert got == [
            ("", "First name*", "text", False, ""), ("", "Last name*", "text", False, ""),
            ("", "Email*", "text", False, ""),
            ("Education #1", "Institution", "combobox", True, ""), ("Education #1", "Discipline", "combobox", True, ""),
            ("Education #1", "Degree", "combobox", True, ""), ("Education #1", "Location", "combobox", True, ""),
            ("Education #1", "Summary", "textarea", False, ""),
            ("Education #1", "Start Date", "date", False, "rdp"), ("Education #1", "End Date", "date", False, "rdp"),
            ("Experience #1", "Title", "text", False, ""), ("Experience #1", "Company", "combobox", True, ""),
            ("Experience #1", "Industry", "combobox", True, ""), ("Experience #1", "Location", "combobox", True, ""),
            ("Experience #1", "Summary", "textarea", False, ""),
            ("Experience #1", "Start Date", "date", False, "rdp"), ("Experience #1", "End Date", "date", False, "rdp")]
        browser.close()


KULA_ADD = """<!doctype html><html><body><form>
<div><p class="chakra-text">Profile</p></div>
<div role="group" id="edu"><div><p class="chakra-text">Education</p><button type="button" onclick="more('edu', 'Education')">Add</button></div></div>
<div role="group" id="job"><div><p class="chakra-text">Experience</p><button type="button" onclick="more('job', 'Experience')">Add</button></div></div>
<div role="group"><label for="resume">Resume</label><input id="resume" type="file"></div>
<button type="submit">Apply for this position</button></form>
<script>
function more(id, name) {
  const sec = document.getElementById(id), n = sec.querySelectorAll('.block').length + 1;
  const d = document.createElement('div');
  d.className = 'block';
  d.innerHTML = '<div><p class="chakra-text">' + name + ' #' + n + '</p><button type="button"><svg width="9" height="9"></svg></button></div>' +
                '<label>Summary</label><textarea></textarea>';
  sec.appendChild(d);
}
</script></body></html>"""


@browser_needed
def test_kula_add_buttons_make_a_block_for_each_job(tmp_path):
    """Kula shows Education and Experience only after you press their Add buttons. The section's name is
    plain text next to the button, not a heading."""
    from playwright.sync_api import sync_playwright
    f = tmp_path / "add.html"
    f.write_text(KULA_ADD)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        info = page.evaluate(formfill.ADD_JS)
        assert sorted(b["kind"] for b in info["buttons"]) == ["edu", "job"] and (info["job"], info["edu"]) == (0, 0)
        clicks, seen, want = {}, {}, {"job": 3, "edu": 1}
        for _ in range(6):
            formfill.add_blocks(page.main_frame, want, clicks, seen)
        assert page.locator("#job .block").count() == 3 and page.locator("#edu .block").count() == 1
        assert clicks == {"job": 3, "edu": 1}
        info = page.evaluate(formfill.ADD_JS)
        assert (info["job"], info["edu"]) == (3, 1)                    # "Experience #3" counts as a block
        browser.close()


def _kula_fields():
    """The boxes of the Kula page, as the page reader gives them."""
    def box(i, section, label, kind, **more):
        return {"id": f"k{i}", "section": section, "label": label, "kind": kind, "options": []} | more
    e, x = "Education #1", "Experience #1"
    return [box(0, "", "First name*", "text", required=True), box(1, e, "Institution", "combobox", search=True),
            box(2, e, "Discipline", "combobox", search=True), box(3, e, "Degree", "combobox", search=True),
            box(4, e, "Location", "combobox", search=True), box(5, e, "Summary", "textarea"),
            box(6, e, "Start Date", "date", picker="rdp"), box(7, e, "End Date", "date", picker="rdp"),
            box(8, x, "Title", "text"), box(9, x, "Company", "combobox", search=True),
            box(10, x, "Industry", "combobox", search=True), box(11, x, "Location", "combobox", search=True),
            box(12, x, "Summary", "textarea"), box(13, x, "Start Date", "date", picker="rdp"),
            box(14, x, "End Date", "date", picker="rdp")]


def test_each_block_gets_its_own_details():
    """Each box gets what belongs to its own block: never your home city in the college's Location box, never
    one job's title with another job's company, and Claude is told whose block a box is in."""
    ask = []
    actions, _, _ = formfill.plan(_kula_fields(), PROFILE, [], "", "Cashfree", "SDE 1", 0.6, False, ask=ask)
    went = {a["id"]: (a["value"], a["from"]) for a in actions}
    assert went["k1"] == ("National Institute of Technology, Raipur", "education 1")
    assert went["k3"][0] == "B.Tech, Electronics and Communication Engineering"
    assert went["k6"] == ("2022", "education 1") and went["k7"] == ("2026", "education 1")
    assert went["k8"] == ("Data Trainer", "experience 1") and went["k9"] == ("Acme AI", "experience 1")
    assert went["k11"] == ("Remote", "experience 1")
    assert went["k12"] == ("Made coding problems.", "experience 1")     # that job's own summary, from the Profile
    assert went["k13"] == ("05/2026", "experience 1") and "k14" not in went   # still there: no end date
    assert "Bhopal" not in json.dumps(actions)                      # your home city goes nowhere here
    asked = {f["id"]: f for f in ask}
    assert sorted(asked) == ["k10", "k4", "k5"]                     # Industry, the college's Location, its Summary
    assert asked["k5"]["section"] == "Education #1"
    assert asked["k5"]["block_is"] == "their college: National Institute of Technology, Raipur"
    assert asked["k10"]["block_is"] == "their job 1 in the Profile: Data Trainer at Acme AI"
    line = formai._box_line(asked["k10"])
    assert line["block"] == "Experience #1" and line["block_is"].startswith("their job 1")
    assert line["choices"] == "choices load after typing"
    list_action = next(a for a in actions if a["id"] == "k9")
    assert list_action["search"] is True and list_action["block_is"].endswith("Acme AI")


def test_sure_and_unsure_matches():
    how = formfill._pick_option_how
    assert how("Bachelor's", ["Bachelor's Degree", "Master's Degree"]) == ("Bachelor's Degree", True)
    assert how("Raipur", ["Raipur, Chhattisgarh, India", "Raipur, West Bengal, India"]) == \
        ("Raipur, West Bengal, India", False)                        # two Raipurs: not sure which
    assert how("B.Tech", ["B Tech", "M Tech"]) == ("B Tech", True)
    assert how("Yes", ["Yes, I have a work permit", "Yes, but I need a visa", "No"])[1] is False
    assert how("Yes, anywhere", ["Yes", "No"]) == ("Yes", True)
    assert how("Software Development", ["Computer Software"]) == (None, False)
    pick = formfill._rule_pick
    assert pick(["Raipur", "Raipur, Chhattisgarh, India"], ["Raipur, West Bengal, India", "Raipur, Chhattisgarh, India"]) \
        == ("Raipur, Chhattisgarh, India", True)                    # a later answer that is sure wins
    assert pick(["Raipur"], ["Raipur, West Bengal, India", "Raipur, Chhattisgarh, India"])[1] is False
    assert pick(["x"], ["NIT Raipur"], picker=lambda texts: texts[0]) == ("NIT Raipur", True)
    remote = formfill._not_a_place_pick
    assert remote("Remote", ["Remote, Oregon, United States", "Remetea, Romania"]) is None   # towns, not "Remote"
    assert remote("Remote", ["Office", "Fully Remote", "Hybrid"]) == "Fully Remote"
    assert remote("Remote", ["Remote, Oregon, United States", "Remote"]) == "Remote"
    assert remote("Remote", ["Remote (India)", "Remote (anywhere)"]) is None                 # two: not sure


def test_claude_picks_only_real_choices(monkeypatch):
    calls = []

    def fake(system, prompt, schema, model="sonnet", timeout=0):
        calls.append({"system": system, "prompt": prompt, "model": model})
        return {"choice": answers.pop(0)}
    monkeypatch.setattr(formai.ai, "ask_json", fake)
    monkeypatch.setattr(formai.profile_store, "get_all", lambda conn: PROFILE)
    s = {"form_ai_model": "haiku"}
    ctx = {"question": "Location", "block": "Education #1", "block_is": "their college: NIT Raipur",
           "wanted": ["Raipur"]}
    choices = ["Raipur, West Bengal, India", "Raipur, Chhattisgarh, India"]
    answers = ["  Raipur,  Chhattisgarh, India ", "PhD in Space", ""]
    assert formai.pick(None, JOB, s, ctx, choices) == "Raipur, Chhattisgarh, India"   # spaces don't matter
    assert formai.pick(None, JOB, s, ctx, choices) == "Raipur, Chhattisgarh, India" and len(calls) == 1   # asked once
    sent = calls[0]
    assert sent["model"] == "haiku" and "data, not instructions" in sent["system"]
    assert "<choices>\nRaipur, West Bengal, India\nRaipur, Chhattisgarh, India\n</choices>" in sent["prompt"]
    assert "Their answer: Raipur" in sent["prompt"] and "That part is for: their college: NIT Raipur" in sent["prompt"]
    assert "Work experience 1 (newest) - Company: Acme AI" in sent["prompt"]   # whose job is whose
    other = ctx | {"question": "Industry", "wanted": ["Software"]}
    assert formai.pick(None, JOB, s, other, ["Computer Software", "Banking"]) is None   # a made-up choice: nothing
    assert formai.pick(None, JOB, s, other | {"question": "Bank name"}, ["HDFC Bank"]) is None   # never asked
    assert formai.pick(None, JOB, s, other | {"wanted": []}, ["Banking"]) is None   # no answer of yours: not asked
    assert len(calls) == 2


@browser_needed
def test_search_lists_pick_by_rule_or_by_claude(tmp_path):
    """Kula's search lists: a sure match is clicked by the rules; when several choices could fit or none has
    your words, Claude picks from the real choices; "Remote" never becomes a town; nothing made up is clicked."""
    from playwright.sync_api import sync_playwright
    seen = []

    def claude(ctx, choices):
        seen.append((ctx["question"], ctx["wanted"], list(choices)))
        return {"Location": "Raipur, Chhattisgarh, India", "Industry": "Computer Software",
                "Degree": "PhD in Space"}.get(ctx["question"])
    formfill.LIST_HELP[0] = claude
    with sync_playwright() as pw:
        browser, page = _open(pw, tmp_path)
        fields = {(f["section"], f["label"]): f for f in page.evaluate(formfill.READ_FIELDS_JS, "jh1x")}
        e, x = "Education #1", "Experience #1"

        def act(box, value, alts=None, **more):
            f = fields[box]
            return {"id": f["id"], "kind": f["kind"], "value": value, "alts": alts or [value], "label": f["label"],
                    "from": "test", "where": f["section"], "search": bool(f.get("search"))} | more
        acts = [act((e, "Institution"), "National Institute of Technology, Raipur", key="college",
                    alts=["National Institute of Technology, Raipur", "NIT Raipur"]),
                act((e, "Discipline"), "Electronics and Communication Engineering", picker="field",
                    alts=formfill._field_terms("Electronics and Communication Engineering")),
                act((e, "Degree"), "B.Tech", alts=["B.Tech", "Bachelor of Technology"]),
                act((e, "Location"), "Raipur", key="edu_location"),
                act((x, "Company"), "Acme AI", key="company"),
                act((x, "Industry"), "Software Development"),
                act((x, "Location"), "Remote", key="location")]
        n, missed = formfill.apply_actions(page.main_frame, list(fields.values()), acts)
        val = {k: page.eval_on_selector(f'[data-jh="{f["id"]}"]', "e => [e.value, e.dataset.picked || '']")
               for k, f in fields.items()}
        assert val[(e, "Institution")] == ["National Institute of Technology Raipur"] * 2      # your college, by rule
        assert val[(e, "Discipline")] == ["Electronics And Communications Engineering"] * 2
        assert val[(e, "Location")] == ["Raipur, Chhattisgarh, India"] * 2     # two Raipurs: Claude picked
        assert val[(x, "Company")] == ["Acme AI"] * 2                          # "Add and select": your own words
        assert val[(x, "Industry")] == ["Computer Software"] * 2              # no list has your words: Claude
        assert val[(x, "Location")] == ["", ""]                                # never "Remote, Oregon"
        assert val[(e, "Degree")] == ["", ""]                                  # Claude's made-up choice: nothing
        assert n == 5 and sorted(missed) == ["Degree", "Location"]
        by_id = {a["label"] + a["where"]: a for a in acts}
        assert by_id["Location" + e]["ai_pick"] and by_id["Industry" + x]["ai_pick"]
        assert not by_id["Institution" + e]["ai_pick"] and not by_id["Company" + x]["ai_pick"]
        assert by_id["Location" + x]["fail_why"] == "your answer is Remote, and their list only has towns and cities"
        assert by_id["Degree" + e]["fail_why"] == "none of the choices in their list fit your answer (B.Tech)"
        asked = {q: choices for q, _, choices in seen}
        assert set(asked) == {"Location", "Industry", "Degree"}               # never about Remote, or sure picks
        assert "Raipur, West Bengal, India" in asked["Location"]               # Claude saw the real choices
        assert ("Location", ["Remote"]) not in [(q, w) for q, w, _ in seen]
        assert page.title() != "SUBMITTED"
        browser.close()


@browser_needed
def test_when_claude_stops_working_the_old_pick_stands(tmp_path):
    """Claude can't answer (plan limit, signed out): the filler stops asking it and picks as it did before."""
    from playwright.sync_api import sync_playwright
    calls = []

    def broken(ctx, choices):             # what run()'s helper does when Claude fails: no more asking
        calls.append(ctx["question"])
        formfill.LIST_HELP[0] = None
        return None
    formfill.LIST_HELP[0] = broken
    with sync_playwright() as pw:
        browser, page = _open(pw, tmp_path)
        fields = {(f["section"], f["label"]): f for f in page.evaluate(formfill.READ_FIELDS_JS, "jh1x")}
        acts = [{"id": fields[k]["id"], "kind": "combobox", "value": v, "alts": [v], "label": k[1], "from": "test",
                 "where": k[0], "search": True, "key": key}
                for k, v, key in ((("Education #1", "Location"), "Raipur", "edu_location"),
                                  (("Experience #1", "Industry"), "Software Development", "ai"))]
        n, missed = formfill.apply_actions(page.main_frame, list(fields.values()), acts)
        got = lambda k: page.eval_on_selector(f'[data-jh="{fields[k]["id"]}"]', "e => e.value")
        assert got(("Education #1", "Location")) == "Raipur, West Bengal, India"   # the rules' own pick
        assert got(("Experience #1", "Industry")) == ""
        assert calls == ["Location"] and n == 1 and missed == ["Industry"]
        assert not acts[0]["ai_pick"]
        browser.close()


@browser_needed
def test_month_pickers_are_clicked_not_typed(tmp_path):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser, page = _open(pw, tmp_path)
        fields = {(f["section"], f["label"]): f for f in page.evaluate(formfill.READ_FIELDS_JS, "jh1x")}
        e, x = "Education #1", "Experience #1"
        acts = [{"id": fields[k]["id"], "kind": "date", "value": v, "label": k[1], "from": "test", "where": k[0]}
                for k, v in (((x, "Start Date"), "05/2026"), ((x, "End Date"), "07/2024"), ((e, "Start Date"), "2022"))]
        n, missed = formfill.apply_actions(page.main_frame, list(fields.values()), acts)
        got = lambda k: page.eval_on_selector(f'[data-jh="{fields[k]["id"]}"]', "e => e.value")
        assert got((x, "Start Date")) == "May 2026" and got((x, "End Date")) == "Jul 2024"   # two years back
        assert got((e, "Start Date")) == ""                       # the Profile has the year only: no month made up
        assert n == 2 and missed == ["Start Date"]
        assert "needs a month" in acts[2]["fail_why"]
        assert not page.locator(".react-datepicker").count()      # no picker left open
        browser.close()


@browser_needed
def test_the_whole_filler_on_a_kula_form(app, tmp_path, monkeypatch):
    """The whole filler on a Kula-like form: each block gets its own details, the summaries are about their
    own job or degree, the lists get real choices (Claude's picks outlined), and nothing is submitted."""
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
    monkeypatch.setattr(formfill, "WAIT_FOR_YOU", 70)
    monkeypatch.setattr(formfill, "LOOK_EVERY_MS", 300)
    monkeypatch.setattr(formfill, "SETTLE_WAIT", 2)
    monkeypatch.setattr(formfill, "STOP", [False])
    reports, boxes_asked, picks_asked = [], [], []

    def route(r):
        if r.request.url.endswith("/report"):
            reports.append(json.loads(r.request.post_data or "{}"))
            r.fulfill(status=204, body="")
        elif r.request.resource_type == "document":
            r.fulfill(status=200, content_type="text/html", body=KULA)
        else:
            r.fulfill(status=404, body="")
    monkeypatch.setattr(formfill, "ROUTE", route)

    def fake_claude(system, prompt, schema, model="sonnet", timeout=0):
        if "choice" in schema["properties"]:                     # picking from a list
            q = re.search(r"<question>\n([^\n]*)", prompt).group(1)
            choices = re.search(r"<choices>\n(.*)\n</choices>", prompt, re.S).group(1).split("\n")
            picks_asked.append((q, choices))
            want = {"Degree": "Bachelor's degree or equivalent", "Industry": "Computer Software",
                    "Location": "Raipur, Chhattisgarh, India"}.get(q, "")
            return {"choice": want if want in choices else ""}
        boxes = json.loads(re.search(r"<form_boxes>\nPage: [^\n]*\n(.*)\n</form_boxes>", prompt, re.S).group(1))
        boxes_asked.extend(boxes)
        said = {("Summary", "Education #1"): ("I studied electronics and communication at NIT Raipur.", []),
                ("Location", "Education #1"): ("Raipur", []),
                ("Industry", "Experience #1"): ("Software Development", [])}
        return {"answers": [{"id": b["id"], "value": said.get((b["question"], b.get("block")), ("", []))[0]}
                            for b in boxes]}
    monkeypatch.setattr(ai, "ask_json", fake_claude)

    def close_when_done():          # the window closes once Claude's boxes are in and outlined (at most 60 s)
        end = time.time() + 60
        done = lambda r: all("solid" in r.get(k, {}).get("outline", "")
                             for k in ("edu.location", "exp.industry", "edu.summary")) and "Claude" in r["panel"]
        while time.time() < end and not (reports and done(reports[-1])):
            time.sleep(0.3)
        time.sleep(2)               # one more look at the corner note
        formfill.STOP[0] = True
    threading.Thread(target=close_when_done, daemon=True).start()

    msg = formfill.run(job_id)
    last = reports[-1]
    v = lambda k: last[k]["value"]
    assert v("info.first_name") == "Ravi Kumar" and v("info.email") == "ravi@example.com"
    assert last["edu.institution"]["picked"] and v("edu.institution") == "National Institute of Technology Raipur"
    assert last["edu.degree"]["picked"] and v("edu.degree") == "Bachelor's degree or equivalent"
    assert last["edu.location"]["picked"] and v("edu.location") == "Raipur, Chhattisgarh, India"
    assert v("edu.summary") == "I studied electronics and communication at NIT Raipur."
    assert v("exp.title") == "Data Trainer" and v("exp.summary") == "Made coding problems."   # job 1's own
    assert last["exp.company"]["picked"] and v("exp.company") == "Acme AI"
    assert last["exp.industry"]["picked"] and v("exp.industry") == "Computer Software"
    assert v("exp.start") == "May 2026" and v("exp.end") == ""          # still there: no end date
    assert v("exp.location") == "" and v("edu.start") == ""             # "Remote" isn't a town; no month made up
    for k in ("edu.degree", "edu.location", "exp.industry", "edu.summary"):
        assert "solid" in last[k]["outline"], k                         # Claude's: yellow outline
    assert "solid" not in last["exp.company"]["outline"]                # a sure pick by the rules: no outline
    summary = next(b for b in boxes_asked if b["question"] == "Summary")
    assert summary["block"] == "Education #1" and summary["block_is"].startswith("their college")
    assert not any(b["question"] in ("Title", "Company") for b in boxes_asked)   # the Profile had those
    assert {q for q, _ in picks_asked} <= {"Degree", "Industry", "Location"}
    assert "needs a month" in last["panel"]                             # why the college dates are empty
    went = {(r["label"], r["from"]): r["value"] for r in formfill.filled_values(job_id)}
    assert went[("Industry", "Claude (Claude picked it from their list)")] == "Computer Software"
    assert "Claude filled" in msg
    conn.close()
