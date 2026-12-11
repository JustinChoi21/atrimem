"""gzip for HTML and JSON (#196): a console page, `/map/data` and static files go out compressed
when the client accepts gzip; `/healthz`, small bodies, `/mcp` and event streams do not, and static
files keep their cache header. The app is assembled the way `atrium serve` does on a synthetic data
folder; every name here is synthetic (REQ-001)."""

from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import StreamingResponse
from starlette.routing import Route
from starlette.testclient import TestClient
from web_samples import DANA, cookie_auth

from atrium.app.web.assets import IMMUTABLE, static_assets
from atrium.app.web.server import GZIP_MIN_BYTES, Console, _Compressed
from atrium.app.wiring import LOCALES_DIR, Assembled, assemble, build_console
from atrium.cli.main import main
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import TokenScope
from atrium.core.i18n import load_catalog

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"  # the example config's server.base_url
GZIP = {"Accept-Encoding": "gzip"}
IDENTITY = {"Accept-Encoding": "identity"}
JSON_RPC = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def assembled(tmp_path: Path) -> Iterator[Assembled]:
    assert main(["--data", str(tmp_path), "init"]) == 0
    built = assemble(DataFolder(tmp_path))
    yield built
    built.service.conn.close()


@pytest.fixture
def browser(assembled: Assembled) -> Iterator[TestClient]:
    """Dana signed in to the same service, the way the console tests sign in."""
    console = build_console(
        assembled.console.settings,
        load_catalog(LOCALES_DIR),
        cookie_auth({DANA.id: DANA}),
        service=assembled.service,
    )
    with TestClient(console.app(), base_url=BASE_URL) as client:
        client.cookies.set("test_session", DANA.id)
        yield client


def test_a_console_page_is_gzipped_when_the_browser_accepts_it(browser: TestClient) -> None:
    response = browser.get("/tasks", headers=GZIP)
    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in response.headers["vary"].lower()
    assert "<html" in response.text  # decodes to the page
    assert response.headers["cache-control"] == "no-store"
    plain = browser.get("/tasks", headers=IDENTITY)
    assert "content-encoding" not in plain.headers
    assert len(plain.content) >= GZIP_MIN_BYTES
    assert int(response.headers["content-length"]) < len(plain.content)


def test_the_map_data_json_is_gzipped(browser: TestClient) -> None:
    response = browser.get("/map/data", headers=GZIP)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    if len(browser.get("/map/data", headers=IDENTITY).content) >= GZIP_MIN_BYTES:
        assert response.headers["content-encoding"] == "gzip"
    assert isinstance(response.json(), dict)


def test_healthz_and_small_bodies_go_out_as_they_are(browser: TestClient) -> None:
    health = browser.get("/healthz", headers=GZIP)
    assert health.json() == {"status": "ok"}
    assert "content-encoding" not in health.headers
    assert "vary" not in health.headers


def test_static_files_keep_their_immutable_cache_header(browser: TestClient) -> None:
    response = browser.get(static_assets().url("app.css"), headers=GZIP)
    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert response.headers["cache-control"] == IMMUTABLE
    assert response.headers["etag"]


def test_mcp_still_answers_and_is_never_compressed(assembled: Assembled) -> None:
    bearer = assembled.tokens.create("P-1", "Sample client", TokenScope.READ, timedelta(days=1))
    headers = {**JSON_RPC, **GZIP, "Authorization": f"Bearer {bearer.token}"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    with TestClient(assembled.console.app(), base_url=BASE_URL) as client:
        response = client.post("/mcp", json=body, headers=headers)
    assert response.status_code == 200
    assert "content-encoding" not in response.headers
    assert len(response.content) >= GZIP_MIN_BYTES  # large enough that gzip would have applied
    tools = {tool["name"] for tool in response.json()["result"]["tools"]}
    assert {"search", "list_activity"} <= tools


def test_an_event_stream_is_sent_as_it_is() -> None:
    async def events() -> AsyncIterator[str]:
        for n in range(3):
            yield f"data: {'x' * GZIP_MIN_BYTES} {n}\n\n"

    async def stream(_request: Request) -> StreamingResponse:
        return StreamingResponse(events(), media_type="text/event-stream")

    async def page(_request: Request) -> StreamingResponse:
        return StreamingResponse(iter(["y" * GZIP_MIN_BYTES * 2]), media_type="text/html")

    console = cast(Console, SimpleNamespace(mcp_paths=frozenset({"/mcp"})))
    app: Any = Starlette(routes=[Route("/events", stream), Route("/page", page)])
    with TestClient(_Compressed(app, console)) as client:
        sent = client.get("/events", headers=GZIP)
        assert "content-encoding" not in sent.headers
        assert sent.text.count("data: ") == 3
        assert client.get("/page", headers=GZIP).headers["content-encoding"] == "gzip"
