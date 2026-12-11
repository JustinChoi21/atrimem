"""합성(synthetic) 데이터 전용 테스트 트리 — 실데이터·실명은 어떤 픽스처에도 넣지 않는다."""

from collections.abc import Callable, Iterator

import pytest
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.viewer import Viewer
from atrium.app.wiring import LOCALES_DIR, build_console
from atrium.core.i18n import Catalog, load_catalog


@pytest.fixture(scope="session")
def catalog() -> Catalog:
    return load_catalog(LOCALES_DIR)


@pytest.fixture
def make_client(catalog: Catalog) -> Iterator[Callable[..., TestClient]]:
    """콘솔 앱 조립 fixture(TEST-PLAN §2 — 한 곳). `signed_in`이면 그 보는 이로 요청한다."""
    clients: list[TestClient] = []

    def make(signed_in: Viewer | None = None, **settings: object) -> TestClient:
        auth = cookie_auth({v.id: v for v in (DANA, SAM)})
        console = build_console(synthetic_settings(**settings), catalog, auth)
        client = TestClient(console.app(), base_url="https://atrium.example.com")
        if signed_in is not None:
            client.cookies.set(SESSION_COOKIE, signed_in.id)
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.close()
