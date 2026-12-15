"""Outbound email. `console` backend (dev/test) logs the message and keeps it in
memory so tests can read magic links; `smtp` sends via SMTP_* settings.

Each email goes as plain text and, when given, as HTML too (app.email_layout builds both):
mail apps show the HTML, and fall back to the text."""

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
    html: str | None = None


OUTBOX: list[SentEmail] = []  # console backend only


def send(to: str, subject: str, body: str, html: str | None = None) -> None:
    settings = get_settings()
    if settings.email_backend == "smtp" and (settings.smtp_host or "").lower() == "smtp.resend.com" \
            and settings.smtp_password:
        _send_resend_api(settings, to, subject, body, html)
        return
    if settings.email_backend == "smtp":
        if not settings.smtp_host:
            raise RuntimeError("SMTP_HOST is required when EMAIL_BACKEND=smtp")
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = settings.email_from, to, subject
        msg.set_content(body)
        if html:
            msg.add_alternative(html, subtype="html")
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as smtp:
            smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password or "")
            smtp.send_message(msg)
        return
    if settings.is_production:
        raise RuntimeError("console email backend is not allowed in production")
    OUTBOX.append(SentEmail(to, subject, body, html))
    log.warning("[console email] to=%s subject=%s\n%s", to, subject, body)


def _send_resend_api(settings, to: str, subject: str, body: str, html: str | None = None) -> None:
    """Resend's HTTPS API with the same key as its SMTP login: one request instead of an
    SMTP conversation (connect, STARTTLS, login, send — about ten round trips), which is
    what a person waits on for their sign-in code."""
    import httpx

    r = httpx.post("https://api.resend.com/emails", timeout=15,
                   headers={"Authorization": f"Bearer {settings.smtp_password}"},
                   json={"from": settings.email_from, "to": [to], "subject": subject, "text": body,
                         **({"html": html} if html else {})})
    if r.status_code >= 400:
        raise RuntimeError(f"Resend refused the email ({r.status_code}): {r.text[:200]}")


def _serverless() -> bool:
    """Vercel/Lambda freeze the process once the response is sent, so a background send could be lost."""
    return bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))


def send_soon(to: str, subject: str, body: str, html: str | None = None) -> None:
    """Send without making the person wait for the mail server (a TLS handshake and login
    take seconds). Sign-in codes and links use this; the request returns at once."""
    if get_settings().email_backend != "smtp" or _serverless():
        send(to, subject, body, html)
        return

    def run() -> None:
        try:
            send(to, subject, body, html)
        except Exception:
            log.exception("sending email to %s failed", to)
        finally:
            with _PENDING_LOCK:
                _PENDING.discard(t)

    t = threading.Thread(target=run, name="email", daemon=True)
    with _PENDING_LOCK:
        _PENDING.add(t)
    t.start()


_PENDING: set[threading.Thread] = set()
_PENDING_LOCK = threading.Lock()


def flush(timeout: float = 60.0) -> int:
    """Wait (at most `timeout` seconds in all) for the emails send_soon is still sending; how many
    were still unsent after that. A process that is about to end calls this first: a job worker
    slot ends right after each report job (app.jobs.work_forever), and the "your web page is
    ready" email it had just started would otherwise die with it, unsent."""
    import time
    end = time.monotonic() + timeout
    with _PENDING_LOCK:
        waiting = list(_PENDING)
    for t in waiting:
        t.join(max(0.0, end - time.monotonic()))
    left = sum(t.is_alive() for t in waiting)
    if left:
        log.warning("%s email(s) still unsent after waiting %ss", left, timeout)
    return left


def send_mail(to: str, mail, *, soon: bool = True) -> None:
    """Send an app.email_layout.Mail (its text and HTML). `soon`: without making the person wait
    for the mail server (send_soon); False: now (send), for a caller that must know it went."""
    (send_soon if soon else send)(to, mail.subject, mail.text, mail.html)
