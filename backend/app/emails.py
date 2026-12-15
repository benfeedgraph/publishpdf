"""Every email PublishPDF sends, in one place: what each says, in the shared layout (app.email_layout).

Each function returns a Mail (subject, text and HTML) for app.emailer.send_mail. The wording is
the product's own: short, plain, one thing to do (one button) and why the person got it.
"""

from __future__ import annotations

from app.config import get_settings
from app.email_layout import Email, Mail, compose

_IGNORE = "Didn't ask for this? You can ignore this email. Nobody can sign in without it."
_ACCOUNT = "You're getting this email because it's about the security of your PublishPDF account."


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


# ------------------------------------------------------------------ signing in


def sign_in_link(link: str, minutes: int) -> Mail:
    return compose(Email(
        subject="Your sign-in link",
        heading="Sign in to PublishPDF",
        preheader=f"Your sign-in link. It works once, for {minutes} minutes.",
        paragraphs=[f"Click the button to sign in. The link works once and expires in {minutes} minutes."],
        button=("Sign in", link),
        note=_IGNORE,
        why="You're getting this email because someone asked to sign in to PublishPDF with this address.",
    ))


def sign_in_code(code: str, minutes: int) -> Mail:
    return compose(Email(
        subject=f"{code} is your PublishPDF code",
        heading="Your sign-in code",
        preheader=f"Enter it on the sign-in page. It expires in {minutes} minutes.",
        code=code,
        paragraphs=[f"Enter this code on the sign-in page. It expires in {minutes} minutes."],
        note=_IGNORE,
        why="You're getting this email because someone asked to sign in to PublishPDF with this address.",
    ))


# ------------------------------------------------------------------ two-factor sign-in


def security_code(code: str, minutes: int) -> Mail:
    return compose(Email(
        subject=f"{code} is your PublishPDF security code",
        heading="Confirm a change to two-factor sign-in",
        tone="warn",
        preheader=f"Your security code. It expires in {minutes} minutes.",
        code=code,
        paragraphs=[f"Enter this code to confirm the change. It expires in {minutes} minutes."],
        note="Didn't ask for this? Someone may be signed in to your account: sign out everywhere and contact support.",
        why=_ACCOUNT,
    ))


def recovery_code_used(left: int) -> Mail:
    return compose(Email(
        subject="A PublishPDF recovery code was used",
        heading="A recovery code was used to sign in",
        tone="warn",
        paragraphs=["Someone signed in to your PublishPDF account with one of your two-factor recovery codes "
                    "instead of the authenticator app.",
                    "If this was you and you no longer have your authenticator app, open Settings and turn "
                    "two-factor off, then set it up again on your new phone."],
        facts=[("Recovery codes left", str(left))],
        button=("Sign in to PublishPDF", get_settings().dashboard_url),
        note="Wasn't you? Sign in, turn two-factor off and on again right away, and contact support.",
        why=_ACCOUNT,
    ))


def mfa_turned_off() -> Mail:
    return compose(Email(
        subject="Two-factor sign-in was turned off",
        heading="Two-factor sign-in was turned off",
        tone="warn",
        paragraphs=["Two-factor sign-in was turned off for your PublishPDF account. From now on you'll sign in "
                    "with the code we email you only."],
        button=("Sign in to PublishPDF", get_settings().dashboard_url),
        note="Wasn't you? Sign in, turn it back on in Settings and contact support.",
        why=_ACCOUNT,
    ))


def mfa_reset_by_admin() -> Mail:
    return compose(Email(
        subject="Two-factor sign-in was reset",
        heading="Two-factor sign-in was reset",
        tone="warn",
        paragraphs=["A PublishPDF administrator turned off two-factor sign-in for your account, as you asked.",
                    "Sign in with the code we email you. If your role needs two-factor, you'll be asked to set it "
                    "up again on your phone."],
        button=("Sign in to PublishPDF", get_settings().dashboard_url),
        note="Didn't ask for this? Contact support right away.",
        why=_ACCOUNT,
    ))


# ------------------------------------------------------------------ the team


def invite(workspace: str | None, role: str, link: str, days: int) -> Mail:
    name = workspace or "a workspace"
    role_name = role.replace("_", " ")
    return compose(Email(
        subject=f"You're invited to {name}",
        heading=f"You're invited to {name} on PublishPDF",
        preheader=f"Join as {role_name}. The invitation is open for {_plural(days, 'day')}.",
        paragraphs=[f"You've been invited to join {name} on PublishPDF, where the team turns its PDFs into web "
                    "pages people can read, search and share."],
        facts=[("Workspace", name), ("Your role", role_name[:1].upper() + role_name[1:]),
               ("Invitation open for", _plural(days, "day"))],
        button=("Accept invitation", link),
        note="Not expecting this? You can ignore this email: nothing happens unless you accept.",
        why="You're getting this email because someone on PublishPDF invited this address to their workspace.",
    ))


# ------------------------------------------------------------------ a report's build


def build_ready(name: str, link: str, to_confirm: int) -> Mail:
    if to_confirm:
        return compose(Email(
            subject=f"{name}: your web page is ready, {_plural(to_confirm, 'figure')} to confirm",
            heading="Your web page is ready to check",
            tone="ok",
            paragraphs=["The web page for your PDF is built and checked.",
                        f"{_plural(to_confirm, 'figure needs', 'figures need')} your decision before it can go "
                        "live. Compare each one with your PDF and mark it correct or wrong."],
            facts=[("Report", name), ("Figures to confirm", str(to_confirm))],
            button=(f"Confirm {'the figure' if to_confirm == 1 else 'the figures'}", link),
            why="You're getting this email because you uploaded this PDF to PublishPDF.",
        ))
    return compose(Email(
        subject=f"{name}: your web page is ready to publish",
        heading="Your web page is ready to publish",
        tone="ok",
        paragraphs=["The web page for your PDF is built and every check passed. Take a last look, then publish it "
                    "and share the link."],
        facts=[("Report", name), ("Checks", "All passed")],
        button=("Review and publish", link),
        why="You're getting this email because you uploaded this PDF to PublishPDF.",
    ))


def build_failed(message: str, link: str, name: str | None = None) -> Mail:
    return compose(Email(
        subject="We couldn't build the web page for your PDF",
        heading="We couldn't build your web page",
        tone="bad",
        paragraphs=[message],
        facts=[("Report", name)] if name else [],
        button=("Open it and try again", link),
        why="You're getting this email because you uploaded this PDF to PublishPDF.",
    ))


# ------------------------------------------------------------------ custom domains


def domain_cert_not_renewed(hostname: str, company: str, until: str | None, cas: str, link: str) -> Mail:
    return compose(Email(
        subject=f"Certificate not renewed yet: {hostname} ({company})",
        heading="Your site's certificate hasn't renewed yet",
        tone="warn",
        paragraphs=[f"The SSL certificate for your report site {hostname} hasn't renewed yet. The site is still up.",
                    f"If your domain has CAA records, they must allow certificates from one of: {cas}."],
        facts=[("Site", hostname)] + ([("Valid until", until)] if until else []),
        button=("Open Domain settings", link),
        note="The PublishPDF team has been sent this message as well.",
        why="You're getting this email because you manage this workspace's custom domain on PublishPDF.",
    ))


def domain_problem(hostname: str, company: str, reason: str, link: str) -> Mail:
    return compose(Email(
        subject=f"Action needed: {hostname} ({company})",
        heading="Your report site needs attention",
        tone="bad",
        paragraphs=[f"Your report site {hostname} has a problem and may not be reachable:", reason,
                    "Fix the DNS record(s) shown in Domain settings, then press “Check now”."],
        facts=[("Site", hostname)],
        button=("Open Domain settings", link),
        why="You're getting this email because you manage this workspace's custom domain on PublishPDF.",
    ))
