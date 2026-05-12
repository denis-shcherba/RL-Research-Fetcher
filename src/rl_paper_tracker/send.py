#!/usr/bin/env python3
"""
Send the digest via SMTP. Reads the digest body on stdin.

Configure via environment (put these in ~/.paper-tracker.env):
    PAPER_TRACKER_TO        recipient email
    PAPER_TRACKER_FROM      sender email
    PAPER_TRACKER_SMTP_HOST e.g. smtp.gmail.com
    PAPER_TRACKER_SMTP_PORT e.g. 587
    PAPER_TRACKER_SMTP_USER usually = FROM
    PAPER_TRACKER_SMTP_PASS app password (NOT your real password)
    PAPER_TRACKER_SUBJECT   optional, default "arXiv digest <date>"

For Gmail: generate an App Password at
https://myaccount.google.com/apppasswords (requires 2FA).
"""
from __future__ import annotations

import os
import smtplib
import sys
from datetime import date
from email.message import EmailMessage


REQUIRED = [
    "PAPER_TRACKER_TO",
    "PAPER_TRACKER_FROM",
    "PAPER_TRACKER_SMTP_HOST",
    "PAPER_TRACKER_SMTP_PORT",
    "PAPER_TRACKER_SMTP_USER",
    "PAPER_TRACKER_SMTP_PASS",
]


def main() -> int:
    missing = [k for k in REQUIRED if not os.environ.get(k)]
    if missing:
        print(f"Missing env vars: {missing}", file=sys.stderr)
        return 2

    body = sys.stdin.read()
    if body.strip() == "__NO_PAPERS__" or not body.strip():
        # Don't email empty digests by default. Flip this if you'd rather get
        # a daily "nothing new" ping.
        print("No new papers; skipping email.", file=sys.stderr)
        return 0

    msg = EmailMessage()
    msg["Subject"] = os.environ.get(
        "PAPER_TRACKER_SUBJECT", f"arXiv digest {date.today().isoformat()}"
    )
    msg["From"] = os.environ["PAPER_TRACKER_FROM"]
    msg["To"] = os.environ["PAPER_TRACKER_TO"]
    msg.set_content(body)

    host = os.environ["PAPER_TRACKER_SMTP_HOST"]
    port = int(os.environ["PAPER_TRACKER_SMTP_PORT"])
    user = os.environ["PAPER_TRACKER_SMTP_USER"]
    pw = os.environ["PAPER_TRACKER_SMTP_PASS"]

    with smtplib.SMTP(host, port) as s:
        s.starttls()
        s.login(user, pw)
        s.send_message(msg)
    print("Sent.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
