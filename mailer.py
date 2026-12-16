"""Email via the Mailpit mail catcher; every message is also logged in
the database so it is visible even if SMTP is down."""
from __future__ import annotations

import os
import smtplib
import sqlite3
from email.message import EmailMessage


def send_email(conn: sqlite3.Connection, to_addr: str, subject: str,
               body: str) -> None:
    conn.execute(
        "INSERT INTO emails (to_addr, subject, body) VALUES (?,?,?)",
        (to_addr, subject, body))
    conn.commit()
    host = os.environ.get("SMTP_HOST", "mailpit")
    port = int(os.environ.get("SMTP_PORT", "1025"))
    msg = EmailMessage()
    msg["From"] = "noreply@judge.local"
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(host, port, timeout=3) as smtp:
            smtp.send_message(msg)
    except OSError:
        pass  # mail catcher down: the DB log above still has the message
