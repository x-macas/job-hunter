"""Your details, filled once on the Profile page and reused in every form."""

import json
import re
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = "text"  # "text", "email", "url", "long" or "monthyear"
    help: str = ""
    group: str = ""     # a heading on the Profile page starts where the group changes


JOBS = 3   # past jobs you can list, newest first (forms like Workday ask for them one by one)


def _job_fields(n: int) -> list[Field]:
    g = f"Work experience {n}" + (" (newest)" if n == 1 else "")
    return [
        Field(f"job{n}_title", "Job title", group=g),
        Field(f"job{n}_company", "Company", group=g),
        Field(f"job{n}_location", "Location", help="For example: Bengaluru, India, or Remote", group=g),
        Field(f"job{n}_from", "From (MM/YYYY)", "monthyear", group=g),
        Field(f"job{n}_to", "To (MM/YYYY)", "monthyear", "Leave empty if you still work here.", group=g),
        Field(f"job{n}_desc", "What you did", "long", "A few plain lines.", group=g),
    ]


FIELDS = [
    Field("full_name", "Full name"),
    Field("email", "Email", "email"),
    Field("phone", "Phone"),
    Field("city", "City you live in"),
    Field("country", "Country you live in", help="For example: India"),
    Field("current_company", "Current company", help="Leave empty if you're not working now"),
    Field("linkedin_url", "LinkedIn link", "url"),
    Field("github_url", "GitHub link", "url"),
    Field("portfolio_url", "Portfolio or project link", "url"),
    Field("college", "College"),
    Field("degree", "Degree and branch"),
    Field("grad_year", "Graduation year"),
    Field("cgpa", "CGPA"),
    Field("class12", "Class 12 school, board, year and %"),
    Field("class10", "Class 10 school, board, year and %"),
    Field("notice_period", "Notice period", help="For example: Immediate"),
    Field("current_ctc", "Current pay (CTC)"),
    Field("expected_ctc", "Expected pay (CTC)"),
    Field("relocate", "Ready to relocate?", help="For example: Yes, anywhere in India"),
    Field("about", "A few lines about you", "long",
          "Plain words. Used as a base for emails and form answers."),
    Field("cover_letter", "Your usual cover letter", "long",
          "Used when a job has no cover note of its own. {company} and {role} are swapped for the job's."),
    Field("address_line1", "Address line 1", help="House number and street", group="Address and phone"),
    Field("address_line2", "Address line 2", help="Area or landmark (optional)", group="Address and phone"),
    Field("state", "State", help="For example: Madhya Pradesh", group="Address and phone"),
    Field("postal_code", "PIN code", group="Address and phone"),
    Field("phone_type", "Phone type", help="What forms call it. For example: Mobile", group="Address and phone"),
    Field("phone_code", "Phone country code", help="As forms list it. For example: India (+91)",
          group="Address and phone"),
    Field("degree_level", "Degree level", help="Words a degree list might use, comma separated. "
          "For example: Bachelor of Technology, B.Tech, Bachelor's", group="Education details"),
    Field("college_alts", "University name on job sites", help="If a site's school list spells your university "
          "differently, or you had to pick something else (like 'Other'), write that exact text here. "
          "Comma separated. These are tried first.", group="Education details"),
    Field("field_of_study", "Field of study", help="For example: Electronics and Communication Engineering",
          group="Education details"),
    Field("edu_start_year", "College start year", help="For example: 2022", group="Education details"),
    Field("form_skills", "Skills for forms", "long", "Comma separated, as you'd list them on a form. "
          "Boxes like Workday's 'Type to Add Skills' get them one by one.", group="Skills"),
    *[f for n in range(1, JOBS + 1) for f in _job_fields(n)],
]

BY_KEY = {f.key: f for f in FIELDS}
# What almost every application form asks for. The Apply page warns when one of these is empty.
FORM_BASICS = ("full_name", "email", "phone", "city", "country", "address_line1", "state", "postal_code",
               "college", "degree", "grad_year")


def get_all(conn) -> dict:
    rows = conn.execute("SELECT key, value FROM profile").fetchall()
    stored = {r["key"]: json.loads(r["value"]) for r in rows}
    return {f.key: stored.get(f.key, "") for f in FIELDS} | {
        k: v for k, v in stored.items() if k not in BY_KEY
    }


def put(conn, key: str, value) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO profile (key, value, updated_at) VALUES (?, ?, ?)",
        (key, json.dumps(value), time.time()),
    )


def parse_form(form) -> tuple[dict, dict]:
    values, errors = {}, {}
    for f in FIELDS:
        raw = form.get(f.key, "").strip()
        limit = 2000 if f.kind == "long" else 200
        if len(raw) > limit:
            errors[f.key] = f"Keep it under {limit} characters."
            continue
        if raw and f.kind == "url" and not raw.startswith("https://"):
            errors[f.key] = "Link must start with https://"
            continue
        if raw and f.kind == "email" and ("@" not in raw or " " in raw):
            errors[f.key] = "That doesn't look like an email address."
            continue
        if raw and f.kind == "monthyear":
            m = re.fullmatch(r"(\d{1,2})\s*/\s*(\d{4})", raw)
            if not m or not 1 <= int(m.group(1)) <= 12:
                errors[f.key] = "Write it like 06/2026."
                continue
            raw = f"{int(m.group(1)):02d}/{m.group(2)}"
        values[f.key] = raw
    return values, errors


def facts_block(prof: dict) -> str:
    """Up-to-date facts for every writing prompt. They beat the resume, which may be older."""
    from datetime import date
    return (f"Today's date: {date.today():%d %B %Y}\n"
            f"Graduation year: {prof.get('grad_year') or 'not given'}\n"
            f"Current company: {prof.get('current_company') or 'none (not working right now, open to join)'}\n"
            f"Notice period: {prof.get('notice_period') or 'not given'}\n"
            "If the resume says something different (like 'present' for an old job, or 'student' after the\n"
            "graduation year), trust these facts, not the resume.")
