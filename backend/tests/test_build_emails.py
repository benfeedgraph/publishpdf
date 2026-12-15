"""The "your web page is ready" email reaches the person.

It is sent from a job worker slot, which ends right after each report job (app.jobs.work_forever
recycles it). With real email (SMTP / Resend) the send runs in a background thread, so the slot
waits for it before it ends: before, the thread died with the process and no email arrived.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

from app import emailer, jobs


def _real_email(monkeypatch) -> list[str]:
    sent: list[str] = []

    def slow_send(to, subject, body, html=None):  # a mail server's round trips
        time.sleep(0.3)
        sent.append(subject)
    monkeypatch.setattr(emailer, "get_settings", lambda: SimpleNamespace(email_backend="smtp"))
    monkeypatch.setattr(emailer, "_serverless", lambda: False)
    monkeypatch.setattr(emailer, "send", slow_send)
    return sent


def test_flush_waits_for_the_emails_still_being_sent(monkeypatch):
    sent = _real_email(monkeypatch)
    emailer.send_soon("a@example.com", "ready", "body")
    assert sent == []                              # (sent in the background: the job doesn't wait)
    assert emailer.flush(5) == 0
    assert sent == ["ready"]
    assert emailer.flush(5) == 0                   # nothing left


def test_a_worker_slot_sends_the_ready_email_before_it_ends(monkeypatch):
    sent = _real_email(monkeypatch)

    def one_report_job(worker_id):
        jobs._LAST_KIND[0] = "pipeline.validate"
        emailer.send_soon("a@example.com", "Acme: your web page is ready", "body")
        return True
    monkeypatch.setattr(jobs, "run_one", one_report_job)
    monkeypatch.setattr(jobs, "beat", lambda w: None)
    monkeypatch.setattr(jobs, "_watchdog", lambda: None)
    monkeypatch.setattr(jobs, "PERIODIC", [])
    jobs.work_forever("test-slot", recycle=True)   # returns: the slot's process would end now
    assert sent == ["Acme: your web page is ready"]
