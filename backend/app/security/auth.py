"""Passwordless auth: 6-digit email codes (and magic links for invites), optional TOTP,
self-serve sign-up, and tenant invites.

Security properties:
- Tokens (magic link, invite, session) are 256-bit random; only their SHA-256 is stored.
- Login never reveals whether an email has an account.
- Magic links and invites are single-use (consumed with a conditional UPDATE).
- MFA is required for platform admins and anyone who is client_admin in any tenant
  (the roles that can publish). It is evaluated on every request, so promoting a
  reviewer to admin demands MFA from their next request on.
- A session that has not passed MFA can still reach the MFA endpoints (enrol /
  verify / logout) — gating the *operation*, never the way out of the gate.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import and_, func, select, text
from sqlalchemy.orm import Session, aliased

from app import audit, db, emailer
from app.config import get_settings
from app.models import AuthSession, Invite, LoginToken, Membership, Tenant, User
from app.tenancy import Context, Role, system_context, user_context

LOGIN_RATE_LIMIT = 5          # magic links per user per window
LOGIN_RATE_WINDOW = timedelta(minutes=15)


class AuthError(Exception):
    """Plain-language auth failure safe to show the user."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _fernet() -> Fernet:
    return Fernet(get_settings().app_secret_key.encode())


def normalize_email(email: str) -> str:
    return email.strip().lower()


# --------------------------------------------------------------------------- login


def request_magic_link(email: str, ip: str | None = None) -> str | None:
    """Email a sign-in link if the account exists. Always returns normally.
    Returns the link only in local development with the console email backend, so
    the dashboard can offer it directly (never in any other environment)."""
    settings = get_settings()
    email = normalize_email(email)
    with db.session(system_context()) as s:
        user = s.scalars(select(User).where(User.email == email)).first()
        if user is None or user.disabled_at is not None:
            return None
        recent = s.scalar(select(func.count()).select_from(LoginToken).where(
            LoginToken.user_id == user.id, LoginToken.created_at > _now() - LOGIN_RATE_WINDOW))
        if recent >= LOGIN_RATE_LIMIT:
            return None
        token = new_token()
        s.add(LoginToken(user_id=user.id, token_hash=hash_token(token),
                         expires_at=_now() + timedelta(minutes=settings.magic_link_ttl_minutes)))
    link = f"{settings.dashboard_url}/auth/verify?token={quote(token)}"
    emailer.send_soon(email, "Your sign-in link",
                 f"Click to sign in:\n\n{link}\n\n"
                 f"This link expires in {settings.magic_link_ttl_minutes} minutes and works once.\n"
                 "If you didn't ask for it, you can ignore this email.")
    if settings.env == "development" and settings.email_backend == "console":
        return link
    return None


def consume_magic_link(token: str, ip: str | None, user_agent: str | None) -> str:
    """Exchange a magic-link token for a new session token."""
    with db.session(system_context()) as s:
        user_id = s.execute(text("""
            UPDATE login_tokens SET used_at = now()
            WHERE token_hash = :h AND used_at IS NULL AND expires_at > now()
            RETURNING user_id"""), {"h": hash_token(token)}).scalar()
        if user_id is None:
            raise AuthError("This sign-in link is invalid or has expired. Request a new one.")
        user = s.get(User, user_id)
        if user is None or user.disabled_at is not None:
            raise AuthError("This account is disabled.")
        session_token = _create_session(s, user.id, ip, user_agent)
        audit.record(s, system_context(), "auth.login", target_type="user", target_id=user.id,
                     actor_user_id=user.id, ip=ip)
    return session_token


def _create_session(s: Session, user_id: uuid.UUID, ip: str | None, user_agent: str | None, *,
                    mfa_verified: bool = False) -> str:
    token = new_token()
    s.add(AuthSession(user_id=user_id, token_hash=hash_token(token), ip=ip,
                      user_agent=(user_agent or "")[:500],
                      mfa_verified_at=_now() if mfa_verified else None,
                      expires_at=_now() + timedelta(hours=get_settings().session_ttl_hours)))
    return token


DEMO_EMAIL = "demo@publishpdf.ai"
DEMO_RATE_LIMIT = 30          # sessions for the shared demo account per window


def me_json(user: User, *, mfa_required: bool, mfa_enrolled: bool, mfa_verified: bool,
            tenants: list[tuple]) -> dict:
    """What GET /api/auth/me returns; sign-in responses carry the same, so the dashboard
    opens without asking again."""
    full = mfa_verified or not mfa_required
    return {
        "user": {"id": str(user.id), "email": user.email, "name": user.name, "is_platform_admin": user.is_platform_admin},
        "mfa": {"required": mfa_required, "enrolled": mfa_enrolled, "verified": mfa_verified,
                "recovery_codes_left": recovery_codes_left(user) if mfa_enrolled else None},
        "fully_authenticated": full,
        "tenants": [{"id": str(t.id), "slug": t.slug, "name": t.name, "status": t.status, "role": role}
                    for t, role in tenants] if full else [],
    }


def sign_in_demo(ip: str | None, user_agent: str | None) -> tuple[str, dict]:
    """Sign in the shared demo account, with no email code. Returns (token, /me payload).

    Only ``demo@publishpdf.ai``. The account is created on first use, with its own
    workspace, and is never a platform admin. The session is marked past MFA because
    this identity is public: there is no secret to protect, and a 2FA screen would
    stop everyone who clicked the button.

    Everything happens in ONE database session and as few round trips as possible
    (each is ~75 ms from the API and ~240 ms from a laptop in India): the account, its
    recent sign-ins and its memberships in one query; the new session, its audit entry
    and the workspace list in the same transaction.
    """
    recent_q = (select(func.count()).select_from(AuthSession)
                .where(AuthSession.user_id == User.id, AuthSession.created_at > _now() - LOGIN_RATE_WINDOW)
                .scalar_subquery())
    members_q = (select(func.count()).select_from(Membership).where(Membership.user_id == User.id)
                 .scalar_subquery())
    with db.session(system_context()) as s:
        row = s.execute(select(User, recent_q, members_q).where(User.email == DEMO_EMAIL)).first()
        if row is None:
            user, recent, members = User(email=DEMO_EMAIL, name="Demo"), 0, 0
            s.add(user)
            s.flush()
        else:
            user, recent, members = row
        if user.disabled_at is not None:
            raise AuthError("The demo account is unavailable right now.")
        if user.is_platform_admin:
            raise AuthError("The demo account can't be used this way. Sign in with your email instead.")
        if recent >= DEMO_RATE_LIMIT:
            raise AuthError("The demo is busy. Wait a few minutes and try again.")
        if members == 0:
            tenant = s.scalars(select(Tenant).where(Tenant.slug == "demo")).first()
            if tenant is None:
                tenant = Tenant(slug="demo", name="PublishPDF Demo")
                s.add(tenant)
                s.flush()
            s.add(Membership(tenant_id=tenant.id, user_id=user.id, role=Role.client_admin.value))
        token = _create_session(s, user.id, ip, user_agent, mfa_verified=True)
        audit.record(s, system_context(), "auth.login", target_type="user", target_id=user.id,
                     actor_user_id=user.id, ip=ip, after={"method": "demo"})
        rows = s.execute(select(Tenant, Membership.role).join(Membership, Membership.tenant_id == Tenant.id)
                         .where(Membership.user_id == user.id).order_by(Tenant.name)).all()
        is_admin = any(role == Role.client_admin.value for _, role in rows)
        me = me_json(user, mfa_required=user.totp_enabled_at is not None
                     or (get_settings().mfa_required_for_admins and is_admin),
                     mfa_enrolled=user.totp_enabled_at is not None, mfa_verified=True, tenants=rows)
    return token, me


# --------------------------------------------------------------------------- email codes


CODE_RATE_LIMIT = 5            # codes per email per window
CODE_MAX_ATTEMPTS = 5          # wrong guesses before a code is burned


def _code_hash(email: str, code: str) -> str:
    return hashlib.sha256(f"{get_settings().app_secret_key}:{email}:{code}".encode()).hexdigest()


def _check_code_rate(s: Session, email: str) -> None:
    from app.models import EmailCode

    recent = s.scalar(select(func.count()).select_from(EmailCode).where(
        EmailCode.email == email, EmailCode.created_at > _now() - LOGIN_RATE_WINDOW))
    if recent >= CODE_RATE_LIMIT:
        raise AuthError("Too many codes requested. Wait a few minutes and try again.")


def _new_email_code(s: Session, email: str, ip: str | None) -> str:
    """Store a fresh 6-digit code for `email` (rate-limited) and return it, to be emailed."""
    from app.models import EmailCode

    _check_code_rate(s, email)
    code = f"{secrets.randbelow(10 ** 6):06d}"
    s.add(EmailCode(email=email, code_hash=_code_hash(email, code), ip=ip,
                    expires_at=_now() + timedelta(minutes=get_settings().email_code_ttl_minutes)))
    return code


def _use_email_code(s: Session, email: str, code: str) -> None:
    """Check the newest unused code emailed to `email` and use it up; AuthError if it's wrong."""
    from app.models import EmailCode

    code = "".join(ch for ch in code if ch.isdigit())
    row = s.scalars(select(EmailCode).where(EmailCode.email == email, EmailCode.used_at.is_(None),
                                            EmailCode.expires_at > func.now())
                    .order_by(EmailCode.created_at.desc())).first()
    if row is None:
        raise AuthError("That code has expired. Request a new one.")
    if row.attempts >= CODE_MAX_ATTEMPTS:
        raise AuthError("Too many wrong codes. Request a new one.")
    if not secrets.compare_digest(row.code_hash, _code_hash(email, code)):
        row.attempts += 1
        s.commit()
        left = CODE_MAX_ATTEMPTS - row.attempts
        raise AuthError("That code isn't right." + (f" {left} tries left." if left > 0 else " Request a new one."))
    row.used_at = _now()


def request_email_code(email: str, ip: str | None = None) -> str | None:
    """Send a 6-digit sign-in code to any address (existing account or not, so the
    response never reveals which). Returns the code only in local development with
    the console email backend."""
    settings = get_settings()
    email = normalize_email(email)
    with db.session(system_context()) as s:
        user = s.scalars(select(User).where(User.email == email)).first()
        if user is not None and user.disabled_at is not None:
            return None
        code = _new_email_code(s, email, ip)
    emailer.send_soon(email, f"{code} is your PublishPDF code",
                 f"Your sign-in code is:\n\n    {code}\n\nIt expires in {settings.email_code_ttl_minutes} minutes. "
                 "If you didn't ask for it, you can ignore this email.")
    if settings.env == "development" and settings.email_backend == "console":
        return code
    return None


@dataclass(frozen=True)
class CodeResult:
    session_token: str | None = None      # existing user: signed in
    signup_token: str | None = None       # new email: finish sign-up with a name and company


def verify_email_code(email: str, code: str, ip: str | None, user_agent: str | None) -> CodeResult:
    from app.models import SignupToken

    email = normalize_email(email)
    with db.session(system_context()) as s:
        _use_email_code(s, email, code)
        user = s.scalars(select(User).where(User.email == email)).first()
        if user is not None:
            if user.disabled_at is not None:
                raise AuthError("This account is disabled.")
            token = _create_session(s, user.id, ip, user_agent)
            audit.record(s, system_context(), "auth.login", target_type="user", target_id=user.id,
                         actor_user_id=user.id, ip=ip, after={"method": "email_code"})
            return CodeResult(session_token=token)
        if not get_settings().allow_self_signup:
            raise AuthError("There's no account for this email. Ask your administrator for an invitation.")
        signup = new_token()
        s.add(SignupToken(email=email, token_hash=hash_token(signup), expires_at=_now() + timedelta(minutes=30)))
        return CodeResult(signup_token=signup)


def complete_signup(signup_token: str, name: str, company: str, ip: str | None, user_agent: str | None) -> str:
    """Create the user and their own workspace (they become its admin); returns a session token."""
    from app.models import SignupToken

    name, company = name.strip()[:120], company.strip()[:200]
    if not name or not company:
        raise AuthError("Enter your name and your company's name.")
    with db.session(system_context()) as s:
        st = s.execute(text("""UPDATE signup_tokens SET used_at = now()
                               WHERE token_hash = :h AND used_at IS NULL AND expires_at > now()
                               RETURNING email"""), {"h": hash_token(signup_token)}).scalar()
        if st is None:
            raise AuthError("This sign-up has expired. Start again with your email.")
        if s.scalars(select(User).where(User.email == st)).first():
            raise AuthError("An account already exists for this email. Sign in instead.")
        user = User(email=st, name=name)
        s.add(user)
        s.flush()
        _create_workspace(s, user, company, "auth.signup", ip)
        _ = SignupToken
        return _create_session(s, user.id, ip, user_agent)


def _create_workspace(s: Session, user: User, company: str, action: str, ip: str | None) -> Tenant:
    """A new workspace on the Free plan (and its monthly AI credit allowance), with `user` as its admin."""
    from app import plans, slugs

    slug = slugs.workspace_slug(company, lambda x: s.scalars(select(Tenant).where(Tenant.slug == x)).first() is not None)
    tenant = Tenant(slug=slug, name=company, plan=plans.DEFAULT_PLAN,
                    ai_monthly_credit_limit=plans.allowance_for(plans.DEFAULT_PLAN))
    s.add(tenant)
    s.flush()
    s.add(Membership(tenant_id=tenant.id, user_id=user.id, role=Role.client_admin.value))
    audit.record(s, system_context(), action, tenant_id=tenant.id, actor_user_id=user.id,
                 target_type="user", target_id=user.id, after={"email": user.email, "company": company, "slug": slug}, ip=ip)
    return tenant


def create_own_workspace(state: AuthState, company: str, name: str | None, ip: str | None) -> None:
    """A signed-in person who belongs to no workspace (removed from their team, or their
    workspace was deleted) makes their own, as a new sign-up would. Without this they are
    signed in with nowhere to go."""
    company = company.strip()[:200]
    if not company:
        raise AuthError("Enter your company's name.")
    if not get_settings().allow_self_signup:
        raise AuthError("Ask your administrator for an invitation to a workspace.")
    with db.session(system_context()) as s:
        user = s.get(User, state.user.id)
        if user is None:
            raise AuthError("Please sign in again.")
        if s.scalars(select(Membership).where(Membership.user_id == user.id)).first() is not None:
            raise AuthError("You already belong to a workspace.")
        if name and name.strip() and not user.name:
            user.name = name.strip()[:120]
        _create_workspace(s, user, company, "auth.workspace_created", ip)


# --------------------------------------------------------------------------- sessions


@dataclass(frozen=True)
class AuthState:
    user: User
    session_id: uuid.UUID
    mfa_required: bool
    mfa_enrolled: bool
    mfa_verified: bool

    @property
    def fully_authenticated(self) -> bool:
        return self.mfa_verified or not self.mfa_required

    def base_context(self) -> Context:
        return user_context(self.user.id, platform_admin=self.user.is_platform_admin)


def _state(sess: AuthSession, user: User, is_any_admin: bool) -> AuthState | None:
    if sess.revoked_at is not None or sess.expires_at <= _now() or user.disabled_at is not None:
        return None
    return AuthState(
        user=user,
        session_id=sess.id,
        mfa_required=user.totp_enabled_at is not None
        or (get_settings().mfa_required_for_admins and (user.is_platform_admin or bool(is_any_admin))),
        mfa_enrolled=user.totp_enabled_at is not None,
        mfa_verified=sess.mfa_verified_at is not None,
    )


def _is_admin_q():
    m = aliased(Membership)              # its own alias: the workspace query also joins memberships
    return (select(m.id).where(m.user_id == User.id, m.role == Role.client_admin.value)
            .correlate(User).exists().label("is_any_admin"))


def resolve_session(token: str | None) -> AuthState | None:
    if not token:
        return None
    # One query (runs on every request): session + user + "admin anywhere" together.
    with db.session(system_context()) as s:
        row = s.execute(select(AuthSession, User, _is_admin_q())
                        .join(User, User.id == AuthSession.user_id)
                        .where(AuthSession.token_hash == hash_token(token))).first()
        if row is None:
            return None
        state = _state(*row)
        if state is not None:
            s.expunge(state.user)
        return state


def resolve_session_in_tenant(token: str | None, tenant_id: uuid.UUID) -> tuple[AuthState | None, Any, Any]:
    """(state, tenant, membership) for a request to one workspace — the session check and
    the membership check in ONE query (every workspace request makes both; separately
    they cost three more round trips)."""
    if not token:
        return None, None, None
    with db.session(system_context()) as s:
        row = s.execute(
            select(AuthSession, User, _is_admin_q(), Tenant, Membership)
            .join(User, User.id == AuthSession.user_id)
            .outerjoin(Tenant, Tenant.id == tenant_id)
            .outerjoin(Membership, and_(Membership.tenant_id == tenant_id, Membership.user_id == User.id))
            .where(AuthSession.token_hash == hash_token(token))).first()
        if row is None:
            return None, None, None
        sess, user, is_admin, tenant, membership = row
        state = _state(sess, user, is_admin)
        for obj in (user, tenant, membership):
            if obj is not None:
                s.expunge(obj)
        return state, tenant, membership


def logout(state: AuthState) -> None:
    with db.session(state.base_context()) as s:
        s.execute(text("UPDATE sessions SET revoked_at = now() WHERE id = :id"), {"id": state.session_id})


# --------------------------------------------------------------------------- MFA (TOTP)
#
# The authenticator secret and the hashes of the account's recovery codes are kept together,
# encrypted, in users.totp_secret_enc as JSON {"secret": ..., "recovery": [hash, ...]} (so
# recovery codes need no schema change). Accounts set up before recovery codes existed hold the
# bare secret, which reads as "no recovery codes left".

RECOVERY_CODE_COUNT = 10
# Letters only: a recovery code never looks like a 6-digit app code, so the two are told apart
# by shape (a client can't choose which check runs).
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz"


@dataclass
class _Totp:
    secret: str
    recovery: list[str]


def _load_totp(user: User) -> _Totp:
    try:
        raw = _fernet().decrypt((user.totp_secret_enc or "").encode()).decode()
    except InvalidToken as e:
        raise AuthError("Two-factor setup is corrupted; contact support.") from e
    if raw.startswith("{"):
        d = json.loads(raw)
        return _Totp(secret=d["secret"], recovery=list(d.get("recovery") or []))
    return _Totp(secret=raw, recovery=[])


def _store_totp(user: User, t: _Totp) -> None:
    blob = json.dumps({"secret": t.secret, "recovery": t.recovery})
    user.totp_secret_enc = _fernet().encrypt(blob.encode()).decode()


def _recovery_hash(user_id: uuid.UUID, code: str) -> str:
    return hashlib.sha256(f"{get_settings().app_secret_key}:recovery:{user_id}:{code}".encode()).hexdigest()


def _normalize_recovery(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


def _looks_like_recovery_code(code: str) -> bool:
    return any(ch.isalpha() for ch in code)


def _new_recovery_codes(user_id: uuid.UUID) -> tuple[list[str], list[str]]:
    """(codes to show once, hashes to keep)."""
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes, [_recovery_hash(user_id, _normalize_recovery(c)) for c in codes]


def recovery_codes_left(user: User) -> int | None:
    """How many unused recovery codes the account has; None when two-factor is off."""
    if user.totp_enabled_at is None or not user.totp_secret_enc:
        return None
    try:
        return len(_load_totp(user).recovery)
    except AuthError:
        return None


def begin_totp_enrollment(state: AuthState) -> str:
    """Create (or replace an unconfirmed) TOTP secret; returns the otpauth:// URI."""
    if state.mfa_enrolled:
        raise AuthError("Two-factor authentication is already set up for this account.")
    secret = pyotp.random_base32()
    with db.session(state.base_context()) as s:
        user = s.get(User, state.user.id)
        assert user is not None
        _store_totp(user, _Totp(secret=secret, recovery=[]))
    return pyotp.TOTP(secret).provisioning_uri(name=state.user.email,
                                              issuer_name=get_settings().totp_issuer)


def confirm_totp_enrollment(state: AuthState, code: str) -> list[str]:
    """Turn two-factor on. Returns the recovery codes, shown to the person exactly once."""
    if state.mfa_enrolled:
        raise AuthError("Two-factor authentication is already set up for this account.")
    with db.session(state.base_context()) as s:
        user = s.get(User, state.user.id)
        assert user is not None
        if not user.totp_secret_enc:
            raise AuthError("Start two-factor setup first.")
        if _looks_like_recovery_code(code):
            raise AuthError("Enter the 6-digit code from your authenticator app.")
        _check_code(s, state, user, code)
        codes, hashes = _new_recovery_codes(user.id)
        t = _load_totp(user)
        _store_totp(user, _Totp(secret=t.secret, recovery=hashes))
        user.totp_enabled_at = _now()
        s.execute(text("UPDATE sessions SET mfa_verified_at = now() WHERE id = :id"),
                  {"id": state.session_id})
        audit.record(s, state.base_context(), "auth.mfa_enrolled", target_type="user", target_id=user.id)
    return codes


@dataclass(frozen=True)
class VerifyResult:
    used_recovery_code: bool = False
    recovery_codes_left: int | None = None


def verify_totp(state: AuthState, code: str, ip: str | None = None) -> VerifyResult:
    """Pass the sign-in's second step with an app code or one of the account's recovery codes."""
    if not state.mfa_enrolled:
        raise AuthError("Set up two-factor authentication first.")
    with db.session(state.base_context()) as s:
        user = s.get(User, state.user.id)
        assert user is not None
        used = _check_code(s, state, user, code)
        s.execute(text("UPDATE sessions SET mfa_verified_at = now() WHERE id = :id"),
                  {"id": state.session_id})
        if used != "recovery":
            return VerifyResult()
        left = len(_load_totp(user).recovery)
        audit.record(s, state.base_context(), "auth.mfa_recovery_code_used", target_type="user",
                     target_id=user.id, after={"recovery_codes_left": left}, ip=ip)
    emailer.send_soon(state.user.email, "A PublishPDF recovery code was used",
                      "Someone signed in to your PublishPDF account with one of your two-factor recovery codes"
                      f" instead of the authenticator app. You have {left} recovery codes left.\n\n"
                      "If this was you and you no longer have your authenticator app, open Settings and turn"
                      " two-factor off, then set it up again on your new phone.\n"
                      "If it wasn't you, sign in and turn two-factor off and on again right away, and contact support.")
    return VerifyResult(used_recovery_code=True, recovery_codes_left=left)


def _check_code(s: Session, state: AuthState, user: User, code: str) -> str:
    """Check an app code, or a recovery code (used up on success). Returns "app" or "recovery".
    Wrong codes count against the session, which is revoked after too many."""
    t = _load_totp(user)
    if _looks_like_recovery_code(code):
        h = _recovery_hash(user.id, _normalize_recovery(code))
        ok = h in t.recovery
        if ok:
            _store_totp(user, _Totp(secret=t.secret, recovery=[x for x in t.recovery if x != h]))
        method = "recovery"
    else:
        ok = pyotp.TOTP(t.secret).verify(code.strip().replace(" ", ""), valid_window=1)
        method = "app"
    if ok:
        s.execute(text("UPDATE sessions SET mfa_failed_attempts = 0 WHERE id = :id"),
                  {"id": state.session_id})
        return method
    attempts = s.execute(text("""UPDATE sessions SET mfa_failed_attempts = mfa_failed_attempts + 1
                                 WHERE id = :id RETURNING mfa_failed_attempts"""),
                         {"id": state.session_id}).scalar_one()
    if attempts >= get_settings().totp_max_attempts:
        s.execute(text("UPDATE sessions SET revoked_at = now() WHERE id = :id"), {"id": state.session_id})
        s.commit()
        raise AuthError("Too many incorrect codes. Sign in again.")
    s.commit()
    raise AuthError("That code is incorrect. Try again.")


# Turning two-factor off, or replacing the recovery codes, needs a session that is already past
# two-factor AND a fresh proof: a code from the app, a recovery code, or a code emailed to the
# account. The emailed code is what lets someone who has lost their phone, but is still signed
# in, turn it off.


def send_security_email_code(state: AuthState, ip: str | None = None) -> str | None:
    """Email a 6-digit code to confirm a two-factor change. Returns the code only in local
    development with the console email backend."""
    settings = get_settings()
    email = normalize_email(state.user.email)
    with db.session(system_context()) as s:
        code = _new_email_code(s, email, ip)
    emailer.send_soon(email, f"{code} is your PublishPDF security code",
                      f"Your code to confirm a change to two-factor sign-in is:\n\n    {code}\n\n"
                      f"It expires in {settings.email_code_ttl_minutes} minutes. If you didn't ask for it,"
                      " someone may be signed in to your account: sign out everywhere and contact support.")
    if settings.env == "development" and settings.email_backend == "console":
        return code
    return None


def _confirm_change(s: Session, state: AuthState, user: User, code: str, via: str) -> None:
    if via == "email":
        # email_codes is only readable by the system (codes are for addresses, not users); the
        # code is used up even if the change itself then fails, as a sign-in code would be.
        with db.session(system_context()) as es:
            _use_email_code(es, normalize_email(user.email), code)
    else:
        _check_code(s, state, user, code)


def disable_totp(state: AuthState, code: str, via: str, ip: str | None = None) -> None:
    """Turn two-factor off for the signed-in person. If their role requires it
    (MFA_REQUIRED_FOR_ADMINS), they are asked to set it up again at their next sign-in."""
    if not state.fully_authenticated:
        raise AuthError("Finish signing in first.")
    if not state.mfa_enrolled:
        raise AuthError("Two-factor sign-in isn't on for this account.")
    with db.session(state.base_context()) as s:
        user = s.get(User, state.user.id)
        assert user is not None
        _confirm_change(s, state, user, code, via)
        user.totp_secret_enc = None
        user.totp_enabled_at = None
        audit.record(s, state.base_context(), "auth.mfa_disabled", target_type="user", target_id=user.id,
                     after={"confirmed_with": via}, ip=ip)
    emailer.send_soon(state.user.email, "Two-factor sign-in was turned off",
                      "Two-factor sign-in was turned off for your PublishPDF account. You'll now sign in with"
                      " the code we email you only.\n\n"
                      "If this wasn't you, sign in, turn it back on in Settings and contact support.")


def regenerate_recovery_codes(state: AuthState, code: str, via: str, ip: str | None = None) -> list[str]:
    """Replace the account's recovery codes (the old ones stop working). Shown once."""
    if not state.fully_authenticated:
        raise AuthError("Finish signing in first.")
    if not state.mfa_enrolled:
        raise AuthError("Turn on two-factor sign-in first.")
    with db.session(state.base_context()) as s:
        user = s.get(User, state.user.id)
        assert user is not None
        _confirm_change(s, state, user, code, via)
        t = _load_totp(user)
        codes, hashes = _new_recovery_codes(user.id)
        _store_totp(user, _Totp(secret=t.secret, recovery=hashes))
        audit.record(s, state.base_context(), "auth.mfa_recovery_codes_replaced", target_type="user",
                     target_id=user.id, after={"confirmed_with": via}, ip=ip)
    return codes


def admin_reset_totp(admin: AuthState, user_id: uuid.UUID, ip: str | None = None) -> str:
    """A platform admin turns two-factor off for someone who can't sign in (lost phone and no
    recovery codes). Returns the person's email."""
    if not admin.user.is_platform_admin:
        raise AuthError("Platform admins only.")
    with db.session(admin.base_context()) as s:
        user = s.get(User, user_id)
        if user is None:
            raise AuthError("No such user.")
        if user.totp_enabled_at is None and not user.totp_secret_enc:
            raise AuthError("Two-factor sign-in isn't on for this person.")
        email = user.email
        user.totp_secret_enc = None
        user.totp_enabled_at = None
        audit.record(s, admin.base_context(), "auth.mfa_reset_by_admin", target_type="user",
                     target_id=user.id, after={"email": email}, ip=ip)
    emailer.send_soon(email, "Two-factor sign-in was reset",
                      "A PublishPDF administrator turned off two-factor sign-in for your account, as you asked."
                      " Sign in with the code we email you; if your role needs two-factor you'll be asked to set"
                      " it up again on your phone.\n\nIf you didn't ask for this, contact support right away.")
    return email



# --------------------------------------------------------------------------- invites


def create_invite(s: Session, ctx: Context, email: str, role: Role) -> Invite:
    """Invite someone into ctx's tenant. Caller must have checked team.manage."""
    settings = get_settings()
    tenant_id = ctx.require_tenant()
    email = normalize_email(email)
    token = new_token()
    invite = Invite(tenant_id=tenant_id, email=email, role=role.value, token_hash=hash_token(token),
                    invited_by=ctx.user_id,
                    expires_at=_now() + timedelta(days=settings.invite_ttl_days))
    s.add(invite)
    s.flush()
    tenant = s.get(Tenant, tenant_id)
    audit.record(s, ctx, "team.invite_sent", target_type="invite", target_id=invite.id,
                 after={"email": email, "role": role.value})
    link = f"{settings.dashboard_url}/invite?token={quote(token)}"
    emailer.send(email, f"You're invited to {tenant.name if tenant else 'a workspace'}",
                 f"You've been invited as {role.value.replace('_', ' ')}.\n\nAccept:\n{link}\n\n"
                 f"This invitation expires in {settings.invite_ttl_days} days.")
    return invite


@dataclass(frozen=True)
class InvitePreview:
    tenant_name: str
    email: str
    role: str


def preview_invite(token: str) -> InvitePreview:
    with db.session(system_context()) as s:
        inv = _valid_invite(s, token)
        tenant = s.get(Tenant, inv.tenant_id)
        assert tenant is not None
        return InvitePreview(tenant.name, inv.email, inv.role)


def accept_invite(token: str, ip: str | None, user_agent: str | None) -> str:
    """Accept an invite: create the user if needed, add the membership, start a session.
    The invite link reached the invitee's inbox, so it proves email ownership."""
    with db.session(system_context()) as s:
        inv = _valid_invite(s, token)
        claimed = s.execute(text("""UPDATE invites SET accepted_at = now()
                                    WHERE id = :id AND accepted_at IS NULL RETURNING id"""),
                            {"id": inv.id}).scalar()
        if claimed is None:
            raise AuthError("This invitation has already been used.")
        user = s.scalars(select(User).where(User.email == inv.email)).first()
        if user is None:
            user = User(email=inv.email)
            s.add(user)
            s.flush()
        elif user.disabled_at is not None:
            raise AuthError("This account is disabled.")
        existing = s.scalars(select(Membership).where(Membership.tenant_id == inv.tenant_id,
                                                      Membership.user_id == user.id)).first()
        if existing is None:
            s.add(Membership(tenant_id=inv.tenant_id, user_id=user.id, role=inv.role))
        else:
            existing.role = inv.role
        audit.record(s, system_context(), "team.invite_accepted", tenant_id=inv.tenant_id,
                     actor_user_id=user.id, target_type="user", target_id=user.id,
                     after={"role": inv.role}, ip=ip)
        return _create_session(s, user.id, ip, user_agent)


def _valid_invite(s: Session, token: str) -> Invite:
    inv = s.scalars(select(Invite).where(Invite.token_hash == hash_token(token))).first()
    if inv is None or inv.revoked_at is not None or inv.expires_at <= _now():
        raise AuthError("This invitation is invalid or has expired. Ask your admin for a new one.")
    if inv.accepted_at is not None:
        raise AuthError("This invitation has already been used.")
    tenant = s.get(Tenant, inv.tenant_id)
    if tenant is None or tenant.status != "active":
        raise AuthError("This workspace is not active.")
    return inv
