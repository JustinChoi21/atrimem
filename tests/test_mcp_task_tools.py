"""MCP task tools — `set_task_status` · `assign_task` · `add_task_note` (SCREENS §11 · REQ-030~032).

They run their catalog actions as the token's member with `via=mcp`; `source` is `ai` for tasks the
AI makes and is not in the create schema; a `read` token writes nothing. Synthetic data only.
"""

from pathlib import Path

from test_mcp_tools import READER, WRITER, make_tools, ok, refused

from atrium.app.mcp.tools import McpTools
from atrium.core.service import Service
from atrium.core.store import changelog


def _task(tools: McpTools, title: str = "Send the quote") -> str:
    return str(ok(tools, "create", type="task", fields={"title": title})["id"])


def _commit_vias(service: Service) -> list[tuple[str, str, str | None]]:
    rows = service.conn.execute("SELECT action, via, client FROM commits ORDER BY seq")
    return [tuple(r) for r in rows]


def test_task_tools_have_their_schemas_and_source_is_not_offered(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    assert tools.tools["set_task_status"].input_schema["required"] == ["id", "status"]
    assert tools.tools["assign_task"].input_schema["required"] == ["id", "assignee"]
    assert tools.tools["add_task_note"].input_schema["required"] == ["id", "body"]
    described = ok(tools, "describe_schema")
    task_type = next(t for t in described["types"] if t["type"] == "task")
    assert "source" not in task_type["create_input"]["properties"]
    assert "source_ref" not in task_type["update_input"]["properties"]
    assert {"name": "source", "managed": True}.items() <= next(
        f for f in task_type["fields"] if f["name"] == "source"
    ).items()


def test_a_task_the_ai_creates_is_from_ai_and_its_status_and_notes_change_over_mcp(
    tmp_path: Path,
) -> None:
    tools = make_tools(tmp_path)
    task_id = _task(tools, "거래처 견적서 보내기")
    moved = ok(tools, "set_task_status", id=task_id, status="in_progress")
    assert moved["id"] == task_id and moved["url"].endswith(f"/tasks/{task_id}")
    ok(tools, "add_task_note", id=task_id, body="초안을 보냈고 회신을 기다리는 중")
    found = ok(tools, "get", type="task", id=task_id)
    assert found["fields"]["source"] == "ai"
    assert found["fields"]["status"] == "in_progress"
    assert [n["body"] for n in found["notes"]] == ["초안을 보냈고 회신을 기다리는 중"]
    assert _commit_vias(tools.service)[-3:] == [
        ("task.create", "mcp", WRITER.client),
        ("task.set_status", "mcp", WRITER.client),
        ("task.add_note", "mcp", WRITER.client),
    ]
    entries = changelog.recent_commits(tools.service.conn, 1, None)
    assert entries[0].events[0].type == "task.note_added"


def test_assign_task_assigns_and_unassigns_with_null(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    task_id = _task(tools)
    ok(tools, "assign_task", id=task_id, assignee="P-2")
    assert ok(tools, "get", type="task", id=task_id)["fields"]["assignee"] == "P-2"
    ok(tools, "assign_task", id=task_id, assignee=None)
    assert ok(tools, "get", type="task", id=task_id)["fields"]["assignee"] is None
    assert refused(tools, "assign_task", id=task_id) == "invalid"  # assignee is required


def test_the_ai_cannot_set_the_source_or_retract_a_task(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    assert refused(tools, "create", type="task", fields={"title": "X", "source": "meeting"}) == (
        "invalid"
    )
    assert "retract_task_note" not in tools.tools  # task.retract_note is human — no tool


def test_a_read_token_cannot_use_the_task_tools(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    task_id = _task(tools)
    before = len(_commit_vias(tools.service))
    assert refused(tools, "set_task_status", READER, id=task_id, status="done") == "out_of_scope"
    assert refused(tools, "add_task_note", READER, id=task_id, body="note") == "out_of_scope"
    assert len(_commit_vias(tools.service)) == before


def test_set_task_status_refuses_a_stale_base_ver(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    task_id = _task(tools)
    ok(tools, "update", type="task", id=task_id, fields={"title": "Renamed"})
    assert refused(tools, "set_task_status", id=task_id, status="done", base_ver=1) == "conflict"


def test_list_takes_filter_lists_over_mcp(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    _task(tools, "One")
    done = _task(tools, "Two")
    ok(tools, "set_task_status", id=done, status="done")
    page = ok(tools, "list", type="task", filters={"status": ["backlog", "ready"]})
    assert [i["fields"]["title"] for i in page["items"]] == ["One"]
    assert page["items"][0]["note_count"] == 0
