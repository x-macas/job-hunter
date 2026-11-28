"""Fill a job's application form in a separate browser. You check it and click Submit.

    python -m jobhunter.formfill <job id>     # what the "Fill the form for me" button runs

Safety (security rule 7):
- A separate, empty browser profile (data/browser-profile): no saved logins, no
  cookies from your normal browser.
- It NEVER clicks Submit or Apply. It types into boxes, picks options, attaches
  your resume, then leaves the window open for you.
- While the window is open it looks again every 2 seconds, so boxes that show up
  later (after you press Apply, or on the next step) get filled too. Each box is
  filled once: what you type or clear is never changed.
- Consent boxes ("I agree to the privacy policy") are left for you to tick.
- Passwords, captchas and hidden boxes are never touched.
- The page is untrusted: we only read the labels of its boxes, nothing on the
  page is run as an instruction.

How a box is filled, in order:
1. Your Profile (name, email, phone, links, college, CTC, notice period...).
2. Your saved Answers, when the question is close enough (Settings).
3. The cover note, for a "cover letter" box. If the form wants a cover letter
   file, the note is made into a PDF (coverfile.py) and attached.
Anything else is left empty and listed on the Apply page, so you can save an
answer for next time.
"""

import fcntl
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from . import answers as answer_bank
from .config import DATA_DIR, PROJECT_DIR, RESUME_PATH, write_private_file

PROFILE_DIR = DATA_DIR / "browser-profile"
LOCK = DATA_DIR / "formfill.lock"
LOG = DATA_DIR / "formfill.log"
PAGES_DIR = DATA_DIR / "formfill-pages"   # form layouts seen (labels only)
WAIT_FOR_YOU = 45 * 60  # seconds the window stays open for you before the helper quits
LOOK_EVERY_MS = 2000    # how often it looks for new boxes while the window is open
LABEL_MAX = 300

# (pattern on the box's label, where the value comes from). First match wins.
PROFILE_RULES = [
    (r"\bfirst\s*name|\bgiven\s*name", "first_name"),
    (r"\bmiddle\s*name", "middle_name"),
    (r"\blast\s*name|\bsurname|\bfamily\s*name", "last_name"),
    (r"^\s*(full\s*)?name\s*\*?\s*$|\byour\s+name\b|\bfull\s*name|\blegal\s*name", "full_name"),
    (r"e-?mail", "email"),
    (r"country\s*phone\s*code|phone\s*country|country\s*(calling\s*|dial(l?ing)?\s*)?code|dial(l?ing)?\s*code",
     "phone_code"),
    (r"phone\s*(device\s*)?type|type\s+of\s+phone|device\s*type", "phone_type"),
    (r"\bextension\b", "none"),              # a phone extension box: leave it empty
    (r"phone|mobile|contact\s*number|whatsapp", "phone"),
    (r"address\s*line\s*2|address\s*2\b", "address_line2"),
    (r"address\s*line\s*1|address\s*1\b|street|^\s*(home\s*|current\s*|postal\s*|residential\s*)?address\s*\*?\s*$",
     "address_line1"),
    (r"postal|zip|pin\s*code|pincode|post\s*code", "postal_code"),
    (r"linked\s*in", "linkedin_url"),
    (r"git\s*hub", "github_url"),
    (r"social\s*network|web\s*links|links?\s+to\s+(see\s+)?(some\s+of\s+)?your\s+work", "github_url"),
    (r"portfolio|personal\s*(web)?site|^\s*website", "portfolio_url"),
    (r"expected\s*(ctc|salary|compensation|pay)|salary\s*expectation|desired\s*(salary|pay)", "expected_ctc"),
    (r"current\s*(ctc|salary|compensation|pay)", "current_ctc"),
    (r"notice\s*period|when\s+can\s+you\s+(start|join)|earliest\s+(start|joining)", "notice_period"),
    (r"relocat", "relocate"),
    (r"graduation\s*(year|date)|year\s*of\s*(passing|graduation)|passing\s*year", "grad_year"),
    (r"\bc?gpa\b|\bcgpa\b", "cgpa"),
    (r"college|university|school\s*name|institut", "college"),
    (r"field\s*of\s*study|major|branch|discipline|speciali[sz]ation", "field_of_study"),
    (r"degree|qualification", "degree"),
    (r"current\s*(company|employer|organi[sz]ation)", "current_company"),
    (r"country(?!.*(citizen|passport|nationality))", "country"),
    (r"^\s*state\b|state\s*/\s*province|province|^\s*region\b", "state"),
    (r"current\s*(city|location)|^\s*(city|town|location)\b\s*\*?\s*$|where\s+do\s+you\s+live|^\s*location\b", "city"),
]

# Inside a "Work Experience 2" block: (pattern, part of job 2). First match wins.
JOB_RULES = [
    (r"description|responsibilit|what\s+you\s+did|summary|duties", "desc"),
    (r"currently\s+work|current(ly)?\s+(job|role|employ)|still\s+work|i\s+work\s+here", "current"),
    (r"title|position|designation|role\b", "title"),
    (r"company|employer|organi[sz]ation", "company"),
    (r"location|city|place", "location"),
    (r"^\s*(from|start)|start\s*date|date\s*from", "from"),
    (r"^\s*(to|end)\b|end\s*date|date\s*to", "to"),
]
# Inside an "Education 1" block.
EDU_RULES = [
    (r"school|university|college|institut", "college"),
    (r"field\s*of\s*study|major|branch|discipline|speciali[sz]ation", "field_of_study"),
    (r"degree|qualification", "degree"),
    (r"gpa|grade|overall\s*result|percentage|score|marks", "cgpa"),
    (r"^\s*(from|start)|first\s*year|start\s*(date|year)", "edu_start_year"),
    (r"^\s*(to|end)\b|last\s*year|end\s*(date|year)|graduat|expected", "grad_year"),
]
SECTION = re.compile(r"(work\s*experience|employment(\s*history)?|experience|education)\D{0,3}(\d+)", re.I)
DATE_PART = re.compile(r"\b(month|year|mm|yyyy)\b", re.I)
PLACEHOLDER = re.compile(r"^\s*(select(\s+one)?|choose(\s+one)?|please\s+select|--+|\.\.\.)?\s*\.{0,3}\s*$", re.I)
NEVER = re.compile(r"password|captcha|verification\s*code|otp\b|signature", re.I)
CONSENT = re.compile(r"\bi\s+(agree|accept|consent|confirm|acknowledge|certify)|privacy\s*policy|terms|consent", re.I)
RESUME = re.compile(r"resume|\bcv\b|curriculum", re.I)
COVER = re.compile(r"cover\s*letter|cover\s*note|motivation", re.I)


def status() -> dict:
    if importlib.util.find_spec("playwright") is None:
        return {"ready": False, "why": "The form filler needs Playwright. Run: .venv/bin/pip install -r requirements.txt"}
    if not any(Path.home().joinpath(".cache/ms-playwright").glob("chromium-*")):
        return {"ready": False, "why": "The form filler needs its browser. Run: .venv/bin/python -m playwright install chromium"}
    return {"ready": True, "why": ""}


def busy() -> bool:
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def start(job_id: int) -> None:
    log = open(LOG, "a")
    subprocess.Popen([sys.executable, "-B", "-m", "jobhunter.formfill", str(int(job_id))], cwd=PROJECT_DIR,
                     stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


# ---------- deciding what goes in each box (no browser needed) ----------

def profile_values(prof: dict) -> dict:
    v = {k: (prof.get(k) or "").strip() for k in
         ("full_name", "email", "phone", "linkedin_url", "github_url", "portfolio_url", "expected_ctc",
          "current_ctc", "notice_period", "relocate", "grad_year", "cgpa", "college", "degree", "city",
          "current_company", "country", "address_line1", "address_line2", "state", "postal_code",
          "phone_type", "phone_code", "degree_level", "field_of_study", "edu_start_year")}
    v["none"] = ""
    parts = v["full_name"].split()
    # Two boxes: "A B C" -> first "A B", last "C". With a middle name box: "A" / "B" / "C".
    v["first_name"] = " ".join(parts[:-1]) if len(parts) > 1 else (parts[0] if parts else "")
    v["last_name"] = parts[-1] if len(parts) > 1 else ""
    v["middle_name"] = " ".join(parts[1:-1]) if len(parts) > 2 else ""
    v["first_only"] = parts[0] if parts else ""
    return v


def upload_name(full_name: str, what: str) -> str:
    """The file name the company sees: 'Ravi_Verma_Resume.pdf', not 'resume.pdf' or 'job-12.pdf'."""
    base = re.sub(r"[^A-Za-z0-9]+", "_", full_name or "").strip("_")
    return f"{base}_{what}.pdf" if base else f"{what}.pdf"


def _pick_option(answer: str, options: list[str]) -> str | None:
    """The option that matches an answer: 'Yes, anywhere' picks 'Yes'."""
    a = answer.strip().lower()
    if not a or not options:
        return None
    for o in options:
        if o.strip().lower() == a:
            return o
    first = re.match(r"(yes|no)\b", a)
    if first:
        for o in options:
            if re.match(rf"{first.group(1)}\b", o.strip().lower()):
                return o
    best, score = None, 0.0
    for o in options:
        sc = answer_bank.similarity(answer, o)
        if sc > score:
            best, score = o, sc
    return best if score >= 0.6 else None


SKIP = object()   # a box left alone on purpose (not a question we failed to answer)


def _degree_alts(pv: dict) -> list[str]:
    """Words to look for in a degree list: your 'Degree level' words, then the full degree."""
    words = [w.strip() for w in pv.get("degree_level", "").split(",") if w.strip()]
    return words + ([pv["degree"]] if pv.get("degree") else [])


def _date_part(raw: str, label: str) -> str:
    """'06/2026' for a box labelled 'From Month' is '06', for 'From Year' it's '2026'."""
    part = DATE_PART.search(label)
    if not part or "/" not in raw:
        return raw
    month, year = raw.split("/", 1)
    return month if part.group(1).lower() in ("month", "mm") else year


def _section_value(sec, label: str, prof: dict, pv: dict):
    """What goes in a box inside a numbered block ('Work Experience 2', 'Education 1').
    Returns (value, key) with value None when the Profile doesn't have it, None when the box
    isn't one we know, or SKIP to leave the box alone."""
    n = int(sec.group(3))
    if sec.group(1).lower().startswith("edu"):
        key = next((k for p, k in EDU_RULES if re.search(p, label, re.I)), None)
        if key is None:
            return None
        if n != 1:
            return SKIP                   # only one college is in the Profile
        if key in ("edu_start_year", "grad_year") and DATE_PART.search(label) and \
                DATE_PART.search(label).group(1).lower() in ("month", "mm"):
            return SKIP                   # the Profile has years only
        return (pv.get(key) or None, key)
    key = next((k for p, k in JOB_RULES if re.search(p, label, re.I)), None)
    job = {k: (prof.get(f"job{n}_{k}") or "").strip() for k in ("title", "company", "location", "from", "to", "desc")}
    if key is None:
        return None
    if not job["title"]:
        return SKIP                       # no such job in the Profile: leave this block to you
    still_there = not job["to"]
    if key == "current":
        return ("Yes", key) if still_there else SKIP
    if key == "to" and still_there:
        return SKIP
    if key in ("from", "to"):
        return (_date_part(job[key], label) if job[key] else None, key)
    return (job[key] or None, key)


def plan(fields: list[dict], prof: dict, saved, cover_note: str, company: str, role: str,
         min_score: float, have_resume: bool, resume_path=None,
         cover_file=None) -> tuple[list[dict], list[str], list[str]]:
    """fields: [{id, label, kind, options, required}] read from the page.
    Returns (actions, unanswered questions, boxes left for you on purpose)."""
    pv = profile_values(prof)
    if any(re.search(r"\bmiddle\s*name", f.get("label") or "", re.I) for f in fields):
        pv["first_name"] = pv["first_only"]    # the middle name goes in its own box
    actions, unanswered, left = [], [], []
    for f in fields:
        label = " ".join((f.get("label") or "").split())[:LABEL_MAX]
        kind = f.get("kind", "text")
        if not label or NEVER.search(label):
            continue
        if kind == "file":
            if RESUME.search(label) and have_resume:
                actions.append({"id": f["id"], "kind": "file", "value": str(resume_path or RESUME_PATH),
                                "from": "resume", "label": label,
                                "file_name": upload_name(prof.get("full_name", ""), "Resume")})
            elif COVER.search(label) and cover_file:
                actions.append({"id": f["id"], "kind": "file", "value": str(cover_file),
                                "from": "cover letter file", "label": label,
                                "file_name": upload_name(prof.get("full_name", ""), "Cover_Letter")})
            elif f.get("required"):
                unanswered.append(label)
            continue
        if kind == "checkbox" and CONSENT.search(label):
            left.append(label)
            continue
        if kind == "listbutton" and not PLACEHOLDER.match(f.get("current") or ""):
            continue                                  # a choice is already made: leave it
        value, source, alts, rule = None, None, None, None
        if kind == "textarea" and COVER.search(label):
            value, source = (cover_note or None), "cover note"
        sec = SECTION.search(f.get("section") or "")
        got = None
        if value is None and sec:
            got = _section_value(sec, label, prof, pv)
            if got is SKIP:
                continue
            if got is not None:
                value, source, key = got[0], f"{sec.group(1).lower()} {sec.group(3)}", got[1]
                if key == "degree" and value:
                    alts = _degree_alts(pv)
        if value is None and got is None:
            for pattern, key in PROFILE_RULES:
                if re.search(pattern, label, re.I):
                    if key == "none":
                        value = SKIP
                        break
                    rule = pattern
                    value, source = (pv.get(key) or None), "profile"
                    if key == "degree":
                        alts = _degree_alts(pv)
                    break
            if value is SKIP:
                continue
        if value is None and got is None:
            row, _score = answer_bank.best(label, saved, min_score)
            # A box we know (like "Address line 1") only takes a saved answer to the same kind of question.
            if row is not None and (rule is None or re.search(rule, row["question"], re.I)):
                value, source = answer_bank.fill(row["answer"], company, role), f"answer #{row['id']}"
        if value is None:
            if f.get("required") or kind in ("textarea", "select", "radio", "listbutton"):
                unanswered.append(label)
            continue
        alts = alts or [value]
        if kind in ("combobox", "listbutton"):     # the choices only show up after a click
            actions.append({"id": f["id"], "kind": kind, "value": value, "alts": alts, "from": source, "label": label})
            continue
        if kind in ("select", "radio"):
            option = next((o for a in alts if (o := _pick_option(a, f.get("options") or []))), None)
            if option is None:
                unanswered.append(label)
                continue
            value = option
        elif kind == "checkbox":
            if not re.match(r"\s*yes\b", value, re.I):
                continue
            value = "check"
        actions.append({"id": f["id"], "kind": kind, "value": value, "from": source, "label": label})
    return actions, list(dict.fromkeys(unanswered)), list(dict.fromkeys(left))


# ---------- the browser part ----------

# Runs inside the page: list the visible boxes with their labels. Read only, plus a
# data-jh attribute on each box so we can find it again.
READ_FIELDS_JS = r"""
(prefix) => {
  const out = [];
  const seen = new Set();
  const text = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length) &&
                        getComputedStyle(el).visibility !== 'hidden';
  const WEAK = /^(attach|upload|browse|choose( a)? file|select|select\.\.\.|type your response|start typing\.*)?\s*[*✱]?$/i;
  // The question text for a box: its own label first, else the nearest container's label.
  // Climb only while the container holds no other box, so we never borrow another question's label.
  const BOXES = 'input:not([type=hidden]), select, textarea, button[aria-haspopup="listbox"]';
  const others = (p, el) => [...p.querySelectorAll(BOXES)]
    .some(x => x !== el && !(el.type === 'radio' && x.type === 'radio' && x.name === el.name));
  const near = el => {
    let p = el.parentElement;
    for (let i = 0; i < 7 && p && !others(p, el); i++, p = p.parentElement) {
      for (const l of p.querySelectorAll('legend, label, .application-label, [class*="label"], [class*="question-title"]')) {
        if (l.contains(el) || l.querySelector('input, select, textarea')) continue;
        const tgt = l.htmlFor && document.getElementById(l.htmlFor);
        if (tgt && tgt.matches('input[type=radio], input[type=checkbox]')) continue;   // an option's own label
        const t = text(l);
        if (t && !WEAK.test(t)) return t;
      }
    }
    return '';
  };
  const labelOf = el => {
    let t = '';
    if (el.labels && el.labels.length) t = text(el.labels[0]);
    if (!t && el.getAttribute('aria-label')) t = el.getAttribute('aria-label');
    const by = el.getAttribute('aria-labelledby');
    if (!t && by) t = by.split(/\s+/).map(id => text(document.getElementById(id))).join(' ').trim();
    if (!t || WEAK.test(t)) t = near(el) || t;
    if (!t || WEAK.test(t)) t = (t + ' ' + (el.id || el.getAttribute('name') || '').replace(/[_-]+/g, ' ')).trim();
    if (!t) t = el.getAttribute('placeholder') || '';
    if (DATE.test(t)) { const g = groupLabel(el); if (g) t = g + ' ' + t; }   // "Month" -> "From Month"
    return t;
  };
  // A date split into Month / Year boxes: the label of the whole date ("From", "To").
  const DATE = /^(month|year|day|mm|yyyy|dd)\s*[*✱]?$/i;
  const groupLabel = el => {
    let p = el.parentElement;
    for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
      for (const l of p.querySelectorAll('legend, label')) {
        if (l.contains(el) || l.querySelector('input, select, textarea')) continue;
        const t = text(l);
        if (t && !DATE.test(t) && !WEAK.test(t)) return t;
      }
    }
    return '';
  };
  // A numbered block the box sits in, like "Work Experience 2" or "Education 1".
  const SECTION = /(work\s*experience|employment|experience|education)\D{0,3}\d+/i;
  const sectionOf = el => {
    let p = el.parentElement;
    for (let i = 0; i < 12 && p; i++, p = p.parentElement) {
      const by = p.getAttribute('aria-labelledby');
      const named = by ? by.split(/\s+/).map(id => text(document.getElementById(id))).join(' ') : '';
      if (SECTION.test(named)) return named.match(SECTION)[0];
      // A heading counts only for a container that holds just one numbered block (not the whole page).
      const hs = [...p.querySelectorAll('h1, h2, h3, h4, h5, h6, [role=heading], legend')].filter(h => SECTION.test(text(h)));
      if (hs.length > 1) return '';
      if (hs.length === 1 && (hs[0].compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING))
        return text(hs[0]).match(SECTION)[0];
    }
    return '';
  };
  let n = 0;
  for (const el of document.querySelectorAll('input, textarea, select, button[aria-haspopup="listbox"]')) {
    // A drop-down made of a button and a pop-up list (Workday and others)
    // ...but never a button that would send its form when clicked.
    if (el.tagName === 'BUTTON' && el.type === 'submit' && el.form) continue;
    const type = el.tagName === 'BUTTON' ? 'listbutton' : (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'password'].includes(type)) continue;
    if (type !== 'file' && !visible(el)) continue;
    if (el.disabled || el.readOnly) continue;
    // Each box is looked at once. Boxes that show up later (after you press Apply,
    // or on the next step) are picked up by a later look.
    if (el.hasAttribute('data-jh-seen')) continue;
    el.setAttribute('data-jh-seen', '1');
    if (type === 'radio') {
      const key = 'r:' + el.name;
      if (seen.has(key)) continue;
      seen.add(key);
      const group = [...document.querySelectorAll('input[type=radio]')].filter(r => r.name === el.name);
      group.forEach(r => r.setAttribute('data-jh-seen', '1'));
      const set = el.closest('fieldset');
      const q = (set ? text(set.querySelector('legend')) : '') || near(el);
      const id = prefix + (n++);
      group.forEach((r, i) => r.setAttribute('data-jh', id + '-' + i));
      out.push({id, kind: 'radio', label: q, required: group.some(r => r.required),
                options: group.map(r => text(r.closest('label')) || (r.labels && r.labels.length ? text(r.labels[0]) : r.value))});
      continue;
    }
    const id = prefix + (n++);
    el.setAttribute('data-jh', id);
    const auto = el.getAttribute('data-automation-id') || '';
    const combo = el.getAttribute('role') === 'combobox' || el.getAttribute('aria-autocomplete') === 'list' ||
                  auto === 'searchBox';
    const date = el.getAttribute('role') === 'spinbutton' || /dateSection/i.test(auto);
    const kind = type === 'listbutton' ? 'listbutton' : el.tagName === 'SELECT' ? 'select' :
                 el.tagName === 'TEXTAREA' ? 'textarea' : (type === 'checkbox' ? 'checkbox' : type === 'file' ? 'file' :
                 combo ? 'combobox' : date ? 'date' : 'text');
    let label = labelOf(el);
    if (kind === 'file') label = (label + ' ' + (el.id || '') + ' ' + (el.getAttribute('name') || '')).replace(/[_-]+/g, ' ').trim();
    out.push({id, kind, label, required: el.required || el.getAttribute('aria-required') === 'true' || /[*✱]\s*$/.test(label),
              options: el.tagName === 'SELECT' ? [...el.options].map(o => text(o)).filter(Boolean) : [],
              current: kind === 'listbutton' ? text(el) : '', section: sectionOf(el),
              auto: auto.slice(0, 80), role: el.getAttribute('role') || ''});
  }
  return out;
}
"""


OPTIONS = '[role="option"]:visible, [data-automation-id="promptOption"]:visible'


def _choose(frame, alts: list[str]):
    """Click the option that matches one of the answers, in order. Returns True if one was clicked."""
    options = frame.locator(OPTIONS)
    texts = [t.strip() for t in options.all_inner_texts()][:200]
    for a in alts:
        pick = _pick_option(a, texts)
        if pick is not None:
            options.nth(texts.index(pick)).click(timeout=3000)
            return True
    return False


# Blocks any form submit on the page for 2 seconds. Used around the one key press that could
# send a form (Enter in a search box), so the filler can never submit an application.
NO_SUBMIT_JS = """() => {
  const stop = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  window.addEventListener('submit', stop, true);
  setTimeout(() => window.removeEventListener('submit', stop, true), 2000);
}"""


def _combobox(frame, box, alts: list[str], enter_ok: bool = False) -> bool:
    """A custom drop-down you type into: type the answer, then click an option only if its text
    really matches. Workday's search boxes show choices only after Enter (enter_ok); Enter is
    pressed only there, with form submits blocked. If nothing matches, the box is cleared."""
    for value in alts:
        box.click(timeout=3000)
        box.fill(value[:60], timeout=3000)
        frame.wait_for_timeout(600)
        if enter_ok and not frame.locator(OPTIONS).count():
            frame.evaluate(NO_SUBMIT_JS)
            box.press("Enter")
            frame.wait_for_timeout(1200)
        if _choose(frame, [value] + alts):
            return True
        box.fill("", timeout=2000)
    box.press("Escape")
    return False


def _listbutton(frame, box, alts: list[str]) -> bool:
    """A drop-down that is a button: open it, click the matching option, or close it again."""
    frame.evaluate(NO_SUBMIT_JS)
    box.click(timeout=3000)
    frame.wait_for_timeout(700)
    if _choose(frame, alts):
        return True
    box.press("Escape")
    return False


def apply_actions(frame, fields: list[dict], actions: list[dict]) -> tuple[int, list[str]]:
    """Returns (boxes filled, questions that couldn't be filled after all)."""
    by_id = {f["id"]: f for f in fields}
    done, missed = 0, []
    for a in actions:
        try:
            if a["kind"] in ("combobox", "listbutton"):
                box = frame.locator(f'[data-jh="{a["id"]}"]')
                alts = a.get("alts") or [a["value"]]
                ok = (_combobox(frame, box, alts, enter_ok=by_id[a["id"]].get("auto") == "searchBox")
                      if a["kind"] == "combobox" else _listbutton(frame, box, alts))
                if ok:
                    done += 1
                else:
                    missed.append(a["label"])
                continue
            if a["kind"] == "radio":
                idx = by_id[a["id"]]["options"].index(a["value"])
                frame.locator(f'[data-jh="{a["id"]}-{idx}"]').check(timeout=3000)
            else:
                box = frame.locator(f'[data-jh="{a["id"]}"]')
                if a["kind"] == "file":
                    path = Path(a["value"])
                    box.set_input_files({"name": a.get("file_name") or path.name, "mimeType": "application/pdf",
                                         "buffer": path.read_bytes()}, timeout=5000)
                    frame.wait_for_timeout(300)
                    if not box.evaluate("e => e.files.length"):     # check it really went in
                        raise RuntimeError("file not attached")
                elif a["kind"] == "select":
                    box.select_option(label=a["value"], timeout=3000)
                elif a["kind"] == "checkbox":
                    box.check(timeout=3000)
                elif box.input_value(timeout=2000).strip():   # never overwrite what's there
                    pass
                elif a["kind"] == "date":                      # date parts want real key presses
                    box.click(timeout=3000)
                    box.press_sequentially(a["value"], delay=60, timeout=5000)
                else:
                    box.fill(a["value"], timeout=3000)
            done += 1
        except Exception:  # one odd box must not stop the rest
            if a.get("label"):
                missed.append(a["label"])
            continue
    return done, missed


def form_url(job) -> str:
    """Go straight to the form where the job board has a separate form page."""
    url = job["apply_url"] if (job["apply_url"] or "").startswith("https://") else job["url"]
    if job["source"] == "lever" and not url.rstrip("/").endswith("/apply"):
        return url.rstrip("/") + "/apply"
    if job["source"] == "ashby" and not url.rstrip("/").endswith("/application"):
        return url.rstrip("/") + "/application"
    return url


def run(job_id: int) -> str:
    from playwright.sync_api import sync_playwright

    from . import cover, profile_store, settings_store, tailor
    from .config import DB_PATH, make_private_dirs
    from .db import connect
    make_private_dirs()
    conn = connect(DB_PATH)
    job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if job is None:
        return "No such job."
    url = form_url(job)
    if not url.startswith("https://"):
        return "The job link isn't a normal https link, so the form wasn't opened."
    s = settings_store.get_all(conn)
    prof = profile_store.get_all(conn)
    saved = answer_bank.all_answers(conn)
    note = cover.get(conn, job_id) or cover.usual(conn, job)
    cover_file, cover_problem = None, ""
    if note:
        from . import coverfile
        try:
            cover_file = coverfile.make(job_id, note, prof.get("full_name") or "")
        except tailor.TailorError as e:
            cover_problem = f" Cover letter file not made: {e}"
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    PROFILE_DIR.chmod(0o700)
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(PROFILE_DIR), headless=False, accept_downloads=False,
                                                    viewport=None)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        resume = tailor.resume_for(job_id)
        totals = {"filled": 0, "looks": 0}
        unanswered, left, attached, not_attached, seen_boxes = [], [], [], [], []

        def look() -> int:
            """Fill the boxes that are new since the last look. Returns how many got filled."""
            totals["looks"] += 1
            got = 0
            for pg in [p for p in ctx.pages if not p.is_closed()]:
                for frame in pg.frames:   # some forms sit inside a frame (Greenhouse on a company site)
                    try:
                        fields = frame.evaluate(READ_FIELDS_JS, f"jh{totals['looks']}x")
                    except Exception:
                        continue
                    if not fields:
                        continue
                    seen_boxes.extend({k: f.get(k) for k in ("label", "kind", "section", "auto", "role", "required")}
                                      | {"page": pg.url.split("?")[0][:200]} for f in fields)
                    actions, un, lf = plan(fields, prof, saved, note, job["company"], job["title"],
                                           s["answer_match_min"] / 100, resume.exists(), resume, cover_file)
                    n, missed = apply_actions(frame, fields, actions)
                    got += n
                    for a in actions:
                        if a["kind"] == "file":
                            (not_attached if a["label"] in missed else attached).append(a["file_name"])
                    unanswered.extend(un + missed)
                    left.extend(lf)
                    for a in actions:
                        if a["from"].startswith("answer #"):
                            answer_bank.mark_used(conn, int(a["from"][8:]))
            totals["filled"] += got
            if len(seen_boxes) != totals.get("saved", 0):
                # The form's layout (box names and types, never what's in them), to improve the filler later.
                totals["saved"] = len(seen_boxes)
                PAGES_DIR.mkdir(parents=True, exist_ok=True)
                PAGES_DIR.chmod(0o700)
                write_private_file(PAGES_DIR / f"job-{int(job_id)}.json",
                                   json.dumps(seen_boxes[-400:], indent=1).encode())
            return got

        def note_it() -> str:
            filled, ticks = totals["filled"], list(dict.fromkeys(left))
            msg = (f"Filled {filled} boxes (last at {time.strftime('%d %b, %I:%M %p')})."
                   + (f" Attached: {', '.join(dict.fromkeys(attached))}." if attached else "")
                   + (f" Couldn't attach {', '.join(dict.fromkeys(not_attached))}: attach it yourself."
                      if not_attached else "")
                   + (f" Tick these yourself: {'; '.join(ticks[:5])}." if ticks else "")
                   + cover_problem
                   + (" If the page has an Apply button, press it in that window: the boxes get filled "
                      "as soon as they show up." if filled < 3 else ""))
            cover.put(conn, job_id, "\n".join(dict.fromkeys(unanswered)), "unanswered")
            cover.put(conn, job_id, msg, "fill_log")
            return msg

        look()
        msg = note_it()
        # Leave the window for you, and keep filling boxes that show up later (after you press
        # Apply, or on the next step). It never presses anything. Quits when you close the window.
        deadline = time.time() + WAIT_FOR_YOU
        while time.time() < deadline:
            open_pages = [p for p in ctx.pages if not p.is_closed()]
            if not open_pages:
                break
            try:
                open_pages[0].wait_for_timeout(LOOK_EVERY_MS)
            except Exception:
                break
            if look():
                msg = note_it()
        try:
            ctx.close()
        except Exception:
            pass
    conn.close()
    return msg


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not argv[1].isdigit():
        print(__doc__)
        return 2
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("A form is already open. Close that window first.")
            return 0
        print(run(int(argv[1])), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
