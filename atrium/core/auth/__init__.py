"""Sign-in for people (ADR-006 ①③): passwords, server-side sessions, one-time links, attempt limits.

stdlib only. Credentials are stored as hashes (REQ-009). `Accounts` is the entry point; the
console and the CLI reach the auth tables only through it.
"""

from atrium.core.auth.accounts import (
    Accounts,
    IssuedLink,
    Member,
    Members,
    OpenLink,
    PasswordError,
    SignIn,
    SignInOutcome,
)
from atrium.core.auth.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from atrium.core.auth.store import INVITE_TTL, SESSION_IDLE, SESSION_LIFETIME, Purpose

__all__ = [
    "INVITE_TTL",
    "MAX_PASSWORD_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "SESSION_IDLE",
    "SESSION_LIFETIME",
    "Accounts",
    "IssuedLink",
    "Member",
    "Members",
    "OpenLink",
    "PasswordError",
    "Purpose",
    "SignIn",
    "SignInOutcome",
]
