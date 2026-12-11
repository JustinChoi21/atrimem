"""OAuth grants behind the SDK's authorization server (ADR-006 ⑤⑥⑦ · REQ-009 · REQ-007) — synthetic.

The store and its rules without HTTP: hashes only, one-use codes, lifetimes, refresh rotation with
replay detection, revocation, deactivated members, housekeeping. The redirect URI policy too.
`test_mcp_oauth.py` runs the same rules through the SDK's endpoints with the SDK's own client.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from auth_samples import AuthWorkspace, auth_workspace

from atrium.app.wiring import build_oauth
from atrium.core.auth.oauth import (
    ACCESS_PREFIX,
    ACCESS_TTL,
    CODE_PREFIX,
    CODE_TTL,
    DEFAULT_CLIENT_NAME,
    MAX_STATE_LENGTH,
    OPEN_REQUESTS_PER_CLIENT,
    REFRESH_PREFIX,
    REFRESH_TTL,
    REQUEST_TTL,
    AuthRequest,
    IssuedTokens,
    OAuthGrants,
    client_name,
    request_problem,
)
from atrium.core.auth.redirects import (
    CHATGPT_CALLBACK,
    CLAUDE_CALLBACK,
    is_loopback,
    redirect_allowed,
    redirect_matches,
    redirect_origin,
    same_resource,
    with_query,
)
from atrium.core.auth.store import stamp
from atrium.core.auth.tokens import token_hash
from atrium.core.contracts.records import TokenScope
from atrium.core.store.housekeeping import prune_auth_rows, prune_oauth_rows

pytestmark = pytest.mark.integration
CLIENT = "client-synthetic-1"
OTHER_CLIENT = "client-synthetic-2"
LOOPBACK = "http://127.0.0.1:43123/callback"
CHALLENGE = "synthetic-challenge"


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[AuthWorkspace]:
    yield from auth_workspace(tmp_path)


@pytest.fixture
def grants(ws: AuthWorkspace) -> OAuthGrants:
    made = build_oauth(ws.service, ws.clock)
    made.register_client(CLIENT, "Synthetic Connector", "{}")
    made.register_client(OTHER_CLIENT, None, "{}")
    return made


def ask(grants: OAuthGrants, scopes: tuple[str, ...] | None = None, client: str = CLIENT) -> str:
    request = AuthRequest(client, LOOPBACK, True, CHALLENGE, "state-1", scopes)
    token = grants.open_request(request)
    assert token is not None
    return token


def code_for(grants: OAuthGrants, person: str, scope: TokenScope = TokenScope.WRITE) -> str:
    allowed = grants.allow(ask(grants), person, scope)
    assert allowed is not None
    return allowed[1]


def connect(grants: OAuthGrants, person: str, scope: TokenScope = TokenScope.WRITE) -> IssuedTokens:
    issued = grants.exchange_code(code_for(grants, person, scope), CLIENT)
    assert issued is not None
    return issued


# -- redirect URIs -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "uri",
    [
        CLAUDE_CALLBACK,
        CHATGPT_CALLBACK,
        "https://chatgpt.com/connector/oauth/abc_DEF-123",
        "http://127.0.0.1:43123/callback",
        "http://localhost:8080/callback",
        "http://[::1]:5000/cb",
        "http://127.0.0.1/callback",
    ],
)
def test_the_claude_and_chatgpt_callbacks_and_loopback_on_any_port_may_be_registered(
    uri: str,
) -> None:
    assert redirect_allowed(uri)


@pytest.mark.parametrize(
    "uri",
    [
        "https://evil.example/callback",
        "https://claude.ai/api/mcp/auth_callback/extra",
        "http://claude.ai/api/mcp/auth_callback",
        "https://127.0.0.1:43123/callback",  # loopback is plain http (RFC 8252 §7.3)
        "http://127.0.0.1.evil.example/callback",
        "http://user@127.0.0.1:43123/callback",
        "http://127.0.0.1:43123/callback#frag",
        "http://127.0.0.1:notaport/callback",
        "custom-scheme:/callback",
        "http://chatgpt.com/connector_platform_oauth_redirect",
        "https://chatgpt.com/connector_platform_oauth_redirect?x=1",
        "https://chatgpt.com/connector/oauth/",
        "https://chatgpt.com/connector/oauth/abc/def",
        "https://chatgpt.com/connector/oauth/..",
        "https://chatgpt.com/connector/oauth/abc?x=1",
        "https://chatgpt.com/connector/oauth/abc#frag",
        "https://chatgpt.com:8443/connector/oauth/abc",
        "https://user@chatgpt.com/connector/oauth/abc",
        "https://chatgpt.com.evil.example/connector/oauth/abc",
        "https://evil.example/chatgpt.com/connector/oauth/abc",
        "https://chatgpt.com/connector/oauth/abc\n",
        "https://chatgpt.com/connector/oauth/" + "a" * 129,
    ],
)
def test_any_other_redirect_uri_is_refused(uri: str) -> None:
    assert not redirect_allowed(uri)


def test_a_loopback_redirect_matches_its_registration_on_any_port() -> None:
    registered = ["http://127.0.0.1:43123/callback"]
    assert redirect_matches(registered, "http://127.0.0.1:50000/callback")
    assert redirect_matches(registered, "http://127.0.0.1/callback")
    assert not redirect_matches(registered, "http://127.0.0.1:50000/other")
    assert not redirect_matches(registered, "http://localhost:50000/callback")
    assert not redirect_matches([CLAUDE_CALLBACK], "https://claude.ai/api/mcp/other")
    assert redirect_matches([CLAUDE_CALLBACK], CLAUDE_CALLBACK)
    chatgpt = "https://chatgpt.com/connector/oauth/A"
    assert redirect_matches([chatgpt], chatgpt)
    assert not redirect_matches([chatgpt], "https://chatgpt.com/connector/oauth/B")
    assert is_loopback("http://localhost:1/x") and not is_loopback(CLAUDE_CALLBACK)


@pytest.mark.parametrize(
    ("uri", "origin"),
    [
        (CLAUDE_CALLBACK, "https://claude.ai"),
        (CHATGPT_CALLBACK, "https://chatgpt.com"),
        ("https://chatgpt.com/connector/oauth/abc", "https://chatgpt.com"),
        ("http://127.0.0.1:43123/callback", "http://127.0.0.1:43123"),
        ("http://LOCALHOST:8080/cb?x=1", "http://localhost:8080"),
        ("http://[::1]:5000/cb", "http://[::1]:5000"),
        ("http://127.0.0.1/callback", "http://127.0.0.1"),
        ("http://127.0.0.1:1/cb;script-src *", "http://127.0.0.1:1"),  # the path never comes along
        ("http://127.0.0.1:1/cb\r\nX-Injected: 1", "http://127.0.0.1:1"),
    ],
)
def test_the_origin_of_a_usable_redirect_is_scheme_host_and_port_only(
    uri: str, origin: str
) -> None:
    assert redirect_origin(uri) == origin


@pytest.mark.parametrize(
    "uri",
    [
        "https://evil.example/callback",
        "http://127.0.0.1.evil.example/callback",
        "http://user@127.0.0.1:43123/callback",
        "http://127.0.0.1:notaport/callback",
        "http://127.0.0.1 'unsafe-inline'/cb",
    ],
)
def test_a_redirect_a_client_may_not_use_has_no_origin(uri: str) -> None:
    assert redirect_origin(uri) is None


def test_a_resource_must_name_this_servers_mcp_endpoint() -> None:
    mcp = "https://atrium.example.com/mcp"
    assert same_resource("https://ATRIUM.example.com/mcp/", mcp)
    assert not same_resource("https://atrium.example.com/other", mcp)
    assert not same_resource("https://evil.example/mcp", mcp)
    assert not same_resource("https://atrium.example.com/mcp?x=1", mcp)


def test_the_answer_keeps_the_redirect_uris_own_query() -> None:
    url = with_query("http://127.0.0.1:1/cb?keep=1", {"code": "c", "state": None})
    assert url == "http://127.0.0.1:1/cb?keep=1&code=c"


def test_a_client_without_a_usable_name_gets_a_plain_default() -> None:
    assert client_name(None) == DEFAULT_CLIENT_NAME
    assert client_name("   ") == DEFAULT_CLIENT_NAME
    assert client_name("  Synthetic\n  Connector ") == "Synthetic Connector"
    assert len(client_name("x" * 500)) == 80


# -- the consent screen ---------------------------------------------------------------------------


def test_a_request_offers_write_only_when_the_client_asked_for_it_or_said_nothing(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    pending = grants.pending(ask(grants, scopes=None))
    assert pending is not None and pending.client_name == "Synthetic Connector"
    assert pending.request.offered() == (TokenScope.READ, TokenScope.WRITE)
    read_only = ask(grants, scopes=("read",))
    assert grants.allow(read_only, ws.sam, TokenScope.WRITE) is None
    assert grants.allow(read_only, ws.sam, TokenScope.READ) is not None


def test_a_request_is_answered_once_and_expires_after_ten_minutes(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    denied = ask(grants)
    assert grants.deny(denied) is not None
    assert grants.deny(denied) is None and grants.pending(denied) is None
    assert grants.allow(denied, ws.sam, TokenScope.READ) is None
    late = ask(grants)
    ws.clock.advance(REQUEST_TTL)
    assert grants.pending(late) is None
    assert grants.allow(late, ws.sam, TokenScope.READ) is None


def test_an_inactive_member_cannot_allow_a_client(grants: OAuthGrants, ws: AuthWorkspace) -> None:
    ws.update_person(ws.sam, active=False)
    assert grants.allow(ask(grants), ws.sam, TokenScope.READ) is None


# -- codes · tokens · hashes ---------------------------------------------------------------------


def test_only_hashes_are_stored_for_codes_and_tokens(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    request = ask(grants)
    allowed = grants.allow(request, ws.sam, TokenScope.WRITE)
    assert allowed is not None and allowed[1].startswith(CODE_PREFIX)
    issued = grants.exchange_code(allowed[1], CLIENT)
    assert issued is not None
    assert issued.access.startswith(ACCESS_PREFIX) and issued.refresh.startswith(REFRESH_PREFIX)
    secrets = (request, allowed[1], issued.access, issued.refresh)
    for table in ("oauth_requests", "oauth_codes", "oauth_tokens", "oauth_grants"):
        for row in ws.conn.execute(f"SELECT * FROM {table}").fetchall():
            assert not any(secret in str(value) for value in row for secret in secrets)
    hashes = {row[0] for row in ws.conn.execute("SELECT token_hash FROM oauth_tokens")}
    assert hashes == {token_hash(issued.access), token_hash(issued.refresh)}


def test_a_code_works_once_for_its_own_client_within_five_minutes(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    code = code_for(grants, ws.sam)
    assert grants.code(code, OTHER_CLIENT) is None
    assert grants.exchange_code(code, OTHER_CLIENT) is None
    found = grants.code(code, CLIENT)
    assert found is not None and found.person_id == ws.sam
    assert found.request.code_challenge == CHALLENGE
    late = code_for(grants, ws.sam)
    ws.clock.advance(CODE_TTL)
    assert grants.exchange_code(late, CLIENT) is None


def test_a_replayed_code_revokes_the_grant_it_opened(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    code = code_for(grants, ws.sam)
    issued = grants.exchange_code(code, CLIENT)
    assert issued is not None and grants.verify_access(issued.access) is not None
    assert grants.exchange_code(code, CLIENT) is None
    assert grants.verify_access(issued.access) is None
    assert grants.refresh_grant(issued.refresh, CLIENT) is None
    assert grants.connections()[0].revoked_at is not None


def test_the_access_token_lives_one_hour_and_carries_member_scope_and_client(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    issued = connect(grants, ws.sam, TokenScope.READ)
    assert issued.expires_in == int(ACCESS_TTL.total_seconds())
    live = grants.verify_access(issued.access)
    assert live is not None and live.scope is TokenScope.READ
    assert live.grant.person_id == ws.sam and live.grant.client_name == "Synthetic Connector"
    assert grants.verify_access(issued.refresh) is None  # a refresh token is not an access token
    ws.clock.advance(ACCESS_TTL)
    assert grants.verify_access(issued.access) is None


def test_using_a_grant_marks_it_used_at_most_every_five_minutes(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    issued = connect(grants, ws.sam)
    assert grants.connections()[0].last_used_at is None
    grants.verify_access(issued.access)
    first = stamp(ws.clock.now)
    ws.clock.advance(timedelta(minutes=1))
    grants.verify_access(issued.access)
    assert grants.connections()[0].last_used_at == first


# -- refresh rotation ----------------------------------------------------------------------------


def test_a_refresh_token_is_rotated_on_every_use(grants: OAuthGrants, ws: AuthWorkspace) -> None:
    first = connect(grants, ws.sam)
    second = grants.rotate(first.refresh, CLIENT, TokenScope.WRITE)
    assert second is not None and second.refresh != first.refresh
    assert grants.verify_access(second.access) is not None
    assert grants.rotate(second.refresh, OTHER_CLIENT, TokenScope.WRITE) is None
    third = grants.rotate(second.refresh, CLIENT, TokenScope.WRITE)
    assert third is not None and grants.verify_access(third.access) is not None


def test_a_rotated_refresh_token_coming_back_revokes_the_grant(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    first = connect(grants, ws.sam)
    second = grants.rotate(first.refresh, CLIENT, TokenScope.WRITE)
    assert second is not None
    assert grants.rotate(first.refresh, CLIENT, TokenScope.WRITE) is None
    assert grants.verify_access(second.access) is None
    assert grants.rotate(second.refresh, CLIENT, TokenScope.WRITE) is None


def test_a_refresh_may_narrow_the_scope_but_never_widen_it(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    narrowed = grants.rotate(connect(grants, ws.sam).refresh, CLIENT, TokenScope.READ)
    assert narrowed is not None and narrowed.scope is TokenScope.READ
    assert grants.rotate(narrowed.refresh, CLIENT, TokenScope.WRITE) is None
    read_only = connect(grants, ws.dana, TokenScope.READ)
    assert grants.rotate(read_only.refresh, CLIENT, TokenScope.WRITE) is None


def test_a_refresh_token_lives_thirty_days_from_its_rotation(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    issued = connect(grants, ws.sam)
    ws.clock.advance(REFRESH_TTL - timedelta(minutes=1))
    renewed = grants.rotate(issued.refresh, CLIENT, TokenScope.WRITE)
    assert renewed is not None
    ws.clock.advance(REFRESH_TTL)
    assert grants.rotate(renewed.refresh, CLIENT, TokenScope.WRITE) is None


# -- revoke · deactivate · housekeeping ----------------------------------------------------------


def test_revoking_a_connection_stops_its_tokens_at_once(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    issued = connect(grants, ws.sam)
    other = connect(grants, ws.dana)
    connection = grants.connections(ws.sam)[0]
    assert grants.revoke(connection.id) and not grants.revoke(connection.id)
    assert grants.verify_access(issued.access) is None
    assert grants.rotate(issued.refresh, CLIENT, TokenScope.WRITE) is None
    assert grants.verify_access(other.access) is not None
    grant = grants.grant_of(other.refresh)
    assert grant is not None and grant.person_id == ws.dana


def test_deactivating_a_member_stops_their_oauth_tokens(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    issued = connect(grants, ws.sam)
    ws.update_person(ws.sam, active=False)
    assert grants.verify_access(issued.access) is None
    assert grants.rotate(issued.refresh, CLIENT, TokenScope.WRITE) is None


def test_connections_list_newest_first_and_by_member(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    connect(grants, ws.sam, TokenScope.READ)
    connect(grants, ws.dana)
    assert [c.person_id for c in grants.connections()] == [ws.dana, ws.sam]
    sams = grants.connections(ws.sam)
    assert len(sams) == 1 and sams[0].scope is TokenScope.READ


def test_housekeeping_removes_dead_oauth_rows_and_keeps_live_ones(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    revoked = connect(grants, ws.sam)
    grants.revoke(grants.connections(ws.sam)[0].id)
    live = connect(grants, ws.dana)
    rotated = grants.rotate(live.refresh, CLIENT, TokenScope.WRITE)
    assert rotated is not None
    ask(grants)  # never answered
    now = ws.clock.now + REQUEST_TTL
    assert prune_auth_rows(ws.conn, idle_before=stamp(ws.clock.now), now=stamp(now)) > 0
    assert grants.grant_of(revoked.access) is None
    assert [c.person_id for c in grants.connections()] == [ws.dana]
    assert ws.count("SELECT count(*) FROM oauth_requests") == 0
    # the rotated refresh token stays until it expires, so a replay of it is still caught
    assert grants.rotate(live.refresh, CLIENT, TokenScope.WRITE) is None
    later = ws.clock.now + REFRESH_TTL * 2
    prune_auth_rows(ws.conn, idle_before=stamp(ws.clock.now), now=stamp(later))
    assert grants.connections() == []
    assert ws.count("SELECT count(*) FROM oauth_codes") == 0


def test_a_connection_id_is_never_reused_after_pruning(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    connect(grants, ws.sam)
    first = grants.connections()[0].id
    grants.revoke(first)
    prune_auth_rows(ws.conn, idle_before=stamp(ws.clock.now), now=stamp(ws.clock.now))
    assert grants.connections() == []
    connect(grants, ws.sam)
    assert grants.connections()[0].id > first  # a stale `token revoke oauth-<n>` hits nothing


def test_housekeeping_drops_clients_unused_for_a_day_and_keeps_the_rest(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    connect(grants, ws.sam)  # CLIENT has a connection
    grants.register_client("client-waiting", None, "{}")
    waiting = AuthRequest("client-waiting", LOOPBACK, True, CHALLENGE)
    assert grants.open_request(waiting) is not None
    grants.register_client("client-abandoned", None, "{}")
    assert grants.unused_clients() == 3  # OTHER_CLIENT, waiting, abandoned
    almost = ws.clock.now + timedelta(hours=23)
    prune_auth_rows(ws.conn, idle_before=stamp(ws.clock.now), now=stamp(almost))
    assert ws.count("SELECT count(*) FROM oauth_requests") == 0  # expired
    assert grants.unused_clients() == 3  # but no client is a day old yet
    ws.clock.advance(timedelta(hours=23, minutes=58))
    assert grants.open_request(waiting) is not None  # a fresh request keeps its client
    a_day_on = ws.clock.now + timedelta(minutes=7)
    assert prune_oauth_rows(ws.conn, stamp(a_day_on)) == 2
    left = {row[0] for row in ws.conn.execute("SELECT client_id FROM oauth_clients")}
    assert left == {CLIENT, "client-waiting"}


def test_a_client_holds_at_most_ten_undecided_requests(
    grants: OAuthGrants, ws: AuthWorkspace
) -> None:
    tokens = [ask(grants) for _ in range(OPEN_REQUESTS_PER_CLIENT)]
    assert grants.open_request(AuthRequest(CLIENT, LOOPBACK, True, CHALLENGE)) is None
    assert ask(grants, client=OTHER_CLIENT)  # per client
    grants.deny(tokens[0])  # an answered request frees its place
    assert ask(grants)
    ws.clock.advance(REQUEST_TTL)  # so does an expired one
    assert ask(grants)


@pytest.mark.parametrize(
    ("state", "challenge", "problem"),
    [
        ("s" * MAX_STATE_LENGTH, "c" * 128, None),
        ("s" * (MAX_STATE_LENGTH + 1), CHALLENGE, "state"),
        (None, "c" * 129, "code_challenge"),
    ],
)
def test_overlong_authorize_input_is_named(
    state: str | None, challenge: str, problem: str | None
) -> None:
    found = request_problem(AuthRequest(CLIENT, LOOPBACK, True, challenge, state))
    assert (found or "").startswith(problem or "") and (found is None) == (problem is None)
