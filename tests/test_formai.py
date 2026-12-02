"""Claude filling the boxes the rules can't: what is sent, what is refused, and how answers are checked."""
import importlib.util
from pathlib import Path

import pytest

from jobhunter import formai, formfill
from test_workday_form import PROFILE

JOB = {"title": "SDE", "company": "Acme", "location": "Pune", "description": "Build things."}


def test_never_sent_to_claude():
    no = ["Valid Pan Card Only *", "Aadhaar number", "Passport Number", "Date of Birth*", "Bank account number",
          "Search jobs", "Keywords", "Referral employee name", "Signature", "loginPassword"]
    for label in no:
        assert not formai.askable({"kind": "text", "label": label}), label
    assert formai.askable({"kind": "checkbox", "label": "I am over 18"})           # Claude may tick this
    assert not formai.askable({"kind": "checkbox", "label": "Accept performance cookies"})   # never cookies
    assert not formai.askable({"kind": "file", "label": "Resume"})
    for label in ["Why do you want to join Acme?", "Total years of experience", "Preferred work location"]:
        assert formai.askable({"kind": "text", "label": label}), label


def test_planner_hands_over_only_unknown_boxes():
    fields = [{"id": "a", "kind": "text", "label": "Email*"},
              {"id": "b", "kind": "text", "label": "Total years of experience in Python"},
              {"id": "c", "kind": "select", "label": "Preferred shift", "options": ["Select", "Day", "Night"]},
              {"id": "d", "kind": "text", "label": "Phone Extension"},              # left empty on purpose
              {"id": "e", "kind": "text", "label": "Password*"},
              {"id": "f", "kind": "text", "label": "Enter website. This input is for robots only, do not enter if you're human."},
              {"id": "g", "kind": "checkbox", "label": "Performance cookies"}]
    ask = []
    actions, _, _ = formfill.plan(fields, PROFILE, [], "", "A", "B", 0.6, False, ask=ask)
    assert [a["id"] for a in actions] == ["a"]
    assert [f["id"] for f in ask] == ["b", "c"]


def test_answers_are_checked(monkeypatch):
    boxes = [{"id": "s", "kind": "select", "label": "Preferred shift", "options": ["Select", "Day", "Night"]},
             {"id": "n", "kind": "text", "label": "Years of experience", "itype": "number"},
             {"id": "t", "kind": "textarea", "label": "Why Acme?"},
             {"id": "l", "kind": "listbutton", "label": "Notice", "options": ["Immediate", "30 days"]},
             {"id": "p", "kind": "text", "label": "PAN number"}]
    sent = {}

    def fake(system, prompt, schema, model, timeout):
        sent["prompt"], sent["model"] = prompt, model
        return {"answers": [{"id": "s", "value": "Day shift"}, {"id": "n", "value": "about 1"},
                            {"id": "t", "value": "I like what Acme builds. " * 200},
                            {"id": "l", "value": "Immediately", "alts": ["Immediate"]},
                            {"id": "p", "value": "ABCDE1234F"}, {"id": "zz", "value": "not asked"}]}
    monkeypatch.setattr(formai.ai, "ask_json", fake)
    monkeypatch.setattr(formai, "_facts", lambda conn, job, s: "facts")
    got = formai.ask(None, JOB, {"form_ai_model": "haiku"}, boxes)
    assert sent["model"] == "haiku" and "PAN number" not in sent["prompt"]      # never asked
    assert set(got) == {"s", "n", "t", "l"}                                     # "zz" was never asked about
    acts = {b["id"]: formai.to_action(b, *got[b["id"]], formfill._pick_option) for b in boxes if b["id"] in got}
    assert acts["s"] is None                       # "Day shift" isn't one of the choices exactly: nothing picked
    assert acts["n"] is None                       # not a number
    assert len(acts["t"]["value"]) == formai.LONG_MAX
    assert acts["l"]["value"] == "Immediate" and acts["l"]["from"] == "Claude"


PAGE = """<!doctype html><html><body><form onsubmit="document.title='SUBMITTED'; return false;">
<div><label for="why">Why do you want to join?</label><textarea id="why"></textarea></div>
<div><label for="done">Years of experience</label><input id="done" value="1"></div>
<div><label for="sh">Preferred shift*</label><button type="button" id="sh" aria-haspopup="listbox">Select One</button></div>
<fieldset><legend>Open to night shifts?</legend><label><input type="radio" name="ns" value="y"> Yes</label>
 <label><input type="radio" name="ns" value="n"> No</label></fieldset>
<button type="submit">Submit</button></form>
<script>
document.getElementById('sh').addEventListener('click', e => {
  const ul = document.createElement('ul'); ul.setAttribute('role', 'listbox');
  ['Day', 'Night'].forEach(o => { const li = document.createElement('li'); li.setAttribute('role', 'option');
    li.textContent = o; li.addEventListener('click', () => { e.target.textContent = o; ul.remove(); }); ul.appendChild(li); });
  document.body.appendChild(ul);
});
</script></body></html>"""


@pytest.mark.skipif(importlib.util.find_spec("playwright") is None
                    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
                    reason="Playwright browser not installed")
def test_claude_answers_go_in_and_are_marked(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "p.html"
    f.write_text(PAGE)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        fields = {x["label"]: x for x in page.evaluate(formfill.READ_FIELDS_JS, "jh1x")}
        frame = page.main_frame
        assert formfill._still_empty(frame, fields["Years of experience"]) is None     # already has a value
        shift = formfill._still_empty(frame, fields["Preferred shift*"])
        assert shift["options"] == ["Day", "Night"]                                    # read by opening the list
        answers = {fields["Why do you want to join?"]["id"]: ("I like the work.", []),
                   shift["id"]: ("Day", []), fields["Open to night shifts?"]["id"]: ("No", [])}
        boxes = [fields["Why do you want to join?"], shift, fields["Open to night shifts?"]]
        acts = [a for b in boxes if (a := formai.to_action(b, *answers[b["id"]], formfill._pick_option))]
        page.evaluate("() => document.querySelectorAll('[role=listbox]').forEach(x => x.remove())")
        n, missed = formfill.apply_actions(frame, boxes, acts)
        assert missed == [] and n == 3
        page.evaluate(formfill.MARK_JS, [a["id"] for a in acts])
        assert page.input_value("#why") == "I like the work." and page.inner_text("#sh") == "Day"
        assert page.is_checked("input[value=n]")
        assert "solid" in page.eval_on_selector("#why", "e => e.style.outline")
        assert page.title() != "SUBMITTED"
        browser.close()
