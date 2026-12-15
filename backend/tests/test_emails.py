"""Every email in the branded layout (app/emails.py, app/email_layout.py): HTML and the same in text."""

from __future__ import annotations

import re
from email import message_from_bytes

from app import emailer, emails
from app.email_layout import Email, compose


def test_an_email_is_html_and_text_saying_the_same():
    m = emails.build_ready("Acme Industries Limited", "https://app.example.com/acme/reports/q2/verify", 3)
    assert m.subject == "Acme Industries Limited: your web page is ready, 3 figures to confirm"
    for part in (m.text, m.html):
        assert "Your web page is ready to check" in part and "3 figures need your decision" in part
        assert "https://app.example.com/acme/reports/q2/verify" in part
    assert 'href="https://app.example.com/acme/reports/q2/verify"' in m.html and ">Confirm the figures</a>" in m.html
    assert "/brand/publishpdf-logo-full-color@4x.png" in m.html and 'alt="PublishPDF"' in m.html
    assert "<script" not in m.html and "<svg" not in m.html


def test_the_action_link_is_the_first_link_in_the_text_and_a_code_the_first_number():
    link = emails.sign_in_link("https://app.example.com/auth/verify?token=abc", 15)
    assert re.search(r"https?://\S+", link.text).group(0) == "https://app.example.com/auth/verify?token=abc"
    code = emails.sign_in_code("482913", 10)
    assert re.search(r"\b(\d{6})\b", code.text).group(1) == "482913"
    assert code.subject == "482913 is your PublishPDF code" and ">482913</td>" in code.html


def test_what_people_typed_is_escaped():
    m = emails.build_failed("<b>bad</b> & \"quoted\"", "https://x.example/v?a=1&b=2", "<script>alert(1)</script> Ltd")
    assert "<script>alert(1)</script>" not in m.html and "&lt;script&gt;alert(1)&lt;/script&gt; Ltd" in m.html
    assert "&lt;b&gt;bad&lt;/b&gt; &amp; &quot;quoted&quot;" in m.html
    assert 'href="https://x.example/v?a=1&amp;b=2"' in m.html
    assert "<script>alert(1)</script> Ltd" in m.text           # (plain text is shown as text)


def test_each_tone_colours_the_cards_top_edge():
    edge = {t: re.search(r"border-top:4px solid (#[0-9A-F]{6})", compose(Email("s", "h", tone=t)).html).group(1)
            for t in ("info", "ok", "warn", "bad")}
    assert len(set(edge.values())) == 4


def test_smtp_sends_both_parts(monkeypatch):
    from app.config import get_settings
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, msg): sent.append(msg.as_bytes())

    cfg = get_settings()
    monkeypatch.setattr(cfg, "email_backend", "smtp")
    monkeypatch.setattr(cfg, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(cfg, "smtp_user", None)
    monkeypatch.setattr(emailer.smtplib, "SMTP", FakeSMTP)
    emailer.send_mail("a@example.com", emails.mfa_turned_off(), soon=False)
    msg = message_from_bytes(sent[0])
    assert msg.get_content_type() == "multipart/alternative"
    assert [p.get_content_type() for p in msg.get_payload()] == ["text/plain", "text/html"]


def test_the_console_outbox_keeps_the_html(monkeypatch):
    before = len(emailer.OUTBOX)
    emailer.send_mail("b@example.com", emails.invite("Acme", "client_admin", "https://x.example/invite?token=t", 7),
                      soon=False)
    mail = emailer.OUTBOX[before]
    assert mail.subject == "You're invited to Acme" and "Accept invitation" in mail.html
    assert "Client admin" in mail.body and "https://x.example/invite?token=t" in mail.body
