"""`atrium/core/domain/feed.py` — which tasks the read-only feed shows and how each becomes an event
(ADR-023 ④ ⑥ ⑦), the `feed` scope in the write function and in the token store, and migration 0020.
Synthetic data only."""

import shutil
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from auth_samples import Clock
from service_samples import ADMIN, command, make_service

from atrium.app.wiring import build_tokens
from atrium.core.auth.personal import TokenError
from atrium.core.auth.sensitive_read import SensitiveRead
from atrium.core.auth.store import stamp
from atrium.core.contracts.records import (
    FeedAgentMail,
    FeedAssignee,
    FeedFilter,
    JsonValue,
    TokenScope,
)
from atrium.core.domain.feed import FeedLinks, FeedTask, feed_events, feed_task, shown
from atrium.core.registry import load_registry
from atrium.core.service import BootstrapMember, RejectCode, Rejected, Service, bootstrap_members
from atrium.core.store.connection import open_db
from atrium.core.store.housekeeping import prune_auth_rows
from atrium.core.store.migrate import MIGRATIONS_DIR, migrate, schema_version

OWNER, OTHER = "P-1", "P-2"
LINKS = FeedLinks("https://atrium.example.com/", "example.com")
UPDATED = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
BEFORE_FEED_SCOPE = 19  # the schema version just before 0020


def a_task(number: int = 1, /, **changes: object) -> FeedTask:
    base: dict[str, object] = {
        "id": f"T-{number}",
        "title": f"Sample task {number}",
        "status": "ready",
        "priority": "p2",
        "assignee": None,
        "due": date(2026, 12, 20),
        "updated_at": UPDATED,
    }
    return FeedTask(**(base | changes))  # type: ignore[arg-type]


def masked(task_id: str) -> str:
    return f"Atrium task {task_id}"


# -- what is shown --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "kept"),
    [
        ({}, True),
        ({"status": "done"}, False),
        ({"status": "backlog"}, True),
        ({"due": None}, False),
        ({"retracted": True}, False),
        ({"assignee": OWNER}, True),
        ({"assignee": OTHER}, False),
        ({"title": "[to:agent-a] Sample hand-over"}, False),
        ({"title": "  [TO:agent-a] Sample hand-over"}, False),
        ({"title": "Reply [to:agent-a] later"}, True),
    ],
)
def test_the_default_filter_shows_open_dated_tasks_of_the_owner_or_nobody(
    changes: dict[str, object], kept: bool
) -> None:
    assert shown(a_task(**changes), OWNER, FeedFilter()) is kept


@pytest.mark.parametrize(
    ("assignee", "expected"),
    [
        (FeedAssignee.ME_OR_NONE, {"T-1", "T-2"}),
        (FeedAssignee.ME, {"T-1"}),
        (FeedAssignee.ANYONE, {"T-1", "T-2", "T-3"}),
    ],
)
def test_the_assignee_filter(assignee: FeedAssignee, expected: set[str]) -> None:
    tasks = [a_task(1, assignee=OWNER), a_task(2), a_task(3, assignee=OTHER)]
    events = feed_events(tasks, OWNER, FeedFilter(assignee=assignee), LINKS, masked)
    assert {e.uid.partition("@")[0] for e in events} == expected


@pytest.mark.parametrize(
    ("agent_mail", "expected"),
    [
        (FeedAgentMail.EXCLUDE, ["T-2"]),
        (FeedAgentMail.INCLUDE, ["T-1", "T-2"]),
        (FeedAgentMail.ONLY, ["T-1"]),
    ],
)
def test_the_agent_mail_filter(agent_mail: FeedAgentMail, expected: list[str]) -> None:
    tasks = [a_task(1, title="[to:agent-a] Sample"), a_task(2)]
    events = feed_events(tasks, OWNER, FeedFilter(agent_mail=agent_mail), LINKS, masked)
    assert [e.uid.partition("@")[0] for e in events] == expected


def test_the_priority_filter_keeps_only_the_chosen_priorities() -> None:
    tasks = [a_task(1, priority="p1"), a_task(2, priority="p2"), a_task(3, priority="p3")]
    events = feed_events(tasks, OWNER, FeedFilter(priorities=("p1", "p3")), LINKS, masked)
    assert [e.priority for e in events] == [1, 9]


# -- the event ------------------------------------------------------------------------------------


def test_a_task_becomes_an_all_day_event_with_its_link_and_priority() -> None:
    (found,) = feed_events([a_task(7, priority="p1")], OWNER, FeedFilter(), LINKS, masked)
    assert found.uid == "T-7@example.com"
    assert found.day == date(2026, 12, 20) and found.stamp == UPDATED
    assert found.summary == "[p1] Sample task 7" and found.priority == 1
    assert found.url == found.description == "https://atrium.example.com/tasks/T-7"


def test_masking_replaces_the_title_but_keeps_the_marker_date_and_link() -> None:
    task = a_task(7, title="Sample private title", priority="p3")
    (found,) = feed_events([task], OWNER, FeedFilter(mask_titles=True), LINKS, masked)
    assert found.summary == "[p3] Atrium task T-7"
    assert found.url == "https://atrium.example.com/tasks/T-7" and found.priority == 9


def test_events_come_by_due_date_then_task_number() -> None:
    tasks = [
        a_task(10, due=date(2026, 12, 21)),
        a_task(9, due=date(2026, 12, 21)),
        a_task(2, due=date(2026, 12, 25)),
        a_task(3, due=date(2026, 12, 1)),
    ]
    events = feed_events(tasks, OWNER, FeedFilter(), LINKS, masked)
    assert [e.uid.partition("@")[0] for e in events] == ["T-3", "T-9", "T-10", "T-2"]


def test_a_list_row_reads_into_a_feed_task() -> None:
    row: dict[str, JsonValue] = {
        "id": "T-4",
        "updated_at": "2026-12-12T09:30:00Z",
        "retracted": False,
        "fields": {
            "title": "Sample",
            "status": "in_progress",
            "priority": "p1",
            "assignee": OWNER,
            "due": "2026-12-20",
        },
    }
    assert feed_task(row) == FeedTask(
        "T-4", "Sample", "in_progress", "p1", OWNER, date(2026, 12, 20), UPDATED
    )


# -- the scope in the write function and the token store ------------------------------------------


def test_the_write_function_lets_a_feed_scope_run_nothing(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    try:
        refused = replace(
            command("task.create", actor=ADMIN, title="Sample"), scope=TokenScope.FEED
        )
        with pytest.raises(Rejected) as caught:
            service.apply(refused)
        assert caught.value.code is RejectCode.OUT_OF_SCOPE
    finally:
        service.conn.close()


def test_only_a_feed_token_keeps_feed_filters(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    try:
        tokens = build_tokens(service, Clock())
        with pytest.raises(TokenError):
            tokens.create(ADMIN, "Laptop", TokenScope.READ, feed=FeedFilter())
        kept = FeedFilter(FeedAssignee.ANYONE, ("p1", "p2"), FeedAgentMail.ONLY, True)
        issued = tokens.create(ADMIN, "Calendar", TokenScope.FEED, feed=kept)
        assert issued.record.feed == kept
        found = tokens.verify(issued.token)
        assert found is not None and found.feed == kept
        laptop = tokens.create(ADMIN, "Laptop", TokenScope.READ)
        assert tokens.listed()[0].feed is None and laptop.record.feed is None
        assert not tokens.set_sensitive_read(issued.record.id, SensitiveRead.ON)
        assert tokens.set_sensitive_read(laptop.record.id, SensitiveRead.ON)
    finally:
        service.conn.close()


# -- migration 0020 -------------------------------------------------------------------------------


def _older_schema(tmp_path: Path) -> Path:
    older = tmp_path / "older-migrations"
    older.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql"))[:BEFORE_FEED_SCOPE]:
        shutil.copy(path, older)
    return older


def test_migration_0020_keeps_tokens_switches_and_ids_and_allows_the_feed_scope(
    tmp_path: Path,
) -> None:
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    try:
        migrate(conn, tmp_path / "backups", _older_schema(tmp_path))
        service = Service(conn, load_registry(), ["person"])
        _, sam = bootstrap_members(
            service,
            [
                BootstrapMember("Dana Example", "dana@example.com", "admin"),
                BootstrapMember("Sam Example", "sam@example.com", "member"),
            ],
        )
        clock = Clock()
        tokens = build_tokens(service, clock)
        kept = tokens.create(sam.target, "Kept", TokenScope.CAPTURE)
        tokens.set_sensitive_read(kept.record.id, SensitiveRead.ON)
        newest = tokens.create(sam.target, "Newest", TokenScope.READ, timedelta(days=1))
        tokens.revoke(newest.record.id)
        prune_auth_rows(conn, idle_before=stamp(clock.now), now=stamp(clock.now))

        result = migrate(conn, tmp_path / "backups")
        assert result.from_version == BEFORE_FEED_SCOPE and result.snapshot is not None
        assert schema_version(conn) > BEFORE_FEED_SCOPE
        found = tokens.verify(kept.token)
        assert found is not None and found.sensitive_read is SensitiveRead.ON
        assert found.scope is TokenScope.CAPTURE and found.feed is None
        calendar = tokens.create(sam.target, "Calendar", TokenScope.FEED)
        assert calendar.record.id > newest.record.id  # the pruned id is not handed out again
        verified = tokens.verify(calendar.token)
        assert verified is not None and verified.feed == FeedFilter()
    finally:
        conn.close()


def test_migration_0020_refuses_a_filter_value_outside_its_checks(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    try:
        tokens = build_tokens(service, Clock())
        issued = tokens.create(ADMIN, "Calendar", TokenScope.FEED)
        for column, value in (("feed_assignee", "everyone"), ("feed_agent_mail", "maybe")):
            with pytest.raises(Exception, match="CHECK"):
                service.conn.execute(
                    f"UPDATE personal_tokens SET {column} = ? WHERE id = ?",
                    (value, issued.record.id),
                )
    finally:
        service.conn.close()
