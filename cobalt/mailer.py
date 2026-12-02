"""Delivery backend for send_invoice.

Three modes, selected by MAIL_MODE:

  mock   (default) -- render the invoice to outbox/ and record it. No network,
                      no credentials, reproducible for a grader, and safe to run
                      across a 20-conversation test sweep.
  smtp             -- real send via SMTP (e.g. Gmail + app password).
  resend           -- real send via the Resend HTTP API.

The tool layer treats all three identically: they return a receipt dict or raise
MailDeliveryError.
"""
from __future__ import annotations

import json
import smtplib
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from .config import settings
from .errors import MailDeliveryError


def render_invoice(member: dict[str, Any], month: str, lines: list[dict[str, Any]],
                   total: float, *, charges: float | None = None,
                   credits: float | None = None) -> tuple[str, str]:
    """Return (subject, body) for the invoice email."""
    subject = f"Cobalt Creek invoice {month} - {member['name']} ({member['member_id']})"
    w = 64
    out = [
        "=" * w,
        "COBALT CREEK CO-WORKING SPACE".center(w),
        f"Invoice for {month}".center(w),
        "=" * w,
        "",
        f"Member   : {member['name']} ({member['member_id']})",
        f"Email    : {member['email']}",
        f"Plan     : {member['plan']}",
        f"Issued   : {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "",
        "-" * w,
        f"{'DATE':<12}{'DESCRIPTION':<36}{'AMOUNT':>16}",
        "-" * w,
    ]
    charge_lines = [ln for ln in lines if ln["amount"] >= 0]
    credit_lines = [ln for ln in lines if ln["amount"] < 0]
    for ln in charge_lines:
        desc = ln["description"][:34]
        out.append(f"{ln['entry_date']:<12}{desc:<36}{settings.money(ln['amount']):>16}")
    if not charge_lines:
        out.append(f"{'':<12}{'(no chargeable usage this month)':<36}{'':>16}")
    charges = sum(ln["amount"] for ln in charge_lines) if charges is None else charges
    out += ["-" * w, f"{'CHARGES THIS MONTH':<48}{settings.money(charges):>16}"]
    if credit_lines:
        out += ["", "PAYMENTS & CREDITS", "-" * w]
        for ln in credit_lines:
            desc = ln["description"][:34]
            out.append(
                f"{ln['entry_date']:<12}{desc:<36}{settings.money(-ln['amount']):>16}")
        credits = sum(-ln["amount"] for ln in credit_lines) if credits is None else credits
        out += ["-" * w, f"{'TOTAL PAYMENTS & CREDITS':<48}{settings.money(credits):>16}"]
    out += [
        "=" * w,
        f"{'NET FOR ' + month:<48}{settings.money(total):>16}",
        "=" * w,
        "",
        f"Credits on account : {settings.money(member['credit_balance'])}",
        f"Outstanding dues   : {settings.money(member['dues'])}",
        "",
        "Questions? Reply to this email or ask at the front desk.",
        "=" * w,
    ]
    return subject, "\n".join(out)


def send(to_email: str, subject: str, body: str, *, tag: str) -> dict[str, Any]:
    mode = settings.mail_mode
    if mode == "mock":
        return _send_mock(to_email, subject, body, tag=tag)
    if mode == "smtp":
        return _send_smtp(to_email, subject, body)
    if mode == "resend":
        return _send_resend(to_email, subject, body)
    raise MailDeliveryError(
        f"MAIL_MODE='{mode}' is not supported (use mock, smtp or resend).",
        hint="Tell the user invoice delivery is misconfigured.",
    )


def _send_mock(to_email: str, subject: str, body: str, *, tag: str) -> dict[str, Any]:
    outbox: Path = settings.outbox_path
    outbox.mkdir(parents=True, exist_ok=True)
    path = outbox / f"{tag}.txt"
    header = (f"To: {to_email}\nFrom: {settings.mail_from}\nSubject: {subject}\n"
              f"Date: {datetime.now().isoformat(timespec='seconds')}\n"
              f"X-Transport: mock\n{'-' * 64}\n")
    path.write_text(header + body, encoding="utf-8")
    return {"transport": "mock", "to": to_email, "file_path": str(path),
            "note": "MAIL_MODE=mock - written to the local outbox, not emailed."}


def _send_smtp(to_email: str, subject: str, body: str) -> dict[str, Any]:
    if not (settings.smtp_host and settings.smtp_user and settings.smtp_password):
        raise MailDeliveryError(
            "SMTP is selected but SMTP_HOST / SMTP_USER / SMTP_PASSWORD are not set.",
            hint="Tell the user email is not configured; offer the invoice another way.",
        )
    msg = EmailMessage()
    msg["From"] = settings.mail_from or settings.smtp_user
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
            s.starttls()
            s.login(settings.smtp_user, settings.smtp_password)
            s.send_message(msg)
    except Exception as exc:
        raise MailDeliveryError(
            f"SMTP delivery failed: {type(exc).__name__}.",
            hint="Tell the user the invoice could not be emailed and suggest retrying.",
        ) from None
    return {"transport": "smtp", "to": to_email, "host": settings.smtp_host}


def _send_resend(to_email: str, subject: str, body: str) -> dict[str, Any]:
    if not settings.resend_api_key:
        raise MailDeliveryError(
            "RESEND_API_KEY is not set but MAIL_MODE=resend.",
            hint="Tell the user email is not configured.",
        )
    payload = json.dumps({
        "from": settings.mail_from, "to": [to_email],
        "subject": subject, "text": body,
    }).encode()
    req = urllib.request.Request(
        "https://api.resend.com/emails", data=payload, method="POST",
        headers={"Authorization": f"Bearer {settings.resend_api_key}",
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise MailDeliveryError(
            f"Resend rejected the request (HTTP {exc.code}).",
            hint="Tell the user the invoice could not be emailed.",
        ) from None
    except Exception as exc:
        raise MailDeliveryError(
            f"Resend delivery failed: {type(exc).__name__}.",
            hint="Tell the user the invoice could not be emailed.",
        ) from None
    return {"transport": "resend", "to": to_email, "provider_id": data.get("id")}
