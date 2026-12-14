"""Sign-in, sessions and one-time links for members (ADR-006 ①③ · REQ-080 · REQ-081).

An account is a `member` Person (ARCHITECTURE §7). People live in company data, so `Accounts` asks a
`Members` lookup for them (the wiring passes the service's); the passwords, sessions and links live
in the auth tables (`AuthStore`). A member who is not active — deactivated or retracted — cannot
sign in, keep a session or use a link.

Sign-in cost limits (2026-12-12 internal security audit C9): an email past `MAX_EMAIL_LENGTH` is a
wrong sign-in before it becomes a rate-limit key or costs a password check, and at most
`MAX_PARALLEL_PASSWORD_CHECKS` scrypt checks (64 MiB each) run at once — the rest wait their turn.
"""

import asyncio
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from atrium.core.auth.passwords import DECOY_HASH, hash_password, password_problem, verify_password
from atrium.core.auth.ratelimit import AttemptLimiter
from atrium.core.auth.store import INVITE_TTL, AuthStore, Purpose, stamp


@dataclass(frozen=True, slots=True)
class Member:
    id: str  # P-<n>
    name: str
    email: str | None
    role: str  # admin | member
    active: bool  # False when deactivated or retracted
    locale: str | None = None


class Members(Protocol):
    """Looks up member Persons (`kind = 'member'`) — contacts are never returned."""

    def by_email(self, email: str) -> Member | None: ...

    def by_id(self, person_id: str) -> Member | None: ...


class SignInOutcome(StrEnum):
    OK = "ok"
    WRONG = "wrong"  # unknown email, wrong password, inactive member, no password yet — one answer
    LIMITED = "limited"  # too many failed attempts (ADR-006 ①)


@dataclass(frozen=True, slots=True)
class SignIn:
    outcome: SignInOutcome
    member: Member | None = None
    token: str | None = None  # the session cookie value, only on OK


@dataclass(frozen=True, slots=True)
class OpenLink:
    member: Member
    purpose: Purpose


@dataclass(frozen=True, slots=True)
class IssuedLink:
    token: str  # shown once, in the link; only its hash is stored
    purpose: Purpose
    expires_at: str


class PasswordError(ValueError):
    """The new password is not acceptable — `code` is a `password.<code>` message key suffix."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


MAX_EMAIL_LENGTH = 254  # RFC 5321's longest address path, less the angle brackets
MAX_PARALLEL_PASSWORD_CHECKS = 2  # scrypt checks at once, across all sign-ins

_password_checks = threading.BoundedSemaphore(MAX_PARALLEL_PASSWORD_CHECKS)


def _checked_password(password: str, stored: str) -> bool:
    """`verify_password`, waiting for one of the `MAX_PARALLEL_PASSWORD_CHECKS` slots."""
    with _password_checks:
        return verify_password(password, stored)


def normalize_email(email: str) -> str:
    return email.strip().lower()


class Accounts:
    def __init__(
        self,
        store: AuthStore,
        members: Members,
        clock: Callable[[], datetime],
        limiter: AttemptLimiter | None = None,
    ) -> None:
        self.store = store
        self.members = members
        self._clock = clock
        self.limiter = limiter or AttemptLimiter(clock)

    def _active(self, person_id: str) -> Member | None:
        member = self.members.by_id(person_id)
        return member if member is not None and member.active else None

    # -- sign in / out ----------------------------------------------------------------------------

    def _lookup(self, email: str) -> tuple[Member | None, str]:
        """The member behind an email and the hash to check — the decoy when there is none, so a
        wrong email costs the same work as a wrong password."""
        member = self.members.by_email(email) if email else None
        stored = self.store.password_hash(member.id) if member else None
        return (member if stored is not None else None), stored or DECOY_HASH

    def _finish(self, keys: list[str], member: Member | None, matches: bool) -> SignIn:
        if member is None or not matches or not member.active:
            self.limiter.fail(keys)
            return SignIn(SignInOutcome.WRONG)
        token = self.store.create_session(member.id, self._clock())
        return SignIn(SignInOutcome.OK, member, token)

    def sign_in(
        self, email: str, password: str, ip: str | None, known_device: bool = False
    ) -> SignIn:
        """`known_device`: the browser has signed in to this email before — the account lock does
        not hold it (atrium/core/auth/ratelimit.py · issue #199)."""
        email = normalize_email(email)
        if len(email) > MAX_EMAIL_LENGTH:
            return SignIn(SignInOutcome.WRONG)
        keys = self.limiter.keys(email, ip)
        if self.limiter.blocked(keys, known_device):
            return SignIn(SignInOutcome.LIMITED)
        member, stored = self._lookup(email)
        return self._finish(keys, member, _checked_password(password, stored))

    async def sign_in_async(
        self, email: str, password: str, ip: str | None, known_device: bool = False
    ) -> SignIn:
        """`sign_in` for the console: scrypt runs in a worker thread so the event loop keeps
        serving other requests (issue #32). The database is touched only on the loop's thread."""
        email = normalize_email(email)
        if len(email) > MAX_EMAIL_LENGTH:
            return SignIn(SignInOutcome.WRONG)
        keys = self.limiter.keys(email, ip)
        if self.limiter.blocked(keys, known_device):
            return SignIn(SignInOutcome.LIMITED)
        member, stored = self._lookup(email)
        matches = await asyncio.to_thread(_checked_password, password, stored)
        return self._finish(keys, member, matches)

    def session_member(self, token: str) -> Member | None:
        """The active member a session cookie belongs to, or None."""
        person_id = self.store.session_person(token, self._clock())
        return None if person_id is None else self._active(person_id)

    def sign_out(self, token: str) -> None:
        self.store.revoke_session(token, self._clock())

    # -- passwords --------------------------------------------------------------------------------

    def has_password(self, person_id: str) -> bool:
        return self.store.password_hash(person_id) is not None

    def change_password(self, person_id: str, current: str, new: str) -> None:
        """Replace a password after checking the current one; every session ends (ADR-006 ③)."""
        stored = self.store.password_hash(person_id)
        if stored is None or not verify_password(current, stored):
            raise PasswordError("wrong_current")
        _require_acceptable(new)
        self.store.set_password(person_id, hash_password(new), self._clock())

    # -- one-time links ---------------------------------------------------------------------------

    def issue_link(self, person_id: str, by: str) -> IssuedLink:
        """A 72-hour link for an active member: `invite` without a password, `reset` with one."""
        if self._active(person_id) is None:
            raise ValueError(f"{person_id} is not an active team member")
        purpose = Purpose.RESET if self.has_password(person_id) else Purpose.INVITE
        now = self._clock()
        token = self.store.create_invite(person_id, purpose, by, now)
        return IssuedLink(token, purpose, stamp(now + INVITE_TTL))

    def open_link(self, token: str) -> OpenLink | None:
        """What a link is for, if it is still usable: unused, not replaced, not expired."""
        row = self.store.invite(token)
        if row is None or row.used_at is not None or row.revoked_at is not None:
            return None
        if row.expires_at <= stamp(self._clock()):
            return None
        member = self._active(row.person_id)
        return None if member is None else OpenLink(member, row.purpose)

    def redeem_link(self, token: str, password: str) -> Member | None:
        """Set the password through a link, once. None when the link is no longer usable."""
        if self.open_link(token) is None:
            return None
        _require_acceptable(password)
        person_id = self.store.redeem_invite(token, hash_password(password), self._clock())
        return None if person_id is None else self._active(person_id)


def _require_acceptable(password: str) -> None:
    problem = password_problem(password)
    if problem is not None:
        raise PasswordError(problem)
