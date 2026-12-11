"""The page tree — `parent` and the relation `child_of` (#65 · ADR-013 ③ Amendment 2026-11-23).

A page sits under at most one parent page. The field is the record; `links` follows it, so
`link`/`unlink` cannot touch `child_of`. The tree rules (atrium/core/domain/page.py) refuse a loop,
a retracted or missing parent and a seventh level, and leave nothing behind when they do. Moving a
page is `page.moved` and undoes like any field change — unless the tree changed meanwhile so that
the old parent would now close a loop, which Undo refuses as `changed_after`. Synthetic data only.
"""

from dataclasses import replace
from pathlib import Path

import pytest
from service_samples import ADMIN, ALL_TYPES, as_object, command, items, make_service

from atrium.core.contracts.records import JsonValue, TokenScope, Via
from atrium.core.domain.page import MAX_PAGE_DEPTH
from atrium.core.service import RejectCode, Rejected, Service
from atrium.core.store import relations

pytestmark = pytest.mark.integration


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path, enabled=(*ALL_TYPES, "page"))


def page(service: Service, title: str, parent: str | None = None) -> str:
    fields: dict[str, JsonValue] = {"title": title, "body": f"{title} 본문"}
    if parent is not None:
        fields["parent"] = parent
    return service.apply(command("page.create", args=fields)).target


def move(service: Service, page_id: str, parent: str | None) -> int:
    return service.apply(command("page.revise", target=page_id, parent=parent)).seq


def parent_of(service: Service, page_id: str) -> JsonValue:
    found = as_object(service.read(ADMIN, Via.WEB, "page.get", {"id": page_id}))
    parent: JsonValue = as_object(found["fields"])["parent"]
    return parent


def child_links(service: Service, page_id: str) -> set[str]:
    """The live `child_of` links from this page — the field's mirror."""
    return {
        link.to_id
        for link in relations.links_of(service.conn, page_id)
        if link.from_id == page_id and link.rel == "child_of"
    }


def refusal(service: Service, action: str, **kwargs: JsonValue) -> Rejected:
    with pytest.raises(Rejected) as caught:
        service.apply(command(action, **kwargs))  # type: ignore[arg-type]
    return caught.value


def chain(service: Service, levels: int) -> list[str]:
    """`levels` pages, each under the one before — the first is top level."""
    made: list[str] = []
    for n in range(levels):
        made.append(page(service, f"단계 {n + 1}", made[-1] if made else None))
    return made


def state(service: Service) -> tuple[int, int]:
    commits = service.conn.execute("SELECT count(*) FROM commits").fetchone()[0]
    links = service.conn.execute("SELECT count(*) FROM links").fetchone()[0]
    return int(commits), int(links)


# -- the field and its mirror ----------------------------------------------------------------------


def test_setting_changing_and_clearing_the_parent_keeps_child_of_in_step(service: Service) -> None:
    area = page(service, "영역")
    other = page(service, "다른 영역")
    note = page(service, "메모", area)
    assert (parent_of(service, note), child_links(service, note)) == (area, {area})
    move(service, note, other)
    assert (parent_of(service, note), child_links(service, note)) == (other, {other})
    move(service, note, None)
    assert (parent_of(service, note), child_links(service, note)) == (None, set())


def test_the_common_update_also_moves_a_page(service: Service) -> None:
    area, note = page(service, "영역"), page(service, "메모")
    service.apply(command("page.update", target=note, parent=area))
    assert child_links(service, note) == {area}


@pytest.mark.parametrize("action", ["link.add", "link.remove"])
def test_child_of_cannot_be_linked_or_unlinked_by_hand(service: Service, action: str) -> None:
    area, note = page(service, "영역"), page(service, "메모")
    if action == "link.remove":
        move(service, note, area)
    rel: dict[str, JsonValue] = {"from": note, "rel": "child_of", "to": area}
    assert refusal(service, action, args=rel).code is RejectCode.FIELD_OWNED


# -- refusals --------------------------------------------------------------------------------------


def test_a_page_cannot_be_its_own_parent_or_sit_under_its_descendant(service: Service) -> None:
    top, middle, bottom = chain(service, 3)
    before = state(service)
    for parent in (top, middle, bottom):
        refused = refusal(service, "page.revise", target=top, parent=parent)
        assert refused.code is RejectCode.INVALID
        assert [(e.field, e.code) for e in refused.errors] == [("parent", "cycle")]
    assert (state(service), parent_of(service, top)) == (before, None)


def test_a_retracted_or_missing_parent_is_refused(service: Service) -> None:
    gone, note = page(service, "옛 영역"), page(service, "메모")
    service.apply(command("page.retract", actor=ADMIN, target=gone, reason="정리"))
    before = state(service)
    retracted = refusal(service, "page.revise", target=note, parent=gone)
    missing = refusal(service, "page.revise", target=note, parent="W-999")
    created = refusal(service, "page.create", title="새 메모", parent=gone)
    assert [e.code for e in retracted.errors] == ["parent_retracted"]
    assert [e.code for e in missing.errors] == ["not_found"]
    assert [e.code for e in created.errors] == ["parent_retracted"]
    assert (state(service), child_links(service, note)) == (before, set())


def test_a_seventh_level_is_refused_on_create_and_on_move(service: Service) -> None:
    levels = chain(service, MAX_PAGE_DEPTH)
    deepest = levels[-1]
    assert [
        e.code for e in refusal(service, "page.create", title="7단", parent=deepest).errors
    ] == ["too_deep"]
    loose = page(service, "떠 있는 페이지")
    page(service, "그 아래", loose)  # a subtree two levels high
    refused = refusal(service, "page.revise", target=loose, parent=levels[-2])
    assert [(e.code, e.params) for e in refused.errors] == [("too_deep", {"max": MAX_PAGE_DEPTH})]
    move(service, loose, levels[-3])  # 4 + 2 = 6 levels fits
    assert parent_of(service, loose) == levels[-3]


def test_a_read_token_cannot_move_a_page(service: Service) -> None:
    area, note = page(service, "영역"), page(service, "메모")
    read_only = replace(
        command("page.revise", via=Via.MCP, target=note, parent=area), scope=TokenScope.READ
    )
    with pytest.raises(Rejected) as caught:
        service.apply(read_only)
    assert caught.value.code is RejectCode.OUT_OF_SCOPE
    assert parent_of(service, note) is None


# -- moved and undo --------------------------------------------------------------------------------


def test_moving_only_the_parent_is_a_moved_event_that_undo_reverses(service: Service) -> None:
    area, other = page(service, "영역"), page(service, "다른 영역")
    note = page(service, "메모", area)
    seq = move(service, note, other)
    event = service.conn.execute("SELECT type FROM commit_events WHERE seq = ?", (seq,)).fetchone()
    assert event == ("page.moved",)
    service.apply(command("commit.undo", seq=seq))
    assert (parent_of(service, note), child_links(service, note)) == (area, {area})


def test_undo_refuses_to_bring_back_a_parent_that_now_closes_a_loop(service: Service) -> None:
    a, b = page(service, "A"), page(service, "B")
    move(service, b, a)  # B under A
    to_top = move(service, b, None)  # B to the top
    move(service, a, b)  # A under B
    refused = refusal(service, "commit.undo", seq=to_top)
    assert (refused.code, refused.params) == (RejectCode.CHANGED_AFTER, {"target": b})
    assert (parent_of(service, a), parent_of(service, b)) == (b, None)


def test_undo_refuses_a_parent_that_would_now_be_too_deep(service: Service) -> None:
    levels = chain(service, MAX_PAGE_DEPTH - 1)
    loose = page(service, "떠 있는 페이지", levels[-1])  # level 6
    away = move(service, loose, None)
    page(service, "새 하위", loose)  # loose now has a child: back under levels[-1] would be 7
    refused = refusal(service, "commit.undo", seq=away)
    assert (refused.code, refused.params) == (RejectCode.CHANGED_AFTER, {"target": loose})


# -- reads -----------------------------------------------------------------------------------------


def test_get_shows_the_path_from_the_top(service: Service) -> None:
    top, middle, bottom = chain(service, 3)
    found = as_object(service.read(ADMIN, Via.MCP, "page.get", {"id": bottom}))
    assert found["path"] == [{"id": top, "title": "단계 1"}, {"id": middle, "title": "단계 2"}]
    assert as_object(service.read(ADMIN, Via.MCP, "page.get", {"id": top}))["path"] == []


def test_list_filters_by_parent_and_by_top_level_in_title_order(service: Service) -> None:
    area = page(service, "영역")
    page(service, "하나", area)
    page(service, "가나", area)
    loose = page(service, "떠 있는 페이지")

    def titles(parent: JsonValue) -> list[str]:
        found = service.read(ADMIN, Via.MCP, "page.list", {"filters": {"parent": parent}})
        return [str(i["fields"]["title"]) for i in items(found)]

    assert titles(area) == ["가나", "하나"]
    assert set(titles(None)) == {"영역", "떠 있는 페이지"}
    assert loose


# -- one error per field, a move shows first (#67) -------------------------------------------------


def test_a_missing_parent_on_create_is_one_not_found_error(service: Service) -> None:
    before = state(service)
    refused = refusal(service, "page.create", title="새 메모", parent="W-999")
    assert [(e.field, e.code) for e in refused.errors] == [("parent", "not_found")]
    assert state(service) == before


def test_moving_with_a_new_title_or_summary_is_a_moved_event(service: Service) -> None:
    area, note = page(service, "영역"), page(service, "메모")
    changes: list[dict[str, JsonValue]] = [
        {"title": "옮긴 메모"},
        {"summary": "옮긴 뒤 요약", "kind": "note"},
    ]
    for args in changes:
        parent = None if parent_of(service, note) == area else area
        asked = {**args, "parent": parent}
        seq = service.apply(command("page.revise", target=note, args=asked)).seq
        event = service.conn.execute(
            "SELECT type FROM commit_events WHERE seq = ?", (seq,)
        ).fetchone()
        stored = service.conn.execute("SELECT summary FROM commits WHERE seq = ?", (seq,))
        assert event == ("page.moved",)
        assert '"key": "activity.page.moved"' in stored.fetchone()[0]
    assert parent_of(service, note) is None
