"""Sensitive marking (ADR-021 · REQ-018 · #121) — synthetic data only.

`page.set_sensitive` · `task.set_sensitive` are human and admin with no MCP tool, and the only path
that writes the mark. A page is sensitive when it or any page above it is marked, retracted pages
included; a task by its own mark only. A move into or out of a marked subtree is human and admin
too; a page made under a marked page needs nothing (it is sensitive at once). Purging a marked page
with live pages under it is refused. These are the write rules; the reads that hide sensitive
items are tests/test_sensitive_hiding.py (#122).
"""

from pathlib import Path

import pytest
from service_samples import ADMIN, ALL_TYPES, MEMBER, as_object, command, items, make_service

from atrium.core.contracts.records import JsonValue, Via
from atrium.core.domain.page import is_sensitive
from atrium.core.service import RejectCode, Rejected, Service
from atrium.core.service.context import StoreLookup
from atrium.core.store.sensitive import sensitive_ids

pytestmark = pytest.mark.integration


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path, enabled=(*ALL_TYPES, "page"))


def page(service: Service, title: str, parent: str | None = None, via: Via = Via.WEB) -> str:
    fields: dict[str, JsonValue] = {"title": title, "body": f"{title} body"}
    if parent is not None:
        fields["parent"] = parent
    return service.apply(command("page.create", via=via, args=fields)).target


def task(service: Service, title: str = "Synthetic task") -> str:
    return service.apply(command("task.create", title=title)).target


def mark(service: Service, target: str, value: bool = True, via: Via = Via.WEB) -> int:
    action = f"{'page' if target.startswith('W-') else 'task'}.set_sensitive"
    return service.apply(command(action, actor=ADMIN, via=via, target=target, sensitive=value)).seq


def refusal(service: Service, action: str, **kwargs: JsonValue) -> RejectCode:
    with pytest.raises(Rejected) as caught:
        service.apply(command(action, **kwargs))  # type: ignore[arg-type]
    return caught.value.code


def marked_field(service: Service, object_id: str) -> JsonValue:
    action = f"{'page' if object_id.startswith('W-') else 'task'}.get"
    found = as_object(service.read(ADMIN, Via.WEB, action, {"id": object_id}))
    value: JsonValue = as_object(found["fields"])["sensitive"]
    return value


def lookup(service: Service) -> StoreLookup:
    return StoreLookup(service.conn, service.active)


def tree(service: Service) -> tuple[str, str, str, str]:
    """A marked area with a child and a grandchild, and an unmarked page beside it."""
    area = page(service, "Family area")
    child = page(service, "Health notes", area)
    grandchild = page(service, "Clinic visits", child)
    other = page(service, "Public notes")
    mark(service, area)
    return area, child, grandchild, other


# -- marking -------------------------------------------------------------------------------------


def test_new_pages_and_tasks_start_unmarked(service: Service) -> None:
    assert marked_field(service, page(service, "Plain")) is False
    assert marked_field(service, task(service)) is False
    assert sensitive_ids(service.conn) == frozenset()


def test_an_admin_marks_and_unmarks_from_the_console_and_the_cli(service: Service) -> None:
    pid, tid = page(service, "Finance"), task(service)
    web = mark(service, pid)
    cli = mark(service, tid, via=Via.CLI)
    assert (marked_field(service, pid), marked_field(service, tid)) == (True, True)
    assert sensitive_ids(service.conn) == {pid, tid}
    rows = service.conn.execute(
        "SELECT c.seq, c.action, c.via, e.type, e.before, e.after FROM commits c "
        "JOIN commit_events e ON e.seq = c.seq WHERE c.seq IN (?, ?) ORDER BY c.seq",
        (web, cli),
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        (web, "page.set_sensitive", "web", "page.sensitivity_changed",
         '{"sensitive": false}', '{"sensitive": true}'),
        (cli, "task.set_sensitive", "cli", "task.sensitivity_changed",
         '{"sensitive": false}', '{"sensitive": true}'),
    ]  # fmt: skip
    mark(service, pid, False)
    assert marked_field(service, pid) is False and sensitive_ids(service.conn) == {tid}


def test_each_mark_is_a_commit_in_activity(service: Service) -> None:
    pid = page(service, "Finance")
    seq = mark(service, pid)
    unmarked = mark(service, pid, False)
    found = items(service.read(ADMIN, Via.WEB, "activity.list", {"target": pid}))
    shown = {int(i["seq"]): as_object(i["summary"])["key"] for i in found}
    assert shown[seq] == "activity.page.marked_sensitive"
    assert shown[unmarked] == "activity.page.unmarked_sensitive"


@pytest.mark.parametrize("action", ["page.set_sensitive", "task.set_sensitive"])
def test_marking_is_human_admin_only(service: Service, action: str) -> None:
    target = page(service, "Finance") if action.startswith("page") else task(service)
    mcp = refusal(service, action, actor=ADMIN, via=Via.MCP, target=target, sensitive=True)
    member = refusal(service, action, actor=MEMBER, target=target, sensitive=True)
    assert (mcp, member) == (RejectCode.HUMAN_ONLY, RejectCode.FORBIDDEN)
    assert service.catalog[action].mcp_tool is None


def test_marking_twice_is_no_change_and_needs_a_bool(service: Service) -> None:
    pid = page(service, "Finance")
    mark(service, pid)
    again = refusal(service, "page.set_sensitive", actor=ADMIN, target=pid, sensitive=True)
    text = refusal(service, "page.set_sensitive", actor=ADMIN, target=pid, sensitive="yes")
    other = refusal(service, "task.set_sensitive", actor=ADMIN, target=pid, sensitive=False)
    assert (again, text, other) == (RejectCode.NO_CHANGE, RejectCode.INVALID, RejectCode.INVALID)


def test_a_retracted_page_can_be_marked(service: Service) -> None:
    pid = page(service, "Old finance")
    service.apply(command("page.retract", target=pid, reason="Old"))
    mark(service, pid)
    assert pid in sensitive_ids(service.conn)


def test_update_revise_and_create_cannot_set_the_mark(service: Service) -> None:
    pid, tid = page(service, "Finance"), task(service)
    codes = [
        refusal(service, "page.update", target=pid, sensitive=True),
        refusal(service, "page.revise", target=pid, sensitive=True),
        refusal(service, "task.update", target=tid, sensitive=True),
        refusal(service, "page.create", title="New", sensitive=True),
        refusal(service, "task.create", title="New", sensitive=True),
    ]
    assert codes == [RejectCode.INVALID] * 5
    assert sensitive_ids(service.conn) == frozenset()


def test_a_marking_commit_has_no_undo(service: Service) -> None:
    seq = mark(service, page(service, "Finance"))
    code = refusal(service, "commit.undo", actor=ADMIN, seq=seq)
    assert code is RejectCode.NOT_UNDOABLE


# -- effective sensitivity -------------------------------------------------------------------------


def test_every_page_under_a_marked_page_is_sensitive(service: Service) -> None:
    area, child, grandchild, other = tree(service)
    assert sensitive_ids(service.conn) == {area, child, grandchild}
    assert [is_sensitive(p, lookup(service)) for p in (area, child, grandchild, other)] == [
        True,
        True,
        True,
        False,
    ]
    assert (marked_field(service, child), marked_field(service, grandchild)) == (False, False)


def test_a_page_made_under_a_marked_page_is_sensitive_at_once(service: Service) -> None:
    area, *_ = tree(service)
    made = page(service, "Made by an AI", area, via=Via.MCP)  # user decision C — allowed
    assert made in sensitive_ids(service.conn)


def test_a_retracted_ancestor_still_covers_the_pages_under_it(service: Service) -> None:
    area, child, grandchild, _ = tree(service)
    service.apply(command("page.retract", actor=ADMIN, target=area, reason="Archived"))
    assert {area, child, grandchild} <= sensitive_ids(service.conn)
    assert is_sensitive(grandchild, lookup(service))


def test_a_task_is_sensitive_by_its_own_mark_only(service: Service) -> None:
    area, *_ = tree(service)
    tid = task(service)
    service.apply(command("link.add", args={"from": area, "rel": "about", "to": tid}))
    assert tid not in sensitive_ids(service.conn)
    mark(service, tid)
    assert tid in sensitive_ids(service.conn)


def test_unmarking_the_root_uncovers_its_subtree_but_not_a_marked_child(service: Service) -> None:
    area, child, grandchild, _ = tree(service)
    mark(service, child)
    mark(service, area, False)
    assert sensitive_ids(service.conn) == {child, grandchild}


# -- moves -----------------------------------------------------------------------------------------


def move(service: Service, page_id: str, parent: str | None, **kwargs: JsonValue) -> int:
    return service.apply(command("page.revise", target=page_id, parent=parent, **kwargs)).seq  # type: ignore[arg-type]


def test_a_move_into_or_out_of_a_marked_subtree_is_human_only_over_mcp(service: Service) -> None:
    area, child, _, other = tree(service)
    before = sensitive_ids(service.conn)
    into = refusal(service, "page.revise", via=Via.MCP, target=other, parent=area)
    out = refusal(service, "page.revise", via=Via.MCP, target=child, parent=None)
    common = refusal(service, "page.update", via=Via.MCP, target=other, parent=child)
    assert (into, out, common) == (RejectCode.HUMAN_ONLY,) * 3
    assert sensitive_ids(service.conn) == before and other not in before


def test_a_move_that_keeps_sensitivity_stays_a_write(service: Service) -> None:
    area, child, grandchild, other = tree(service)
    second = page(service, "Second plain")
    move(service, grandchild, area, via=Via.MCP)  # sensitive → sensitive
    move(service, second, other, via=Via.MCP)  # plain → plain
    marked = page(service, "Own mark")
    mark(service, marked)
    move(service, marked, other, via=Via.MCP)  # its own mark goes with it
    assert sensitive_ids(service.conn) == {area, child, grandchild, marked}


def test_an_admin_in_the_console_moves_a_page_out_and_it_follows_the_new_place(
    service: Service,
) -> None:
    area, child, grandchild, _ = tree(service)
    member = refusal(service, "page.revise", target=child, parent=None)
    assert member is RejectCode.FORBIDDEN
    move(service, child, None, actor=ADMIN)
    assert sensitive_ids(service.conn) == {area}
    assert grandchild not in sensitive_ids(service.conn)


def test_undoing_a_move_that_would_change_sensitivity_now_is_refused(service: Service) -> None:
    area = page(service, "Family area")
    plain = page(service, "Plain")
    moved = move(service, plain, area)  # area is not marked yet: an ordinary move
    mark(service, area)
    assert refusal(service, "commit.undo", seq=moved) is RejectCode.NOT_UNDOABLE
    assert plain in sensitive_ids(service.conn)


# -- purge -----------------------------------------------------------------------------------------


def test_purging_a_marked_page_with_live_children_is_refused(service: Service) -> None:
    area, child, grandchild, other = tree(service)
    code = refusal(service, "page.purge", actor=ADMIN, target=area, reason="Gone")
    assert code is RejectCode.MARKED_PARENT
    plain = refusal(service, "page.purge", actor=ADMIN, target=other, reason="Gone")
    assert plain is RejectCode.NOT_AVAILABLE  # purge itself lands with atrium/core/store/purge.py
    for page_id in (grandchild, child):
        service.apply(command("page.retract", actor=ADMIN, target=page_id, reason="Old"))
    emptied = refusal(service, "page.purge", actor=ADMIN, target=area, reason="Gone")
    assert emptied is RejectCode.NOT_AVAILABLE
