"""Route ledger (REQ-010), gates, security headers and error screens of the console shell."""

from collections.abc import Callable

import httpx2
import pytest
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Mount, Route
from starlette.testclient import TestClient
from web_samples import DANA, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.routes import REQ_010_PUBLIC, ROUTES, Access, RouteSpec
from atrium.app.web.security import CSRF_COOKIE, CSRF_FIELD
from atrium.app.web.viewer import Viewer
from atrium.app.wiring import build_console
from atrium.core.i18n import Catalog

pytestmark = pytest.mark.integration
MakeClient = Callable[..., TestClient]


def _app_routes(client: TestClient) -> dict[str, frozenset[str]]:
    found: dict[str, frozenset[str]] = {}
    for route in client.app.routes:  # type: ignore[attr-defined]
        if isinstance(route, Mount):
            found[route.path] = frozenset({"GET"})
        elif isinstance(route, Route):
            found[route.path] = frozenset(route.methods or ()) - {"HEAD"}
    return found


def test_the_app_serves_exactly_the_ledger(make_client: MakeClient) -> None:
    ledger = {spec.path: spec.methods for spec in ROUTES}
    assert _app_routes(make_client()) == ledger


def test_public_routes_are_only_the_req_010_surfaces() -> None:
    public = {spec.path for spec in ROUTES if spec.access is Access.PUBLIC}
    assert public <= set(REQ_010_PUBLIC)
    assert {"/healthz", "/static"} <= public
    oauth = {spec.path for spec in ROUTES if spec.access is Access.OAUTH}
    assert oauth <= set(REQ_010_PUBLIC)  # no session, so they are REQ-010 surfaces too
    assert not any(spec.needs_csrf for spec in ROUTES if spec.access is Access.OAUTH)


SESSION_ROUTES = [s for s in ROUTES if s.access is Access.SESSION]


@pytest.mark.parametrize("spec", SESSION_ROUTES, ids=[s.name for s in SESSION_ROUTES])
def test_every_session_route_refuses_a_stranger(make_client: MakeClient, spec: RouteSpec) -> None:
    method = sorted(spec.methods)[0]
    response = make_client().request(method, spec.path, follow_redirects=False)
    assert response.status_code == 401
    assert "Sign in required" in response.text
    assert "nav-link" not in response.text


def test_unknown_paths_look_the_same_as_protected_ones_to_a_stranger(
    make_client: MakeClient,
) -> None:
    assert make_client().get("/no/such/page").status_code == 401
    signed_in = make_client(DANA).get("/no/such/page")
    assert signed_in.status_code == 404
    assert "Page not found" in signed_in.text and 'href="/"' in signed_in.text


def test_healthz_answers_without_sign_in_with_status_only(make_client: MakeClient) -> None:
    response = make_client().get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_static_files_are_public(make_client: MakeClient) -> None:
    response = make_client().get("/static/tokens.css")
    assert response.status_code == 200
    assert "--accent" in response.text


def _post_collapse(client: TestClient, token: str | None) -> httpx2.Response:
    data = {"next": "/"}
    if token is not None:
        data[CSRF_FIELD] = token
    return client.post("/nav/collapse", data=data, follow_redirects=False)


def test_a_post_without_the_csrf_token_is_refused(make_client: MakeClient) -> None:
    client = make_client(DANA)
    client.get("/")
    response = _post_collapse(client, None)
    assert response.status_code == 403
    assert _post_collapse(client, "forged").status_code == 403


def test_a_post_with_the_csrf_token_redirects_with_303(make_client: MakeClient) -> None:
    client = make_client(DANA)
    client.get("/")
    response = _post_collapse(client, client.cookies[CSRF_COOKIE])
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert 'class="nav-rail"' in client.get("/").text


def test_the_collapse_redirect_never_leaves_the_site(make_client: MakeClient) -> None:
    client = make_client(DANA)
    client.get("/")
    for target in ("//evil.example", "https://evil.example/", "javascript:alert(1)"):
        response = client.post(
            "/nav/collapse",
            data={"next": target, CSRF_FIELD: client.cookies[CSRF_COOKIE]},
            follow_redirects=False,
        )
        assert response.headers["location"] == "/"


@pytest.mark.parametrize("path", ["/", "/healthz", "/static/app.css", "/missing"])
def test_every_response_carries_the_security_headers(make_client: MakeClient, path: str) -> None:
    headers = make_client(DANA).get(path).headers
    csp = headers["content-security-policy"]
    assert "default-src 'self'" in csp and "script-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["strict-transport-security"].startswith("max-age=")


def test_the_csrf_cookie_is_httponly_and_lax(make_client: MakeClient) -> None:
    cookie = make_client().get("/healthz").headers["set-cookie"]
    assert cookie.startswith(f"{CSRF_COOKIE}=")
    assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()
    assert "secure" in cookie.lower()


def test_no_hsts_when_served_over_plain_http(make_client: MakeClient) -> None:
    headers = make_client(base_url="http://localhost:8000").get("/healthz").headers
    assert "strict-transport-security" not in headers


def _request(viewer: Viewer | None) -> Request:
    scope = {"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""}
    request = Request(scope)
    request.state.viewer = viewer
    return request


@pytest.mark.parametrize("status", [403, 404, 409, 500])
def test_error_screens_render_outside_the_shell_with_a_home_link(
    catalog: Catalog, status: int
) -> None:
    console = build_console(synthetic_settings(), catalog)
    response = console.error(_request(DANA), status)
    body = bytes(response.body).decode()
    assert response.status_code == status
    assert f"Error {status}" in body and 'href="/"' in body
    assert "nav-link" not in body
    assert response.headers["content-security-policy"]


def test_the_401_screen_links_to_sign_in_and_back(make_client: MakeClient) -> None:
    body = make_client().post("/nav/collapse").text
    assert "Error 401" in body and "nav-link" not in body
    assert 'href="/login?next=%2Fnav%2Fcollapse">Sign in</a>' in body
    assert 'href="/login">Sign in</a>' in make_client().get("/").text


def test_an_unexpected_failure_renders_the_500_screen(catalog: Catalog) -> None:
    console = build_console(synthetic_settings(), catalog, cookie_auth({DANA.id: DANA}))

    async def broken(_request: Request) -> Response:
        raise RuntimeError("synthetic failure")

    console.home = broken  # type: ignore[method-assign,assignment]
    with TestClient(console.app(), raise_server_exceptions=False) as client:
        client.cookies.set(SESSION_COOKIE, DANA.id)
        response = client.get("/")
    assert response.status_code == 500
    assert "Something went wrong" in response.text
    assert "synthetic failure" not in response.text
