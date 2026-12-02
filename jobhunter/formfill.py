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
from . import ai, formai
from .config import DATA_DIR, PROJECT_DIR, RESUME_PATH, write_private_file

PROFILE_DIR = DATA_DIR / "browser-profile"
LOCK = DATA_DIR / "formfill.lock"
LOG = DATA_DIR / "formfill.log"
PID_FILE = DATA_DIR / "formfill.pid"     # the open form window's helper, so Fill can replace it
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
    (r"(university|college|school|education)\s*(region|country|location)", "country"),
    (r"college|university|school\s*name|institut|place\s*of\s*(education|study)", "college"),
    (r"field\s*of\s*study|major|branch|discipline|speciali[sz]ation", "field_of_study"),
    (r"degree|qualification|^\s*education\s*\*?\s*$|highest\s+education", "degree"),
    (r"current\s*(company|employer|organi[sz]ation)", "current_company"),
    (r"\bskills?\b", "form_skills"),
    (r"country(?!.*(citizen|passport|nationality))", "country"),
    (r"^\s*state\b|state\s*/\s*province|province|^\s*region\b", "state"),
    (r"current\s*(city|location)|^\s*(city|town|location)\b\s*\*?\s*$|where\s+do\s+you\s+live|^\s*location\b", "city"),
]

# Inside a "Work Experience 2" block: (pattern, part of job 2). First match wins.
JOB_RULES = [
    (r"description|responsibilit|what\s+you\s+did|summary|duties", "desc"),
    (r"currently\s+work|current(ly)?\s+(job|role|employ|position)|still\s+work|i\s+work\s+here", "current"),
    (r"title|position|designation|role\b", "title"),
    (r"company|employer|organi[sz]ation", "company"),
    (r"location|city|place", "location"),
    (r"^\s*(from|start)|start\s*date|date\s*from", "from"),
    (r"^\s*(to|end)\b|end\s*date|date\s*to", "to"),
]
# Inside an "Education 1" block.
EDU_RULES = [
    (r"school|university|college|institut|place\s*of\s*(education|study)", "college"),
    (r"field\s*of\s*study|major|branch|discipline|speciali[sz]ation", "field_of_study"),
    (r"degree|qualification", "degree"),
    (r"gpa|grade|overall\s*result|percentage|score|marks", "cgpa"),
    (r"^\s*(from|start)|first\s*year|start\s*(date|year)", "edu_start_year"),
    (r"^\s*(to|end)\b|last\s*year|end\s*(date|year)|graduat|expected", "grad_year"),
]
SECTION = re.compile(r"(work\s*experience|employment(\s*history)?|experience|education)\D{0,3}(\d+)", re.I)
DATE_PART = re.compile(r"\b(month|year|mm|yyyy)\b", re.I)
PLACEHOLDER = re.compile(r"^\s*(select(\s+(one|an?\s+option))?|choose(\s+(one|an?\s+option))?|please\s+select|--+|\.\.\.)?"
                         r"\s*\.{0,3}\s*$", re.I)
NEVER = re.compile(r"password|captcha|verification\s*code|otp\b|signature|"
                   r"robots?\s*only|not\s+for\s+humans|if\s+you.?re\s+human|honeypot|beecatcher", re.I)   # last ones: bot traps
CONSENT = re.compile(r"\bi\s+(agree|accept|consent|confirm|acknowledge|certify)|privacy\s*policy|terms|consent", re.I)
RESUME = re.compile(r"resume|\bcv\b|curriculum", re.I)
COVER = re.compile(r"cover\s*letter|cover\s*note|motivation", re.I)
# Upload boxes for one certain kind of paper (not the resume, not the cover letter).
_SPECIFIC_FILE = (r"transcript|certificate|mark\s*sheet|photo|picture|passport|aadhaar|pan\b|id\s*proof|"
                  r"portfolio|sample|writing|payslip|pay\s*slip|offer\s*letter|relieving")
SPECIFIC_FILE = re.compile(_SPECIFIC_FILE, re.I)
# Upload boxes for something other than the resume: never guess the resume into these.
OTHER_FILE = re.compile(_SPECIFIC_FILE + r"|other", re.I)
# A general box for extra files ("Attachments", "Additional documents"). When the form has no
# cover letter box of its own, the cover letter goes here.
ATTACH_FILE = re.compile(r"attach|additional\s*(file|document|info)|supporting\s*(file|document)|"
                         r"other\s*(file|document)|more\s*(file|document)", re.I)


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


def _running_pid() -> int | None:
    """The helper's process number, only if that process really is our form filler."""
    try:
        pid = int(PID_FILE.read_text().strip())
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
    except (OSError, ValueError):
        return None
    return pid if b"jobhunter.formfill" in cmd else None


def stop_running(wait_s: float = 8.0) -> bool:
    """Close the open form window (its helper and its browser). True when nothing is running after."""
    import os
    import signal
    pid = _running_pid()
    if pid is not None:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sig)          # the helper started its own group: this closes its browser too
            except ProcessLookupError:
                break
            end = time.time() + wait_s / 2
            while time.time() < end and _running_pid() is not None:
                time.sleep(0.2)
            if _running_pid() is None:
                break
    return not busy()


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
          "phone_type", "phone_code", "degree_level", "field_of_study", "edu_start_year", "form_skills",
          "college_alts")}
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


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", text.lower().replace("'", "")).split())   # keeps C++ and C#


def _short_name(name: str) -> str:
    """'National Institute of Technology, Raipur' -> 'NIT Raipur' (how some school lists spell it)."""
    head, _, rest = name.partition(",")
    words = [w for w in head.split() if w[:1].isupper() and w.lower() not in ("of", "and", "the", "for")]
    return f"{''.join(w[0] for w in words)} {rest.strip()}".strip() if len(words) >= 2 and rest.strip() else ""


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
    # "Bachelor's" picks "Bachelor's Degree"; "B.Tech" picks "B.E./B.Tech" (the shortest such option)
    na = _norm(answer)
    hits = [o for o in options if na and f" {na} " in f" {_norm(o)} "]
    if hits:
        return min(hits, key=len)
    if len(na.split()) <= 4:   # a short answer that holds a whole option: "India (+91)" picks "India"
        hits = [o for o in options if len(_norm(o)) >= 4 and f" {_norm(o)} " in f" {na} "]
        if hits:
            return max(hits, key=len)
    if len(na.split()) < 3:
        return None          # a short answer that matched nothing exactly: don't guess ("C++" is not "C NMR")
    best, score = None, 0.0
    for o in options:
        sc = answer_bank.similarity(answer, o)
        if sc > score:
            best, score = o, sc
    return best if score >= 0.6 else None


SKIP = object()   # a box left alone on purpose (not a question we failed to answer)
HEARD = re.compile(r"how\s+did\s+you\s+(hear|find|learn|come\s+across)|how\s+you\s+(heard|found|learned|came)|"
                   r"where\s+did\s+you\s+(hear|find|see)|\bsource\b", re.I)
HEARD_ALTS = ["Career Site", "Careers Site", "Careers Page", "Company Website", "Career Website", "Careers Website",
              "Company Careers Website", "Website"]
# Language level boxes ("Written level", "Spoken level"): your answer, else the highest-sounding choice.
LEVEL = re.compile(r"\b(written|spoken|reading|speaking|writing|oral|language)\b.{0,20}\b(level|proficiency)\b", re.I)
LEVEL_ALTS = ["Fluent", "Native", "Advanced", "Proficient", "Expert", "Excellent", "Full professional proficiency"]
# Some forms (Avature) have one Experience and one Education block without numbers. A box named
# just "Company" or "Position title" starts the job block, "Degree" or "Place of education" the education block.
LOOSE_JOB = re.compile(r"^\s*(company|employer|position(\s*title)?|job\s*title)\s*[*✱]?\s*$", re.I)
LOOSE_EDU = re.compile(r"^\s*(degree|place\s*of\s*(education|study)|school|university|college|institution)\s*[*✱]?\s*$",
                       re.I)
LOOSE_PART = re.compile(r"^\s*(start|end|from|to)(\s*date)?\s*[*✱]?\s*$|^\s*is\s+current\s+(position|job|role)", re.I)
NOT_LISTED = ["Other", "Others", "Not Listed", "Other - Not Listed", "Other (Not Listed)"]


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
         cover_file=None, cover_done=False, resume_done=False, ask=None) -> tuple[list[dict], list[str], list[str]]:
    """fields: [{id, label, kind, options, required}] read from the page.
    cover_done: the cover letter already went into a general Attachments box earlier, so don't add it twice.
    resume_done: the resume is already attached (this run, or the page already lists it), so an unnamed
    upload box is not guessed to be the resume box.
    ask: if a list is given, the boxes no rule or saved answer could fill are added to it (for Claude).
    Returns (actions, unanswered questions, boxes left for you on purpose)."""
    pv = profile_values(prof)
    if any(re.search(r"\bmiddle\s*name", f.get("label") or "", re.I) for f in fields):
        pv["first_name"] = pv["first_only"]    # the middle name goes in its own box
    actions, unanswered, left = [], [], []
    # An upload box that doesn't say what it's for gets the resume, when it's the only such box
    # and nothing else on the page is clearly the resume box.
    plain_uploads = [f for f in fields if f.get("kind") == "file" and not RESUME.search(f.get("label") or "")
                     and not COVER.search(f.get("label") or "") and not OTHER_FILE.search(f.get("label") or "")]
    resume_box_known = resume_done or any(f.get("kind") == "file" and RESUME.search(f.get("label") or "")
                                          for f in fields)
    cover_box_known = any(f.get("kind") == "file" and COVER.search(f.get("label") or "") for f in fields)
    cover_spot = None   # the general Attachments box the cover letter goes into, if any
    if cover_file and not cover_done and not cover_box_known:
        cover_spot = next((f for f in fields if f.get("kind") == "file" and ATTACH_FILE.search(f.get("label") or "")
                           and not RESUME.search(f.get("label") or "")
                           and not SPECIFIC_FILE.search(f.get("label") or "")
                           and not (len(plain_uploads) == 1 and f is plain_uploads[0] and not resume_box_known)),
                          None)
    block = ""          # the unnumbered Experience / Education block we're in (see LOOSE_JOB)
    for f in fields:
        label = " ".join((f.get("label") or "").split())[:LABEL_MAX]
        kind = f.get("kind", "text")
        if not label or NEVER.search(label):
            continue
        if kind == "file":
            plain = len(plain_uploads) == 1 and f is plain_uploads[0] and not resume_box_known
            if (RESUME.search(label) or plain) and have_resume:
                actions.append({"id": f["id"], "kind": "file", "value": str(resume_path or RESUME_PATH),
                                "from": "resume", "label": label,
                                "file_name": upload_name(prof.get("full_name", ""), "Resume")})
            elif (COVER.search(label) or f is cover_spot) and cover_file:
                actions.append({"id": f["id"], "kind": "file", "value": str(cover_file),
                                "from": "cover letter file", "label": label,
                                "file_name": upload_name(prof.get("full_name", ""), "Cover_Letter")})
            elif f.get("required"):
                unanswered.append(label)
            continue
        if kind == "checkbox" and CONSENT.search(label):
            left.append(label)
            continue
        if kind in ("listbutton", "select2") and not PLACEHOLDER.match(f.get("current") or ""):
            continue                                  # a choice is already made: leave it
        if f.get("prompt") and (f.get("current") or "").strip() and not re.search(r"\bskills?\b", label, re.I):
            continue                                  # a Workday prompt that already has a pick
        if kind == "listbutton" and " " not in label and re.search(r"[a-z][A-Z]", label):
            continue                                  # a code name, not a question (a site menu)
        value, source, alts, rule, key = None, None, None, None, None
        if kind == "textarea" and COVER.search(label):
            value, source = (cover_note or None), "cover note"
        if not (f.get("section") or "").strip():
            if LOOSE_JOB.search(label):
                block = "Work Experience 1"
            elif LOOSE_EDU.search(label):
                block = "Education 1"
        sec = SECTION.search(f.get("section") or "") or (
            SECTION.search(block) if block and (LOOSE_JOB.search(label) or LOOSE_EDU.search(label)
                                                or LOOSE_PART.search(label)) else None)
        got = None
        if value is None and sec:
            got = _section_value(sec, label, prof, pv)
            if got is SKIP:
                continue
            if got is not None:
                value, source, key = got[0], f"{sec.group(1).lower()} {sec.group(3)}", got[1]
                if key == "degree" and value:
                    alts = _degree_alts(pv)
        # A long question ("Have you ever been issued a ... email address?") is not the Email box:
        # it goes to your saved answers, not to the Profile rules.
        long_q = "?" in label and len(label.split()) >= 8
        if value is None and got is None and not long_q:
            for pattern, k in PROFILE_RULES:
                if re.search(pattern, label, re.I):
                    if k == "none":
                        value = SKIP
                        break
                    rule, key = pattern, k
                    value, source = (pv.get(k) or None), "profile"
                    if k == "degree":
                        alts = _degree_alts(pv)
                    break
            if value is SKIP:
                continue
        if value is None and got is None:
            row, _score = answer_bank.best(label, saved, min_score, company)
            # A box we know (like "Address line 1") only takes a saved answer to the same kind of question.
            if row is not None and (rule is None or re.search(rule, row["question"], re.I)):
                value, source = answer_bank.fill(row["answer"], company, role), f"answer #{row['id']}"
        if value is None and kind in ("select", "radio", "listbutton", "combobox", "select2") and HEARD.search(label):
            value, source = HEARD_ALTS[0], "usual answer"
        if value is None:
            if f.get("required") or kind in ("textarea", "select", "radio", "listbutton", "select2"):
                unanswered.append(label)
            if ask is not None and kind != "checkbox":
                ask.append(f)
            continue
        if key == "college":
            alts = _school_names(pv)
        if kind in ("select", "radio", "listbutton", "combobox", "select2") and HEARD.search(label):
            alts = [value] + HEARD_ALTS
        if kind in ("select", "radio", "listbutton", "combobox", "select2") and LEVEL.search(label):
            alts = [value] + LEVEL_ALTS
        if key == "country" and re.search(r"region", label, re.I):
            alts = [value, "Asia", "Asia Pacific", "Asia-Pacific", "APAC", "South Asia"]
        if f.get("itype") == "number" and isinstance(value, str) and not re.fullmatch(r"\s*\d[\d,]*(\.\d+)?\s*", value):
            unanswered.append(f"{label} (this box takes only a number)")
            if ask is not None:
                ask.append(f)
            continue
        alts = alts or [value]
        if key == "form_skills" and kind == "combobox":   # Workday "Type to Add Skills": one skill at a time
            have = {_skill_key(x) for x in (f.get("current") or "").split(",")} - {""}
            skills = [x.strip() for x in value.split(",") if x.strip() and _skill_key(x) not in have]
            if not skills:
                continue
            actions.append({"id": f["id"], "kind": "skills", "value": value, "alts": skills, "from": source,
                            "label": label, "prompt": bool(f.get("prompt"))})
            continue
        if kind in ("combobox", "listbutton", "select2"):     # the choices only show up after a click
            actions.append({"id": f["id"], "kind": kind, "value": value, "alts": alts, "from": source, "label": label,
                            "prompt": bool(f.get("prompt")), "key": key})
            continue
        if kind in ("select", "radio"):
            option = next((o for a in alts if (o := _pick_option(a, f.get("options") or []))), None)
            if option is None:
                unanswered.append(label)
                if ask is not None and key != "college":
                    ask.append(f)
                continue
            value = option
        elif kind == "checkbox":
            if not re.match(r"\s*yes\b", value, re.I):
                continue
            value = "check"
        actions.append({"id": f["id"], "kind": kind, "value": value, "from": source, "label": label, "key": key})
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
      // Plain text just above the box ("First Name" in a div above it), if it holds no other box
      const prev = p.previousElementSibling;
      if (prev && !prev.querySelector('input, select, textarea, button')) {
        const t = text(prev);
        if (t && t.length <= 80 && !WEAK.test(t)) return t;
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
    // grey hint text inside the box ("YOUR FIRST NAME"), but not masks like "XXXXXX"
    const ph = (el.getAttribute('placeholder') || '').trim();
    if ((!t || WEAK.test(t)) && ph && !/^[x0-9\s\-()+./]*$/i.test(ph)) t = ph;
    if (!t || WEAK.test(t)) t = (t + ' ' + (el.id || el.getAttribute('name') || '').replace(/[_-]+/g, ' ')).trim();
    if (DATE.test(t)) { const g = groupLabel(el); if (g) t = g + ' ' + t; }   // "Month" -> "From Month"
    // Screen-reader text after the question ("Place of education Select an option") is not part of it
    return t.replace(/\s*select an option\s*$/i, '').trim();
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
  // What's already picked in a Workday prompt box (shown as a pill next to the box).
  const chosen = el => {
    let p = el.parentElement;
    for (let i = 0; i < 5 && p; i++, p = p.parentElement) {
      if (others(p, el)) break;           // reached another question's area: its pills aren't ours
      const pills = p.querySelectorAll('[data-automation-id="selectedItem"], [data-automation-id="selectedItemList"] li');
      if (pills.length) return [...pills].map(text).join(', ');
    }
    return '';
  };
  // An upload box often has only "Upload a file" next to it; the heading above says what it's for.
  const fileContext = el => {
    let p = el.parentElement, bits = [];
    for (let i = 0; i < 8 && p; i++, p = p.parentElement) {
      bits.push(p.getAttribute('data-automation-id') || '');
      const h = [...p.querySelectorAll('h1, h2, h3, h4, h5, legend, [role=heading]')]
        .find(h => h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING);
      if (h) { bits.push(text(h)); break; }
    }
    return bits.join(' ');
  };
  // Workday names of the few boxes around this one (kept in the layout file, to improve the filler).
  const autoChain = el => {
    let p = el.parentElement, bits = [];
    for (let i = 0; i < 4 && p; i++, p = p.parentElement) if (p.getAttribute('data-automation-id')) bits.push(p.getAttribute('data-automation-id'));
    return bits.join(' < ').slice(0, 160);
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
    // ...and never the site's own menus (language, settings), only real questions.
    if (el.tagName === 'BUTTON' && /utility|menu|navigation|language|settings/i.test(
        (el.getAttribute('data-automation-id') || '') + ' ' + (el.id || ''))) continue;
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
    // Workday "prompt" boxes: you type, press Enter, and pick from a list (Country Phone Code, Skills, School)
    const prompt = auto === 'searchBox' || el.getAttribute('data-uxi-widget-type') === 'selectinput';
    const combo = el.getAttribute('role') === 'combobox' || el.getAttribute('aria-autocomplete') === 'list' || prompt;
    const date = el.getAttribute('role') === 'spinbutton' || /dateSection/i.test(auto);
    // A Select2 drop-down (Avature and others): the real list is hidden behind a box you click, and
    // its choices load only after it opens. We click that box, so it gets our mark instead.
    const s2box = el.tagName === 'SELECT' && el.classList.contains('select2-hidden-accessible') &&
                  !el.multiple && ![...el.options].some(o => text(o)) && el.nextElementSibling &&
                  el.nextElementSibling.querySelector('.select2-selection');
    if (s2box) {
      el.removeAttribute('data-jh');
      s2box.setAttribute('data-jh', id);
      s2box.setAttribute('data-jh-seen', '1');
      const label = labelOf(el);
      const shown = text(s2box.querySelector('.select2-selection__rendered'));
      out.push({id, kind: 'select2', label, options: [], section: sectionOf(el), prompt: false, auto: '', role: 'select2',
                required: el.required || /[*✱]\s*$/.test(label) || !!el.closest('.isRequired'),
                current: s2box.querySelector('.select2-selection__placeholder') ? '' : shown,
                itype: '', uxi: '', around: ''});
      continue;
    }
    const kind = type === 'listbutton' ? 'listbutton' : el.tagName === 'SELECT' ? 'select' :
                 el.tagName === 'TEXTAREA' ? 'textarea' : (type === 'checkbox' ? 'checkbox' : type === 'file' ? 'file' :
                 combo ? 'combobox' : date ? 'date' : 'text');
    let label = labelOf(el);
    if (kind === 'file') label = (label + ' ' + (el.id || '') + ' ' + (el.getAttribute('name') || '') + ' ' +
                                  fileContext(el)).replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim();
    out.push({id, kind, label, required: el.required || el.getAttribute('aria-required') === 'true' || /[*✱]\s*$/.test(label),
              options: el.tagName === 'SELECT' ? [...el.options].map(o => text(o)).filter(Boolean) : [],
              current: kind === 'listbutton' ? text(el) : prompt ? chosen(el) : '', section: sectionOf(el), prompt,
              auto: auto.slice(0, 80), role: el.getAttribute('role') || '', itype: (el.getAttribute('type') || '').toLowerCase(),
              uxi: el.getAttribute('data-uxi-widget-type') || '', around: autoChain(el)});
  }
  return out;
}
"""


# The choices showing on the page right now: list options, Workday prompt results, and result
# rows that are checkboxes (Workday's skills list). Each gets a data-jh-opt mark so we can click it.
PICK_JS = r"""
(prefix) => {
  const text = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length) &&
                        getComputedStyle(el).visibility !== 'hidden';
  const seen = new Set(), out = [];
  const PICKED = '[data-automation-id="selectedItemList"], [data-automation-id="selectedItem"]';
  const add = (el, t) => {
    if (!el || seen.has(el) || !visible(el) || el.closest(PICKED)) return;   // an existing pick: clicking could remove it
    t = (t || text(el)).trim();
    if (!t || t.length > 150) return;
    seen.add(el);
    const id = prefix + out.length;
    el.setAttribute('data-jh-opt', id);
    out.push({id, text: t});
  };
  document.querySelectorAll('[role="option"], [data-automation-id="promptOption"], [data-automation-id="promptLeafNode"]')
    .forEach(el => { if (!el.matches('.select2-results__message, .loading-results')) add(el, el.getAttribute('data-automation-label') || ''); });
  // Select2 lists ("Searching...", "No results found" and group headings are not choices)
  document.querySelectorAll('.select2-container--open .select2-results__option')
    .forEach(el => { if (!el.matches('.select2-results__message, .loading-results, [role="group"], [aria-disabled="true"]')) add(el); });
  document.querySelectorAll('[data-automation-id="checkboxPanel"], [role="listbox"] input[type=checkbox]').forEach(cb => {
    const row = cb.closest('[role="option"], li, [data-automation-label]') || (cb.parentElement && cb.parentElement.parentElement);
    if (row && [...seen].some(x => x.contains(cb))) return;     // its row is already a choice
    add(row && visible(row) ? row : cb, row ? (row.getAttribute('data-automation-label') || text(row)) : '');
  });
  return out;
}"""
_pick_round = [0]
# Choices seen for questions that found no match: saved in the layout file so the filler can learn them.
NO_MATCH: list[dict] = []


def _choices(frame) -> list[dict]:
    _pick_round[0] += 1
    try:
        return frame.evaluate(PICK_JS, f"o{_pick_round[0]}x")
    except Exception:
        return []


def _choose(frame, alts: list[str], wait_ms: int = 0, picker=None) -> bool:
    """Click the choice that matches one of the answers, in order. Waits up to wait_ms for the
    choices to show up (search results can be slow). Returns True if one was clicked."""
    waited = 0
    while True:
        cands = _choices(frame)
        texts = [c["text"] for c in cands]
        picks = [picker(texts)] if picker else [_pick_option(a, texts) for a in alts]
        for pick in picks:
            if pick is not None:
                frame.locator(f'[data-jh-opt="{cands[texts.index(pick)]["id"]}"]').first.click(timeout=3000)
                return True
        if waited >= wait_ms:
            NO_MATCH.append({"wanted": alts[:4], "choices": texts[:60]})
            return False
        frame.wait_for_timeout(500)
        waited += 500


def _count_choices(frame) -> int:
    return len(_choices(frame))


# Blocks any form submit on the page for 2 seconds. Used around the one key press that could
# send a form (Enter in a search box), so the filler can never submit an application.
NO_SUBMIT_JS = """() => {
  const stop = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  window.addEventListener('submit', stop, true);
  setTimeout(() => window.removeEventListener('submit', stop, true), 2000);
}"""


def _combobox(frame, box, alts: list[str], enter_ok: bool = False, picker=None) -> bool:
    """A custom drop-down you type into: type the answer, then click an option only if its text
    really matches. Workday's search boxes show choices only after Enter (enter_ok); Enter is
    pressed only there, with form submits blocked. If nothing matches, the box is cleared."""
    for value in alts:
        box.click(timeout=3000)
        box.fill(value[:60], timeout=3000)
        frame.wait_for_timeout(600)
        if enter_ok:                                  # Workday searches only after Enter
            frame.evaluate(NO_SUBMIT_JS)
            box.press("Enter")
        if _choose(frame, [value] + alts, wait_ms=3000 if enter_ok else 0, picker=picker):
            return True
        box.fill("", timeout=2000)
    box.press("Escape")
    return False


SKILL_FILLER = re.compile(r"\b(programming\s+languages?|programming|languages?|frameworks?|library|libraries|"
                          r"software|database|db|tools?)\b")
VENDOR = re.compile(r"^(google|microsoft|amazon|apache|oracle)\s+")


def _skill_key(text: str) -> str:
    """A skill's core name: 'Java (Programming Language)' -> 'java', 'Google Firebase' -> 'firebase',
    'React.js' -> 'react', 'HTML5' -> 'html'. 'Java 3D' stays 'java 3d': a different skill."""
    n = _norm(re.sub(r"\([^)]*\)", " ", text))
    n = re.sub(r"\s*\bjs$", "", n)
    n = re.sub(r"(?<=[a-z+#])\s*\d+(\s\d+)*$", "", n)
    n = VENDOR.sub("", SKILL_FILLER.sub(" ", n).strip())
    return " ".join(n.split())


def pick_skill(skill: str, options: list[str], terms: list[str] | None = None) -> str | None:
    """The option that really is this skill, or None. Never a look-alike."""
    want = _norm(skill)
    for o in options:
        if _norm(o) == want:
            return o
    keys = {_skill_key(t) for t in [skill] + (terms or [])} - {""}
    for o in options:
        paren = re.search(r"\(([^)]*)\)", o)
        if _skill_key(o) in keys or (paren and _norm(paren.group(1)) in {want} | keys):
            return o
    return None


def _school_names(pv: dict) -> list[str]:
    """Your university's names to look for: the ones you wrote for job sites first, then the usual ones."""
    own = [x.strip() for x in pv.get("college_alts", "").split(",") if x.strip()]
    value = pv.get("college", "")
    names = own + [value, _norm(value).title()] + ([_short_name(value)] if _short_name(value) else [])
    return list(dict.fromkeys(n for n in names if n))


def _school_search_words(names: list[str]) -> list[str]:
    """Shorter searches for a long school name: the place ('Raipur') and the main part."""
    out = []
    for n in names:
        head, _, rest = n.partition(",")
        out += [w for w in (rest.strip(), head.strip()) if w and w != n]
    return list(dict.fromkeys(out))


def pick_school(names: list[str], options: list[str]) -> str | None:
    """Only an option that is your university: the same name, or the name inside a longer one
    ('National Institute of Technology Raipur (NIT Raipur)'). Never a different school in the same city."""
    for n in names:
        want = _norm(n)
        hits = [o for o in options if want and (_norm(o) == want or f" {want} " in f" {_norm(o)} ")]
        if hits:
            return min(hits, key=len)
    return None


def _skill_terms(skill: str) -> list[str]:
    """What to search for: the skill, then a simpler name ('React.js' -> 'React', long names -> 2 words)."""
    simpler = re.sub(r"\.?js$", "", skill.strip(), flags=re.I).strip()
    if simpler == skill.strip() and len(skill.split()) > 2:
        simpler = " ".join(skill.split()[:2])
    return [skill] + ([simpler] if simpler and simpler != skill.strip() else [])


def _add_skills(frame, box, skills: list[str], enter_ok: bool) -> tuple[list[str], list[str]]:
    """Workday's skills box: type a skill, (Enter,) pick it from the list; one by one."""
    added, not_found = [], []
    for skill in skills[:80]:
        try:
            ok = False
            for term in _skill_terms(skill):
                box.fill(term[:60], timeout=3000)
                frame.wait_for_timeout(500)
                if enter_ok:
                    frame.evaluate(NO_SUBMIT_JS)
                    box.press("Enter")
                if _choose(frame, [skill], wait_ms=3000 if enter_ok else 0,
                           picker=lambda texts, sk=skill: pick_skill(sk, texts, _skill_terms(sk))):
                    ok = True
                    break
            (added if ok else not_found).append(skill)
        except Exception:
            not_found.append(skill)
    try:
        box.fill("", timeout=2000)
        box.press("Escape")
    except Exception:
        pass
    return added, not_found


# Workday shows no Work Experience / Education blocks until you press "Add" under each heading.
# This finds those Add buttons (never anything else) and counts the blocks already there.
ADD_JS = r"""
() => {
  const text = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const HEAD = 'h1, h2, h3, h4, h5, h6, [role=heading], legend';
  const kindOf = t => /work\s*experience|employment/i.test(t) ? 'job' : /education/i.test(t) ? 'edu' : '';
  const out = [];
  for (const b of document.querySelectorAll('button')) {
    const t = text(b), al = b.getAttribute('aria-label') || '';
    if (!visible(b) || b.disabled || !(/^add(\s+another)?$/i.test(t) || /^add\b/i.test(al))) continue;
    if (b.type === 'submit' && b.form) continue;
    let kind = kindOf(al);
    for (let p = b.parentElement, i = 0; !kind && p && i < 6; i++, p = p.parentElement) {
      const before = [...p.querySelectorAll(HEAD)].filter(h => h.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
      if (before.length) { kind = kindOf(text(before[before.length - 1])); break; }
    }
    if (!kind) continue;
    b.setAttribute('data-jh-add', kind);
    out.push({kind, label: (t + ' ' + al).trim().slice(0, 80)});
  }
  const heads = [...document.querySelectorAll(HEAD)].map(text);
  return {buttons: out, job: heads.filter(h => /work\s*experience\s*\d+/i.test(h)).length,
          edu: heads.filter(h => /education\s*\d+/i.test(h)).length};
}"""


def add_blocks(frame, want: dict, clicks: dict) -> list[str]:
    """Press Workday's Add button under Work Experience / Education until there's a block for each
    job (and the college) in your Profile. One press per kind per look; never more than 'want' presses."""
    try:
        info = frame.evaluate(ADD_JS)
    except Exception:
        return []
    pressed = []
    for kind in ("job", "edu"):
        have_button = any(b["kind"] == kind for b in info["buttons"])
        if have_button and info[kind] < want.get(kind, 0) and clicks.get(kind, 0) < want.get(kind, 0):
            try:
                frame.evaluate(NO_SUBMIT_JS)
                frame.locator(f'[data-jh-add="{kind}"]').first.click(timeout=3000)
                clicks[kind] = clicks.get(kind, 0) + 1
                pressed.append(kind)
                frame.wait_for_timeout(1200)
            except Exception:
                pass
    return pressed


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def _same_phone_with_prefix(shown: str, phone: str) -> bool:
    """The box shows your own number, but with a 0 or a country code in front ("07240...", "+91 7240...")."""
    d, p = _digits(shown), _digits(phone)
    return bool(p) and d != p and d.endswith(p) and d[: len(d) - len(p)] in ("0", "91", "091", "0091")


def _type_phone(frame, box, phone: str) -> None:
    box.fill("", timeout=3000)
    box.fill(phone, timeout=3000)
    frame.wait_for_timeout(300)
    if _same_phone_with_prefix(box.input_value(timeout=2000), phone):   # some boxes reformat as you type
        box.fill("", timeout=3000)
        box.press_sequentially(phone, delay=40, timeout=5000)
    try:
        box.blur(timeout=2000)
    except Exception:
        pass
    frame.wait_for_timeout(300)


def _on_page(frame, name: str) -> bool:
    """The page already shows this file name (it was attached before, maybe in an earlier fill)."""
    try:
        return bool(name) and bool(frame.evaluate("n => document.body.innerText.includes(n)", name))
    except Exception:
        return False


def _lists_attached_file(fields: list[dict]) -> bool:
    """The page has a row for a file that's already attached (Taleo shows a 'use as resume' tick box for it)."""
    return any(f.get("kind") == "checkbox" and re.search(r"resume\s*selection", f.get("label") or "", re.I)
               for f in fields)


def _upload_took(frame, box, name: str) -> bool:
    """The file is in the box, or the page now shows its name (Workday takes the file and empties the box)."""
    for _ in range(8):
        frame.wait_for_timeout(400)
        try:
            if box.evaluate("e => e.files.length"):
                return True
        except Exception:
            pass   # the box was swapped out after the upload
        if frame.evaluate("n => document.body.innerText.includes(n)", name):
            return True
    return False


def _listbutton(frame, box, alts: list[str], picker=None) -> bool:
    """A drop-down that is a button: open it, click the matching option, or close it again."""
    frame.evaluate(NO_SUBMIT_JS)
    box.click(timeout=3000)
    if _choose(frame, alts, wait_ms=1500, picker=picker):
        return True
    box.press("Escape")
    return False


def _select2(frame, box, alts: list[str], search: list[str], picker=None) -> bool:
    """A Select2 drop-down: open it and click a matching choice. Long lists load by search,
    so if nothing matches, type each answer into its search box and look again."""
    frame.evaluate(NO_SUBMIT_JS)
    box.evaluate("e => e.scrollIntoView({block: 'center'})")   # away from sticky headers
    try:
        box.click(timeout=2000)
    except Exception:          # a cookie banner or header still covers it: open it with the keyboard
        box.focus(timeout=2000)
        box.press("Space")
    if _choose(frame, alts, wait_ms=2000, picker=picker):
        return True
    field = frame.locator(".select2-container--open .select2-search__field").first
    if field.count():
        for value in search:
            field.fill(value[:60], timeout=2000)
            if _choose(frame, [value] + alts, wait_ms=2500, picker=picker):
                return True
        field.fill("", timeout=2000)
    frame.page.keyboard.press("Escape")
    return False


def _peek(frame, box, kind: str) -> list[str]:
    """Open a drop-down only to read its choices (so Claude can pick one of them), then close it."""
    texts = []
    try:
        frame.evaluate(NO_SUBMIT_JS)
        box.evaluate("e => e.scrollIntoView({block: 'center'})")
        try:
            box.click(timeout=2000)
        except Exception:
            box.focus(timeout=2000)
            box.press("Space")
        frame.wait_for_timeout(1200)
        texts = [c["text"] for c in _choices(frame)]
    except Exception:
        pass
    try:
        frame.page.keyboard.press("Escape")
    except Exception:
        pass
    return [t for t in dict.fromkeys(texts) if not PLACEHOLDER.match(t)][:formai.MAX_CHOICES]


def _still_empty(frame, f: dict) -> dict | None:
    """The box as it is now, if it's still empty (you may have filled it while Claude was thinking).
    Drop-downs get their real choices read first. None if it's filled or gone."""
    box = frame.locator(f'[data-jh="{f["id"]}"]')
    kind = f["kind"]
    if kind == "radio":
        return None if frame.locator(f'[data-jh^="{f["id"]}-"]:checked').count() else f
    if not box.count():
        return None
    if kind in ("text", "textarea", "date", "combobox"):
        return None if box.input_value(timeout=1000).strip() else f
    if kind == "select":
        now = box.evaluate("e => e.selectedIndex >= 0 ? e.options[e.selectedIndex].text : ''")
        return f if PLACEHOLDER.match(now or "") else None
    if kind in ("listbutton", "select2"):
        now = box.inner_text(timeout=1000)
        if not PLACEHOLDER.match(" ".join(now.split())):
            return None
        return f if f.get("options") else f | {"options": _peek(frame, box, kind)}
    return f


# Boxes Claude filled get a yellow outline, so you can find and check them quickly.
MARK_JS = """ids => ids.forEach(id => document.querySelectorAll(`[data-jh="${id}"], [data-jh^="${id}-"]`).forEach(e => {
  const t = e.type === 'radio' ? (e.closest('label') || e.parentElement) : e;
  t.style.outline = '3px solid #f2b705'; t.style.outlineOffset = '2px';
  t.setAttribute('title', 'Filled by Claude: please check');
}))"""


def _open_and_pick(frame, a: dict, box, alts: list[str], search: list[str], picker=None) -> bool:
    """Pick from a drop-down whose choices show only after it opens, whatever kind it is."""
    if a["kind"] == "combobox":
        return _combobox(frame, box, search, enter_ok=bool(a.get("prompt")), picker=picker)
    if a["kind"] == "select2":
        return _select2(frame, box, alts, search, picker=picker)
    return _listbutton(frame, box, alts, picker=picker)


def apply_actions(frame, fields: list[dict], actions: list[dict]) -> tuple[int, list[str]]:
    """Returns (boxes filled, questions that couldn't be filled after all)."""
    by_id = {f["id"]: f for f in fields}
    done, missed = 0, []
    for a in actions:
        try:
            if a["kind"] in ("combobox", "listbutton", "select2"):
                box = frame.locator(f'[data-jh="{a["id"]}"]')
                alts = a.get("alts") or [a["value"]]
                if a.get("key") == "college":
                    # Search with the names, then with single words like "Raipur", but only ever pick
                    # an option that is really your university (never "Raipur Institute of Technology").
                    names = alts
                    picker = lambda texts, ns=names: pick_school(ns, texts)
                    terms = names + _school_search_words(names)
                    ok = _open_and_pick(frame, a, box, names, terms, picker)
                    if not ok:                               # not in their list: pick "Other" / "Not Listed"
                        ok = _open_and_pick(frame, a, box, NOT_LISTED, NOT_LISTED)
                else:
                    ok = _open_and_pick(frame, a, box, alts, alts)
                if ok:
                    done += 1
                else:
                    missed.append(a["label"])
                continue
            if a["kind"] == "skills":
                added, not_found = _add_skills(frame, frame.locator(f'[data-jh="{a["id"]}"]'), a["alts"],
                                               enter_ok=bool(a.get("prompt")))
                done += 1 if added else 0
                if not_found:
                    missed.append(f"{a['label']} (not in their list: {', '.join(not_found[:8])})")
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
                    if not _upload_took(frame, box, a.get("file_name") or path.name):   # check it really went in
                        raise RuntimeError("file not attached")
                elif a["kind"] == "select":
                    box.select_option(label=a["value"], timeout=3000)
                elif a["kind"] == "checkbox":
                    box.check(timeout=3000)
                elif a.get("key") == "phone" and _same_phone_with_prefix(box.input_value(timeout=2000), a["value"]):
                    # Your own number with a 0 or +91 in front: put the plain number in.
                    _type_phone(frame, box, a["value"])
                    if _same_phone_with_prefix(box.input_value(timeout=2000), a["value"]):
                        missed.append(f"{a['label']} (the site keeps adding a 0 or +91 in front)")
                        continue
                elif box.input_value(timeout=2000).strip():   # never overwrite what's there
                    pass
                elif a.get("key") == "phone":
                    _type_phone(frame, box, a["value"])
                    if _same_phone_with_prefix(box.input_value(timeout=2000), a["value"]):
                        missed.append(f"{a['label']} (the site keeps adding a 0 or +91 in front)")
                        continue
                elif a["kind"] == "date":
                    # Date parts want real key presses. No click: Workday lays a cover over these boxes,
                    # so focus the box itself and type.
                    box.focus(timeout=3000)
                    box.press_sequentially(a["value"], delay=80, timeout=5000)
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
        # Boxes for Claude: collected while the page loads, asked once it stops changing
        pending, asked, for_claude, ai_filled, ai_problem = {}, set(), [], [], [""]
        # How many Work Experience / Education blocks to add on Workday-style forms
        want_blocks = {"job": sum(1 for n in range(1, 4) if (prof.get(f"job{n}_title") or "").strip()),
                       "edu": 1 if (prof.get("college") or "").strip() else 0}
        block_clicks = {}

        def look() -> int:
            """Fill the boxes that are new since the last look. Returns how many got filled."""
            totals["looks"] += 1
            totals["seen_now"] = 0
            got = 0
            for pg in [p for p in ctx.pages if not p.is_closed()]:
                for frame in pg.frames:   # some forms sit inside a frame (Greenhouse on a company site)
                    for miss in NO_MATCH:
                        seen_boxes.append({"kind": "no-match", "label": ", ".join(miss["wanted"])[:200],
                                           "choices": miss["choices"], "page": pg.url.split("?")[0][:200]})
                    NO_MATCH.clear()
                    for kind in add_blocks(frame, want_blocks, block_clicks):
                        seen_boxes.append({"kind": "addbutton", "label": f"pressed Add ({kind})",
                                           "page": pg.url.split("?")[0][:200]})
                    try:
                        fields = frame.evaluate(READ_FIELDS_JS, f"jh{totals['looks']}x")
                    except Exception:
                        continue
                    if not fields:
                        continue
                    totals["seen_now"] += len(fields)
                    seen_boxes.extend({k: f.get(k) for k in ("label", "kind", "section", "auto", "role", "required",
                                                             "prompt", "uxi", "around")}
                                      | {"page": pg.url.split("?")[0][:200]} for f in fields)
                    cover_name = upload_name(prof.get("full_name") or "", "Cover_Letter")
                    resume_name = upload_name(prof.get("full_name") or "", "Resume")
                    actions, un, lf = plan(fields, prof, saved, note, job["company"], job["title"],
                                           s["answer_match_min"] / 100, resume.exists(), resume, cover_file,
                                           cover_done=cover_name in attached or _on_page(frame, cover_name),
                                           resume_done=resume_name in attached or _on_page(frame, resume_name)
                                           or _lists_attached_file(fields), ask=for_claude)
                    n, missed = apply_actions(frame, fields, actions)
                    # Drop-downs whose choices didn't match our answer: Claude sees the real choices next
                    for a in actions:
                        if a["label"] in missed and a["kind"] in ("listbutton", "select2") \
                                and a.get("key") not in ("college", "form_skills"):
                            for_claude.extend(f for f in fields if f["id"] == a["id"])
                    for f in for_claude:
                        if s["form_ai"] and formai.askable(f) and f["label"] not in asked:
                            pending[(id(frame), f["id"])] = (frame, f)
                    for_claude.clear()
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

        def claude_round() -> int:
            """Ask Claude about the boxes still empty on a page that has stopped changing."""
            by_frame = {}
            for frame, f in list(pending.values()):
                asked.add(f["label"])
                try:
                    f = _still_empty(frame, f)
                except Exception:
                    f = None              # the page moved on
                if f is not None:
                    by_frame.setdefault(frame, []).append(f)
            pending.clear()
            boxes = [f for fs in by_frame.values() for f in fs]
            if not boxes:
                return 0
            try:
                answers = formai.ask(conn, job, s, boxes)
            except ai.AIError as e:
                ai_problem[0] = f" Claude couldn't help this time: {e}"
                return 0
            got = 0
            for frame, fs in by_frame.items():
                acts = [a for f in fs if f["id"] in answers
                        and (a := formai.to_action(f, *answers[f["id"]], _pick_option))]
                try:
                    n, missed = apply_actions(frame, fs, acts)
                    done = [a for a in acts if a["label"] not in missed]
                    frame.evaluate(MARK_JS, [a["id"] for a in done])
                except Exception:
                    continue
                ai_filled.extend(a["label"] for a in done)
                got += n
            return got

        def note_it() -> str:
            filled, ticks = totals["filled"], list(dict.fromkeys(left))
            by_ai = list(dict.fromkeys(ai_filled))
            msg = (f"Filled {filled} boxes (last at {time.strftime('%d %b, %I:%M %p')})."
                   + (f" Claude filled {len(by_ai)} of them (yellow outline, check these): {'; '.join(by_ai[:8])}"
                      + (" and more." if len(by_ai) > 8 else ".") if by_ai else "")
                   + ai_problem[0]
                   + (f" Attached: {', '.join(dict.fromkeys(attached))}." if attached else "")
                   + (f" Couldn't attach {', '.join(dict.fromkeys(not_attached))}: attach it yourself."
                      if not_attached else "")
                   + (f" Tick these yourself: {'; '.join(ticks[:5])}." if ticks else "")
                   + cover_problem
                   + (" If the page has an Apply button, press it in that window: the boxes get filled "
                      "as soon as they show up." if filled < 3 else ""))
            cover.put(conn, job_id, "\n".join(u for u in dict.fromkeys(unanswered) if u not in by_ai), "unanswered")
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
            got = look()
            if pending and not totals["seen_now"]:      # the page has settled: now ask Claude
                n = claude_round()
                totals["filled"] += n
                got += n
            if got:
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
        import os
        write_private_file(PID_FILE, str(os.getpid()).encode())
        try:
            print(run(int(argv[1])), flush=True)
        finally:
            PID_FILE.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
