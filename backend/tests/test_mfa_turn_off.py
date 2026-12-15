"""Turning two-factor off, recovery codes, and the platform admin's reset.

The case these exist for: someone deletes the authenticator entry from their phone. While they
are still signed in they can turn two-factor off (confirming with a code we email them); once
signed out they can get back in with a recovery code, or a platform admin can reset it.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import pyotp
from cryptography.fernet import Fernet
from sqlalchemy import select

from app import db, emailer
from app.config import get_settings
from app.models import AuditEntry, User
from app.tenancy import Role, system_context
from tests.conftest import add_member, last_link, make_tenant, make_user, sign_in


def _new_session(client, user) -> None:
    """Sign out, then sign in again with a magic link (the second step not done yet)."""
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": user.email})
    assert client.post("/api/auth/verify", json={"token": last_link(user.email, "/auth/verify")}).status_code == 200


def _turn_on(client) -> tuple[str, list[str]]:
    """Set up the authenticator from a signed-in session; returns (secret, recovery codes)."""
    uri = client.post("/api/auth/mfa/enroll").json()["otpauth_uri"]
    secret = parse_qs(urlparse(uri).query)["secret"][0]
    r = client.post("/api/auth/mfa/confirm", json={"code": pyotp.TOTP(secret).now()})
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"]


def _reviewer_with_2fa(client) -> tuple[User, str, list[str]]:
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_reviewer)            # two-factor optional for this role
    sign_in(client, u)
    secret, codes = _turn_on(client)
    return u, secret, codes


def _last_security_code(email: str) -> str:
    for mail in reversed(emailer.OUTBOX):
        if mail.to == email and mail.subject.endswith("is your PublishPDF security code"):
            return re.match(r"\d{6}", mail.subject).group(0)
    raise AssertionError(f"no security code emailed to {email}")


def _audit(action: str, user: User) -> list[AuditEntry]:
    with db.session(system_context()) as s:
        return list(s.scalars(select(AuditEntry).where(AuditEntry.action == action,
                                                       AuditEntry.target_id == str(user.id))))


def test_turning_on_returns_ten_recovery_codes(client):
    u, _, codes = _reviewer_with_2fa(client)
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(re.fullmatch(r"[a-z]{5}-[a-z]{5}", c) for c in codes)
    me = client.get("/api/auth/me").json()
    assert me["mfa"]["enrolled"] and me["mfa"]["recovery_codes_left"] == 10
    with db.session(system_context()) as s:              # only hashes are kept, and encrypted
        assert codes[0] not in (s.get(User, u.id).totp_secret_enc or "")


def test_turn_off_with_the_app_code(client):
    u, secret, _ = _reviewer_with_2fa(client)
    r = client.post("/api/auth/mfa/disable", json={"code": pyotp.TOTP(secret).now(), "via": "app"})
    assert r.status_code == 200, r.text
    me = client.get("/api/auth/me").json()
    assert not me["mfa"]["enrolled"] and not me["mfa"]["required"] and me["mfa"]["recovery_codes_left"] is None
    assert any(m.to == u.email and m.subject == "Two-factor sign-in was turned off" for m in emailer.OUTBOX)
    assert _audit("auth.mfa_disabled", u)[0].after == {"confirmed_with": "app"}
    _new_session(client, u)                              # next sign-in: no second step
    assert client.get("/api/auth/me").json()["fully_authenticated"]


def test_lost_phone_turn_off_with_an_emailed_code(client):
    u, _, _ = _reviewer_with_2fa(client)
    assert client.post("/api/auth/mfa/email-code").status_code == 202
    wrong = client.post("/api/auth/mfa/disable", json={"code": "000000", "via": "email"})
    assert wrong.status_code == 400 and "isn't right" in wrong.json()["detail"]
    assert client.get("/api/auth/me").json()["mfa"]["enrolled"]
    r = client.post("/api/auth/mfa/disable", json={"code": _last_security_code(u.email), "via": "email"})
    assert r.status_code == 200, r.text
    assert not client.get("/api/auth/me").json()["mfa"]["enrolled"]
    # the code is used up
    again = client.post("/api/auth/mfa/disable", json={"code": _last_security_code(u.email), "via": "email"})
    assert again.status_code == 400


def test_turn_off_with_a_recovery_code(client):
    u, _, codes = _reviewer_with_2fa(client)
    r = client.post("/api/auth/mfa/disable", json={"code": codes[3].upper(), "via": "app"})
    assert r.status_code == 200, r.text
    assert not client.get("/api/auth/me").json()["mfa"]["enrolled"]


def test_turn_off_needs_a_session_past_two_factor(client):
    u, secret, _ = _reviewer_with_2fa(client)
    _new_session(client, u)                              # signed in, second step not done
    for path in ("/api/auth/mfa/disable", "/api/auth/mfa/recovery-codes"):
        r = client.post(path, json={"code": pyotp.TOTP(secret).now(), "via": "app"})
        assert r.status_code == 403 and r.json()["detail"] == "mfa_required"
    assert client.post("/api/auth/mfa/email-code").status_code == 403


def test_a_recovery_code_signs_in_once(client):
    u, _, codes = _reviewer_with_2fa(client)
    _new_session(client, u)
    r = client.post("/api/auth/mfa/verify", json={"code": codes[0]})
    assert r.status_code == 200, r.text
    assert r.json()["used_recovery_code"] and r.json()["recovery_codes_left"] == 9
    assert client.get("/api/auth/me").json()["fully_authenticated"]
    assert any(m.to == u.email and m.subject == "A PublishPDF recovery code was used" for m in emailer.OUTBOX)
    _new_session(client, u)
    assert client.post("/api/auth/mfa/verify", json={"code": codes[0]}).status_code == 400
    assert client.post("/api/auth/mfa/verify", json={"code": codes[1]}).status_code == 200


def test_new_recovery_codes_replace_the_old_ones(client):
    u, secret, old = _reviewer_with_2fa(client)
    r = client.post("/api/auth/mfa/recovery-codes", json={"code": pyotp.TOTP(secret).now(), "via": "app"})
    assert r.status_code == 200, r.text
    new = r.json()["recovery_codes"]
    assert len(new) == 10 and not set(new) & set(old)
    _new_session(client, u)
    assert client.post("/api/auth/mfa/verify", json={"code": old[0]}).status_code == 400
    assert client.post("/api/auth/mfa/verify", json={"code": new[0]}).status_code == 200


def test_accounts_set_up_before_recovery_codes_still_work(client):
    """Older accounts hold the bare secret: they sign in as before, with 0 recovery codes,
    and can get codes (or turn two-factor off) from Settings."""
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_reviewer)
    secret = pyotp.random_base32()
    with db.session(system_context()) as s:
        row = s.get(User, u.id)
        row.totp_secret_enc = Fernet(get_settings().app_secret_key.encode()).encrypt(secret.encode()).decode()
        from datetime import datetime, timezone
        row.totp_enabled_at = datetime.now(timezone.utc)
    _new_session(client, u)
    assert client.post("/api/auth/mfa/verify", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    assert client.get("/api/auth/me").json()["mfa"]["recovery_codes_left"] == 0
    client.post("/api/auth/mfa/email-code")
    r = client.post("/api/auth/mfa/recovery-codes", json={"code": _last_security_code(u.email), "via": "email"})
    assert r.status_code == 200 and len(r.json()["recovery_codes"]) == 10


def test_admin_whose_role_requires_2fa_is_asked_to_set_it_up_again(client):
    """MFA_REQUIRED_FOR_ADMINS is on in the suite: turning it off keeps this session working,
    and the next sign-in asks for a new setup (moving to a new phone)."""
    t, u = make_tenant(), make_user()
    add_member(t, u, Role.client_admin)
    client.post("/api/auth/login", json={"email": u.email})
    client.post("/api/auth/verify", json={"token": last_link(u.email, "/auth/verify")})
    secret, _ = _turn_on(client)
    assert client.post("/api/auth/mfa/disable",
                       json={"code": pyotp.TOTP(secret).now(), "via": "app"}).status_code == 200
    assert client.get(f"/api/tenants/{t.id}").status_code == 200
    _new_session(client, u)
    r = client.get(f"/api/tenants/{t.id}")
    assert r.status_code == 403 and r.json()["detail"] == "mfa_enrollment_required"


def test_platform_admin_resets_a_locked_out_person(client):
    locked, _, _ = _reviewer_with_2fa(client)
    # someone who isn't a platform admin can't
    other = make_user()
    add_member(make_tenant(), other, Role.client_reviewer)
    sign_in(client, other)
    assert client.post(f"/api/admin/users/{locked.id}/mfa/reset").status_code == 403

    admin = make_user(platform_admin=True)
    client.post("/api/auth/logout")
    sign_in(client, admin)
    r = client.post(f"/api/admin/users/{locked.id}/mfa/reset")
    assert r.status_code == 200, r.text
    with db.session(system_context()) as s:
        row = s.get(User, locked.id)
        assert row.totp_enabled_at is None and row.totp_secret_enc is None
    assert any(m.to == locked.email and m.subject == "Two-factor sign-in was reset" for m in emailer.OUTBOX)
    entry = _audit("auth.mfa_reset_by_admin", locked)[0]
    assert entry.actor_user_id == admin.id
    assert client.post(f"/api/admin/users/{locked.id}/mfa/reset").status_code == 400   # already off
