"""Forgot the website password? Set a new one from this laptop's terminal.

    .venv/bin/python -m jobhunter.reset_password

Only someone who can use this laptop's terminal can run it, the same rule as
setting the first password. You type the new password twice; it isn't shown on
screen, and only its hash (a one-way scramble) is saved. It also clears the
15-minute lock from wrong tries.

It refuses to run without a real terminal, so the password can't end up in a
log or a chat window by mistake.
"""

import getpass
import sys
import time

from werkzeug.security import generate_password_hash

from . import activity
from .auth import MIN_PASSWORD_LENGTH
from .config import DB_PATH, make_private_dirs
from .db import connect


def set_password(conn, password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Use at least {MIN_PASSWORD_LENGTH} characters.")
    conn.execute(
        "INSERT INTO auth (id, password_hash, failed_count, locked_until, created_at) VALUES (1, ?, 0, 0, ?) "
        "ON CONFLICT(id) DO UPDATE SET password_hash = excluded.password_hash, failed_count = 0, locked_until = 0",
        (generate_password_hash(password), time.time()))
    activity.log(conn, "security", "Website password changed from the laptop's terminal.")
    conn.commit()


def main() -> int:
    if not sys.stdin.isatty():
        print("Run this in your own terminal window, so the password stays hidden.")
        return 2
    print(f"Set a new password for the job-hunter website (at least {MIN_PASSWORD_LENGTH} characters).")
    for _ in range(3):
        first = getpass.getpass("New password: ")
        if len(first) < MIN_PASSWORD_LENGTH:
            print(f"Too short. Use at least {MIN_PASSWORD_LENGTH} characters.")
            continue
        if first != getpass.getpass("Type it again: "):
            print("The two didn't match. Try again.")
            continue
        make_private_dirs()
        conn = connect(DB_PATH)
        set_password(conn, first)
        conn.close()
        print("Done. Log in with the new password.")
        return 0
    print("Nothing changed.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
