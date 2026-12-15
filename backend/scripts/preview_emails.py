"""Write every PublishPDF email (app/emails.py) as an HTML file, plus an index page, to look at
them in a browser:  python scripts/preview_emails.py [folder]   (default: .email-previews)."""

from __future__ import annotations

import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import emails  # noqa: E402
from app.config import get_settings  # noqa: E402

BASE = get_settings().dashboard_url
SAMPLES = {
    "sign-in-link": emails.sign_in_link(f"{BASE}/auth/verify?token=sample", 15),
    "sign-in-code": emails.sign_in_code("482913", 10),
    "invite": emails.invite("Acme Industries Limited", "client_admin", f"{BASE}/invite?token=sample", 7),
    "build-ready-to-confirm": emails.build_ready("Acme Industries Limited", f"{BASE}/acme/reports/q2-fy2026/verify", 3),
    "build-ready-to-publish": emails.build_ready("Acme Industries Limited", f"{BASE}/acme/reports/q2-fy2026/publish", 0),
    "build-failed": emails.build_failed("We couldn't read this PDF right now. Please try again.",
                                        f"{BASE}/acme/reports/q2-fy2026/verify", "Acme Industries Limited"),
    "security-code": emails.security_code("730215", 10),
    "recovery-code-used": emails.recovery_code_used(7),
    "two-factor-off": emails.mfa_turned_off(),
    "two-factor-reset": emails.mfa_reset_by_admin(),
    "domain-certificate": emails.domain_cert_not_renewed("reports.acme.com", "Acme Industries Limited",
                                                         "22 Dec 2026, 09:00 UTC", "letsencrypt.org", f"{BASE}/acme/domain"),
    "domain-problem": emails.domain_problem("reports.acme.com", "Acme Industries Limited",
                                            "The CNAME record for reports.acme.com points to the wrong place.",
                                            f"{BASE}/acme/domain"),
}


def main(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    items = []
    for name, mail in SAMPLES.items():
        (out / f"{name}.html").write_text(mail.html, encoding="utf-8")
        (out / f"{name}.txt").write_text(f"Subject: {mail.subject}\n\n{mail.text}", encoding="utf-8")
        items.append(f'<li><a href="{name}.html">{escape(mail.subject)}</a> · <a href="{name}.txt">text</a></li>')
    index = out / "index.html"
    index.write_text("<!DOCTYPE html><meta charset=utf-8><title>PublishPDF emails</title>"
                     "<body style='font:15px/1.7 system-ui;margin:40px'><h1>PublishPDF emails</h1><ul>"
                     + "".join(items) + "</ul>", encoding="utf-8")
    return index


if __name__ == "__main__":
    print(main(Path(sys.argv[1] if len(sys.argv) > 1 else ".email-previews")).resolve())
