"""OAuth grants for MCP web connectors — the store behind the SDK authorization server (ADR-006 ⑤).

The MCP SDK serves the OAuth endpoints (metadata, registration, authorize, token, revoke) and checks
the protocol (PKCE S256, redirect URI, code expiry). This module keeps what they need: registered
clients, authorization requests waiting for the consent screen (SCR-092), one-use codes, grants
(one member's consent for one client — a "connection") and their tokens. Every code and token is
stored as SHA-256 only (REQ-009).

Lifetimes: access token 1 hour, refresh token 30 days and rotated on every use (ADR-006 ⑤). A code
or a rotated refresh token that comes back a second time is a replay, so the whole grant is revoked
(RFC 6749 §4.1.2 · OAuth 2.1 §4.3.1). A grant stops working at once when it is revoked or its
member is deactivated (ADR-006 ⑥). The scope only narrows what the member's role allows (REQ-007).
Each grant is one connection (`oauth-<n>`) with its own sensitive read switch, off until an admin
turns it on — a client that connects again gets a new grant, so it starts off again (ADR-021).

Registration and `/authorize` need no sign-in, so what they may store is bounded (issue #32): the
SDK adapter keeps a client's metadata small and counts registrations; here a client holds at most
`OPEN_REQUESTS_PER_CLIENT` undecided requests and `request_problem` refuses overlong input.
Housekeeping drops clients that never got a connection after a day.
"""

import json
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from atrium.core.auth.accounts import Members
from atrium.core.auth.sensitive_read import (
    OAUTH_KEY,
    SensitiveRead,
    columns_for,
    hour_end,
    stored_value,
)
from atrium.core.auth.store import stamp
from atrium.core.auth.tokens import new_token, token_hash
from atrium.core.contracts.records import TokenScope

ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)
CODE_TTL = timedelta(minutes=5)  # RFC 6749 §4.1.2 asks for at most 10 minutes
REQUEST_TTL = timedelta(minutes=10)  # how long the consent screen stays usable
LAST_USED_TOUCH = timedelta(minutes=5)  # how stale `last_used_at` may get before a call updates it
ACCESS_PREFIX = "atr_oat_"  # prefixes make a leaked value recognisable to secret scanners
REFRESH_PREFIX = "atr_ort_"
CODE_PREFIX = "atr_oac_"
CLIENT_NAME_MAX_LENGTH = 80
DEFAULT_CLIENT_NAME = "OAuth client"
# Limits on what strangers can make the server store (issue #32)
CLIENT_METADATA_MAX_BYTES = 4096  # one client's stored metadata — a connector needs a few hundred
UNUSED_CLIENT_CAP = 200  # registered clients without a connection; housekeeping drops them in a day
OPEN_REQUESTS_PER_CLIENT = 10  # undecided consent requests one client may hold at a time
MAX_STATE_LENGTH = 512  # `/authorize` `state` — clients send a random value of a few dozen chars
MAX_CODE_CHALLENGE_LENGTH = 128  # an S256 challenge is 43 chars; RFC 7636 caps the verifier at 128
_SCOPE_NAMES = {TokenScope.READ: ("read",), TokenScope.WRITE: ("read", "write")}
# The scopes an OAuth grant may have. `capture` is a personal token's only (ADR-022).
OAUTH_SCOPES = (TokenScope.READ, TokenScope.WRITE)
_GRANT_COLUMNS = (
    "g.id, g.client_id, c.client_name, g.person_id, g.scope, g.created_at, g.last_used_at, "
    "g.revoked_at, g.sensitive_read, g.sensitive_read_until"
)
_GRANT_FROM = "FROM oauth_grants g JOIN oauth_clients c ON c.client_id = g.client_id"


CONSENT_COOKIE_PREFIX = "atrium_consent_"
CONSENT_COOKIE_ID_LENGTH = 16  # hex characters of the request token's hash


def consent_cookie(request_token: str) -> str:
    """The name of the cookie `/authorize` sets in the browser it sends to the consent screen for
    `request_token`. The screen answers only in a browser that holds it, so a consent link that
    someone else started and passed on cannot be allowed (2026-12-12 internal security audit C4)."""
    return CONSENT_COOKIE_PREFIX + token_hash(request_token)[:CONSENT_COOKIE_ID_LENGTH]


def scope_names(scope: TokenScope) -> tuple[str, ...]:
    """The OAuth scope strings of a scope — `write` includes `read`."""
    return _SCOPE_NAMES[scope]


def scope_of(names: Iterable[str]) -> TokenScope:
    return TokenScope.WRITE if TokenScope.WRITE.value in names else TokenScope.READ


def epoch(moment: str) -> int:
    """Seconds since 1970 of a stored `…Z` stamp — the form the SDK compares with `time.time()`."""
    return int(datetime.fromisoformat(moment.removesuffix("Z")).replace(tzinfo=UTC).timestamp())


def client_name(name: str | None) -> str:
    """The name commits record for a client: its registered name, trimmed, or a plain default."""
    cleaned = " ".join((name or "").split())[:CLIENT_NAME_MAX_LENGTH]
    return cleaned or DEFAULT_CLIENT_NAME


@dataclass(frozen=True, slots=True)
class AuthRequest:
    """What `/authorize` was asked, after the SDK checked the client and the redirect URI."""

    client_id: str
    redirect_uri: str
    redirect_explicit: bool  # the client named the redirect URI (it must repeat it at /token)
    code_challenge: str  # PKCE S256 — the SDK only accepts S256
    state: str | None = None
    scopes: tuple[str, ...] | None = None  # None = the client did not say
    resource: str | None = None  # RFC 8707 resource indicator

    def offered(self) -> tuple[TokenScope, ...]:
        """The scopes the consent screen may offer — never more than the client asked for."""
        if self.scopes is None or TokenScope.WRITE.value in self.scopes:
            return (TokenScope.READ, TokenScope.WRITE)
        return (TokenScope.READ,)

    def dumps(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def loads(cls, text: str) -> "AuthRequest":
        data = json.loads(text)
        scopes = data.get("scopes")
        return cls(**{**data, "scopes": None if scopes is None else tuple(scopes)})


def request_problem(request: AuthRequest) -> str | None:
    """Why `/authorize` input is too long to keep, or None."""
    if request.state is not None and len(request.state) > MAX_STATE_LENGTH:
        return f"state is longer than {MAX_STATE_LENGTH} characters"
    if len(request.code_challenge) > MAX_CODE_CHALLENGE_LENGTH:
        return f"code_challenge is longer than {MAX_CODE_CHALLENGE_LENGTH} characters"
    return None


@dataclass(frozen=True, slots=True)
class PendingRequest:
    request: AuthRequest
    client_name: str
    client_registered_at: str  # the consent screen shows it — a client made a minute ago is a hint


@dataclass(frozen=True, slots=True)
class CodeGrant:
    """A live authorization code, without the code."""

    request: AuthRequest
    person_id: str
    scope: TokenScope
    expires_at: int  # epoch seconds


@dataclass(frozen=True, slots=True)
class IssuedTokens:
    access: str  # shown once to the client; only hashes are stored
    refresh: str
    expires_in: int  # seconds the access token lives
    scope: TokenScope


@dataclass(frozen=True, slots=True)
class Connection:
    """A grant as `atrium token list` and Settings > Connections show it."""

    id: int
    client_id: str
    client_name: str
    person_id: str
    scope: TokenScope
    created_at: str
    last_used_at: str | None
    revoked_at: str | None
    sensitive_read: SensitiveRead = SensitiveRead.OFF  # as it stood when the row was read
    sensitive_read_until: str | None = None  # the end of an hour that is on

    @property
    def key(self) -> str:
        """The connection key (`oauth-<n>`) — ADR-021."""
        return OAUTH_KEY.format(id=self.id)


@dataclass(frozen=True, slots=True)
class LiveToken:
    """A working access or refresh token, without the secret."""

    grant: Connection
    scope: TokenScope  # at most the grant's
    expires_at: int  # epoch seconds


def _connection(row: tuple[object, ...], now: datetime) -> Connection:
    grant_id, client_id, name, person_id, scope, created, used, revoked, flag, until = row
    return Connection(
        int(str(grant_id)),
        str(client_id),
        str(name),
        str(person_id),
        TokenScope(str(scope)),
        str(created),
        None if used is None else str(used),
        None if revoked is None else str(revoked),
        stored_value(flag, until, now),
        hour_end(flag, until, now),
    )


class OAuthGrants:
    def __init__(
        self, conn: sqlite3.Connection, members: Members, clock: Callable[[], datetime]
    ) -> None:
        self.conn = conn
        self.members = members
        self._clock = clock

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    def _now(self) -> str:
        return stamp(self._clock())

    def now(self) -> datetime:
        return self._clock()

    def _member_active(self, person_id: str) -> bool:
        member = self.members.by_id(person_id)
        return member is not None and member.active

    # -- clients (RFC 7591) -----------------------------------------------------------------------

    def register_client(self, client_id: str, name: str | None, metadata: str) -> None:
        self.conn.execute(
            "INSERT INTO oauth_clients (client_id, client_name, metadata, created_at) "
            "VALUES (?, ?, ?, ?)",
            (client_id, client_name(name), metadata, self._now()),
        )

    def unused_clients(self) -> int:
        """Registered clients that never got a connection — what a stranger can pile up."""
        row = self.conn.execute(
            "SELECT count(*) FROM oauth_clients c WHERE NOT EXISTS "
            "(SELECT 1 FROM oauth_grants g WHERE g.client_id = c.client_id)"
        ).fetchone()
        return int(row[0])

    def client_metadata(self, client_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT metadata FROM oauth_clients WHERE client_id = ?", (client_id,)
        ).fetchone()
        return None if row is None else str(row[0])

    # -- the consent screen (SCR-092) -------------------------------------------------------------

    def open_request(self, request: AuthRequest) -> str | None:
        """Keep an authorization request for the consent screen; returns its one-time id. None when
        the client already holds `OPEN_REQUESTS_PER_CLIENT` undecided ones."""
        now = self._clock()
        held = self.conn.execute(
            "SELECT count(*) FROM oauth_requests "
            "WHERE client_id = ? AND decided_at IS NULL AND expires_at > ?",
            (request.client_id, stamp(now)),
        ).fetchone()
        if int(held[0]) >= OPEN_REQUESTS_PER_CLIENT:
            return None
        token = new_token()
        self.conn.execute(
            "INSERT INTO oauth_requests (request_hash, client_id, detail, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (token_hash(token), request.client_id, request.dumps(), stamp(now),
             stamp(now + REQUEST_TTL)),
        )  # fmt: skip
        return token

    def pending(self, token: str) -> PendingRequest | None:
        """The undecided, unexpired request behind a consent-screen id."""
        row = self.conn.execute(
            "SELECT r.detail, c.client_name, c.created_at FROM oauth_requests r "
            "JOIN oauth_clients c ON c.client_id = r.client_id "
            "WHERE r.request_hash = ? AND r.decided_at IS NULL AND r.expires_at > ?",
            (token_hash(token), self._now()),
        ).fetchone()
        if row is None:
            return None
        return PendingRequest(AuthRequest.loads(str(row[0])), str(row[1]), str(row[2]))

    def _decide(self, token: str) -> AuthRequest | None:
        """Mark a request decided — once, even if two answers race."""
        found = self.pending(token)
        if found is None:
            return None
        cursor = self.conn.execute(
            "UPDATE oauth_requests SET decided_at = ? "
            "WHERE request_hash = ? AND decided_at IS NULL",
            (self._now(), token_hash(token)),
        )
        return found.request if cursor.rowcount == 1 else None

    def deny(self, token: str) -> AuthRequest | None:
        return self._decide(token)

    def allow(
        self, token: str, person_id: str, scope: TokenScope
    ) -> tuple[AuthRequest, str] | None:
        """The member allowed the client: returns the request and a one-use code for it."""
        found = self.pending(token)
        if found is None or scope not in found.request.offered():
            return None
        if not self._member_active(person_id):
            return None
        with self._transaction():
            request = self._decide(token)
            if request is None:
                return None
            code = CODE_PREFIX + new_token()
            now = self._clock()
            self.conn.execute(
                "INSERT INTO oauth_codes (code_hash, client_id, person_id, scope, detail, "
                "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (token_hash(code), request.client_id, person_id, scope.value, request.dumps(),
                 stamp(now), stamp(now + CODE_TTL)),
            )  # fmt: skip
        return request, code

    # -- authorization code → tokens --------------------------------------------------------------

    def code(self, code: str, client_id: str) -> CodeGrant | None:
        """A live code of this client. A code used before is a replay: its grant is revoked."""
        row = self.conn.execute(
            "SELECT person_id, scope, detail, expires_at, used_at, grant_id FROM oauth_codes "
            "WHERE code_hash = ? AND client_id = ?",
            (token_hash(code), client_id),
        ).fetchone()
        if row is None:
            return None
        person_id, scope, detail, expires, used, grant_id = row
        if used is not None:
            if grant_id is not None:
                self.revoke(int(grant_id))
            return None
        if str(expires) <= self._now():
            return None
        request = AuthRequest.loads(str(detail))
        return CodeGrant(request, str(person_id), TokenScope(str(scope)), epoch(str(expires)))

    def exchange_code(self, code: str, client_id: str) -> IssuedTokens | None:
        """Spend a code (once) and open its grant with a first access and refresh token."""
        found = self.code(code, client_id)
        if found is None or not self._member_active(found.person_id):
            return None
        now = self._clock()
        with self._transaction():
            spent = self.conn.execute(
                "UPDATE oauth_codes SET used_at = ? WHERE code_hash = ? AND used_at IS NULL",
                (stamp(now), token_hash(code)),
            )
            if spent.rowcount != 1:
                return None
            grant = self.conn.execute(
                "INSERT INTO oauth_grants (client_id, person_id, scope, created_at) "
                "VALUES (?, ?, ?, ?)",
                (client_id, found.person_id, found.scope.value, stamp(now)),
            ).lastrowid
            grant_id = int(grant or 0)
            self.conn.execute(
                "UPDATE oauth_codes SET grant_id = ? WHERE code_hash = ?",
                (grant_id, token_hash(code)),
            )
            return self._issue(grant_id, found.scope, now)

    def _issue(self, grant_id: int, scope: TokenScope, now: datetime) -> IssuedTokens:
        access, refresh = ACCESS_PREFIX + new_token(), REFRESH_PREFIX + new_token()
        for token, kind, ttl in ((access, "access", ACCESS_TTL), (refresh, "refresh", REFRESH_TTL)):
            self.conn.execute(
                "INSERT INTO oauth_tokens (token_hash, grant_id, kind, scope, created_at, "
                "expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                (token_hash(token), grant_id, kind, scope.value, stamp(now), stamp(now + ttl)),
            )
        return IssuedTokens(access, refresh, int(ACCESS_TTL.total_seconds()), scope)

    # -- tokens -----------------------------------------------------------------------------------

    def _grant(self, grant_id: int) -> Connection | None:
        row = self.conn.execute(
            f"SELECT {_GRANT_COLUMNS} {_GRANT_FROM} WHERE g.id = ?", (grant_id,)
        ).fetchone()
        return None if row is None else _connection(tuple(row), self._clock())

    def _live(self, token: str, kind: str) -> tuple[LiveToken, str | None] | None:
        """A token of `kind` that has not expired, of a live grant of an active member."""
        row = self.conn.execute(
            "SELECT grant_id, scope, expires_at, replaced_at FROM oauth_tokens "
            "WHERE token_hash = ? AND kind = ?",
            (token_hash(token), kind),
        ).fetchone()
        if row is None or str(row[2]) <= self._now():
            return None
        grant = self._grant(int(row[0]))
        if grant is None or grant.revoked_at is not None:
            return None
        if not self._member_active(grant.person_id):
            return None
        live = LiveToken(grant, TokenScope(str(row[1])), epoch(str(row[2])))
        return live, None if row[3] is None else str(row[3])

    def verify_access(self, token: str) -> LiveToken | None:
        """The live access token behind a Bearer value; marks its grant used. None if it fails."""
        found = self._live(token, "access")
        if found is None:
            return None
        live = found[0]
        now = self._clock()
        used = live.grant.last_used_at
        if used is None or used <= stamp(now - LAST_USED_TOUCH):
            self.conn.execute(
                "UPDATE oauth_grants SET last_used_at = ? WHERE id = ?", (stamp(now), live.grant.id)
            )
        return live

    def refresh_grant(self, token: str, client_id: str) -> LiveToken | None:
        """A refresh token of this client that has not been rotated. A rotated one coming back is a
        replay: its grant is revoked."""
        found = self._live(token, "refresh")
        if found is None or found[0].grant.client_id != client_id:
            return None
        live, replaced = found
        if replaced is not None:
            self.revoke(live.grant.id)
            return None
        return live

    def rotate(self, token: str, client_id: str, scope: TokenScope) -> IssuedTokens | None:
        """Spend a refresh token (once) for a new access and refresh token, at most its scope."""
        live = self.refresh_grant(token, client_id)
        if live is None or (scope is TokenScope.WRITE and live.scope is TokenScope.READ):
            return None
        now = self._clock()
        with self._transaction():
            spent = self.conn.execute(
                "UPDATE oauth_tokens SET replaced_at = ? WHERE token_hash = ? AND kind = 'refresh' "
                "AND replaced_at IS NULL",
                (stamp(now), token_hash(token)),
            )
            if spent.rowcount != 1:
                return None
            return self._issue(live.grant.id, scope, now)

    def grant_of(self, token: str) -> Connection | None:
        """The grant an access or refresh token belongs to, live or not (for revocation)."""
        row = self.conn.execute(
            "SELECT grant_id FROM oauth_tokens WHERE token_hash = ?", (token_hash(token),)
        ).fetchone()
        return None if row is None else self._grant(int(row[0]))

    # -- connections ------------------------------------------------------------------------------

    def revoke(self, grant_id: int) -> bool:
        """Stop a grant and every token of it at once. False when there is no live grant."""
        cursor = self.conn.execute(
            "UPDATE oauth_grants SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (self._now(), grant_id),
        )
        return cursor.rowcount == 1

    def set_sensitive_read(self, grant_id: int, value: SensitiveRead) -> bool:
        """Set a live grant's sensitive read switch (ADR-021). Only the console's admin screen calls
        this (#124) — never a CLI command or an MCP tool. False when there is no live grant."""
        flag, until = columns_for(value, self._clock())
        cursor = self.conn.execute(
            "UPDATE oauth_grants SET sensitive_read = ?, sensitive_read_until = ? "
            "WHERE id = ? AND revoked_at IS NULL",
            (flag, until, grant_id),
        )
        return cursor.rowcount == 1

    def connections(self, person_id: str | None = None) -> list[Connection]:
        """Every stored grant (newest first), or one member's."""
        where, params = ("WHERE g.person_id = ?", (person_id,)) if person_id else ("", ())
        rows = self.conn.execute(
            f"SELECT {_GRANT_COLUMNS} {_GRANT_FROM} {where} ORDER BY g.id DESC", params
        ).fetchall()
        now = self._clock()
        return [_connection(tuple(row), now) for row in rows]
