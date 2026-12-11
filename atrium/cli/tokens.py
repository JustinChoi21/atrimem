"""`atrium token create` · `list` · `revoke` — MCP connections until Settings > Connections.

A personal access token lets one member's MCP client (Claude Code and others that can send a header)
connect to `/mcp` as that member (ADR-006 ④). The token is printed once; only its hash is stored.
Its scope (`read` | `write`) narrows what the member's role allows, never widens it (REQ-007). A
`capture` token is for a device that only saves notes (`POST /capture` — ADR-022): it cannot read
and `/mcp` refuses it.

`list` and `revoke` also cover OAuth connections — the grants a member gave a web connector on the
consent screen (ADR-006 ⑤). They are named `oauth-<n>`; revoking one stops its tokens at once.
"""

from datetime import timedelta

from atrium.app.wiring import Assembled
from atrium.core.auth.accounts import normalize_email
from atrium.core.auth.oauth import Connection
from atrium.core.auth.personal import DEFAULT_EXPIRY, MAX_EXPIRY, IssuedToken, PersonalToken
from atrium.core.contracts.records import TokenScope

DEFAULT_EXPIRY_DAYS = DEFAULT_EXPIRY.days
NO_EXPIRY_GONE = (
    "a new token always expires (issue #199) — give --expires-in-days N "
    f"(at most {MAX_EXPIRY.days}) or leave it out for {DEFAULT_EXPIRY.days} days"
)
SCOPES = tuple(s.value for s in TokenScope)
OAUTH_ID_PREFIX = "oauth-"


class TokenCommandError(ValueError):
    """The command cannot run as asked — the message says what to do instead."""


def member_id(assembled: Assembled, who: str) -> str:
    """A member's id from `P-<n>` or their email."""
    members = assembled.accounts.members
    found = members.by_id(who) if who.upper().startswith("P-") else None
    found = found or members.by_email(normalize_email(who))
    if found is None:
        raise TokenCommandError(f"no team member is {who}")
    if not found.active:
        raise TokenCommandError(f"{found.id} is not active")
    return found.id


def create(
    assembled: Assembled, who: str, name: str, scope: str, expires_days: int | None
) -> IssuedToken:
    """`expires_days=None` is the retired `--no-expiry`: refused with what to give instead."""
    if expires_days is None:
        raise TokenCommandError(NO_EXPIRY_GONE)
    expires = timedelta(days=expires_days)
    try:
        return assembled.tokens.create(member_id(assembled, who), name, TokenScope(scope), expires)
    except ValueError as exc:
        raise TokenCommandError(str(exc)) from exc


def revoke(assembled: Assembled, token_id: str) -> None:
    """Revoke a personal access token (`<n>`) or an OAuth connection (`oauth-<n>`)."""
    oauth = token_id.startswith(OAUTH_ID_PREFIX)
    number = token_id.removeprefix(OAUTH_ID_PREFIX)
    if not number.isdigit():
        raise TokenCommandError(f"{token_id} is not a token id — see `atrium token list`")
    revoked = (assembled.oauth if oauth else assembled.tokens).revoke(int(number))
    if not revoked:
        raise TokenCommandError(f"no live token has id {token_id} — see `atrium token list`")


def created_lines(issued: IssuedToken, base_url: str) -> list[str]:
    record = issued.record
    until = record.expires_at or "no expiry"
    capture = record.scope is TokenScope.CAPTURE
    where = "device's shortcut or app" if capture else "MCP client's settings"
    endpoint = "Capture endpoint: POST " if capture else "MCP endpoint: "
    path = "/capture" if capture else "/mcp"
    return [
        f"token {record.id} for {record.person_id}: {record.name} · {record.scope.value} · {until}",
        issued.token,
        f"It is shown only now — store it in the {where}. Revoke it with "
        f"`atrium token revoke {record.id}`.",
        f"{endpoint}{base_url.rstrip('/')}{path}  (header: Authorization: Bearer <token>)",
    ]


def listed_lines(tokens: list[PersonalToken], connections: list[Connection]) -> list[str]:
    """Personal access tokens, then OAuth connections — one tab-separated line each."""
    if not tokens and not connections:
        return ["no personal access tokens or OAuth connections"]
    lines = []
    for t in tokens:
        state = "revoked" if t.revoked_at else f"expires {t.expires_at or 'never'}"
        used = t.last_used_at or "never used"
        lines.append(f"{t.id}\t{t.person_id}\t{t.name}\t{t.scope.value}\t{state}\t{used}")
    for c in connections:
        state = "revoked" if c.revoked_at else f"oauth since {c.created_at}"
        used = c.last_used_at or "never used"
        name = f"{c.client_name} (OAuth)"
        line = f"{OAUTH_ID_PREFIX}{c.id}\t{c.person_id}\t{name}\t{c.scope.value}\t{state}\t{used}"
        lines.append(line)
    return lines
