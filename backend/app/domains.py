"""Custom subdomain connection (brief §6).

State machine
    pending --(CNAME + TXT ok, CAA allows)--> verified --(cert requested)--> ssl_issuing --(valid cert)--> live
       \\______________________________ failed (specific reason) <__________/                          |
    live --(CNAME removed/changed, cert fails)--> failed  (alert client admins + platform admins)

The DNS resolver and TLS probe are injectable so the whole flow is testable offline.
"""

from __future__ import annotations

import ipaddress
import re
import secrets
import socket
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import dns.exception
import dns.resolver
import idna                      # IDNA 2008 + UTS 46; installed with tldextract
import tldextract

from app.config import get_settings

_EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)   # bundled snapshot, no network


class DomainError(ValueError):
    pass


_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)
_LDH = re.compile(r"^[a-z0-9-]+$")
_EXAMPLE = "Enter a subdomain like investors.yourcompany.com."


def _platform_hosts() -> list[str]:
    """Names that belong to the platform itself, all read from configuration: its own domain,
    the CNAME target, the fixed part of the preview address and the by-path sites base."""
    cfg = get_settings()
    hosts = [cfg.platform_domain, cfg.platform_target_hostname,
             cfg.preview_url_pattern.split("{tenant_slug}")[-1].lstrip(".")]
    if cfg.public_sites_base_url:
        hosts.append(urlsplit(cfg.public_sites_base_url).hostname or "")
    return [h.lower().split(":")[0].strip(".") for h in hosts if h and h.strip(".")]


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def normalize_hostname(raw: str) -> str:
    """The hostname as DNS and TLS see it (lower case, IDNA A-labels such as xn--...), from
    what was typed or pasted: a full address (scheme, path, query, port) is cut down to its
    host. Raises DomainError with a reason a person can act on."""
    h = _SCHEME.sub("", raw.strip())
    h = re.split(r"[/?#]", h, maxsplit=1)[0]
    if re.search(r"\s", h):
        raise DomainError("A domain name can't contain spaces. " + _EXAMPLE)
    if "@" in h:
        raise DomainError("Enter only the domain name, without a user name or email address. " + _EXAMPLE)
    if _is_ip(h.strip("[]")) or _is_ip(re.sub(r":\d*$", "", h).strip("[]")):
        raise DomainError("That's an IP address. Enter a domain name instead, for example investors.yourcompany.com: "
                          "the DNS records point that name to us.")
    h = re.sub(r":\d*$", "", h).rstrip(".")
    if not h:
        raise DomainError(_EXAMPLE)
    if ".." in h or h.startswith("."):
        raise DomainError("That domain name has an empty part (two dots in a row, or a dot at the start). " + _EXAMPLE)
    try:
        h = idna.encode(h, uts46=True).decode("ascii")
    except idna.IDNAError as e:
        if len(h) > 253:
            raise DomainError("That domain name is too long: at most 253 characters.") from e
        if any(len(label) > 63 for label in h.split(".")):
            raise DomainError("Each part of a domain name between dots can be at most 63 characters.") from e
        raise DomainError("That isn't a valid domain name: use only letters, digits and hyphens (-), "
                          "with dots between the parts, and no hyphen at the start or end of a part.") from e
    if len(h) > 253:
        raise DomainError("That domain name is too long: at most 253 characters.")
    labels = h.split(".")
    if any(not _LDH.match(label) or label.startswith("-") or label.endswith("-") or len(label) > 63
           for label in labels):
        raise DomainError("That isn't a valid domain name: use only letters, digits and hyphens (-), "
                          "with dots between the parts, and no hyphen at the start or end of a part.")
    for own in _platform_hosts():
        if h == own or h.endswith("." + own):
            raise DomainError("That's the platform's own address. Use a subdomain of your own company's domain, "
                              "for example investors.yourcompany.com.")
    ext = _EXTRACT(h)
    if not ext.suffix or not ext.domain:
        raise DomainError(f"{h} doesn't end in a domain ending that can be registered (such as .com or .co.uk). "
                          + _EXAMPLE)
    if not ext.subdomain:
        raise DomainError(
            f"{h} is a root (apex) domain. Use a subdomain such as investors.{h}. A root domain can't point to "
            "our platform with a CNAME record, and would take over your main website.")
    return h


def new_token() -> str:
    return secrets.token_hex(16)


def txt_name(hostname: str) -> str:
    return f"_{get_settings().verify_prefix}.{hostname}"


def txt_value(token: str) -> str:
    return f"{get_settings().verify_prefix}-verify={token}"


def records(hostname: str, token: str) -> list[dict]:
    cfg = get_settings()
    relative = _EXTRACT(hostname).subdomain
    return [
        {"type": "CNAME", "name": hostname, "host_label": relative,
         "value": cfg.platform_target_hostname, "ttl": 3600},
        {"type": "TXT", "name": txt_name(hostname), "host_label": txt_name(relative),
         "value": txt_value(token), "ttl": 3600},
    ]


PROVIDER_NOTES = {
    "cloudflare": [
        "Open your domain in the Cloudflare dashboard → DNS → Records → Add record.",
        "Add the CNAME record. Set Proxy status to “DNS only” (grey cloud). If it is proxied (orange cloud), we can't issue your certificate and the site won't load.",
        "Add the TXT record with the name and value shown.",
    ],
    "godaddy": [
        "In GoDaddy, go to My Products → your domain → DNS → Add New Record.",
        "Add the CNAME: in “Name” enter only the host part (for example “investors”), and in “Value” the target shown.",
        "Add the TXT record: in “Name” enter the host part shown (GoDaddy adds your domain automatically).",
    ],
    "route53": [
        "In AWS Route 53, open Hosted zones → your domain → Create record.",
        "Create a CNAME record for the subdomain with the value shown (simple routing).",
        "Create a TXT record for the verification name. Route 53 needs the value wrapped in double quotes.",
    ],
    "squarespace": [
        "Google Domains moved to Squarespace. In Squarespace, open Domains → your domain → DNS → DNS Settings → Add record.",
        "Add the CNAME with host set to the subdomain part (for example “investors”) and data set to the target shown.",
        "Add the TXT record with the host part and value shown.",
    ],
    "other": [
        "Sign in to wherever your domain's DNS is managed (often your registrar or IT team).",
        "Add both records exactly as shown. Some providers want only the host part in the name field.",
        "Changes usually appear within minutes but can take up to 48 hours.",
    ],
}


def it_email(company: str, hostname: str, token: str) -> str:
    rs = records(hostname, token)
    lines = [f"Subject: DNS records needed for {hostname}", "",
             "Hello,", "",
             f"We're publishing our investor reports at {hostname}. Please add these two DNS records:", ""]
    for r in rs:
        lines.append(f"  Type: {r['type']}   Name: {r['name']}   Value: {r['value']}   TTL: {r['ttl']}")
    lines += ["",
              "Notes:",
              "- The CNAME must not be proxied (on Cloudflare set it to “DNS only”).",
              f"- If the domain has CAA records, they must allow certificates from one of: {get_settings().acme_ca_domains}.",
              "- Please don't add other records (A, AAAA, MX) for this same subdomain; a CNAME can't coexist with them.",
              "",
              "Thank you,", company]
    return "\n".join(lines)


# ------------------------------------------------------------------ checking


@dataclass
class DnsView:
    cname: str | None                   # target of the CNAME at hostname (None = no CNAME)
    cname_error: str | None             # 'nxdomain' | 'no_answer' | 'timeout' | None
    txt: list[str]
    caa: list[tuple[str, str]]          # (tag, value) of the closest CAA set, walking up the tree
    unavailable_record: str | None = None  # TXT or CAA could not be checked this time


Resolver = Callable[[str], DnsView]


def _q(name: str, rtype: str):
    r = dns.resolver.Resolver()
    r.lifetime = 5
    return r.resolve(name, rtype, raise_on_no_answer=False)


def live_resolver(hostname: str) -> DnsView:
    cname = cname_err = None
    try:
        ans = _q(hostname, "CNAME")
        if ans.rrset:
            cname = str(ans.rrset[0].target).rstrip(".").lower()
        else:
            cname_err = "no_answer"
    except dns.resolver.NXDOMAIN:
        cname_err = "nxdomain"
    except (dns.exception.Timeout, dns.resolver.NoNameservers):
        cname_err = "timeout"
    txt: list[str] = []
    try:
        ans = _q(txt_name(hostname), "TXT")
        for rr in ans.rrset or []:
            txt.append(b"".join(rr.strings).decode(errors="replace"))
    except dns.resolver.NXDOMAIN:
        pass
    except (dns.exception.Timeout, dns.resolver.NoNameservers):
        return DnsView(cname, cname_err, txt, [], unavailable_record="TXT")
    caa: list[tuple[str, str]] = []
    labels = hostname.split(".")
    for i in range(len(labels) - 1):
        name = ".".join(labels[i:])
        try:
            ans = _q(name, "CAA")
            if ans.rrset:
                caa = [(rr.tag.decode(), rr.value.decode()) for rr in ans.rrset]
                break
        except dns.resolver.NXDOMAIN:
            continue
        except (dns.exception.Timeout, dns.resolver.NoNameservers):
            return DnsView(cname, cname_err, txt, caa, unavailable_record="CAA")
    return DnsView(cname, cname_err, txt, caa)


@dataclass
class CheckResult:
    status: str                  # next status
    failure_code: str | None = None
    failure_reason: str | None = None
    cert_expires_at: datetime | None = None
    warn_from: datetime | None = None    # cert_expiring: when this certificate's renewal became overdue


FAILURES = {
    "cname_missing": "The CNAME record for {h} wasn't found. Add it (it can take a few minutes to appear).",
    "cname_elsewhere": "{h} points to {target}, not to {expected}. Change the CNAME value.",
    "cname_proxied": "{h} seems to be proxied through a CDN (for example Cloudflare's orange cloud). Set it to “DNS only”.",
    "txt_missing": "The verification TXT record ({name}) wasn't found yet.",
    "txt_mismatch": "The TXT record at {name} has a different value. It must be exactly: {value}",
    "caa_blocks": "Your domain's CAA records don't allow our certificate issuer ({cas}). Add a CAA record allowing one of them.",
    "dns_timeout": "We couldn't reach your domain's DNS servers. We'll keep trying.",
    "cert_failed": "The SSL certificate couldn't be issued or has stopped working: {detail}",
    "cert_expiring": "The SSL certificate expires soon and hasn't renewed.",
    "edge_unreachable": "We couldn't check the SSL certificate just now. The site stays up and we'll check again.",
}


def _fail(code: str, **kw) -> CheckResult:
    return CheckResult("failed", code, FAILURES[code].format(**kw))


# (valid, expires, error) or (valid, expires, error, issued): issued is the certificate's start.
# valid is None when the edge didn't answer, which says nothing about the certificate.
TlsProbe = Callable[[str], tuple]
# An edge renews a certificate when a third of its lifetime is left; a certificate with less than
# half of that left has missed its renewal. Long-lived certificates are flagged a week ahead.
RENEWAL_MISSED = 1 / 6
EXPIRY_NOTICE = timedelta(days=7)


def live_tls_probe(hostname: str) -> tuple[bool | None, datetime | None, str | None, datetime | None]:
    """Connect to the edge with SNI=hostname and validate the certificate."""
    cfg = get_settings()
    addr = cfg.edge_probe_address or f"{cfg.platform_target_hostname}:443"
    host, _, port = addr.rpartition(":")
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, int(port or 443)), timeout=8) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as tls:
                cert = tls.getpeercert()
        expires = datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), tz=timezone.utc)
        issued = datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notBefore"]), tz=timezone.utc)
        return True, expires, None, issued
    except (ssl.SSLError, ssl.CertificateError) as e:
        return False, None, str(e)[:200], None
    except OSError as e:            # no answer from the edge (timeout, refused): the certificate is unknown
        return None, None, str(e)[:200], None


def renewal_notice(expires: datetime, issued: datetime | None) -> timedelta:
    """How long before expiry a certificate that hasn't been renewed is flagged. Measured against
    its own lifetime, so a short-lived certificate (hours or days) isn't flagged the moment it is issued."""
    notice = EXPIRY_NOTICE
    if issued is not None and expires > issued:
        notice = min(notice, (expires - issued) * RENEWAL_MISSED)
    return notice


def renewal_missed(expires: datetime, issued: datetime | None, now: datetime) -> bool:
    """True when the certificate should already have been renewed."""
    return expires - now < renewal_notice(expires, issued)


def evaluate(hostname: str, token: str, current_status: str, view: DnsView,
             tls: TlsProbe | None = None, *, now: datetime | None = None) -> CheckResult:
    """Pure state transition from DNS (+ TLS) observations."""
    cfg = get_settings()
    now = now or datetime.now(timezone.utc)
    expected = cfg.platform_target_hostname.lower().rstrip(".")
    retry_dns = CheckResult(current_status, "dns_timeout", FAILURES["dns_timeout"])
    if view.cname_error == "timeout":
        return retry_dns
    if view.cname is None:
        return _fail("cname_missing", h=hostname)
    if view.cname != expected:
        if any(k in view.cname for k in ("cloudflare", "cdn", "akamai", "fastly")):
            return _fail("cname_proxied", h=hostname)
        return _fail("cname_elsewhere", h=hostname, target=view.cname, expected=expected)
    if view.unavailable_record == "TXT":
        return retry_dns
    want = txt_value(token)
    if not view.txt:
        return _fail("txt_missing", name=txt_name(hostname))
    if want not in [t.strip().strip('"') for t in view.txt]:
        return _fail("txt_mismatch", name=txt_name(hostname), value=want)
    if view.unavailable_record == "CAA":
        return retry_dns
    cas = [c.strip().lower() for c in cfg.acme_ca_domains.split(",") if c.strip()]
    # We request a certificate for this single hostname. issuewild describes wildcard certificates.
    issue = [v.split(";")[0].strip().lower() for tag, v in view.caa if tag.lower() == "issue"]
    if view.caa and issue and not any(ca in issue for ca in cas):
        return _fail("caa_blocks", cas=", ".join(cas))

    # DNS verified. Certificate step.
    if cfg.tls_mode == "off":
        return CheckResult("live")                       # development only
    probe = tls or live_tls_probe
    ok, expires, err, *rest = probe(hostname)
    if ok:
        # The certificate is still valid, so the site stays up (and the edge stays allowed to
        # renew it); a renewal that hasn't happened is a warning until the certificate fails.
        issued = rest[0] if rest else None
        if expires and renewal_missed(expires, issued, now):
            return CheckResult("live", "cert_expiring", FAILURES["cert_expiring"], cert_expires_at=expires,
                               warn_from=expires - renewal_notice(expires, issued))
        return CheckResult("live", cert_expires_at=expires)
    if ok is None and current_status == "live":
        # The edge didn't answer this probe: a live site keeps serving until a probe shows a bad certificate.
        return CheckResult("live", "edge_unreachable", FAILURES["edge_unreachable"])
    if current_status in ("pending", "failed", "verified"):
        return CheckResult("ssl_issuing")                 # first probe triggers on-demand issuance
    if current_status == "ssl_issuing":
        return CheckResult("ssl_issuing")                 # keep waiting; alert after a grace period (caller)
    return _fail("cert_failed", detail=err or "unknown error")


def check_interval(status: str, since: datetime | None, now: datetime) -> timedelta:
    """How often the scheduler re-checks a domain in each state."""
    if status in ("pending", "verified", "ssl_issuing", "failed"):
        young = since is None or now - since < timedelta(hours=1)
        return timedelta(minutes=1 if young else 10)
    return timedelta(minutes=30)                          # live: monitor for removal / cert problems
