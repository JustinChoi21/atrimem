"""OAuth for MCP web connectors over HTTP (ADR-006 ⑤ · REQ-009 · REQ-010 · REQ-082 · SCR-092).

The app is assembled the way `atrium serve` does, on a synthetic data folder with
`[mcp] oauth = true`. One test drives the whole flow with the MCP SDK's own OAuth client (metadata
discovery, dynamic registration, authorize + PKCE through the consent screen, token, tool calls,
refresh); the others check each rule over plain HTTP. Every name, address and password is synthetic.
"""

import base64
import hashlib
import json
import re
import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import anyio
import httpx2
import pytest
from auth_samples import Clock, synthetic_password
from mcp import Client
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken
from starlette.routing import Route
from starlette.testclient import TestClient

import atrium.cli.main as cli
from atrium.app.mcp.server import OAuthProvider, oauth_settings
from atrium.app.web.routes import OAUTH_ROUTES
from atrium.app.web.security import CONTENT_SECURITY_POLICY, CSRF_COOKIE, CSRF_FIELD, consent_policy
from atrium.app.wiring import Assembled, assemble
from atrium.core.auth.oauth import (
    ACCESS_PREFIX,
    MAX_STATE_LENGTH,
    OPEN_REQUESTS_PER_CLIENT,
    REFRESH_PREFIX,
    UNUSED_CLIENT_CAP,
    consent_cookie,
)
from atrium.core.auth.redirects import CHATGPT_CALLBACK, CLAUDE_CALLBACK
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, Via

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"  # the example config's server.base_url
MCP_URL = BASE_URL + "/mcp"
EMAIL = "alex@example.com"  # the example config's bootstrap admin (P-1)
LOOPBACK = "http://127.0.0.1:43123/callback"
CLIENT_NAME = "Synthetic Connector"
JSON_RPC = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
_CSRF_INPUT = re.compile(rf'name="{CSRF_FIELD}" value="([^"]+)"')
_REQUEST_INPUT = re.compile(r'name="request" value="([^"]+)"')
_FORM_ACTION = re.compile(r"(?:^|; )form-action ([^;]*)")


def _data_folder(tmp_path: Path, oauth: bool) -> Path:
    assert cli.main(["--data", str(tmp_path), "init"]) == 0
    config = tmp_path / "config" / "atrium.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("oauth = false", f"oauth = {str(oauth).lower()}"), "utf-8")
    return tmp_path


@pytest.fixture
def assembled(tmp_path: Path) -> Iterator[Assembled]:
    built = assemble(DataFolder(_data_folder(tmp_path, oauth=True)))
    link = built.accounts.issue_link("P-1", by="P-1")
    assert built.accounts.redeem_link(link.token, synthetic_password()) is not None
    yield built
    built.service.conn.close()


@pytest.fixture
def client(assembled: Assembled) -> Iterator[TestClient]:
    with TestClient(assembled.console.app(), base_url=BASE_URL) as made:
        yield made


# -- helpers --------------------------------------------------------------------------------------


def sign_in(client: TestClient) -> None:
    client.get("/login")
    data = {
        "email": EMAIL,
        "password": synthetic_password(),
        CSRF_FIELD: client.cookies[CSRF_COOKIE],
    }
    assert client.post("/login", data=data, follow_redirects=False).status_code == 303


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def register(client: TestClient, redirect: str = LOOPBACK, **extra: Any) -> dict[str, Any]:
    body = {
        "client_name": CLIENT_NAME,
        "redirect_uris": [redirect],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        **extra,
    }
    response = client.post("/register", json=body)
    assert response.status_code == 201, response.text
    registered: dict[str, Any] = response.json()
    return registered


def authorize_path(client_id: str, challenge: str, redirect: str = LOOPBACK, **extra: str) -> str:
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "synthetic-state",
        **extra,
    }
    return "/authorize?" + urlencode(query)


def consent_page(client: TestClient, path: str) -> httpx2.Response:
    """Follow `/authorize` to the consent screen (SCR-092)."""
    sent = client.get(path, follow_redirects=False)
    assert sent.status_code == 302, sent.text
    location = sent.headers["location"]
    assert location.startswith(BASE_URL + "/oauth/authorize?request=")
    return client.get(location.removeprefix(BASE_URL))


def consent_form(page: httpx2.Response, decision: str, scope: str) -> dict[str, str]:
    csrf, request = _CSRF_INPUT.search(page.text), _REQUEST_INPUT.search(page.text)
    assert csrf is not None and request is not None, page.text
    return {CSRF_FIELD: csrf[1], "request": request[1], "decision": decision, "scope": scope}


def answer(client: TestClient, page: httpx2.Response, decision: str, scope: str = "write") -> str:
    """Submit the consent screen; returns where it sends the browser."""
    form = consent_form(page, decision, scope)
    sent = client.post("/oauth/authorize", data=form, follow_redirects=False)
    assert sent.status_code == 303, sent.text
    return sent.headers["location"]


def form_action(response: httpx2.Response) -> str:
    """The `form-action` source list of a response's CSP."""
    found = _FORM_ACTION.search(response.headers["content-security-policy"])
    assert found is not None
    return found[1]


def query_of(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def code_for(client: TestClient, scope: str = "write", **extra: str) -> tuple[str, str, str]:
    """Register, sign in, allow: (client_id, code, verifier)."""
    client_id = register(client)["client_id"]
    verifier, challenge = pkce()
    sign_in(client)
    back = answer(
        client, consent_page(client, authorize_path(client_id, challenge, **extra)), "allow", scope
    )
    return client_id, query_of(back)["code"], verifier


def token_request(client: TestClient, **form: str) -> httpx2.Response:
    return client.post("/token", data=form)


def exchange(client: TestClient, client_id: str, code: str, verifier: str) -> httpx2.Response:
    return token_request(
        client,
        grant_type="authorization_code",
        client_id=client_id,
        code=code,
        code_verifier=verifier,
        redirect_uri=LOOPBACK,
    )


def connect(client: TestClient, scope: str = "write") -> tuple[str, dict[str, Any]]:
    client_id, code, verifier = code_for(client, scope)
    issued = exchange(client, client_id, code, verifier)
    assert issued.status_code == 200, issued.text
    tokens: dict[str, Any] = issued.json()
    return client_id, tokens


def rpc(client: TestClient, bearer: str | None, method: str, params: Any = None) -> httpx2.Response:
    headers = dict(JSON_RPC)
    if bearer is not None:
        headers["Authorization"] = f"Bearer {bearer}"
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", json=body, headers=headers)


def tool(client: TestClient, bearer: str, name: str, **arguments: Any) -> dict[str, Any]:
    response = rpc(client, bearer, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()["result"]
    return result


# -- switched off · discovery ----------------------------------------------------------------------


def test_the_oauth_endpoints_answer_404_while_oauth_is_off(tmp_path: Path) -> None:
    built = assemble(DataFolder(_data_folder(tmp_path, oauth=False)))
    try:
        with TestClient(built.console.app(), base_url=BASE_URL) as off:
            for spec in OAUTH_ROUTES:
                method = "GET" if "GET" in spec.methods else "POST"
                assert off.request(method, spec.path).status_code == 404, spec.path
            sign_in_less = off.get("/oauth/authorize?request=x")
            assert sign_in_less.status_code == 401
            refused = rpc(off, None, "tools/list")
            assert refused.status_code == 401
            assert "resource_metadata" not in refused.headers["www-authenticate"]
    finally:
        built.service.conn.close()


def test_a_401_from_mcp_points_to_the_protected_resource_metadata(client: TestClient) -> None:
    refused = rpc(client, None, "tools/list")
    assert refused.status_code == 401
    challenge = refused.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    expected = f'resource_metadata="{BASE_URL}/.well-known/oauth-protected-resource/mcp"'
    assert expected in challenge
    assert rpc(client, ACCESS_PREFIX + "unknown", "tools/list").status_code == 401


def test_the_metadata_names_the_mcp_resource_pkce_s256_and_registration(client: TestClient) -> None:
    resource = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == MCP_URL
    assert resource["authorization_servers"] == [BASE_URL]
    assert resource["scopes_supported"] == ["read", "write"]
    server = client.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == BASE_URL
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["registration_endpoint"] == BASE_URL + "/register"
    assert server["revocation_endpoint"] == BASE_URL + "/revoke"
    assert set(server["grant_types_supported"]) == {"authorization_code", "refresh_token"}


def test_the_sdk_still_serves_exactly_the_ledgers_oauth_routes(assembled: Assembled) -> None:
    settings = oauth_settings(BASE_URL)
    assert settings.resource_server_url is not None
    provider = OAuthProvider(assembled.oauth, BASE_URL + "/oauth/authorize", MCP_URL)
    routes = [
        *create_auth_routes(
            provider,
            settings.issuer_url,
            client_registration_options=settings.client_registration_options,
            revocation_options=settings.revocation_options,
        ),
        *create_protected_resource_routes(settings.resource_server_url, [settings.issuer_url]),
    ]
    served = {r.path: frozenset(r.methods or ()) - {"HEAD"} for r in routes if isinstance(r, Route)}
    assert served == {spec.path: spec.methods for spec in OAUTH_ROUTES}


# -- dynamic registration -------------------------------------------------------------------------


def test_registration_makes_a_public_client_without_a_secret(
    client: TestClient, assembled: Assembled
) -> None:
    registered = register(client, token_endpoint_auth_method="client_secret_post")
    assert registered["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in registered
    stored = assembled.oauth.client_metadata(registered["client_id"])
    assert stored is not None and "client_secret" not in stored
    claude = register(client, redirect="https://claude.ai/api/mcp/auth_callback")
    assert claude["redirect_uris"] == ["https://claude.ai/api/mcp/auth_callback"]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"redirect_uris": ["https://evil.example/callback"]}, "invalid_redirect_uri"),
        ({"redirect_uris": ["https://127.0.0.1:43123/callback"]}, "invalid_redirect_uri"),
        ({"grant_types": ["authorization_code", "client_credentials"]}, "invalid_client_metadata"),
        ({"response_types": ["code", "token"]}, "invalid_client_metadata"),
        ({"scope": "read admin"}, "invalid_client_metadata"),
    ],
)
def test_registration_refuses_foreign_redirects_and_other_grants(
    client: TestClient, change: dict[str, Any], error: str
) -> None:
    body = {"client_name": CLIENT_NAME, "redirect_uris": [LOOPBACK], **change}
    refused = client.post("/register", json=body)
    assert refused.status_code == 400
    assert refused.json()["error"] == error


# -- authorize · consent (SCR-092) ----------------------------------------------------------------


def test_a_stranger_is_asked_to_sign_in_and_comes_back_to_the_consent_screen(
    client: TestClient,
) -> None:
    client_id = register(client)["client_id"]
    sent = client.get(authorize_path(client_id, pkce()[1]), follow_redirects=False)
    consent = sent.headers["location"].removeprefix(BASE_URL)
    page = client.get(consent)
    assert page.status_code == 401
    assert f'href="/login?{urlencode({"next": consent})}"' in page.text.replace("&amp;", "&")


def test_the_consent_screen_names_client_member_return_host_and_scopes(
    client: TestClient,
) -> None:
    client_id = register(client)["client_id"]
    sign_in(client)
    page = consent_page(client, authorize_path(client_id, pkce()[1]))
    assert page.status_code == 200
    assert f"{CLIENT_NAME} wants to access Example Co as Alex Admin." in page.text
    assert "127.0.0.1:43123" in page.text
    assert 'value="read" checked' in page.text and 'value="write"' in page.text
    assert "Sensitive items: off. An admin can turn them on" in page.text  # ADR-021 · #124
    assert page.headers["x-frame-options"] == "DENY"
    read_only = consent_page(client, authorize_path(client_id, pkce()[1], scope="read"))
    assert 'value="write"' not in read_only.text


def test_the_consent_redirect_binds_the_request_to_this_browser(client: TestClient) -> None:
    client_id = register(client)["client_id"]
    sent = client.get(authorize_path(client_id, pkce()[1]), follow_redirects=False)
    token = query_of(sent.headers["location"])["request"]
    cookie = sent.headers["set-cookie"]
    assert cookie.startswith(f"{consent_cookie(token)}=1; ")
    for attribute in ("Path=/oauth/authorize", "HttpOnly", "SameSite=Lax", "Secure", "Max-Age=600"):
        assert attribute in cookie


def test_a_consent_link_from_another_browser_cannot_be_answered(
    assembled: Assembled, client: TestClient
) -> None:
    """Someone registers a client, starts `/authorize` in their own browser and sends the consent
    link to a member (2026-12-12 internal security audit C4): the member's browser lacks the
    request's cookie, so the screen says so and an Allow is refused; the request stays open."""
    client_id = register(client, client_name="ChatGPT")["client_id"]
    sent = client.get(authorize_path(client_id, pkce()[1]), follow_redirects=False)
    link = sent.headers["location"].removeprefix(BASE_URL)
    token = query_of(link)["request"]
    client.cookies.delete(consent_cookie(token))  # the stranger's browser kept it
    sign_in(client)
    page = client.get(link)
    assert page.status_code == 403
    assert "This request was started in another browser." in page.text
    assert 'name="decision"' not in page.text
    form = {
        CSRF_FIELD: client.cookies[CSRF_COOKIE],
        "request": token,
        "decision": "allow",
        "scope": "write",
    }
    refused = client.post("/oauth/authorize", data=form, follow_redirects=False)
    assert refused.status_code == 403
    assert assembled.oauth.pending(token) is not None
    assert assembled.oauth.connections() == []


def test_the_client_name_is_shown_as_unverified(client: TestClient) -> None:
    client_id = register(client)["client_id"]
    sign_in(client)
    page = consent_page(client, authorize_path(client_id, pkce()[1]))
    assert (
        f"&#34;{CLIENT_NAME}&#34; is the name the app gave itself when it registered." in page.text
        or f"&quot;{CLIENT_NAME}&quot; is the name the app gave itself" in page.text
    )


def test_deny_sends_access_denied_back_with_the_state_and_issuer(client: TestClient) -> None:
    client_id = register(client)["client_id"]
    sign_in(client)
    page = consent_page(client, authorize_path(client_id, pkce()[1]))
    back = answer(client, page, "deny")
    assert back.startswith(LOOPBACK + "?")
    assert query_of(back) == {"error": "access_denied", "state": "synthetic-state", "iss": BASE_URL}
    again = client.post("/oauth/authorize", data=consent_form(page, "allow", "read"))
    assert again.status_code == 410 and "This request no longer works" in again.text


def test_only_the_waiting_consent_screen_may_send_its_form_to_the_redirect_origin(
    client: TestClient,
) -> None:
    """Issue #37: browsers check `form-action` on the answer's 303 to the client."""
    client_id = register(client)["client_id"]
    sign_in(client)
    page = consent_page(client, authorize_path(client_id, pkce()[1]))
    assert form_action(page) == "'self' http://127.0.0.1:43123"
    other_port = "http://127.0.0.1:50999/callback"
    moved = consent_page(client, authorize_path(client_id, pkce()[1], redirect=other_port))
    assert form_action(moved) == "'self' http://127.0.0.1:50999"
    answered = client.post("/oauth/authorize", data=consent_form(page, "deny", "read"))
    gone = client.post("/oauth/authorize", data=consent_form(page, "allow", "read"))
    expired = client.get("/oauth/authorize?request=not-a-request")
    for other in (client.get("/"), client.get("/login"), client.get("/tasks"), gone, expired):
        assert form_action(other) == "'self'", other.url
    assert answered.headers["content-security-policy"] == CONTENT_SECURITY_POLICY


def test_the_claude_connector_consent_screen_may_send_its_form_to_claude_ai(
    client: TestClient,
) -> None:
    client_id = register(client, redirect=CLAUDE_CALLBACK)["client_id"]
    sign_in(client)
    page = consent_page(client, authorize_path(client_id, pkce()[1], redirect=CLAUDE_CALLBACK))
    assert form_action(page) == "'self' https://claude.ai"
    assert answer(client, page, "allow").startswith(CLAUDE_CALLBACK + "?code=")


@pytest.mark.parametrize(
    "redirect", [CHATGPT_CALLBACK, "https://chatgpt.com/connector/oauth/cb_Synthetic-1"]
)
def test_the_chatgpt_connector_registers_and_gets_its_code_at_its_callback(
    client: TestClient, redirect: str
) -> None:
    client_id = register(client, redirect=redirect)["client_id"]
    sign_in(client)
    page = consent_page(client, authorize_path(client_id, pkce()[1], redirect=redirect))
    assert form_action(page) == "'self' https://chatgpt.com"
    assert answer(client, page, "allow").startswith(redirect + "?code=")


@pytest.mark.parametrize(
    "origin",
    [
        "https://claude.ai; script-src *",
        "https://claude.ai\r\nSet-Cookie: x=1",
        "https://claude.ai 'unsafe-inline'",
        "https://claude.ai/api/mcp/auth_callback",
        "'self'",
        "*",
        "",
    ],
)
def test_the_consent_policy_takes_a_plain_origin_or_keeps_self_only(origin: str) -> None:
    assert consent_policy(origin) == CONTENT_SECURITY_POLICY


def test_a_consent_answer_without_the_session_csrf_token_is_refused(client: TestClient) -> None:
    client_id = register(client)["client_id"]
    sign_in(client)
    page = consent_page(client, authorize_path(client_id, pkce()[1]))
    request = _REQUEST_INPUT.search(page.text)
    assert request is not None
    form = {CSRF_FIELD: client.cookies[CSRF_COOKIE], "request": request[1], "decision": "allow"}
    assert client.post("/oauth/authorize", data=form).status_code == 403


def test_a_loopback_client_may_come_back_on_another_port_but_nowhere_else(
    client: TestClient,
) -> None:
    client_id = register(client)["client_id"]
    sign_in(client)
    other_port = "http://127.0.0.1:50999/callback"
    page = consent_page(client, authorize_path(client_id, pkce()[1], redirect=other_port))
    assert answer(client, page, "allow").startswith(other_port + "?code=")
    for foreign in ("http://127.0.0.1:50999/other", "https://evil.example/callback"):
        refused = client.get(
            authorize_path(client_id, pkce()[1], redirect=foreign), follow_redirects=False
        )
        assert refused.status_code == 400  # shown to the person, never sent to the foreign URI
        assert refused.json()["error"] == "invalid_request"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"resource": "https://evil.example/mcp"}, "invalid_target"),
        ({"scope": "admin"}, "invalid_scope"),
    ],
)
def test_authorize_refuses_plain_pkce_a_foreign_resource_and_unknown_scopes(
    client: TestClient, change: dict[str, str], error: str
) -> None:
    client_id = register(client)["client_id"]
    sent = client.get(authorize_path(client_id, pkce()[1], **change), follow_redirects=False)
    assert sent.status_code == 302
    assert query_of(sent.headers["location"])["error"] == error


def test_authorize_without_a_code_challenge_is_refused(client: TestClient) -> None:
    client_id = register(client)["client_id"]
    query = {"response_type": "code", "client_id": client_id, "redirect_uri": LOOPBACK}
    sent = client.get("/authorize?" + urlencode(query), follow_redirects=False)
    assert query_of(sent.headers["location"])["error"] == "invalid_request"


# -- token · refresh · revoke ---------------------------------------------------------------------


def test_the_code_needs_the_right_pkce_verifier(client: TestClient) -> None:
    client_id, code, verifier = code_for(client, resource=MCP_URL)
    wrong = exchange(client, client_id, code, pkce()[0])
    assert wrong.status_code == 400 and wrong.json()["error"] == "invalid_grant"
    right = exchange(client, client_id, code, verifier)
    assert right.status_code == 200
    tokens = right.json()
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 3600
    assert tokens["scope"] == "read write"
    assert tokens["access_token"].startswith(ACCESS_PREFIX)
    assert tokens["refresh_token"].startswith(REFRESH_PREFIX)
    assert right.headers["cache-control"] == "no-store"


def test_a_replayed_code_is_invalid_grant_and_revokes_the_connection(
    client: TestClient, assembled: Assembled
) -> None:
    client_id, code, verifier = code_for(client)
    first = exchange(client, client_id, code, verifier).json()
    assert rpc(client, first["access_token"], "tools/list").status_code == 200
    replay = exchange(client, client_id, code, verifier)
    assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"
    assert rpc(client, first["access_token"], "tools/list").status_code == 401
    assert assembled.oauth.connections()[0].revoked_at is not None


def test_refresh_rotates_and_a_spent_refresh_token_is_invalid_grant(client: TestClient) -> None:
    client_id, first = connect(client)
    refresh = {"grant_type": "refresh_token", "client_id": client_id}
    second = token_request(client, **refresh, refresh_token=first["refresh_token"])
    assert second.status_code == 200
    rotated = second.json()
    assert rotated["refresh_token"] != first["refresh_token"]
    assert rpc(client, rotated["access_token"], "tools/list").status_code == 200
    replay = token_request(client, **refresh, refresh_token=first["refresh_token"])
    assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"
    # the replay revoked the connection, so the new pair stops too
    assert rpc(client, rotated["access_token"], "tools/list").status_code == 401
    after = token_request(client, **refresh, refresh_token=rotated["refresh_token"])
    assert after.json()["error"] == "invalid_grant"


def test_the_revoke_endpoint_ends_the_connection(client: TestClient) -> None:
    client_id, tokens = connect(client)
    form = {"client_id": client_id, "token": tokens["refresh_token"]}
    # SDK 2.3.0 asks even a public client for the `client_secret` field (an empty value passes) —
    # RFC 7009 does not. Recorded in ARCHITECTURE §11; this fails once the SDK drops the demand.
    assert client.post("/revoke", data=form).status_code == 400
    assert rpc(client, tokens["access_token"], "tools/list").status_code == 200
    revoked = client.post("/revoke", data={**form, "client_secret": ""})
    assert revoked.status_code == 200
    assert rpc(client, tokens["access_token"], "tools/list").status_code == 401


def test_a_read_only_connection_cannot_write_and_writes_record_the_client_name(
    client: TestClient,
) -> None:
    _, read_only = connect(client, scope="read")
    assert read_only["scope"] == "read"
    fields = {"name": "Uma Contact", "kind": "contact"}
    refused = tool(client, read_only["access_token"], "create", type="person", fields=fields)
    assert refused["isError"] is True and refused["structuredContent"]["error"] == "out_of_scope"
    _, writer = connect(client)
    written = tool(client, writer["access_token"], "create", type="person", fields=fields)
    assert written["isError"] is False
    target = written["structuredContent"]["id"]
    activity = tool(client, writer["access_token"], "list_activity", target=target)
    commit = activity["structuredContent"]["items"][0]
    assert (commit["via"], commit["client"], commit["actor"]) == ("mcp", CLIENT_NAME, "P-1")


def test_deactivating_the_member_stops_the_oauth_token_at_once(
    client: TestClient, assembled: Assembled
) -> None:
    _, tokens = connect(client)
    assert rpc(client, tokens["access_token"], "tools/list").status_code == 200
    command = Command(
        cmd="test-deactivate-P-1",
        action="person.update",
        actor="P-1",
        via=Via.WEB,
        target="P-1",
        args={"active": False},
    )
    assembled.service.apply(command)
    assert rpc(client, tokens["access_token"], "tools/list").status_code == 401


# -- `atrium token` -------------------------------------------------------------------------------


def test_token_list_and_revoke_cover_oauth_connections(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = _data_folder(tmp_path, oauth=True)
    built = assemble(DataFolder(data))
    try:
        link = built.accounts.issue_link("P-1", by="P-1")
        built.accounts.redeem_link(link.token, synthetic_password())
        with TestClient(built.console.app(), base_url=BASE_URL) as browser:
            _, tokens = connect(browser)
    finally:
        built.service.conn.close()
    capsys.readouterr()
    assert cli.main(["--data", str(data), "token", "list"]) == 0
    listed = capsys.readouterr().out
    assert f"oauth-1\tP-1\t{CLIENT_NAME} (OAuth)\twrite\toauth since " in listed
    assert tokens["access_token"] not in listed and tokens["refresh_token"] not in listed
    assert cli.main(["--data", str(data), "token", "revoke", "oauth-1"]) == 0
    assert cli.main(["--data", str(data), "token", "revoke", "oauth-1"]) == 1
    assert cli.main(["--data", str(data), "token", "revoke", "oauth-x"]) == 1
    again = assemble(DataFolder(data))
    try:
        assert again.oauth.verify_access(tokens["access_token"]) is None
    finally:
        again.service.conn.close()


# -- the SDK's own client, end to end -------------------------------------------------------------


class MemoryStorage:
    """The SDK client's token storage, in memory."""

    def __init__(self) -> None:
        self.tokens: OAuthToken | None = None
        self.client: OAuthClientInformationFull | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return self.tokens

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.tokens = tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self.client

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.client = client_info


async def _browser_sign_in(browser: httpx2.AsyncClient) -> None:
    await browser.get("/login")
    form = {
        "email": EMAIL,
        "password": synthetic_password(),
        CSRF_FIELD: browser.cookies[CSRF_COOKIE],
    }
    assert (await browser.post("/login", data=form)).status_code == 303


async def _browser_allow(browser: httpx2.AsyncClient, authorize_url: str) -> str:
    sent = await browser.get(authorize_url)
    page = await browser.get(sent.headers["location"])
    answered = await browser.post("/oauth/authorize", data=consent_form(page, "allow", "write"))
    assert answered.status_code == 303, answered.text
    return answered.headers["location"]


def _provider(
    storage: MemoryStorage, browser: httpx2.AsyncClient, answers: dict[str, str]
) -> OAuthClientProvider:
    async def redirect_handler(authorize_url: str) -> None:
        answers["back"] = await _browser_allow(browser, authorize_url)

    async def callback_handler() -> AuthorizationCodeResult:
        back = query_of(answers["back"])
        return AuthorizationCodeResult(code=back["code"], state=back.get("state"), iss=back["iss"])

    metadata = OAuthClientMetadata.model_validate(
        {"client_name": CLIENT_NAME, "redirect_uris": [LOOPBACK], "scope": "read write"}
    )
    return OAuthClientProvider(MCP_URL, metadata, storage, redirect_handler, callback_handler)


async def _session(transport: httpx2.ASGITransport, auth: OAuthClientProvider) -> list[str]:
    http = httpx2.AsyncClient(transport=transport, base_url=BASE_URL, auth=auth)
    async with http, Client(streamable_http_client(MCP_URL, http_client=http)) as mcp:
        listed = await mcp.list_tools()
        fields = {"name": "Uma Contact", "kind": "contact"}
        created = await mcp.call_tool("create", {"type": "person", "fields": fields})
        assert created.is_error is False
        return [t.name for t in listed.tools]


def test_the_sdk_client_connects_through_the_consent_screen_and_refreshes(
    assembled: Assembled,
) -> None:
    app = assembled.console.app()
    storage = MemoryStorage()

    async def flow() -> tuple[list[str], OAuthToken | None, OAuthToken | None]:
        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport, base_url=BASE_URL) as browser:
                await _browser_sign_in(browser)
                answers: dict[str, str] = {}
                names = await _session(transport, _provider(storage, browser, answers))
                first = storage.tokens
                # a second run whose stored access token counts as expired: the SDK refreshes
                again = _provider(storage, browser, answers)
                again.context.token_expiry_time = 1.0
                answers.clear()
                await _session(transport, again)
                assert "back" not in answers  # refreshed, not authorized again
                return names, first, storage.tokens

    names, first, refreshed = anyio.run(flow)
    assert {"describe_schema", "search", "create", "list_activity"} <= set(names)
    assert first is not None and refreshed is not None
    assert first.access_token.startswith(ACCESS_PREFIX)
    assert refreshed.refresh_token != first.refresh_token
    assert storage.client is not None and storage.client.token_endpoint_auth_method == "none"
    connections = assembled.oauth.connections()
    assert [(c.client_name, c.person_id, c.scope.value) for c in connections] == [
        (CLIENT_NAME, "P-1", "write")
    ]


# -- the public surface before go-live (issue #32) ------------------------------------------------

KEPT_METADATA = {
    "client_id",
    "client_id_issued_at",
    "client_name",
    "redirect_uris",
    "grant_types",
    "response_types",
    "token_endpoint_auth_method",
    "scope",
}


@pytest.fixture
def clocked(tmp_path: Path) -> Iterator[tuple[TestClient, Assembled, Clock]]:
    """The app on a clock the test moves — only for steps the SDK does not time itself."""
    clock = Clock(datetime.now(UTC).replace(microsecond=0))
    built = assemble(DataFolder(_data_folder(tmp_path, oauth=True)), clock)
    try:
        with TestClient(built.console.app(), base_url=BASE_URL) as made:
            yield made, built, clock
    finally:
        built.service.conn.close()


def _count(built: Assembled, table: str) -> int:
    return int(built.service.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def test_registration_keeps_only_the_fields_atrium_uses(
    client: TestClient, assembled: Assembled
) -> None:
    registered = register(
        client,
        contacts=["ops@example.com"] * 50,
        client_uri="https://example.com",
        logo_uri="https://example.com/logo.png",
        software_id="synthetic-" + "s" * 500,
        jwks={"keys": [{"kty": "oct", "k": "x" * 2000}]},
    )
    assert set(registered) <= KEPT_METADATA
    row = assembled.service.conn.execute("SELECT metadata FROM oauth_clients").fetchone()
    assert set(json.loads(row[0])) <= KEPT_METADATA
    assert len(row[0]) < 1024


def test_registration_metadata_over_the_ceiling_is_refused(
    client: TestClient, assembled: Assembled
) -> None:
    uris = [f"http://127.0.0.1:{40000 + n}/callback" for n in range(200)]
    body = {"client_name": CLIENT_NAME, "redirect_uris": uris, "token_endpoint_auth_method": "none"}
    refused = client.post("/register", json=body)
    assert refused.status_code == 400
    assert refused.json()["error"] == "invalid_client_metadata"
    assert _count(assembled, "oauth_clients") == 0


def test_a_registration_body_over_one_mib_gets_413(client: TestClient) -> None:
    body = {"client_name": "x" * (1024 * 1024), "redirect_uris": [LOOPBACK]}
    assert client.post("/register", json=body).status_code == 413


def test_one_address_registers_at_most_ten_clients_an_hour(
    clocked: tuple[TestClient, Assembled, Clock],
) -> None:
    client, built, clock = clocked
    for _ in range(10):
        register(client)
    refused = client.post("/register", json={"redirect_uris": [LOOPBACK]})
    assert refused.status_code == 429
    assert refused.json()["error"] == "too_many_requests"
    other = TestClient(built.console.app(), base_url=BASE_URL, client=("198.51.100.4", 50000))
    assert other.post("/register", json={"redirect_uris": [LOOPBACK]}).status_code == 201
    clock.advance(timedelta(hours=1))
    register(client)


def test_registration_stops_while_too_many_clients_are_unused(
    client: TestClient, assembled: Assembled
) -> None:
    for n in range(UNUSED_CLIENT_CAP):
        assembled.oauth.register_client(f"synthetic-{n}", None, "{}")
    refused = client.post("/register", json={"redirect_uris": [LOOPBACK]})
    assert refused.status_code == 429
    assert _count(assembled, "oauth_clients") == UNUSED_CLIENT_CAP


@pytest.mark.parametrize(
    ("field", "value"),
    [("state", "s" * (MAX_STATE_LENGTH + 1)), ("code_challenge", "c" * 129)],
)
def test_authorize_refuses_overlong_input_without_storing_it(
    client: TestClient, assembled: Assembled, field: str, value: str
) -> None:
    client_id = register(client)["client_id"]
    _, challenge = pkce()
    sent = client.get(
        authorize_path(client_id, challenge, **{field: value}), follow_redirects=False
    )
    assert sent.status_code == 302
    location = sent.headers["location"]
    assert location.startswith(LOOPBACK)
    assert query_of(location)["error"] == "invalid_request"
    assert _count(assembled, "oauth_requests") == 0


def test_a_client_holds_at_most_ten_open_consent_requests(
    client: TestClient, assembled: Assembled
) -> None:
    client_id = register(client)["client_id"]
    _, challenge = pkce()
    path = authorize_path(client_id, challenge)
    for _ in range(OPEN_REQUESTS_PER_CLIENT):
        sent = client.get(path, follow_redirects=False)
        assert sent.headers["location"].startswith(BASE_URL + "/oauth/authorize?request=")
    refused = client.get(path, follow_redirects=False)
    assert query_of(refused.headers["location"])["error"] == "temporarily_unavailable"
    assert _count(assembled, "oauth_requests") == OPEN_REQUESTS_PER_CLIENT


def test_expired_requests_and_unused_clients_are_swept_while_running(
    clocked: tuple[TestClient, Assembled, Clock],
) -> None:
    client, built, clock = clocked
    abandoned = register(client)["client_id"]
    _, challenge = pkce()
    client.get(authorize_path(abandoned, challenge), follow_redirects=False)
    assert _count(built, "oauth_requests") == 1
    clock.advance(timedelta(minutes=11))
    fresh = register(client)["client_id"]  # registering sweeps (at most every five minutes)
    assert _count(built, "oauth_requests") == 0
    clock.advance(timedelta(days=1))
    client.get(authorize_path(fresh, challenge), follow_redirects=False)  # so does /authorize
    ids = {r[0] for r in built.service.conn.execute("SELECT client_id FROM oauth_clients")}
    assert ids == {fresh}  # the one with a request waiting stays


def test_the_consent_screen_warns_and_shows_when_the_client_registered(
    client: TestClient,
) -> None:
    client_id = register(client)["client_id"]
    _, challenge = pkce()
    sign_in(client)
    page = consent_page(client, authorize_path(client_id, challenge))
    assert "Only allow this if you just started connecting" in page.text
    assert re.search(r"Registered <time datetime=\"[^\"]+Z\"[^>]*>just now</time>", page.text)


def test_the_consent_screen_never_grants_the_capture_scope(client: TestClient) -> None:
    client_id = register(client)["client_id"]
    sign_in(client)
    page = consent_page(client, authorize_path(client_id, pkce()[1]))
    form = consent_form(page, "allow", "capture")  # a personal token's scope only (ADR-022)
    assert client.post("/oauth/authorize", data=form, follow_redirects=False).status_code == 410
