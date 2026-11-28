"""Your cover note as a PDF, for job forms that want a cover letter file.

The text (the job's cover note, or your usual letter) is put into a plain LaTeX
page and built the same safe way as the resume: shell escape off, in a throwaway
folder. Every LaTeX special character is escaped first, so nothing in the text
can act as a LaTeX command.
"""

import os
import re

from . import tailor
from .config import DATA_DIR, write_private_file

COVER_DIR = DATA_DIR / "covers"

_SPECIAL = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&", "#": r"\#",
            "^": r"\textasciicircum{}", "_": r"\_", "%": r"\%", "~": r"\textasciitilde{}"}
_PLAIN = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-",
          "\u2026": "...", "\u20b9": "Rs. ", "\u00a0": " ", "\t": " "}

HEADER = r"""\documentclass[11pt]{article}
\usepackage[a4paper,margin=1in]{geometry}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\setlength{\parindent}{0pt}
\setlength{\parskip}{0.9em}
\pagestyle{empty}
\begin{document}
"""


def _clean(text: str) -> str:
    """Only characters the page font surely has: plain ASCII and accented letters."""
    text = "".join(_PLAIN.get(c, c) for c in text)
    return "".join(c for c in text if c == "\n" or 32 <= ord(c) < 127 or (160 <= ord(c) < 256 and c.isalpha()))


def escape(text: str) -> str:
    return "".join(_SPECIAL.get(c, c) for c in _clean(text))


def to_tex(text: str) -> str:
    paras = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    body = "\n\n".join("\\newline\n".join(escape(line.strip()) for line in p.splitlines() if line.strip())
                       for p in paras)
    return HEADER + body + "\n\\end{document}\n"


def file_name(full_name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9]+", "_", full_name or "").strip("_")
    return f"{base}_Cover_Letter.pdf" if base else "Cover_Letter.pdf"


def make(job_id: int, text: str, full_name: str):
    """Build the PDF for one job. Returns its path. Raises tailor.TailorError if it can't."""
    if not text.strip():
        raise tailor.TailorError("There's no cover note or usual cover letter to put in the file.")
    pdf = tailor.build_pdf(to_tex(text))
    folder = COVER_DIR / str(int(job_id))
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(COVER_DIR, 0o700)
    os.chmod(folder, 0o700)
    for old in folder.glob("*.pdf"):       # one file per job: drop an old one under another name
        old.unlink()
    path = folder / file_name(full_name)
    write_private_file(path, pdf)
    return path
