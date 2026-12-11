"""`[server] trusted_proxies` (issue 177): whose X-Forwarded-For the sign-in limit believes.

Behind a container's bridge network every visitor reaches the app from the bridge gateway. The
console runs inside the same proxy-headers layer `atrium serve` gives uvicorn (`server_config`), so
these tests see the address the sign-in limit sees. Synthetic accounts and documentation addresses.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from auth_samples import AuthWorkspace, auth_workspace
from starlette.testclient import TestClient
from web_samples import synthetic_settings

from atrium.app.web import proxies, server
from atrium.app.web.security import CSRF_COOKIE, CSRF_FIELD
from atrium.app.web.sessions import SessionAuth
from atrium.app.wiring import build_console
from atrium.cli import main as cli
from atrium.core.i18n import Catalog

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"
KEY = bytes(range(32))  # synthetic session key
GATEWAY = "172.17.0.1"  # the bridge gateway every visitor seems to come from
STRANGER = "172.17.0.9"  # a peer nobody listed
VISITOR, OTHER_VISITOR = "198.51.100.7", "198.51.100.8"
LIMIT = 5  # ADR-006 ①


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AuthWorkspace]:
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)  # uvicorn's own override
    yield from auth_workspace(tmp_path)


def _client(ws: AuthWorkspace, catalog: Catalog, proxies: tuple[str, ...], peer: str) -> Any:
    console = build_console(
        synthetic_settings(), catalog, SessionAuth(ws.accounts, KEY), ws.accounts
    )
    config = server.server_config(console.app(), "127.0.0.1", 8000, proxies)
    config.load()  # wraps the app the way `uvicorn.Server` does
    return TestClient(config.loaded_app, base_url=BASE_URL, client=(peer, 40000))


def _seen(ws: AuthWorkspace, monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """The addresses the sign-in limit is given."""
    seen: list[str | None] = []
    original = ws.accounts.sign_in_async

    async def spy(email: str, password: str, ip: str | None, known: bool = False) -> Any:
        seen.append(ip)
        return await original(email, password, ip, known)

    monkeypatch.setattr(ws.accounts, "sign_in_async", spy)
    return seen


def _fail(client: TestClient, forwarded: str | None, email: str = "nobody@example.com") -> int:
    client.get("/login")
    headers = {"X-Forwarded-For": forwarded} if forwarded else {}
    data = {"email": email, "password": "wrong", CSRF_FIELD: client.cookies[CSRF_COOKIE]}
    return client.post("/login", data=data, headers=headers).status_code


def test_without_the_setting_uvicorns_default_trust_is_kept() -> None:
    app = server.server_config(None, "127.0.0.1", 8000)  # type: ignore[arg-type]
    plain = uvicorn.Config(None)  # type: ignore[arg-type]
    assert app.forwarded_allow_ips == plain.forwarded_allow_ips  # today's behaviour


def test_without_the_setting_every_visitor_is_the_gateway(
    ws: AuthWorkspace, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _seen(ws, monkeypatch)
    with _client(ws, catalog, (), GATEWAY) as client:
        for _ in range(LIMIT):
            assert _fail(client, VISITOR) == 401
        assert _fail(client, OTHER_VISITOR, "other@example.com") == 429  # one shared address
    assert set(seen) == {GATEWAY}


def test_a_listed_proxy_passes_on_the_visitors_address(
    ws: AuthWorkspace, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _seen(ws, monkeypatch)
    with _client(ws, catalog, (GATEWAY,), GATEWAY) as client:
        for _ in range(LIMIT):
            assert _fail(client, VISITOR) == 401
        assert _fail(client, VISITOR, "other@example.com") == 429  # the visitor is limited …
        assert _fail(client, OTHER_VISITOR, "other@example.com") == 401  # … not everyone
    assert seen == [VISITOR] * (LIMIT + 1) + [OTHER_VISITOR]


def test_a_listed_network_counts_like_an_address(
    ws: AuthWorkspace, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _seen(ws, monkeypatch)
    with _client(ws, catalog, ("172.17.0.0/16",), STRANGER) as client:
        _fail(client, VISITOR)
    assert seen == [VISITOR]


def test_an_unlisted_peers_forwarded_header_is_ignored(
    ws: AuthWorkspace, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _seen(ws, monkeypatch)
    with _client(ws, catalog, (GATEWAY,), STRANGER) as client:
        _fail(client, VISITOR)  # a client naming its own address
    assert seen == [STRANGER]


def test_serve_hands_the_configured_proxies_to_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == cli.EXIT_OK
    config = data / "config" / "atrium.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(
        text.replace("[server]\n", '[server]\ntrusted_proxies = ["172.18.0.0/16"]\n', 1),
        encoding="utf-8",
    )
    given: list[tuple[str, ...]] = []
    monkeypatch.setattr(cli, "serve", lambda _app, _host, _port, proxies: given.append(proxies))
    assert cli.main(["--data", str(data), "serve", "--port", "8799"]) == cli.EXIT_OK
    assert given == [("172.18.0.0/16",)]


# -- a proxy nobody listed (issue 199) -----------------------------------------------------------


def _warnings(monkeypatch: pytest.MonkeyPatch) -> list[tuple[object, ...]]:
    said: list[tuple[object, ...]] = []
    monkeypatch.setattr(proxies.LOGGER, "warning", lambda *args: said.append(args))
    return said


def test_an_unlisted_proxy_is_named_in_the_server_log_once(
    ws: AuthWorkspace, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _warnings(monkeypatch)
    with _client(ws, catalog, (), GATEWAY) as client:
        _fail(client, VISITOR)
        _fail(client, OTHER_VISITOR)
    assert len(said) == 1
    message, *names = said[0]
    assert names == [GATEWAY, GATEWAY] and "trusted_proxies" in str(message)


def test_a_listed_proxy_raises_no_warning(
    ws: AuthWorkspace, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _warnings(monkeypatch)
    with _client(ws, catalog, (GATEWAY,), GATEWAY) as client:
        _fail(client, VISITOR)
    assert said == []


def test_requests_without_proxy_headers_raise_no_warning(
    ws: AuthWorkspace, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _warnings(monkeypatch)
    with _client(ws, catalog, (), GATEWAY) as client:
        _fail(client, None)
    assert said == []


@pytest.mark.parametrize(
    ("headers", "client", "ignored"),
    [
        ({"x-forwarded-for": VISITOR}, VISITOR, False),  # taken from the header
        ({"x-forwarded-for": f"{VISITOR}, {GATEWAY}"}, VISITOR, False),
        ({"x-forwarded-for": VISITOR}, GATEWAY, True),  # the header was not believed
        ({"forwarded": f"for={VISITOR}"}, GATEWAY, True),  # uvicorn never reads this one
        ({"x-real-ip": VISITOR}, GATEWAY, True),
        ({}, GATEWAY, False),
        ({"x-forwarded-for": VISITOR}, None, False),  # no address to name
    ],
)
def test_forwarding_is_ignored_only_when_the_address_did_not_come_from_it(
    headers: dict[str, str], client: str | None, ignored: bool
) -> None:
    assert proxies.forwarding_ignored(headers, client) is ignored


def test_the_warning_names_a_bounded_number_of_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    said = _warnings(monkeypatch)
    watch = proxies.ForwardingWatch()
    for n in range(proxies.WARNED_ADDRESSES + 10):
        watch.check({"x-forwarded-for": VISITOR}, f"10.0.0.{n}")
    assert len(said) == proxies.WARNED_ADDRESSES
