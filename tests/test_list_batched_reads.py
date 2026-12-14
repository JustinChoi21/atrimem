"""The console's lists read their rows in a few queries (#218), answering as per-row reads did.

`Service.titles` · `outgoing` · `last_changes` · `activity_brief` must give exactly what
`<type>.get` and `activity.list` give for the same objects, and the Pages and Tasks lists must
make the same number of queries however many rows they show. Every name here is synthetic
(REQ-001).
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, MEMBER, as_object, command, items, make_service
from starlette.testclient import TestClient
from web_samples import DANA, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.wiring import build_console
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.i18n import Catalog
from atrium.core.service import RejectCode, Rejected, Service

pytestmark = pytest.mark.integration
WEB = Via.WEB
ABOUT = "about"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    found = make_service(tmp_path, enabled=("organization", "system", "page"), any_thread=True)
    yield found
    found.conn.close()


@pytest.fixture
def client(service: Service, catalog: Catalog) -> Iterator[TestClient]:
    routes = {t.name: f"/{t.route}" for t in service.active.types}
    auth = cookie_auth({DANA.id: DANA})
    console = build_console(synthetic_settings(type_routes=routes), catalog, auth, service=service)
    with TestClient(console.app(), base_url="https://atrium.example.com") as made:
        made.cookies.set(SESSION_COOKIE, DANA.id)
        yield made


def _page(service: Service, title: str, **more: Any) -> str:
    return service.apply(command("page.create", title=title, body=f"{title} body", **more)).target


def _task(service: Service, title: str) -> str:
    return service.apply(command("task.create", title=title)).target


def _link(service: Service, page_id: str, to: str) -> int:
    added = command("link.add", args={"from": page_id, "rel": ABOUT, "to": to})
    return service.apply(added).seq


def _get(service: Service, object_id: str, type_name: str) -> dict[str, Any]:
    return as_object(service.read(MEMBER, WEB, f"{type_name}.get", {"id": object_id}))


def _workspace(service: Service) -> dict[str, str]:
    """Two pages about tasks (one link removed, one undone), a retracted page, a page by AI."""
    ids = {
        "plan": _page(service, "Launch plan"),
        "notes": _page(service, "Meeting notes"),
        "gone": _page(service, "Old draft"),
        "ai": _page(service, "Agent log"),
        "first": _task(service, "Book the room"),
        "second": _task(service, "Send the agenda"),
        "third": _task(service, "Order lunch"),
    }
    _link(service, ids["plan"], ids["second"])
    _link(service, ids["plan"], ids["first"])
    _link(service, ids["notes"], ids["third"])
    _link(service, ids["notes"], ids["first"])
    removed = command("link.remove", args={"from": ids["notes"], "rel": ABOUT, "to": ids["third"]})
    service.apply(removed)
    undone = _link(service, ids["plan"], ids["third"])
    service.apply(command("commit.undo", seq=undone))
    service.apply(command("page.retract", target=ids["gone"], reason="Duplicate"))
    revised = command("page.revise", target=ids["ai"], via=Via.MCP, client="Helper", body="New")
    service.apply(revised)
    return ids


def test_titles_are_the_title_fields_get_shows_and_leave_out_what_get_would_not_find(
    service: Service,
) -> None:
    ids = _workspace(service)
    asked = [*ids.values(), ADMIN, "W-999", "X-1", "not an id"]
    found = service.titles(MEMBER, WEB, asked)
    expected = {
        object_id: _get(service, object_id, "page" if object_id.startswith("W-") else "task")[
            "fields"
        ]["title"]
        for object_id in ids.values()
    }
    expected[ADMIN] = _get(service, ADMIN, "person")["fields"]["name"]
    assert found == expected  # the retracted page keeps its title, as `get` shows it


def test_outgoing_lists_the_live_links_get_lists_in_the_same_order(service: Service) -> None:
    ids = _workspace(service)
    pages = [ids["plan"], ids["notes"], ids["gone"], ids["ai"]]
    found = service.outgoing(MEMBER, WEB, pages, ABOUT)
    for page_id in pages:
        links = _get(service, page_id, "page")["links"]
        expected = [k["to"] for k in links if k["rel"] == ABOUT and k["from"] == page_id]
        assert found.get(page_id, []) == expected
    assert found[ids["plan"]] == [ids["second"], ids["first"]]  # the undone link is gone
    assert found[ids["notes"]] == [ids["first"]]  # so is the removed one


def test_last_changes_are_the_first_commit_activity_lists_for_each_target(
    service: Service,
) -> None:
    ids = _workspace(service)
    found = service.last_changes(MEMBER, WEB, [*ids.values(), "W-999"])
    assert set(found) == set(ids.values())
    for object_id in ids.values():
        newest = items(
            service.read(MEMBER, WEB, "activity.list", {"target": object_id, "limit": 1})
        )[0]
        assert found[object_id] == {**newest, "events": []}
    assert as_object(found[ids["ai"]])["client"] == "Helper"
    assert as_object(found[ids["plan"]])["action"] == "commit.undo"


def test_the_brief_activity_is_activity_list_without_event_values(service: Service) -> None:
    _workspace(service)
    args: dict[str, JsonValue] = {"via": Via.WEB.value, "limit": 5}
    full = as_object(service.read(MEMBER, WEB, "activity.list", args))
    brief = as_object(service.activity_brief(MEMBER, WEB, args))
    blank = {"before": None, "after": None}
    stripped = [
        {**c, "events": [{**e, **blank} for e in c["events"]]} for c in as_object(full)["items"]
    ]
    assert brief == {**full, "items": stripped}
    assert any(e["target"] for c in brief["items"] for e in c["events"])


@pytest.mark.parametrize(
    "read",
    [
        lambda s: s.titles("P-99", WEB, ["W-1"]),
        lambda s: s.outgoing("P-99", WEB, ["W-1"], ABOUT),
        lambda s: s.last_changes("P-99", WEB, ["W-1"]),
        lambda s: s.activity_brief("P-99", WEB, {}),
    ],
)
def test_the_batched_reads_refuse_someone_who_is_not_a_member(
    service: Service, read: Callable[[Service], object]
) -> None:
    _page(service, "Launch plan")
    with pytest.raises(Rejected) as refused:
        read(service)
    assert refused.value.code is RejectCode.UNKNOWN_ACTOR


def _statements(service: Service, client: TestClient, path: str) -> int:
    seen: list[str] = []
    service.conn.set_trace_callback(seen.append)
    try:
        assert client.get(path).status_code == 200
    finally:
        service.conn.set_trace_callback(None)
    return len(seen)


@pytest.mark.parametrize("path", ["/pages", "/tasks"])
def test_a_list_makes_as_many_queries_for_twelve_rows_as_for_three(
    service: Service, client: TestClient, path: str
) -> None:
    def grow(n: int) -> None:
        for number in range(n):
            target = _task(service, f"Task {number}")
            _link(service, _page(service, f"Page {number}"), target)

    grow(3)
    few = _statements(service, client, path)
    grow(9)
    assert _statements(service, client, path) == few


def test_the_pages_list_rows_show_about_and_the_ai_chip(
    service: Service, client: TestClient
) -> None:
    ids = _workspace(service)
    html = client.get("/pages").text
    assert f'href="/tasks/{ids["second"]}"' in html and "Send the agenda" in html
    assert "Helper" in html  # the last change of the AI-revised page came through MCP
