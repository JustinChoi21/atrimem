"""Review leaves out routine page updates (#155 · REQ-074 · SCR-005): with `[review]
skip_page_kinds`, a commit whose every event updates a page of one of those kinds is not listed
or counted in Review. Page creates, retracts and restores, kind changes and mixed commits still
show; Activity is unchanged. Every name here is synthetic (REQ-001).
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, ALL_TYPES, MEMBER, as_object, command, items, make_service
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.viewer import Viewer
from atrium.app.wiring import build_console
from atrium.core.config.schema import ReviewConfig
from atrium.core.contracts.records import AiConnection, CommitEvent, JsonValue, Via
from atrium.core.i18n import Catalog
from atrium.core.service import RejectCode, Rejected, Service
from atrium.core.store import changelog

pytestmark = pytest.mark.integration
WITH_PAGES = (*ALL_TYPES, "page")
ROUTINE: list[JsonValue] = ["status", "log"]


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    found = make_service(tmp_path, enabled=WITH_PAGES, any_thread=True)
    yield found
    found.conn.close()


def _page(service: Service, title: str, kind: str, via: Via = Via.WEB) -> tuple[str, int]:
    made = service.apply(
        command("page.create", actor=ADMIN, via=via, title=title, body="First", kind=kind)
    )
    assert made.target is not None
    return made.target, made.seq


def _by_ai(
    service: Service, action: str, target: str, base_ver: int | None = None, **args: JsonValue
) -> int:
    made = command(action, MEMBER, Via.MCP, target, base_ver, client="Claude", args=args)
    return service.apply(made).seq


def _review(
    service: Service, skip: JsonValue = None, via: Via | None = Via.MCP
) -> tuple[list[int], int]:
    args: dict[str, JsonValue] = {"limit": 50}
    if via is not None:
        args["via"] = via.value
    if skip is not None:
        args["skip_page_kinds"] = skip
    found = service.read(ADMIN, Via.WEB, "activity.list", args)
    return [row["seq"] for row in items(found)], int(as_object(found)["total"])


# -- the filter (the service read the console's Review makes) --------------------------------------


def test_updates_of_status_and_log_pages_are_left_out_list_and_total_alike(
    service: Service,
) -> None:
    status, _ = _page(service, "[상태] Sample agent", "status")
    log, _ = _page(service, "[결정 기록] Sample agent", "log")
    note, _ = _page(service, "Sample note", "note")
    revised = _by_ai(service, "page.revise", status, body="Now")
    renamed = _by_ai(service, "page.revise", status, title="[상태] Sample agent 2")
    described = _by_ai(service, "page.revise", status, summary="What it does")
    appended = _by_ai(service, "page.append", log, content="- 사용자(2026-11-28): ok")
    edited = _by_ai(service, "page.edit", log, base_ver=2, old="First", new="Second")
    other = _by_ai(service, "page.revise", note, body="Changed")
    assert _review(service, ROUTINE) == ([other], 1)
    every = [other, edited, appended, described, renamed, revised]
    assert _review(service) == (every, 6)  # without the option, nothing is left out


def test_an_empty_list_leaves_review_unchanged(service: Service) -> None:
    status, _ = _page(service, "Sample status", "status")
    revised = _by_ai(service, "page.revise", status, body="Now")
    assert _review(service, []) == _review(service) == ([revised], 1)


def test_creating_retracting_and_restoring_such_a_page_still_show(service: Service) -> None:
    page, created = _page(service, "Sample status", "status", via=Via.MCP)
    retracted = service.apply(command("page.retract", actor=ADMIN, target=page, reason="Dup")).seq
    restored = service.apply(command("page.restore", actor=ADMIN, target=page)).seq
    seqs, total = _review(service, ROUTINE, via=None)
    assert {created, retracted, restored} <= set(seqs)
    assert total == len(seqs)
    assert _review(service, ROUTINE) == ([created], 1)  # the create, made through MCP


def test_a_change_of_kind_is_not_routine(service: Service) -> None:
    note, _ = _page(service, "Sample page", "note")
    to_status = _by_ai(service, "page.revise", note, kind="status")
    routine = _by_ai(service, "page.revise", note, body="Routine now")
    assert _review(service, ["status"]) == ([to_status], 1)  # reclassified: a person looks
    status, _ = _page(service, "Sample status", "status")
    to_note = _by_ai(service, "page.revise", status, kind="note", summary="Not a status")
    assert to_note in _review(service, ["status"])[0]
    assert routine not in _review(service, ["status"])[0]


def test_the_kind_a_page_has_now_decides(service: Service) -> None:
    page, _ = _page(service, "Sample page", "status")
    routine = _by_ai(service, "page.revise", page, body="Routine")
    assert routine not in _review(service, ["status"])[0]
    service.apply(command("page.revise", actor=ADMIN, target=page, kind="note"))
    assert routine in _review(service, ["status"])[0]  # a note now: its updates show again


def test_a_commit_that_also_touches_something_else_still_shows(service: Service) -> None:
    page, _ = _page(service, "Sample status", "status")
    org = service.apply(command("organization.create", actor=ADMIN, name="Sample Works")).target
    assert org is not None
    conn = service.conn
    seq = changelog.insert_commit(
        conn,
        changelog.NewCommit(
            "2026-11-28T09:00:00Z", "mixed-1", "page.revise", MEMBER, Via.MCP, "Claude", {}
        ),
    )
    events = (("page.revised", page), ("organization.updated", org))
    for n, (kind, target) in enumerate(events, start=1):
        changelog.insert_event(conn, CommitEvent(seq, n, kind, target, 2, {}, {"x": 1}))
    conn.commit()
    assert seq in _review(service, ROUTINE)[0]


def test_the_mark_bounds_the_filter_and_the_total_agrees_with_the_list(service: Service) -> None:
    status, _ = _page(service, "Sample status", "status")
    other, _ = _page(service, "Sample log", "log")
    note, _ = _page(service, "Sample note", "note")
    seen = _by_ai(service, "page.revise", note, body="Seen already")
    _by_ai(service, "page.revise", status, body="Routine after the mark")
    to_note = _by_ai(service, "page.revise", other, kind="note")
    fresh = _by_ai(service, "page.revise", note, body="New since the mark")
    args: dict[str, JsonValue] = {"via": "mcp", "after": seen, "skip_page_kinds": ROUTINE}
    found = service.read(ADMIN, Via.WEB, "activity.list", {**args, "limit": 50})
    assert [row["seq"] for row in items(found)] == [fresh, to_note]
    assert as_object(found)["total"] == 2


def test_sensitive_pages_stay_hidden_from_a_connection_and_routine_ones_stay_out(
    service: Service,
) -> None:
    status, _ = _page(service, "Sample status", "status")
    private, _ = _page(service, "Sample private note", "note")
    note, _ = _page(service, "Sample note", "note")
    service.apply(command("page.set_sensitive", actor=ADMIN, target=private, sensitive=True))
    _by_ai(service, "page.revise", status, body="Routine")
    hidden = _by_ai(service, "page.revise", private, body="Private change")
    shown = _by_ai(service, "page.revise", note, body="Plain change")
    args: dict[str, JsonValue] = {"via": "mcp", "limit": 50, "skip_page_kinds": ROUTINE}
    closed = AiConnection("pat-1", sensitive_read=False)
    found = service.read(ADMIN, Via.MCP, "activity.list", args, connection=closed)
    assert [row["seq"] for row in items(found)] == [shown]
    assert as_object(found)["total"] == 1
    assert _review(service, ROUTINE) == ([shown, hidden], 2)  # a person reads both


def test_updates_of_a_retracted_routine_page_stay_out(service: Service) -> None:
    status, _ = _page(service, "Sample status", "status")
    note, _ = _page(service, "Sample note", "note")
    _by_ai(service, "page.revise", status, body="Routine")
    shown = _by_ai(service, "page.revise", note, body="Plain change")
    service.apply(command("page.retract", actor=ADMIN, target=status, reason="Duplicate"))
    service.apply(command("page.retract", actor=ADMIN, target=note, reason="Duplicate"))
    assert _review(service, ROUTINE) == ([shown], 1)  # a retracted note's change still shows


def test_an_unknown_kind_or_a_non_list_is_refused(service: Service) -> None:
    bad_values: list[JsonValue] = [["status", "diary"], "status", [3]]
    for bad in bad_values:
        with pytest.raises(Rejected) as caught:
            _review(service, bad)
        assert caught.value.code is RejectCode.INVALID


def test_with_pages_off_the_option_leaves_nothing_out(tmp_path: Path) -> None:
    off = make_service(tmp_path / "off")
    made = off.apply(command("organization.create", via=Via.MCP, name="Sample Works")).seq
    assert _review(off, ROUTINE) == ([made], 1)
    off.conn.close()


# -- the console -----------------------------------------------------------------------------------

Client = Callable[[Viewer, ReviewConfig | None], TestClient]


@pytest.fixture
def client(service: Service, catalog: Catalog) -> Iterator[Client]:
    made: list[TestClient] = []

    def make(viewer: Viewer, review: ReviewConfig | None) -> TestClient:
        routes = {t.name: f"/{t.route}" for t in service.active.types}
        auth = cookie_auth({v.id: v for v in (DANA, SAM)})
        settings = synthetic_settings(type_routes=routes)
        console = build_console(settings, catalog, auth, service=service, review=review)
        made.append(TestClient(console.app(), base_url="https://atrium.example.com"))
        made[-1].cookies.set(SESSION_COOKIE, viewer.id)
        return made[-1]

    yield make
    for each in made:
        each.close()


def test_review_and_its_badge_leave_routine_updates_out_activity_keeps_them(
    client: Client, service: Service
) -> None:
    status, _ = _page(service, "Agent status board", "status")
    note, _ = _page(service, "Plain note", "note")
    _by_ai(service, "page.revise", status, body="Routine line")
    _by_ai(service, "page.revise", note, body="Worth a look")
    browser = client(DANA, ReviewConfig(skip_page_kinds=("status", "log")))
    html = browser.get("/review").text
    assert "Plain note" in html and "Agent status board" not in html
    assert '<span class="nav-badge">1</span>' in html
    activity = browser.get("/activity?path=ai").text
    assert "Agent status board" in activity and "Plain note" in activity


def test_without_the_option_review_lists_every_ai_change(client: Client, service: Service) -> None:
    status, _ = _page(service, "Agent status board", "status")
    _by_ai(service, "page.revise", status, body="Routine line")
    html = client(DANA, None).get("/review").text
    assert "Agent status board" in html
    assert '<span class="nav-badge">1</span>' in html


def test_nothing_but_routine_updates_reads_as_nothing_to_review(
    client: Client, service: Service
) -> None:
    status, _ = _page(service, "Agent status board", "status")
    _by_ai(service, "page.revise", status, body="Routine line")
    html = client(DANA, ReviewConfig(skip_page_kinds=("status",))).get("/review").text
    assert "Nothing to review" in html and "nav-badge" not in html


def test_one_screen_counts_review_at_most_once(
    client: Client, service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    status, _ = _page(service, "Agent status board", "status")
    note, _ = _page(service, "Plain note", "note")
    _by_ai(service, "page.revise", status, body="Routine line")
    _by_ai(service, "page.revise", note, body="Worth a look")
    browser = client(DANA, ReviewConfig(skip_page_kinds=("status", "log")))
    reads: list[str] = []
    real_read = service.read

    def counted(actor: str, via: Via, action: str, *rest: Any, **kw: Any) -> JsonValue:
        args = rest[0] if rest else kw.get("args")
        if action == "activity.list" and isinstance(args, dict) and "skip_page_kinds" in args:
            reads.append(action)
        return real_read(actor, via, action, *rest, **kw)

    monkeypatch.setattr(service, "read", counted)
    for path in ("/", "/review", "/tasks", "/activity"):
        reads.clear()
        html = browser.get(path).text
        assert '<span class="nav-badge">1</span>' in html, path
        assert len(reads) == 1, path
