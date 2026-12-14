"""`atrium token create` · `list` · `revoke` — MCP connections until Settings > Connections.

A personal access token lets one member's MCP client (Claude Code and others that can send a header)
connect to `/mcp` as that member (ADR-006 ④). The token is printed once; only its hash is stored.
Its scope (`read` | `write`) narrows what the member's role allows, never widens it (REQ-007). A
`capture` token is for a device that only saves notes (`POST /capture` — ADR-022): it cannot read
and `/mcp` refuses it. A `feed` token is a calendar app's subscription address (ADR-023): it opens
only `GET /feeds/<token>/tasks.ics`. Its filters are chosen here and kept on the token —
`--assignee` (`me_or_none` by default · `me` · `anyone`), `--priority p1,p2` (all when left out),
`--agent-mail` (`exclude` by default · `include` · `only`) and `--mask-titles`; another set of
filters is another feed token.

`list` and `revoke` also cover OAuth connections — the grants a member gave a web connector on the
consent screen (ADR-006 ⑤). They are named `oauth-<n>`; revoking one stops its tokens at once.
"""

from datetime import timedelta

from atrium.app.wiring import Assembled
from atrium.core.auth.accounts import normalize_email
from atrium.core.auth.oauth import Connection
from atrium.core.auth.personal import DEFAULT_EXPIRY, MAX_EXPIRY, IssuedToken, PersonalToken
from atrium.core.contracts.records import FeedAgentMail, FeedAssignee, FeedFilter, TokenScope
from atrium.core.domain.feed import FEED_PRIORITIES

DEFAULT_EXPIRY_DAYS = DEFAULT_EXPIRY.days
NO_EXPIRY_GONE = (
    "a new token always expires (issue #199) — give --expires-in-days N "
    f"(at most {MAX_EXPIRY.days}) or leave it out for {DEFAULT_EXPIRY.days} days"
)
SCOPES = tuple(s.value for s in TokenScope)
OAUTH_ID_PREFIX = "oauth-"
ASSIGNEES = tuple(a.value for a in FeedAssignee)
AGENT_MAIL = tuple(m.value for m in FeedAgentMail)
FEED_ADDRESS = "/feeds/{token}/tasks.ics"
FEED_ONLY = "--assignee, --priority, --agent-mail and --mask-titles are for --scope feed only"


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


def priorities(value: str | None) -> tuple[str, ...]:
    """`--priority p1,p2` as the chosen priorities, in the registry's order; none = all."""
    if value is None:
        return ()
    chosen = {p.strip() for p in value.split(",") if p.strip()}
    unknown = sorted(chosen - set(FEED_PRIORITIES))
    if unknown or not chosen:
        raise TokenCommandError(f"--priority takes {', '.join(FEED_PRIORITIES)} (comma-separated)")
    return tuple(p for p in FEED_PRIORITIES if p in chosen)


def feed_filter(
    scope: str,
    assignee: str | None = None,
    priority: str | None = None,
    agent_mail: str | None = None,
    mask_titles: bool = False,
) -> FeedFilter | None:
    """The filters a `feed` token keeps (ADR-023 ⑥ ⑦) — the defaults for what is left out. Any of
    them with another scope is refused."""
    given = assignee is not None or priority is not None or agent_mail is not None or mask_titles
    if scope != TokenScope.FEED.value:
        if given:
            raise TokenCommandError(FEED_ONLY)
        return None
    return FeedFilter(
        FeedAssignee(assignee or FeedAssignee.ME_OR_NONE.value),
        priorities(priority),
        FeedAgentMail(agent_mail or FeedAgentMail.EXCLUDE.value),
        mask_titles,
    )


def create(
    assembled: Assembled,
    who: str,
    name: str,
    scope: str,
    expires_days: int | None,
    feed: FeedFilter | None = None,
) -> IssuedToken:
    """`expires_days=None` is the retired `--no-expiry`: refused with what to give instead."""
    if expires_days is None:
        raise TokenCommandError(NO_EXPIRY_GONE)
    expires = timedelta(days=expires_days)
    try:
        return assembled.tokens.create(
            member_id(assembled, who), name, TokenScope(scope), expires, feed
        )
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


def feed_lines(issued: IssuedToken, base_url: str) -> list[str]:
    """A new feed token: the subscription address (the token is in it), shown once."""
    record = issued.record
    address = base_url.rstrip("/") + FEED_ADDRESS.format(token=issued.token)
    return [
        f"token {record.id} for {record.person_id}: {record.name} · feed · "
        f"{record.expires_at or 'no expiry'} · {filters_text(record.feed)}",
        address,
        "It is shown only now — subscribe to this address in a calendar app (from URL / by URL) "
        "and keep it nowhere else; anyone with it reads the feed. Revoke it with "
        f"`atrium token revoke {record.id}`.",
    ]


def filters_text(feed: FeedFilter | None) -> str:
    """A feed token's filters on one line: `me_or_none · p1,p2 · agent mail exclude · masked`."""
    if feed is None:
        return ""
    chosen = ",".join(feed.priorities) or "all priorities"
    titles = "titles masked" if feed.mask_titles else "titles shown"
    return f"{feed.assignee.value} · {chosen} · agent mail {feed.agent_mail.value} · {titles}"


def created_lines(issued: IssuedToken, base_url: str) -> list[str]:
    record = issued.record
    if record.scope is TokenScope.FEED:
        return feed_lines(issued, base_url)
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
        scope = f"{t.scope.value} ({filters_text(t.feed)})" if t.feed else t.scope.value
        lines.append(f"{t.id}\t{t.person_id}\t{t.name}\t{scope}\t{state}\t{used}")
    for c in connections:
        state = "revoked" if c.revoked_at else f"oauth since {c.created_at}"
        used = c.last_used_at or "never used"
        name = f"{c.client_name} (OAuth)"
        line = f"{OAUTH_ID_PREFIX}{c.id}\t{c.person_id}\t{name}\t{c.scope.value}\t{state}\t{used}"
        lines.append(line)
    return lines
