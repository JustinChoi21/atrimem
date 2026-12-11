"""Tasks in the write function (REQ-030~033 · ARCHITECTURE §4.3 · SCREENS §5) — synthetic data only.

Status and assignee changes, bulk changes as one commit, progress notes that are only added,
`source` set by the write function, the assignee rule, list filters and order, and Undo.
"""

from pathlib import Path

import pytest
from service_samples import ADMIN, MEMBER, as_object, command, items, make_service

from atrium.core.contracts.records import JsonValue, Via
from atrium.core.service import RejectCode, Rejected, Service


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path)


def task(service: Service, title: str = "Draft the brief", **fields: JsonValue) -> str:
    return service.apply(command("task.create", args={"title": title, **fields})).target


def fields(service: Service, task_id: str) -> dict[str, JsonValue]:
    found: dict[str, JsonValue] = as_object(
        service.read(MEMBER, Via.WEB, "task.get", {"id": task_id})
    )["fields"]
    return found


def refusal(service: Service, action: str, **kwargs: JsonValue) -> Rejected:
    with pytest.raises(Rejected) as caught:
        service.apply(command(action, **kwargs))  # type: ignore[arg-type]
    return caught.value


def events(service: Service, seq: int) -> list[tuple[str, str]]:
    rows = service.conn.execute(
        "SELECT type, target FROM commit_events WHERE seq = ? ORDER BY n", (seq,)
    )
    return [tuple(r) for r in rows]


# -- definition and source -------------------------------------------------------------------------


def test_a_new_task_starts_in_backlog_at_p2_from_the_console(service: Service) -> None:
    created = fields(service, task(service))
    assert (created["status"], created["priority"], created["source"]) == (
        "backlog",
        "p2",
        "direct",
    )


def test_a_task_made_over_mcp_is_marked_as_from_ai(service: Service) -> None:
    made = service.apply(command("task.create", via=Via.MCP, title="Check the invoice"))
    assert fields(service, made.target)["source"] == "ai"


def test_source_cannot_be_set_or_changed_by_a_client(service: Service) -> None:
    refused = refusal(service, "task.create", title="Sneaky", source="meeting")
    assert [(e.field, e.code) for e in refused.errors] == [("source", "locked")]
    target = task(service)
    refused = refusal(service, "task.update", target=target, source="ai")
    assert [(e.field, e.code) for e in refused.errors] == [("source", "locked")]


def test_the_assignee_must_be_a_team_member(service: Service) -> None:
    contact = service.apply(command("person.create", name="Uma Contact", kind="contact")).target
    refused = refusal(service, "task.create", title="Call back", assignee=contact)
    assert [(e.field, e.code) for e in refused.errors] == [("assignee", "not_member")]
    refused = refusal(service, "task.assign", target=task(service), assignee=contact)
    assert refused.code is RejectCode.INVALID


def test_owed_to_mirrors_the_relation_and_can_name_a_contact(service: Service) -> None:
    contact = service.apply(command("person.create", name="Uma Contact", kind="contact")).target
    target = task(service, owed_to=contact)
    links = as_object(service.read(MEMBER, Via.WEB, "task.get", {"id": target}))["links"]
    assert links == [{"from": target, "rel": "owed_to", "to": contact, "title": "Uma Contact"}]


# -- status and assignee ---------------------------------------------------------------------------


def test_set_status_moves_any_status_to_any_other_and_records_the_change(
    service: Service,
) -> None:
    target = task(service)
    done = service.apply(command("task.set_status", target=target, status="done"))
    back = service.apply(command("task.set_status", target=target, status="backlog"))
    assert fields(service, target)["status"] == "backlog"
    assert events(service, done.seq) == [("task.status_changed", target)]
    assert back.ver == 3
    summary = service.conn.execute("SELECT summary FROM commits WHERE seq = ?", (done.seq,))
    assert '"before": "backlog"' in summary.fetchone()[0]


def test_set_status_refuses_an_unknown_status_and_no_change(service: Service) -> None:
    target = task(service)
    assert refusal(service, "task.set_status", target=target, status="later").code is (
        RejectCode.INVALID
    )
    assert refusal(service, "task.set_status", target=target, status="backlog").code is (
        RejectCode.NO_CHANGE
    )


def test_set_status_checks_base_ver_for_one_task(service: Service) -> None:
    target = task(service)
    service.apply(command("task.update", target=target, title="Renamed"))
    refused = refusal(service, "task.set_status", target=target, base_ver=1, status="ready")
    assert refused.code is RejectCode.CONFLICT


def test_assign_and_unassign_and_claim(service: Service) -> None:
    target = task(service)
    service.apply(command("task.assign", target=target, assignee=ADMIN))
    assert fields(service, target)["assignee"] == ADMIN
    service.apply(command("task.assign", target=target, assignee=MEMBER))  # Claim = me
    assert fields(service, target)["assignee"] == MEMBER
    service.apply(command("task.assign", target=target, assignee=None))
    assert fields(service, target)["assignee"] is None


def test_a_retracted_task_cannot_change_status(service: Service) -> None:
    target = task(service)
    service.apply(command("task.retract", target=target, reason="Duplicate"))
    assert refusal(service, "task.set_status", target=target, status="done").code is (
        RejectCode.RETRACTED
    )


def test_retract_and_restore_are_human_and_restore_needs_an_admin(service: Service) -> None:
    target = task(service)
    refused = refusal(service, "task.retract", via=Via.MCP, target=target, reason="No")
    assert refused.code is RejectCode.HUMAN_ONLY
    service.apply(command("task.retract", target=target, reason="Duplicate"))
    assert refusal(service, "task.restore", target=target).code is RejectCode.FORBIDDEN
    service.apply(command("task.restore", actor=ADMIN, target=target))
    assert fields(service, target)["status"] == "backlog"


# -- bulk = one commit -----------------------------------------------------------------------------


def test_bulk_set_status_is_one_commit_with_one_event_per_changed_task(service: Service) -> None:
    first, second, third = task(service, "One"), task(service, "Two"), task(service, "Three")
    service.apply(command("task.set_status", target=third, status="ready"))
    before = service.conn.execute("SELECT count(*) FROM commits").fetchone()[0]
    applied = service.apply(
        command("task.set_status", tasks=[first, second, third, first], status="ready")
    )
    after = service.conn.execute("SELECT count(*) FROM commits").fetchone()[0]
    assert after == before + 1
    assert events(service, applied.seq) == [
        ("task.status_changed", first),
        ("task.status_changed", second),
    ]  # the third was ready already; the repeated id counts once


def test_one_undo_reverses_a_whole_bulk_change(service: Service) -> None:
    first, second = task(service, "One"), task(service, "Two")
    bulk = service.apply(command("task.assign", tasks=[first, second], assignee=MEMBER))
    service.apply(command("commit.undo", seq=bulk.seq))
    assert fields(service, first)["assignee"] is None
    assert fields(service, second)["assignee"] is None


def test_bulk_refuses_a_retracted_task_and_writes_nothing(service: Service) -> None:
    live, gone = task(service, "Live"), task(service, "Gone")
    service.apply(command("task.retract", target=gone, reason="Duplicate"))
    refused = refusal(service, "task.set_status", tasks=[live, gone], status="done")
    assert refused.code is RejectCode.RETRACTED
    assert fields(service, live)["status"] == "backlog"


def test_bulk_needs_at_least_one_task(service: Service) -> None:
    assert refusal(service, "task.set_status", tasks=[], status="done").code is (RejectCode.INVALID)


# -- progress notes --------------------------------------------------------------------------------


def test_notes_are_numbered_inside_the_task_and_kept_in_order(service: Service) -> None:
    target = task(service)
    service.apply(command("task.add_note", target=target, body="견적서 초안 보냄"))
    service.apply(
        command("task.add_note", via=Via.MCP, client="Claude", target=target, body="회신 대기")
    )
    found = as_object(service.read(MEMBER, Via.WEB, "task.get", {"id": target}))
    notes = found["notes"]
    assert [(n["note"], n["body"], n["via"], n["client"]) for n in notes] == [
        (f"{target}.1", "견적서 초안 보냄", "web", None),
        (f"{target}.2", "회신 대기", "mcp", "Claude"),
    ]
    assert all(n["author"] == MEMBER and n["at"] for n in notes)
    assert found["ver"] == 1  # a note does not make the task's edit form stale


def test_a_note_refuses_secrets_and_empty_text(service: Service) -> None:
    target = task(service)
    secret = "api key sk-live-" + "a" * 32
    assert refusal(service, "task.add_note", target=target, body=secret).code is RejectCode.INVALID
    assert refusal(service, "task.add_note", target=target, body="  ").code is RejectCode.INVALID


def test_a_note_is_retracted_by_its_author_or_an_admin_and_stays_visible(
    service: Service,
) -> None:
    target = task(service)
    service.apply(command("task.add_note", target=target, body="Wrong number"))
    note = f"{target}.1"
    refused = refusal(
        service, "task.retract_note", actor=ADMIN, via=Via.MCP, target=target, note=note, reason="x"
    )
    assert refused.code is RejectCode.HUMAN_ONLY
    service.apply(command("task.retract_note", target=target, note=note, reason="Typo"))
    notes = as_object(service.read(MEMBER, Via.WEB, "task.get", {"id": target}))["notes"]
    assert (notes[0]["retracted"], notes[0]["retracted_reason"]) == (True, "Typo")
    service.apply(command("task.add_note", actor=ADMIN, target=target, body="Admin note"))
    refused = refusal(service, "task.retract_note", target=target, note=f"{target}.2", reason="No")
    assert refused.code is RejectCode.FORBIDDEN  # a member retracts only their own notes


def test_undoing_a_note_retracts_it(service: Service) -> None:
    target = task(service)
    added = service.apply(command("task.add_note", target=target, body="Sent the draft"))
    service.apply(command("commit.undo", seq=added.seq))
    notes = as_object(service.read(MEMBER, Via.WEB, "task.get", {"id": target}))["notes"]
    assert (notes[0]["retracted"], notes[0]["retracted_reason"]) == (True, "Undone")


def test_undoing_a_status_change_is_blocked_once_the_task_moved_on(service: Service) -> None:
    target = task(service)
    moved = service.apply(command("task.set_status", target=target, status="ready"))
    service.apply(command("task.set_status", target=target, status="done"))
    assert refusal(service, "commit.undo", seq=moved.seq).code is RejectCode.CHANGED_AFTER


# -- list ------------------------------------------------------------------------------------------


def test_the_list_orders_by_priority_then_due_with_empty_dates_last(service: Service) -> None:
    task(service, "Later", priority="p3")
    task(service, "No date", priority="p1")
    task(service, "Soon", priority="p1", due="2026-11-20")
    page = service.read(MEMBER, Via.WEB, "task.list", {"limit": 10})
    assert [i["fields"]["title"] for i in items(page)] == ["Soon", "No date", "Later"]


def test_list_filters_take_lists_nulls_and_comparisons(service: Service) -> None:
    task(service, "Open")
    done = task(service, "Finished", due="2026-11-01")
    service.apply(command("task.set_status", target=done, status="done"))
    task(service, "Mine", assignee=MEMBER, due="2026-11-30")

    def titles(filters: dict[str, JsonValue]) -> list[str]:
        page = service.read(MEMBER, Via.WEB, "task.list", {"filters": filters})
        return sorted(i["fields"]["title"] for i in items(page))

    assert titles({"status": ["backlog", "ready", "in_progress"]}) == ["Mine", "Open"]
    assert titles({"assignee": None}) == ["Finished", "Open"]
    assert titles({"due": {"lt": "2026-11-18"}}) == ["Finished"]
    assert titles({"due": {"present": True}}) == ["Finished", "Mine"]
    with pytest.raises(Rejected):
        titles({"due": {"between": ["a", "b"]}})


def test_the_list_counts_live_notes(service: Service) -> None:
    target = task(service)
    service.apply(command("task.add_note", target=target, body="One"))
    service.apply(command("task.add_note", target=target, body="Two"))
    service.apply(command("task.retract_note", target=target, note=f"{target}.2", reason="Dup"))
    page = service.read(MEMBER, Via.WEB, "task.list", {})
    assert items(page)[0]["note_count"] == 1


def test_korean_title_search_finds_a_task(service: Service) -> None:
    task(service, "거래처 견적서 보내기")
    task(service, "Weekly report")
    found = service.search(MEMBER, Via.WEB, "견적", ["task"])
    assert [h["title"] for h in items(found)] == ["거래처 견적서 보내기"]
