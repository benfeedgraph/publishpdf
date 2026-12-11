"""Outbound email. `console` backend (dev/test) logs the message and keeps it in
memory so tests can read magic links; `smtp` sends via SMTP_* settings."""

from __future__ import annotations

import logging
import os
import smtplib
import threading
from dataclasses import dataclass
from email.message import EmailMessage

from app.config import get_settings

log = logging.getLogger(__name__)


@dataclass
class SentEmail:
    to: str
    subject: str
    body: str


OUTBOX: list[SentEmail] = []  # console backend only


def send(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    if settings.email_backend == "smtp" and (settings.smtp_host or "").lower() == "smtp.resend.com" \
            and settings.smtp_password:
        _send_resend_api(settings, to, subject, body)
        return
    if settings.email_backend == "smtp":
        if not settings.smtp_host:
            raise RuntimeError("SMTP_HOST is required when EMAIL_BACKEND=smtp")
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = settings.email_from, to, subject
        msg.set_content(body)
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as smtp:
            smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password or "")
            smtp.send_message(msg)
        return
    if settings.is_production:
        raise RuntimeError("console email backend is not allowed in production")
    OUTBOX.append(SentEmail(to, subject, body))
    log.warning("[console email] to=%s subject=%s\n%s", to, subject, body)


def _send_resend_api(settings, to: str, subject: str, body: str) -> None:
    """Resend's HTTPS API with the same key as its SMTP login: one request instead of an
    SMTP conversation (connect, STARTTLS, login, send — about ten round trips), which is
    what a person waits on for their sign-in code."""
    import httpx

    r = httpx.post("https://api.resend.com/emails", timeout=15,
                   headers={"Authorization": f"Bearer {settings.smtp_password}"},
                   json={"from": settings.email_from, "to": [to], "subject": subject, "text": body})
    if r.status_code >= 400:
        raise RuntimeError(f"Resend refused the email ({r.status_code}): {r.text[:200]}")


def _serverless() -> bool:
    """Vercel/Lambda freeze the process once the response is sent, so a background send could be lost."""
    return bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))


class EmailNotSent(RuntimeError):
    """The mail service refused or couldn't take the message (send_checked)."""


def send_checked(to: str, subject: str, body: str, *, wait: float = 8.0) -> None:
    """Send, and say so when it fails: what a sign-in code needs, as the person is waiting for it.
    Waits up to `wait` seconds for the mail service; a refusal in that time (a key that no longer
    works, a sender it won't send for, its limit reached) raises EmailNotSent after logging why,
    instead of the person being told a code is on its way when none is. A send still going after
    `wait` carries on in the background, as send_soon does (its failure is logged)."""
    if get_settings().email_backend != "smtp" or _serverless():
        try:
            send(to, subject, body)
        except Exception as e:
            log.exception("sending email to %s failed", to)
            raise EmailNotSent(str(e)) from e
        return
    failed: list[BaseException] = []

    def run() -> None:
        try:
            send(to, subject, body)
        except Exception as e:  # noqa: BLE001 - reported to the caller, or logged when it's gone
            failed.append(e)
            log.exception("sending email to %s failed", to)

    t = threading.Thread(target=run, name="email", daemon=True)
    t.start()
    t.join(wait)
    if failed:
        raise EmailNotSent(str(failed[0])) from failed[0]


def send_soon(to: str, subject: str, body: str) -> None:
    """Send without making the person wait for the mail server (a TLS handshake and login
    take seconds). Sign-in codes and links use this; the request returns at once."""
    if get_settings().email_backend != "smtp" or _serverless():
        send(to, subject, body)
        return

    def run() -> None:
        try:
            send(to, subject, body)
        except Exception:
            log.exception("sending email to %s failed", to)

    threading.Thread(target=run, name="email", daemon=True).start()
