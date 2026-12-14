"""The route ledger (REQ-010) — every console route is declared here with who may call it.

`server.py` builds its routing table from `ROUTES` only — with extensions, from `ledger(...)`,
which adds their routes (session access, never public — issue 148) before the type screens — and
wraps each endpoint with the gate its `Access` names, so a route cannot exist without a declared
access level.
The ledger test compares the assembled app's routes with this table and the public ones with
`REQ_010_PUBLIC`.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


class Access(StrEnum):
    PUBLIC = "public"  # no sign-in — only paths listed in REQ_010_PUBLIC
    SESSION = "session"  # a signed-in member (server-side session — ADR-006 ③)
    BEARER = "bearer"  # a token in the Authorization header (MCP — I-08)
    # The MCP SDK's OAuth endpoints (I-09): no session or CSRF — the SDK checks the client, the
    # redirect URI and PKCE. They answer 404 unless `[mcp] oauth` is on. Listed in REQ_010_PUBLIC.
    OAUTH = "oauth"
    # `POST /capture` (ADR-022): a `capture` token in the Authorization header (a device), or a
    # signed-in member with the CSRF token (the web screen). The endpoint checks both itself and
    # answers 404 unless `[capture] inbox` is set. `GET /capture` is the one-field screen
    # (issue 134): a signed-in member only — a stranger is sent to sign in and back.
    CAPTURE = "capture"
    # `GET /feeds/{token}/tasks.ics` (ADR-023): only the `feed` token in the address — no session,
    # no Authorization header, no cookie. Any other token is the same 404. Listed in REQ_010_PUBLIC.
    FEED = "feed"


SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
STATIC_PREFIX = "/static"
HEALTHZ_PATH = "/healthz"
HOME_PATH = "/"
LOGIN_PATH = "/login"
INVITE_PATH = "/invite/{token}"
MCP_PATH = "/mcp"
CONSENT_PATH = "/oauth/authorize"  # SCR-092 — the member allows or denies an MCP client
LANGUAGE_PATH = "/nav/language"  # the sidebar's language switch (issue 170)
CAPTURE_PATH = "/capture"  # a note saved into the inbox page, and its screen (ADR-022 · REQ-113)
FEED_PREFIX = "/feeds/"
FEED_PATH = FEED_PREFIX + "{token}/tasks.ics"  # the read-only task feed (ADR-023)

# The SDK's OAuth endpoints (`mcp.server.auth.routes` — paths fixed by the SDK, I-09). A test checks
# that the SDK still serves exactly these paths and methods.
OAUTH_AS_METADATA_PATH = "/.well-known/oauth-authorization-server"
OAUTH_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource" + MCP_PATH
OAUTH_AUTHORIZE_PATH = "/authorize"
OAUTH_TOKEN_PATH = "/token"
OAUTH_REGISTER_PATH = "/register"
OAUTH_REVOKE_PATH = "/revoke"

# REQ-010: the only surfaces that answer without a session or a token. A path is added here only
# together with the issue that builds it.
REQ_010_PUBLIC: dict[str, str] = {
    HEALTHZ_PATH: "health check — status and version only",
    STATIC_PREFIX: "static files (CSS · JS)",
    LOGIN_PATH: "sign in (I-05)",
    INVITE_PATH: "accept invite or reset link (I-05)",
    "/auth/google/callback": "Google sign-in callback (I-15)",
    OAUTH_AS_METADATA_PATH: "OAuth authorization server metadata, when OAuth is on (I-09)",
    OAUTH_RESOURCE_METADATA_PATH: "OAuth protected resource metadata of /mcp (I-09)",
    OAUTH_AUTHORIZE_PATH: "OAuth authorize — sends on to the signed-in consent screen (I-09)",
    OAUTH_TOKEN_PATH: "OAuth token — code + PKCE or refresh token (I-09)",
    OAUTH_REGISTER_PATH: "OAuth dynamic client registration (I-09)",
    OAUTH_REVOKE_PATH: "OAuth token revocation (I-09)",
    FEED_PATH: "read-only task feed — only a `feed` token in the address, else 404 (ADR-023)",
}


@dataclass(frozen=True, slots=True)
class RouteSpec:
    path: str
    name: str
    access: Access
    methods: frozenset[str] = frozenset({"GET"})
    # The catalog action a POST runs (ADR-003 ⑥) — `{type}` is the type the path names. A POST
    # without one must be listed in NOT_DATA_POSTS with the reason it changes no company data.
    action: str | None = None

    @property
    def needs_csrf(self) -> bool:
        """Every state-changing browser request carries the CSRF token (cookie-authenticated)."""
        cookieless = self.access in (Access.BEARER, Access.OAUTH, Access.FEED)
        return not cookieless and bool(self.methods - SAFE_METHODS)


# POST routes that are not catalog actions: they change the viewer's own session or screen, never
# company data, so they leave no commit. Every other POST names its catalog action (ADR-003 ⑥).
NOT_DATA_POSTS: dict[str, str] = {
    "login": "starts a session (atrium/core/auth) — no company data",
    "invite": "sets the invited member's password (atrium/core/auth) — no company data",
    "logout": "ends the session (atrium/core/auth) — no company data",
    "nav_collapse": "flips the sidebar cookie — a screen preference",
    "nav_theme": "keeps the viewer's theme in user_prefs — a screen preference (issue 165)",
    "review_seen": "moves the viewer's Review mark in user_prefs — not company data (REQ-074)",
    "oauth_consent": "allows or denies an MCP client (atrium/core/auth/oauth) — no company data",
    "oauth_authorize": (
        "the SDK's OAuth authorize request (atrium/core/auth/oauth) — no company data"
    ),
    "oauth_token": "issues OAuth tokens (atrium/core/auth/oauth) — no company data",
    "oauth_register": "registers an OAuth client (atrium/core/auth/oauth) — no company data",
    "oauth_revoke": "revokes an OAuth grant (atrium/core/auth/oauth) — no company data",
}

_GET_POST = frozenset({"GET", "POST"})
_POST = frozenset({"POST"})
_GET_CORS = frozenset({"GET", "OPTIONS"})
_POST_CORS = frozenset({"POST", "OPTIONS"})

# OAuth for MCP web connectors (ADR-006 ⑤ · I-09): the SDK's endpoints and the consent screen.
OAUTH_ROUTES: tuple[RouteSpec, ...] = (
    RouteSpec(OAUTH_AS_METADATA_PATH, "oauth_metadata", Access.OAUTH, _GET_CORS),
    RouteSpec(OAUTH_RESOURCE_METADATA_PATH, "oauth_resource_metadata", Access.OAUTH, _GET_CORS),
    RouteSpec(OAUTH_AUTHORIZE_PATH, "oauth_authorize", Access.OAUTH, _GET_POST),
    RouteSpec(OAUTH_TOKEN_PATH, "oauth_token", Access.OAUTH, _POST_CORS),
    RouteSpec(OAUTH_REGISTER_PATH, "oauth_register", Access.OAUTH, _POST_CORS),
    RouteSpec(OAUTH_REVOKE_PATH, "oauth_revoke", Access.OAUTH, _POST_CORS),
)
TYPE = "/{type_route}"  # a switched-on type's `route` (SCREENS §4) — unknown routes answer 404
ENTITY = TYPE + "/{entity_id}"

# The common screens of every switched-on type (SCR-100 · 101 · 102). They come last, so fixed
# paths above win; `/new` comes before `/{entity_id}`.
TYPE_ROUTES: tuple[RouteSpec, ...] = (
    RouteSpec(TYPE, "entity_list", Access.SESSION),
    RouteSpec(TYPE + "/new", "entity_new", Access.SESSION, _GET_POST, "{type}.create"),
    RouteSpec(ENTITY, "entity_detail", Access.SESSION),
    RouteSpec(ENTITY + "/edit", "entity_edit", Access.SESSION, _GET_POST, "{type}.update"),
    RouteSpec(ENTITY + "/retract", "entity_retract", Access.SESSION, _POST, "{type}.retract"),
    RouteSpec(ENTITY + "/restore", "entity_restore", Access.SESSION, _POST, "{type}.restore"),
    RouteSpec(ENTITY + "/links/add", "entity_link_add", Access.SESSION, _POST, "link.add"),
    RouteSpec(ENTITY + "/links/remove", "entity_link_remove", Access.SESSION, _POST, "link.remove"),
    RouteSpec(ENTITY + "/refs/add", "entity_ref_add", Access.SESSION, _POST, "external_ref.add"),
    RouteSpec(
        ENTITY + "/refs/remove", "entity_ref_remove", Access.SESSION, _POST, "external_ref.remove"
    ),
)

TASKS = "/tasks"
TASK = TASKS + "/{entity_id}"
TASK_CALENDAR = TASKS + "/calendar"  # SCR-013 (issue 220) — open tasks by due date

# Tasks' calendar (SCR-013) and work-flow posts (SCR-010 · 011 — I-10): quick add, bulk Set
# status / Assign / Claim (one command = one commit) and the detail screen's status, assignee and
# progress notes. Tasks draw their list and detail over the common routes
# (`EntityPages.add_flow`); these come before them, so `/tasks/calendar` is never a task id.
TASK_ROUTES: tuple[RouteSpec, ...] = (
    # The due-date calendar (SCR-013) — a screen, not a post; it reads with `task.list`.
    RouteSpec(TASK_CALENDAR, "task_calendar", Access.SESSION),
    RouteSpec(TASKS + "/quick", "task_quick", Access.SESSION, _POST, "task.create"),
    RouteSpec(TASKS + "/bulk/status", "task_bulk_status", Access.SESSION, _POST, "task.set_status"),
    RouteSpec(TASKS + "/bulk/assign", "task_bulk_assign", Access.SESSION, _POST, "task.assign"),
    RouteSpec(TASKS + "/bulk/claim", "task_bulk_claim", Access.SESSION, _POST, "task.assign"),
    RouteSpec(TASK + "/status", "task_status", Access.SESSION, _POST, "task.set_status"),
    RouteSpec(TASK + "/assign", "task_assign", Access.SESSION, _POST, "task.assign"),
    RouteSpec(TASK + "/claim", "task_claim", Access.SESSION, _POST, "task.assign"),
    RouteSpec(TASK + "/notes", "task_note_add", Access.SESSION, _POST, "task.add_note"),
    RouteSpec(
        TASK + "/notes/retract", "task_note_retract", Access.SESSION, _POST, "task.retract_note"
    ),
    # Mark or unmark sensitive (ADR-021 · issue 124) — an admin's call; the service checks it.
    RouteSpec(TASK + "/sensitive", "task_sensitive", Access.SESSION, _POST, "task.set_sensitive"),
)

PAGES = "/pages"
PAGE = PAGES + "/{entity_id}"

# Pages (SCR-077 — I-21): Edit saves a new revision (`page.revise`), not the common update; History
# lists the revisions and shows one. Pages draw their list and detail over the common routes.
PAGE_ROUTES: tuple[RouteSpec, ...] = (
    RouteSpec(PAGE + "/edit", "page_edit", Access.SESSION, _GET_POST, "page.revise"),
    RouteSpec(PAGE + "/history", "page_history", Access.SESSION),
    # Mark or unmark sensitive (ADR-021 · issue 124) — an admin's call; the service checks it.
    RouteSpec(PAGE + "/sensitive", "page_sensitive", Access.SESSION, _POST, "page.set_sensitive"),
)

REVIEW_PATH = "/review"
ACTIVITY_PATH = "/activity"
COMMIT = ACTIVITY_PATH + "/{seq:int}"

# Review (SCR-005) and Activity (SCR-050 · 051 — I-07). Like the type screens they need the
# service, so the sidebar shows them only when the console is assembled with one.
ACTIVITY_ROUTES: tuple[RouteSpec, ...] = (
    RouteSpec(REVIEW_PATH, "review", Access.SESSION),
    RouteSpec(REVIEW_PATH + "/seen", "review_seen", Access.SESSION, _POST),
    RouteSpec(ACTIVITY_PATH, "activity", Access.SESSION),
    RouteSpec(COMMIT, "activity_commit", Access.SESSION),
    RouteSpec(COMMIT + "/undo", "activity_undo", Access.SESSION, _POST, "commit.undo"),
)

DOCS = "/docs"
DOCS_INDEX = DOCS + "/index"
DOCS_DERIVED = DOCS + "/derived"
DOCS_DASHBOARD = DOCS_INDEX + "#docs-dashboard"  # the list's dashboard section

# Project docs, read only (SCR-095 · issue #49): `/docs` opens the docs list, which links the
# dashboard pages sent inert from `/docs/derived/…` (issue 198); the canonical documents are drawn
# in the console. They answer 404 unless `[docs] enabled` — the console then shows no Docs item.
DOCS_ROUTES: tuple[RouteSpec, ...] = (
    RouteSpec(DOCS, "docs", Access.SESSION),
    RouteSpec(DOCS_INDEX, "docs_index", Access.SESSION),
    RouteSpec(DOCS_DERIVED + "/{path:path}", "docs_derived", Access.SESSION),
    RouteSpec(DOCS + "/official/{name}", "docs_official", Access.SESSION),
    RouteSpec(DOCS + "/decisions/{name}", "docs_decisions", Access.SESSION),
)

MAP_PATH = "/map"

# The memory map (SCR-003 · issue 163): the screen and its data, both `graph.overview` as the
# viewer. Like the type screens they need the service; without one they answer 404 and the sidebar
# shows no Map.
MAP_ROUTES: tuple[RouteSpec, ...] = (
    RouteSpec(MAP_PATH, "map", Access.SESSION),
    RouteSpec(MAP_PATH + "/data", "map_data", Access.SESSION),
)

LINKS_PATH = "/links"

# Links (SCR-078 · issue 221): every external reference grouped by host, read only — like the map it
# needs the service; without one it answers 404 and the sidebar shows no Links.
LINKS_ROUTES: tuple[RouteSpec, ...] = (RouteSpec(LINKS_PATH, "links", Access.SESSION),)

SYSTEM_PATH = "/settings/system"
CONNECTIONS_PATH = "/settings/connections"

# Settings > System (SCR-064 — admin only; so far the backup line, #89). Built only when the console
# is assembled with a data folder; a member gets 403.
SYSTEM_ROUTES: tuple[RouteSpec, ...] = (RouteSpec(SYSTEM_PATH, "settings_system", Access.SESSION),)

# Settings > Connections (SCR-061 · issue 124): every member sees their own AI connections, an admin
# everyone's; only an admin turns a connection's sensitive read switch (ADR-021 ⑥). Built only when
# the console is assembled with the token and OAuth stores.
CONNECTION_ROUTES: tuple[RouteSpec, ...] = (
    RouteSpec(CONNECTIONS_PATH, "settings_connections", Access.SESSION),
    RouteSpec(
        CONNECTIONS_PATH + "/{key}/sensitive-read",
        "connection_sensitive_read",
        Access.SESSION,
        _POST,
        "connection.set_sensitive_read",
    ),
    # The calendars whose events are sensitive (ADR-025 ⑥ · issue 243) — an admin's list.
    RouteSpec(
        CONNECTIONS_PATH + "/sensitive-calendars",
        "sensitive_calendars",
        Access.SESSION,
        _POST,
        "event.set_sensitive_calendars",
    ),
)

# Console routes built so far. The static mount is listed so the ledger covers it too.
ROUTES: tuple[RouteSpec, ...] = (
    RouteSpec(HEALTHZ_PATH, "healthz", Access.PUBLIC),
    RouteSpec(STATIC_PREFIX, "static", Access.PUBLIC),
    RouteSpec(LOGIN_PATH, "login", Access.PUBLIC, frozenset({"GET", "POST"})),
    RouteSpec(INVITE_PATH, "invite", Access.PUBLIC, frozenset({"GET", "POST"})),
    RouteSpec(HOME_PATH, "home", Access.SESSION),
    RouteSpec("/logout", "logout", Access.SESSION, frozenset({"POST"})),
    RouteSpec("/nav/collapse", "nav_collapse", Access.SESSION, frozenset({"POST"})),
    RouteSpec("/nav/theme", "nav_theme", Access.SESSION, frozenset({"POST"})),
    # The sidebar's language switch (issue 170): the member's own person `locale` — a commit.
    RouteSpec(LANGUAGE_PATH, "nav_language", Access.SESSION, _POST, "person.set_locale"),
    # MCP Streamable HTTP (ADR-010) — the SDK's bearer middleware checks the token (I-08).
    RouteSpec(MCP_PATH, "mcp", Access.BEARER, frozenset({"GET", "POST", "DELETE"})),
    RouteSpec(CAPTURE_PATH, "capture", Access.CAPTURE, _GET_POST, "page.create"),
    RouteSpec(FEED_PATH, "feed", Access.FEED),
    *OAUTH_ROUTES,
    RouteSpec(CONSENT_PATH, "oauth_consent", Access.SESSION, _GET_POST),
    *ACTIVITY_ROUTES,
    *MAP_ROUTES,
    *LINKS_ROUTES,
    *DOCS_ROUTES,
    *SYSTEM_ROUTES,
    *CONNECTION_ROUTES,
    *TASK_ROUTES,
    *PAGE_ROUTES,
    *TYPE_ROUTES,
)


def ledger(extra: Sequence[RouteSpec] = ()) -> tuple[RouteSpec, ...]:
    """`ROUTES` with extension routes (issue 148) placed before the type screens, so the type
    screens' `/{type_route}` paths never hide them. With none, `ROUTES` itself."""
    if not extra:
        return ROUTES
    cut = len(ROUTES) - len(TYPE_ROUTES)
    return (*ROUTES[:cut], *extra, *ROUTES[cut:])
