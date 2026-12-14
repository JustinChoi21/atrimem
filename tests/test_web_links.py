"""Links at `/links` (SCR-078 · issue 221) and the "also on" line under a detail screen's external
refs: every reference grouped by host with the items that carry it, filters that combine, pages, and
the reverse lookup to the other items. Synthetic names and links only.
"""

import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from service_samples import ADMIN, ALL_TYPES, MEMBER, command, make_service
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web import entity_pages, link_pages
from atrium.app.web.viewer import Viewer
from atrium.app.wiring import build_console
from atrium.core.contracts.records import JsonValue
from atrium.core.i18n import Catalog
from atrium.core.service import Service

pytestmark = pytest.mark.integration
Client = Callable[[Viewer], TestClient]
BASE_URL = "https://atrium.example.com"
DRIVE = "https://drive.google.com/drive/folders/"
CODE = "https://code.example.com/sample/repo"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    found = make_service(tmp_path, enabled=(*ALL_TYPES, "page"), any_thread=True)
    yield found
    found.conn.close()


@pytest.fixture
def client(service: Service, catalog: Catalog) -> Iterator[Client]:
    made: list[TestClient] = []

    def make(viewer: Viewer) -> TestClient:
        routes = {t.name: f"/{t.route}" for t in service.active.types}
        auth = cookie_auth({v.id: v for v in (DANA, SAM)})
        console = build_console(
            synthetic_settings(type_routes=routes), catalog, auth, service=service
        )
        made.append(TestClient(console.app(), base_url=BASE_URL))
        made[-1].cookies.set(SESSION_COOKIE, viewer.id)
        return made[-1]

    yield make
    for each in made:
        each.close()


def _page(service: Service, title: str) -> str:
    return service.apply(command("page.create", actor=MEMBER, title=title, body="Body")).target


def _task(service: Service, title: str) -> str:
    return service.apply(command("task.create", actor=MEMBER, title=title)).target


def _ref(service: Service, target: str, **ref: JsonValue) -> None:
    service.apply(command("external_ref.add", args={"object": target, **ref}))


def _section(html: str, host: str) -> str:
    found = re.search(rf'<h2 id="links-host-\d+">{re.escape(host)}</h2>.*?</section>', html, re.S)
    assert found is not None, host
    return found.group(0)


@pytest.fixture
def linked(service: Service) -> dict[str, str]:
    ids = {
        "plan": _page(service, "Garden plan"),
        "notes": _page(service, "Kitchen notes"),
        "errand": _task(service, "Buy seed trays"),
    }
    folder = {"ext_id": "gdrive:abc", "label": "workspace/garden"}
    _ref(service, ids["plan"], url=DRIVE + "abc", **folder)
    _ref(service, ids["errand"], url=DRIVE + "abc", **folder)
    _ref(service, ids["notes"], url=DRIVE + "xyz", ext_id="gdrive:xyz", label="workspace/kitchen")
    _ref(service, ids["plan"], url=CODE, label="Sample repo")
    return ids


def test_links_lists_every_reference_by_host_with_its_items(
    client: Client, linked: dict[str, str]
) -> None:
    response = client(DANA).get("/links")
    html = response.text
    assert response.status_code == 200 and "<h1>Links</h1>" in html
    drive = _section(html, "drive.google.com")
    assert (
        f'<a href="{DRIVE}abc" rel="noopener noreferrer" target="_blank">workspace/garden</a>'
        in drive
    )
    assert "<code>gdrive:abc</code>" in drive
    assert f'href="/pages/{linked["plan"]}"' in drive and "Garden plan" in drive
    assert f'href="/tasks/{linked["errand"]}"' in drive and "(Task)" in drive
    assert "workspace/kitchen" in drive
    assert "Sample repo" in _section(html, "code.example.com")
    assert html.index("code.example.com</h2>") < html.index("drive.google.com</h2>")
    assert "3 links" in html
    assert '<option value="drive.google.com">drive.google.com (2)</option>' in html


def test_filters_combine_and_each_chip_removes_one(client: Client, linked: dict[str, str]) -> None:
    browser = client(DANA)
    html = browser.get("/links?host=drive.google.com&label=KITCHEN").text
    assert "workspace/kitchen" in html and "workspace/garden" not in html
    assert "Sample repo" not in html and "1 link" in html
    assert 'href="/links?label=KITCHEN"' in html  # the host chip's remove link
    assert 'href="/links?host=drive.google.com"' in html  # the label chip's remove link
    prefixed = browser.get("/links?prefix=gdrive:").text
    assert "workspace/garden" in prefixed and "Sample repo" not in prefixed
    none = browser.get("/links?prefix=gdrive:&host=code.example.com").text
    assert "No matches" in none and 'href="/links">Clear filters</a>' in none


def test_an_empty_store_says_how_to_add_a_link(client: Client) -> None:
    html = client(DANA).get("/links").text
    assert "No external links yet" in html


def test_sensitive_items_carry_the_badge(
    client: Client, service: Service, linked: dict[str, str]
) -> None:
    service.apply(command("page.set_sensitive", actor=ADMIN, target=linked["plan"], sensitive=True))
    drive = _section(client(DANA).get("/links").text, "drive.google.com")
    assert "Garden plan" in drive and "Sensitive" in drive


def test_a_long_list_pages(
    client: Client, service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(link_pages, "PAGE_SIZE", 2)
    page = _page(service, "Reading list")
    for n in range(5):
        _ref(service, page, url=f"https://docs.example.com/d/{n}", label=f"Doc {n}")
    browser = client(DANA)
    first = browser.get("/links").text
    assert "Doc 0" in first and "Doc 2" not in first and "Page 1 of 3" in first
    assert 'href="/links?page=2">Next</a>' in first
    last = browser.get("/links?page=3").text
    assert "Doc 4" in last and 'href="/links?page=2">Previous</a>' in last


def test_the_sidebar_and_korean_screen_have_links(client: Client, linked: dict[str, str]) -> None:
    assert re.search(r'href="/links"[^>]*>.*?Links<', client(DANA).get("/").text, re.S)
    korean = client(SAM).get("/links").text
    assert "<h1>링크</h1>" in korean and "링크 3개" in korean


# -- the reverse lookup on detail screens ----------------------------------------------------------


def test_a_detail_screen_names_the_other_items_on_each_ref(
    client: Client, linked: dict[str, str]
) -> None:
    html = client(DANA).get(f"/pages/{linked['plan']}").text
    assert "Also on 1 other item:" in html
    also = html[html.index("Also on 1 other item:") :]
    assert f'href="/tasks/{linked["errand"]}"' in also[: also.index("</span>")]
    assert html.count('class="ref-also"') == 1  # the repository is on this page only
    korean = client(SAM).get(f"/tasks/{linked['errand']}").text
    assert "다른 항목 1개에도 있음:" in korean and "Garden plan" in korean


def test_past_the_shown_few_the_line_links_to_the_whole_list(
    client: Client, service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(entity_pages, "ALSO_SHOWN", 2)
    pages = [_page(service, f"Page {n}") for n in range(4)]
    for page in pages:
        _ref(service, page, url=CODE, label="Sample repo")
    html = client(DANA).get(f"/pages/{pages[0]}").text
    line = html[html.index('class="ref-also"') :]
    line = line[: line.index("</span>")]
    assert "Also on 3 other items:" in line and line.count('href="/pages/') == 2
    assert 'href="/links?url=https%3A%2F%2Fcode.example.com%2Fsample%2Frepo">See all</a>' in line
    narrowed = client(DANA).get("/links?url=" + CODE).text
    assert "Sample repo" in narrowed and "Link: " + CODE in narrowed
