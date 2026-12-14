"""SQL on the auth tables (`credentials` · `sessions` · `invites` — migration 0003).

Nothing here is deleted: revoking fills `revoked_at`, and `atrium/core/store/housekeeping.py`
removes the expired rows (REQ-004). Every method that changes more than one row runs in one
transaction.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from atrium.core.auth.tokens import new_token, token_hash

SESSION_IDLE = timedelta(days=14)  # ADR-006 ③
# A session ends this long after sign-in however much it is used — `[auth] session_max_days`
# (issue #199). The table was born 2026-11-18, so no session alive at the change is this old yet.
SESSION_LIFETIME = timedelta(days=30)
SESSION_TOUCH = timedelta(minutes=5)  # how stale `last_seen_at` may get before a request updates it
INVITE_TTL = timedelta(hours=72)  # ADR-006 ①


class Purpose(StrEnum):
    INVITE = "invite"  # the first password
    RESET = "reset"  # a new password for a member who has one


def stamp(moment: datetime) -> str:
    """UTC ISO-8601 with `Z`, the form every Atrium table uses — sorts as text."""
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


@dataclass(frozen=True, slots=True)
class InviteRow:
    person_id: str
    purpose: Purpose
    expires_at: str
    used_at: str | None
    revoked_at: str | None


class AuthStore:
    def __init__(
        self, conn: sqlite3.Connection, session_lifetime: timedelta = SESSION_LIFETIME
    ) -> None:
        self.conn = conn
        self.session_lifetime = session_lifetime

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    # -- passwords --------------------------------------------------------------------------------

    def password_hash(self, person_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT password_hash FROM credentials WHERE person_id = ?", (person_id,)
        ).fetchone()
        return None if row is None else str(row[0])

    def _set_password(self, person_id: str, hashed: str, now: datetime) -> None:
        """Store a new password and end every session and open link of that member (ADR-006 ③)."""
        self.conn.execute(
            "INSERT INTO credentials (person_id, password_hash, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT (person_id) DO UPDATE SET password_hash = excluded.password_hash, "
            "updated_at = excluded.updated_at",
            (person_id, hashed, stamp(now)),
        )
        self._revoke_sessions(person_id, now)
        self._revoke_invites(person_id, now)

    def set_password(self, person_id: str, hashed: str, now: datetime) -> None:
        with self._transaction():
            self._set_password(person_id, hashed, now)

    # -- sessions ---------------------------------------------------------------------------------

    def create_session(self, person_id: str, now: datetime) -> str:
        token = new_token()
        self.conn.execute(
            "INSERT INTO sessions (token_hash, person_id, created_at, last_seen_at) "
            "VALUES (?, ?, ?, ?)",
            (token_hash(token), person_id, stamp(now), stamp(now)),
        )
        return token

    def session_person(self, token: str, now: datetime) -> str | None:
        """The member a live session belongs to; marks it seen. None if unknown, revoked, idle or
        older than the session lifetime."""
        hashed = token_hash(token)
        row = self.conn.execute(
            "SELECT person_id, last_seen_at, created_at FROM sessions "
            "WHERE token_hash = ? AND revoked_at IS NULL",
            (hashed,),
        ).fetchone()
        if row is None or str(row[1]) <= stamp(now - SESSION_IDLE):
            return None
        if str(row[2]) <= stamp(now - self.session_lifetime):
            return None
        if str(row[1]) <= stamp(now - SESSION_TOUCH):
            self.conn.execute(
                "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (stamp(now), hashed)
            )
        return str(row[0])

    def revoke_session(self, token: str, now: datetime) -> None:
        self.conn.execute(
            "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (stamp(now), token_hash(token)),
        )

    def _revoke_sessions(self, person_id: str, now: datetime) -> None:
        self.conn.execute(
            "UPDATE sessions SET revoked_at = ? WHERE person_id = ? AND revoked_at IS NULL",
            (stamp(now), person_id),
        )

    def revoke_sessions(self, person_id: str, now: datetime) -> None:
        """End every session of a member (deactivation revokes them in its own write —
        `atrium/core/store/member_access.py`)."""
        self._revoke_sessions(person_id, now)

    # -- one-time links ---------------------------------------------------------------------------

    def _revoke_invites(self, person_id: str, now: datetime) -> None:
        self.conn.execute(
            "UPDATE invites SET revoked_at = ? "
            "WHERE person_id = ? AND used_at IS NULL AND revoked_at IS NULL",
            (stamp(now), person_id),
        )

    def create_invite(self, person_id: str, purpose: Purpose, by: str, now: datetime) -> str:
        """A new link for `person_id`; any earlier open link of theirs stops working."""
        token = new_token()
        with self._transaction():
            self._revoke_invites(person_id, now)
            self.conn.execute(
                "INSERT INTO invites (token_hash, person_id, purpose, created_at, created_by, "
                "expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    token_hash(token),
                    person_id,
                    purpose.value,
                    stamp(now),
                    by,
                    stamp(now + INVITE_TTL),
                ),
            )
        return token

    def invite(self, token: str) -> InviteRow | None:
        row = self.conn.execute(
            "SELECT person_id, purpose, expires_at, used_at, revoked_at FROM invites "
            "WHERE token_hash = ?",
            (token_hash(token),),
        ).fetchone()
        if row is None:
            return None
        return InviteRow(str(row[0]), Purpose(row[1]), str(row[2]), row[3], row[4])

    def redeem_invite(self, token: str, hashed_password: str, now: datetime) -> str | None:
        """Use a live link once: set the password, end sessions and links. Returns the member id.
        A reset link also revokes the member's personal tokens and OAuth connections: a reset is
        for a lost or exposed password, and whoever had it may have made them (ADR-006 Amendment
        2026-12-13).

        The `UPDATE … WHERE used_at IS NULL` is the single use: of two requests racing with the same
        link, only one changes a row.
        """
        with self._transaction():
            row = self.conn.execute(
                "UPDATE invites SET used_at = ? WHERE token_hash = ? AND used_at IS NULL "
                "AND revoked_at IS NULL AND expires_at > ? RETURNING person_id, purpose",
                (stamp(now), token_hash(token), stamp(now)),
            ).fetchone()
            if row is None:
                return None
            person_id = str(row[0])
            self._set_password(person_id, hashed_password, now)
            if Purpose(row[1]) is Purpose.RESET:
                self._revoke_connections(person_id, now)
        return person_id

    def _revoke_connections(self, person_id: str, now: datetime) -> None:
        """Revoke every personal token and OAuth connection of a member, and spend their unused
        OAuth codes (`atrium/core/store/member_access.py` does the same with sessions and links)."""
        for statement in (
            "UPDATE personal_tokens SET revoked_at = ? WHERE person_id = ? AND revoked_at IS NULL",
            "UPDATE oauth_grants SET revoked_at = ? WHERE person_id = ? AND revoked_at IS NULL",
            "UPDATE oauth_codes SET used_at = ? WHERE person_id = ? AND used_at IS NULL",
        ):
            self.conn.execute(statement, (stamp(now), person_id))
