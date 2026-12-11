"""The console's public surface before go-live (issue #32) — synthetic.

Request bodies have a ceiling the console checks before reading them, sign-in runs scrypt off the
event loop, and the access log never holds a one-time link token. (`/healthz` without the version:
`test_web_routes.py`.)
"""

import asyncio
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from auth_samples import SAM_EMAIL, AuthWorkspace, auth_workspace, synthetic_password
from starlette.testclient import TestClient
from web_samples import DANA, SAM, cookie_auth, synthetic_settings

from atrium.app.web import server
from atrium.app.web.security import CSRF_COOKIE, CSRF_FIELD
from atrium.app.web.sessions import SessionAuth
from atrium.app.wiring import build_console
from atrium.core.i18n import Catalog

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"
KEY = bytes(range(32))  # synthetic session key
MIB = 1024 * 1024
CHUNK = 64 * 1024


def _app(catalog: Catalog) -> Any:
    auth = cookie_auth({v.id: v for v in (DANA, SAM)})
    return build_console(synthetic_settings(), catalog, auth).app()


def _post_scope(path: str, length: int | None) -> dict[str, Any]:
    headers = [
        (b"host", b"atrium.example.com"),
        (b"content-type", b"application/x-www-form-urlencoded"),
    ]
    if length is not None:
        headers.append((b"content-length", str(length).encode()))
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("203.0.113.7", 50000),
        "server": ("atrium.example.com", 443),
    }


def _drive(app: Any, scope: dict[str, Any], chunks: int) -> tuple[int, int]:
    """Send up to `chunks` 64 KiB chunks; return (status, chunks the app asked for)."""
    asked = 0
    status = 0

    async def receive() -> dict[str, Any]:
        nonlocal asked
        asked += 1
        more = asked < chunks
        return {"type": "http.request", "body": b"x" * CHUNK, "more_body": more}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]

    asyncio.run(app(scope, receive, send))
    return status, asked


# -- body ceiling ----------------------------------------------------------------------------------


def test_a_declared_body_over_one_mib_gets_413_without_being_read(catalog: Catalog) -> None:
    status, asked = _drive(_app(catalog), _post_scope("/login", 2 * MIB), chunks=32)
    assert status == 413
    assert asked == 0


def test_an_undeclared_body_stops_being_read_at_one_mib(catalog: Catalog) -> None:
    status, asked = _drive(_app(catalog), _post_scope("/login", None), chunks=1000)
    assert status == 413
    assert asked <= MIB // CHUNK + 1


def test_the_ceiling_answers_before_sign_in(catalog: Catalog) -> None:
    status, _ = _drive(_app(catalog), _post_scope("/people/new", 2 * MIB), chunks=32)
    assert status == 413


def test_a_413_carries_the_security_headers(make_client: Any) -> None:
    client: TestClient = make_client()
    response = client.post("/login", content=b"x" * (MIB + 1))
    assert response.status_code == 413
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_form_under_the_ceiling_is_read_as_before(make_client: Any) -> None:
    client: TestClient = make_client(DANA)
    response = client.post("/people/new", data={"name": "x" * (MIB // 2)})
    assert response.status_code == 403  # read, then refused for the missing CSRF token


# -- sign in off the event loop --------------------------------------------------------------------


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[AuthWorkspace]:
    yield from auth_workspace(tmp_path)


def test_the_console_signs_in_through_the_non_blocking_path(
    ws: AuthWorkspace, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws.set_password(ws.sam, synthetic_password())

    def blocking(*_args: object) -> None:
        raise AssertionError("the console must not run scrypt on the event loop")

    monkeypatch.setattr(ws.accounts, "sign_in", blocking)
    console = build_console(
        synthetic_settings(), catalog, SessionAuth(ws.accounts, KEY), ws.accounts
    )
    with TestClient(console.app(), base_url=BASE_URL) as client:
        client.get("/login")
        data = {
            "email": SAM_EMAIL,
            "password": synthetic_password(),
            CSRF_FIELD: client.cookies[CSRF_COOKIE],
        }
        assert client.post("/login", data=data, follow_redirects=False).status_code == 303


# -- access log ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "shown"),
    [
        ("/invite/AbC_dEf-123", "/invite/[redacted]"),
        ("/invite/AbC_dEf-123?lang=ko", "/invite/[redacted]?lang=ko"),
        ("/oauth/authorize?request=AbC_dEf-123", "/oauth/authorize?request=[redacted]"),
        (
            "/login?next=%2Foauth%2Fauthorize%3Frequest%3DAbC_dEf-123",
            "/login?next=%2Foauth%2Fauthorize%3Frequest%3D[redacted]",
        ),
        ("/people?page=2", "/people?page=2"),
    ],
)
def test_the_access_log_hides_one_time_link_tokens(path: str, shown: str) -> None:
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("203.0.113.7:50000", "GET", path, "1.1", 200), None,
    )  # fmt: skip
    assert server.RedactLinkTokens().filter(record)
    assert record.getMessage() == f'203.0.113.7:50000 - "GET {shown} HTTP/1.1" 200'
    assert "AbC_dEf-123" not in record.getMessage()


def test_serving_puts_the_redaction_on_the_access_log(
    catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    def started(self: uvicorn.Server, sockets: object = None) -> None:
        self.started = True

    monkeypatch.setattr(uvicorn.Server, "run", started)
    access = logging.getLogger("uvicorn.access")
    before = list(access.filters)
    try:
        server.serve(_app(catalog), "127.0.0.1", 8000)
        server.serve(_app(catalog), "127.0.0.1", 8000)
        added = [f for f in access.filters if f not in before]
        assert len(added) == 1 and isinstance(added[0], server.RedactLinkTokens)
    finally:
        access.filters[:] = before
