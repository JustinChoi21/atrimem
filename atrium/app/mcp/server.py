"""The MCP endpoint — the only file that imports the MCP SDK (ADR-010 ① · ARCHITECTURE §9).

`/mcp` serves the SDK's Streamable HTTP transport, stateless with JSON responses, in the console's
process. The SDK's bearer middleware asks `TokenCheck` for every request: a missing, unknown,
revoked or expired token, one whose member is no longer active, a `capture` token (it only saves
notes at `/capture` — ADR-022) or a `feed` token (it only opens the task feed — ADR-023), gets
401 with `WWW-Authenticate: Bearer` (ADR-010 ②). The tool handler reads the token's member from
the request and runs the call through `McpTools` (the catalog projection). On connect the server
sends the workspace's `[mcp] instructions` (ADR-017 ⑤) and one generic sentence that some items
may not be visible on a connection — the same for every connection (ADR-021 ⑧ · #122).

With `[mcp] oauth = true` (ADR-006 ⑤ · I-09) the SDK's authorization server serves the OAuth
endpoints (metadata, dynamic registration, authorize, token, revoke) and the protected resource
metadata, and the 401 names that metadata (`resource_metadata`). `OAuthProvider` is the SDK hook:
it keeps everything in `atrium.core.auth.oauth.OAuthGrants` and sends `/authorize` on to the
console's consent screen (SCR-092). Our policy on top of the SDK: redirect URIs are the Claude
callback or loopback on any port, clients are public (PKCE, no client secret is issued or stored)
and a
`resource` must name this server.

Registration and `/authorize` answer strangers, so what they can make us store is bounded (issue
#32): a client keeps only the metadata fields Atrium uses, within `CLIENT_METADATA_MAX_BYTES`; one
address registers at most `REGISTRATIONS_PER_ADDRESS` clients an hour and nobody registers while
`UNUSED_CLIENT_CAP` clients sit without a connection (`RegistrationGate`, 429); `/authorize` refuses
overlong `state` and `code_challenge` and more than `OPEN_REQUESTS_PER_CLIENT` open requests per
client; and `OAuthSweep` runs housekeeping's OAuth pruning at most every five minutes while those
two endpoints are used. The console caps every OAuth request body at 1 MiB
(atrium/app/web/server.py).
"""

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import mcp_types as types
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import (
    AuthenticatedUser,
    BearerAuthBackend,
    RequireAuthMiddleware,
)
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.server.auth.routes import (
    build_resource_metadata_url,
    create_auth_routes,
    create_protected_resource_routes,
)
from mcp.server.auth.settings import AuthSettings
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from atrium.app.mcp.tools import (
    Caller,
    McpTools,
    ToolDef,
    ToolResult,
    response_text,
    server_instructions,
)
from atrium.core.auth.oauth import (
    ACCESS_PREFIX,
    CLIENT_METADATA_MAX_BYTES,
    OAUTH_SCOPES,
    REQUEST_TTL,
    UNUSED_CLIENT_CAP,
    AuthRequest,
    IssuedTokens,
    LiveToken,
    OAuthGrants,
    client_name,
    consent_cookie,
    request_problem,
    scope_names,
    scope_of,
)
from atrium.core.auth.personal import PersonalTokens
from atrium.core.auth.ratelimit import SlidingWindow
from atrium.core.auth.redirects import redirect_allowed, redirect_matches, same_resource
from atrium.core.auth.sensitive_read import SensitiveRead
from atrium.core.auth.store import stamp
from atrium.core.auth.tokens import token_hash
from atrium.core.contracts.records import AiConnection, JsonValue, TokenScope
from atrium.core.store.housekeeping import prune_oauth_rows

SERVER_NAME = "atrium"  # the code name — the default when no distribution name is given
LOOPBACK_HOSTS = ("127.0.0.1:*", "localhost:*", "[::1]:*")
MCP_PATH = "/mcp"
CONSENT_PATH = "/oauth/authorize"  # SCR-092 — the console draws it (atrium/app/web/server.py)
OAUTH_SCOPE_NAMES = [
    s.value for s in OAUTH_SCOPES
]  # `write` includes `read` (atrium/core/auth/oauth.py)
CLIENT_GRANT_TYPES = frozenset({"authorization_code", "refresh_token"})
PUBLIC_CLIENT = "none"  # token_endpoint_auth_method of a client without a secret (RFC 7591 §2)
REGISTER_PATH = "/register"
AUTHORIZE_PATH = "/authorize"  # the SDK's authorization endpoint
REGISTRATIONS_PER_ADDRESS = 10  # dynamic registrations one address may make per window
REGISTRATION_WINDOW = timedelta(hours=1)
OAUTH_SWEEP_INTERVAL = timedelta(minutes=5)
TOO_MANY_REQUESTS = 429
# Token claims that name the connection and its sensitive read switch for this request (ADR-021).
# `verify_token` runs on every request, so an hour that has passed is off from the next one on.
CONNECTION_CLAIM = "connection"
SENSITIVE_READ_CLAIM = "sensitive_read"
# What a registered client keeps (RFC 7591 §3.2.1 lets the server drop the rest)
KEPT_CLIENT_FIELDS = frozenset(
    {
        "client_id",
        "client_id_issued_at",
        "client_name",
        "redirect_uris",
        "grant_types",
        "response_types",
        "token_endpoint_auth_method",
        "scope",
    }
)


@dataclass(frozen=True, slots=True)
class McpEndpoint:
    """What the console mounts: the ASGI app at `/mcp`, the lifespan that runs its transport and,
    with OAuth on, the SDK's OAuth endpoints by path (the route ledger lists them — REQ-010)."""

    app: ASGIApp
    lifespan: Callable[[], AbstractAsyncContextManager[None]]
    oauth: Mapping[str, ASGIApp] = field(default_factory=dict)
    issuer: str | None = None  # the OAuth issuer, as the metadata spells it (RFC 9207 `iss`)


def oauth_access(token: str, live: LiveToken) -> AccessToken:
    """The SDK's view of a live OAuth access token. `claims["client"]` is what commits record."""
    return AccessToken(
        token=token,
        client_id=live.grant.client_id,
        scopes=list(scope_names(live.scope)),
        expires_at=live.expires_at,
        subject=live.grant.person_id,
        claims={
            "grant_id": live.grant.id,
            "client": live.grant.client_name,
            CONNECTION_CLAIM: live.grant.key,
            SENSITIVE_READ_CLAIM: live.grant.sensitive_read is not SensitiveRead.OFF,
        },
    )


class TokenCheck:
    """The SDK's `TokenVerifier` over personal access tokens (ADR-006 ④) and, with OAuth on, OAuth
    access tokens (ADR-006 ⑤) — told apart by their prefix."""

    def __init__(self, tokens: PersonalTokens, grants: OAuthGrants | None = None) -> None:
        self.tokens = tokens
        self.grants = grants

    async def verify_token(self, token: str) -> AccessToken | None:
        # the request keeps no raw token beyond the header — only its hash
        if self.grants is not None and token.startswith(ACCESS_PREFIX):
            live = self.grants.verify_access(token)
            return None if live is None else oauth_access(token_hash(token), live)
        found = self.tokens.verify(token)
        if found is None or found.scope in (TokenScope.CAPTURE, TokenScope.FEED):
            return None  # each door its own tokens: `/capture` (ADR-022) · the feed (ADR-023)
        return AccessToken(
            token=token_hash(token),
            client_id=found.name,
            scopes=[found.scope.value],
            subject=found.person_id,
            claims={
                "token_id": found.id,
                "client": found.name,
                CONNECTION_CLAIM: found.key,
                SENSITIVE_READ_CLAIM: found.sensitive_read is not SensitiveRead.OFF,
            },
        )


def connection_of(claims: Mapping[str, Any]) -> AiConnection | None:
    """The connection a verified token belongs to, with its switch as `verify_token` found it for
    this request (ADR-021). None when the claims do not name one — such a call never runs."""
    key, reads = claims.get(CONNECTION_CLAIM), claims.get(SENSITIVE_READ_CLAIM)
    if not isinstance(key, str) or not key or not isinstance(reads, bool):
        return None
    return AiConnection(key, reads)


def caller_of(user: object) -> Caller | None:
    """The member, client name, scope and connection behind an authenticated request."""
    if not isinstance(user, AuthenticatedUser):
        return None
    access = user.access_token
    if access.subject is None or not access.scopes:
        return None
    claims = access.claims or {}
    connection = connection_of(claims)
    if connection is None:
        return None
    client = claims.get("client")
    name = client if isinstance(client, str) and client else access.client_id
    return Caller(access.subject, name, scope_of(access.scopes), connection)


# -- OAuth (ADR-006 ⑤) -------------------------------------------------------------------------


class AtriumClient(OAuthClientInformationFull):
    """A registered client whose loopback redirect URIs match on any port (RFC 8252 §7.3)."""

    def validate_redirect_uri(self, redirect_uri: Any) -> Any:  # pydantic's AnyUrl
        if redirect_uri is None:
            return super().validate_redirect_uri(None)
        registered = [str(uri) for uri in self.redirect_uris or ()]
        if not redirect_matches(registered, str(redirect_uri)):
            raise InvalidRedirectUriError(
                f"Redirect URI '{redirect_uri}' not registered for client"
            )
        return redirect_uri


def registration_problem(client: OAuthClientInformationFull) -> str | None:
    """Why Atrium refuses a dynamic registration, or None."""
    for uri in client.redirect_uris or ():
        if not redirect_allowed(str(uri)):
            return f"redirect URI not allowed: {uri}"
    extra = set(client.grant_types) - CLIENT_GRANT_TYPES
    if extra:
        return f"grant types not supported: {', '.join(sorted(extra))}"
    if set(client.response_types) != {"code"}:
        return "response_types must be ['code']"
    return None


def keep_needed_fields(client: OAuthClientInformationFull) -> str:
    """Drop the metadata Atrium does not use from the record the SDK echoes; return what to keep."""
    for name in type(client).model_fields.keys() - KEPT_CLIENT_FIELDS:
        setattr(client, name, None)
    if client.client_name is not None:
        client.client_name = client_name(client.client_name)
    return client.model_dump_json(exclude_none=True)


class OAuthSweep:
    """Housekeeping's OAuth pruning while the server runs, at most once per `interval` (#32)."""

    def __init__(self, grants: OAuthGrants, interval: timedelta = OAUTH_SWEEP_INTERVAL) -> None:
        self.grants = grants
        self.interval = interval
        self._last = grants.now()  # the server pruned everything when it started

    def __call__(self) -> None:
        now = self.grants.now()
        if now - self._last < self.interval:
            return
        self._last = now
        prune_oauth_rows(self.grants.conn, stamp(now))


class RegistrationGate:
    """In front of the SDK's `/register`: each POST counts against its address, and nobody
    registers while `UNUSED_CLIENT_CAP` clients sit without a connection. Either answers 429 before
    the body is read."""

    def __init__(self, app: ASGIApp, grants: OAuthGrants, sweep: Callable[[], None]) -> None:
        self.app = app
        self.grants = grants
        self.sweep = sweep
        self.recent = SlidingWindow(grants.now, REGISTRATION_WINDOW)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)  # CORS preflight
            return
        client = scope.get("client")
        address = str(client[0]) if client else ""
        self.sweep()
        crowded = self.grants.unused_clients() >= UNUSED_CLIENT_CAP
        if crowded or self.recent.count(address) >= REGISTRATIONS_PER_ADDRESS:
            refused = JSONResponse(
                {"error": "too_many_requests", "error_description": "try registering later"},
                status_code=TOO_MANY_REQUESTS,
                headers={"Retry-After": str(int(REGISTRATION_WINDOW.total_seconds()))},
            )
            await refused(scope, receive, send)
            return
        self.recent.add(address)
        await self.app(scope, receive, send)


class ConsentBinding:
    """Behind the SDK's `/authorize`: the redirect to the consent screen also sets the request's
    consent cookie (`consent_cookie`) in this browser — only for that path, `HttpOnly`,
    `SameSite=Lax`, `Secure` on https, for as long as the request lives (`REQUEST_TTL`)."""

    def __init__(self, app: ASGIApp, consent_url: str, https: bool) -> None:
        self.app = app
        self.consent_path = urlsplit(consent_url).path
        self.https = https

    def cookie(self, location: str) -> bytes | None:
        """The `Set-Cookie` value for a redirect to the consent screen, None for any other."""
        parts = urlsplit(location)
        token = parse_qs(parts.query).get("request", [""])[0]
        if parts.path != self.consent_path or not token:
            return None
        attributes = [
            f"{consent_cookie(token)}=1",
            f"Max-Age={int(REQUEST_TTL.total_seconds())}",
            f"Path={self.consent_path}",
            "HttpOnly",
            "SameSite=Lax",
        ]
        if self.https:
            attributes.append("Secure")
        return "; ".join(attributes).encode("latin-1")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def bind(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                location = next((v for k, v in headers if k.lower() == b"location"), None)
                cookie = None if location is None else self.cookie(location.decode("latin-1"))
                if cookie is not None:
                    message = {**message, "headers": [*headers, (b"set-cookie", cookie)]}
            await send(message)

        await self.app(scope, receive, bind)


def oauth_token(issued: IssuedTokens) -> OAuthToken:
    return OAuthToken(
        access_token=issued.access,
        expires_in=issued.expires_in,
        scope=" ".join(scope_names(issued.scope)),
        refresh_token=issued.refresh,
    )


class OAuthProvider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    """The SDK's authorization-server hook over `OAuthGrants`. The SDK has already checked the
    protocol (client, redirect URI, PKCE S256, code expiry) when it calls these."""

    def __init__(
        self,
        grants: OAuthGrants,
        consent_url: str,
        resource_url: str,
        sweep: Callable[[], None] | None = None,
    ) -> None:
        self.grants = grants
        self.consent_url = consent_url
        self.resource_url = resource_url
        self.sweep = sweep

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        metadata = self.grants.client_metadata(client_id)
        return None if metadata is None else AtriumClient.model_validate_json(metadata)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        problem = registration_problem(client_info)
        if problem is not None:
            if problem.startswith("redirect"):
                raise RegistrationError("invalid_redirect_uri", problem)
            raise RegistrationError("invalid_client_metadata", problem)
        # A public client (RFC 7591 §3.2.1 lets the server replace requested values): PKCE stands in
        # for a client secret, so none is issued and none is stored (REQ-009). The SDK answers the
        # registration with this same record.
        client_info.token_endpoint_auth_method = PUBLIC_CLIENT
        client_info.client_secret = None
        client_info.client_secret_expires_at = None
        metadata = keep_needed_fields(client_info)
        if len(metadata.encode("utf-8")) > CLIENT_METADATA_MAX_BYTES:
            raise RegistrationError(
                "invalid_client_metadata",
                f"client metadata is larger than {CLIENT_METADATA_MAX_BYTES} bytes",
            )
        self.grants.register_client(client_info.client_id, client_info.client_name, metadata)

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource is not None and not same_resource(params.resource, self.resource_url):
            raise AuthorizeError("invalid_target", "resource must be this server's MCP endpoint")
        request = AuthRequest(
            client_id=client.client_id,
            redirect_uri=str(params.redirect_uri),
            redirect_explicit=params.redirect_uri_provided_explicitly,
            code_challenge=params.code_challenge,
            state=params.state,
            scopes=None if params.scopes is None else tuple(params.scopes),
            resource=params.resource,
        )
        problem = request_problem(request)
        if problem is not None:
            raise AuthorizeError("invalid_request", problem)
        token = self.grants.open_request(request)
        if self.sweep is not None:
            self.sweep()  # after the request is kept, so it cannot take this request's client
        if token is None:
            raise AuthorizeError(
                "temporarily_unavailable", "too many open requests for this client"
            )
        return f"{self.consent_url}?{urlencode({'request': token})}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        found = self.grants.code(authorization_code, client.client_id)
        if found is None:
            return None
        request = found.request
        return AuthorizationCode.model_validate(
            {
                "code": authorization_code,
                "scopes": list(scope_names(found.scope)),
                "expires_at": float(found.expires_at),
                "client_id": request.client_id,
                "code_challenge": request.code_challenge,
                "redirect_uri": request.redirect_uri,
                "redirect_uri_provided_explicitly": request.redirect_explicit,
                "resource": request.resource,
                "subject": found.person_id,
            }
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        issued = self.grants.exchange_code(authorization_code.code, client.client_id)
        if issued is None:
            raise TokenError("invalid_grant", "authorization code is no longer valid")
        return oauth_token(issued)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        live = self.grants.refresh_grant(refresh_token, client.client_id)
        if live is None:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=client.client_id,
            scopes=list(scope_names(live.scope)),
            expires_at=live.expires_at,
            subject=live.grant.person_id,
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        issued = self.grants.rotate(refresh_token.token, client.client_id, scope_of(scopes))
        if issued is None:
            raise TokenError("invalid_grant", "refresh token is no longer valid")
        return oauth_token(issued)

    async def load_access_token(self, token: str) -> AccessToken | None:
        live = self.grants.verify_access(token)
        return None if live is None else oauth_access(token, live)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        """Revoking either token ends the whole grant (the SDK's SHOULD)."""
        grant = self.grants.grant_of(token.token)
        if grant is not None:
            self.grants.revoke(grant.id)


def oauth_settings(base_url: str) -> AuthSettings:
    """The SDK's settings: issuer = the console's origin, resource = its `/mcp`."""
    base = base_url.rstrip("/")
    return AuthSettings.model_validate(
        {
            "issuer_url": base,
            "resource_server_url": base + MCP_PATH,
            "validate_token_resource": False,  # one server, and a PAT carries no resource
            "client_registration_options": {
                "enabled": True,
                "valid_scopes": OAUTH_SCOPE_NAMES,
                "default_scopes": OAUTH_SCOPE_NAMES,
            },
            "revocation_options": {"enabled": True},
        }
    )


def oauth_routes(grants: OAuthGrants, base_url: str) -> dict[str, ASGIApp]:
    """The SDK's OAuth endpoints and protected resource metadata, by path."""
    settings = oauth_settings(base_url)
    issuer, resource = settings.issuer_url, settings.resource_server_url
    assert resource is not None  # set just above
    sweep = OAuthSweep(grants)
    provider = OAuthProvider(grants, base_url.rstrip("/") + CONSENT_PATH, str(resource), sweep)
    routes = [
        *create_auth_routes(
            provider,
            issuer,
            client_registration_options=settings.client_registration_options,
            revocation_options=settings.revocation_options,
        ),
        *create_protected_resource_routes(resource, [issuer], scopes_supported=OAUTH_SCOPE_NAMES),
    ]
    served: dict[str, ASGIApp] = {r.path: r.app for r in routes if isinstance(r, Route)}
    served[REGISTER_PATH] = RegistrationGate(served[REGISTER_PATH], grants, sweep)
    https = base_url.startswith("https://")
    served[AUTHORIZE_PATH] = ConsentBinding(served[AUTHORIZE_PATH], provider.consent_url, https)
    return served


def tool_result(result: ToolResult) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(text=response_text(result.data))],
        structured_content=result.data,
        is_error=result.error,
    )


def _tool(defn: ToolDef) -> types.Tool:
    return types.Tool(
        name=defn.name,
        description=defn.description,
        input_schema=defn.input_schema,
        annotations=types.ToolAnnotations(
            read_only_hint=defn.read_only,
            destructive_hint=False,  # deleting is not an MCP action (ADR-010 ⑤)
            open_world_hint=False,
        ),
    )


def build_server(
    tools: McpTools, instructions: str, version: str, name: str = SERVER_NAME
) -> Server[Any]:
    """The MCP server; `name` is its `serverInfo.name` — the installed distribution's name."""
    listed = types.ListToolsResult(tools=[_tool(d) for d in tools.tools.values()])

    async def list_tools(
        _ctx: ServerRequestContext[Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return listed

    async def call_tool(
        ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        request = ctx.request
        caller = caller_of(getattr(request, "scope", {}).get("user"))
        if caller is None:  # the bearer middleware already refused; never run without a member
            raise PermissionError("no authenticated member")
        args: dict[str, JsonValue] = params.arguments or {}
        return tool_result(tools.call(params.name, args, caller))

    return Server(
        name,
        version=version,
        instructions=server_instructions(instructions, tools.text),
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def transport_security(base_url: str) -> TransportSecuritySettings:
    """Accept the configured host and loopback (DNS-rebinding protection, SDK default on)."""
    parts = urlsplit(base_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[parts.netloc, *LOOPBACK_HOSTS],
        allowed_origins=[origin, *(f"http://{h}" for h in LOOPBACK_HOSTS)],
    )


def build_endpoint(
    tools: McpTools,
    tokens: PersonalTokens,
    instructions: str,
    version: str,
    grants: OAuthGrants | None = None,
    name: str = SERVER_NAME,
) -> McpEndpoint:
    """`/mcp`; with `grants` (OAuth on) also the OAuth endpoints, and the 401 names the metadata."""
    server = build_server(tools, instructions, version, name)
    manager = StreamableHTTPSessionManager(
        app=server,
        json_response=True,
        stateless=True,
        security_settings=transport_security(tools.base_url),
    )
    metadata_url, issuer = None, None
    routes: dict[str, ASGIApp] = {}
    if grants is not None:
        settings = oauth_settings(tools.base_url)
        assert settings.resource_server_url is not None  # oauth_settings sets it
        metadata_url = build_resource_metadata_url(settings.resource_server_url)
        issuer = str(settings.issuer_url)
        routes = oauth_routes(grants, tools.base_url)
    guarded = RequireAuthMiddleware(
        StreamableHTTPASGIApp(manager), required_scopes=[], resource_metadata_url=metadata_url
    )
    app = AuthenticationMiddleware(
        AuthContextMiddleware(guarded), backend=BearerAuthBackend(TokenCheck(tokens, grants))
    )

    @asynccontextmanager
    async def lifespan() -> AsyncIterator[None]:
        async with manager.run():
            yield

    return McpEndpoint(app, lifespan, routes, issuer)
