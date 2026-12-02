"""Workday's lists as they really behave (Mastercard, 2 Dec): wide rows where only the words or the tick
box take a click, the open list drawn in a layer at the end of the page, a pill for every pick, "No Items."
when a search finds nothing, and blocks its resume reader filled. Mastercard's skills box also reads '+' as
a space, both when searching ('C++' finds 'C') and when it saves a skill that isn't in its list ('C++ STL'
became 'C STL'), and a skill that isn't in its list comes back, after a few seconds, to add as your own."""
import importlib.util
from pathlib import Path

import pytest

from jobhunter import formai, formfill
from test_workday_form import PROFILE

browser_needed = pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None
    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
    reason="Playwright browser not installed")

LISTS_PAGE = """<!doctype html><html><head><style>
 .pop { position: absolute; left: 10px; top: 400px; width: 700px; background: #fff; border: 1px solid #999; }
 [data-automation-id=menuItem] { display: block; width: 680px; padding: 4px; }
 [data-automation-id=promptLeafNode] [data-automation-id=promptOption] { display: inline-block; }
</style></head><body><form onsubmit="document.title='SUBMITTED'; return false;">
<div role="group" aria-labelledby="ed1"><div id="ed1">Education 1</div>
 <div data-automation-id="formField-fieldOfStudy"><label for="fos">Field of Study</label>
  <div data-automation-id="multiSelectContainer"><div data-automation-id="multiselectInputContainer">
   <ul data-automation-id="selectedItemList" role="listbox" aria-label="items selected" id="fos-picks"></ul>
   <input id="fos" data-uxi-widget-type="selectinput"></div></div></div></div>
<div data-automation-id="formField-skills"><label for="sk">Type to Add Skills</label>
 <div data-automation-id="multiSelectContainer"><div data-automation-id="multiselectInputContainer">
  <ul data-automation-id="selectedItemList" role="listbox" aria-label="items selected" id="sk-picks"></ul>
  <input id="sk" data-uxi-widget-type="selectinput"></div></div></div>
<button type="submit">Submit</button>
</form>
<script>
const LISTS = {
  fos: ['Accountancy', 'Accounting', 'Aerospace Engineering', 'Agriculture', 'Computer Science',
        'Electrical and Electronics Engineering', 'Electronics Engineering', 'Mechanical Engineering'],
  sk: ['C', 'C#', 'Java', 'JavaScript', 'Python', 'SQL', 'React', 'Node.js'],     // no C++, like Mastercard
};
const MULTI = {fos: false, sk: true};
let layer = null;          // the open list: Workday draws it in a layer at the end of the page
const close = () => { if (layer) { layer.remove(); layer = null; } };
const pill = o => `<li role="presentation"><div role="option" data-automation-id="selectedItem" ` +
  `aria-label="${o}, press delete to clear value."><p data-automation-id="promptOption" data-automation-label="${o}">${o}</p></div></li>`;
const show = (id, items) => {
  close();
  layer = document.createElement('div');
  layer.className = 'pop'; layer.setAttribute('data-popper-placement', 'bottom');
  const inner = document.createElement('div'); inner.setAttribute('visibility', 'opened');
  const list = document.createElement('div');
  list.setAttribute('data-automation-id', 'activeListContainer'); list.setAttribute('role', 'listbox');
  if (!items.length) list.innerHTML = '<div data-automation-id="promptOption">No Items.</div>';
  items.forEach(o => {
    const picks = document.getElementById(id + '-picks');
    const on = !!picks.querySelector(`[data-automation-label="${o}"]`);
    const row = document.createElement('div');
    row.setAttribute('role', 'option'); row.setAttribute('data-automation-id', 'menuItem');
    row.setAttribute('aria-selected', String(on));
    row.innerHTML = `<div data-automation-id="promptLeafNode"><input type="checkbox" ${on ? 'checked' : ''}>` +
      `<div data-automation-id="promptOption" data-automation-label="${o}">${o}</div></div>`;
    // Only the words or the tick box take a click, never the empty end of the wide row
    row.addEventListener('click', e => {
      if (!e.target.closest('[data-automation-id=promptOption]') && e.target.type !== 'checkbox') return;
      const have = picks.querySelector(`[data-automation-label="${o}"]`);
      if (!MULTI[id]) { picks.innerHTML = pill(o); close(); return; }
      if (have) have.closest('li').remove(); else picks.insertAdjacentHTML('beforeend', pill(o));
      row.setAttribute('aria-selected', String(!have)); row.querySelector('input').checked = !have;
    });
    list.appendChild(row);
  });
  inner.appendChild(list); layer.appendChild(inner); document.body.appendChild(layer);
};
// Like a web address, the search reads '+' as a space: 'C++' finds 'C', 'C++ STL' comes back as 'C   STL'
const mangle = v => v.replace(/\\+/g, ' ');
for (const id of ['fos', 'sk']) {
  const box = document.getElementById(id);
  box.addEventListener('click', () => { if (id === 'fos' && !layer) { show(id, LISTS[id].slice(0, 4)); layer.dataset.az = '1'; } });
  box.addEventListener('keydown', e => {
    if (e.key !== 'Enter') return;
    if (layer && layer.dataset.az) return;      // with the A-to-Z list open, Enter doesn't search (Mastercard)
    const typed = mangle(box.value).trim(), q = typed.toLowerCase(), words = q.split(/\\s+/).filter(Boolean);
    if (id === 'fos') { show(id, LISTS.fos.filter(o => words.every(w => o.toLowerCase().includes(w)))); return; }
    const hits = LISTS.sk.filter(o => o.toLowerCase() === q);
    if (hits.length) { show(id, hits); return; }
    // not in their list: what you typed (as the site read it) comes back to add as your own, a bit later
    close();
    setTimeout(() => show(id, [typed]), q === 'netlify' ? 4000 : 300);
  });
}
document.addEventListener('keydown', e => { if (e.key === 'Escape') close(); }, true);
</script></body></html>"""


@browser_needed
def test_workday_lists_take_real_picks(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "lists.html"
    f.write_text(LISTS_PAGE)
    prof = PROFILE | {"form_skills": "C++, C++ STL, Java, Python, Netlify"}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        frame = page.main_frame
        pills = lambda box: page.eval_on_selector_all(f"#{box}-picks [data-automation-label]",
                                                      "els => els.map(e => e.getAttribute('data-automation-label'))")
        # one choice per row (not one per part of a row), and a click on the row's middle does nothing
        page.click("#fos")
        opts = frame.evaluate(formfill.PICK_JS, "t1x")["opts"]
        assert [o["text"] for o in opts] == ["Accountancy", "Accounting", "Aerospace Engineering", "Agriculture"]
        page.click("[data-automation-id=menuItem] >> nth=2")
        assert pills("fos") == []
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        actions, _, _ = formfill.plan(fields, prof, [], "", "Acme", "SDE", 0.6, False)
        n, missed = formfill.apply_actions(frame, fields, actions)
        fos = next(a for a in actions if a["label"] == "Field of Study")
        # not in their list: the closest one with your main subject, never "Aerospace Engineering"
        assert pills("fos") == ["Electronics Engineering"] and fos.get("approx")
        assert formfill._typed_entry(fos, {})["from"].endswith("(the closest choice in their list)")
        # skills: each one really added (a pill). Never a broken 'C STL' or a 'C' for 'C++': C++ STL goes in
        # by its other name, C++ is left out (this site would save it wrong), and a skill that isn't in
        # their list goes in as your own, even when it takes a few seconds to show up.
        assert pills("sk") == ["Standard Template Library", "Java", "Python", "Netlify"]
        assert missed == ["Type to Add Skills (this site's skill box turns '+' into a space, so C++ would be "
                          "saved wrong: left out, it's on your resume)"]
        sk = next(a for a in actions if a["kind"] == "skills")
        assert sk["picked"] == "C++ STL (as Standard Template Library), Java, Python, Netlify"
        assert page.locator(".pop").count() == 0                     # no list left open
        # a skill already added is never clicked again (that would take it off)
        box = page.locator(f'[data-jh="{sk["id"]}"]')
        added, not_found = formfill._add_skills(frame, box, ["Java"], True)
        assert added == ["Java"] and pills("sk") == ["Standard Template Library", "Java", "Python", "Netlify"]
        assert page.title() != "SUBMITTED"
        browser.close()


@browser_needed
def test_a_pick_that_doesnt_take_is_reported(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "deaf.html"
    # a list whose choices ignore every click: the filler must not call that a success
    f.write_text("""<!doctype html><html><body><form>
<div data-automation-id="formField-skills"><label for="sk">Type to Add Skills</label>
 <div data-automation-id="multiSelectContainer"><ul data-automation-id="selectedItemList" role="listbox"></ul>
 <input id="sk" data-uxi-widget-type="selectinput"></div></div></form>
<script>
document.getElementById('sk').addEventListener('keydown', e => { if (e.key !== 'Enter') return;
  document.body.insertAdjacentHTML('beforeend', '<div data-popper-placement="bottom"><div role="listbox">' +
    '<div role="option" data-automation-id="menuItem"><div data-automation-id="promptOption" data-automation-label="Java">Java</div></div></div></div>'); });
</script></body></html>""")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        formfill.NO_MATCH.clear()
        refused = []
        added, not_found = formfill._add_skills(page.main_frame, page.locator(f'[data-jh="{fields[0]["id"]}"]'),
                                                ["Java"], True, fields[0]["id"], refused=refused)
        assert added == [] and not_found == [] and refused == ["Java"]     # in their list, but not kept
        kept = [m for m in formfill.NO_MATCH if m.get("not_kept")]
        assert kept and "menuItem" in kept[0]["not_kept"] and "Java" not in kept[0]["not_kept"]   # shape only
        formfill.NO_MATCH.clear()
        browser.close()


HEARD_PAGE = """<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
<div data-automation-id="formField-source"><label for="src">How Did You Hear About Us?*</label>
 <div data-automation-id="multiSelectContainer"><div data-automation-id="multiselectInputContainer">
  <ul data-automation-id="selectedItemList" role="listbox" id="src-picks"></ul>
  <input id="src" data-uxi-widget-type="selectinput"></div></div></div></form>
<script>
// Groups first; a group opens its own list of choices
const GROUPS = {'Social Media': ['LinkedIn', 'Instagram'], 'Career Site': ['Career Site - Workday', 'Campus Event']};
const show = items => {
  document.querySelectorAll('[data-popper-placement]').forEach(x => x.remove());
  const layer = document.createElement('div'); layer.setAttribute('data-popper-placement', 'bottom');
  layer.innerHTML = '<div visibility="opened"><div role="listbox">' + items.map(o =>
    `<div role="option" data-automation-id="menuItem"><div data-automation-id="promptOption" data-automation-label="${o}">${o}</div></div>`).join('') + '</div></div>';
  layer.querySelectorAll('[role=option]').forEach(row => row.addEventListener('click', () => {
    const o = row.textContent.trim();
    if (GROUPS[o]) { setTimeout(() => show(GROUPS[o]), 200); layer.remove(); return; }
    document.getElementById('src-picks').innerHTML = `<li><div data-automation-id="selectedItem"><p data-automation-id="promptOption" data-automation-label="${o}">${o}</p></div></li>`;
    layer.remove(); }));
  document.body.appendChild(layer);
};
document.getElementById('src').addEventListener('keydown', e => { if (e.key === 'Enter') show(Object.keys(GROUPS)); });
</script></body></html>"""


@browser_needed
def test_a_group_of_choices_is_opened_for_the_real_choice(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "heard.html"
    f.write_text(HEARD_PAGE)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        actions, _, _ = formfill.plan(fields, {}, [], "", "Acme", "SDE", 0.6, False)
        n, missed = formfill.apply_actions(page.main_frame, fields, actions)
        assert missed == [] and actions[0]["picked"] == "Career Site - Workday"
        assert page.eval_on_selector("#src-picks [data-automation-label]",
                                     "e => e.getAttribute('data-automation-label')") == "Career Site - Workday"
        assert page.title() != "SUBMITTED"
        browser.close()


QUESTIONS_PAGE = """<!doctype html><html><body><form>
<div data-automation-id="formField-a1"><label>Are you legally authorized to work in India?</label>
 <div><button type="button" aria-haspopup="listbox" aria-label="Select One Required" id="q1">Select One</button></div></div>
<div data-automation-id="formField-b2"><label>Will you now or in future need sponsorship?</label>
 <div><button type="button" aria-haspopup="listbox" aria-label="Will you now or in future need sponsorship? Select One Required"
   id="q2">Select One</button></div></div>
</form></body></html>"""


@browser_needed
def test_question_names_not_select_one_required(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "questions.html"
    f.write_text(QUESTIONS_PAGE)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        got = [(x["label"], x["required"]) for x in page.evaluate(formfill.READ_FIELDS_JS, "jh1x")]
        assert got == [("Are you legally authorized to work in India?", True),
                       ("Will you now or in future need sponsorship?*", True)]
        browser.close()


def test_skills_with_a_plus_only_their_real_names():
    p, names = formfill.pick_skill, formfill._skill_names
    assert p("C++ STL", ["C STL", "C"], names("C++ STL")) is None             # what such a site turns it into
    assert p("C++", ["C", "CPP", "Programming Language"], names("C++")) is None
    assert p("C++", ["C (Programming Language)", "C++ (Programming Language)"], names("C++")) == "C++ (Programming Language)"
    assert p("C++ STL", ["Standard Template Library (STL)"], names("C++ STL")) == "Standard Template Library (STL)"
    assert "%2B" not in " ".join(formfill._skill_terms("C++")) and "CPP" in formfill._skill_terms("C++")


def test_field_of_study_never_another_subject():
    p = formfill.pick_field
    ece = "Electronics and Communication Engineering"
    assert p(ece, ["Aerospace Engineering", "Accountancy", "Computer Science"]) is None
    assert p(ece, ["Electronics & Communications Engineering", "Electronics Engineering"]) == \
        "Electronics & Communications Engineering"                      # the same words
    assert p(ece, ["Electrical and Electronics Engineering", "Electronics Engineering", "Communications"]) == \
        "Electronics Engineering"                                       # the closest with your main subject
    assert formfill._field_terms(ece) == [ece, "Electronics and Communication", "Electronics"]
    # a wide word alone never picks a choice, from any answer
    assert formfill._pick_option("Engineering", ["Aerospace Engineering", "Civil Engineering"]) is None
    assert formfill._pick_option("Bachelor's", ["Bachelor's Degree", "Master's Degree"]) == "Bachelor's Degree"


def test_claude_wide_alts_are_dropped_and_block_shown():
    box = {"id": "f", "kind": "combobox", "label": "Field of Study", "prompt": True, "section": "Education 2",
           "block_has": [("School or University*", "Kendriya Vidyalaya"), ("From Year", "2019")]}
    act = formai.to_action(box, "Science", ["Engineering", "PCM", "Physics, Chemistry and Maths"], formfill._pick_option)
    assert act["alts"] == ["Science", "PCM", "Physics, Chemistry and Maths"]
    line = formai._box_line(box)
    assert line["block"] == "Education 2" and line["block_has"]["School or University*"] == "Kendriya Vidyalaya"


def _box(i, label, section, **kw):
    return {"id": i, "kind": kw.pop("kind", "text"), "label": label, "section": section} | kw


def test_your_jobs_win_in_blocks_the_site_filled():
    # Workday's resume reader made these blocks: a title but no company, a description from the wrong
    # lines, a wrong year, "I currently work here" ticked for a job that ended; your school; an empty block.
    fields = [
        _box("t1", "Job Title*", "Work Experience 1", filled=True, value="Software Engineer"),
        _box("c1", "Company*", "Work Experience 1", required=True),
        _box("cur1", "I currently work here", "Work Experience 1", kind="checkbox", filled=True),
        _box("fm1", "From* Month", "Work Experience 1", kind="date", filled=True, value="6"),
        _box("fy1", "From* Year", "Work Experience 1", kind="date", filled=True, value="2024"),
        _box("d1", "Role Description", "Work Experience 1", kind="textarea", filled=True,
             value="Built Python tools. Wrote DSA problems and editorials."),
        _box("s1", "School or University*", "Education 1", filled=True, value="National Institute of Technology Raipur"),
        _box("s2", "School or University*", "Education 2", filled=True, value="Kendriya Vidyalaya"),
        _box("g2", "Degree*", "Education 2", kind="listbutton", current="Select One", required=True),
        _box("s3", "School or University*", "Education 3", required=True),
    ]
    ask, why = [], {}
    actions, _, _ = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, False, ask=ask, why=why, context=fields)
    got = {a["id"]: a for a in actions}
    assert set(got) == {"c1", "cur1", "fy1", "d1"}                  # the month (6 is 06) and the title are right
    assert got["c1"]["value"] == "Beta Labs"                         # matched by the title: your job 2
    assert got["cur1"]["value"] == "uncheck" and got["fy1"]["value"] == "2025" and got["fy1"]["replace"]
    assert got["d1"]["value"] == "Built Python tools." and got["d1"]["replace"]
    assert [(f["id"], f["block_has"][0][1]) for f in ask] == [("g2", "Kendriya Vidyalaya")]   # Claude knows the school
    assert "remove that block" in why["s3"]                          # an empty extra block: yours to fill or remove
    assert formfill._typed_entry(got["cur1"], {})["value"] == "unticked"
    # once your Profile went in, a box showing something else is your own change: it stays
    edited = [f | {"value": "My own words."} if f["id"] == "d1" else f for f in fields]
    again, _, _ = formfill.plan(edited, PROFILE, [], "", "A", "B", 0.6, False, context=edited,
                                no_replace={("Work Experience 1", "Role Description")})
    assert "d1" not in {a["id"] for a in again}
    # blocks to have: both your jobs, your college, and the school block the site made (it stays)
    assert formfill._blocks_wanted(fields, PROFILE, {"job": 2, "edu": 1, "lang": 1, "web": 0}) == \
        {"job": 2, "edu": 2, "lang": 1, "web": 0}


ADD_ANOTHER = """<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
<div><h3>Work Experience</h3><div id="jobs">
 <div role="group"><div>Work Experience 1</div><fieldset><legend>From*</legend><input></fieldset>
  <fieldset><legend>To*</legend><input></fieldset></div>
 <div role="group"><div>Work Experience 2</div><fieldset><legend>From*</legend><input></fieldset>
  <fieldset><legend>To*</legend><input></fieldset></div></div>
 <button type="button" id="addjob">Add Another</button></div>
<div><h3>Education</h3><div id="edus">
 <div role="group"><div>Education 1</div><fieldset><legend>To (Actual or Expected)</legend><input></fieldset></div>
 <div role="group"><div>Education 2</div><fieldset><legend>To (Actual or Expected)</legend><input></fieldset></div></div>
 <button type="button" id="addedu">Add Another</button></div>
</form><script>
let nj = 2;
document.getElementById('addjob').onclick = () => document.getElementById('jobs').insertAdjacentHTML('beforeend',
  `<div role="group"><div>Work Experience ${++nj}</div><fieldset><legend>From*</legend><input></fieldset></div>`);
document.getElementById('addedu').onclick = () => { document.title = 'EDU ADDED'; };
</script></body></html>"""


@browser_needed
def test_add_another_counts_blocks_and_waits_for_the_page(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "another.html"
    f.write_text(ADD_ANOTHER)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        info = page.evaluate(formfill.ADD_JS)
        assert (info["job"], info["edu"]) == (2, 2)                    # block titles that aren't headings count
        assert sorted(b["kind"] for b in info["buttons"]) == ["edu", "job"]   # past the date parts' legends
        clicks, seen = {}, {}
        want = {"job": 3, "edu": 2}
        assert formfill.add_blocks(page.main_frame, want, clicks, seen) == []   # first look: only looks
        for _ in range(3):
            formfill.add_blocks(page.main_frame, want, clicks, seen)
        assert clicks == {"job": 1} and page.locator("#jobs > div").count() == 3
        assert page.title() == ""                                       # Education already had its blocks
        browser.close()


class FakePage:
    def __init__(self, fail, lands):
        self.fail, self.lands, self.url, self.calls = fail, lands, "about:blank", 0

    def goto(self, url, **kw):
        self.calls += 1
        if self.calls <= self.fail:
            self.url = self.lands
            raise RuntimeError("net::ERR_ABORTED; maybe frame was detached?")
        self.url = url

    def wait_for_timeout(self, ms):
        pass


def test_opening_the_form_survives_a_redirect():
    redirected = FakePage(fail=1, lands="https://site.test/login")
    formfill._open(redirected, "https://site.test/apply")
    assert redirected.calls == 1 and redirected.url == "https://site.test/login"   # carries on with what opened
    blank = FakePage(fail=1, lands="about:blank")
    formfill._open(blank, "https://site.test/apply")
    assert blank.calls == 2 and blank.url == "https://site.test/apply"             # nothing opened: tried again
    stuck = FakePage(fail=5, lands="about:blank")
    formfill._open(stuck, "https://site.test/apply")                                # never raises
    assert stuck.calls == 2
