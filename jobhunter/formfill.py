"""Fill a job's application form in a separate browser. You check it and click Submit.

    python -m jobhunter.formfill <job id>     # what the "Fill the form for me" button runs

Safety (security rule 7):
- A separate, empty browser profile (data/browser-profile): no saved logins, no
  cookies from your normal browser.
- It NEVER clicks Submit or Apply. It types into boxes, picks options, attaches
  your resume, then leaves the window open for you.
- While the window is open it looks again every 2 seconds, so boxes that show up
  later (after you press Next, or on the next step) get filled too. A box is filled
  once: what you type or clear is never changed back.
- Pressing Fill again for the same job fills what's still empty in the open window
  (it doesn't close it). If the window has to restart, your sign-in to the job site
  is kept: its session cookies are saved for the restart only (data/, owner-only file).
- Consent boxes ("I agree to the privacy policy") are ticked for you when Settings
  says so (you still read them before you submit); otherwise they're left for you.
- Passwords, captchas, robot-trap boxes and cookie switches are never touched.
- The page is untrusted: we only read the labels of its boxes, nothing on the
  page is run as an instruction.

How a box is filled, in order:
1. Your Profile (name, email, phone, links, college, past jobs, skills...).
2. Your saved Answers, when the question is close enough (Settings).
3. The cover note, for a "cover letter" box. If the form wants a cover letter
   file, the note is made into a PDF (coverfile.py) and attached. With no box for
   it, the PDF goes into a general Attachments box, never into the resume box.
4. Claude (formai.py), for whatever is still empty once the page stops changing.
   It gets no tools; our code checks each answer. Its boxes get a yellow outline.
Drop-down lists: a choice with your answer's exact words is clicked straight away. When the list
doesn't have them, or several choices could fit (two cities called Raipur), Claude sees the list's
real choices and picks one, or none (Settings). Only a choice really in the list is ever clicked.
What's still empty is listed on the Apply page, so you can save an answer for next time.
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
from .profile_store import JOBS
from .config import DATA_DIR, PROJECT_DIR, RESUME_PATH, write_private_file

PROFILE_DIR = DATA_DIR / "browser-profile"
LOCK = DATA_DIR / "formfill.lock"
LOG = DATA_DIR / "formfill.log"
PID_FILE = DATA_DIR / "formfill.pid"     # the open form window's helper, so Fill can replace it
PAGES_DIR = DATA_DIR / "formfill-pages"   # form layouts seen (labels only)
AGAIN_FILE = DATA_DIR / "formfill.again"  # "fill again" for the open window: holds the job id
SESSION_FILE = DATA_DIR / "formfill-session.json"   # your job-site sign-in, kept only across a restart
SESSION_MAX_AGE = 3 * 3600
BLOCKED_FILE = DATA_DIR / "formfill-blocked.json"   # sites that showed the filler a bot check, and when
SETTLE_WAIT = 8         # seconds: ask Claude even if the page keeps changing
STOP = [False]          # set when the website asks this helper to close its window
HEADLESS = False        # tests run the window without showing it
ROUTE = None            # tests serve their own page through this instead of the internet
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
# industry and job_type aren't in the Profile: Claude answers them, knowing which job the block is.
JOB_RULES = [
    (r"description|responsibilit|what\s+you\s+did|summary|duties", "desc"),
    (r"currently\s+work|current(ly)?\s+(job|role|employ|position)|still\s+work|i\s+work\s+here", "current"),
    (r"employment\s*type|type\s*of\s*(employment|job|role)|job\s*type", "job_type"),
    (r"title|position|designation|role\b", "title"),
    (r"company|employer|organi[sz]ation", "company"),
    (r"industry|sector", "industry"),
    (r"location|city|place", "location"),
    (r"^\s*(from|start)|start\s*date|date\s*from", "from"),
    (r"^\s*(to|end)\b|end\s*date|date\s*to", "to"),
]
# Inside an "Education 1" block. edu_location and edu_summary aren't in the Profile: Claude answers them
# for your college (never your home city, never a summary of you).
EDU_RULES = [
    (r"school|university|college|institut|place\s*of\s*(education|study)", "college"),
    (r"field\s*of\s*study|major|branch|discipline|speciali[sz]ation", "field_of_study"),
    (r"degree|qualification", "degree"),
    (r"gpa|grade|overall\s*result|percentage|score|marks", "cgpa"),
    (r"^\s*(from|start)|first\s*year|start\s*(date|year)", "edu_start_year"),
    (r"^\s*(to|end)\b|last\s*year|end\s*(date|year)|graduat|expected", "grad_year"),
    (r"location|city|country|place", "edu_location"),
    (r"summary|description|activit|achievement|coursework|details|about", "edu_summary"),
]
SECTION = re.compile(r"(work\s*experience|employment(\s*history)?|experience|education|languages?|websites?)\D{0,3}(\d+)",
                     re.I)
DATE_PART = re.compile(r"\b(month|year|mm|yyyy)\b", re.I)
PLACEHOLDER = re.compile(r"^\s*(select(\s+(one|an?\s+option))?|choose(\s+(one|an?\s+option))?|please\s+select|--+|\.\.\.)?"
                         r"\s*\.{0,3}\s*$", re.I)
# Cookie banners and "keep me signed in": not part of the application, never ticked.
COOKIE = re.compile(r"cookie|remember\s+me|keep\s+me\s+(signed|logged)\s+in|stay\s+(signed|logged)\s+in|dark\s+mode", re.I)
def is_placeholder(text: str) -> bool:
    """'Select One', 'Select an option', '-- Select --', 'Choose...': nothing picked yet."""
    t = " ".join((text or "").split())
    return not t or bool(PLACEHOLDER.match(t)) or bool(
        re.match(r"^[\s\-–—]*(select|choose|please\s+(select|choose))\b.{0,30}$", t, re.I))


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
# Workday's upload box for one of the company's own questions (its code name is a long id). It belongs
# to a question, so it's never guessed to be the resume box, whatever words sit near it.
QUESTION_UPLOAD = re.compile(r"\b[0-9a-f]{32}-FileUpload\b")


def filled_values(job_id: int) -> list[dict]:
    """What the filler put into each box last time (newest kept when a box was filled twice), for the Apply page."""
    try:
        rows = json.loads((PAGES_DIR / f"job-{int(job_id)}.values.json").read_text())
    except (OSError, ValueError):
        return []
    last = {}
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict):
            last[(r.get("section") or "", r.get("label") or "")] = r
    return list(last.values())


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


def running_info() -> dict | None:
    """The open form window's helper: {"pid", "job", "started"}, only if that process really is our form filler."""
    try:
        raw = PID_FILE.read_text().strip()
        info = json.loads(raw) if raw.startswith("{") else {"pid": int(raw), "job": None, "started": 0}
        pid = int(info["pid"])
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return info if b"jobhunter.formfill" in cmd else None


def _running_pid() -> int | None:
    info = running_info()
    return int(info["pid"]) if info else None


def code_changed_since(started: float) -> bool:
    """The filler was updated after the open window started, so that window runs old code."""
    return any(p.stat().st_mtime > started for p in (PROJECT_DIR / "jobhunter").glob("*.py"))


def ask_again(job_id: int) -> None:
    """Tell the open window to fill what's still empty on its page (it checks every 2 seconds)."""
    write_private_file(AGAIN_FILE, str(int(job_id)).encode())


def _take_again(job_id: int) -> bool:
    try:
        wanted = AGAIN_FILE.read_text().strip() == str(int(job_id))
    except OSError:
        return False
    AGAIN_FILE.unlink(missing_ok=True)
    return wanted


def stop_running(wait_s: float = 8.0) -> bool:
    """Close the open form window. First politely (the helper keeps your job-site sign-in for the next
    window and closes its browser), then by force. True when nothing is running after."""
    import os
    import signal
    pid = _running_pid()
    if pid is not None:
        try:
            os.kill(pid, signal.SIGTERM)          # the helper only: it closes its own browser
        except ProcessLookupError:
            pass
        end = time.time() + wait_s
        while time.time() < end and _running_pid() is not None:
            time.sleep(0.2)
        # Whatever is left of that window (an older helper doesn't close its browser itself, or it didn't
        # finish in time): the helper started its own process group, so this closes only its browser.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sig)
            except (ProcessLookupError, PermissionError):
                break
            end = time.time() + 2
            while time.time() < end:
                try:
                    os.killpg(pid, 0)
                except (ProcessLookupError, PermissionError):
                    break
                time.sleep(0.2)
            else:
                continue
            break
    return not busy()


def _save_session(ctx) -> None:
    """Keep your sign-in to the job site (its session cookies) for the next window only."""
    try:
        cookies = [c for c in ctx.cookies() if (c.get("expires") or -1) < 0]
    except Exception:
        return                                   # the browser is already gone
    if cookies:
        write_private_file(SESSION_FILE, json.dumps({"saved": time.time(), "cookies": cookies}).encode())


def _restore_session(ctx) -> None:
    try:
        data = json.loads(SESSION_FILE.read_text())
    except (OSError, ValueError):
        return
    finally:
        SESSION_FILE.unlink(missing_ok=True)     # used once, then gone
    if time.time() - float(data.get("saved") or 0) < SESSION_MAX_AGE:
        try:
            ctx.add_cookies(data.get("cookies") or [])
        except Exception:
            pass


def start(job_id: int) -> None:
    log = open(LOG, "a")
    subprocess.Popen([sys.executable, "-B", "-m", "jobhunter.formfill", str(int(job_id))], cwd=PROJECT_DIR,
                     stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


# ---------- bot checks: the filler never tries to get past one ----------
# A page that is only a bot check: a block notice ("We detected unusual activity", "Access to this page has been
# denied", "You have been blocked") or a check to pass first ("Verify you are human", "Press & Hold",
# "Checking your browser"). The filler stops touching that site, and leaves it alone for a while (Settings).
BOT_CHECK = re.compile(
    r"detected\s+unusual\s+(activity|traffic)|unusual\s+traffic\s+from\s+your|automated\s*\(?\s*bot\s*\)?\s*activity|"
    r"access\s+to\s+this\s+page\s+has\s+been\s+denied|you(\s+have|['’]ve)\s+been\s+blocked|"
    r"why\s+have\s+i\s+been\s+blocked|request\s+(was\s+)?blocked|request\s+unsuccessful|incapsula\s+incident|"
    r"pardon\s+our\s+interruption|you\s+don['’]?t\s+have\s+permission\s+to\s+access|"
    r"(verify|confirm)\s+(that\s+)?you\s+are\s+(a\s+)?human|are\s+you\s+a\s+(robot|human)|\bi['’]?m\s+not\s+a\s+robot|"
    r"press\s*(&|and)\s*hold|checking\s+(if\s+the\s+site\s+connection\s+is\s+secure|your\s+browser)|"
    r"(quick|complete\s+the)\s+security\s+check|please\s+enable\s+(js|javascript)\s+and\s+disable\s+any\s+ad\s*blocker",
    re.I)
IP_ADDRESS = re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b")
# Only reads the page: its title, its words and how many boxes it shows. Nothing is clicked or marked.
BOT_CHECK_JS = r"""() => {
  const text = document.body ? (document.body.innerText || '') : '';
  const seen = el => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
  const boxes = [...document.querySelectorAll('input:not([type=hidden]), textarea, select')].filter(seen).length;
  const captcha = !!document.querySelector('iframe[src*="captcha-delivery.com"]');   // a DataDome block page
  return {title: document.title || '', text: text.slice(0, 3000), size: text.length, boxes, captcha};
}"""


def bot_check(info) -> str:
    """The bot check's own words, when the page is nothing but a bot check (a short page with almost no
    boxes). Else "". A real form that has a captcha box somewhere has many boxes, so it isn't one."""
    if not isinstance(info, dict) or int(info.get("boxes") or 0) > 2 or int(info.get("size") or 0) > 6000:
        return ""
    for part in (info.get("text"), info.get("title")):
        text = IP_ADDRESS.sub("your IP", " ".join(str(part or "").split()))
        m = BOT_CHECK.search(text)
        if m:
            start = max(text.rfind(c, 0, m.start()) for c in ".!?") + 1
            ends = [i for c in ".!?" if (i := text.find(c, m.end())) >= 0]
            return text[start:min(ends) + 1 if ends else len(text)].strip()[:160]
    return "a captcha page" if info.get("captcha") else ""


def _host(url: str) -> str:
    from urllib.parse import urlsplit
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def _checks_seen() -> dict:
    try:
        data = json.loads(BLOCKED_FILE.read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def blocked_sites(days: int) -> dict:
    """What showed the filler a bot check in the last `days` days: {site or "job:<id>": {"at", "where", "said"}}."""
    cutoff = time.time() - max(0, int(days)) * 86400
    return {k: v for k, v in _checks_seen().items() if float(v.get("at") or 0) > cutoff}


def note_bot_check(keys: list[str], where: str, said: str) -> None:
    """Write down that the site `where` showed the filler a bot check (keys: that site, and the job that led there)."""
    data = _checks_seen()
    for k in dict.fromkeys(k for k in keys if k):
        data[k] = {"at": time.time(), "where": where, "said": said[:200]}
    newest = sorted(data.items(), key=lambda kv: float(kv[1].get("at") or 0))[-300:]
    write_private_file(BLOCKED_FILE, json.dumps(dict(newest), indent=1).encode())


def blocked_for(job, days: int) -> dict | None:
    """The bot check that keeps the filler away from this job's form, if there is one."""
    seen = blocked_sites(days)
    for k in (f"job:{job['id']}", _host(form_url(job)), _host(job["url"] or ""), _host(job["apply_url"] or "")):
        if k and k in seen:
            at = float(seen[k]["at"])
            return {"at": at, "until": at + max(0, int(days)) * 86400, "where": seen[k].get("where") or k,
                    "said": seen[k].get("said") or ""}
    return None


def blocked_note(b: dict) -> str:
    said = f' ("{b["said"]}")' if b.get("said") else ""
    return (f"On {time.strftime('%d %b', time.localtime(b['at']))}, {b['where']} showed the form filler a bot "
            f"check{said}. The filler doesn't try to get past these, so it won't open this form again until "
            f"{time.strftime('%d %b', time.localtime(b['until']))}. Press Open job page and fill it in yourself, "
            "in your own browser.")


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


def _pick_option_how(answer: str, options: list[str]) -> tuple[str | None, bool]:
    """The option that matches an answer, and whether that match is sure. Sure: the same words, or the
    only option that holds the answer. Not sure: several options would fit ('Raipur' is in 'Raipur,
    Chhattisgarh' and 'Raipur, West Bengal'), or the words are only alike. Then Claude, which sees the
    whole list, picks (when Settings allow); without Claude the old pick stands."""
    a = answer.strip().lower()
    if not a or not options:
        return None, False
    for o in options:
        if o.strip().lower() == a:
            return o, True
    na = _norm(answer)
    same = [o for o in options if na and _norm(o) == na]          # the same words: "B.Tech" is "B Tech"
    if same:
        return same[0], True
    first = re.match(r"(yes|no)\b", a)          # "Yes, anywhere" picks "Yes"
    if first:
        hits = [o for o in options if re.match(rf"{first.group(1)}\b", o.strip().lower())]
        if hits:
            return hits[0], len(hits) == 1
    # "Bachelor's" picks "Bachelor's Degree"; "B.Tech" picks "B.E./B.Tech" (the shortest such option).
    # A wide word alone picks nothing this way: "Engineering" is not "Aerospace Engineering".
    hits = [o for o in options if na and na not in formai.WIDE_WORDS and f" {na} " in f" {_norm(o)} "]
    if hits:
        return min(hits, key=len), len(hits) == 1
    if len(na.split()) <= 4:   # a short answer that holds a whole option: "India (+91)" picks "India"
        hits = [o for o in options if len(_norm(o)) >= 4 and f" {_norm(o)} " in f" {na} "]
        if hits:
            return max(hits, key=len), len(hits) == 1 and _norm(hits[0]) not in formai.WIDE_WORDS
    if len(na.split()) < 3:
        return None, False   # a short answer that matched nothing exactly: don't guess ("C++" is not "C NMR")
    best, score = None, 0.0
    for o in options:
        sc = answer_bank.similarity(answer, o)
        if sc > score:
            best, score = o, sc
    return (best, False) if score >= 0.6 else (None, False)


def _pick_option(answer: str, options: list[str]) -> str | None:
    """The option that matches an answer: 'Yes, anywhere' picks 'Yes'."""
    return _pick_option_how(answer, options)[0]


def _rule_pick(alts: list[str], texts: list[str], picker=None) -> tuple[str | None, bool]:
    """The choice the rules pick from a list, and whether they're sure (see _pick_option_how). Your answers
    are tried in order: the first sure pick wins, else the first pick at all. A picker (your college,
    your field of study) has its own careful rules: what it picks is sure."""
    if picker:
        got = picker(texts)
        return got, got is not None
    loose = None
    for a in alts:
        got, sure = _pick_option_how(a, texts)
        if got is not None and sure:
            return got, True
        loose = loose or got
    return loose, False


SKIP = object()   # a box left alone on purpose (not a question we failed to answer)
HEARD = re.compile(r"how\s+did\s+you\s+(hear|find|learn|come\s+across)|how\s+you\s+(heard|found|learned|came)|"
                   r"where\s+did\s+you\s+(hear|find|see)|\bsource\b", re.I)
HEARD_ALTS = ["Career Site", "Careers Site", "Careers Page", "Company Website", "Career Website", "Careers Website",
              "Company Careers Website", "Company Career Site", "{company} Careers", "{company} Career Site",
              "{company} Careers Website", "{company} Website", "Website"]


def _heard_alts(value: str | None, company: str) -> list[str]:
    """'How did you hear about us?' is a list of short names. A saved sentence ('I found it on their careers
    page') is never matched word by word against it (that can pick a wrong option): short names only."""
    own = [value] if value and len(value.split()) <= 3 else []
    return list(dict.fromkeys(own + [x.format(company=company).strip() for x in HEARD_ALTS]))


# Boxes where your Profile wins over what the site put in itself (its resume reader often splits your
# name its own way). Everything else the site filled is left alone. (A phone number is only put right
# when it's your own number with a 0 or +91 in front; a different number is never changed.)
PROFILE_WINS = {"first_name", "middle_name", "last_name", "full_name", "email", "address_line1",
                "address_line2", "city", "postal_code", "linkedin_url", "github_url", "portfolio_url",
                "country", "state", "phone_type"}


def _shows(shown: str, want: str, loose: bool) -> bool:
    """Does the box already show this value? Drop-downs (loose): 'India (+91)' shows 'India'.
    Text boxes: the same words only, so 'Vishal' is not 'Vishal Kumar'."""
    a, b = _norm(shown or ""), _norm(want or "")
    if a == b:
        return True
    return loose and bool(a and b) and (f" {b} " in f" {a} " or f" {a} " in f" {b} ")
# Language level boxes ("Written level", "Spoken level"): your answer, else the highest-sounding choice.
LEVEL = re.compile(r"\b(written|spoken|reading|speaking|writing|oral|language)\b.{0,20}\b(level|proficiency)\b", re.I)
LEVEL_ALTS = ["Fluent", "Advanced", "Proficient", "Full professional proficiency", "Professional working proficiency",
              "Excellent", "Expert"]           # never "Native": that's not true for English
# Some forms (Avature) have one Experience and one Education block without numbers. A box named
# just "Company" or "Position title" starts the job block, "Degree" or "Place of education" the education block.
LOOSE_JOB = re.compile(r"^\s*(company|employer|position(\s*title)?|job\s*title)\s*[*✱]?\s*$", re.I)
LOOSE_EDU = re.compile(r"^\s*(degree|place\s*of\s*(education|study)|school|university|college|institution)\s*[*✱]?\s*$",
                       re.I)
LOOSE_PART = re.compile(r"^\s*(start|end|from|to)(\s*date)?\s*[*✱]?\s*$|^\s*is\s+current\s+(position|job|role)", re.I)
NOT_LISTED = ["Other", "Others", "Not Listed", "Other - Not Listed", "Other (Not Listed)"]


FIELD_FILLER = {"and", "of", "in", "the", "with", "for", "engineering", "science", "studies", "technology",
                "engg", "eng"}


def _field_words(text: str) -> list[str]:
    """'Electronics & Communications Engineering' -> ['electronic', 'and', 'communication', 'engineering']."""
    out = []
    for w in _norm((text or "").replace("&", " and ")).split():
        if len(w) > 4 and w.endswith("s") and not w.endswith(("ss", "ies")):
            w = w[:-1]
        out.append(w)
    return out


def pick_field(value: str, options: list[str]) -> str | None:
    """Your field of study in a long list. The same words first ('Electronics & Communications Engineering'
    is 'Electronics and Communication Engineering'); else the closest choice that has your main subject
    ('Electronics Engineering'); never another subject ('Aerospace Engineering' has none of your words)."""
    want = _field_words(value)
    core = [w for w in want if w not in FIELD_FILLER]
    if not core:
        return _pick_option(value, options)
    best, score = None, 0.0
    for o in options:
        have = _field_words(o)
        if have == want:
            return o
        theirs = [w for w in have if w not in FIELD_FILLER]
        if core[0] not in theirs:
            continue                              # not your main subject
        sc = len(set(core) & set(theirs)) / len(set(core) | set(theirs)) + \
            (0.1 if ("engineering" in want) == ("engineering" in have) else 0)
        if sc > score:
            best, score = o, sc
    return best


def _field_terms(value: str) -> list[str]:
    """Searches for a field of study: the whole name, the name without 'Engineering', the main subject."""
    words = value.replace("&", " and ").split()
    core = [w for w in words if _norm(w) not in FIELD_FILLER]
    while words and _norm(words[-1]) in FIELD_FILLER:
        words = words[:-1]
    while words and _norm(words[0]) in FIELD_FILLER:
        words = words[1:]
    return list(dict.fromkeys(t for t in [value, " ".join(words)] + core[:1] if t.strip()))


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


def _block_map(fields: list[dict], prof: dict, pv: dict) -> dict:
    """Which of your Profile jobs goes in which Work Experience block, and which Education block is your college.
    A block the site filled itself (its resume reader, or your last application) is matched by its company
    or job title, and a block that matches none of yours is left alone: details from one job never land in
    another job's block. Empty blocks get the jobs no block has taken yet, in order.
    Returns {("job" or "edu", block number): your job number (or 1 for the college), or None to leave it}."""
    jobs = [n for n in range(1, JOBS + 1) if (prof.get(f"job{n}_title") or "").strip()]
    blocks: dict[tuple, dict] = {}
    for f in fields:
        sec = SECTION.search(f.get("section") or "")
        if not sec or sec.group(1).lower().startswith(("language", "website")):
            continue
        kind = "edu" if sec.group(1).lower().startswith("edu") else "job"
        info = blocks.setdefault((kind, int(sec.group(3))), {})
        shown = ((f.get("value") or f.get("current") or "").strip() if f.get("filled") else "")
        if not shown or is_placeholder(shown):
            continue
        rules = EDU_RULES if kind == "edu" else JOB_RULES
        key = next((k for p, k in rules if re.search(p, f.get("label") or "", re.I)), None)
        if key in ("company", "title", "college"):
            info[key] = shown
    same = lambda a, b: _shows(a, b, loose=True)
    out, taken = {}, set()
    for (kind, n), info in sorted(blocks.items()):
        if kind == "job" and (info.get("company") or info.get("title")):
            m = next((j for j in jobs if j not in taken and info.get("company")
                      and same(info["company"], prof.get(f"job{j}_company") or "")), None)
            if m is None and not info.get("company"):
                m = next((j for j in jobs if j not in taken
                          and same(info["title"], prof.get(f"job{j}_title") or "")), None)
            out[(kind, n)] = m
            taken.add(m)
        elif kind == "edu" and info.get("college"):
            mine = any(same(info["college"], name) for name in _school_names(pv))
            out[(kind, n)] = 1 if mine and "edu" not in taken else None
            taken.add("edu" if mine else None)
    free = [j for j in jobs if j not in taken]
    for (kind, n), info in sorted(blocks.items()):
        if (kind, n) in out:
            continue
        if kind == "job":
            out[(kind, n)] = free.pop(0) if free else None
        else:
            out[(kind, n)] = None if "edu" in taken else 1
            taken.add("edu")
    return out


def _block_key(sec) -> tuple:
    return ("edu" if sec.group(1).lower().startswith("edu") else "job", int(sec.group(3)))


def _block_contents(fields: list[dict]) -> dict:
    """What the site already put in each Work Experience / Education block: {(kind, n): [(label, value)]}.
    (The site's resume reader fills these from your own resume.) Kept in memory only."""
    out: dict[tuple, list] = {}
    for f in fields:
        sec = SECTION.search(f.get("section") or "")
        if not sec or sec.group(1).lower().startswith(("language", "website")):
            continue
        shown = ((f.get("value") or f.get("current") or "").strip() if f.get("filled") else "")
        if shown and not is_placeholder(shown):
            out.setdefault(_block_key(sec), []).append((" ".join((f.get("label") or "").split())[:60], shown[:150]))
    return out


def _blocks_wanted(fields: list[dict], prof: dict, base: dict) -> dict:
    """How many Work Experience / Education blocks the page should end up with: one per job in your Profile
    (and one for your college), plus the blocks the site filled with things that aren't in your Profile
    (they stay, so your own jobs need blocks of their own)."""
    pv = profile_values(prof)
    contents = _block_contents(fields)
    extra = {"job": 0, "edu": 0}
    for (kind, n), mine in _block_map(fields, prof, pv).items():
        if mine is None and contents.get((kind, n)):
            extra[kind] += 1
    return base | {k: base.get(k, 0) + extra[k] for k in extra}


NOT_YOURS = object()   # a box in a block that isn't one of your Profile's jobs or your college
# Inside a block that is one of your jobs (or your college), your Profile wins over what the site's
# resume reader put there: its job titles, dates and role descriptions are often cut or mixed up.
BLOCK_WINS = {"title", "company", "location", "from", "to", "desc", "college", "field_of_study", "cgpa",
              "edu_start_year", "grad_year"}
JOB_CURRENT = re.compile(r"currently\s+work|current(ly)?\s+(job|role|employ|position)|still\s+work|i\s+work\s+here", re.I)


def _same_value(shown: str, value: str, kind: str) -> bool:
    """Does the box already hold this value? Dates compare as numbers ('6' is '06')."""
    if kind == "date":
        return (_digits(shown).lstrip("0") or "0") == (_digits(value).lstrip("0") or "0")
    return _shows(shown, value, loose=False)


def _section_value(sec, label: str, prof: dict, pv: dict, bmap: dict | None = None):
    """What goes in a box inside a numbered block ('Work Experience 2', 'Education 1').
    bmap (from _block_map) says which of your jobs a block is for. Returns (value, key) with value None
    when the Profile doesn't have it, None when the box isn't one we know, SKIP to leave the box alone,
    or NOT_YOURS when the block holds something that isn't in your Profile."""
    n = int(sec.group(3))
    block = sec.group(1).lower()
    kind = "edu" if block.startswith("edu") else "job"
    if bmap is not None and (kind, n) in bmap and not block.startswith(("language", "website")):
        if bmap[(kind, n)] is None:
            return NOT_YOURS              # a block that isn't one of yours (or a second college)
        n = bmap[(kind, n)]
    if block.startswith("language"):
        if n != 1:
            return SKIP                   # only one language is known
        if re.search(r"fluent", label, re.I):
            return ("Yes", "lang_fluent")
        if re.search(r"comprehension|overall|reading|speaking|writing|listening|proficiency|level", label, re.I):
            return ("Fluent", "lang_level")
        if re.search(r"language", label, re.I):
            return (pv.get("language") or "English", "language")
        return None
    if block.startswith("website"):
        if not re.search(r"url|link|website|address", label, re.I):
            return None
        sites = [pv[k] for k in ("github_url", "portfolio_url") if pv.get(k)]
        return (sites[n - 1], "website") if n <= len(sites) else SKIP
    if block.startswith("edu"):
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
        return ("Yes", key) if still_there else ("No", key)
    if key == "to" and still_there:
        return SKIP
    if key in ("from", "to"):
        return (_date_part(job[key], label) if job[key] else None, key)
    return (job.get(key) or None, key)


def _block_is(sec, prof: dict, pv: dict, bmap: dict | None) -> str:
    """Which of your jobs (or your college) a block is for, in words, for Claude."""
    if sec.group(1).lower().startswith(("language", "website")):
        return ""
    kind, n = _block_key(sec)
    mine = (bmap or {}).get((kind, n), 1 if kind == "edu" else n)
    if mine is None:
        return ""
    if kind == "edu":
        return f"their college: {pv['college']}" if pv.get("college") and n == 1 else ""
    title, company = (prof.get(f"job{mine}_title") or "").strip(), (prof.get(f"job{mine}_company") or "").strip()
    return f"their job {mine} in the Profile: {title} at {company}" if title else ""


def plan(fields: list[dict], prof: dict, saved, cover_note: str, company: str, role: str,
         min_score: float, have_resume: bool, resume_path=None,
         cover_file=None, cover_done=False, resume_done=False, ask=None, tick_consent=False,
         resume_shown=False, why=None, context=None, no_replace=None) -> tuple[list[dict], list[str], list[str]]:
    """fields: [{id, label, kind, options, required}] read from the page.
    cover_done: the cover letter already went into a general Attachments box earlier, so don't add it twice.
    The cover letter goes only into a box that asks for it, or a general Attachments box. Never into a
    resume box, even one that takes many files: that box asks for the resume only.
    resume_done: the resume is already attached (this run, or the page already lists it), so an unnamed
    upload box is not guessed to be the resume box.
    ask: if a list is given, the boxes no rule or saved answer could fill are added to it (for Claude),
    each with the block it sits in as "section".
    tick_consent: tick "I agree" boxes too (Settings), instead of leaving them for you.
    resume_shown: your resume's file name is already on this page, so no second copy goes in.
    why: if a dict is given, each box left empty gets the reason, by box id (shown to you on the page).
    context: every box on the page (not only the new ones), to tell which Work Experience block is which job.
    no_replace: (block, label) of boxes this window already put your Profile into once: if the box shows
    something else now, that's your own change, and it stays. ("skills", label) the same for the skills box.
    Returns (actions, unanswered questions, boxes left for you on purpose)."""
    pv = profile_values(prof)
    pv["language"] = next((r["answer"] for r in saved or [] if (r["question"] or "").strip().lower() == "language"
                           and (r["answer"] or "").strip()), "English")
    if any(re.search(r"\bmiddle\s*name", f.get("label") or "", re.I) for f in fields):
        pv["first_name"] = pv["first_only"]    # the middle name goes in its own box
    actions, unanswered, left = [], [], []
    why = {} if why is None else why
    no_replace = no_replace or set()
    bmap = _block_map(context if context is not None else fields, prof, pv)
    contents = _block_contents(context if context is not None else fields)
    from .profile_store import BY_KEY as PROFILE_FIELDS
    # An upload box that doesn't say what it's for gets the resume, when it's the only such box
    # and nothing else on the page is clearly the resume box.
    plain_uploads = [f for f in fields if f.get("kind") == "file" and not RESUME.search(f.get("label") or "")
                     and not COVER.search(f.get("label") or "") and not OTHER_FILE.search(f.get("label") or "")
                     and not QUESTION_UPLOAD.search(f.get("around") or "")]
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

    def cover_action(f, label):
        return {"id": f["id"], "kind": "file", "value": str(cover_file), "from": "cover letter file",
                "label": label, "file_name": upload_name(prof.get("full_name", ""), "Cover_Letter")}

    block = ""          # the unnumbered Experience / Education block we're in (see LOOSE_JOB)
    for f in fields:
        label = " ".join((f.get("label") or "").split())[:LABEL_MAX]
        kind = f.get("kind", "text")
        if not label or NEVER.search(label):
            continue
        if kind == "file":
            plain = len(plain_uploads) == 1 and f is plain_uploads[0] and not resume_box_known
            if (RESUME.search(label) or plain) and have_resume:
                if resume_shown:
                    continue              # your resume is already on this page: no second copy
                actions.append({"id": f["id"], "kind": "file", "value": str(resume_path or RESUME_PATH),
                                "from": "resume", "label": label,
                                "file_name": upload_name(prof.get("full_name", ""), "Resume")})
            elif (COVER.search(label) or f is cover_spot) and cover_file:
                actions.append(cover_action(f, label))
            elif f.get("required"):
                unanswered.append(label)
                why[f["id"]] = "there's no file for this box"
            continue
        if kind == "checkbox" and COOKIE.search(label):
            continue                                  # cookie banners and "remember me": not the application
        if f.get("filled") and kind in ("radio", "checkbox", "rich") and not (
                kind == "checkbox" and SECTION.search(f.get("section") or "") and JOB_CURRENT.search(label)):
            continue                                  # already chosen or ticked: never changed
        if kind == "checkbox" and CONSENT.search(label):
            if tick_consent:
                actions.append({"id": f["id"], "kind": "checkbox", "value": "check", "from": "consent",
                                "label": label, "key": "consent"})
            else:
                left.append(label)
            continue
        # Something is in it already (the site's resume reader, your last application, or you). Only your
        # Profile's own details (name, phone, address...) replace it, when they differ; see PROFILE_WINS.
        prefilled = (kind in ("listbutton", "select2") and not is_placeholder(f.get("current") or "")) or \
                    (bool(f.get("filled")) and kind in ("text", "textarea", "date", "combobox"))
        if f.get("prompt") and (f.get("current") or "").strip() and not re.search(r"\bskills?\b", label, re.I):
            continue                                  # a Workday prompt that already has a pick
        if kind == "listbutton" and " " not in label and re.search(r"[a-z][A-Z]", label):
            continue                                  # a code name, not a question (a site menu)
        value, source, alts, rule, key = None, None, None, None, None
        if kind in ("textarea", "rich") and COVER.search(label):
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
            got = _section_value(sec, label, prof, pv, bmap)
            if got is NOT_YOURS:
                # A block the site filled from your resume that isn't one of your Profile's jobs (or your
                # college), like your school: what it filled stays; Claude may fill its empty boxes, knowing
                # what's in the block. An empty extra block is left for you to fill or remove.
                if f.get("filled") or prefilled or kind == "checkbox":
                    continue
                has = contents.get(_block_key(sec))
                if has and ask is not None:
                    ask.append(f | {"section": sec.group(0), "block_has": has[:6]})
                    why[f["id"]] = f"{sec.group(0)} isn't in your Profile, and Claude didn't know this"
                elif f.get("required"):
                    why[f["id"]] = f"{sec.group(0)} doesn't match your Profile: fill it or remove that block"
                continue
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
            value, source = _heard_alts(None, company)[0], "usual answer"
        where = sec.group(0) if sec else (f.get("section") or "")
        # In a block, Claude is told whose block it is (your job 2, your college), so a Summary box gets
        # that job's summary, not a summary of you.
        mine = _block_is(sec, prof, pv, bmap) if sec else ""
        if value is None:
            if f.get("filled") or prefilled:
                continue                              # it already has something in it
            if f.get("required") or kind in ("textarea", "select", "radio", "listbutton", "select2"):
                unanswered.append(label)
            if key and key in PROFILE_FIELDS and got is None:
                why[f["id"]] = f"your Profile has no {PROFILE_FIELDS[key].label}"
            elif got is not None:
                why[f["id"]] = f"your Profile has nothing for this in {where}"
            else:
                why[f["id"]] = "no saved answer, and Claude didn't know it"
            if ask is not None:
                ask.append(f | {"section": where} | ({"block_is": mine} if mine else {}))
            continue
        replace = False
        if prefilled:
            shown = f.get("current") if kind in ("listbutton", "select2") else f.get("value") or ""
            if key == "phone":
                if _digits(shown) == _digits(value) or not _same_phone_with_prefix(shown, value):
                    continue                          # your number already, or a different number: never changed
                # else: your number with a 0 or +91 in front, which the filler puts right (apply_actions)
            elif key in PROFILE_WINS and not _shows(shown, value, loose=kind in ("listbutton", "select2")):
                replace = True                        # your Profile wins (e.g. the name split the way you want)
            elif got is not None and key in BLOCK_WINS and kind in ("text", "textarea", "date") \
                    and not _same_value(shown, value, kind):
                replace = True                        # one of your jobs: its title, dates, role description...
            elif key != "form_skills":
                continue                              # what the site put there stays
            if replace and (where, label) in no_replace:
                continue                              # you changed it after the filler put your Profile in
        if key == "college":
            alts = _school_names(pv)
        if kind in ("select", "radio", "listbutton", "combobox", "select2") and HEARD.search(label):
            alts = _heard_alts(value, company)
        if kind in ("select", "radio", "listbutton", "combobox", "select2") and (LEVEL.search(label) or key == "lang_level"):
            alts = [value] + LEVEL_ALTS
        if key == "country" and re.search(r"region", label, re.I):
            alts = [value, "Asia", "Asia Pacific", "Asia-Pacific", "APAC", "South Asia"]
        if f.get("itype") == "number" and isinstance(value, str) and not re.fullmatch(r"\s*\d[\d,]*(\.\d+)?\s*", value):
            unanswered.append(f"{label} (this box takes only a number)")
            why[f["id"]] = "it takes only a number, and your answer isn't one"
            if ask is not None:
                ask.append(f | {"section": where})
            continue
        alts = alts or [value]
        if key == "form_skills" and kind == "combobox":   # Workday "Type to Add Skills": one skill at a time
            if ("skills", label) in no_replace:
                continue                              # done once in this window: a skill you removed stays out
            have = {_skill_key(x) for x in (f.get("current") or "").split(",")} - {""}
            skills = [x.strip() for x in value.split(",") if x.strip() and _skill_key(x) not in have]
            if not skills:
                continue
            actions.append({"id": f["id"], "kind": "skills", "value": value, "alts": skills, "from": source,
                            "label": label, "prompt": bool(f.get("prompt")), "where": where, "key": key})
            continue
        picker = None
        if key == "field_of_study" and kind in ("combobox", "listbutton", "select2"):
            alts, picker = _field_terms(value), "field"   # a long list: search by the main subject too
        if kind in ("combobox", "listbutton", "select2"):     # the choices only show up after a click
            actions.append({"id": f["id"], "kind": kind, "value": value, "alts": alts, "from": source, "label": label,
                            "prompt": bool(f.get("prompt")), "key": key, "replace": replace, "picker": picker,
                            "where": where, "search": bool(f.get("search"))} | ({"block_is": mine} if mine else {}))
            continue
        if kind in ("select", "radio"):
            option = next((o for a in alts if (o := _pick_option(a, f.get("options") or []))), None)
            if option is None:
                unanswered.append(label)
                why[f["id"]] = "none of its choices matched your answer"
                if ask is not None and key != "college":
                    ask.append(f | {"section": where})
                continue
            value = option
        elif kind == "checkbox":
            yes = bool(re.match(r"\s*yes\b", value, re.I))
            if key == "current" and f.get("filled") and not yes:
                if (where, label) in no_replace:
                    continue                          # you ticked it again yourself
                value, replace = "uncheck", True      # the site ticked "I currently work here", your Profile has an end date
            elif not yes or f.get("filled"):
                continue
            else:
                value = "check"
        actions.append({"id": f["id"], "kind": kind, "value": value, "from": source, "label": label, "key": key,
                        "replace": replace, "where": where})
    return actions, list(dict.fromkeys(unanswered)), list(dict.fromkeys(left))


# ---------- the browser part ----------

# Runs inside the page: list the visible boxes with their labels. Read only, plus a
# data-jh attribute on each box so we can find it again.
# Called with "prefix" (new boxes only) or {prefix, all, mark}: all=True lists every box again
# (to fill what's still empty); mark=False changes nothing on the page (only for looking).
READ_FIELDS_JS = r"""
(arg) => {
  const prefix = typeof arg === 'string' ? arg : arg.prefix;
  const all = typeof arg === 'object' && !!arg.all;
  const mark = !(typeof arg === 'object' && arg.mark === false);
  const out = [];
  const seen = new Set();
  const text = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length) &&
                        getComputedStyle(el).visibility !== 'hidden';
  // One level up, also out of a web component's own inner page (its "shadow root")
  const up = el => el.parentElement || (el.getRootNode && el.getRootNode().host) || null;
  const byId = (el, id) => {
    const root = el.getRootNode && el.getRootNode();
    return (root && root.getElementById && root.getElementById(id)) || document.getElementById(id);
  };
  const PH = /^\s*(select(\s+(one|an?\s+option))?|choose(\s+(one|an?\s+option))?|please\s+select|--+|\.\.\.)?\s*\.{0,3}\s*$/i;
  const isPH = t => !t || PH.test(t) || /^[\s\-–—]*(select|choose|please\s+(select|choose)|pick)\b.{0,30}$/i.test(t);
  // Words that aren't a question: a button's own hint ("Select One Required" on Workday's questions)
  const WEAK = /^(attach|upload|browse|choose( a)? file|select|select\.\.\.|select one|select an option|choose one|type your response|start typing\.*)?\s*(required)?\s*[*✱]?$/i;
  // The question text for a box: its own label first, else the nearest container's label.
  // Climb only while the container holds no other box, so we never borrow another question's label.
  const BOXES = 'input:not([type=hidden]), select, textarea, button[aria-haspopup="listbox"], [role=combobox], ' +
                '[role=radiogroup], [role=checkbox], [contenteditable="true"]';
  const others = (p, el) => [...p.querySelectorAll(BOXES)]
    .some(x => x !== el && !el.contains(x) && !x.contains(el) &&
               !(el.type === 'radio' && x.type === 'radio' && x.name === el.name));
  const near = el => {
    let p = up(el);
    for (let i = 0; i < 7 && p && !others(p, el); i++, p = up(p)) {
      for (const l of p.querySelectorAll('legend, label, .application-label, [class*="label"], [class*="question-title"]')) {
        if (l.contains(el) || l.querySelector('input, select, textarea')) continue;
        const tgt = l.htmlFor && byId(l, l.htmlFor);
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
    if (!t && by) t = by.split(/\s+/).map(id => text(byId(el, id))).join(' ').trim();
    if (!t || WEAK.test(t)) t = near(el) || t;
    // grey hint text inside the box ("YOUR FIRST NAME"), but not masks like "XXXXXX"
    const ph = (el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || '').trim();
    if ((!t || WEAK.test(t)) && ph && !/^[x0-9\s\-()+./]*$/i.test(ph)) t = ph;
    if (!t || WEAK.test(t)) t = (t + ' ' + (el.id || el.getAttribute('name') || '').replace(/[_-]+/g, ' ')).trim();
    if (DATE.test(t)) { const g = groupLabel(el); if (g) t = g + ' ' + t; }   // "Month" -> "From Month"
    // Screen-reader text after the question ("Place of education Select an option", "Do you...? Select One
    // Required") is not part of it; "Required" stays as a star
    return t.replace(/\s*select an option\s*$/i, '')
            .replace(/\s+select one(\s+required)?\s*$/i, m => /required/i.test(m) ? '*' : '').trim();
  };
  // A date split into Month / Year boxes: the label of the whole date ("From", "To").
  const DATE = /^(month|year|day|mm|yyyy|dd)\s*[*✱]?$/i;
  const groupLabel = el => {
    let p = up(el);
    for (let i = 0; i < 6 && p; i++, p = up(p)) {
      for (const l of p.querySelectorAll('legend, label')) {
        if (l.contains(el) || l.querySelector('input, select, textarea')) continue;
        const t = text(l);
        if (t && !DATE.test(t) && !WEAK.test(t)) return t;
      }
    }
    return '';
  };
  // The question of a group of choices (radio buttons): its legend, its own name, or the text near it.
  const groupQuestion = (el, first) => {
    const set = first.closest('fieldset');
    const legend = set && set.querySelector('legend');
    if (legend && text(legend)) return text(legend);
    const g = el.getAttribute('role') === 'radiogroup' ? el : first.closest('[role=radiogroup]');
    if (g) {
      if (g.getAttribute('aria-label')) return g.getAttribute('aria-label').trim();
      const by = g.getAttribute('aria-labelledby');
      if (by) { const t = by.split(/\s+/).map(id => text(byId(g, id))).join(' ').trim(); if (t) return t; }
    }
    return near(g || first);
  };
  // What's already picked in a Workday prompt box (shown as a pill next to the box).
  const chosen = el => {
    let p = up(el);
    for (let i = 0; i < 5 && p; i++, p = up(p)) {
      if (others(p, el)) break;           // reached another question's area: its pills aren't ours
      const pills = p.querySelectorAll('[data-automation-id="selectedItem"], [data-automation-id="selectedItemList"] li');
      if (pills.length) return [...pills].map(text).join(', ');
    }
    return '';
  };
  // An upload box often has only "Upload a file" next to it; the heading above says what it's for.
  const fileContext = el => {
    let p = up(el), bits = [];
    for (let i = 0; i < 8 && p; i++, p = up(p)) {
      bits.push(p.getAttribute('data-automation-id') || '');
      const h = [...p.querySelectorAll('h1, h2, h3, h4, h5, legend, [role=heading]')]
        .find(h => h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING);
      if (h) { bits.push(text(h)); break; }
    }
    return bits.join(' ');
  };
  // Workday names of the few boxes around this one (kept in the layout file, to improve the filler).
  const autoChain = el => {
    let p = up(el), bits = [];
    for (let i = 0; i < 4 && p; i++, p = up(p)) if (p.getAttribute('data-automation-id')) bits.push(p.getAttribute('data-automation-id'));
    return bits.join(' < ').slice(0, 160);
  };
  // A numbered block the box sits in, like "Work Experience 2", "Education 1" or "Languages 1".
  const SECTION = /(work\s*experience|employment|experience|education|languages?|websites?)\D{0,3}\d+/i;
  // A block title that isn't a heading: plain text that is only the title ("Education #1" on Kula)
  const TITLE = /^\s*(work\s*experience|employment(\s*history)?|experience|education|languages?|websites?)\s*#?\s*\d+\s*$/i;
  let titles = null;
  const sectionOf = el => {
    if (titles === null)
      titles = every.filter(e => !e.childElementCount && (e.textContent || '').length < 40 &&
                                 TITLE.test(e.textContent || '') && SECTION.test(text(e)) && visible(e));
    const name = h => text(h).match(SECTION)[0].replace(/\s+/g, ' ').toLowerCase();
    let p = up(el);
    for (let i = 0; i < 12 && p; i++, p = up(p)) {
      const by = p.getAttribute('aria-labelledby');
      const named = by ? by.split(/\s+/).map(id => text(byId(p, id))).join(' ') : '';
      if (SECTION.test(named)) return named.match(SECTION)[0];
      // A heading counts only for a container that holds just one numbered block (not the whole page).
      const hs = [...p.querySelectorAll('h1, h2, h3, h4, h5, h6, [role=heading], legend')].filter(h => SECTION.test(text(h)))
        .concat(titles.filter(t => p.contains(t)));
      if (new Set(hs.map(name)).size > 1) return '';
      const before = hs.find(h => h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING);
      if (before) return text(before).match(SECTION)[0];
    }
    return '';
  };
  // Which step of the form this is ("My Information", "Application Questions"), for Claude.
  const heads = [...document.querySelectorAll('[data-automation-id="pageHeader"], main h1, main h2, h1, h2')]
    .filter(visible).map(text).filter(t => t && t.length < 80);
  const step = ((document.title || '') + (heads.length ? ' | ' + heads[0] : '')).slice(0, 120);
  // Every element in page order, also those inside web components
  const every = [];
  const visit = node => {
    for (let c = node.firstElementChild; c; c = c.nextElementSibling) {
      every.push(c);
      if (c.shadowRoot) visit(c.shadowRoot);
      visit(c);
    }
  };
  visit(document);
  const SEL = 'input, textarea, select, button[aria-haspopup="listbox"], [aria-haspopup="listbox"][role=button], ' +
              '[role=combobox]:not(input), [role=radiogroup], [role=checkbox]:not(input), ' +
              '[contenteditable="true"], [contenteditable=""]';
  let n = 0;
  // Our mark on a box: kept once given (so a second read finds the same box), new for a new box
  const idOf = el => {
    const had = el.getAttribute('data-jh');
    if (had) return had;
    if (!mark) return null;
    const id = prefix + (n++);
    el.setAttribute('data-jh', id);
    return id;
  };
  const groupId = (members) => {
    const had = members.map(m => m.getAttribute('data-jh')).find(Boolean);
    if (had) return had.replace(/-\d+$/, '');
    if (!mark) return null;
    const id = prefix + (n++);
    members.forEach((m, i) => m.setAttribute('data-jh', id + '-' + i));
    return id;
  };
  const isSeen = el => el.hasAttribute('data-jh-seen');
  const setSeen = el => { if (mark) el.setAttribute('data-jh-seen', '1'); };
  for (const el of every) {
    if (!el.matches(SEL)) continue;
    const role = el.getAttribute('role') || '';
    // A drop-down made of a button and a pop-up list (Workday and others)
    // ...but never a button that would send its form when clicked.
    if (el.tagName === 'BUTTON' && el.type === 'submit' && el.form) continue;
    // ...and never the site's own menus (language, settings), only real questions.
    if ((el.tagName === 'BUTTON' || role === 'button') && /utility|menu|navigation|language|settings/i.test(
        (el.getAttribute('data-automation-id') || '') + ' ' + (el.id || ''))) continue;
    // Select2's own box: read through its hidden list (below), not on its own
    if (el.classList.contains('select2-selection') || el.closest('.select2-container')) continue;
    if (role === 'switch') continue;                                  // on/off switches (dark mode, cookies)
    if (role === 'checkbox' && el.tagName !== 'INPUT' && el.querySelector('input[type=checkbox]')) continue;
    // A combobox wrapper holding a real input: the input is the box
    if (role === 'combobox' && el.querySelector('input, select, textarea')) continue;
    const editable = el.isContentEditable && !['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName);
    if (editable && up(el) && up(el).closest && up(el).closest('[contenteditable="true"], [contenteditable=""]')) continue;
    const type = el.tagName === 'BUTTON' || role === 'button' ? 'listbutton' :
                 role === 'combobox' && el.tagName !== 'INPUT' ? 'listbutton' :
                 role === 'radiogroup' ? 'ariaradio' : role === 'checkbox' && el.tagName !== 'INPUT' ? 'checkbox' :
                 editable ? 'rich' : (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'password'].includes(type)) continue;
    // A radio button or tick box hidden behind a styled label still counts when its label shows
    const shows = visible(el) || ((type === 'radio' || type === 'checkbox') && el.labels && [...el.labels].some(visible));
    if (type !== 'file' && !shows) continue;
    if (el.disabled || el.readOnly || el.getAttribute('aria-disabled') === 'true' || el.getAttribute('aria-readonly') === 'true') continue;
    // Each box is looked at once. Boxes that show up later (after you press Apply,
    // or on the next step) are picked up by a later look.
    if (!all && isSeen(el)) continue;
    setSeen(el);
    if (type === 'radio' || type === 'ariaradio') {
      let group;
      if (type === 'ariaradio') {
        if (el.querySelector('input[type=radio]')) continue;       // real radio buttons inside: read those
        group = [...el.querySelectorAll('[role=radio]')];
      } else {
        const root = el.getRootNode();
        const box = el.closest('fieldset, [role=radiogroup]');
        group = el.name ? [...root.querySelectorAll('input[type=radio]')].filter(r => r.name === el.name)
                        : box ? [...box.querySelectorAll('input[type=radio]')] : [el];
      }
      if (!group.length) continue;
      const key = group[0];
      if (seen.has(key)) continue;
      seen.add(key);
      group.forEach(setSeen);
      const id = groupId(group);
      if (id === null) continue;
      out.push({id, kind: 'radio', label: groupQuestion(el, group[0]), section: sectionOf(group[0]), step,
                required: group.some(r => r.required || r.getAttribute('aria-required') === 'true') ||
                          el.getAttribute('aria-required') === 'true',
                filled: group.some(r => r.checked || r.getAttribute('aria-checked') === 'true'),
                options: group.map(r => r.tagName === 'INPUT'
                  ? (text(r.closest('label')) || (r.labels && r.labels.length ? text(r.labels[0]) : r.value))
                  : (r.getAttribute('aria-label') || text(r)))});
      continue;
    }
    // A Select2 drop-down (Avature and others): the real list is hidden behind a box you click, and
    // its choices load only after it opens. We click that box, so it gets our mark instead.
    const s2box = el.tagName === 'SELECT' && el.classList.contains('select2-hidden-accessible') &&
                  !el.multiple && ![...el.options].some(o => text(o)) && el.nextElementSibling &&
                  el.nextElementSibling.querySelector('.select2-selection');
    if (s2box) {
      setSeen(s2box);
      const id = idOf(s2box);
      if (id === null) continue;
      const label = labelOf(el);
      const shown = text(s2box.querySelector('.select2-selection__rendered'));
      const empty = !!s2box.querySelector('.select2-selection__placeholder') || isPH(shown);
      out.push({id, kind: 'select2', label, options: [], section: sectionOf(el), step, prompt: false, auto: '',
                role: 'select2', required: el.required || /[*✱]\s*$/.test(label) || !!el.closest('.isRequired'),
                current: empty ? '' : shown, filled: !empty, itype: '', uxi: '', around: ''});
      continue;
    }
    const id = idOf(el);
    if (id === null) continue;
    const auto = el.getAttribute('data-automation-id') || '';
    // Workday "prompt" boxes: you type, press Enter, and pick from a list (Country Phone Code, Skills, School)
    const prompt = auto === 'searchBox' || el.getAttribute('data-uxi-widget-type') === 'selectinput';
    // A month picker many React sites use (Kula): typing doesn't stick, a month gets clicked
    const rdp = el.tagName === 'INPUT' && !!el.closest('.react-datepicker__input-container, .react-datepicker-wrapper');
    const marked = role === 'combobox' || el.getAttribute('aria-autocomplete') === 'list' || prompt;
    // A box whose grey hint says "Search institution" (Kula): a list shows up as you type, with no list
    // markers. Only a guess, so if no list ever shows up, it's filled as a plain box.
    const search = !marked && !rdp && el.tagName === 'INPUT' && ['text', 'search', ''].includes(
      (el.getAttribute('type') || '').toLowerCase()) &&
      /^\s*(search|type\s+to\s+search|start\s+typing)\b/i.test(el.getAttribute('placeholder') || '');
    const combo = marked || search;
    const date = role === 'spinbutton' || /dateSection/i.test(auto) || rdp;
    const kind = type === 'listbutton' ? 'listbutton' : type === 'rich' ? 'rich' : el.tagName === 'SELECT' ? 'select' :
                 el.tagName === 'TEXTAREA' ? 'textarea' : (type === 'checkbox' ? 'checkbox' : type === 'file' ? 'file' :
                 combo ? 'combobox' : date ? 'date' : 'text');
    let label = labelOf(el);
    if (kind === 'file') label = (label + ' ' + (el.id || '') + ' ' + (el.getAttribute('name') || '') + ' ' +
                                  fileContext(el)).replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim();
    const picks = prompt ? chosen(el) : '';
    const shown = kind === 'listbutton' ? text(el) : kind === 'rich' ? text(el) : '';
    const sel = el.tagName === 'SELECT' && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
    const filled = kind === 'checkbox' ? (el.checked === true || el.getAttribute('aria-checked') === 'true') :
                   kind === 'file' ? !!(el.files && el.files.length) :
                   kind === 'select' ? !!sel && sel.value !== '' && !isPH(text(sel)) :
                   kind === 'listbutton' ? !isPH(shown) : kind === 'rich' ? shown !== '' :
                   ((el.value || '').trim() !== '' || picks !== '');
    out.push({id, kind, label, step,
              required: el.required || el.getAttribute('aria-required') === 'true' || /[*✱]\s*$/.test(label) ||
                        /\brequired\s*$/i.test(el.getAttribute('aria-label') || ''),
              options: el.tagName === 'SELECT' ? [...el.options].map(o => text(o)).filter(Boolean) : [],
              current: kind === 'listbutton' ? shown : prompt ? picks : '', filled, section: sectionOf(el), prompt,
              // what's in the box now (used only in memory, to compare with your Profile; never saved)
              value: ['text', 'textarea', 'combobox', 'date'].includes(kind)
                ? (el.value || '').slice(0, kind === 'textarea' ? 2000 : 150) : '',
              auto: auto.slice(0, 80), role, itype: (el.getAttribute('type') || '').toLowerCase(),
              multiple: kind === 'file' && !!el.multiple,   // an upload box that takes more than one file
              search: kind === 'combobox' && search, picker: kind === 'date' && rdp ? 'rdp' : '',
              uxi: el.getAttribute('data-uxi-widget-type') || '', around: autoChain(el)});
  }
  return out;
}
"""


# The choices showing on the page right now: list options, Workday prompt results, and result
# rows that are checkboxes (Workday's skills list). Each gets a data-jh-opt mark so we can click it.
PICK_JS = r"""
(arg) => {
  const prefix = typeof arg === 'string' ? arg : arg.prefix;
  const boxId = typeof arg === 'string' ? null : arg.box;
  const text = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length) &&
                        getComputedStyle(el).visibility !== 'hidden';
  // querySelectorAll that also looks inside web components (their "shadow roots")
  const deep = sel => {
    const found = [...document.querySelectorAll(sel)];
    const walk = root => root.querySelectorAll('*').forEach(e => {
      if (e.shadowRoot) { found.push(...e.shadowRoot.querySelectorAll(sel)); walk(e.shadowRoot); } });
    walk(document);
    return found;
  };
  // Choices already made (Workday's pills): never offered, clicking one could remove it
  const PICKED = '[data-automation-id="selectedItemList"], [data-automation-id="selectedItem"]';
  // An open list. Workday draws it in a layer at the end of the page; a list another box left open
  // can still be there too, so when an open layer has choices, only its choices count.
  const OPEN = '[data-popper-placement], [visibility="opened"], [data-automation-id="activeListContainer"]';
  // "No Items.", "No options available", 'No options found for "B.Tech". Try searching something else!'
  const NONE = /^(no (items|results?|matches|options)( (found|available))?\b|nothing found\b)/i;
  const words = el => (el.getAttribute('data-automation-label') || text(el)).replace(/\s+/g, ' ').trim();
  // Chosen already? A row's own tick box says it best: on some Workday sites the row the keyboard or
  // the mouse is on also says aria-selected, without being chosen.
  const tickOf = row => row.querySelector('input[type=checkbox], input[type=radio], [role=checkbox], [role=radio]');
  const isOn = row => {
    const t = tickOf(row);
    if (t) return t.matches('input') ? t.checked : t.getAttribute('aria-checked') === 'true';
    return row.getAttribute('aria-selected') === 'true' || row.getAttribute('aria-checked') === 'true' ||
      !!row.querySelector('[aria-checked="true"], [aria-selected="true"]');
  };
  // The part of a choice a person clicks: its words, not the empty end of a wide row
  const wordsOf = (row, t) => {
    let el = row.matches('[data-automation-label]') ? row : (row.querySelector('[data-automation-label]') || row);
    if (!visible(el)) el = row;
    for (const d of el.querySelectorAll('*')) if (el.contains(d) && visible(d) && text(d) === t) el = d;
    return el;
  };
  const rows = [], out = [];
  let none = false;
  const add = (row, t, target) => {
    t = (t || '').trim();
    if (!t) return;
    if (NONE.test(t) && t.length < 120) { none = true; return; }   // "No Items.": the search found nothing
    if (t.length > 150) return;
    rows.push(row);
    const id = prefix + out.length;
    target.setAttribute('data-jh-opt', id);
    const tick = row.querySelector('input[type=checkbox], input[type=radio], [role=checkbox], [role=radio]');
    if (tick) tick.setAttribute('data-jh-optbox', id);
    out.push({id, text: t, selected: isOn(row), box: !!tickOf(row), open: !!row.closest(OPEN)});
  };
  deep('[role="option"], [data-automation-id="menuItem"], [data-automation-id="promptLeafNode"], ' +
       '[data-automation-id="promptOption"]').forEach(el => {
    if (!visible(el) || el.closest(PICKED) || el.getAttribute('aria-disabled') === 'true' ||
        el.matches('.select2-results__message, .loading-results')) return;
    if (rows.some(r => r.contains(el))) return;          // a part of a choice that is already listed
    const le = el.matches('[data-automation-label]') ? el : el.querySelector('[data-automation-label]');
    const t = le ? words(le) : text(el);
    add(el, t, wordsOf(el, t));
  });
  // Select2 lists ("Searching...", "No results found" and group headings are not choices)
  deep('.select2-container--open .select2-results__option').forEach(el => {
    if (el.matches('.select2-results__message, .loading-results, [role="group"], [aria-disabled="true"]')) return;
    if (visible(el) && !rows.some(r => r.contains(el))) add(el, text(el), el);
  });
  // Result rows that are tick boxes (Workday's skills list on some sites)
  deep('[data-automation-id="checkboxPanel"], [role="listbox"] input[type=checkbox]').forEach(cb => {
    if (cb.closest(PICKED) || rows.some(r => r.contains(cb))) return;     // its row is already a choice
    const row = cb.closest('[role="option"], li, [data-automation-label]') || (cb.parentElement && cb.parentElement.parentElement);
    if (!row || !visible(row)) return;
    const t = (row.getAttribute('data-automation-label') || text(row)).replace(/\s+/g, ' ').trim();
    add(row, t, wordsOf(row, t));
  });
  // A list with no list markers at all (Kula: plain rows in a pop-up under the box). Looked for only next
  // to the box being filled: in its own area (no other question's box inside), a pop-up that showed up.
  if (!out.length && !none && boxId) {
    const box = document.querySelector(`[data-jh="${boxId}"]`);
    const BOXES = 'input:not([type=hidden]), select, textarea, button[aria-haspopup="listbox"], [role=combobox]';
    const POP = '[role=dialog], [role=listbox], [role=menu], [class*=popover], [class*=dropdown], ' +
                '[class*=suggest], [class*=autocomplete], [class*=results], [class*=options]';
    let area = box;
    for (let i = 0; box && i < 6 && area.parentElement; i++) {
      const p = area.parentElement;
      if ([...p.querySelectorAll(BOXES)].some(x => x !== box && !x.contains(box) && !box.contains(x) && visible(x))) break;
      area = p;
    }
    for (const pop of (box ? [...area.querySelectorAll(POP)] : [])) {
      if (!visible(pop) || pop.contains(box)) continue;
      // Down to the element that holds the rows. A row with only words inside (a <p> with a <b> on the
      // part you typed) is one row, not a wrapper to go into.
      let list = pop;
      while (list.children.length === 1 && list.firstElementChild.querySelector('p, div, li, a, button, section, ul, [role=option]'))
        list = list.firstElementChild;
      for (const row of list.children) {
        if (!visible(row) || row.querySelector('input, select, textarea')) continue;
        const t = text(row);
        add(row, t, wordsOf(row, t));
      }
      if (out.length || none) break;
    }
  }
  const opened = out.filter(o => o.open);
  return {opts: (opened.length ? opened : out).map(o => ({id: o.id, text: o.text, selected: o.selected, box: o.box})), none};
}"""
_pick_round = [0]
LAST_PICK = [""]   # the text of the choice clicked last (what really went into a drop-down)
LAST_NONE = [False]   # the open list said "No Items." the last time we looked
LAST_FAIL = [""]      # why the last pick failed: "not found" in the list, or "not kept" by the site
LAST_ALREADY = [False]   # the last pick was already chosen before (nothing was clicked)
LAST_HOW = [""]          # what made the last pick take: a click on its words, its tick box, or a full press
# Picks that went in and how (the choice's name and the way it took), for the layout file: if a site
# says a pick took when it didn't, the next fix can see which way it was.
PICK_LOG: list[dict] = []
SKILL_HELP = [None]   # run() puts Claude's other-names finder here (formai.skill_names), when Settings allow
SKILL_WIDER = [True]  # also a wider skill that is true for you, when no other name is in their list (Settings)
# Claude picking from a list (formai.pick): run() puts the picker in LIST_HELP when Settings allow, and
# apply_actions puts the box being filled in PICK_CONTEXT (its question, block, and your answers).
LIST_HELP = [None]
PICK_CONTEXT = [None]
LAST_AI = [False]     # the last pick was Claude's, from the list's own choices
LAST_TYPED = [False]  # no list showed up at all: the answer was typed in as it is (a plain box after all)
LAST_SEEN = [0]       # how many choices showed up when the last pick found no match
# Choices seen for questions that found no match: saved in the layout file so the filler can learn them.
NO_MATCH: list[dict] = []

# What a drop-down shows as chosen right now: the pills next to it (Workday), the words on a button
# drop-down, and every Workday pill on the page. Used to check that a click on a choice really took.
PICKS_JS = r"""
el => {
  const text = e => (e ? (e.innerText || e.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const words = e => { const l = e.matches('[data-automation-label]') ? e : e.querySelector('[data-automation-label]');
                       return (l ? l.getAttribute('data-automation-label') : text(e)).replace(/\s+/g, ' ').trim(); };
  const BOXES = 'input:not([type=hidden]), select, textarea, button[aria-haspopup="listbox"], [role=combobox]';
  const OPEN = '[data-popper-placement], [visibility="opened"], [data-automation-id="activeListContainer"]';
  // a box of another question (not one inside the open list of choices, and not a hidden one)
  const other = x => x !== el && !el.contains(x) && !x.contains(el) && !!(x.offsetWidth || x.offsetHeight) &&
    !x.closest(OPEN + ', [role="listbox"], [role="option"], [data-jh-opt], [data-automation-id="checkboxPanel"]') &&
    !x.hasAttribute('data-jh-optbox') && !(x.parentElement && x.parentElement.closest('[data-jh-opt]'));
  let c = el;                 // the box's own area: climb while no other question's box is inside
  for (let i = 0; i < 6 && c.parentElement; i++) {
    const p = c.parentElement;
    if ([...p.querySelectorAll(BOXES)].some(other)) break;
    c = p;
  }
  const pills = [...c.querySelectorAll('[data-automation-id="selectedItem"], li, [role="option"]')]
    .filter(p => !p.closest(OPEN)).map(words);
  const everywhere = [...document.querySelectorAll('[data-automation-id="selectedItem"]')].map(words);
  const typed = el.matches('input, textarea');
  return {pills, everywhere, own: typed ? '' : text(el), label: typed ? '' : (el.getAttribute('aria-label') || ''),
          workday: !!(c.querySelector('[data-automation-id="selectedItemList"]') ||
                      el.closest('[data-automation-id="multiSelectContainer"]'))};
}"""

# Where a choice stands after a click: gone (its list closed), ticked (its own tick box is ticked),
# on (the row says selected, and has no tick box: on Workday that can also mean "pointed at"), or there.
OPT_STATE_JS = """id => {
  const e = document.querySelector(`[data-jh-opt="${id}"]`);
  if (!e || !e.isConnected || !(e.offsetWidth || e.offsetHeight || e.getClientRects().length)) return 'gone';
  const row = e.closest('[role="option"], [data-automation-id="menuItem"]') || e;
  const t = row.querySelector('input[type=checkbox], input[type=radio], [role=checkbox], [role=radio]');
  if (t) return (t.matches('input') ? t.checked : t.getAttribute('aria-checked') === 'true') ? 'ticked' : 'there';
  return row.getAttribute('aria-selected') === 'true' || row.getAttribute('aria-checked') === 'true' ||
         !!row.querySelector('[aria-checked="true"], [aria-selected="true"]') ? 'on' : 'there';
}"""

# A full press on a choice's words (pointer down, mouse down, up, click), for lists that ignore a plain click.
PRESS_JS = """id => {
  const e = document.querySelector(`[data-jh-opt="${id}"]`);
  if (!e) return false;
  const r = e.getBoundingClientRect();
  const o = {bubbles: true, cancelable: true, composed: true, view: window, button: 0,
             clientX: r.left + Math.min(r.width / 2, 20), clientY: r.top + r.height / 2};
  for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
    e.dispatchEvent(t.startsWith('pointer') && window.PointerEvent ? new PointerEvent(t, o) : new MouseEvent(t, o));
  return true;
}"""

# The shape of a choice that didn't take (tag names and Workday names only, never any text), for the
# layout file, so the next fix can be made for the real page.
SHAPE_JS = """id => {
  const e = document.querySelector(`[data-jh-opt="${id}"]`);
  if (!e) return 'gone';
  const d = n => n.tagName.toLowerCase() + ['role', 'data-automation-id', 'aria-selected', 'aria-checked', 'type']
    .filter(a => n.getAttribute(a)).map(a => `[${a}=${n.getAttribute(a)}]`).join('');
  const up = [];
  for (let n = e, i = 0; n && i < 7; n = n.parentElement, i++) up.push(d(n));
  const row = e.closest('[role="option"], [data-automation-id="menuItem"]') || e.parentElement || e;
  return (up.join(' < ') + ' || row: ' + [...row.querySelectorAll('*')].slice(0, 14).map(d).join(' ')).slice(0, 700);
}"""

# Is a list open somewhere (one another box may have left open)?
OPEN_LIST_JS = """() => [...document.querySelectorAll('[data-popper-placement], [visibility="opened"], ' +
    '[data-automation-id="activeListContainer"], [role="listbox"]')]
  .some(e => e.getAttribute('data-automation-id') !== 'selectedItemList' &&
             !e.closest('[data-automation-id="selectedItemList"]') && !!(e.offsetWidth || e.offsetHeight))"""

# The box to type into: the box itself, or the search box Workday puts in its place after a click.
TYPE_TARGET_JS = """id => {
  let a = document.activeElement;
  while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
  const box = document.querySelector(`[data-jh="${id}"]`);
  const ok = e => !!e && e.tagName === 'INPUT' && !e.disabled && !e.readOnly && !!(e.offsetWidth || e.offsetHeight);
  const wrap = box && box.closest('[data-automation-id="multiSelectContainer"], [data-automation-id^="formField-"]');
  if (ok(a) && a !== box && (!ok(box) || (wrap && wrap.contains(a)))) { a.setAttribute('data-jh-type', id); return 'active'; }
  return 'box';
}"""


def _choices(frame, box_id: str | None = None) -> list[dict]:
    """The choices showing now. With box_id, also a list with no list markers that popped up next to that box."""
    _pick_round[0] += 1
    try:
        got = frame.evaluate(PICK_JS, {"prefix": f"o{_pick_round[0]}x", "box": box_id})
    except Exception:
        LAST_NONE[0] = False
        return []
    LAST_NONE[0] = bool(got.get("none"))
    return got.get("opts") or []


def _box_picks(frame, box) -> dict | None:
    """What the drop-down shows as chosen now (see PICKS_JS), or None if the box is gone."""
    try:
        return box.evaluate(PICKS_JS, timeout=1500)
    except Exception:
        return None


def _took(frame, opt_id: str, pick: str, before: dict | None, verify) -> bool:
    """Did the click on a choice really take? A pill with its name showed up, its row is ticked, the
    button shows it, or (on a simple list) the list closed. On Workday only a pill or a tick counts,
    and for a name with '+' or '#' only a pill with exactly that name (some sites save 'C++' as 'C')."""
    try:
        state = frame.evaluate(OPT_STATE_JS, opt_id)
    except Exception:
        state = "gone"
    special = bool(re.search(r"[+#]", pick))
    workday = bool(before and before.get("workday"))
    if not special and (state == "ticked" or (state == "on" and not workday)):
        return True                               # on Workday a row that only says "selected" may just be pointed at
    after = verify() if verify else None
    if before is not None and after is not None:
        want = _norm(pick)
        count = lambda s: sum(_norm(p) == want for p in s["pills"]) + sum(_norm(p) == want for p in s["everywhere"])
        if count(after) > count(before) or (after["own"] and _norm(after["own"]) == want) or \
                (after["label"] and want and f" {want} " in f" {_norm(after['label'])} "):
            return True
        if before.get("workday"):
            return False                          # Workday shows a pill for every real pick
        if before["own"] and is_placeholder(before["own"]) and is_placeholder(after["own"]):
            return False                          # the drop-down still says "Select One": nothing went in
    return state in ("gone", "on", "ticked")


def _took_soon(frame, opt_id: str, pick: str, before, verify, wait_ms: int = 1200) -> bool:
    waited = 0
    while True:
        if _took(frame, opt_id, pick, before, verify):
            return True
        if waited >= wait_ms:
            return False
        frame.wait_for_timeout(300)
        waited += 300


def _click_choice(frame, cand: dict, pick: str, verify=None) -> bool | None:
    """Click a choice on its words and check the site really took it. If it didn't: tick the row's own
    tick box, then try a full press. Stops as soon as it took, because a second click could undo a pick.
    None: the choice was a group that opened its own list (look again for the real choice there)."""
    before = verify() if verify else None
    workday = bool(before and before.get("workday"))
    LAST_FAIL[0], LAST_HOW[0] = "", "click"
    frame.locator(f'[data-jh-opt="{cand["id"]}"]').first.click(timeout=3000)
    if verify is None:
        return True
    if _took_soon(frame, cand["id"], pick, before, verify):
        return True
    try:
        state = frame.evaluate(OPT_STATE_JS, cand["id"])
    except Exception:
        state = "gone"
    if state == "gone" and workday:
        return None                  # a group ("Job Board >") opened its own list, or the list closed
    if state == "ticked" or (state == "on" and not workday):
        LAST_FAIL[0] = "changed"     # picked, but its pill shows another name: another click would undo it
        return False
    tick = frame.locator(f'[data-jh-optbox="{cand["id"]}"]').first
    if tick.count():
        LAST_HOW[0] = "tick box"
        try:
            tick.click(timeout=1500)
        except Exception:
            tick.dispatch_event("click")
        if _took_soon(frame, cand["id"], pick, before, verify):
            return True
    LAST_HOW[0] = "press"
    frame.evaluate(NO_SUBMIT_JS)
    frame.evaluate(PRESS_JS, cand["id"])
    return _took_soon(frame, cand["id"], pick, before, verify)


def _ai_ready() -> bool:
    """Can Claude pick from the list now? (Settings allow it, and we know which box and answer it's for.)"""
    return LIST_HELP[0] is not None and PICK_CONTEXT[0] is not None


def _ai_choice(texts: list[str]) -> str | None:
    """Claude's pick from these choices: always one of them exactly, or None (nothing fits, or no answer)."""
    try:
        got = LIST_HELP[0](PICK_CONTEXT[0], texts) if _ai_ready() else None
    except Exception:
        return None
    return got if isinstance(got, str) and got in texts else None


def _choose(frame, alts: list[str], wait_ms: int = 0, picker=None, verify=None, wait_empty_ms: int = 0,
            stale=frozenset(), settle_ms: int = 0, box_id: str | None = None, ai_ok: bool = False) -> bool:
    """Click the choice that matches one of the answers, in order. Waits up to wait_ms for the
    choices to show up (search results can be slow), or up to wait_empty_ms while nothing new has shown
    up at all (stale: the choices the last search left on the page). With settle_ms, it stops sooner when
    new results have shown up and stayed the same that long without a match. With verify (what the box
    shows as chosen), a click only counts when the site really took it. Returns True if a choice went in.
    When Claude can pick (_ai_ready), a pick the rules aren't sure of is not clicked: with ai_ok, Claude
    looks at the whole list once it stops changing and picks one of its choices, or none; without ai_ok,
    it's left for a later look with Claude (the caller's second round)."""
    waited, last, since = 0, None, 0
    LAST_ALREADY[0] = LAST_AI[0] = False

    def take(cands: list[dict], texts: list[str], pick: str, how: str = ""):
        """Click this choice. True: it went in. False: the site didn't keep it. None: the list changed."""
        cand = cands[texts.index(pick)]
        if cand.get("selected"):
            # Already chosen: clicking it again would undo it. But a Workday row with no tick box that
            # says "selected" while the box has no pill of that name is only pointed at: click it.
            now = verify() if verify and not cand.get("box") else None
            if now is None or not now.get("workday") or any(
                    _norm(p) == _norm(pick) for p in (now.get("pills") or []) + (now.get("everywhere") or [])):
                LAST_PICK[0], LAST_ALREADY[0] = pick, True
                PICK_LOG.append({"wanted": alts[:2], "choice": pick, "how": "was there" + how})
                return True
        try:
            took = _click_choice(frame, cand, pick, verify)
        except Exception:
            took = None                          # the list changed under the click: look again
        if took:
            LAST_PICK[0] = pick
            PICK_LOG.append({"wanted": alts[:2], "choice": pick, "how": LAST_HOW[0] + how})
            return True
        if took is False:
            try:
                shape = frame.evaluate(SHAPE_JS, cand["id"])
            except Exception:
                shape = ""
            NO_MATCH.append({"wanted": alts[:4], "choices": [pick], "not_kept": shape})
            LAST_FAIL[0], LAST_SEEN[0] = LAST_FAIL[0] or "not kept", len(texts)
            return False
        return None

    while True:
        cands = _choices(frame, box_id)
        texts = [c["text"] for c in cands]
        pick, sure = _rule_pick(alts, texts, picker)
        if pick is not None and (sure or not _ai_ready()):
            took = take(cands, texts, pick)
            if took is not None:
                return took
        nothing_new = not (set(texts) - set(stale)) and not LAST_NONE[0]
        if texts != last:
            last, since = texts, waited
        settled = bool(settle_ms and texts and not nothing_new and waited - since >= settle_ms)
        if settled or waited >= (max(wait_ms, wait_empty_ms) if nothing_new else wait_ms) or \
                (LAST_NONE[0] and waited >= 2000):
            if ai_ok and texts and _ai_ready():
                # Nothing in the list is surely your answer: Claude sees every choice and picks the one that
                # fits, or none. It only ever gets a choice that is really in the list.
                choice = _ai_choice(texts)
                if choice is not None:
                    cands = _choices(frame, box_id)         # read again: Claude took a while
                    texts = [c["text"] for c in cands]
                    took = take(cands, texts, choice, " (Claude)") if choice in texts else None
                    if took:
                        LAST_AI[0] = True
                        return True
                    if took is False:
                        return False
                elif not _ai_ready():
                    # Claude couldn't answer at all (plan limit, signed out): the rules' own pick, as before
                    cands = _choices(frame, box_id)
                    texts = [c["text"] for c in cands]
                    pick, _ = _rule_pick(alts, texts, picker)
                    took = take(cands, texts, pick) if pick is not None else None
                    if took is not None:
                        return took
            NO_MATCH.append({"wanted": alts[:4], "choices": texts[:60]})
            LAST_FAIL[0], LAST_SEEN[0] = "not found", len(texts)
            return False
        frame.wait_for_timeout(500)
        waited += 500


def _close_lists(frame) -> None:
    """Close a list another box left open (Escape), so its choices never mix with the next box's."""
    try:
        if frame.evaluate(OPEN_LIST_JS):
            frame.page.keyboard.press("Escape")
            frame.wait_for_timeout(250)
    except Exception:
        pass


def _typing_target(frame, box, box_id: str | None):
    """The box to type a search into: the box, or the search box the site swapped in after the click."""
    if not box_id:
        return box
    try:
        if frame.evaluate(TYPE_TARGET_JS, box_id) == "active":
            return frame.locator(f'[data-jh-type="{box_id}"]').first
    except Exception:
        pass
    return box


def _count_choices(frame) -> int:
    return len(_choices(frame))


# Blocks any form submit on the page for 2 seconds. Used around the one key press that could
# send a form (Enter in a search box), so the filler can never submit an application.
NO_SUBMIT_JS = """() => {
  const stop = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  window.addEventListener('submit', stop, true);
  setTimeout(() => window.removeEventListener('submit', stop, true), 2000);
}"""


def _search_terms(alts: list[str]) -> list[str]:
    """What to type into a search list: your answers, then the first part of a long one ('Gurugram' for
    'Gurugram, India'), since a search often finds nothing for the whole thing."""
    heads = [a.split(",")[0].strip() for a in alts if "," in a]
    return list(dict.fromkeys(t for t in list(alts) + heads if t.strip()))


def _combobox(frame, box, alts: list[str], enter_ok: bool = False, picker=None, box_id: str | None = None,
              free_text: bool = False) -> bool:
    """A custom drop-down you type into: type the answer, then click an option only if its text
    really matches. Workday's search boxes show choices only after Enter (enter_ok); Enter is
    pressed only there, with form submits blocked. If nothing matches, the box is cleared.
    When Claude can pick (Settings), a second round types again the searches that showed choices, and
    Claude picks from what shows up. free_text: a box we only guessed is a search list (its grey hint says
    "Search..."): if no list shows up at all, it's a plain box, and your answer is typed in as it is."""
    verify = lambda: _box_picks(frame, box)
    LAST_TYPED[0] = False
    terms = _search_terms(alts)
    # A search box (Workday) is typed into without a click first: a click can open its A-to-Z list, and
    # then Enter doesn't search. If the first search shows nothing at all, it's tried once with a click,
    # and the way that showed something is kept for the other spellings.
    mode = None if enter_ok else "click"
    showed, listed = [], False    # searches whose list had choices (none matched); any list at all

    def search(value: str, how: str, ai_ok: bool = False) -> bool:
        _close_lists(frame)
        if how == "type":
            box.focus(timeout=2000)
        else:
            try:
                box.click(timeout=3000)
            except Exception:
                box.focus(timeout=2000)
        field = _typing_target(frame, box, box_id)
        stale = frozenset(c["text"] for c in _choices(frame, box_id))   # what showed before this search
        field.fill(value[:60], timeout=3000)
        frame.wait_for_timeout(600)
        if enter_ok:                              # Workday searches only after Enter
            frame.evaluate(NO_SUBMIT_JS)
            field.press("Enter")
        # Results that come over the network can be slow: wait for new ones (a while, or until they stay)
        if _choose(frame, [value] + alts, wait_ms=3000 if enter_ok else 2500, picker=picker, verify=verify,
                   stale=stale, settle_ms=0 if enter_ok else 800, box_id=box_id, ai_ok=ai_ok):
            return True
        field.fill("", timeout=2000)
        return False

    for value in terms:
        for how in ([mode] if mode else ["type", "click"]):
            if search(value, how):
                return True
            if LAST_NONE[0] or LAST_SEEN[0]:          # it searched (found nothing that fits): keep this way
                listed = True
                if LAST_SEEN[0]:
                    showed.append(value)
                mode = mode or how
                break
        mode = mode or "type"
    # Nothing in their list was surely your answer: Claude looks at what came up (at most two searches)
    if _ai_ready():
        for value in showed[:2]:
            if search(value, mode or "type", ai_ok=True):
                return True
    _close_lists(frame)
    if free_text and not listed and terms:
        box.fill(terms[0][:250], timeout=3000)       # no list at all: a plain box after all
        LAST_PICK[0], LAST_TYPED[0] = terms[0][:250], True
        return True
    return False


# Words a list adds to a skill's name ('Java Programming', 'MySQL Database'). Not 'framework' or 'tools':
# 'CSS Framework' is not CSS.
SKILL_FILLER = re.compile(r"\b(programming\s+languages?|programming|languages?|library|libraries|"
                          r"software|database|db)\b")
VENDOR = re.compile(r"^(google|microsoft|amazon|apache|oracle)\s+")


def _skill_key(text: str) -> str:
    """A skill's core name: 'Java (Programming Language)' -> 'java', 'Google Firebase' -> 'firebase',
    'React.js' -> 'react', 'HTML5' -> 'html'. 'Java 3D' stays 'java 3d': a different skill."""
    n = _norm(re.sub(r"\([^)]*\)", " ", text))
    n = re.sub(r"\s*\bjs$", "", n)
    n = re.sub(r"(?<=[a-z+#])\s*\d+(\s\d+)*$", "", n)
    n = VENDOR.sub("", SKILL_FILLER.sub(" ", n).strip())
    return " ".join(n.split())


def _is_short_for(short: str, name: str) -> bool:
    """'SQL' is short for 'Structured Query Language', 'JWT' for 'JSON Web Token'. 'Java' is not short
    for 'Processing', and 'Java' isn't short for 'JavaFX' (a short name comes from 2 or more words)."""
    s = re.sub(r"[^a-z0-9]", "", short.lower())
    words = [w for w in _norm(name).split() if w not in ("and", "of", "the", "for")]
    letters = "".join(words)
    if len(words) < 2 or not s or s[0] != letters[:1] or len(s) * 2 > len(letters):
        return False
    rest = iter(letters)
    return all(ch in rest for ch in s)         # its letters, in order


def _paren_short(option: str, names: set) -> bool:
    """'Structured Query Language (SQL)' for 'SQL': the part in brackets is a short name of the rest."""
    paren = re.search(r"\(([^)]*)\)", option)
    return bool(paren) and _norm(paren.group(1)) in names and _is_short_for(paren.group(1), option[:paren.start()])


def pick_skill(skill: str, options: list[str], terms: list[str] | None = None) -> str | None:
    """The option that really is this skill (terms: its other names, see _skill_names), or None.
    Never a look-alike, never 'C STL' for 'C++ STL', and never 'Processing (Java)' for 'Java'."""
    want = _norm(skill)
    for o in options:
        if _norm(o) == want:
            return o
    names = [skill] + (terms or [])
    plains = {_plain_name(t) for t in names} - {""}
    for o in options:                        # 'Java (Programming Language)', 'Google Firebase'
        if _plain_name(o) in plains:
            return o
    keys = {_skill_key(t) for t in names} - {""}
    shorts = {_norm(t) for t in names} | keys
    for o in options:                        # 'Cascading Style Sheets (CSS)' for CSS
        if _paren_short(o, shorts):
            return o
    return next((o for o in options if _skill_key(o) in keys), None)    # 'Java Programming', 'HTML5'


def _plain_name(text: str) -> str:
    """For comparing skill names exactly: 'Google Firebase' -> 'firebase', 'JSON Web Token (JWT)' ->
    'json web token', 'Payment Gateways' -> 'payment gateway'. Unlike _skill_key, 'CSS Framework' stays
    'css framework' (it isn't 'CSS')."""
    n = VENDOR.sub("", _norm(re.sub(r"\([^)]*\)", " ", text))).strip()
    return re.sub(r"(?<=\w{3})s$", "", n)


def _is_named(name: str, option: str) -> bool:
    """Is this option exactly the skill `name` (one of the other names Claude gave)?"""
    n = _plain_name(name)
    return bool(n) and (_plain_name(option) == n or _paren_short(option, {_norm(name)}))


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


# Some sites' skill search turns '+' into a space, both when searching ('C++' finds 'C') and when saving
# a skill that isn't in their list ('C++ STL' is saved as 'C STL'). So for these skills the filler also
# searches other names without a '+', and from those it only ever takes a real list entry for the skill
# (like 'C++ (Programming Language)'), or a name below that is the same skill.
SKILL_SEARCH_ALSO = {"c++": ["CPP", "Programming Language"], "c++ stl": ["Standard Template Library", "STL"]}
SAME_SKILL = {"c++ stl": ["Standard Template Library", "STL", "C++ Standard Template Library"]}   # the same skill


def _skill_simpler(skill: str) -> str:
    simpler = re.sub(r"\.?js$", "", skill.strip(), flags=re.I).strip()
    if simpler == skill.strip() and len(skill.split()) > 2:
        simpler = " ".join(skill.split()[:2])
    return simpler if simpler and simpler != skill.strip() else ""


def _skill_terms(skill: str) -> list[str]:
    """What to search for: the skill, then a simpler name ('React.js' -> 'React', long names -> 2 words),
    then the other names in SKILL_SEARCH_ALSO."""
    terms = [skill] + ([_skill_simpler(skill)] if _skill_simpler(skill) else [])
    return list(dict.fromkeys(terms + SKILL_SEARCH_ALSO.get(_norm(skill), [])))


def _skill_names(skill: str) -> list[str]:
    """The names that count as this skill when picking: the skill, its simpler name, and SAME_SKILL."""
    names = [skill] + ([_skill_simpler(skill)] if _skill_simpler(skill) else [])
    return list(dict.fromkeys(names + SAME_SKILL.get(_norm(skill), [])))


def _add_skills(frame, box, skills: list[str], enter_ok: bool, box_id: str | None = None,
                refused: list | None = None, picked: list | None = None,
                broken: list | None = None) -> tuple[list[str], list[str]]:
    """Workday's skills box: type a skill, (Enter,) pick it from the list; one by one. A skill counts as
    added only when its pill really shows up next to the box. Skills their list has but the site didn't
    keep (or changed when saving) go into 'refused' (when a list is given) instead of the not-found list.
    'picked' (when given) gets what really went in: 'C++ STL (as Standard Template Library)'.
    'broken' (when given) gets the skills whose '+' or '#' the site's search dropped ('C++' came back as 'C')."""
    added, not_found = [], []
    verify = lambda: _box_picks(frame, box)
    _close_lists(frame)
    try:
        box.focus(timeout=3000)          # no click: typing and Enter is how this search works
    except Exception:
        pass
    field = _typing_target(frame, box, box_id)

    def search(term: str, wanted: str, picker, wait_ms: int, wait_empty_ms: int) -> bool:
        stale = {c["text"] for c in _choices(frame)}    # the last search's list, still showing
        field.fill(term[:60], timeout=3000)
        frame.wait_for_timeout(500)
        if enter_ok:
            frame.evaluate(NO_SUBMIT_JS)
            field.press("Enter")
        # results that came and stay the same for a second without a match: it isn't there
        return _choose(frame, [wanted], wait_ms=wait_ms if enter_ok else 0, verify=verify,
                       wait_empty_ms=wait_empty_ms if enter_ok else 0, stale=stale, picker=picker, settle_ms=1000)

    # Not in their list, and this site doesn't take your own: the other names their list may use
    # ('JSON Web Token' for 'JWT Authentication'), then (Settings) a wider skill that is true for you
    # ('Payment Gateways' for 'Razorpay'). Claude only gives names; only an option with exactly one of
    # those names is picked, never a look-alike. A name already in the box (from another of your skills)
    # covers this skill too.
    def other_names(got: dict) -> bool:
        nonlocal field
        names = list(got.get("same") or []) + (list(got.get("wider") or []) if SKILL_WIDER[0] else [])
        for name in names:
            now = verify() or {}
            here = next((p for p in (now.get("pills") or []) + (now.get("everywhere") or []) if _is_named(name, p)),
                        None)
            if here:
                LAST_PICK[0] = here
                return True
            try:
                if search(name, name, lambda texts, nm=name: next((o for o in texts if _is_named(nm, o)), None),
                          2500, 2500):
                    return True
            except Exception:
                field = _typing_target(frame, box, box_id)
        return False

    def names_for(want: list[str], ask: bool) -> dict:
        try:
            return SKILL_HELP[0](want, ask) or {} if SKILL_HELP[0] is not None else {}
        except Exception:
            return {}

    tried = set()          # skills whose other names were already tried
    for skill in skills[:80]:
        ok, why = False, ""
        for attempt in (1, 2):                     # a second go only if the box was drawn again mid-way
            try:
                for term in _skill_terms(skill):
                    # A skill that isn't in their list can take a few seconds to show up (to add as your own)
                    if search(term, skill, lambda texts, sk=skill: pick_skill(sk, texts, _skill_names(sk)),
                              3000, 6000):
                        ok = True
                        if picked is not None:
                            picked.append(skill if _norm(LAST_PICK[0]) == _norm(skill)
                                          else f"{skill} (as {LAST_PICK[0]})")
                        break
                    why = why or LAST_FAIL[0]
                    seen = NO_MATCH[-1]["choices"] if NO_MATCH else []
                    if broken is not None and re.search(r"[+#]", term) and skill not in broken and any(
                            _norm(o) == _norm(re.sub(r"[+#]", " ", term)) for o in seen):
                        broken.append(skill)               # the site read 'C++' as 'C': its search drops the '+'
                break
            except Exception:
                field = _typing_target(frame, box, box_id)
        if not ok and why not in ("not kept", "changed"):
            known = names_for([skill], False).get(skill)     # names Claude gave before: try them now
            if known:
                tried.add(skill)
                if other_names(known):
                    ok = True
                    if picked is not None:
                        picked.append(f"{skill} (as {LAST_PICK[0]})")
        if ok:
            added.append(skill)
        elif why in ("not kept", "changed") and refused is not None:
            refused.append(skill)
        else:
            not_found.append(skill)

    rest = [s for s in not_found if s not in tried]
    if rest:                                          # ask Claude once for all the new ones
        more = names_for(rest, True)
        for skill in rest:
            if more.get(skill) and other_names(more[skill]):
                not_found.remove(skill)
                added.append(skill)
                if picked is not None:
                    picked.append(f"{skill} (as {LAST_PICK[0]})")
    try:
        field.fill("", timeout=2000)
    except Exception:
        pass
    _close_lists(frame)
    return added, not_found


# Workday shows no Work Experience / Education blocks until you press "Add" under each heading.
# This finds those Add buttons (never anything else) and counts the blocks already there.
ADD_JS = r"""
() => {
  const text = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const visible = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const HEAD = 'h1, h2, h3, h4, h5, h6, [role=heading], legend';
  const kindOf = t => {
    t = (t || '').replace(/^\s*add(\s+another)?\s*/i, '');
    return /work\s*experience|employment|^\s*experience\b/i.test(t) ? 'job' : /education/i.test(t) ? 'edu' :
           /^\s*languages?\b/i.test(t) ? 'lang' : /^\s*websites?\b/i.test(t) ? 'web' : '';
  };
  // A plain line of text that is only a section's name, in the button's own row (Kula: "Education  [Add]")
  const NAME = /^\s*(work\s*experience|employment(\s*history)?|experience|education|languages?|websites?)\s*:?\s*$/i;
  // A heading that says nothing about the section: a date's own parts ("From", "To (Actual or Expected)")
  const minor = t => !t || /^(from|to|start|end|dates?|month|year)\b/i.test(t);
  const named = el => { const by = el.getAttribute('aria-labelledby');
    return (by ? by.split(/\s+/).map(id => text(document.getElementById(id))).join(' ') : '') ||
           el.getAttribute('aria-label') || ''; };
  const out = [];
  for (const b of document.querySelectorAll('button')) {
    const t = text(b), al = b.getAttribute('aria-label') || '';
    if (!visible(b) || b.disabled || !(/^add(\s+another)?$/i.test(t) || /^add\b/i.test(al))) continue;
    if (b.type === 'submit' && b.form) continue;
    let kind = kindOf(al);
    for (let p = b.parentElement, i = 0; !kind && p && i < 8; i++, p = p.parentElement) {
      const nm = named(p);
      if (nm && kindOf(nm)) { kind = kindOf(nm); break; }       // the section's own name
      const before = [...p.querySelectorAll(HEAD)].filter(h => h.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
        .map(text).filter(h => !minor(h));
      if (before.length) { kind = kindOf(before[before.length - 1]); break; }
      if (i < 2) {
        const plain = [...p.querySelectorAll('p, span, div, label, strong')].filter(e => !e.childElementCount &&
          NAME.test(text(e)) && visible(e) && (e.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING));
        if (plain.length) { kind = kindOf(text(plain[plain.length - 1])); break; }
      }
    }
    if (!kind) continue;
    b.setAttribute('data-jh-add', kind);
    out.push({kind, label: (t + ' ' + al).trim().slice(0, 80)});
  }
  // The blocks already there, by their titles ("Work Experience 2"), wherever the page puts the title:
  // a heading, a plain line of text, or the name a block's area is given (aria-labelledby).
  const BLOCK = /^(work\s*experience|employment(?:\s*history)?|experience|education|languages?|websites?)\s*#?\s*(\d+)$/i;
  const nums = {job: new Set(), edu: new Set(), lang: new Set(), web: new Set()};
  const note = t => { const m = (t || '').replace(/\s+/g, ' ').trim().match(BLOCK);
                      if (!m) return;
                      const k = /experience|employment/i.test(m[1]) ? 'job' : kindOf(m[1]);
                      if (k) nums[k].add(m[2]); };
  for (const el of document.querySelectorAll('h1, h2, h3, h4, h5, h6, [role=heading], legend, label, div, span, p')) {
    if (el.children.length > 2 || (el.textContent || '').length > 40 || !visible(el)) continue;
    note(text(el));
  }
  document.querySelectorAll('[aria-labelledby], [role=group][aria-label]').forEach(el => note(named(el)));
  return {buttons: out, job: nums.job.size, edu: nums.edu.size, lang: nums.lang.size, web: nums.web.size};
}"""

_ADD_SEEN: dict = {}   # blocks seen at the last look, per frame and kind (see add_blocks)


def add_blocks(frame, want: dict, clicks: dict, seen: dict | None = None) -> list[str]:
    """Press Workday's Add button under Work Experience / Education / Languages / Websites until there's
    a block for each job, the college, English and your links. One press per kind per look; never more
    than 'want' presses. A press waits until the page has stopped changing: the blocks the site makes
    from your resume can show up a moment after the Add buttons, and they count too."""
    seen = _ADD_SEEN if seen is None else seen
    try:
        info = frame.evaluate(ADD_JS)
    except Exception:
        return []
    pressed = []
    for kind in ("job", "edu", "lang", "web"):
        key = (id(frame), kind)
        have_button = any(b["kind"] == kind for b in info["buttons"])
        steady = seen.get(key) == (info[kind], have_button)    # the same as at the last look (a new step isn't)
        seen[key] = (info[kind], have_button)
        if steady and have_button and info[kind] < want.get(kind, 0) and clicks.get(kind, 0) < want.get(kind, 0):
            try:
                frame.evaluate(NO_SUBMIT_JS)
                frame.locator(f'[data-jh-add="{kind}"]').first.click(timeout=3000)
                clicks[kind] = clicks.get(kind, 0) + 1
                seen[key] = (info[kind] + 1, True)   # the block this press adds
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
    try:
        if _same_phone_with_prefix(box.input_value(timeout=1500), phone):   # some boxes reformat as you type
            box.fill("", timeout=3000)
            box.press_sequentially(phone, delay=40, timeout=5000)
        box.blur(timeout=2000)
    except Exception:
        pass             # the site drew the box again while we typed: the next look checks the new one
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


def _upload_took(frame, box, name: str, wait_s: float = 15) -> bool:
    """The file is in the box, or the page now shows its name. Workday takes the file, uploads it (slow on
    a slow connection), empties the box and then shows the name, so this waits up to wait_s seconds."""
    end = time.time() + wait_s
    while time.time() < end:
        frame.wait_for_timeout(500)
        try:
            if box.evaluate("e => e.files.length", timeout=1000):
                return True
        except Exception:
            pass   # the box was swapped out after the upload
        try:
            if frame.evaluate("n => document.body.innerText.includes(n)", name):
                return True
        except Exception:
            pass
    return False


def _listbutton(frame, box, alts: list[str], picker=None, box_id: str | None = None) -> bool:
    """A drop-down that is a button: open it, click the matching option (or the one Claude picks from
    its choices, when the rules aren't sure), or close it again."""
    _close_lists(frame)
    frame.evaluate(NO_SUBMIT_JS)
    box.click(timeout=3000)
    if _choose(frame, alts, wait_ms=1500, picker=picker, verify=lambda: _box_picks(frame, box), box_id=box_id,
               ai_ok=True):
        return True
    frame.page.keyboard.press("Escape")
    return False


def _select2(frame, box, alts: list[str], search: list[str], picker=None, box_id: str | None = None) -> bool:
    """A Select2 drop-down: open it and click a matching choice. Long lists load by search,
    so if nothing matches, type each answer into its search box and look again. Then (Settings) Claude
    picks from what the searches showed, or from the whole list."""
    frame.evaluate(NO_SUBMIT_JS)
    box.evaluate("e => e.scrollIntoView({block: 'center'})")   # away from sticky headers
    try:
        box.click(timeout=2000)
    except Exception:          # a cookie banner or header still covers it: open it with the keyboard
        box.focus(timeout=2000)
        box.press("Space")
    verify = lambda: _box_picks(frame, box)
    if _choose(frame, alts, wait_ms=2000, picker=picker, verify=verify, box_id=box_id):
        return True
    whole_list = LAST_SEEN[0]
    showed = []
    field = frame.locator(".select2-container--open .select2-search__field").first
    if field.count():
        for value in search:
            field.fill(value[:60], timeout=2000)
            if _choose(frame, [value] + alts, wait_ms=2500, picker=picker, verify=verify, box_id=box_id):
                return True
            if LAST_SEEN[0]:
                showed.append(value)
        for value in (showed[:2] if _ai_ready() else []):
            field.fill(value[:60], timeout=2000)
            if _choose(frame, [value] + alts, wait_ms=2500, picker=picker, verify=verify, box_id=box_id, ai_ok=True):
                return True
        field.fill("", timeout=2000)
    if _ai_ready() and whole_list and not showed:    # a short list with no search: Claude sees all of it
        if _choose(frame, alts, wait_ms=1500, picker=picker, verify=verify, box_id=box_id, ai_ok=True):
            return True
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
    return [t for t in dict.fromkeys(texts) if not is_placeholder(t)][:formai.MAX_CHOICES]


def _still_empty(frame, f: dict) -> dict | None:
    """The box as it is now, if it's still empty (you may have filled it while Claude was thinking).
    Drop-downs get their real choices read first. None if it's filled or gone."""
    box = frame.locator(f'[data-jh="{f["id"]}"]')
    kind = f["kind"]
    if kind == "radio":
        if not frame.locator(f'[data-jh^="{f["id"]}-"]').count():
            return None                               # gone: the page moved on
        picked = frame.locator(f'[data-jh^="{f["id"]}-"]').evaluate_all(
            "els => els.some(e => e.checked || e.getAttribute('aria-checked') === 'true')")
        return None if picked else f
    if not box.count():
        return None
    if kind == "checkbox":
        return None if box.is_checked(timeout=1000) else f
    if kind == "rich":
        return None if box.inner_text(timeout=1000).strip() else f
    if kind in ("text", "textarea", "date", "combobox"):
        return None if box.input_value(timeout=1000).strip() else f
    if kind == "select":
        now = box.evaluate("e => e.selectedIndex >= 0 ? e.options[e.selectedIndex].text : ''")
        return f if is_placeholder(now or "") else None
    if kind in ("listbutton", "select2"):
        now = box.inner_text(timeout=1000)
        if not is_placeholder(now):
            return None
        return f if f.get("options") else f | {"options": _peek(frame, box, kind)}
    return f


# Boxes Claude filled get a yellow outline, so you can find and check them quickly.
MARK_JS = """ids => {
  const all = [];
  const walk = root => root.querySelectorAll('*').forEach(e => { all.push(e); if (e.shadowRoot) walk(e.shadowRoot); });
  walk(document);
  ids.forEach(id => all.filter(e => { const v = e.getAttribute('data-jh') || ''; return v === id || v.startsWith(id + '-'); })
    .forEach(e => {
      const t = e.type === 'radio' ? (e.closest('label') || e.parentElement) : e;
      t.style.outline = '3px solid #f2b705'; t.style.outlineOffset = '2px';
      t.setAttribute('title', 'Filled by Claude: please check');
    }));
}"""


# Boxes still empty get a red dashed outline with the reason (hover over it); boxes filled since lose it.
OUTLINE_JS = """({red, clear}) => {
  const all = [];
  const walk = root => root.querySelectorAll('*').forEach(e => { all.push(e); if (e.shadowRoot) walk(e.shadowRoot); });
  walk(document);
  const find = id => all.filter(e => { const v = e.getAttribute('data-jh') || ''; return v === id || v.startsWith(id + '-'); })
    .map(e => e.type === 'radio' ? (e.closest('label') || e.parentElement) : e);
  clear.forEach(id => find(id).forEach(t => { if (t.style.outline.includes('dashed')) { t.style.outline = ''; t.removeAttribute('title'); } }));
  red.forEach(([id, why]) => find(id).forEach(t => {
    t.style.outline = '3px dashed #d33'; t.style.outlineOffset = '2px';
    t.setAttribute('title', 'job-hunter left this empty: ' + why);
  }));
}"""

# A small note in the corner of the form window: what was filled, and what's still empty and why.
# Text only (never the page's HTML), and nothing in it can send the form.
PANEL_JS = """(info) => {
  if (window.__jhPanelClosed) return;
  let box = document.getElementById('jh-review');
  if (!box) {
    box = document.createElement('div');
    box.id = 'jh-review';
    box.setAttribute('style', 'position:fixed;top:10px;right:10px;z-index:2147483647;max-width:360px;max-height:55vh;' +
      'overflow:auto;background:#fffbe6;border:2px solid #f2b705;border-radius:8px;padding:8px 12px;' +
      'font:13px/1.45 sans-serif;color:#222;box-shadow:0 2px 12px rgba(0,0,0,.25)');
    document.documentElement.appendChild(box);
  }
  box.textContent = '';
  const add = (tag, text, style) => { const e = document.createElement(tag); e.textContent = text;
    if (style) e.setAttribute('style', style); box.appendChild(e); return e; };
  const x = add('button', '×', 'float:right;border:0;background:none;font-size:18px;line-height:1;cursor:pointer');
  x.type = 'button';
  x.addEventListener('click', () => { window.__jhPanelClosed = true; box.remove(); });
  add('div', 'job-hunter', 'font-weight:bold');
  add('div', info.head);
  if (info.empty.length) {
    add('div', 'Still empty (red dashed outline):', 'margin-top:6px;font-weight:bold;color:#b22');
    const ul = add('ul', '', 'margin:2px 0 0 18px;padding:0');
    info.empty.forEach(t => { const li = document.createElement('li'); li.textContent = t; ul.appendChild(li); });
  }
  add('div', 'Nothing was submitted. Check every box, then press Next or Submit yourself.', 'margin-top:6px;color:#555');
}"""


# The Pause / Resume button in the form window's bottom-left corner. A click is only written down on the
# page (data-jh-want); the filler takes it on its next look (every 2 seconds) and, mid-fill, before each box.
# take=True: also return that click and clear it. The button shows the filler's own state otherwise.
PAUSE_JS = """({paused, take}) => {
  const root = document.documentElement;
  let want = null;
  if (take) { want = root.getAttribute('data-jh-want'); root.removeAttribute('data-jh-want'); }
  let b = document.getElementById('jh-pause');
  if (!b) {
    b = document.createElement('button');
    b.id = 'jh-pause';
    b.type = 'button';
    b.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation();
      const was = b.getAttribute('data-paused') === '1';
      root.setAttribute('data-jh-want', was ? 'resume' : 'pause');
      b.setAttribute('data-paused', was ? '0' : '1');
      b.textContent = was ? 'Starting again...' : 'Pausing...';
    });
    root.appendChild(b);
  }
  if (!root.hasAttribute('data-jh-want')) {
    b.setAttribute('data-paused', paused ? '1' : '0');
    b.textContent = paused ? 'Paused: fill this page yourself. Click to resume' : 'Pause the filler';
  }
  b.setAttribute('style', 'position:fixed;left:10px;bottom:10px;z-index:2147483647;border-radius:8px;' +
    'padding:8px 14px;font:bold 13px/1.3 sans-serif;color:#222;cursor:pointer;box-shadow:0 2px 12px rgba(0,0,0,.25);' +
    (b.getAttribute('data-paused') === '1' ? 'background:#f2b705;border:2px solid #9a7300'
                                           : 'background:#fffbe6;border:2px solid #f2b705'));
  return want;
}"""
WANT_JS = "() => document.documentElement.getAttribute('data-jh-want')"


def _open_and_pick(frame, a: dict, box, alts: list[str], search: list[str], picker=None) -> bool:
    """Pick from a drop-down whose choices show only after it opens, whatever kind it is."""
    if a["kind"] == "combobox":
        return _combobox(frame, box, search, enter_ok=bool(a.get("prompt")), picker=picker, box_id=a.get("id"),
                         free_text=bool(a.get("search")))
    if a["kind"] == "select2":
        return _select2(frame, box, alts, search, picker=picker, box_id=a.get("id"))
    return _listbutton(frame, box, alts, picker=picker, box_id=a.get("id"))


# Not a place: a list of cities never gets a near look-alike for these ("Remote, Oregon" is not "Remote")
NOT_A_PLACE = re.compile(r"^\s*(remote|anywhere|work\s*from\s*home|wfh|hybrid|online|virtual)\b", re.I)
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]


def _not_a_place_pick(value: str, texts: list[str]) -> str | None:
    """'Remote' in a list: the choice that says just that, else the only one that holds the word and isn't a
    place ('Fully Remote' yes; 'Remote, Oregon, United States' no: a place has commas)."""
    nv = _norm(value)
    same = next((t for t in texts if _norm(t) == nv), None)
    if same or not nv:
        return same
    hits = [t for t in texts if "," not in t and f" {nv} " in f" {_norm(t)} "]
    return hits[0] if len(hits) == 1 else None

# The date picker many React sites use (react-datepicker): what it shows now.
RDP_JS = """() => {
  const vis = e => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const pop = [...document.querySelectorAll('.react-datepicker')].filter(vis).pop();
  if (!pop) return null;
  const head = pop.querySelector('.react-datepicker-year-header, .react-datepicker__current-month');
  return {mode: pop.querySelector('.react-datepicker__month-text') ? 'month' :
                pop.querySelector('.react-datepicker__year-text') ? 'year' : 'day',
          head: head ? head.textContent.trim() : '',
          years: [...pop.querySelectorAll('.react-datepicker__year-text')].map(e => e.textContent.trim())};
}"""


def _rdp_date(frame, box, value: str) -> str:
    """Pick a month (or a year) in a react-datepicker pop-up: open it, go to the year, click the month.
    Typing doesn't work there: the box empties itself when you leave it. Returns "" when it went in,
    else why not (shown on the box)."""
    m = re.fullmatch(r"\s*(\d{1,2})\s*[/\-.]\s*(\d{4})\s*", value) or re.fullmatch(r"\s*(\d{4})\s*", value)
    if not m:
        return "this date isn't month and year"
    month, year = (int(m.group(1)), int(m.group(2))) if m.lastindex == 2 else (None, int(m.group(1)))
    box.scroll_into_view_if_needed(timeout=3000)
    box.click(timeout=3000)
    frame.wait_for_timeout(400)
    state = frame.evaluate(RDP_JS)
    pop = ".react-datepicker"

    def close(why: str) -> str:
        frame.page.keyboard.press("Escape")
        return why
    if not state:
        return close("its date picker didn't open")
    if state["mode"] == "day":
        return close("this date box wants the day too, and your Profile doesn't have it")
    if state["mode"] == "month" and month is None:
        return close("this date box needs a month too, and your Profile has only the year")
    if state["mode"] == "month" and not 1 <= month <= 12:
        return close("this date isn't month and year")
    for _ in range(80):              # to the right year (a page of years at a time in the year picker)
        state = frame.evaluate(RDP_JS) or {}
        if state.get("mode") == "year":
            shown = [int(y) for y in state.get("years") or [] if y.isdigit()]
            if not shown or min(shown) <= year <= max(shown):
                break
            back = year < min(shown)
        else:
            head = re.search(r"\d{4}", state.get("head") or "")
            if not head or int(head.group(0)) == year:
                break
            back = year < int(head.group(0))
        arrow = frame.locator(f"{pop} .react-datepicker__navigation--{'previous' if back else 'next'}").last
        if not arrow.count() or arrow.is_disabled():
            return close(f"its date picker doesn't go to {year}")
        arrow.click(timeout=2000)
        frame.wait_for_timeout(150)
    if state.get("mode") == "year":
        cell = frame.locator(f"{pop} .react-datepicker__year-text").filter(has_text=re.compile(rf"^\s*{year}\s*$")).last
    else:
        cell = frame.locator(f"{pop} .react-datepicker__month-text.react-datepicker__month-{month - 1}").last
        if not cell.count():
            cell = frame.locator(f"{pop} .react-datepicker__month-text").filter(
                has_text=re.compile(rf"^\s*{MONTHS[month - 1][:3]}", re.I)).last
    if not cell.count() or (cell.get_attribute("aria-disabled") or "") == "true":
        return close(f"its date picker doesn't let you pick {value}")
    cell.click(timeout=3000)
    frame.wait_for_timeout(300)
    if str(year) not in box.input_value(timeout=2000):
        return close("the site didn't keep the date")
    if frame.evaluate(RDP_JS):
        frame.page.keyboard.press("Escape")
    return ""


def _tick(box) -> None:
    """Tick a box or pick a radio button. Some sites hide the real one behind a styled label,
    so if a normal click can't reach it, send the click to it directly."""
    try:
        box.check(timeout=3000)
    except Exception:
        box.dispatch_event("click")
        if not box.is_checked(timeout=1000):
            raise


def apply_actions(frame, fields: list[dict], actions: list[dict], stop=None) -> tuple[int, list[str]]:
    """Returns (boxes filled, questions that couldn't be filled after all).
    stop: asked before each box. When it says yes (you pressed Pause), the boxes not done yet get
    "skipped" and wait: they are neither filled nor missed."""
    by_id = {f["id"]: f for f in fields}
    done, missed = 0, []
    for i, a in enumerate(actions):
        if stop is not None and stop():
            for rest in actions[i:]:
                rest["skipped"] = True
            break
        try:
            if a["kind"] in ("combobox", "listbutton", "select2"):
                box = frame.locator(f'[data-jh="{a["id"]}"]')
                alts = a.get("alts") or [a["value"]]
                # What Claude needs to pick from the list for you, when the rules aren't sure (see _choose)
                PICK_CONTEXT[0] = {"question": a["label"], "block": a.get("where") or "",
                                   "block_is": a.get("block_is") or "",
                                   "wanted": list(dict.fromkeys([a["value"]] + list(alts)))[:6]}
                LAST_AI[0] = LAST_TYPED[0] = False
                LAST_FAIL[0] = ""
                try:
                    if a.get("key") == "college":
                        # Search with the names, then with single words like "Raipur", but only ever pick
                        # an option that is really your university (never "Raipur Institute of Technology").
                        names = alts
                        picker = lambda texts, ns=names: pick_school(ns, texts)
                        terms = names + _school_search_words(names)
                        ok = _open_and_pick(frame, a, box, names, terms, picker)
                        if not ok:                           # not in their list: pick "Other" / "Not Listed"
                            PICK_CONTEXT[0] = None
                            ok = _open_and_pick(frame, a, box, NOT_LISTED, NOT_LISTED)
                    elif a.get("picker") == "field":         # field of study: the same subject, never another
                        ok = _open_and_pick(frame, a, box, alts, alts,
                                            lambda texts, v=a["value"]: pick_field(v, texts))
                    elif NOT_A_PLACE.match(a["value"] or "") and (
                            a.get("key") in ("location", "city", "edu_location")
                            or re.search(r"\b(location|city|town|place)\b", a["label"], re.I)):
                        # "Remote" in a list of places: only a choice that says just that, or "Fully Remote",
                        # never a town ("Remote, Oregon, United States"), and no near pick by Claude either
                        PICK_CONTEXT[0] = None
                        a["not_place"] = True
                        ok = _open_and_pick(frame, a, box, alts, alts,
                                            lambda texts, v=a["value"]: _not_a_place_pick(v, texts))
                    else:
                        ok = _open_and_pick(frame, a, box, alts, alts)
                finally:
                    PICK_CONTEXT[0] = None
                if ok:
                    done += 1
                    a["picked"] = LAST_PICK[0]
                    a["ai_pick"], a["typed"] = LAST_AI[0], LAST_TYPED[0]
                    if a.get("picker") == "field" and _field_words(LAST_PICK[0]) != _field_words(a["value"]):
                        a["approx"] = True                   # the closest choice in their list
                else:
                    missed.append(a["label"])
                    a["fail_why"] = "the site didn't keep the choice" if LAST_FAIL[0] in ("not kept", "changed") \
                        else f"your answer is {a['value'][:30]}, and their list only has towns and cities" \
                        if a.get("not_place") else "none of the choices in their list fit your answer" + \
                        (f" ({a['value'][:60]})" if a.get("value") else "")
                continue
            if a["kind"] == "skills":
                refused, picked, broken = [], [], []
                added, not_found = _add_skills(frame, frame.locator(f'[data-jh="{a["id"]}"]'), a["alts"],
                                               enter_ok=bool(a.get("prompt")), box_id=a["id"], refused=refused,
                                               picked=picked, broken=broken)
                a["picked"] = ", ".join(picked)             # only the skills that really went in
                done += 1 if added else 0
                if not added:
                    missed.append(a["label"])
                if refused:
                    missed.append(f"{a['label']} (the site didn't keep these as they are, check them: "
                                  f"{', '.join(refused[:8])})")
                cant = [s for s in not_found if s in broken]
                if cant:
                    missed.append(f"{a['label']} (this site's skill box turns '+' into a space, so "
                                  f"{', '.join(cant)} would be saved wrong: left out, it's on your resume)")
                if [s for s in not_found if s not in cant]:
                    missed.append(f"{a['label']} (couldn't add these, their list doesn't have them: "
                                  f"{', '.join(s for s in not_found if s not in cant)}. They're on your resume)")
                continue
            if a["kind"] == "radio":
                idx = by_id[a["id"]]["options"].index(a["value"])
                _tick(frame.locator(f'[data-jh="{a["id"]}-{idx}"]'))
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
                elif a["kind"] == "checkbox" and a["value"] == "uncheck":
                    box.uncheck(timeout=3000)
                elif a["kind"] == "checkbox":
                    _tick(box)
                elif a["kind"] == "rich":                    # a rich-text editor, not a plain box
                    if not box.inner_text(timeout=2000).strip():   # never overwrite what's there
                        box.click(timeout=3000)
                        frame.page.keyboard.insert_text(a["value"])
                elif a.get("key") == "phone":
                    now = box.input_value(timeout=2000)
                    if now.strip() and _digits(now) == _digits(a["value"]):
                        pass                                # already your number
                    elif now.strip() and not a.get("replace") and not _same_phone_with_prefix(now, a["value"]):
                        pass                                # something else is there: never overwritten
                    else:                                   # empty, or your number with a 0 or +91 in front
                        _type_phone(frame, box, a["value"])
                        try:
                            after = box.input_value(timeout=1500)
                        except Exception:
                            after = None    # the site drew the box again after typing: the next look checks it
                        if after is not None and _same_phone_with_prefix(after, a["value"]):
                            missed.append(f"{a['label']} (the site keeps adding a 0 or +91 in front)")
                            continue
                elif a["kind"] == "date" and by_id.get(a["id"], {}).get("picker") == "rdp":
                    if a.get("replace") or not box.input_value(timeout=2000).strip():
                        why = _rdp_date(frame, box, a["value"])   # a month picker: clicked, never typed
                        if why:
                            a["fail_why"] = why
                            raise RuntimeError(why)
                elif a["kind"] == "date" and (a.get("replace") or not box.input_value(timeout=2000).strip()):
                    # Date parts want real key presses. No click: Workday lays a cover over these boxes,
                    # so focus the box itself and type (after clearing what the site put there).
                    box.focus(timeout=3000)
                    if a.get("replace"):
                        box.press("Control+a")
                        box.press("Backspace")
                    box.press_sequentially(a["value"], delay=80, timeout=5000)
                elif a.get("replace"):                      # your Profile wins over what the site put there
                    box.fill(a["value"], timeout=3000)
                elif box.input_value(timeout=2000).strip():   # never overwrite what's there
                    pass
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


def _open(page, url: str) -> None:
    """Open the job's form. If the site sends the window on to another address while it opens (a sign-in
    step, a redirect), carry on with whatever opened; only if nothing opened at all, try the link once more.
    It never fails: the window stays open for you either way."""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
    except Exception:
        page.wait_for_timeout(3000)
        if (page.url or "about:blank") == "about:blank":
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                pass


def _typed_entry(a: dict, f: dict) -> dict:
    """One line for the Apply page's 'what went into each box' list. Only what the filler put in."""
    value = a.get("file_name") if a["kind"] == "file" else "ticked" if a["kind"] == "checkbox" else \
        a.get("picked") or (", ".join(a["alts"][:12]) if a["kind"] == "skills" else a.get("value"))
    if a.get("value") == "uncheck":
        value = "unticked"
    how = (a.get("from") or "") + (" (replaced what the site had)" if a.get("replace") else "") + \
        (" (the closest choice in their list)" if a.get("approx") else "") + \
        (" (Claude picked it from their list)" if a.get("ai_pick") else "") + \
        (" (typed in: no list showed up)" if a.get("typed") else "")
    return {"label": " ".join((a.get("label") or "").split())[:120], "section": (f.get("section") or "")[:40],
            "value": str(value or "")[:3000 if a["kind"] == "skills" else 200], "from": how}


def _ai_key(f: dict) -> tuple:
    """The same question asked again (a page that drew its boxes again): reuse Claude's answer."""
    return (f.get("section") or "", " ".join((f.get("label") or "").split()).lower(), f.get("kind"),
            tuple(f.get("options") or []))


def run(job_id: int) -> str:
    from playwright.sync_api import sync_playwright

    from . import activity, cover, profile_store, settings_store, tailor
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
    check_days = int(s["form_bot_check_days"])
    known = blocked_for(job, check_days)
    if known:                 # the website doesn't start it then either
        conn.close()
        return blocked_note(known)
    # Skills a site's list doesn't have: Claude gives other names for them (see _add_skills)
    SKILL_HELP[0] = (lambda skills, ask=True: formai.skill_names(skills, s, ask)) if s["form_ai"] else None
    SKILL_WIDER[0] = bool(s["form_skill_wider"])
    prof = profile_store.get_all(conn)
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
    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    PAGES_DIR.chmod(0o700)
    layout_file = PAGES_DIR / f"job-{int(job_id)}.json"
    if layout_file.exists():                      # keep the last run's layout too, to compare
        layout_file.replace(PAGES_DIR / f"job-{int(job_id)}.prev.json")
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(PROFILE_DIR), headless=HEADLESS, accept_downloads=False,
                                                    viewport=None)
        if ROUTE is not None:
            ctx.route("**/*", ROUTE)
        _restore_session(ctx)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        _open(page, url)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        resume = tailor.resume_for(job_id)
        resume_name = upload_name(prof.get("full_name") or "", "Resume")
        cover_name = upload_name(prof.get("full_name") or "", "Cover_Letter")
        data = {"prof": prof, "saved": answer_bank.all_answers(conn)}   # read again when you press Fill again
        totals = {"filled": 0, "looks": 0, "seen_now": 0}
        left, ticked, seen_boxes, extra = [], [], [], []
        result: dict[str, str] = {}   # each question's latest result: "filled", "missed" or "unanswered"
        files: dict[str, bool] = {}   # each file's latest upload: did it go in?
        done_ids, had_value, retried = set(), set(), set()   # boxes we filled / that had something / retried
        failed_ids = set()                 # boxes whose last try failed: they always get the one more go
        why_boxes: dict[tuple, tuple] = {}  # boxes left empty: (frame id, box id) -> (frame, label, reason)
        typed: list[dict] = []             # what went into each box (your own details only), for the Apply page
        values_file = PAGES_DIR / f"job-{int(job_id)}.values.json"
        pending, asked_ids, ai_cache, for_claude = {}, set(), {}, []
        ai_filled, ai_problem = [], [""]

        def list_help(ctx: dict, choices: list[str]) -> str | None:
            """Claude picks from a list's real choices (formai.pick). If Claude can't answer (plan limit,
            signed out), the filler stops asking it for the rest of this window: no waiting on every list."""
            try:
                return formai.pick(conn, job, s, ctx, choices)
            except ai.AIError as e:
                ai_problem[0] = f" Claude couldn't help this time: {e}"
                LIST_HELP[0] = None
                return None
        lists_by_ai = list_help if s["form_ai"] and s.get("form_ai_lists", True) else None
        LIST_HELP[0] = lists_by_ai
        # paused: you pressed Pause. resume_in: the site showed your resume (on any step of this window), so
        # an upload box whose question can't be read is never guessed to be the resume box after that.
        state = {"pending_since": None, "swept": True, "paused": False, "resume_in": False}
        # How many Work Experience / Education / Languages / Websites blocks to add on Workday-style forms
        want_blocks = {"job": sum(1 for n in range(1, JOBS + 1) if (prof.get(f"job{n}_title") or "").strip()),
                       "edu": 1 if (prof.get("college") or "").strip() else 0, "lang": 1,
                       "web": sum(1 for k in ("github_url", "portfolio_url") if (prof.get(k) or "").strip())}
        want_here: dict = {}       # per frame: also room for the blocks the site filled with other things
        block_clicks, block_seen = {}, {}
        no_replace: set = set()    # boxes this window already put your Profile into once (see plan)
        checks: dict[str, str] = {}   # sites that showed a bot check in this window: site -> its words

        def touch_ok(pg) -> bool:
            """May the filler touch this page? Never a site that showed it a bot check (now, or not long ago):
            it doesn't try to get past one, it leaves that page for you."""
            host = _host(pg.url)
            if not host:
                return True                       # an empty window
            if host in checks or (check_days and host in blocked_sites(check_days)):
                return False
            try:
                said = bot_check(pg.main_frame.evaluate(BOT_CHECK_JS))
            except Exception:
                return False                      # the page is changing: look again next time
            if said:
                checks[host] = said
                note_bot_check([host, f"job:{job_id}"], host, said)
                activity.log(conn, "apply", f"Form filler stopped: {host} showed a bot check "
                                            f"({job['title']} at {job['company']}).")
                state["new_check"] = True
                return False
            return True

        def frame_ok(frame, seen: dict) -> bool:
            try:
                pg = frame.page
            except Exception:
                return False
            if id(pg) not in seen:
                seen[id(pg)] = touch_ok(pg)
            return seen[id(pg)]

        def pause_asked(frame) -> bool:
            """You pressed Pause (maybe just now, in the middle of a fill): touch nothing more."""
            if state["paused"]:
                return True
            try:
                return frame.page.main_frame.evaluate(WANT_JS) == "pause"
            except Exception:
                return False

        def pause_button(take: bool = True) -> str | None:
            """Draw the Pause / Resume button on every page of the window. With take, also pick up a click
            on it since the last look, switch to paused or back, and return "pause" or "resume"."""
            want, pages_ok = None, {}
            for pg in [p for p in ctx.pages if not p.is_closed()]:
                if not frame_ok(pg.main_frame, pages_ok):
                    continue                      # a bot check page: never touched
                try:
                    want = pg.main_frame.evaluate(PAUSE_JS, {"paused": state["paused"], "take": take}) or want
                except Exception:
                    pass                          # the page is changing: next look
            if want not in ("pause", "resume") or (want == "pause") == state["paused"]:
                return None
            state["paused"] = want == "pause"
            pause_button(take=False)              # show the new state at once
            return want

        def keep(fid, fields, actions, un, missed, page_url):
            """Write down how each box went (for the Apply page and the layout file)."""
            by_id = {f["id"]: f for f in fields}
            for a in actions:
                ok = a["label"] not in missed
                result[a["label"]] = "filled" if ok else "missed"
                if a["kind"] == "file":
                    files[a["file_name"]] = ok
                if ok:
                    done_ids.add((fid, a["id"]))
                    failed_ids.discard((fid, a["id"]))
                    why_boxes.pop((fid, a["id"]), None)
                    if a.get("from") == "consent":
                        ticked.append(a["label"])
                    typed.append(_typed_entry(a, by_id.get(a["id"], {})))
                else:
                    failed_ids.add((fid, a["id"]))
                    if a.get("key") in ("college", "form_skills"):
                        retried.add((fid, a["id"]))      # a slow search: tried once is enough
            labels = {a["label"] for a in actions}
            for m in missed:
                if m not in labels:
                    extra.append(m)                  # "Skills (not in their list: ...)" and the like
            for u in un:
                if result.get(u) != "filled" or u not in labels:
                    result[u] = "unanswered"
            acted = {a["id"]: ("failed" if a["label"] in missed else a["from"].split(" #")[0]
                               + (" (Claude picked)" if a.get("ai_pick") else "")) for a in actions}
            seen_boxes.extend({k: by_id[i].get(k) for k in ("label", "kind", "section", "auto", "role", "required",
                                                            "prompt", "uxi", "around")}
                              | ({"multiple": True} if by_id[i].get("multiple") else {})
                              | {k: by_id[i][k] for k in ("search", "picker") if by_id[i].get(k)}
                              | {"page": page_url, "had_value": bool(by_id[i].get("filled")),
                                 "outcome": acted.get(i, "unanswered" if by_id[i]["label"] in un else "-")}
                              for i in by_id)

        def look(full: bool = False, watch: bool = False) -> int:
            """Fill the boxes that are new since the last look. With full=True, also every box that is
            still empty and that nobody ever filled (a failed try gets one more go). Returns how many got filled.
            watch=True (while paused): only note the new boxes and what's in them, and fill nothing. So after
            Resume, a box you filled yourself counts as yours and is never changed; one still empty gets filled."""
            totals["looks"] += 1
            totals["seen_now"] = 0
            got = 0
            for pi, pg in enumerate([p for p in ctx.pages if not p.is_closed()]):
                if not touch_ok(pg):
                    continue
                if not watch and pause_asked(pg.main_frame):
                    break
                page_url = pg.url.split("?")[0][:200]
                for fi, frame in enumerate(pg.frames):   # some forms sit inside a frame (Greenhouse on a company site)
                    if not watch and pause_asked(frame):
                        break
                    for miss in NO_MATCH:
                        seen_boxes.append({"kind": "no-match", "label": ", ".join(miss["wanted"])[:200],
                                           "choices": miss["choices"], "page": page_url}
                                          | ({"not_kept": miss["not_kept"]} if miss.get("not_kept") else {}))
                    NO_MATCH.clear()
                    for p in PICK_LOG:
                        seen_boxes.append({"kind": "picked", "label": ", ".join(p["wanted"])[:200],
                                           "choice": p["choice"][:150], "how": p["how"], "page": page_url})
                    PICK_LOG.clear()
                    for kind in ([] if watch else
                                 add_blocks(frame, want_here.get(id(frame), want_blocks), block_clicks, block_seen)):
                        seen_boxes.append({"kind": "addbutton", "label": f"pressed Add ({kind})", "page": page_url})
                    try:
                        # marks unique across looks, pages and frames, so no two boxes ever share one
                        fields = frame.evaluate(READ_FIELDS_JS, {"prefix": f"jh{totals['looks']}p{pi}f{fi}x",
                                                                 "all": full})
                    except Exception:
                        continue
                    fid = id(frame)
                    had_value.update((fid, f["id"]) for f in fields if f.get("filled"))
                    if watch:
                        continue                  # paused: seen, nothing filled
                    everything = fields
                    if full:
                        # Boxes still empty that nobody ever filled (if you cleared a box, it stays clear),
                        # and boxes whose last try failed. Each gets one more go.
                        fields = [f for f in fields if (fid, f["id"]) not in retried and (
                            (fid, f["id"]) in failed_ids or (not f.get("filled") and (fid, f["id"]) not in done_ids
                                                              and (fid, f["id"]) not in had_value))]
                        retried.update((fid, f["id"]) for f in fields)
                    else:
                        totals["seen_now"] += len(fields)
                    if not fields:
                        continue
                    if not full and any((f.get("section") or "").strip() for f in fields):
                        try:      # every box on the page (marks nothing), to tell which block is which job
                            everything = frame.evaluate(READ_FIELDS_JS, {"prefix": "jhc", "all": True, "mark": False})
                        except Exception:
                            everything = fields
                    if any((f.get("section") or "").strip() for f in everything):
                        want_here[fid] = _blocks_wanted(everything, data["prof"], want_blocks)
                    why_now: dict[str, str] = {}
                    shown = _on_page(frame, resume_name)
                    if shown or files.get(resume_name):
                        state["resume_in"] = True   # the site has your resume: for the rest of this window
                    actions, un, lf = plan(fields, data["prof"], data["saved"], note, job["company"], job["title"],
                                           s["answer_match_min"] / 100, resume.exists(), resume, cover_file,
                                           cover_done=bool(files.get(cover_name)) or _on_page(frame, cover_name),
                                           resume_done=state["resume_in"] or _lists_attached_file(fields),
                                           ask=for_claude, tick_consent=s["form_tick_consent"], resume_shown=shown,
                                           why=why_now, context=everything, no_replace=no_replace)
                    labels_by_id = {f["id"]: " ".join((f.get("label") or "").split()) for f in fields}
                    for bid, reason in why_now.items():
                        if not s["form_ai"]:
                            reason = reason.replace(", and Claude didn't know it", "")
                        why_boxes[(fid, bid)] = (frame, labels_by_id.get(bid, ""), reason)
                    n, missed = apply_actions(frame, fields, actions, stop=lambda: pause_asked(frame))
                    got += n
                    actions = [a for a in actions if not a.get("skipped")]   # Pause came: these wait for Resume
                    keep(fid, fields, actions, un, missed, page_url)
                    # Choices Claude picked from a list: a yellow outline, like every box Claude filled
                    by_ai = [a for a in actions if a.get("ai_pick") and a["label"] not in missed]
                    if by_ai:
                        ai_filled.extend(a["label"] for a in by_ai)
                        try:
                            frame.evaluate(MARK_JS, [a["id"] for a in by_ai])
                        except Exception:
                            pass
                    for a in actions:                  # why a list or a date box is still empty (red outline)
                        if a["label"] in missed and a.get("fail_why"):
                            why_boxes[(fid, a["id"])] = (frame, a["label"], a["fail_why"])
                    for a in actions:
                        if a["kind"] == "skills" and a.get("picked"):
                            no_replace.add(("skills", a["label"]))
                        elif a.get("replace") and a["label"] not in missed:
                            no_replace.add((a.get("where") or "", a["label"]))
                    # Drop-downs whose choices didn't match our answer: Claude sees the real choices next
                    for a in actions:
                        if a["label"] in missed and a["kind"] in ("listbutton", "select2", "combobox") \
                                and a.get("key") not in ("college", "form_skills"):
                            for_claude.extend(f | ({"block_is": a["block_is"]} if a.get("block_is") else {})
                                              for f in fields if f["id"] == a["id"])
                    for f in for_claude:
                        if s["form_ai"] and formai.askable(f) and (fid, f["id"]) not in asked_ids:
                            pending[(fid, f["id"])] = (frame, f)
                    for_claude.clear()
                    left.extend(lf)
                    for a in actions:
                        if a["from"].startswith("answer #") and a["label"] not in missed:
                            answer_bank.mark_used(conn, int(a["from"][8:]))
            totals["filled"] += got
            if len(seen_boxes) != totals.get("saved", 0):
                # The form's layout (box names and types, never what's in them), to improve the filler later.
                totals["saved"] = len(seen_boxes)
                write_private_file(layout_file, json.dumps(seen_boxes[-600:], indent=1).encode())
            return got

        def claude_round() -> int:
            """Ask Claude about the boxes still empty on a page that has stopped changing."""
            by_frame, pages_ok = {}, {}
            for key, (frame, f) in list(pending.items()):
                asked_ids.add(key)
                try:
                    f = _still_empty(frame, f) if frame_ok(frame, pages_ok) else None
                except Exception:
                    f = None              # the page moved on
                if f is not None:
                    by_frame.setdefault(frame, []).append(f)
            pending.clear()
            boxes = [f for fs in by_frame.values() for f in fs]
            need = list({_ai_key(f): f for f in boxes if _ai_key(f) not in ai_cache}.values())
            if need:
                try:
                    answers = formai.ask(conn, job, s, need)
                    for f in need:
                        ai_cache[_ai_key(f)] = answers.get(f["id"])     # None: Claude had no true answer
                    ai_problem[0] = ""
                except ai.AIError as e:
                    ai_problem[0] = f" Claude couldn't help this time: {e}"
            got, pages_ok = 0, {}       # look again: Claude takes a while, and the page may have changed
            for frame, fs in by_frame.items():
                acts = [a for f in fs if (ans := ai_cache.get(_ai_key(f)))
                        and (a := formai.to_action(f, *ans, _pick_option))]
                if not acts or not frame_ok(frame, pages_ok):
                    continue
                try:
                    # Paused while Claude was thinking: its answers are kept (ai_cache) and go in after Resume
                    n, missed = apply_actions(frame, fs, acts, stop=lambda: pause_asked(frame))
                    done = [a for a in acts if a["label"] not in missed and not a.get("skipped")]
                    frame.evaluate(MARK_JS, [a["id"] for a in done])
                except Exception:
                    continue
                by_id = {f["id"]: f for f in fs}
                for a in done:
                    ai_filled.append(a["label"])
                    result[a["label"]] = "filled"
                    done_ids.add((id(frame), a["id"]))
                    why_boxes.pop((id(frame), a["id"]), None)
                    typed.append(_typed_entry(a, by_id.get(a["id"], {})))
                    seen_boxes.append({"kind": "claude", "label": a["label"][:200], "page": frame.url.split("?")[0][:200]})
                got += n
            totals["filled"] += got
            return got

        def note_it() -> str:
            by_ai = list(dict.fromkeys(ai_filled))
            still = [q for q, how in result.items() if how != "filled"]
            ticks_left = [t for t in dict.fromkeys(left) if result.get(t) != "filled"]
            ok_files = [n for n, ok in files.items() if ok]
            bad_files = [n for n, ok in files.items() if not ok]
            ticked_now = list(dict.fromkeys(ticked))
            until = time.strftime("%d %b", time.localtime(time.time() + check_days * 86400))
            stops = "".join(f"{host} showed a bot check (\"{said}\"), so the filler stopped there and didn't touch "
                            "that page. It doesn't try to get past these. Close the filler's window and fill this "
                            "form in your own browser" + (f" (the filler leaves {host} alone until {until})"
                                                         if check_days else "") + ". "
                            for host, said in checks.items())
            if stops and not totals["filled"]:
                msg = stops.strip()
                cover.put(conn, job_id, msg, "fill_log")
                return msg
            msg = stops + (f"Filled {totals['filled']} boxes (last at {time.strftime('%d %b, %I:%M %p')})."
                   + (f" Claude filled {len(by_ai)} of them (yellow outline, check these): {'; '.join(by_ai[:8])}"
                      + (" and more." if len(by_ai) > 8 else ".") if by_ai else "")
                   + (f" Ticked for you (read them first): {'; '.join(t[:80] for t in ticked_now[:4])}."
                      if ticked_now else "")
                   + ai_problem[0]
                   + (f" Attached: {', '.join(ok_files)}." if ok_files else "")
                   + (f" Couldn't attach {', '.join(bad_files)}: attach it yourself." if bad_files else "")
                   + (f" Tick these yourself: {'; '.join(ticks_left[:5])}." if ticks_left else "")
                   + cover_problem
                   + (" If the page has an Apply button, press it in that window: the boxes get filled "
                      "as soon as they show up." if totals["filled"] < 3 and sum(
                          1 for b in seen_boxes if b.get("kind") not in ("no-match", "picked", "addbutton", "claude")) < 3
                      else ""))
            cover.put(conn, job_id, "\n".join(dict.fromkeys(still + extra)), "unanswered")
            cover.put(conn, job_id, msg, "fill_log")
            write_private_file(values_file, json.dumps(typed[-400:], ensure_ascii=False).encode())
            return msg

        def show_review() -> None:
            """In the form window: red outlines on boxes still empty (with the reason), and a corner note."""
            by_frame: dict = {}
            for key, (frame, label, reason) in list(why_boxes.items()):
                by_frame.setdefault(frame, []).append((key, label, reason))
            empty, pages_ok = [], {}
            for frame, items in by_frame.items():
                if not frame_ok(frame, pages_ok):
                    continue
                try:
                    now = {f["id"]: f for f in frame.evaluate(READ_FIELDS_JS, {"prefix": "jhq", "all": True,
                                                                               "mark": False})}
                except Exception:
                    for key, _, _ in items:
                        why_boxes.pop(key, None)      # that page or frame is gone
                    continue
                red, clear = [], []
                for key, label, reason in items:
                    f = now.get(key[1])
                    if f is None:
                        why_boxes.pop(key, None)      # not on this page any more
                    elif f.get("filled"):
                        clear.append(key[1])
                        why_boxes.pop(key, None)      # you (or the site) filled it
                    else:
                        red.append([key[1], reason])
                        empty.append(f"{label[:70]}: {reason}")
                try:
                    frame.evaluate(OUTLINE_JS, {"red": red, "clear": clear})
                except Exception:
                    pass
            by_ai = len(set(ai_filled))
            head = (f"Filled {totals['filled']} boxes"
                    + (f", {by_ai} of them by Claude (yellow outline: please check)" if by_ai else "") + ".")
            for pg in [p for p in ctx.pages if not p.is_closed()]:
                if not frame_ok(pg.main_frame, pages_ok):
                    continue
                try:
                    pg.main_frame.evaluate(PANEL_JS, {"head": head, "empty": list(dict.fromkeys(empty))[:15]})
                except Exception:
                    pass

        msg = ""
        try:
            pause_button(take=False)       # the Pause button shows from the start
            look()
            msg = note_it()
            show_review()
            # Leave the window for you, and keep filling boxes that show up later (after you press
            # Next, or on the next step). It never presses Next or Submit. Quits when you close the window.
            deadline = time.time() + WAIT_FOR_YOU
            while time.time() < deadline and not STOP[0]:
                open_pages = [p for p in ctx.pages if not p.is_closed()]
                if not open_pages:
                    break
                try:
                    open_pages[0].wait_for_timeout(LOOK_EVERY_MS)
                except Exception:
                    break
                if STOP[0]:
                    break
                want = pause_button()      # also puts the button on a page that just opened
                again = _take_again(job_id)
                if again and state["paused"]:
                    state["paused"] = False                # Fill again on the Apply page works like Resume
                    pause_button(take=False)
                if state["paused"]:
                    look(watch=True)                       # note the new boxes, fill nothing
                    deadline = time.time() + WAIT_FOR_YOU  # the window stays open while you fill it yourself
                    continue
                again = again or want == "resume"          # Resume: fill what's still empty, nothing else
                if again:      # you pressed Fill again: use your latest Profile and answers, try everything once more
                    data["prof"], data["saved"] = profile_store.get_all(conn), answer_bank.all_answers(conn)
                    retried.clear()
                    asked_ids.clear()
                    LIST_HELP[0] = lists_by_ai                 # Claude may pick from lists again
                    for k in [k for k, v in ai_cache.items() if v is None]:
                        del ai_cache[k]
                    deadline = time.time() + WAIT_FOR_YOU
                got = look()
                if totals["seen_now"]:
                    state["swept"] = False                 # the page changed: look it over again once it settles
                if pending and state["pending_since"] is None:
                    state["pending_since"] = time.time()
                settled = not totals["seen_now"] or (
                    bool(pending) and time.time() - state["pending_since"] >= SETTLE_WAIT)
                if again or (settled and not state["swept"]):
                    got += look(full=True)                 # one more go at what failed or is still empty
                    state["swept"] = True
                if pending and (settled or again):
                    got += claude_round()
                    state["pending_since"] = None
                if got or again or state.pop("new_check", False):
                    msg = note_it()
                    show_review()
        finally:
            SKILL_HELP[0] = None
            LIST_HELP[0] = PICK_CONTEXT[0] = None
            _save_session(ctx)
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
        import signal
        signal.signal(signal.SIGTERM, lambda *_: STOP.__setitem__(0, True))   # close politely (see stop_running)
        write_private_file(PID_FILE, json.dumps({"pid": os.getpid(), "job": int(argv[1]),
                                                 "started": time.time()}).encode())
        AGAIN_FILE.unlink(missing_ok=True)
        try:
            print(run(int(argv[1])), flush=True)
        finally:
            PID_FILE.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
