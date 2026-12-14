"""Personal access tokens — how MCP clients such as Claude Code sign in (ADR-006 ④ · REQ-082).

A member issues a token with a name, a scope (`read` | `write`) and an expiry — 90 days unless they
choose another, at most ten years. A new token always expires (issue #199); tokens issued before
that without one keep working until revoked. The token is shown once; `personal_tokens` keeps its
SHA-256 and when it was last used (REQ-009). A request's `Authorization: Bearer` token is valid
while it is not revoked, not expired and its member is active — deactivating a member stops their
tokens at once (ADR-006 ⑥). The token's scope only narrows what the member's role allows
(REQ-007); the write function enforces it. Each token is one connection (`pat-<n>`) with its own
sensitive read switch, off until an admin turns it on (atrium/core/auth/sensitive_read.py ·
ADR-021).

A `feed` token (ADR-023) carries its feed's filters on its row (`FeedFilter` — 0020): chosen when it
is issued, never changed by the feed's address. It has no sensitive read switch: the feed always
leaves sensitive tasks out, so the switch cannot be turned on for it.
"""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from atrium.core.auth.accounts import Members
from atrium.core.auth.sensitive_read import (
    PAT_KEY,
    SensitiveRead,
    columns_for,
    hour_end,
    stored_value,
)
from atrium.core.auth.store import stamp
from atrium.core.auth.tokens import new_token, token_hash
from atrium.core.contracts.records import FeedAgentMail, FeedAssignee, FeedFilter, TokenScope

TOKEN_PREFIX = "atr_pat_"  # makes a leaked token recognisable to secret scanners
NAME_MAX_LENGTH = 80
DEFAULT_EXPIRY = timedelta(days=90)  # issue #199 — the CLI's default since I-08
MAX_EXPIRY = timedelta(days=3650)
LAST_USED_TOUCH = timedelta(minutes=5)  # how stale `last_used_at` may get before a call updates it
_COLUMNS = (
    "id, person_id, name, scope, created_at, expires_at, last_used_at, revoked_at, "
    "sensitive_read, sensitive_read_until, feed_assignee, feed_priority, feed_agent_mail, "
    "mask_titles"
)
PRIORITY_SEPARATOR = ","  # `feed_priority` holds the chosen priorities as `p1,p2`


class TokenError(ValueError):
    """The token cannot be issued as asked — the message says why."""


@dataclass(frozen=True, slots=True)
class PersonalToken:
    """A stored token, without the secret."""

    id: int
    person_id: str
    name: str
    scope: TokenScope
    created_at: str
    expires_at: str | None
    last_used_at: str | None
    revoked_at: str | None
    sensitive_read: SensitiveRead = SensitiveRead.OFF  # as it stood when the row was read
    sensitive_read_until: str | None = None  # the end of an hour that is on
    feed: FeedFilter | None = None  # a `feed` token's filters (ADR-023); None for other scopes

    @property
    def key(self) -> str:
        """The connection key (`pat-<n>`) — ADR-021."""
        return PAT_KEY.format(id=self.id)


@dataclass(frozen=True, slots=True)
class IssuedToken:
    token: str  # shown once; only its hash is stored
    record: PersonalToken


def _feed(row: tuple[object, ...]) -> FeedFilter | None:
    """The stored filters of a `feed` token's row (the last four columns), None for other scopes."""
    assignee, priority, agent_mail, masked = row
    if assignee is None:
        return None
    priorities = tuple(p for p in str(priority or "").split(PRIORITY_SEPARATOR) if p)
    return FeedFilter(
        FeedAssignee(str(assignee)),
        priorities,
        FeedAgentMail(str(agent_mail or FeedAgentMail.EXCLUDE.value)),
        bool(masked),
    )


_BASE_INSERT = "token_hash, person_id, name, scope, created_at, expires_at"
_FEED_INSERT = ", feed_assignee, feed_priority, feed_agent_mail, mask_titles"


def _feed_columns(scope: TokenScope, feed: FeedFilter | None) -> tuple[object, ...]:
    """What a new token's row stores in the feed columns — only a `feed` token writes them (the
    others keep the columns' defaults)."""
    if scope is not TokenScope.FEED:
        if feed is not None:
            raise TokenError("only a feed token has feed filters")
        return ()
    chosen = feed or FeedFilter()
    priority = PRIORITY_SEPARATOR.join(chosen.priorities) or None
    return (chosen.assignee.value, priority, chosen.agent_mail.value, int(chosen.mask_titles))


def _record(row: tuple[object, ...], now: datetime) -> PersonalToken:
    token_id, person_id, name, scope, created, expires, used, revoked, flag, until = row[:10]
    return PersonalToken(
        int(str(token_id)),
        str(person_id),
        str(name),
        TokenScope(str(scope)),
        str(created),
        None if expires is None else str(expires),
        None if used is None else str(used),
        None if revoked is None else str(revoked),
        stored_value(flag, until, now),
        hour_end(flag, until, now),
        _feed(row[10:]),
    )


class PersonalTokens:
    def __init__(
        self, conn: sqlite3.Connection, members: Members, clock: Callable[[], datetime]
    ) -> None:
        self.conn = conn
        self.members = members
        self._clock = clock

    def create(
        self,
        person_id: str,
        name: str,
        scope: TokenScope,
        expires_in: timedelta = DEFAULT_EXPIRY,
        feed: FeedFilter | None = None,
    ) -> IssuedToken:
        """Issue a token for an active member, valid for `expires_in` (at most `MAX_EXPIRY`). A
        `feed` token stores `feed` — the default filters when None (ADR-023 ⑥)."""
        member = self.members.by_id(person_id)
        if member is None or not member.active:
            raise TokenError(f"{person_id} is not an active team member")
        name = name.strip()
        if not name or len(name) > NAME_MAX_LENGTH:
            raise TokenError(f"the token name needs 1 to {NAME_MAX_LENGTH} characters")
        if not timedelta(0) < expires_in <= MAX_EXPIRY:
            raise TokenError(f"the expiry must be within {MAX_EXPIRY.days} days")
        columns = _feed_columns(scope, feed)
        now = self._clock()
        expires = stamp(now + expires_in)
        token = TOKEN_PREFIX + new_token()
        values = (token_hash(token), person_id, name, scope.value, stamp(now), expires, *columns)
        names = _BASE_INSERT + (_FEED_INSERT if columns else "")
        cursor = self.conn.execute(
            f"INSERT INTO personal_tokens ({names}) VALUES ({', '.join('?' * len(values))})",
            values,
        )
        record = PersonalToken(
            int(cursor.lastrowid or 0),
            person_id,
            name,
            scope,
            stamp(now),
            expires,
            None,
            None,
            feed=_feed(columns) if columns else None,
        )
        return IssuedToken(token, record)

    def revoke(self, token_id: int) -> bool:
        """Stop a token at once. False when there is no live token with this id."""
        cursor = self.conn.execute(
            "UPDATE personal_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (stamp(self._clock()), token_id),
        )
        return cursor.rowcount == 1

    def set_sensitive_read(self, token_id: int, value: SensitiveRead) -> bool:
        """Set a live token's sensitive read switch (ADR-021). Only the console's admin screen calls
        this (#124) — never a CLI command or an MCP tool. False when there is no live token, and
        for a `feed` token, which has no switch (ADR-023 ⑤)."""
        flag, until = columns_for(value, self._clock())
        cursor = self.conn.execute(
            "UPDATE personal_tokens SET sensitive_read = ?, sensitive_read_until = ? "
            "WHERE id = ? AND revoked_at IS NULL AND scope != ?",
            (flag, until, token_id, TokenScope.FEED.value),
        )
        return cursor.rowcount == 1

    def listed(self, person_id: str | None = None) -> list[PersonalToken]:
        """Every stored token (newest first), or one member's."""
        where, params = ("WHERE person_id = ?", (person_id,)) if person_id else ("", ())
        rows = self.conn.execute(
            f"SELECT {_COLUMNS} FROM personal_tokens {where} ORDER BY id DESC", params
        ).fetchall()
        now = self._clock()
        return [_record(tuple(row), now) for row in rows]

    def verify(self, token: str) -> PersonalToken | None:
        """The live token a Bearer value belongs to; marks it used. None when it does not work."""
        hashed = token_hash(token)
        row = self.conn.execute(
            f"SELECT {_COLUMNS} FROM personal_tokens WHERE token_hash = ? AND revoked_at IS NULL",
            (hashed,),
        ).fetchone()
        if row is None:
            return None
        now = self._clock()
        found = _record(tuple(row), now)
        if found.expires_at is not None and found.expires_at <= stamp(now):
            return None
        member = self.members.by_id(found.person_id)
        if member is None or not member.active:
            return None
        if found.last_used_at is None or found.last_used_at <= stamp(now - LAST_USED_TOUCH):
            self.conn.execute(
                "UPDATE personal_tokens SET last_used_at = ? WHERE token_hash = ?",
                (stamp(now), hashed),
            )
        return found
