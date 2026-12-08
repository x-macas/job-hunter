"""Skills a site's list doesn't have (Uniphore, 8 Dec): other names of the same skill, then (Settings) a
wider skill that's true for you. Never a look-alike like 'Processing (Java)' for Java."""

import importlib.util
import json
from pathlib import Path

import pytest

from jobhunter import formai, formfill

browser_needed = pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None
    or not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium*")),
    reason="Playwright browser not installed")


def test_java_is_never_processing():
    p, names = formfill.pick_skill, formfill._skill_names
    assert p("Java", ["Processing (Java)", "JavaFX", "Jython (Java)"], names("Java")) is None
    assert p("Java", ["Processing (Java)", "Java (Programming Language)"], names("Java")) == "Java (Programming Language)"
    # a short name in brackets still counts when it really is short for the rest
    assert p("SQL", ["U-SQL", "Structured Query Language (SQL)"], names("SQL")) == "Structured Query Language (SQL)"
    assert p("JWT", ["JSON Web Token (JWT)"], names("JWT")) == "JSON Web Token (JWT)"
    assert formfill._is_short_for("OOP", "Object-Oriented Programming")
    assert not formfill._is_short_for("Java", "Processing") and not formfill._is_short_for("Java", "JavaFX")


def test_other_names_are_matched_exactly():
    named = formfill._is_named
    assert named("Payment Gateways", "Payment Gateway") and named("Firebase", "Google Firebase")
    assert named("JSON Web Token", "JSON Web Token (JWT)") and named("JWT", "JSON Web Token (JWT)")
    assert not named("CSS Framework", "CSS") and not named("Web Hosting", "Web Hosting Services")
    assert not named("Payment Gateways", "Razor Files") and not named("", "Anything")


def test_claude_is_asked_once_per_skill(monkeypatch):
    calls = []

    def fake(system, prompt, schema, model="sonnet", timeout=0):
        calls.append(prompt)
        return {"skills": [
            {"skill": "Razorpay", "same": ["Razorpay", "Razor Pay"], "wider": ["Payment Gateways", "Programming"]},
            {"skill": "JWT Authentication", "same": ["JSON Web Token", "JWT"], "wider": ["Authentication"]},
            {"skill": "Not asked", "same": ["Something"]}]}
    monkeypatch.setattr(formfill.ai, "ask_json", fake)
    got = formai.skill_names(["Razorpay", "JWT Authentication"], {"form_ai_model": "haiku"})
    assert got["Razorpay"]["same"] == ["Razor Pay"]                 # not the skill itself
    assert got["Razorpay"]["wider"] == ["Payment Gateways"]         # never a single general word
    assert got["JWT Authentication"]["same"] == ["JSON Web Token", "JWT"]
    assert "Not asked" not in got and len(calls) == 1
    assert formai.SKILL_NAMES_FILE.stat().st_mode & 0o777 == 0o600
    again = formai.skill_names(["Razorpay", "JWT Authentication"], {})
    assert again == got and len(calls) == 1                          # kept: not asked again
    assert formai.skill_names(["Netlify"], {}, ask=False) == {} and len(calls) == 1   # only what it knows
    formai.skill_names(["Razorpay", "Vite"], {})
    assert len(calls) == 2 and "Vite" in calls[1] and "Razorpay" not in calls[1]


# A Workday skills box like Uniphore's: the search shows close entries from their own list, never what
# you typed, so a skill that isn't in their list can't go in as your own.
NO_ECHO_PAGE = """<!doctype html><html><head><style>
 .pop { position: absolute; left: 10px; top: 300px; width: 700px; background: #fff; border: 1px solid #999; }
 [data-automation-id=menuItem] { display: block; width: 680px; padding: 4px; }
</style></head><body><form onsubmit="document.title='SUBMITTED'; return false;">
<div data-automation-id="formField-skills"><label for="sk">Type to Add Skills</label>
 <div data-automation-id="multiSelectContainer"><div data-automation-id="multiselectInputContainer">
  <ul data-automation-id="selectedItemList" role="listbox" aria-label="items selected" id="sk-picks"></ul>
  <input id="sk" data-uxi-widget-type="selectinput"></div></div></div>
<button type="submit">Submit</button></form>
<script>
const SEARCH = {
  'java': ['Processing (Java)', 'Java (Programming Language)', 'JavaFX'],
  'css': ['CSS', 'CSS Framework', 'CSS HTML'],
  'full-stack web development': ['Web Development', 'Java Full Stack Development', 'Full Stack Development'],
  'full-stack web': ['Web Development', 'Full Stack Development'],
  'full stack development': ['Full Stack Development', 'Java Full Stack Development'],
  'razorpay': ['Razor Files', 'ASP.NET Razor', 'Razor Cutting'],
  'payment gateways': ['Payment Gateways', 'Payment Gateway Integration'],
  'tailwind css': ['CSS Animations', 'CSS Framework', 'CSS Grids'],
  'css framework': ['CSS Framework', 'Blueprint CSS Framework'],
  'radix ui': ['Radian6', 'Radio Link'],
  'user authentication': ['User Authentication', 'Authentication Tools'],
};
let layer = null;
const close = () => { if (layer) { layer.remove(); layer = null; } };
const picks = document.getElementById('sk-picks');
const pill = o => `<li role="presentation"><div role="option" data-automation-id="selectedItem" ` +
  `aria-label="${o}, press delete to clear value."><p data-automation-id="promptOption" data-automation-label="${o}">${o}</p></div></li>`;
const show = items => {
  close();
  layer = document.createElement('div');
  layer.className = 'pop'; layer.setAttribute('data-popper-placement', 'bottom');
  const list = document.createElement('div');
  list.setAttribute('data-automation-id', 'activeListContainer'); list.setAttribute('role', 'listbox');
  if (!items.length) list.innerHTML = '<div data-automation-id="promptOption">No Items.</div>';
  items.forEach(o => {
    const on = !!picks.querySelector(`[data-automation-label="${o}"]`);
    const row = document.createElement('div');
    row.setAttribute('role', 'option'); row.setAttribute('data-automation-id', 'menuItem');
    row.setAttribute('aria-selected', String(on));
    row.innerHTML = `<div data-automation-id="promptLeafNode"><input type="checkbox" ${on ? 'checked' : ''}>` +
      `<div data-automation-id="promptOption" data-automation-label="${o}">${o}</div></div>`;
    row.addEventListener('click', e => {
      if (!e.target.closest('[data-automation-id=promptOption]') && e.target.type !== 'checkbox') return;
      const have = picks.querySelector(`[data-automation-label="${o}"]`);
      if (have) have.closest('li').remove(); else picks.insertAdjacentHTML('beforeend', pill(o));
      row.setAttribute('aria-selected', String(!have)); row.querySelector('input').checked = !have;
    });
    list.appendChild(row);
  });
  layer.appendChild(list); document.body.appendChild(layer);
};
const box = document.getElementById('sk');
box.addEventListener('keydown', e => {
  if (e.key !== 'Enter') return;
  show(SEARCH[box.value.trim().toLowerCase()] || []);
});
document.addEventListener('keydown', e => { if (e.key === 'Escape') close(); }, true);
</script></body></html>"""

MORE = {"Full-Stack Web Development": {"same": ["Full Stack Development"], "wider": ["Web Development"]},
        "Razorpay": {"same": [], "wider": ["Payment Gateways"]},
        "Radix UI": {"same": [], "wider": []},
        "Tailwind CSS": {"same": ["Tailwind"], "wider": ["CSS Framework"]},
        "JWT Authentication": {"same": ["JSON Web Token"], "wider": ["User Authentication"]},
        "Firebase Authentication": {"same": [], "wider": ["User Authentication"]}}


def fake_names(cache: dict, asked: list):
    """Like formai.skill_names: names it knows, and (ask=True) Claude's names for the rest."""
    def names(skills, ask=True):
        if ask:
            asked.extend(s for s in skills if s not in cache)
            cache.update({s: MORE[s] for s in skills if s in MORE})
        return {s: cache[s] for s in skills if s in cache}
    return names


@browser_needed
@pytest.mark.parametrize("wider", [True, False])
def test_skills_not_in_their_list_go_in_by_other_names(tmp_path, monkeypatch, wider):
    from playwright.sync_api import sync_playwright
    asked = []
    monkeypatch.setattr(formfill, "SKILL_HELP", [fake_names({}, asked)])
    monkeypatch.setattr(formfill, "SKILL_WIDER", [wider])
    f = tmp_path / "noecho.html"
    f.write_text(NO_ECHO_PAGE)
    prof = {"form_skills": "Java, Full-Stack Web Development, Razorpay, Radix UI, Tailwind CSS, CSS"}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        actions, _, _ = formfill.plan(fields, prof, [], "", "Acme", "SDE", 0.6, False)
        n, missed = formfill.apply_actions(page.main_frame, fields, actions)
        pills = page.eval_on_selector_all("#sk-picks [data-automation-label]",
                                          "els => els.map(e => e.getAttribute('data-automation-label'))")
        sk = next(a for a in actions if a["kind"] == "skills")
        assert asked == ["Full-Stack Web Development", "Razorpay", "Radix UI", "Tailwind CSS"]
        if wider:
            assert pills == ["Java (Programming Language)", "CSS", "Full Stack Development", "Payment Gateways",
                             "CSS Framework"]
            assert sk["picked"] == ("Java (as Java (Programming Language)), CSS, Full-Stack Web Development (as "
                                    "Full Stack Development), Razorpay (as Payment Gateways), Tailwind CSS (as CSS Framework)")
            assert missed == ["Type to Add Skills (couldn't add these, their list doesn't have them: Radix UI. "
                              "They're on your resume)"]
        else:
            assert pills == ["Java (Programming Language)", "CSS", "Full Stack Development"]
            assert "Razorpay, Radix UI, Tailwind CSS." in missed[0]
        assert "Processing (Java)" not in pills and "Web Development" not in pills       # never a look-alike
        assert formfill._typed_entry(sk, {})["value"] == sk["picked"]                  # the whole list is kept
        assert page.title() != "SUBMITTED"
        browser.close()


@browser_needed
def test_known_other_names_are_tried_right_away(tmp_path, monkeypatch):
    """Names Claude gave before are tried as soon as a skill isn't found (you see it go in), and a name
    already in the box covers the next skill too (no second pill, no second search)."""
    from playwright.sync_api import sync_playwright
    asked = []
    cache = {s: MORE[s] for s in ("Razorpay", "JWT Authentication", "Firebase Authentication")}
    monkeypatch.setattr(formfill, "SKILL_HELP", [fake_names(cache, asked)])
    f = tmp_path / "noecho.html"
    f.write_text(NO_ECHO_PAGE)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        prof = {"form_skills": "Razorpay, Java, JWT Authentication, Firebase Authentication"}
        actions, _, _ = formfill.plan(fields, prof, [], "", "Acme", "SDE", 0.6, False)
        n, missed = formfill.apply_actions(page.main_frame, fields, actions)
        pills = page.eval_on_selector_all("#sk-picks [data-automation-label]",
                                          "els => els.map(e => e.getAttribute('data-automation-label'))")
        sk = next(a for a in actions if a["kind"] == "skills")
        assert sk["picked"] == ("Razorpay (as Payment Gateways), Java (as Java (Programming Language)), "
                                "JWT Authentication (as User Authentication), Firebase Authentication (as User Authentication)")
        assert pills == ["Payment Gateways", "Java (Programming Language)", "User Authentication"]
        assert missed == [] and asked == []                  # all known: Claude wasn't asked again
        browser.close()


def pointed_page(with_box: bool) -> str:
    """A Workday skills list where the first result (the one the keyboard is on) says aria-selected
    without being chosen, like Uniphore's (8 Dec): the filler thought those skills were already in."""
    tick = "`<input type=\"checkbox\" ${on ? 'checked' : ''}>`" if with_box else "''"
    return NO_ECHO_PAGE.replace("""    row.setAttribute('aria-selected', String(on));
    row.innerHTML = `<div data-automation-id="promptLeafNode"><input type="checkbox" ${on ? 'checked' : ''}>` +""",
                                f"""    row.setAttribute('aria-selected', String(on || list.children.length === 0));
    row.innerHTML = `<div data-automation-id="promptLeafNode">` + {tick} +""").replace(
        "row.setAttribute('aria-selected', String(!have)); row.querySelector('input').checked = !have;",
        "row.setAttribute('aria-selected', String(!have)); if (row.querySelector('input')) row.querySelector('input').checked = !have;")


@browser_needed
@pytest.mark.parametrize("with_box", [True, False])
def test_a_pointed_at_choice_is_still_clicked(tmp_path, monkeypatch, with_box):
    from playwright.sync_api import sync_playwright
    html = pointed_page(with_box)
    assert "list.children.length === 0" in html
    f = tmp_path / "pointed.html"
    f.write_text(html)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(f.as_uri())
        fields = page.evaluate(formfill.READ_FIELDS_JS, "jh1x")
        actions, _, _ = formfill.plan(fields, {"form_skills": "Java, CSS"}, [], "", "Acme", "SDE", 0.6, False)
        formfill.PICK_LOG.clear()
        n, missed = formfill.apply_actions(page.main_frame, fields, actions)
        pills = lambda: page.eval_on_selector_all("#sk-picks [data-automation-label]",
                                                  "els => els.map(e => e.getAttribute('data-automation-label'))")
        assert pills() == ["Java (Programming Language)", "CSS"] and missed == []
        assert [p["how"] for p in formfill.PICK_LOG] == ["click", "click"]
        # already in the box: never clicked again (that would take it off)
        sk = next(a for a in actions if a["kind"] == "skills")
        formfill.PICK_LOG.clear()
        added, _ = formfill._add_skills(page.main_frame, page.locator(f'[data-jh="{sk["id"]}"]'), ["Java"], True)
        assert added == ["Java"] and pills() == ["Java (Programming Language)", "CSS"]
        assert [p["how"] for p in formfill.PICK_LOG] == ["was there"]
        browser.close()
