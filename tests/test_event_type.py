"""Event (`C`) — the copy of an outside calendar event (ADR-025 ③ · ADR-013 Amendment 2026-12-13 ·
REQ-035 · #242): the `mirror` rule (only the `[mirror] connection` writes the managed fields; any
other write becomes a `pending` request), cancelled events left out of the default list, search over
title · location · description · attendees, the `with` relation, `about` and body `C-<n>` mentions,
and migration 0022. Synthetic names only."""

import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, BOOTSTRAP, MEMBER, StepClock, as_object, command, items

from atrium.core.config.loader import ConfigError, parse_config
from atrium.core.contracts.records import AiConnection, Command, Via
from atrium.core.registry import load_registry
from atrium.core.service import RejectCode, Rejected, Service, bootstrap_members
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import MIGRATIONS_DIR, migrate, schema_version

BRIDGE = AiConnection("pat-7", True)  # the `[mirror] connection`
OTHER_AI = AiConnection("pat-8", False)
BEFORE_EVENTS = 21  # the schema version just before 0022
START = "2026-12-15T05:00:00Z"
MANAGED: dict[str, Any] = {
    "sync_state": "synced",
    "google_id": "evt-1",
    "etag": '"3"',
    "calendar_key": "cal-a",
}


def _service(tmp_path: Path, mirror: str | None = BRIDGE.key) -> Service:
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    migrate(conn, tmp_path / "backups")
    service = Service(
        conn, load_registry(), ["page", "event"], clock=StepClock(), mirror_connection=mirror
    )
    bootstrap_members(service, BOOTSTRAP)
    return service


@pytest.fixture
def service(tmp_path: Path) -> Any:
    made = _service(tmp_path)
    yield made
    made.conn.close()


def _via(base: Command, connection: AiConnection) -> Command:
    return replace(base, via=Via.MCP, connection=connection)


def _event(service: Service, connection: AiConnection | None = BRIDGE, **fields: Any) -> str:
    args = {"title": "Design review", "start": START, **fields}
    base = command("event.create", args=args)
    return service.apply(base if connection is None else _via(base, connection)).target


def _fields(service: Service, event_id: str) -> dict[str, Any]:
    found = as_object(service.read(MEMBER, Via.WEB, "event.get", {"id": event_id}))
    return dict(found["fields"])


def _listed(service: Service, **args: Any) -> list[str]:
    return [
        str(i["fields"]["title"]) for i in items(service.read(MEMBER, Via.WEB, "event.list", args))
    ]


# -- the mirror rule ------------------------------------------------------------------------------


def test_the_mirror_connection_writes_the_managed_fields(service: Service) -> None:
    made = _event(service, **MANAGED, sync_note="copied", html_link="https://calendar.example/e1")
    fields = _fields(service, made)
    assert fields["sync_state"] == "synced" and fields["google_id"] == "evt-1"
    assert fields["etag"] == '"3"' and fields["sync_note"] == "copied"
    update = _via(command("event.update", target=made, base_ver=1, etag='"4"'), BRIDGE)
    service.apply(update)
    assert (
        _fields(service, made)["etag"] == '"4"' and _fields(service, made)["sync_state"] == "synced"
    )


def test_another_connection_cannot_write_managed_fields(service: Service) -> None:
    with pytest.raises(Rejected) as caught:
        _event(service, OTHER_AI, google_id="evt-9")
    assert caught.value.code is RejectCode.INVALID
    assert [e.field for e in caught.value.errors] == ["google_id"]


def test_another_connections_create_and_update_become_pending_requests(service: Service) -> None:
    asked = _event(service, OTHER_AI, title="Lunch with a supplier")
    assert _fields(service, asked)["sync_state"] == "pending"
    copied = _event(service, **MANAGED)
    service.apply(
        _via(command("event.update", target=copied, base_ver=1, location="Room 2"), OTHER_AI)
    )
    fields = _fields(service, copied)
    assert (fields["location"], fields["sync_state"]) == ("Room 2", "pending")


def test_a_person_in_the_console_also_writes_a_pending_request(service: Service) -> None:
    copied = _event(service, **MANAGED)
    service.apply(command("event.update", target=copied, base_ver=1, title="Design review (moved)"))
    assert _fields(service, copied)["sync_state"] == "pending"


def test_without_a_mirror_connection_every_write_is_a_request(tmp_path: Path) -> None:
    service = _service(tmp_path, mirror=None)
    try:
        with pytest.raises(Rejected):
            _event(service, **MANAGED)
        assert _fields(service, _event(service))["sync_state"] == "pending"
    finally:
        service.conn.close()


def test_not_even_the_mirror_connection_marks_an_event_sensitive(service: Service) -> None:
    with pytest.raises(Rejected) as caught:
        _event(service, sensitive=True)
    assert [e.field for e in caught.value.errors] == ["sensitive"]


# -- list · search ------------------------------------------------------------------------------


def test_cancelled_events_are_out_of_the_default_list(service: Service) -> None:
    _event(service, title="Kept", start="2026-12-16T05:00:00Z")
    _event(service, title="Called off", status="cancelled")
    _event(service, title="Earlier", start="2026-12-14T05:00:00Z", status="tentative")
    assert _listed(service) == ["Earlier", "Kept"]  # by start
    assert _listed(service, filters={"status": "cancelled"}) == ["Called off"]
    found = as_object(service.read(MEMBER, Via.WEB, "event.list", {}))
    assert found["total"] == 2


def test_search_finds_title_location_description_and_attendee_names(service: Service) -> None:
    made = _event(
        service,
        title="Quarterly planning",
        location="Harbor room",
        description="Bring the draft budget.",
        attendees="Dana Example · dana@example.com · accepted",
    )
    for query in ("Quarterly", "Harbor", "draft budget", "Dana Example"):
        hits = items(service.search(MEMBER, Via.WEB, query, ["event"]))
        assert [h["id"] for h in hits] == [made], query


# -- relations ----------------------------------------------------------------------------------


def test_an_event_links_with_a_person_and_a_page_is_about_or_mentions_it(service: Service) -> None:
    made = _event(service)
    guest = service.apply(command("person.create", name="Dana Example", kind="contact")).target
    service.apply(
        _via(command("link.add", args={"from": made, "rel": "with", "to": guest}), BRIDGE)
    )
    note = service.apply(
        command("page.create", title="Review notes", body=f"Notes from {made}.")
    ).target
    service.apply(command("link.add", args={"from": note, "rel": "about", "to": made}))
    rows = service.conn.execute(
        "SELECT from_id, rel, to_id FROM links WHERE removed_seq IS NULL ORDER BY rel"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        (note, "about", made),
        (note, "mentions", made),
        (made, "with", guest),
    ]


# -- config · migration -------------------------------------------------------------------------


MINIMAL = {"company": {"name": "Example Co"}, "server": {"base_url": "http://localhost:8000"}}


def test_the_mirror_connection_is_a_connection_key() -> None:
    assert parse_config({**MINIMAL, "mirror": {"connection": "pat-3"}}).mirror.connection == "pat-3"
    assert parse_config(MINIMAL).mirror.connection is None
    with pytest.raises(ConfigError):
        parse_config({**MINIMAL, "mirror": {"connection": "Google sync"}})


def test_migration_0022_adds_the_events_table_and_keeps_every_row(tmp_path: Path) -> None:
    older = tmp_path / "older-migrations"
    older.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql"))[:BEFORE_EVENTS]:
        shutil.copy(path, older)
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    try:
        migrate(conn, tmp_path / "backups", older)
        assert schema_version(conn) == BEFORE_EVENTS
        before = Service(conn, load_registry(), ["page"], clock=StepClock())
        bootstrap_members(before, BOOTSTRAP)
        before.apply(command("task.create", actor=ADMIN, title="Older task"))
        result = migrate(conn, tmp_path / "backups")
        assert result.from_version == BEFORE_EVENTS and result.snapshot is not None
        after = Service(conn, load_registry(), ["page", "event"], clock=StepClock())
        assert [
            t["fields"]["title"] for t in items(after.read(MEMBER, Via.WEB, "task.list", {}))
        ] == ["Older task"]
        made = after.apply(command("event.create", title="First", start=START)).target
        assert made == "C-1"
    finally:
        conn.close()
