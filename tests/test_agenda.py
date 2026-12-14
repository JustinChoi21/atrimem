"""`agenda` (issue 244 · ADR-025 · REQ-035): a few days of events and open tasks in one short answer
in local-time order, the 31-day and 200-item caps, sensitive calendars left out on a switch-off
connection (REQ-018 · issue 243), the late-bridge notice, and `list_activity`'s `exclude_client`.
Synthetic names only."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, BOOTSTRAP, MEMBER, as_object, command
from test_mcp_tools import _text, ok

from atrium.app.mcp.tools import McpTools
from atrium.core.contracts.records import AiConnection, Via
from atrium.core.registry import load_registry
from atrium.core.service import RejectCode, Rejected, Service, bootstrap_members
from atrium.core.service.agenda import DASH
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import migrate
from atrium.core.store.response_sizes import ResponseSizeLog, sizes_since

BRIDGE = AiConnection("pat-7", True)
SWITCH_OFF = AiConnection("pat-8", False)
ZONE = "America/Los_Angeles"
TODAY = datetime(2026, 12, 14, 18, 0, tzinfo=UTC)  # Mon 12/14 10:00 in the zone


class Clock:
    def __init__(self) -> None:
        self.now = TODAY

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def service(tmp_path: Path, clock: Clock) -> Iterator[Service]:
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    migrate(conn, tmp_path / "backups")
    made = Service(
        conn,
        load_registry(),
        ["page", "task", "event"],
        clock=clock,
        mirror_connection=BRIDGE.key,
        agenda_zone=ZONE,
    )
    bootstrap_members(made, BOOTSTRAP)
    yield made
    conn.close()


def _event(service: Service, title: str, start: str, **fields: Any) -> str:
    args = {"title": title, "start": start, "sync_state": "synced", **fields}
    base = replace(command("event.create", args=args), via=Via.MCP, connection=BRIDGE)
    return service.apply(base).target


def _task(service: Service, title: str, due: str, **fields: Any) -> str:
    args = {"title": title, "due": due, "status": "ready", **fields}
    return service.apply(command("task.create", args=args)).target


def _agenda(
    service: Service, *, seen_by: AiConnection | None = None, **args: Any
) -> dict[str, Any]:
    via = Via.WEB if seen_by is None else Via.MCP
    return as_object(service.read(MEMBER, via, "agenda.list", args, connection=seen_by))


def _lines(found: dict[str, Any]) -> list[str]:
    return [str(item["line"]) for item in found["items"]]


def test_events_and_tasks_come_in_local_time_order_in_one_answer(service: Service) -> None:
    _event(
        service,
        "Design review",
        "2026-12-15T22:00:00Z",
        end="2026-12-15T23:00:00Z",
        calendar="Work (synthetic)",
        location="Room 2",
        attendees="Ana Lee · ana@example.com · accepted\nBo Kim · bo@example.com · tentative",
    )
    _event(service, "Dentist", "2026-12-14T17:30:00Z", end="2026-12-14T18:00:00Z")
    _event(service, "Holiday", "2026-12-16T08:00:00Z", all_day=True, end="2026-12-17T08:00:00Z")
    _event(service, "Cancelled call", "2026-12-15T19:00:00Z", status="cancelled")
    _event(service, "Too late", "2026-12-21T19:00:00Z")
    _task(service, "Send the quote", "2026-12-15", priority="p1")
    _task(service, "Done already", "2026-12-15", status="done")
    found = _agenda(service)
    assert (found["from"], found["to"], found["time_zone"]) == ("2026-12-14", "2026-12-20", ZONE)
    assert _lines(found) == [
        f"12/14 (Mon) 09:30{DASH}10:00 PST · Dentist",
        "12/15 (Tue) due · Send the quote · P1",
        f"12/15 (Tue) 14:00{DASH}15:00 PST · Design review · Work (synthetic) · Room 2"
        " · with Ana Lee, Bo Kim",
        "12/16 (Wed) all day · Holiday",
    ]
    assert found["truncated"] is False and "notice" not in found
    assert _lines(_agenda(service, include_tasks=False))[1].endswith(
        "Design review · Work (synthetic) · Room 2 · with Ana Lee, Bo Kim"
    )
    only_work = _agenda(service, calendars=["Work (synthetic)"], include_tasks=False)
    assert [str(i["id"]) for i in only_work["items"]] == ["C-1"]


def test_the_window_is_31_days_at_most(service: Service) -> None:
    month: dict[str, Any] = {"from": "2026-12-01", "to": "2026-12-31"}
    assert _agenda(service, **month)["to"] == "2026-12-31"
    windows: list[dict[str, Any]] = [
        {"from": "2026-12-01", "to": "2027-01-01"},
        {"from": "2026-12-05", "to": "2026-12-04"},
    ]
    for window in windows:
        with pytest.raises(Rejected) as caught:
            _agenda(service, **window)
        assert caught.value.code is RejectCode.INVALID


def test_at_most_200_items_and_truncated_says_so(service: Service) -> None:
    for n in range(201):
        _task(service, f"Task {n}", "2026-12-15")
    found = _agenda(service)
    assert len(found["items"]) == 200 and found["truncated"] is True


def test_a_switch_off_connection_sees_no_sensitive_calendar_event(service: Service) -> None:
    _event(service, "School concert", "2026-12-15T02:00:00Z", calendar="Family (synthetic)")
    _event(service, "Planning", "2026-12-15T18:00:00Z", calendar="Work (synthetic)")
    args: dict[str, Any] = {"calendars": ["Family (synthetic)"]}
    service.apply(command("event.set_sensitive_calendars", actor=ADMIN, args=args))
    assert [line.split(" · ")[1] for line in _lines(_agenda(service, seen_by=SWITCH_OFF))] == [
        "Planning"
    ]
    assert len(_agenda(service)["items"]) == 2  # a person sees both


def test_a_request_waiting_over_five_minutes_adds_the_notice(
    service: Service, clock: Clock
) -> None:
    made = _event(service, "Planning", "2026-12-15T18:00:00Z")
    service.apply(command("event.update", target=made, base_ver=1, location="Room 3"))
    assert "notice" not in _agenda(service)
    clock.now += timedelta(minutes=6)
    found = _agenda(service)
    assert "sync bridge may be stopped" in found["notice"]
    assert _lines(found)[0].endswith("sync: pending")


def test_list_activity_can_leave_out_one_client(service: Service) -> None:
    bridge = replace(
        command("event.create", args={"title": "Copied", "start": "2026-12-15T18:00:00Z"}),
        via=Via.MCP,
        connection=BRIDGE,
        client="Google sync",
    )
    service.apply(bridge)
    _task(service, "Mine", "2026-12-15")
    every = as_object(service.read(MEMBER, Via.WEB, "activity.list", {}))
    fewer = as_object(
        service.read(MEMBER, Via.WEB, "activity.list", {"exclude_client": "Google sync"})
    )
    assert fewer["total"] == every["total"] - 1
    assert all(c["client"] != "Google sync" for c in fewer["items"])


def test_both_tools_answer_over_mcp_and_are_measured(service: Service) -> None:
    tools = McpTools(service, "https://atrium.example.com", _text, ResponseSizeLog(service.conn))
    _event(service, "Planning", "2026-12-15T18:00:00Z")
    window: dict[str, Any] = {"from": "2026-12-14", "to": "2026-12-20"}
    found = ok(tools, "agenda", **window)
    assert [i["id"] for i in found["items"]] == ["C-1"]
    ok(tools, "list_activity", exclude_client="Google sync")
    recorded = {r.tool: r.args for r in sizes_since(service.conn, "0000")}
    assert recorded["agenda"] == '{"from":"2026-12-14","to":"2026-12-20"}'
    assert recorded["list_activity"] == '{"exclude_client":{"len":11}}'
