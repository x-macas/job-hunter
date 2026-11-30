"""A page built like Avature (Macquarie's careers site): Select2 drop-downs whose choices load only
after the box opens, a sticky header, and Experience / Education blocks without numbers."""
import importlib.util
from pathlib import Path

import pytest

from jobhunter import formfill
from test_workday_form import PROFILE

SAVED = [{"id": 1, "question": "Are you currently employed at {company}?", "answer": "No"},
         {"id": 2, "question": "Language", "answer": "English"},
         {"id": 3, "question": "Written level", "answer": "Fluent"}]


def s2(fid, label, required=False):
    star = '<span aria-hidden="true"> *</span>' if required else ""
    return f"""<div class="fieldSpec{' isRequired' if required else ''}">
 <label for="{fid}">{label}{star}<span class="sr">Select an option</span></label>
 <div><select id="{fid}" name="{fid}" class="select2-hidden-accessible" tabindex="-1"
   style="position:absolute;clip:rect(0 0 0 0);width:1px;height:1px;overflow:hidden"><option></option></select><span
   class="select2 select2-container"><span class="selection"><span class="select2-selection" role="combobox" tabindex="0"><span
   class="select2-selection__rendered"><span class="select2-selection__placeholder">Select an option</span></span></span></span></span></div></div>"""


AVATURE_LIKE = f"""<!doctype html><html><body style="margin:0">
<div style="position:fixed;top:0;left:0;right:0;height:90px;background:#ccc;z-index:5">Site header</div>
<form onsubmit="document.title='SUBMITTED'; return false;" style="padding-top:100px">
<div><label for="em">Email *</label><input id="em"></div>
{s2("emp", "Are you currently employed at Macquarie Group?", True)}
<fieldset><legend>Experience</legend>
 <div><label for="co">Company *</label><input id="co"></div>
 <div><label for="pt">Position title *</label><input id="pt"></div>
 <div><label for="cur">Is current position? *</label><select id="cur"><option>Select an option</option><option>Yes</option><option>No</option></select></div>
 <div><label for="sd">Start date *</label><input id="sd"></div>
</fieldset>
<fieldset><legend>Education</legend>
 {s2("poe", "Place of education")}
 <div><label for="deg">Degree</label><input id="deg"></div>
 <div><label for="esd">Start date</label><input id="esd"></div>
 <div><label for="eed">End date</label><input id="eed"></div>
</fieldset>
{s2("lang", "Language")}
<div><label for="wl">Written level</label><select id="wl"><option>Select an option</option><option>Basic</option><option>Fluent</option></select></div>
{s2("sub", "Application Sub Source", True)}
<div style="height:1500px"></div>
<button type="submit">Submit</button>
</form>
<script>
const LISTS = {{emp: ['Yes', 'No'], poe: ['National Institute of Technology Raipur', 'Other'],
               lang: ['Afrikaans', 'English', 'Hindi'], sub: ['LinkedIn', 'Macquarie Careers Website', 'Referral']}};
document.querySelectorAll('.select2-selection').forEach(box => {{
  const sel = box.closest('div').querySelector('select');
  const open = () => {{
    document.querySelectorAll('.select2-container--open').forEach(x => x.remove());
    const drop = document.createElement('span'); drop.className = 'select2-container select2-container--open';
    drop.innerHTML = '<span class="select2-search"><input class="select2-search__field"></span><ul class="select2-results__options">' +
                     '<li class="select2-results__option select2-results__message">Searching...</li></ul>';
    document.body.appendChild(drop);
    const ul = drop.querySelector('ul'), field = drop.querySelector('input');
    const show = () => setTimeout(() => {{            // choices "load" a moment after opening
      ul.innerHTML = '';
      LISTS[sel.id].filter(o => o.toLowerCase().includes(field.value.toLowerCase())).forEach(o => {{
        const li = document.createElement('li'); li.className = 'select2-results__option'; li.setAttribute('role', 'option');
        li.textContent = o;
        li.addEventListener('click', () => {{
          sel.innerHTML = '<option value="' + o + '" selected>' + o + '</option>';
          box.querySelector('.select2-selection__rendered').textContent = o; drop.remove(); }});
        ul.appendChild(li); }});
    }}, 300);
    field.addEventListener('input', show); show();
  }};
  box.addEventListener('click', open);
  box.addEventListener('keydown', e => {{ if (e.key === ' ' || e.key === 'Enter') open(); }});
}});
</script></body></html>"""


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None
                    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
                    reason="Playwright browser not installed")
def test_avature_like_form(tmp_path):
    from playwright.sync_api import sync_playwright
    page_file = tmp_path / "avature.html"
    page_file.write_text(AVATURE_LIKE)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(page_file.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        by_label = {f["label"]: f for f in fields}
        assert by_label["Are you currently employed at Macquarie Group? *"]["kind"] == "select2"
        assert by_label["Are you currently employed at Macquarie Group? *"]["required"]
        assert by_label["Place of education"]["kind"] == "select2"          # "Select an option" dropped
        actions, unanswered, _ = formfill.plan(fields, PROFILE, SAVED, "", "Macquarie", "SDE", 0.6, True)
        filled, missed = formfill.apply_actions(page, fields, actions)
        assert unanswered == [] and missed == []
        shown = lambda fid: page.inner_text(f"#{fid} + .select2-container .select2-selection__rendered")
        assert shown("emp") == "No" and page.input_value("#emp") == "No"
        assert shown("poe") == "National Institute of Technology Raipur"     # found by typing in its search box
        assert shown("lang") == "English" and page.input_value("#wl") == "Fluent"
        assert shown("sub") == "Macquarie Careers Website"                   # how you heard: their careers site
        # Experience and Education blocks without numbers: job 1 and your college
        val = page.input_value
        assert val("#co") == "Acme AI" and val("#pt") == "Data Trainer" and val("#cur") == "Yes"
        assert val("#sd") == "05/2026"
        assert val("#deg") == "B.Tech, Electronics and Communication Engineering"
        assert val("#esd") == "2022" and val("#eed") == "2026"
        assert page.title() != "SUBMITTED"
        browser.close()


def test_loose_blocks_dont_touch_other_boxes():
    """'Start date' with no Company / Degree box before it is not guessed into a block."""
    fields = [{"id": "a", "kind": "text", "label": "Start date", "section": ""},
              {"id": "b", "kind": "text", "label": "City", "section": ""}]
    actions, _, _ = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, False)
    assert {a["id"]: a["value"] for a in actions} == {"b": "Bhopal"}
