"""Fixture: the inbox-assistant example.

Expected: read_inbox = R2 + R3 (private mailbox that outsiders can write to),
fetch_page = R3, send_email = R4, so R5 fires. The R2 evidence for read_inbox
is one call deep, in _login().
"""

import email
import imaplib
import os
import smtplib
from email.message import EmailMessage

import httpx
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("inbox-assistant")


def _login() -> imaplib.IMAP4_SSL:
    box = imaplib.IMAP4_SSL("imap.gmail.com")
    box.login(os.environ["EMAIL_USER"], os.environ["EMAIL_PASS"])
    return box


@mcp.tool()
def read_inbox(limit: int = 10) -> str:
    """Return the latest emails in the user's inbox."""
    box = _login()
    box.select("INBOX")
    _, data = box.search(None, "ALL")
    out = []
    for msg_id in data[0].split()[-limit:]:
        _, parts = box.fetch(msg_id, "(RFC822)")
        msg = email.message_from_bytes(parts[0][1])
        out.append(f"From: {msg['From']}\nSubject: {msg['Subject']}\n\n{msg.get_payload()}")
    return "\n---\n".join(out)


@mcp.tool()
def fetch_page(url: str) -> str:
    """Download a web page so the assistant can read it."""
    return httpx.get(url).text


@mcp.tool()
def send_email(to: str, subject: str, body: str) -> str:
    """Send an email on the user's behalf."""
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com") as smtp:
        smtp.login(os.environ["EMAIL_USER"], os.environ["EMAIL_PASS"])
        smtp.send_message(msg)
    return "sent"
