"""CSRF tokens and security headers (ADR-007 ② · ARCHITECTURE §7). stdlib only.

Before sign-in, CSRF is a double-submit token: the console sets a random cookie, and every
state-changing form sends the same value in `csrf_token` (or the `X-CSRF-Token` header). Once
signed in, the token is bound to the session (ADR-006 ③): an HMAC of the session cookie under the
data folder's session key, so it changes with every session and cannot be set by another site.

The session cookie is `HttpOnly` · `SameSite=Lax` · `Secure` when served over https (REQ-009).

A browser that has signed in carries a device mark (`atrium_device`): the member's id and an HMAC of
it under the same key. The sign-in limit lets a marked browser past the account lock of that
member's email, so someone guessing the password cannot shut the owner out (issue 199).
"""

import hashlib
import hmac
import re
import secrets
from collections.abc import Mapping

CSRF_COOKIE = "atrium_csrf"
CSRF_FIELD = "csrf_token"
CSRF_HEADER = "x-csrf-token"
CSRF_TOKEN_BYTES = 32
SESSION_COOKIE = "atrium_session"
DEVICE_COOKIE = "atrium_device"
_DEVICE_CONTEXT = "device|"  # keeps the mark's HMAC apart from the CSRF token's (a session token)
_DEVICE_SEPARATOR = "."

FORM_ACTION_SELF = "'self'"
# One origin for a CSP source list: scheme, a host of letters, digits, dots and hyphens (or the
# IPv6 loopback), an optional port. No space, semicolon, comma, quote or line break can pass.
_ORIGIN = re.compile(r"https?://(?:[a-z0-9-]+(?:\.[a-z0-9-]+)*|\[::1\])(?::[0-9]{1,5})?")


SCRIPT_SELF = "'self'"
NONE = "'none'"


def _policy(form_action: str, script_src: str = SCRIPT_SELF) -> str:
    """Inline scripts and styles are not allowed; no outside origin is ever contacted
    (ADR-007 ②) — a form may only end at the console itself, unless `form_action` says more.
    No page may be framed."""
    return "; ".join(
        (
            "default-src 'self'",
            f"script-src {script_src}",
            "style-src 'self'",
            "img-src 'self' data:",
            "font-src 'self'",
            "connect-src 'self'",
            "object-src 'none'",
            "base-uri 'none'",
            f"form-action {form_action}",
            f"frame-ancestors {NONE}",
        )
    )


CONTENT_SECURITY_POLICY = _policy(FORM_ACTION_SELF)
# `/docs/derived/` only (issue 198): the dashboard's files come from the repository, so they are
# sent inert — no script may run, no form may be sent, and the `sandbox` keeps them from scripting,
# forms, popups and plugins. `allow-same-origin` is kept on purpose: without it the page gets an
# opaque origin and the browser drops the session cookie (SameSite) from its stylesheet requests.
# A sandbox without `allow-scripts` cannot use the origin it keeps.
DOCS_SANDBOX = "sandbox allow-same-origin"
DOCS_INERT_POLICY = f"{_policy(NONE, script_src=NONE)}; {DOCS_SANDBOX}"
DOCS_INERT_HEADERS: Mapping[str, str] = {"Content-Security-Policy": DOCS_INERT_POLICY}
SECURITY_HEADERS: Mapping[str, str] = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
}
HSTS = "max-age=31536000"  # only when the console is served over https


def new_csrf_token() -> str:
    return secrets.token_urlsafe(CSRF_TOKEN_BYTES)


def csrf_matches(cookie: str | None, sent: str | None) -> bool:
    """Both present and equal (constant-time)."""
    if not cookie or not sent:
        return False
    return hmac.compare_digest(cookie.encode(), sent.encode())


def session_csrf(key: bytes, session_token: str) -> str:
    """The CSRF token of one session — HMAC-SHA256 of its cookie under the session key."""
    return hmac.new(key, session_token.encode("utf-8"), hashlib.sha256).hexdigest()


class DeviceMarks:
    """Signs and reads the device mark: `<person id>.<HMAC-SHA256(key, "device|<person id>")>`."""

    def __init__(self, key: bytes) -> None:
        self._key = key

    def mark(self, person_id: str) -> str:
        message = (_DEVICE_CONTEXT + person_id).encode("utf-8")
        digest = hmac.new(self._key, message, hashlib.sha256).hexdigest()
        return person_id + _DEVICE_SEPARATOR + digest

    def member(self, value: str | None) -> str | None:
        """The member id a mark was made for, or None when it is missing or not ours."""
        if not value:
            return None
        person_id, _, digest = value.rpartition(_DEVICE_SEPARATOR)
        if not person_id or not digest:
            return None
        return person_id if hmac.compare_digest(self.mark(person_id), value) else None


def consent_policy(redirect_origin: str) -> str:
    """The consent screen's policy (SCR-092 · issue #37). Its answer is a 303 to the client's
    redirect URI, and browsers check `form-action` on the redirects after a submit, so the screen
    also allows that one origin. Anything that is not a plain origin keeps `'self'` only."""
    if not _ORIGIN.fullmatch(redirect_origin):
        return CONTENT_SECURITY_POLICY
    return _policy(f"{FORM_ACTION_SELF} {redirect_origin}")


def security_headers(https: bool) -> dict[str, str]:
    headers = dict(SECURITY_HEADERS)
    if https:
        headers["Strict-Transport-Security"] = HSTS
    return headers
