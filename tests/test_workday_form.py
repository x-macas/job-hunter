"""A page built like a Workday application: address, button drop-downs, a search box that
needs Enter, numbered Work Experience blocks with Month/Year dates, and an Education block."""
import importlib.util
from pathlib import Path

import pytest

from jobhunter import formfill

PROFILE = {
    "full_name": "Ravi Kumar Verma", "email": "ravi@example.com", "phone": "9876543210", "city": "Bhopal",
    "country": "India", "address_line1": "12 Lake Road", "state": "Madhya Pradesh", "postal_code": "462001",
    "phone_type": "Mobile", "phone_code": "India (+91)", "college": "National Institute of Technology, Raipur",
    "degree": "B.Tech, Electronics and Communication Engineering", "degree_level": "Bachelor of Technology, B.Tech",
    "field_of_study": "Electronics and Communication Engineering", "edu_start_year": "2022", "grad_year": "2026",
    "cgpa": "7.1", "form_skills": "C++, Java, React.js, Node.js, SQL, OOP",
    "job1_title": "Data Trainer", "job1_company": "Acme AI", "job1_location": "Remote", "job1_from": "05/2026",
    "job1_to": "", "job1_desc": "Made coding problems.",
    "job2_title": "Software Engineer", "job2_company": "Beta Labs", "job2_location": "", "job2_from": "06/2025",
    "job2_to": "10/2025", "job2_desc": "Built Python tools.",
}

# Like Workday, a cover sits on top of each date box, so a click never reaches the box.
COVERED = """<span style="position:relative;display:inline-block"><input role="spinbutton" aria-label="{0}" id="{1}"
 data-automation-id="dateSection{0}-input"><span style="position:absolute;inset:0"></span></span>"""
DATES = ("""<div><label>{0}</label><div class="dateWrap">""" + COVERED.format("Month", "{1}m")
         + COVERED.format("Year", "{1}y") + "</div></div>")
YEAR = """<div><label>{0}</label><div class="dateWrap">
 <input role="spinbutton" aria-label="Year" id="{1}" data-automation-id="dateSectionYear-input"></div></div>"""


def job_block(n):
    return f"""<div role="group" aria-labelledby="we{n}"><h4 id="we{n}">Work Experience {n}</h4>
 <div><label for="t{n}">Job Title*</label><input id="t{n}"></div>
 <div><label for="c{n}">Company*</label><input id="c{n}"></div>
 <div><label for="l{n}">Location</label><input id="l{n}"></div>
 <div><label><input type="checkbox" id="cur{n}"> I currently work here</label></div>
 {DATES.format("From*", f"f{n}")}
 {DATES.format("To", f"to{n}")}
 <div><label for="d{n}">Role Description</label><textarea id="d{n}"></textarea></div></div>"""


WORKDAY_LIKE = f"""<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
<button type="button" id="languageSelectorButton" data-automation-id="utilityMenuButton" aria-haspopup="listbox">English</button>
<h3>My Information</h3>
<div><label for="a1">Address Line 1*</label><input id="a1"></div>
<div><label for="city">City*</label><input id="city"></div>
<div><label for="st">State*</label><button type="button" id="st" aria-haspopup="listbox">Select One</button></div>
<div><label for="pc">Postal Code*</label><input id="pc"></div>
<div><label for="pdt">Phone Device Type*</label><button type="button" id="pdt" aria-haspopup="listbox">Select One</button></div>
<div><label for="cpc">Country Phone Code*</label><input id="cpc" data-automation-id="searchBox"></div>
<div><label for="pn">Phone Number*</label><input id="pn"></div>
<div><label for="ext">Phone Extension</label><input id="ext"></div>
<h3>Work Experience</h3>
{job_block(1)}
{job_block(2)}
<h3>Education</h3>
<div role="group" aria-labelledby="ed1"><h4 id="ed1">Education 1</h4>
 <div><label for="sch">School or University*</label><input id="sch" data-automation-id="searchBox"></div>
 <div><label for="deg">Degree*</label><button type="button" id="deg" aria-haspopup="listbox">Select One</button></div>
 <div><label for="fos">Field of Study</label><input id="fos" data-automation-id="searchBox"></div>
 <div><label for="gpa">Overall Result (GPA)</label><input id="gpa"></div>
 {YEAR.format("From", "ey1")}
 {YEAR.format("To (Actual or Expected)", "ey2")}
</div>
<div><label for="web">LinkedIn Profile</label><input id="web"></div>
<div><label for="sk">Type to Add Skills</label><input id="sk" data-uxi-widget-type="selectinput"><ul id="skills"></ul></div>
<div data-automation-id="resumeSection"><h3>Resume/CV</h3>
 <div><input type="file" data-automation-id="file-upload-input-ref" id="cvfile"><span>Upload a file (5MB max)</span></div></div>
<button type="submit">Submit</button>
</form>
<script>
const LISTS = {{st: ['Maharashtra', 'Madhya Pradesh', 'Manipur'], pdt: ['Home', 'Mobile', 'Work'],
               deg: ["Bachelor's Degree", "B.E./B.Tech", "Master's Degree"], languageSelectorButton: ['Deutsch']}};
document.querySelectorAll('button[aria-haspopup=listbox]').forEach(b => b.addEventListener('click', () => {{
  const ul = document.createElement('ul'); ul.setAttribute('role', 'listbox');
  LISTS[b.id].forEach(o => {{ const li = document.createElement('li'); li.setAttribute('role', 'option'); li.textContent = o;
    li.addEventListener('click', () => {{ b.textContent = o; ul.remove(); }}); ul.appendChild(li); }});
  document.body.appendChild(ul);
}}));
const PROMPTS = {{cpc: ['India (+91)', 'Indonesia (+62)'], sch: ['National Institute of Technology Raipur', 'NIT Rourkela'],
                 fos: ['Electronics and Communication Engineering', 'Computer Science'],
                 sk: ['C', 'C++', 'C#', 'Java', 'JavaScript', 'Python', 'React', 'Node.js', 'SQL', 'Git']}};
document.querySelectorAll('[data-automation-id=searchBox], [data-uxi-widget-type=selectinput]').forEach(i => i.addEventListener('keydown', e => {{
  if (e.key !== 'Enter') return;
  document.querySelectorAll('.prompt').forEach(x => x.remove());
  const box = document.createElement('div'); box.className = 'prompt';
  const q = i.value.toLowerCase();
  PROMPTS[i.id].filter(o => i.id === 'sk' ? o.toLowerCase().includes(q) : o.toLowerCase().startsWith(q.slice(0, 3))).forEach(o => {{
    const d = document.createElement('div'); d.setAttribute('data-automation-id', 'promptOption'); d.textContent = o;
    d.addEventListener('click', () => {{
      if (i.id === 'sk') {{ const li = document.createElement('li'); li.textContent = o; document.getElementById('skills').appendChild(li); }}
      else i.dataset.picked = o;
      box.remove(); }}); box.appendChild(d); }});
  document.body.appendChild(box);
}}));
</script></body></html>"""


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None
                    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
                    reason="Playwright browser not installed")
def test_workday_like_form(tmp_path):
    from playwright.sync_api import sync_playwright
    page_file = tmp_path / "workday.html"
    page_file.write_text(WORKDAY_LIKE)
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 test")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(page_file.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        assert not any("language" in f["label"].lower() for f in fields)   # the site's own menu: never touched
        by_label = {}
        for f in fields:
            by_label.setdefault(f["label"], f)   # first one with that label
        assert by_label["From* Month"]["section"] == "Work Experience 1"
        assert by_label["State*"]["kind"] == "listbutton" and by_label["From* Month"]["kind"] == "date"
        assert by_label["LinkedIn Profile"]["section"] == ""         # below the blocks, not part of one
        actions, unanswered, _ = formfill.plan(fields, PROFILE, [], "", "Acme", "SDE", 0.6, True, resume)
        filled, missed = formfill.apply_actions(page, fields, actions)
        assert unanswered == []                        # job 2 has no location: left empty, not required
        assert missed == ["Type to Add Skills (couldn't add these, their list doesn't have them: OOP. They're on your resume)"]
        assert page.inner_text("#skills").split("\n") == ["C++", "Java", "React", "Node.js", "SQL"]
        assert page.eval_on_selector("#cvfile", "e => e.files.length") == 1   # "Upload a file" under Resume/CV
        assert page.inner_text("#languageSelectorButton") == "English"
        val = lambda sel: page.input_value(sel)
        assert val("#a1") == "12 Lake Road" and val("#city") == "Bhopal" and val("#pc") == "462001"
        assert page.inner_text("#st") == "Madhya Pradesh" and page.inner_text("#pdt") == "Mobile"
        assert page.eval_on_selector("#cpc", "e => e.dataset.picked") == "India (+91)"
        assert val("#pn") == "9876543210" and val("#ext") == ""
        # job 1 still going: "currently work here" ticked, no end date
        assert val("#t1") == "Data Trainer" and val("#c1") == "Acme AI" and val("#l1") == "Remote"
        assert page.is_checked("#cur1") and val("#f1m") == "05" and val("#f1y") == "2026"
        assert val("#to1m") == "" and val("#d1") == "Made coding problems."
        # job 2 ended
        assert val("#t2") == "Software Engineer" and not page.is_checked("#cur2")
        assert val("#f2m") == "06" and val("#to2m") == "10" and val("#to2y") == "2025" and val("#l2") == ""
        # education
        assert page.eval_on_selector("#sch", "e => e.dataset.picked") == "National Institute of Technology Raipur"
        assert page.inner_text("#deg") == "B.E./B.Tech"
        assert page.eval_on_selector("#fos", "e => e.dataset.picked") == "Electronics and Communication Engineering"
        assert val("#gpa") == "7.1" and val("#ey1") == "2022" and val("#ey2") == "2026"
        assert page.title() != "SUBMITTED"
        browser.close()


def test_chosen_dropdown_is_left_alone():
    # A choice the site made that isn't one of your Profile details stays; your own state is set to yours.
    fields = [{"id": "a", "kind": "listbutton", "label": "Degree*", "current": "Bachelor's Degree"},
              {"id": "b", "kind": "listbutton", "label": "Phone Device Type*", "current": "Select One"},
              {"id": "c", "kind": "listbutton", "label": "State*", "current": "Madhya Pradesh"},
              {"id": "d", "kind": "listbutton", "label": "State*", "current": "Maharashtra"}]
    actions, _, _ = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, False)
    assert [a["id"] for a in actions] == ["b", "d"]


def test_known_box_does_not_borrow_an_unrelated_answer():
    saved = [{"id": 1, "question": "Address of the office you prefer?", "answer": "Pune"}]
    fields = [{"id": "a", "kind": "text", "label": "Address Line 1*", "required": True}]
    actions, unanswered, _ = formfill.plan(fields, {}, saved, "", "A", "B", 0.3, False)
    assert actions == [] and unanswered == ["Address Line 1*"]


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None
                    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
                    reason="Playwright browser not installed")
def test_never_submits_through_dropdowns_or_enter(tmp_path):
    from playwright.sync_api import sync_playwright
    page_file = tmp_path / "trap.html"
    page_file.write_text("""<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
 <div><label for="st">State</label><button id="st" aria-haspopup="listbox">Select One</button></div>
 <div><label for="cc">Country Phone Code</label><input id="cc" role="combobox"></div>
 <div><label for="sb">School or University</label><input id="sb" data-automation-id="searchBox"></div>
 </form></body></html>""")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(page_file.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        assert [f["label"] for f in fields] == ["Country Phone Code", "School or University"]  # submit-type button skipped
        actions, _, _ = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, False)
        formfill.apply_actions(page, fields, actions)      # no options appear: both are cleared and left
        page.wait_for_timeout(300)
        assert page.title() != "SUBMITTED"
        browser.close()


def test_saved_answer_matches_with_the_company_name_in_the_form():
    from jobhunter import answers
    rows = [{"id": 1, "question": "Have you ever been issued a {company} Employee ID or {company} email address?",
             "answer": "No"}]
    q = ("Have you ever been issued a Cisco Employee ID or Cisco email address? This includes individuals who "
         "were Interns, Co-Ops, Temporary, and Contractors at Cisco.*")
    assert answers.best(q, rows, 0.6, "Cisco")[0] is not None
    assert answers.best(q, rows, 0.6)[0] is None         # without the company name it's a weaker match


def test_choice_matching():
    pick = formfill._pick_option
    assert pick("Bachelor's", ["Master's Degree", "Bachelor's Degree", "Bachelor's Degree (Honours)"]) == "Bachelor's Degree"
    assert pick("B.Tech", ["B.Sc", "B.E./B.Tech", "M.Tech"]) == "B.E./B.Tech"
    assert pick("C++", ["C", "C#", "C++"]) == "C++" and pick("C", ["C++", "C#", "C"]) == "C"
    assert pick("India (+91)", ["Indonesia (+62)", "India (+91)"]) == "India (+91)"
    assert pick("I found it on the Acme careers page.", ["Other", "LinkedIn"]) is None
    assert formfill._short_name("National Institute of Technology, Raipur") == "NIT Raipur"
    assert formfill._skill_terms("React.js") == ["React.js", "React"]


# Like Cisco's real form this time: no blocks until you press Add, skill results are checkbox rows,
# the upload box empties itself after taking the file, and a Yes/No question mentions "email address".
EMPTY_SECTIONS = """<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
<fieldset><legend>Have you ever been issued a Acme Employee ID or Acme email address? This includes interns.*</legend>
 <label><input type="radio" name="emp" value="Yes"> Yes</label><label><input type="radio" name="emp" value="No"> No</label></fieldset>
<div><h3>Work Experience</h3><div id="jobs"></div><button type="button" data-automation-id="add-button">Add</button></div>
<div><h3>Education</h3><div id="edus"></div><button type="button" aria-label="Add Education">Add</button></div>
<div><h3>Websites</h3><div id="webs"></div><button type="button">Add</button></div>
<div><label for="sk">Type to Add Skills</label><input id="sk" data-uxi-widget-type="selectinput"><ul id="skills"></ul></div>
<div data-automation-id="attachments-FileUpload"><h3>Resume/CV</h3>
 <input type="file" data-automation-id="file-upload-input-ref" id="cvfile"><span>Upload a file (5MB max)</span>
 <div id="uploaded"></div></div>
<button type="submit">Submit</button>
</form>
<script>
let nj = 0, ne = 0;
const block = (kind, n) => kind === 'job'
  ? `<div role="group" aria-labelledby="w${n}"><h4 id="w${n}">Work Experience ${n}</h4>
     <label for="jt${n}">Job Title*</label><input id="jt${n}"><label for="jc${n}">Company*</label><input id="jc${n}"></div>`
  : `<div role="group" aria-labelledby="e${n}"><h4 id="e${n}">Education ${n}</h4>
     <label for="gpa${n}">Overall Result (GPA)</label><input id="gpa${n}"></div>`;
document.querySelector('[data-automation-id=add-button]').onclick = () => { nj++; document.getElementById('jobs').insertAdjacentHTML('beforeend', block('job', nj)); };
document.querySelector('[aria-label="Add Education"]').onclick = () => { ne++; document.getElementById('edus').insertAdjacentHTML('beforeend', block('edu', ne)); };
document.querySelectorAll('#webs + button').forEach(b => b.onclick = () => { document.title = 'WEBSITE ADDED'; });
const sk = document.getElementById('sk');
sk.addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  document.querySelectorAll('.results').forEach(x => x.remove());
  const res = document.createElement('div'); res.className = 'results';
  ['C++', 'Java', 'JavaScript', 'Python'].filter(o => o.toLowerCase().includes(sk.value.toLowerCase())).forEach(o => {
    res.insertAdjacentHTML('beforeend', `<div><div><input type="checkbox" data-automation-id="checkboxPanel"></div><div>${o}</div></div>`);
  });
  res.addEventListener('click', ev => { const row = ev.target.closest('.results > div');
    if (row) { document.getElementById('skills').insertAdjacentHTML('beforeend', `<li>${row.innerText.trim()}</li>`); } });
  setTimeout(() => sk.parentElement.appendChild(res), 700);      // results come back a bit later
});
document.getElementById('cvfile').addEventListener('change', e => {
  document.getElementById('uploaded').textContent = e.target.files[0].name + ' uploaded';
  e.target.value = '';                                          // Workday empties the box
});
</script></body></html>"""


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None
                    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
                    reason="Playwright browser not installed")
def test_presses_add_and_reads_checkbox_results(tmp_path):
    from playwright.sync_api import sync_playwright
    from jobhunter import answers
    page_file = tmp_path / "empty.html"
    page_file.write_text(EMPTY_SECTIONS)
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 test")
    prof = PROFILE | {"job3_title": "Intern", "job3_company": "Gamma", "job3_from": "01/2025", "job3_to": "02/2025",
                      "form_skills": "C++, Java, Go"}
    saved = [{"id": 1, "question": "Have you ever been issued a {company} Employee ID or {company} email address?",
              "answer": "No"}]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(page_file.as_uri())
        want, clicks = {"job": 3, "edu": 1}, {}
        for _ in range(5):                               # a few looks, like the open window does
            formfill.add_blocks(page, want, clicks)
        assert clicks == {"job": 3, "edu": 1} and page.locator("#jobs h4").count() == 3
        assert page.locator("#edus h4").count() == 1 and page.title() == ""   # Websites' Add never pressed
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        actions, unanswered, _ = formfill.plan(fields, prof, saved, "", "Acme", "SDE", 0.6, True, resume)
        filled, missed = formfill.apply_actions(page, fields, actions)
        assert page.is_checked("input[name=emp][value=No]")               # not mistaken for the Email box
        assert [page.input_value(f"#jt{n}") for n in (1, 2, 3)] == ["Data Trainer", "Software Engineer", "Intern"]
        assert page.input_value("#jc3") == "Gamma" and page.input_value("#gpa1") == "7.1"
        assert page.inner_text("#skills").split("\n") == ["C++", "Java"]
        assert missed == ["Type to Add Skills (couldn't add these, their list doesn't have them: Go. They're on your resume)"]   # the upload counted as done
        assert "Ravi_Kumar_Verma_Resume.pdf uploaded" in page.inner_text("#uploaded")
        assert page.title() == ""
        browser.close()


def test_skills_never_pick_look_alikes():
    """The wrong picks from the real Cisco form (29 Nov) must never happen again."""
    p, t = formfill.pick_skill, formfill._skill_terms
    look_alikes = ["C NMR", "Java 3D", "Python IDLE", "U-SQL", "C++ STL", "PC Operating Systems", "CSS HTML",
                   "Flask-RESTful", "Web Development", "Mongodb Sharding", "Thea Render", "Arduino IDE", "Authentication"]
    for skill in ["C++", "C", "Java", "Python", "SQL", "STL", "Operating Systems", "HTML", "CSS", "Flask",
                  "Full-Stack Web Development", "MongoDB", "Render", "Arduino", "JWT Authentication"]:
        assert p(skill, look_alikes, t(skill)) is None, skill
    right = {"C++": "C++ (Programming Language)", "Java": "Java (Programming Language)", "Firebase": "Google Firebase",
             "SMTP": "Simple Mail Transfer Protocol (SMTP)", "HTML": "HTML5", "Node.js": "Node.js",
             "Object Oriented Programming": "Object-Oriented Programming (OOP)",
             "Data Structures and Algorithms": "Data Structures"}
    for skill, option in right.items():
        assert p(skill, look_alikes + [option], t(skill)) == option, skill


def test_skills_already_there_are_not_added_again():
    fields = [{"id": "s", "kind": "combobox", "label": "Type to Add Skills", "prompt": True,
               "current": "Java (Programming Language), Google Firebase"}]
    actions, _, _ = formfill.plan(fields, {"form_skills": "Java, Firebase, Python"}, [], "", "A", "B", 0.6, False)
    assert actions[0]["kind"] == "skills" and actions[0]["alts"] == ["Python"]


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None
                    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
                    reason="Playwright browser not installed")
def test_phone_without_leading_zero(tmp_path):
    from playwright.sync_api import sync_playwright
    page_file = tmp_path / "phone.html"
    page_file.write_text("""<!doctype html><html><body><form>
 <div><label for="p1">Phone Number*</label><input id="p1" value="09876543210"></div>
 <div><label for="p2">Mobile Number</label><input id="p2" value="+91 98765 43210"></div>
 <div><label for="p3">Phone</label><input id="p3"></div>
 <div><label for="p4">Contact Number</label><input id="p4" value="9123456789"></div>
 <div><label for="p5">WhatsApp</label><input id="p5"></div>
 </form><script>
 // p5 behaves like a box that formats the number its own way when you leave it
 document.getElementById('p5').addEventListener('blur', e => { if (!e.target.value.startsWith('0')) e.target.value = '0' + e.target.value; });
 </script></body></html>""")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(page_file.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        actions, _, _ = formfill.plan(fields, {"phone": "9876543210"}, [], "", "A", "B", 0.6, False)
        _, missed = formfill.apply_actions(page, fields, actions)
        assert page.input_value("#p1") == "9876543210" and page.input_value("#p2") == "9876543210"
        assert page.input_value("#p3") == "9876543210"
        assert page.input_value("#p4") == "9123456789"            # a different number: never changed
        assert missed == ["WhatsApp (the site keeps adding a 0 or +91 in front)"]
        browser.close()


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None
                    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
                    reason="Playwright browser not installed")
def test_other_school_heard_from_and_existing_pills(tmp_path):
    from playwright.sync_api import sync_playwright
    page_file = tmp_path / "round5.html"
    page_file.write_text("""<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
<div><label for="src">How Did You Hear About Us?*</label><button type="button" id="src" aria-haspopup="listbox">Select One</button></div>
<div role="group" aria-labelledby="e1"><h4 id="e1">Education 1</h4>
 <div><label for="sch">School or University*</label><input id="sch" data-automation-id="searchBox"></div></div>
<div><label for="sk">Type to Add Skills</label>
 <ul data-automation-id="selectedItemList"><li role="option" onclick="this.remove(); document.title='PILL REMOVED'">C++ Programming Language</li></ul>
 <input id="sk" data-uxi-widget-type="selectinput"></div>
</form><script>
document.getElementById('src').onclick = e => {
  const ul = document.createElement('ul'); ul.setAttribute('role', 'listbox');
  ['Cisco Jobs Career Site', 'From a Recruiter/Sourcer', 'LinkedIn', 'Word Of Mouth'].forEach(o => {
    const li = document.createElement('li'); li.setAttribute('role', 'option'); li.textContent = o;
    li.onclick = () => { e.target.textContent = o; ul.remove(); }; ul.appendChild(li); });
  document.body.appendChild(ul); };
for (const id of ['sch', 'sk']) document.getElementById(id).addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  document.querySelectorAll('.res').forEach(x => x.remove());
  const q = e.target.value.toLowerCase(), box = document.createElement('div'); box.className = 'res';
  const all = id === 'sch' ? ['Other', 'Oxford University'] : ['C++ Programming Language', 'C++ STL', 'STDs'];
  const hits = all.filter(o => o.toLowerCase().includes(q));
  (hits.length ? hits : ['No Items.']).forEach(o => { const d = document.createElement('div');
    d.setAttribute('data-automation-id', 'promptOption'); d.textContent = o;
    d.onclick = () => { e.target.dataset.picked = (e.target.dataset.picked || '') + o + ';'; box.remove();
      if (id === 'sk') document.querySelector('[data-automation-id=selectedItemList]')
        .insertAdjacentHTML('beforeend', `<li role="option">${o}</li>`); };      // a pill, like Workday
    box.appendChild(d); });
  document.body.appendChild(box); });
</script></body></html>""")
    prof = {"college": "National Institute of Technology, Raipur", "form_skills": "C++, C++ STL"}
    saved = [{"id": 1, "question": "How did you hear about this job?", "answer": "I found it on the {company} careers page."}]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(page_file.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        actions, _, _ = formfill.plan(fields, prof, saved, "", "Cisco", "SDE", 0.6, False)
        formfill.apply_actions(page, fields, actions)
        assert page.inner_text("#src") == "Cisco Jobs Career Site"
        assert page.eval_on_selector("#sch", "e => e.dataset.picked") == "Other;"     # not in their list
        assert page.eval_on_selector("#sk", "e => e.dataset.picked") == "C++ STL;"    # C++ was already there
        assert page.title() == ""                                                    # the pill was never clicked
        browser.close()


def test_school_only_ever_your_own():
    names = formfill._school_names({"college": "National Institute of Technology, Raipur"})
    assert formfill._school_search_words(names) == ["Raipur", "National Institute of Technology"]
    near_misses = ["Raipur Institute of Technology", "Government Engineering College Raipur",
                   "National Institute of Technology Rourkela", "National Institute of Technology"]
    assert formfill.pick_school(names, near_misses) is None
    assert formfill.pick_school(names, near_misses + ["NIT Raipur"]) == "NIT Raipur"
    # what you wrote for job sites comes first
    mine = formfill._school_names({"college": "National Institute of Technology, Raipur",
                                   "college_alts": "NIT Raipur (Chhattisgarh)"})
    assert mine[0] == "NIT Raipur (Chhattisgarh)"
    assert formfill.pick_school(mine, ["NIT Raipur (Chhattisgarh)"]) == "NIT Raipur (Chhattisgarh)"


def _row(title, attrs):
    return (f'<div class="flex flex-col"><p class="text-sm">{title}</p>'
            f'<div class="outline rounded w-full"><input class="w-full" {attrs}></div></div>')


MAGICPIN_LIKE = ("""<!doctype html><html><body><div role="dialog"><p>PLEASE ADD BELOW DETAILS</p><div class="grid">"""
                 + _row("First Name", 'type="text" name="group276" placeholder="YOUR FIRST NAME"')
                 + _row("Last Name", 'type="text" name="group272" placeholder="YOUR LAST NAME"')
                 + _row("Email", 'type="email" name="group276_One" placeholder="your@email.com"')
                 + _row("Phone Number", 'type="tel" name="group272_One" placeholder="XXXXXXXXXX"')
                 + _row("Current CTC", 'type="number" name="group276_Two" placeholder="XXXXXX"')
                 + _row("Expected CTC", 'type="number" name="group272_Two" placeholder="XXXXXXX"')
                 + _row("Notice Period", 'type="text" name="group276_Three" placeholder="Enter Notice Period"')
                 + _row("Location", 'type="text" name="group276_Three" placeholder="Enter your current Location"')
                 + _row("Education", 'type="text" name="group276_Three" placeholder="Enter your Education Qualification"')
                 + """</div></div></body></html>""")


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None
                    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
                    reason="Playwright browser not installed")
def test_labels_from_text_above_the_box(tmp_path):
    from playwright.sync_api import sync_playwright
    page_file = tmp_path / "magicpin.html"
    page_file.write_text(MAGICPIN_LIKE)
    prof = {"full_name": "Ravi Kumar Verma", "email": "ravi@example.com", "phone": "9876543210", "city": "Bhopal",
            "notice_period": "Immediate", "degree": "B.Tech, Electronics and Communication Engineering"}
    saved = [{"id": 1, "question": "What is your expected CTC?", "answer": "10 LPA or more, open to talk"}]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(page_file.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        assert [f["label"] for f in fields] == ["First Name", "Last Name", "Email", "Phone Number", "Current CTC",
                                                "Expected CTC", "Notice Period", "Location", "Education"]
        actions, unanswered, _ = formfill.plan(fields, prof, saved, "", "Magicpin", "SDE-1", 0.6, False)
        formfill.apply_actions(page, fields, actions)
        vals = page.eval_on_selector_all("input", "els => els.map(e => e.value)")
        assert vals == ["Ravi Kumar", "Verma", "ravi@example.com", "9876543210", "", "", "Immediate", "Bhopal",
                        "B.Tech, Electronics and Communication Engineering"]
        assert "Expected CTC (this box takes only a number)" in unanswered
        browser.close()


def test_cover_letter_goes_into_general_attachments_box(tmp_path):
    cover = tmp_path / "cover.pdf"
    cover.write_bytes(b"%PDF cover")
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF resume")
    taleo = [{"id": "r", "kind": "file", "label": "ResumeUploadInputFile Your CV is full of valuable information"},
             {"id": "a1", "kind": "file", "label": "Select a file AttachedFilesBlock uploadedFile Attachments"},
             {"id": "a2", "kind": "file", "label": "Select a file AttachedFilesBlock uploadedFile Attachments"}]
    actions, _, _ = formfill.plan(taleo, PROFILE, [], "", "A", "B", 0.6, True, resume, cover)
    files = {a["id"]: a["from"] for a in actions if a["kind"] == "file"}
    assert files == {"r": "resume", "a1": "cover letter file"}       # one copy only
    # Already attached on an earlier look (the page reloaded): not again
    actions, _, _ = formfill.plan(taleo, PROFILE, [], "", "A", "B", 0.6, True, resume, cover, cover_done=True)
    assert {a["id"] for a in actions if a["kind"] == "file"} == {"r"}
    # The form has its own cover letter box: that one gets it, the general box stays empty
    own = taleo + [{"id": "c", "kind": "file", "label": "Cover letter"}]
    actions, _, _ = formfill.plan(own, PROFILE, [], "", "A", "B", 0.6, True, resume, cover)
    assert {a["id"]: a["from"] for a in actions if a["kind"] == "file"} == {"r": "resume", "c": "cover letter file"}
    # The only upload box on the page and no resume box: it still gets the resume, not the cover letter
    actions, _, _ = formfill.plan([taleo[1]], PROFILE, [], "", "A", "B", 0.6, True, resume, cover)
    assert [a["from"] for a in actions if a["kind"] == "file"] == ["resume"]
    # A box for one certain paper is never used for the cover letter
    actions, _, _ = formfill.plan([taleo[0], {"id": "t", "kind": "file", "label": "Attach your transcript"}],
                                  PROFILE, [], "", "A", "B", 0.6, True, resume, cover)
    assert {a["id"] for a in actions if a["kind"] == "file"} == {"r"}
    # No cover letter made: nothing goes in the general box
    actions, _, _ = formfill.plan(taleo, PROFILE, [], "", "A", "B", 0.6, True, resume, None)
    assert {a["id"] for a in actions if a["kind"] == "file"} == {"r"}


WORKDAY_RESUME_BOX = {"id": "w", "kind": "file", "multiple": True,
                      "label": "Upload a file (5MB max)* attachments FileUpload formField Resume/CV"}


def _files(actions):
    return [(a["id"], a["from"], [x["from"] for x in a.get("also") or []]) for a in actions if a["kind"] == "file"]


def test_no_cover_letter_box_then_it_goes_next_to_the_resume(tmp_path):
    """Workday's My Experience page: one Resume/CV box that takes many files, no cover letter box."""
    cover = tmp_path / "cover.pdf"
    cover.write_bytes(b"%PDF cover")
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF resume")
    box = [WORKDAY_RESUME_BOX]

    def run(fields=box, **k):
        k.setdefault("resume_shown", True)
        return _files(formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, True, resume, cover, **k)[0])

    # The resume is already listed there (from the first page): the cover letter is added on its own
    assert run() == [("w", "cover letter file", [])]
    # Nothing in yet: both go in together, so neither one takes the other's place
    acts = formfill.plan(box, PROFILE, [], "", "A", "B", 0.6, True, resume, cover)[0]
    assert _files(acts) == [("w", "resume", ["cover letter file"])]
    assert acts[0]["also"][0]["file_name"] == "Ravi_Kumar_Verma_Cover_Letter.pdf"
    # Already added, or switched off in Settings: not again
    assert run(cover_done=True) == []
    assert run(cover_with_resume=False) == []
    # A box for one file only (Greenhouse's Resume/CV "Attach"): the cover letter would replace the resume
    single = [WORKDAY_RESUME_BOX | {"multiple": False}]
    assert run(single) == []
    assert run(single, resume_shown=False) == [("w", "resume", [])]
    green = [{"id": "g", "kind": "file", "multiple": False, "label": "Resume/CV Attach resume"}]
    assert run(green) == []
    # Workday's first page (it reads the resume to fill the form): never the cover letter
    autofill = [{"id": "u", "kind": "file", "multiple": True, "label": "Upload either DOC, DOCX, HTML, PDF, or "
                 "TXT file types (5MB max) resumeUpload formField applyFlowAutoFillPage"}]
    assert run(autofill, resume_shown=False) == [("u", "resume", [])]
    # The form has its own cover letter box, or a general Attachments box: the cover letter goes there instead
    own = box + [{"id": "c", "kind": "file", "label": "Cover letter"}]
    assert run(own, resume_shown=False) == [("w", "resume", []), ("c", "cover letter file", [])]
    general = box + [{"id": "a", "kind": "file", "label": "Select a file AttachedFilesBlock uploadedFile Attachments"}]
    assert run(general, resume_shown=False) == [("w", "resume", []), ("a", "cover letter file", [])]
    # No cover letter made: nothing extra
    acts = formfill.plan(box, PROFILE, [], "", "A", "B", 0.6, True, resume, None, resume_shown=True)[0]
    assert _files(acts) == []


MANY_FILES_PAGE = """<!doctype html><html><body><main>
<div data-automation-id="attachments-FileUpload"><h3>Resume/CV</h3>
  <input type="file" id="attachments" multiple></div>
<section><h3>Your photo</h3><label for="one">Photo</label><input type="file" id="one"></section>
<ul id="listed"></ul>
<div id="wd" data-automation-id="attachments-FileUpload"><h3>Resume/CV</h3>
  <input type="file" id="wd-attachments" multiple></div>
<script>
// Like Workday: each file is taken, listed by name, and the box is emptied again
document.getElementById('wd-attachments').addEventListener('change', e => {
  for (const f of e.target.files) { const li = document.createElement('li'); li.textContent = f.name;
    document.getElementById('listed').appendChild(li); }
  e.target.value = '';
});
</script></main></body></html>"""


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None
                    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
                    reason="Playwright browser not installed")
def test_cover_letter_next_to_resume_in_a_real_browser(tmp_path):
    from playwright.sync_api import sync_playwright
    page_file = tmp_path / "many.html"
    page_file.write_text(MANY_FILES_PAGE)
    cover = tmp_path / "cover.pdf"
    cover.write_bytes(b"%PDF cover")
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF resume")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(page_file.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        files = [f for f in fields if f["kind"] == "file"]
        assert [f["multiple"] for f in files] == [True, False, True]
        assert "attachments" in files[0]["label"] and "Resume/CV" in files[0]["label"]
        # A plain box for many files: resume and cover letter together, both stay in it
        actions = formfill.plan(files[:2], PROFILE, [], "", "A", "B", 0.6, True, resume, cover)[0]
        filled, missed = formfill.apply_actions(page, fields, actions)
        assert missed == []
        assert page.eval_on_selector("#attachments", "e => [...e.files].map(f => f.name)") == [
            "Ravi_Kumar_Verma_Resume.pdf", "Ravi_Kumar_Verma_Cover_Letter.pdf"]
        assert page.eval_on_selector("#one", "e => e.files.length") == 0          # the photo box: left alone
        # Workday-like box, resume already listed from the first page: the cover letter joins it
        page.evaluate("document.getElementById('listed').innerHTML = '<li>Ravi_Kumar_Verma_Resume.pdf</li>'")
        actions = formfill.plan(files[2:], PROFILE, [], "", "A", "B", 0.6, True, resume, cover,
                                resume_done=True, resume_shown=True)[0]
        filled, missed = formfill.apply_actions(page, fields, actions)
        assert missed == []
        assert page.inner_text("#listed").split("\n") == ["Ravi_Kumar_Verma_Resume.pdf",
                                                          "Ravi_Kumar_Verma_Cover_Letter.pdf"]
        browser.close()


def test_resume_already_attached_then_cover_letter_goes_in_attachments(tmp_path):
    """Taleo's later page has only an Attachments box, and the resume is already in it."""
    cover = tmp_path / "cover.pdf"
    cover.write_bytes(b"%PDF cover")
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF resume")
    fields = [{"id": "a", "kind": "file", "label": "Select a file AttachedFilesBlock uploadedFile Attachments"},
              {"id": "k", "kind": "checkbox", "label": "AttachedFilesBlock j id id34pc9:0:resumeselectionid"}]
    assert formfill._lists_attached_file(fields)
    assert not formfill._lists_attached_file(fields[:1])
    actions, _, _ = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, True, resume, cover, resume_done=True)
    assert [(a["id"], a["from"]) for a in actions if a["kind"] == "file"] == [("a", "cover letter file")]
    # Both already in: nothing more is attached
    actions, _, _ = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, True, resume, cover,
                                  resume_done=True, cover_done=True)
    assert not [a for a in actions if a["kind"] == "file"]
