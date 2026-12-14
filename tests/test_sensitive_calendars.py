"""Sensitive calendars (ADR-025 ⑥ · REQ-018 · #243): an event is sensitive when it is marked itself
or its calendar is in the admin's list. A connection whose sensitive read switch is off sees no such
event in list, search, get or Activity; people and connections with the switch on see them. Only an
admin in the console changes the list — no MCP tool, no AI path. Synthetic names only."""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, BOOTSTRAP, MEMBER, StepClock, as_object, command, items
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.connections import Connections
from atrium.app.web.security import CSRF_COOKIE, CSRF_FIELD
from atrium.app.wiring import build_console, build_oauth, build_tokens
from atrium.core.contracts.records import AiConnection, Via
from atrium.core.i18n import Catalog
from atrium.core.registry import load_registry
from atrium.core.service import RejectCode, Rejected, Service, bootstrap_members
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import migrate
from atrium.core.store.sensitive import sensitive_calendars

BRIDGE = AiConnection("pat-7", True)
SWITCH_OFF = AiConnection("pat-8", False)
SWITCH_ON = AiConnection("pat-9", True)
FAMILY = "Family (synthetic)"
WORK = "Work (synthetic)"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    migrate(conn, tmp_path / "backups")
    made = Service(
        conn, load_registry(), ["page", "event"], clock=StepClock(), mirror_connection=BRIDGE.key
    )
    bootstrap_members(made, BOOTSTRAP)
    yield made
    conn.close()


def _event(service: Service, title: str, calendar: str) -> str:
    args = {"title": title, "start": "2026-12-15T05:00:00Z", "calendar": calendar}
    base = command("event.create", args=args)
    return service.apply(replace(base, via=Via.MCP, connection=BRIDGE)).target


def _calendars(service: Service, *names: str, actor: str = ADMIN) -> None:
    args: dict[str, Any] = {"calendars": list(names)}
    service.apply(command("event.set_sensitive_calendars", actor=actor, args=args))


def _read(service: Service, action: str, args: dict[str, Any], seen_by: AiConnection) -> Any:
    return service.read(MEMBER, Via.MCP, action, args, connection=seen_by)


def _listed(service: Service, seen_by: AiConnection) -> list[str]:
    return sorted(
        str(i["fields"]["title"]) for i in items(_read(service, "event.list", {}, seen_by))
    )


def _found(service: Service, query: str, seen_by: AiConnection) -> list[str]:
    hits = items(service.search(MEMBER, Via.MCP, query, ["event"], connection=seen_by))
    return [str(h["id"]) for h in hits]


def _activity_targets(service: Service, seen_by: AiConnection) -> set[str]:
    found = as_object(_read(service, "activity.list", {"limit": 100}, seen_by))
    return {str(e["target"]) for c in found["items"] for e in c["events"]}


def test_events_of_a_sensitive_calendar_are_hidden_from_a_connection_without_the_switch(
    service: Service,
) -> None:
    family = _event(service, "School concert", FAMILY)
    work = _event(service, "Planning", WORK)
    _calendars(service, FAMILY)
    assert _listed(service, SWITCH_OFF) == ["Planning"]
    assert as_object(_read(service, "event.list", {}, SWITCH_OFF))["total"] == 1
    assert _found(service, "concert", SWITCH_OFF) == []
    with pytest.raises(Rejected) as caught:
        _read(service, "event.get", {"id": family}, SWITCH_OFF)
    assert caught.value.code is RejectCode.NOT_FOUND
    assert family not in _activity_targets(service, SWITCH_OFF)
    assert work in _activity_targets(service, SWITCH_OFF)
    # The switch on, and people, see them.
    assert _listed(service, SWITCH_ON) == ["Planning", "School concert"]
    assert _found(service, "concert", SWITCH_ON) == [family]
    assert family in _activity_targets(service, SWITCH_ON)
    people = items(service.read(MEMBER, Via.WEB, "event.list", {}))
    assert len(people) == 2


def test_taking_a_calendar_off_the_list_shows_its_events_again(service: Service) -> None:
    _event(service, "School concert", FAMILY)
    _calendars(service, FAMILY)
    _calendars(service)
    assert _listed(service, SWITCH_OFF) == ["School concert"]


def test_an_event_marked_itself_is_hidden_whatever_its_calendar(service: Service) -> None:
    made = _event(service, "Doctor", WORK)
    service.apply(command("event.set_sensitive", actor=ADMIN, target=made, sensitive=True))
    assert _listed(service, SWITCH_OFF) == []


def test_only_an_admin_in_the_console_sets_the_list(service: Service) -> None:
    with pytest.raises(Rejected):
        _calendars(service, FAMILY, actor=MEMBER)
    over_mcp = replace(
        command("event.set_sensitive_calendars", actor=ADMIN, args={"calendars": []}),
        via=Via.MCP,
        connection=SWITCH_ON,
    )
    with pytest.raises(Rejected) as caught:
        service.apply(over_mcp)
    assert caught.value.code is RejectCode.HUMAN_ONLY
    entry = service.catalog["event.set_sensitive_calendars"]
    assert entry.mcp_tool is None


def test_the_list_is_names_trimmed_and_the_same_list_is_no_change(service: Service) -> None:
    _calendars(service, f"  {FAMILY} ", "", FAMILY)
    with pytest.raises(Rejected) as caught:
        _calendars(service, FAMILY)
    assert caught.value.code is RejectCode.NO_CHANGE
    with pytest.raises(Rejected):
        _calendars(service, "x" * 101)


# -- the console --------------------------------------------------------------------------------


@pytest.fixture
def console(service: Service, catalog: Catalog) -> Iterator[Any]:
    clock = StepClock()
    joined = Connections(build_tokens(service, clock), build_oauth(service, clock), clock)
    service.connections = joined
    made: list[TestClient] = []

    def client(viewer: Any) -> TestClient:
        routes = {t.name: f"/{t.route}" for t in service.active.types}
        auth = cookie_auth({v.id: v for v in (DANA, SAM)})
        settings = synthetic_settings(type_routes=routes)
        built = build_console(settings, catalog, auth, service=service, connections=joined)
        made.append(TestClient(built.app(), base_url="https://atrium.example.com"))
        made[-1].cookies.set(SESSION_COOKIE, viewer.id)
        return made[-1]

    yield client
    for each in made:
        each.close()


def test_an_admin_sets_the_sensitive_calendars_in_settings_connections(
    console: Any, service: Service
) -> None:
    admin = console(DANA)
    page = admin.get("/settings/connections").text
    assert 'action="/settings/connections/sensitive-calendars"' in page
    admin.get("/healthz")
    sent = {"calendars": f"{FAMILY}\n\n{WORK}\n", CSRF_FIELD: admin.cookies[CSRF_COOKIE]}
    answer = admin.post(
        "/settings/connections/sensitive-calendars", data=sent, follow_redirects=False
    )
    assert answer.status_code == 303
    assert sensitive_calendars(service.conn) == (FAMILY, WORK)
    member = console(SAM).get("/settings/connections").text
    assert FAMILY in member and 'action="/settings/connections/sensitive-calendars"' not in member
