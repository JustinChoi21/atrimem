"""Connections — personal tokens and OAuth grants as one list, each with its sensitive read switch.

A connection is one personal access token (`pat-<n>`) or one OAuth grant (`oauth-<n>`) — ADR-021.
`Connections` reads both stores for Settings > Connections (SCR-061 · #124) and is the
`atrium.core.contracts.ConnectionSwitches` the service's `connection.set_sensitive_read` writes
through, so the stores stay the only code that writes the switch columns
(tests/test_sensitive_switch_policy.py). Revoked connections are left out; a token past its expiry
is listed as expired and cannot be switched, and a `feed` token (ADR-023) has no switch at all.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from atrium.core.auth.oauth import OAuthGrants
from atrium.core.auth.personal import PersonalToken, PersonalTokens
from atrium.core.auth.sensitive_read import SensitiveRead
from atrium.core.auth.store import stamp
from atrium.core.contracts.records import ConnectionSwitch, FeedFilter, TokenScope

PAT = "pat"
OAUTH = "oauth"
_KEY = re.compile(r"(pat|oauth)-([1-9][0-9]{0,17})")


@dataclass(frozen=True, slots=True)
class ConnectionRow:
    """One live connection as Settings > Connections lists it."""

    key: str
    kind: str  # `pat` · `oauth`
    name: str  # the token's name or the client's — data, not translated
    person_id: str
    scope: TokenScope
    created_at: str
    last_used_at: str | None
    expires_at: str | None  # tokens only
    expired: bool
    switch: SensitiveRead
    until: str | None  # the end of an hour that is on
    feed: FeedFilter | None = None  # a `feed` token's filters (ADR-023) — it has no switch

    @property
    def switchable(self) -> bool:
        """A live, unexpired connection that is not a feed token (ADR-023 ⑤ — no switch)."""
        return not self.expired and self.scope is not TokenScope.FEED

    def as_switch(self) -> ConnectionSwitch:
        return ConnectionSwitch(self.key, self.name, self.switch.value, self.until)


def parse_key(key: str) -> tuple[str, int] | None:
    """`pat-3` → (`pat`, 3); None for anything else."""
    found = _KEY.fullmatch(key)
    return None if found is None else (found[1], int(found[2]))


class Connections:
    def __init__(
        self, tokens: PersonalTokens, grants: OAuthGrants, clock: Callable[[], datetime]
    ) -> None:
        self.tokens = tokens
        self.grants = grants
        self._clock = clock

    def _token_row(self, token: PersonalToken, now: str) -> ConnectionRow:
        expired = token.expires_at is not None and token.expires_at <= now
        return ConnectionRow(
            token.key,
            PAT,
            token.name,
            token.person_id,
            token.scope,
            token.created_at,
            token.last_used_at,
            token.expires_at,
            expired,
            token.sensitive_read,
            token.sensitive_read_until,
            token.feed,
        )

    def rows(self, person_id: str | None = None) -> list[ConnectionRow]:
        """Live tokens (newest first), then live OAuth grants — everyone's, or one member's."""
        now = stamp(self._clock())
        found = [
            self._token_row(t, now) for t in self.tokens.listed(person_id) if t.revoked_at is None
        ]
        found += [
            ConnectionRow(
                g.key,
                OAUTH,
                g.client_name,
                g.person_id,
                g.scope,
                g.created_at,
                g.last_used_at,
                None,
                False,
                g.sensitive_read,
                g.sensitive_read_until,
            )
            for g in self.grants.connections(person_id)
            if g.revoked_at is None
        ]
        return found

    def row(self, key: str) -> ConnectionRow | None:
        """The live connection with this key, or None."""
        return next((r for r in self.rows() if r.key == key), None)

    # -- atrium.core.contracts.ConnectionSwitches
    # --------------------------------------------------------

    def switch_of(self, key: str) -> ConnectionSwitch | None:
        found = self.row(key)
        return None if found is None or not found.switchable else found.as_switch()

    def set_switch(self, key: str, value: str) -> ConnectionSwitch | None:
        parsed = parse_key(key)
        if parsed is None or value not in {v.value for v in SensitiveRead}:
            return None
        kind, number = parsed
        store = self.tokens if kind == PAT else self.grants
        if not store.set_sensitive_read(number, SensitiveRead(value)):
            return None
        return self.switch_of(key)
