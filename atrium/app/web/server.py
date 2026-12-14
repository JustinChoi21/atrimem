"""The console's Starlette app — the only file that imports starlette and uvicorn (ARCHITECTURE §9).

Routes come from the ledger (`routes.py`): each endpoint is wrapped with the gate its access level
names (sign-in, CSRF), so no route can skip them. Every response carries the security headers and
the CSRF cookie. Errors render SCR-093; unknown paths answer 401 until the viewer signs in, so the
route table is not visible from outside (REQ-010).

Sign in (SCR-090), accept invite (SCR-091) and sign out call `atrium/core/auth.Accounts`; the
session is server-side and its cookie is renewed on every signed-in response (ADR-006 ③).

The common type screens (SCR-100 · 101 · 102) are `entity_pages.EntityPages`, Tasks' work-flow
screens (SCR-010 · 011) are `task_pages.TaskPages`, Pages' (SCR-077) are `page_pages.PagePages`;
this file only takes the request apart and turns its outcome into a page or a 303 (ADR-007 ③).

The bearer route `/mcp` is the MCP endpoint (`atrium/app/mcp/server.py`): it checks its own token,
takes no cookies and answers 404 when the workspace has MCP switched off (`[mcp] enabled = false`).

Every request body has a ceiling — `MAX_BODY_BYTES`, and `MCP_MAX_BODY_BYTES` for `/mcp` (tighter
than the SDK's own 4 MiB and kept whatever SDK version is installed — 2026-12-12 internal security
audit C7) — checked before the body is read: a declared `Content-Length` over it, or a body that
grows past it, gets 413 (issue #32). `/healthz` says only that the app is up. The access log never
holds a one-time link token or a consent-screen request id (`RedactLinkTokens`).

`POST /nav/theme` is the sidebar's theme toggle (issue 165): the member's choice goes to
`user_prefs` (no commit) and the answer is a 303 back to the same-site path the form names. Public
screens use the install's `[console] theme`.

`POST /nav/language` is the sidebar's language switch (issue 170): the catalog action
`person.set_locale` as the signed-in member — their own person `locale`, a commit made through the
web (so not in Review) — and a 303 back to the same-site path the form names; a locale the console
does not ship writes nothing. The page is drawn again in the new language (no in-place switch).

`POST /capture` saves a note into the inbox page (ADR-022 · `capture.CaptureDesk`): a `capture`
token in the Authorization header, or a signed-in member with the CSRF token; 404 unless
`[capture] inbox` is set. Its body has the same 1 MiB ceiling. `GET /capture` is its one-field
screen (SCR-096 · issue 134) — outside the shell, plain HTML; a stranger signs in and comes back.

`GET /feeds/<token>/tasks.ics` is the read-only task feed (ADR-023 · `feed.FeedDesk`): only the
`feed` token in the address counts — no session, no header, no CSRF cookie — and any other token is
the same plain 404. The access log never holds the token (`RedactLinkTokens`).

With `[mcp] oauth = true` the SDK's OAuth endpoints (the ledger's OAUTH routes) are mounted as the
MCP endpoint hands them over; otherwise they answer 404. The SDK's `/authorize` sends the browser to
the consent screen (SCR-092 — `oauth_consent`), which needs a signed-in member and answers with a
303 back to the client's redirect URI: a one-use code, or `access_denied`. Browsers check the
page's `form-action` on that redirect too, so the waiting consent screen alone also allows the
origin of its request's (registered, checked) redirect URI (issue #37).

With `[docs] enabled` the console shows the checkout's docs read only (SCR-095 · issue #49):
`docs.DocsLibrary` decides which file may be sent; the dashboard's files leave as they are, with a
policy that lets only this site frame them, and the canonical documents are drawn in the shell.

Extension routes (issue 148 · `extension_pages`) join the ledger as session routes: the gate checks
sign-in and CSRF as for any other, then the endpoint gets a `ScreenRequest` and its answer is drawn
in the shell; a service refusal from its reads answers 404.
"""

import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import uvicorn
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from atrium.app.checkout import short_commit
from atrium.app.mcp.server import McpEndpoint
from atrium.app.web.activity_pages import ActivityPages, review_badge
from atrium.app.web.assets import StaticAssets
from atrium.app.web.capture import (
    CREATED,
    REPLAYED,
    SCREEN_SECRET_KINDS,
    UNAUTHORIZED_ANSWER,
    UNPROCESSABLE,
    CaptureAnswer,
    CaptureDesk,
    Capturer,
)
from atrium.app.web.connection_pages import ConnectionPages
from atrium.app.web.docs import DECISIONS, HUB_INDEX, OFFICIAL, DocsLibrary
from atrium.app.web.entity_display import relative_time
from atrium.app.web.entity_pages import EntityPages, Outcome, Redirect, Render, form_cmd
from atrium.app.web.entity_pages import Request as PageRequest
from atrium.app.web.extension_pages import ExtensionScreens, ScreenRequest, outcome
from atrium.app.web.feed import CALENDAR_TYPE, NOT_FOUND_ANSWER, FeedAnswer, FeedDesk
from atrium.app.web.link_pages import LinkPages
from atrium.app.web.map_pages import MapPages
from atrium.app.web.nav import NavContext, build_sidebar, page_title_key
from atrium.app.web.page_pages import PagePages
from atrium.app.web.proxies import ForwardingWatch
from atrium.app.web.routes import (
    ACTIVITY_ROUTES,
    CAPTURE_PATH,
    CONNECTION_ROUTES,
    CONSENT_PATH,
    DOCS_DASHBOARD,
    DOCS_ROUTES,
    FEED_PREFIX,
    HOME_PATH,
    LANGUAGE_PATH,
    LINKS_ROUTES,
    LOGIN_PATH,
    MAP_ROUTES,
    PAGE_ROUTES,
    SAFE_METHODS,
    STATIC_PREFIX,
    SYSTEM_ROUTES,
    TASK_ROUTES,
    TYPE_ROUTES,
    Access,
    RouteSpec,
    ledger,
)
from atrium.app.web.security import (
    CSRF_COOKIE,
    CSRF_FIELD,
    CSRF_HEADER,
    DEVICE_COOKIE,
    DOCS_INERT_HEADERS,
    SESSION_COOKIE,
    DeviceMarks,
    consent_policy,
    csrf_matches,
    new_csrf_token,
    security_headers,
)
from atrium.app.web.system_pages import SystemStatus
from atrium.app.web.task_pages import TaskPages
from atrium.app.web.templates import Renderer
from atrium.app.web.today_pages import NOTE_FIELD, TodayPages
from atrium.app.web.viewer import DEFAULT_THEME, THEME_PREF, THEMES, Authenticator, Viewer
from atrium.core.auth import (
    MIN_PASSWORD_LENGTH,
    SESSION_IDLE,
    Accounts,
    PasswordError,
    SignInOutcome,
)
from atrium.core.auth.accounts import normalize_email
from atrium.core.auth.oauth import OAUTH_SCOPES, OAuthGrants, consent_cookie
from atrium.core.auth.redirects import redirect_origin, with_query
from atrium.core.auth.store import stamp
from atrium.core.contracts.records import Command, TokenScope, Via
from atrium.core.i18n import LOCALES, choose_locale, parse_accept_language
from atrium.core.service import Rejected

NAV_COOKIE = "atrium_nav"
NAV_RAIL = "rail"
COOKIE_MAX_AGE = 60 * 60 * 24 * 365
ERROR_STATUSES = (401, 403, 404, 405, 409, 500)
SEE_OTHER = 303
FLOW_ROUTES = (*TASK_ROUTES, *PAGE_ROUTES)  # posts and screens of a type's work flow
BAD_REQUEST = 400
UNAUTHORIZED = 401
FORBIDDEN = 403
GONE = 410
TOO_MANY = 429
GZIP_MIN_BYTES = 1024  # smaller bodies go out as they are: gzip's own bytes would eat the gain
GZIP_LEVEL = 4  # within ~5% of level 6's size on large JSON, a third of its time (issue 196)
CAPTURE_SAVED = (CREATED, REPLAYED)
THEME_FIELD = "theme"  # the theme the sidebar toggle asks for (issue 165)
LOCALE_FIELD = "locale"  # the language the sidebar switch asks for (issue 170)
LANGUAGE_ACTION = "person.set_locale"  # what the switch runs — the ledger names it too
BACK_FIELD = "next"  # Today's no-JS quick note asks `POST /capture` to come back to `/` (issue 158)
SESSION_MAX_AGE = int(SESSION_IDLE.total_seconds())
LOGIN_NOTICES = ("password_set", "signed_out")  # `?notice=` values the sign-in screen shows
MAX_BODY_BYTES = 1024 * 1024  # the largest console form is a page body — far below this (#32)
# the largest tool call carries one page body (50,000 characters) — 6 bytes each at worst once
# JSON-escaped (`\uXXXX`), about 300 KB; this leaves room for the rest of the call
MCP_MAX_BODY_BYTES = 2 * 1024 * 1024
PAYLOAD_TOO_LARGE = 413
IDEMPOTENCY_HEADER = "idempotency-key"  # `POST /capture` retries (ADR-022)
JSON_TYPE = "application/json"
FORM_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")
UNKNOWN_VERSION = "unknown"  # `app_version()` when Atrium is not installed — not shown (issue 174)
STARTUP_FAILURE = 3  # uvicorn's exit code when the server never started
ACCESS_LOGGER = "uvicorn.access"
# `/invite/<token>`, the consent screen's `?request=<id>`, both inside an encoded `next`, and the
# task feed's `/feeds/<token>/` (ADR-023)
_LINK_TOKENS = re.compile(
    r"(/invite/|invite%2F|[?&]request=|request%3D|/feeds/|feeds%2F)[A-Za-z0-9_-]+", re.I
)
_REDACTED = r"\1[redacted]"

Endpoint = Callable[[Request], Awaitable[Response]]


@dataclass(frozen=True, slots=True)
class ConsoleSettings:
    company_name: str
    base_url: str
    default_locale: str
    version: str
    type_routes: Mapping[str, str] = field(default_factory=dict)  # switched-on type → "/<route>"
    theme: str = DEFAULT_THEME  # `[console] theme` — what public screens use (issue 165)
    commit: str | None = None  # the checkout's HEAD, read once at start-up (issue 174)

    @property
    def https(self) -> bool:
        return urlsplit(self.base_url).scheme == "https"


class Console:
    """Holds what the endpoints need; `app()` builds the ASGI application."""

    def __init__(
        self,
        settings: ConsoleSettings,
        renderer: Renderer,
        auth: Authenticator,
        accounts: Accounts | None = None,
        mcp: McpEndpoint | None = None,
        entities: EntityPages | None = None,
        activity: ActivityPages | None = None,
        tasks: TaskPages | None = None,
        wiki: PagePages | None = None,
        oauth: OAuthGrants | None = None,
        docs: DocsLibrary | None = None,
        system: SystemStatus | None = None,
        connections: ConnectionPages | None = None,
        capture: CaptureDesk | None = None,
        extensions: ExtensionScreens | None = None,
        today: TodayPages | None = None,
        memory_map: MapPages | None = None,
        devices: DeviceMarks | None = None,
        links: LinkPages | None = None,
        feed: FeedDesk | None = None,
    ) -> None:
        self.settings = settings
        self.renderer = renderer
        self.auth = auth
        self.accounts = accounts
        self.mcp = mcp
        self.entities = entities
        self.activity = activity
        self.tasks = tasks
        self.wiki = wiki
        self.oauth = oauth  # the consent screen's store — only when `[mcp] oauth` is on
        self.docs = docs  # the project docs — only when `[docs] enabled` (issue #49)
        self.system = system  # Settings > System — only with a data folder (#89)
        self.connections = connections  # Settings > Connections — with the token stores (issue 124)
        self.capture_desk = capture  # `POST /capture` — only with `[capture] inbox` (ADR-022)
        self.feed_desk = feed  # `GET /feeds/<token>/tasks.ics` — with the service (ADR-023)
        self.extensions = extensions or ExtensionScreens()  # extension routes and menu (issue 148)
        self.today = today  # Home's Today blocks (SCR-001 · issue 158) — with the service
        self.memory_map = memory_map  # `/map` and `/map/data` (SCR-003 · issue 163) — with it too
        self.links = links  # `/links` (SCR-078 · issue 221) — with the service too
        self.devices = devices  # the device mark the sign-in limit trusts (issue 199)
        self.forwarding = ForwardingWatch()  # unused proxy headers are logged (issue 199)
        self.ledger = ledger(self.extensions.routes)  # REQ-010: the core's routes and theirs
        cookieless = (Access.BEARER, Access.OAUTH)  # clients, not browsers: no CSRF cookie
        self.bearer_paths = frozenset(r.path for r in self.ledger if r.access in cookieless)
        # `/capture` serves devices (Bearer — no CSRF cookie) and the web screen (session — CSRF).
        self.capture_paths = frozenset(r.path for r in self.ledger if r.access is Access.CAPTURE)
        self.mcp_paths = frozenset(r.path for r in self.ledger if r.access is Access.BEARER)
        self.headers = security_headers(settings.https)
        built = [
            r
            for r in self.ledger
            if (activity is not None or r not in ACTIVITY_ROUTES)
            and (memory_map is not None or r not in MAP_ROUTES)
            and (links is not None or r not in LINKS_ROUTES)
            and (docs is not None or r not in DOCS_ROUTES)
            and (system is not None or r not in SYSTEM_ROUTES)
            and (connections is not None or r not in CONNECTION_ROUTES)
            and (tasks is not None or r not in TASK_ROUTES)
        ]
        fixed = frozenset(
            r.path
            for r in built
            if r.access is Access.SESSION and "GET" in r.methods and "{" not in r.path
        )
        self.screens = fixed | (entities.paths if entities is not None else frozenset())

    # -- context ----------------------------------------------------------------------------------

    def cookieless(self, request: Request) -> bool:
        """A client, not a browser: `/mcp` · OAuth · the task feed, and `/capture` with a Bearer
        header."""
        path = request.url.path
        if path in self.bearer_paths or path.startswith(FEED_PREFIX):
            return True
        return path in self.capture_paths and "authorization" in request.headers

    def locale(self, request: Request, viewer: Viewer | None) -> str:
        if viewer is not None:
            return choose_locale(viewer.locale, self.settings.default_locale)
        accepted = parse_accept_language(request.headers.get("accept-language"))
        return choose_locale(None, self.settings.default_locale, accepted)

    def page(
        self, request: Request, template: str, status: int = 200, **extra: Any
    ) -> HTMLResponse:
        """Render a shell page for the signed-in viewer."""
        viewer: Viewer = request.state.viewer
        ctx = NavContext(
            type_routes=self.settings.type_routes,
            screens=self.screens,
            sidebar=self.extensions.sidebar,
        )
        if self.activity is not None:
            waiting = review_badge(self.activity, viewer, extra)
            ctx = replace(ctx, badges={"review": waiting} if waiting else None)
        sidebar = build_sidebar(ctx, viewer, request.url.path)
        locale = self.locale(request, viewer)
        context = {
            "locale": locale,
            "language": self._language_switch(locale),
            "viewer": viewer,
            "theme": viewer.theme,
            "company": self.settings.company_name,
            "sidebar": sidebar,
            "page_title_key": page_title_key(sidebar),
            "nav_rail": request.cookies.get(NAV_COOKIE) == NAV_RAIL,
            "csrf_field": CSRF_FIELD,
            "csrf_token": viewer.csrf or request.state.csrf,
            "current_path": request.url.path,
            "capture_path": CAPTURE_PATH if self.capture_desk is not None else None,
            "build": self._build_line(),
            **extra,
        }
        html = self.renderer.render(template, context)
        return HTMLResponse(html, status_code=status, headers={"Cache-Control": "no-store"})

    def _build_line(self) -> dict[str, str | None] | None:
        """The signed-in shell's build line (issue 174): the version when it is known and, when the
        checkout's HEAD was read at start-up, the short commit (the full one is the title). None
        when neither is known. Not on public pages."""
        version = self.settings.version if self.settings.version != UNKNOWN_VERSION else None
        commit = self.settings.commit
        if version is None and commit is None:
            return None
        return {
            "version": version,
            "short": short_commit(commit) if commit else None,
            "commit": commit,
        }

    def _language_switch(self, locale: str) -> dict[str, str] | None:
        """What the sidebar's language switch offers (issue 170): the next shipped locale, its own
        name (in that language) and a fresh idempotency key for the form. None without the service
        — the code is then shown as plain text."""
        if self.entities is None:
            return None
        target = (
            LOCALES[(LOCALES.index(locale) + 1) % len(LOCALES)] if locale in LOCALES else locale
        )
        return {
            "path": LANGUAGE_PATH,
            "target": target,
            "target_name": self.renderer.catalog.text(target, "locale.name"),
            "cmd": uuid4().hex,
        }

    def error(self, request: Request, status: int) -> HTMLResponse:
        """SCR-093 — a page outside the shell, so it does not show the sidebar to strangers."""
        viewer = getattr(request.state, "viewer", None)
        context = {
            "locale": self.locale(request, viewer),
            "theme": viewer.theme if viewer else self.settings.theme,
            "status": status,
            "home": _sign_in_link(request) if status == UNAUTHORIZED else HOME_PATH,
        }
        html = self.renderer.render("error.html", context)
        headers = {**self.headers, "Cache-Control": "no-store"}
        return HTMLResponse(html, status_code=status, headers=headers)

    # -- gates ------------------------------------------------------------------------------------

    async def _csrf_ok(self, request: Request, viewer: Viewer | None) -> bool:
        """A session-bound token once signed in, the double-submit cookie before (ADR-006 ③)."""
        sent = request.headers.get(CSRF_HEADER)
        if sent is None:
            form = await request.form()
            value = form.get(CSRF_FIELD)
            sent = value if isinstance(value, str) else None
        expected = viewer.csrf if viewer is not None and viewer.csrf else None
        return csrf_matches(expected or request.cookies.get(CSRF_COOKIE), sent)

    def guard(self, spec: RouteSpec, endpoint: Endpoint) -> Endpoint:
        """Wrap `endpoint` with the checks `spec` declares. Bearer routes check their own token."""

        async def guarded(request: Request) -> Response:
            request.state.viewer = None
            if spec.access is Access.SESSION:
                viewer = self.auth(request.cookies)
                if viewer is None:
                    return self.error(request, 401)
                request.state.viewer = viewer
            unsafe = spec.needs_csrf and request.method not in SAFE_METHODS
            if unsafe and not await self._csrf_ok(request, request.state.viewer):
                return self.error(request, 403)
            response = await endpoint(request)
            viewer = request.state.viewer
            if viewer is not None and viewer.csrf and spec.name != "logout":
                self._set_session(response, request.cookies[SESSION_COOKIE])  # idle clock restarts
                self._mark_device(request, response, viewer.id)
            return response

        return guarded

    # -- sign in · invite · sign out (SCR-090 · SCR-091) -----------------------------------------

    def _set_session(self, response: Response, token: str) -> None:
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=self.settings.https,
        )

    def _mark_device(self, request: Request, response: Response, person_id: str) -> None:
        """Give the browser the device mark of its member unless it has it — a browser that was
        signed in before the mark existed gets it on its next visit (issue 199)."""
        if self.devices is None:
            return
        if self.devices.member(request.cookies.get(DEVICE_COOKIE)) == person_id:
            return
        response.set_cookie(
            DEVICE_COOKIE,
            self.devices.mark(person_id),
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=self.settings.https,
        )

    def _known_device(self, request: Request, accounts: Accounts, email: str) -> bool:
        """Whether the browser's device mark is of the member who has this email."""
        if self.devices is None:
            return False
        person_id = self.devices.member(request.cookies.get(DEVICE_COOKIE))
        member = accounts.members.by_id(person_id) if person_id else None
        if member is None or not member.email:
            return False
        return normalize_email(member.email) == normalize_email(email)

    def _public_locale(self, request: Request, chosen: object = None) -> str:
        lang = chosen if isinstance(chosen, str) else request.query_params.get("lang")
        if lang in LOCALES:
            return str(lang)
        return self.locale(request, None)

    def auth_page(
        self, request: Request, template: str, status: int = 200, **extra: Any
    ) -> HTMLResponse:
        """A screen outside the shell for people who are not signed in."""
        context = {
            "locale": extra.pop("locale", None) or self._public_locale(request),
            "theme": extra.pop("theme", None) or self.settings.theme,
            "company": self.settings.company_name,
            "csrf_field": CSRF_FIELD,
            "csrf_token": request.state.csrf,
            "action": request.url.path,
            "min_length": MIN_PASSWORD_LENGTH,
            "error": None,
            **extra,
        }
        html = self.renderer.render(template, context)
        return HTMLResponse(html, status_code=status, headers={"Cache-Control": "no-store"})

    async def login(self, request: Request) -> Response:
        if self.accounts is None:
            return self.error(request, 404)
        if request.method == "POST":
            return await self._sign_in(request, self.accounts)
        target = _next_target(request.query_params.get("next"))
        if self.auth(request.cookies) is not None:
            return RedirectResponse(target, status_code=SEE_OTHER)
        notice = request.query_params.get("notice")
        return self.auth_page(
            request,
            "login.html",
            next=target,
            email="",
            notice=notice if notice in LOGIN_NOTICES else None,
        )

    async def _sign_in(self, request: Request, accounts: Accounts) -> Response:
        form = await request.form()
        email, password = _field(form, "email"), _field(form, "password")
        target = _next_target(_field(form, "next"))
        ip = request.client.host if request.client else None
        known = self._known_device(request, accounts, email)
        result = await accounts.sign_in_async(email, password, ip, known)
        if result.outcome is SignInOutcome.OK and result.token is not None:
            response = RedirectResponse(target, status_code=SEE_OTHER)
            self._set_session(response, result.token)
            if result.member is not None:
                self._mark_device(request, response, result.member.id)
            return response
        limited = result.outcome is SignInOutcome.LIMITED
        return self.auth_page(
            request,
            "login.html",
            status=TOO_MANY if limited else UNAUTHORIZED,
            locale=self._public_locale(request, form.get("lang")),
            next=target,
            email=email.strip(),
            notice=None,
            error="auth.limited" if limited else "auth.wrong",
        )

    async def invite(self, request: Request) -> Response:
        if self.accounts is None:
            return self.error(request, 404)
        token = str(request.path_params["token"])
        link = self.accounts.open_link(token)
        if link is None:
            return self.auth_page(request, "invite.html", status=GONE, link=None)
        if request.method == "GET":
            return self.auth_page(request, "invite.html", link=link)
        form = await request.form()
        locale = self._public_locale(request, form.get("lang"))
        password = _field(form, "password")
        error = None
        if password != _field(form, "confirm"):
            error = "password.mismatch"
        else:
            try:
                if self.accounts.redeem_link(token, password) is None:
                    return self.auth_page(request, "invite.html", status=GONE, link=None)
            except PasswordError as exc:
                error = f"password.{exc.code}"
        if error is not None:
            return self.auth_page(
                request, "invite.html", status=BAD_REQUEST, locale=locale, link=link, error=error
            )
        response = RedirectResponse(f"{LOGIN_PATH}?notice=password_set", status_code=SEE_OTHER)
        # the link proves the account: this browser may sign in past the account lock (issue 199)
        self._mark_device(request, response, link.member.id)
        return response

    async def logout(self, request: Request) -> Response:
        token = request.cookies.get(SESSION_COOKIE)
        if self.accounts is not None and token:
            self.accounts.sign_out(token)
        response = RedirectResponse(f"{LOGIN_PATH}?notice=signed_out", status_code=SEE_OTHER)
        response.delete_cookie(
            SESSION_COOKIE, httponly=True, samesite="lax", secure=self.settings.https
        )
        return response

    # -- OAuth consent (SCR-092) ------------------------------------------------------------------

    def _consent_page(self, request: Request, status: int = 200, **extra: Any) -> HTMLResponse:
        viewer: Viewer = request.state.viewer
        return self.auth_page(
            request,
            "oauth_consent.html",
            status=status,
            locale=self.locale(request, viewer),
            csrf_token=viewer.csrf or request.state.csrf,
            viewer=viewer,
            theme=viewer.theme,
            **{"elsewhere": False, **extra},
        )

    async def oauth_consent(self, request: Request) -> Response:
        """The member allows an MCP client, choosing read or read and write, or denies it."""
        if self.oauth is None:
            return self.error(request, 404)
        if request.method == "POST":
            form = await request.form()
            token = _field(form, "request")
            waiting = self.oauth.pending(token) is not None  # answered or expired: 410 below
            if waiting and not _started_here(request, token):
                return self._consent_page(request, status=FORBIDDEN, pending=None, elsewhere=True)
            answer = self._consent_answer(request, token, _field(form, "decision"), form)
            if answer.status_code == SEE_OTHER:
                answer.delete_cookie(
                    consent_cookie(token),
                    path=CONSENT_PATH,
                    httponly=True,
                    samesite="lax",
                    secure=self.settings.https,
                )
            return answer
        token = request.query_params.get("request", "")
        pending = self.oauth.pending(token)
        if pending is None:
            return self._consent_page(request, status=GONE, pending=None)
        if not _started_here(request, token):
            return self._consent_page(request, status=FORBIDDEN, pending=None, elsewhere=True)
        page = self._consent_page(
            request,
            pending=pending,
            request_token=token,
            return_host=urlsplit(pending.request.redirect_uri).netloc,
            registered=relative_time(pending.client_registered_at, stamp(self.oauth.now())),
            scopes=[s.value for s in pending.request.offered()],
        )
        # The answer's 303 leaves for the client's origin; only this page's form may go there.
        origin = redirect_origin(pending.request.redirect_uri)
        if origin is not None:
            page.headers["Content-Security-Policy"] = consent_policy(origin)
        return page

    def _consent_answer(self, request: Request, token: str, decision: str, form: Any) -> Response:
        assert self.oauth is not None  # oauth_consent checked
        viewer: Viewer = request.state.viewer
        issuer = self.mcp.issuer if self.mcp is not None else None
        if decision == "allow":
            scope = _field(form, "scope")
            if scope not in {s.value for s in OAUTH_SCOPES}:
                return self._consent_page(request, status=GONE, pending=None)
            allowed = self.oauth.allow(token, viewer.id, TokenScope(scope))
            if allowed is None:
                return self._consent_page(request, status=GONE, pending=None)
            req, code = allowed
            params = {"code": code, "state": req.state, "iss": issuer}
            return RedirectResponse(with_query(req.redirect_uri, params), status_code=SEE_OTHER)
        denied = self.oauth.deny(token)
        if denied is None:
            return self._consent_page(request, status=GONE, pending=None)
        params = {"error": "access_denied", "state": denied.state, "iss": issuer}
        return RedirectResponse(with_query(denied.redirect_uri, params), status_code=SEE_OTHER)

    # -- project docs (SCR-095 · issue #49) -------------------------------------------------------

    async def docs_hub(self, request: Request) -> Response:
        """`/docs` → the docs list, which links the dashboard pages (issue 198)."""
        if self.docs is None:
            return self.error(request, 404)
        return RedirectResponse(DOCS_DASHBOARD, status_code=SEE_OTHER)

    async def docs_index(self, request: Request) -> Response:
        if self.docs is None:
            return self.error(request, 404)
        return self.page(
            request,
            "docs_index.html",
            dashboard=self.docs.dashboard_pages(),
            official=self.docs.entries(OFFICIAL),
            decisions=self.docs.entries(DECISIONS),
        )

    async def docs_derived(self, request: Request) -> Response:
        """A dashboard file, inert (issue 198): no script of the repository's docs runs on the
        console's origin. The script hub's address leads to the docs list instead."""
        if self.docs is None:
            return self.error(request, 404)
        relative = str(request.path_params["path"])
        if relative in ("", HUB_INDEX):
            return RedirectResponse(DOCS_DASHBOARD, status_code=SEE_OTHER)
        found = self.docs.asset(relative)
        if found is None:
            return self.error(request, 404)
        headers = {**DOCS_INERT_HEADERS, "Cache-Control": "no-store"}
        return Response(found.body, media_type=found.media_type, headers=headers)

    def _doc_page(self, request: Request, folder: str) -> Response:
        found = self.docs.doc(folder, str(request.path_params["name"])) if self.docs else None
        if found is None:
            return self.error(request, 404)
        return self.page(request, "docs_page.html", doc=found, hub=DOCS_DASHBOARD)

    async def docs_official(self, request: Request) -> Response:
        return self._doc_page(request, OFFICIAL)

    async def docs_decisions(self, request: Request) -> Response:
        return self._doc_page(request, DECISIONS)

    # -- Settings > System (SCR-064 · #89) --------------------------------------------------------

    async def settings_system(self, request: Request) -> Response:
        if self.system is None:
            return self.error(request, 404)
        if not request.state.viewer.is_admin:
            return self.error(request, 403)
        return self.page(
            request,
            "settings_system.html",
            backup_rows=self.system.rows(),
            fresh_hours=self.system.fresh_hours,
        )

    # -- Settings > Connections (SCR-061 · issue 124) ---------------------------------------------

    async def settings_connections(self, request: Request) -> Response:
        if self.connections is None:
            return self.error(request, 404)
        page = self._page_request(request, "settings_connections", {})
        return self._draw(request, self.connections.page(page))

    async def connection_sensitive_read(self, request: Request) -> Response:
        """An admin turns one connection's sensitive read switch — the service checks the role."""
        if self.connections is None:
            return self.error(request, 404)
        form = await request.form()
        sent = {k: v for k, v in form.multi_items() if isinstance(v, str)}
        spec = next(r for r in CONNECTION_ROUTES if r.name == "connection_sensitive_read")
        page = self._page_request(request, spec.name, sent, spec.action)
        return self._draw(request, self.connections.set_switch(page))

    async def sensitive_calendars(self, request: Request) -> Response:
        """An admin sets the sensitive calendars (issue 243) — the service checks the role."""
        if self.connections is None:
            return self.error(request, 404)
        form = await request.form()
        sent = {k: v for k, v in form.multi_items() if isinstance(v, str)}
        spec = next(r for r in CONNECTION_ROUTES if r.name == "sensitive_calendars")
        page = self._page_request(request, spec.name, sent, spec.action)
        return self._draw(request, self.connections.set_calendars(page))

    # -- capture (ADR-022 · REQ-113) --------------------------------------------------------------

    async def capture(self, request: Request) -> Response:
        """A note into the inbox page — from a `capture` token or a signed-in member (+ CSRF)."""
        if request.method in SAFE_METHODS:  # GET (and HEAD): the screen, never a capture
            return self.capture_screen(request)
        desk = self.capture_desk
        if desk is None:
            return JSONResponse({"error": "capture_disabled"}, status_code=404)
        who = await self._capturer(request, desk)
        if isinstance(who, CaptureAnswer):
            return _capture_response(who)
        fields = await _capture_fields(request)
        if fields is None:
            return JSONResponse({"error": "invalid", "field": "body"}, status_code=BAD_REQUEST)
        answer = desk.capture(who, fields, request.headers.get(IDEMPOTENCY_HEADER))
        home_form = request.state.viewer is not None and _form_back_home(request, fields)
        response = _back_home(answer) if home_form else _capture_response(answer)
        viewer = request.state.viewer
        if viewer is not None and viewer.csrf:
            self._set_session(response, request.cookies[SESSION_COOKIE])  # idle clock restarts
        return response

    def capture_screen(self, request: Request) -> Response:
        """SCR-096 — one field and Save (issue 134). The page asks nothing more of the server
        before the field is usable; `capture.js` posts the note. A stranger signs in and comes back
        here — unless capture is off, when the path looks like any other a stranger cannot see."""
        viewer = self.auth(request.cookies)
        request.state.viewer = viewer
        if viewer is None:
            if self.capture_desk is None:
                return self.error(request, UNAUTHORIZED)
            return RedirectResponse(_sign_in_link(request), status_code=SEE_OTHER)
        if self.capture_desk is None:
            return self.error(request, 404)
        context = {
            "locale": self.locale(request, viewer),
            "theme": viewer.theme,
            "company": self.settings.company_name,
            "csrf_field": CSRF_FIELD,
            "csrf_token": viewer.csrf or request.state.csrf,
            "secret_kinds": SCREEN_SECRET_KINDS,
            "sign_in": _sign_in_link(request),
        }
        html = self.renderer.render("capture.html", context)
        response = HTMLResponse(html, headers={"Cache-Control": "no-store"})
        if viewer.csrf:
            self._set_session(response, request.cookies[SESSION_COOKIE])  # idle clock restarts
        return response

    async def _capturer(self, request: Request, desk: CaptureDesk) -> Capturer | CaptureAnswer:
        """A Bearer header decides alone; without one, the session and its CSRF token."""
        request.state.viewer = None
        header = request.headers.get("authorization")
        if header is not None:
            scheme, _, token = header.partition(" ")
            if scheme.lower() != "bearer" or not token.strip():
                return UNAUTHORIZED_ANSWER
            return desk.bearer(token.strip())
        viewer = self.auth(request.cookies)
        if viewer is None:
            return UNAUTHORIZED_ANSWER
        request.state.viewer = viewer
        if not await self._csrf_ok(request, viewer):
            return CaptureAnswer(403, {"error": "csrf"})
        return desk.member(viewer.id, viewer.locale, request.cookies.get(SESSION_COOKIE))

    # -- the task feed (ADR-023) ------------------------------------------------------------------

    async def feed(self, request: Request) -> Response:
        """The `feed` token's calendar — or the same 404 for anything else, with no
        `WWW-Authenticate`: the address is the only credential."""
        request.state.viewer = None
        desk = self.feed_desk
        token = str(request.path_params.get("token", ""))
        answer = desk.answer(token) if desk is not None and token else None
        return _feed_response(answer or NOT_FOUND_ANSWER)

    # -- endpoints --------------------------------------------------------------------------------

    async def healthz(self, _request: Request) -> Response:
        return JSONResponse({"status": "ok"})  # no version for strangers (issue #32)

    async def home(self, request: Request) -> Response:
        """SCR-001 Today (issue 158) — with the service; Review stays at `/review`."""
        if self.today is None:
            return self.page(request, "home.html")
        return self._draw(request, self.today.page(self._page_request(request, "home", {})))

    async def map_screen(self, request: Request) -> Response:
        """SCR-003 the memory map (issue 163) — the area list without JS, the canvas with it."""
        if self.memory_map is None:
            return self.error(request, 404)
        return self._draw(request, self.memory_map.page(self._page_request(request, "map", {})))

    async def map_data(self, request: Request) -> Response:
        """`graph.overview` as the viewer, with the layout beside it — what `map.js` draws."""
        if self.memory_map is None:
            return self.error(request, 404)
        answer = self.memory_map.data(request.state.viewer)
        return JSONResponse(answer, headers={"Cache-Control": "no-store"})

    async def links_screen(self, request: Request) -> Response:
        """SCR-078 Links (issue 221) — every external reference, grouped by host."""
        if self.links is None:
            return self.error(request, 404)
        return self._draw(request, self.links.page(self._page_request(request, "links", {})))

    async def nav_collapse(self, request: Request) -> Response:
        """No-JS fallback of the collapse button: flip the cookie, then 303 back (ADR-007 ③)."""
        form = await request.form()
        back = form.get("next")
        target = back if isinstance(back, str) and _local_path(back) else HOME_PATH
        response = RedirectResponse(target, status_code=SEE_OTHER)
        rail = request.cookies.get(NAV_COOKIE) != NAV_RAIL
        response.set_cookie(
            NAV_COOKIE,
            NAV_RAIL if rail else "",
            max_age=COOKIE_MAX_AGE if rail else 0,
            httponly=False,  # console.js flips it without a round trip
            samesite="lax",
            secure=self.settings.https,
        )
        return response

    async def nav_theme(self, request: Request) -> Response:
        """The sidebar's theme toggle (issue 165): keep the member's choice in `user_prefs` — screen
        state, not company data, so no commit and no activity — then 303 back to the same-site path
        the form came from (anything else goes home). `console.js` posts it without following the
        redirect and switches the page in place."""
        service = self.entities.service if self.entities is not None else None
        if service is None:
            return self.error(request, 404)
        form = await request.form()
        chosen, back = form.get(THEME_FIELD), form.get(BACK_FIELD)
        if isinstance(chosen, str) and chosen in THEMES:
            service.set_user_pref(request.state.viewer.id, THEME_PREF, chosen)
        target = back if isinstance(back, str) and _local_path(back) else HOME_PATH
        return RedirectResponse(target, status_code=SEE_OTHER)

    async def nav_language(self, request: Request) -> Response:
        """The sidebar's language switch (issue 170): `person.set_locale` on the member's own
        record — the one store of their language — then 303 back to the same-site path the form
        came from (anything else goes home). A locale the console does not ship, or a refusal
        (the same language again, say), writes nothing and still goes back."""
        service = self.entities.service if self.entities is not None else None
        if service is None:
            return self.error(request, 404)
        form = await request.form()
        chosen, back = form.get(LOCALE_FIELD), form.get(BACK_FIELD)
        if isinstance(chosen, str) and chosen in LOCALES:
            viewer: Viewer = request.state.viewer
            sent = {k: v for k, v in form.items() if isinstance(v, str)}
            command = Command(
                cmd=form_cmd(sent),
                action=LANGUAGE_ACTION,
                actor=viewer.id,
                via=Via.WEB,
                target=viewer.id,
                args={LOCALE_FIELD: chosen},
            )
            with suppress(Rejected):
                service.apply(command)
        target = back if isinstance(back, str) and _local_path(back) else HOME_PATH
        return RedirectResponse(target, status_code=SEE_OTHER)

    def _page_request(
        self,
        request: Request,
        route: str,
        form: dict[str, str],
        action: str | None = None,
        lists: dict[str, tuple[str, ...]] | None = None,
    ) -> PageRequest:
        return PageRequest(
            route=route,
            method=request.method,
            path={k: str(v) for k, v in request.path_params.items()},
            query=dict(request.query_params),
            form=form,
            viewer=request.state.viewer,
            action=action,
            lists=lists or {},
        )

    def _draw(self, request: Request, outcome: Outcome) -> Response:
        if isinstance(outcome, Redirect):
            return RedirectResponse(outcome.url, status_code=SEE_OTHER)
        if isinstance(outcome, Render):
            return self.page(request, outcome.template, outcome.status, **outcome.context)
        return self.error(request, 404)

    def _flow(self, spec: RouteSpec) -> TaskPages | PagePages | None:
        """The work-flow screens that answer one of their own routes (Tasks · Pages)."""
        if spec in TASK_ROUTES:
            return self.tasks
        return self.wiki if spec in PAGE_ROUTES else None

    def _pages_endpoint(self, spec: RouteSpec) -> Endpoint:
        """A type screen or an Activity screen: hand the request over, draw or redirect."""

        async def endpoint(request: Request) -> Response:
            pages: ActivityPages | EntityPages | None = (
                self.activity if spec in ACTIVITY_ROUTES else self.entities
            )
            flow = self._flow(spec)
            if pages is None or (spec in FLOW_ROUTES and flow is None):
                return self.error(request, 404)
            form: dict[str, str] = {}
            lists: dict[str, tuple[str, ...]] = {}
            if request.method == "POST":
                submitted = await request.form()
                pairs = [(k, v) for k, v in submitted.multi_items() if isinstance(v, str)]
                form = dict(pairs)
                for key, value in pairs:
                    lists[key] = (*lists.get(key, ()), value)
            page = self._page_request(request, spec.name, form, spec.action, lists)
            if flow is not None:
                return self._draw(request, flow.handle_route(page))
            return self._draw(request, pages.handle(page))

        return endpoint

    def _extension_endpoint(self, spec: RouteSpec) -> Endpoint:
        """An extension route (issue 148): its endpoint sees only a `ScreenRequest`."""
        handler = self.extensions.endpoints[spec.name]
        service = self.entities.service if self.entities is not None else None

        async def endpoint(request: Request) -> Response:
            viewer: Viewer = request.state.viewer
            screen = ScreenRequest(
                viewer,
                self.locale(request, viewer),
                {k: str(v) for k, v in request.path_params.items()},
                dict(request.query_params),
                service,
            )
            try:
                answer = handler(screen)
            except Rejected:
                return self.error(request, 404)
            return self._draw(request, outcome(answer))

        return endpoint

    # -- assembly ---------------------------------------------------------------------------------

    def routes(self) -> list[BaseRoute]:
        endpoints: dict[str, Endpoint] = {
            "healthz": self.healthz,
            "home": self.home,
            "map": self.map_screen,
            "map_data": self.map_data,
            "links": self.links_screen,
            "nav_collapse": self.nav_collapse,
            "nav_theme": self.nav_theme,
            "nav_language": self.nav_language,
            "login": self.login,
            "invite": self.invite,
            "logout": self.logout,
            "oauth_consent": self.oauth_consent,
            "docs": self.docs_hub,
            "docs_index": self.docs_index,
            "docs_derived": self.docs_derived,
            "docs_official": self.docs_official,
            "docs_decisions": self.docs_decisions,
            "settings_system": self.settings_system,
            "settings_connections": self.settings_connections,
            "connection_sensitive_read": self.connection_sensitive_read,
            "sensitive_calendars": self.sensitive_calendars,
        }
        built: list[BaseRoute] = []
        for spec in self.ledger:
            if spec.path == STATIC_PREFIX:
                static = _VersionedStatic(self.renderer.assets)
                built.append(Mount(STATIC_PREFIX, static, name="static"))
                continue
            if spec.access is Access.BEARER:
                built.append(self._bearer_route(spec))
                continue
            if spec.access is Access.OAUTH:
                built.append(self._oauth_route(spec))
                continue
            if spec.access is Access.FEED:
                built.append(Route(spec.path, self.feed, methods=["GET"], name=spec.name))
                continue
            if spec.access is Access.CAPTURE:
                methods = sorted(spec.methods)
                built.append(Route(spec.path, self.capture, methods=methods, name=spec.name))
                continue
            paged = spec in TYPE_ROUTES or spec in ACTIVITY_ROUTES or spec in FLOW_ROUTES
            if spec in self.extensions.routes:
                handler = self._extension_endpoint(spec)
            else:
                handler = self._pages_endpoint(spec) if paged else endpoints[spec.name]
            endpoint = self.guard(spec, handler)
            built.append(Route(spec.path, endpoint, methods=sorted(spec.methods), name=spec.name))
        return built

    def _bearer_route(self, spec: RouteSpec) -> Route:
        methods = sorted(spec.methods)
        if self.mcp is None:
            return Route(spec.path, _mcp_off, methods=methods, name=spec.name)
        return Route(spec.path, self.mcp.app, methods=methods, name=spec.name)

    def _oauth_route(self, spec: RouteSpec) -> Route:
        methods = sorted(spec.methods)
        endpoint = self.mcp.oauth.get(spec.path) if self.mcp is not None else None
        if endpoint is None or self.oauth is None:
            return Route(spec.path, _oauth_off, methods=methods, name=spec.name)
        return Route(spec.path, endpoint, methods=methods, name=spec.name)

    @asynccontextmanager
    async def _lifespan(self, _app: Starlette) -> AsyncIterator[None]:
        if self.mcp is None:
            yield
            return
        async with self.mcp.lifespan():
            yield

    async def _http_error(self, request: Request, exc: Exception) -> Response:
        status = exc.status_code if isinstance(exc, HTTPException) else 500
        if status not in ERROR_STATUSES:
            status = 500
        hidden = status in (404, 405) and getattr(request.state, "viewer", None) is None
        if hidden:
            # No route matched, so no gate ran: find the viewer here, so a member's error screen
            # is drawn in their own theme and language (issue 165), and a stranger's is a 401.
            request.state.viewer = self.auth(request.cookies)
            if request.state.viewer is None:
                status = 401
        return self.error(request, status)

    async def _server_error(self, request: Request, _exc: Exception) -> Response:
        return self.error(request, 500)

    def app(self) -> Starlette:
        return Starlette(
            routes=self.routes(),
            middleware=[
                Middleware(_BodyLimit, console=self),
                Middleware(_ShellMiddleware, console=self),
                Middleware(_Compressed, console=self),  # inside: sees each whole body and its size
            ],
            exception_handlers={HTTPException: self._http_error, 500: self._server_error},
            lifespan=self._lifespan,
        )


class _VersionedStatic(StaticFiles):
    """`static/` with a cache header (issue 137): a year, immutable, for the file's current `?v=`
    — the URL the templates link; `no-cache` for any other request, which revalidates (ETag)."""

    def __init__(self, assets: StaticAssets) -> None:
        super().__init__(directory=assets.directory)
        self.assets = assets

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        policy = self.assets.cache_control(path, scope.get("query_string", b""))
        response.headers["Cache-Control"] = policy
        return response


class _ShellMiddleware(BaseHTTPMiddleware):
    """Security headers on every response and a CSRF cookie for every browser."""

    def __init__(self, app: Any, console: Console) -> None:
        super().__init__(app)
        self.console = console

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        client = request.client.host if request.client else None
        self.console.forwarding.check(request.headers, client)
        existing = request.cookies.get(CSRF_COOKIE)
        request.state.csrf = existing or new_csrf_token()
        response = await call_next(request)
        for name, value in self.console.headers.items():
            response.headers.setdefault(name, value)
        if not existing and not self.console.cookieless(request):
            response.set_cookie(
                CSRF_COOKIE,
                request.state.csrf,
                httponly=True,
                samesite="lax",
                secure=self.console.settings.https,
            )
        return response


class _Compressed:
    """gzip for the console's HTML and JSON (and static files) when the client accepts it (issue
    196): bodies of `GZIP_MIN_BYTES` or more, with `Vary: Accept-Encoding`. Headers set by the app
    (static files' `Cache-Control` among them) stay as they are. `/mcp` goes out exactly as the
    SDK transport sends it — its JSON and any stream untouched; Starlette's gzip also never touches
    `text/event-stream`, a body that is already encoded, or a partial (206) one."""

    def __init__(self, app: ASGIApp, console: Console) -> None:
        self.app = app
        self.console = console
        self.gzip = GZipMiddleware(app, minimum_size=GZIP_MIN_BYTES, compresslevel=GZIP_LEVEL)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] not in self.console.mcp_paths:
            await self.gzip(scope, receive, send)
            return
        await self.app(scope, receive, send)


class _BodyTooLarge(Exception):
    pass


class _BodyLimit:
    """413 for a body over `MAX_BODY_BYTES` (`MCP_MAX_BODY_BYTES` for `/mcp`), before it is read
    (issue #32 · audit C7). A declared length is checked first; an undeclared one is counted as it
    arrives and stops at the ceiling."""

    def __init__(
        self,
        app: ASGIApp,
        console: Console,
        limit: int = MAX_BODY_BYTES,
        mcp_limit: int = MCP_MAX_BODY_BYTES,
    ) -> None:
        self.app = app
        self.console = console
        self.limit = limit
        self.mcp_limit = mcp_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.mcp_limit if scope["path"] in self.console.mcp_paths else self.limit
        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            await self._refuse(scope, receive, send)
            return
        received, started = 0, False

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLarge
            return message

        async def watched(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, watched)
        except* _BodyTooLarge:  # the shell middleware's task group may wrap it in a group
            if started:
                raise
            await self._refuse(scope, receive, send)

    async def _refuse(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = {**self.console.headers, "Connection": "close"}
        response = PlainTextResponse("Request body too large", PAYLOAD_TOO_LARGE, headers=headers)
        await response(scope, receive, send)


class RedactLinkTokens(logging.Filter):
    """Hide one-time link tokens and consent request ids in uvicorn's access log lines."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) > 2 and isinstance(args[2], str):
            record.args = (*args[:2], _LINK_TOKENS.sub(_REDACTED, args[2]), *args[3:])
        return True


def _redact_access_log() -> None:
    access = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, RedactLinkTokens) for f in access.filters):
        access.addFilter(RedactLinkTokens())


def _form_back_home(request: Request, fields: Mapping[str, object]) -> bool:
    """Today's quick note without JS: a form that asks to come back to Home (issue 158)."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    return kind in FORM_TYPES and fields.get(BACK_FIELD) == HOME_PATH


def _back_home(answer: CaptureAnswer) -> Response:
    """303 to `/` when the note is saved; to `/?note=<problem>` when it is refused."""
    if answer.status in CAPTURE_SAVED:
        return RedirectResponse(HOME_PATH, status_code=SEE_OTHER)
    error = answer.body.get("error")
    if answer.status == UNPROCESSABLE and error == "secret_found":
        problem = "secret"
    elif answer.status in (BAD_REQUEST, UNPROCESSABLE):
        problem = "invalid"
    elif answer.status == TOO_MANY:
        problem = "limit"
    else:
        problem = "failed"
    target = f"{HOME_PATH}?{urlencode({NOTE_FIELD: problem})}"
    return RedirectResponse(target, status_code=SEE_OTHER)


def _feed_response(answer: FeedAnswer) -> Response:
    kind = CALENDAR_TYPE if answer.calendar else "text/plain; charset=utf-8"
    return Response(answer.body, answer.status, dict(answer.headers), media_type=kind)


def _capture_response(answer: CaptureAnswer) -> Response:
    headers = {**answer.headers, "Cache-Control": "no-store"}
    return JSONResponse(answer.body, status_code=answer.status, headers=headers)


async def _capture_fields(request: Request) -> dict[str, object] | None:
    """The fields of a JSON object or a form; None when the body is neither."""
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind == JSON_TYPE:
        try:
            sent = await request.json()
        except (ValueError, RecursionError):  # bad JSON, or nested too deep to parse
            return None
        return dict(sent) if isinstance(sent, dict) else None
    if kind not in FORM_TYPES:
        return None
    form = await request.form()
    return {k: v for k, v in form.multi_items() if isinstance(v, str)}


async def _mcp_off(_request: Request) -> Response:
    return JSONResponse({"error": "mcp_disabled"}, status_code=404)


async def _oauth_off(_request: Request) -> Response:
    return JSONResponse({"error": "oauth_disabled"}, status_code=404)


def _local_path(target: str) -> bool:
    """Only same-site paths — `//host` and `https://…` would make an open redirect."""
    parts = urlsplit(target)
    return target.startswith("/") and not target.startswith("//") and not parts.netloc


def _started_here(request: Request, token: str) -> bool:
    """Whether this browser started the authorization behind `token` — `/authorize` set the
    request's consent cookie in it (`atrium/app/mcp/server.py` `ConsentBinding`)."""
    return bool(token) and consent_cookie(token) in request.cookies


def _field(form: Any, name: str) -> str:
    value = form.get(name)
    return value if isinstance(value, str) else ""


def _next_target(target: object) -> str:
    """Where to go after signing in — a same-site path, never the sign-in screen itself."""
    if isinstance(target, str) and _local_path(target) and not target.startswith(LOGIN_PATH):
        return target
    return HOME_PATH


def _sign_in_link(request: Request) -> str:
    """Sign in, then come back — with the query of a GET (the consent screen's `request`)."""
    path = request.url.path
    if path == HOME_PATH or not _local_path(path):
        return LOGIN_PATH
    query = request.url.query if request.method == "GET" else ""
    target = f"{path}?{query}" if query else path
    return f"{LOGIN_PATH}?{urlencode({'next': target})}"


def server_config(
    app: Starlette, host: str, port: int, trusted_proxies: Sequence[str] = ()
) -> uvicorn.Config:
    """One process, one worker (ADR-007 ①). Forwarded headers count only from `trusted_proxies`
    (`[server] trusted_proxies` — issue 177); none given keeps uvicorn's default, 127.0.0.1 and
    ::1. Behind a container's bridge network every visitor arrives from the bridge gateway, so the
    sign-in limit sees one address until the proxy in front is listed."""
    return uvicorn.Config(
        app,
        host=host,
        port=port,
        workers=1,
        server_header=False,
        proxy_headers=True,
        forwarded_allow_ips=list(trusted_proxies) or None,
    )


def serve(app: Starlette, host: str, port: int, trusted_proxies: Sequence[str] = ()) -> None:
    """Run the console. The access log filter goes on after uvicorn has set up its loggers, which
    happens when the config is made."""
    config = server_config(app, host, port, trusted_proxies)
    _redact_access_log()
    runner = uvicorn.Server(config)
    with suppress(KeyboardInterrupt):  # Ctrl-C stops the server, as `uvicorn.run` does
        runner.run()
    if not runner.started:
        raise SystemExit(STARTUP_FAILURE)
