"""A task's optional `list` — the name of the outside to-do list it belongs to (ADR-025 ④ · REQ-030
· #237): created, updated and filtered through the write function and MCP, shown by
`describe_schema`, at most 100 characters, and empty on every task migration 0021 finds.
Synthetic names only."""

import shutil
from pathlib import Path
from typing import Any

import pytest
from service_samples import (
    ADMIN,
    BOOTSTRAP,
    MEMBER,
    StepClock,
    as_object,
    command,
    items,
    make_service,
)

from atrium.app.mcp.tools import Caller, McpTools
from atrium.core.contracts.records import AiConnection, TokenScope, Via
from atrium.core.registry import load_registry
from atrium.core.service import RejectCode, Rejected, Service, bootstrap_members
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import MIGRATIONS_DIR, migrate, schema_version

BEFORE_TASK_LIST = 20  # the schema version just before 0021
MAX_LIST_LENGTH = 100
WRITER = Caller(MEMBER, "Claude Code test", TokenScope.WRITE, AiConnection("pat-1", False))


def _task(service: Service, title: str, **fields: Any) -> str:
    return service.apply(command("task.create", args={"title": title, **fields})).target


def _list_of(service: Service, task_id: str) -> Any:
    found = as_object(service.read(MEMBER, Via.WEB, "task.get", {"id": task_id}))
    return found["fields"]["list"]


def _titles(service: Service, filters: dict[str, Any]) -> list[str]:
    found = service.read(MEMBER, Via.WEB, "task.list", {"filters": filters})
    return sorted(str(i["fields"]["title"]) for i in items(found))


# -- the write function ---------------------------------------------------------------------------


def test_a_task_is_created_and_updated_with_a_list_and_is_empty_without_one(
    tmp_path: Path,
) -> None:
    service = make_service(tmp_path)
    try:
        plain = _task(service, "No list")
        filed = _task(service, "Filed", list="  Work  ")
        assert _list_of(service, plain) is None
        assert _list_of(service, filed) == "Work"  # one line, trimmed
        service.apply(command("task.update", target=filed, base_ver=1, list="Personal"))
        assert _list_of(service, filed) == "Personal"
        service.apply(command("task.update", target=filed, base_ver=2, list=""))
        assert _list_of(service, filed) is None  # cleared
    finally:
        service.conn.close()


def test_tasks_are_filtered_by_list_or_by_having_none(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    try:
        _task(service, "Draft", list="Work")
        _task(service, "Review", list="Work")
        _task(service, "Groceries", list="Personal")
        _task(service, "Loose")
        assert _titles(service, {"list": "Work"}) == ["Draft", "Review"]
        assert _titles(service, {"list": None}) == ["Loose"]
        assert _titles(service, {"list": ["Personal", "Work"]}) == ["Draft", "Groceries", "Review"]
        assert _titles(service, {"list": {"present": True}}) == ["Draft", "Groceries", "Review"]
    finally:
        service.conn.close()


def test_a_list_name_longer_than_a_hundred_characters_is_refused(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    try:
        _task(service, "Fits", list="x" * MAX_LIST_LENGTH)
        with pytest.raises(Rejected) as refused:
            _task(service, "Too long", list="x" * (MAX_LIST_LENGTH + 1))
        assert refused.value.code is RejectCode.INVALID
    finally:
        service.conn.close()


def test_the_filter_choices_are_the_distinct_lists_of_live_tasks_in_order(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    try:
        _task(service, "One", list="Work")
        _task(service, "Two", list="Work")
        _task(service, "Three", list="Errands")
        _task(service, "Four")
        gone = _task(service, "Gone", list="Archive")
        service.apply(command("task.retract", actor=ADMIN, target=gone, reason="duplicate"))
        assert service.filter_values(MEMBER, Via.WEB, "task", "list") == ["Errands", "Work"]
        assert service.filter_values(MEMBER, Via.WEB, "task", "list", limit=1) == ["Errands"]
        with pytest.raises(Rejected):
            service.filter_values(MEMBER, Via.WEB, "task", "description")  # not a list filter
    finally:
        service.conn.close()


# -- MCP ------------------------------------------------------------------------------------------


def _tools(tmp_path: Path) -> McpTools:
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    migrate(conn, tmp_path / "backups")
    service = Service(conn, load_registry(), ["person"], clock=StepClock())
    bootstrap_members(service, BOOTSTRAP)
    return McpTools(service, "https://atrium.example.com", lambda key, params: key)


def _ok(tools: McpTools, name: str, **args: Any) -> dict[str, Any]:
    result = tools.call(name, args, WRITER)
    assert not result.error, result.data
    return result.data


def test_mcp_creates_updates_and_lists_tasks_by_list(tmp_path: Path) -> None:
    tools = _tools(tmp_path)
    try:
        made = _ok(tools, "create", type="task", fields={"title": "Draft", "list": "Work"})
        _ok(tools, "create", type="task", fields={"title": "Loose"})
        found = _ok(tools, "get", type="task", id=made["id"])
        assert found["fields"]["list"] == "Work"
        _ok(tools, "update", type="task", id=made["id"], base_ver=1, fields={"list": "Personal"})
        listed = _ok(tools, "list", type="task", filters={"list": "Personal"})
        assert [i["id"] for i in listed["items"]] == [made["id"]]
        assert listed["items"][0]["fields"]["list"] == "Personal"
        assert _ok(tools, "list", type="task", filters={"list": "Work"})["items"] == []
    finally:
        tools.service.conn.close()


def test_describe_schema_shows_list_as_an_optional_text_field_and_a_list_filter(
    tmp_path: Path,
) -> None:
    tools = _tools(tmp_path)
    try:
        schema = _ok(tools, "describe_schema")
        task = next(t for t in schema["types"] if t["type"] == "task")
        assert "list" in task["list_filters"]
        field = next(f for f in task["fields"] if f["name"] == "list")
        assert field == {
            "name": "list", "kind": "str", "required": False, "max_length": MAX_LIST_LENGTH
        }  # fmt: skip
    finally:
        tools.service.conn.close()


# -- migration 0021 -------------------------------------------------------------------------------


def _older_schema(tmp_path: Path) -> Path:
    older = tmp_path / "older-migrations"
    older.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql"))[:BEFORE_TASK_LIST]:
        shutil.copy(path, older)
    return older


def test_migration_0021_keeps_every_task_and_leaves_its_list_empty(tmp_path: Path) -> None:
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    try:
        migrate(conn, tmp_path / "backups", _older_schema(tmp_path))
        assert schema_version(conn) == BEFORE_TASK_LIST
        service = Service(conn, load_registry(), ["person"], clock=StepClock())
        bootstrap_members(service, BOOTSTRAP)
        conn.execute(
            "INSERT INTO tasks (id, ver, created_at, created_by, created_via, updated_at, title) "
            "VALUES ('T-1', 1, '2026-12-01T00:00:00Z', 'P-1', 'web', '2026-12-01T00:00:00Z', "
            "'Older task')"
        )
        result = migrate(conn, tmp_path / "backups")
        assert result.from_version == BEFORE_TASK_LIST and result.snapshot is not None
        assert schema_version(conn) > BEFORE_TASK_LIST
        assert _list_of(service, "T-1") is None
        assert _titles(service, {"list": None}) == ["Older task"]
    finally:
        conn.close()
