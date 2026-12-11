"""MCP answer sizes (#98) — one row per known tool's answer while `[metrics] mcp_response_sizes` is
on: tool · object id · caller · UTF-8 bytes · cut · ok/error · the arguments in short (#183: names
and short values, free text as its length). Never a free-text argument, never the answer's content;
a row that cannot be written never fails the call. Synthetic data only.
"""

import json
import logging
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient
from test_mcp_http import BASE_URL as HTTP_BASE_URL
from test_mcp_http import call, token
from test_mcp_page_tools import make_tools
from test_mcp_tools import WRITER, ok, refused

from atrium.app.mcp.call_args import MORE, NUMBER, call_args
from atrium.app.mcp.longtext import TEXT_LIMIT
from atrium.app.mcp.tools import McpTools, response_text
from atrium.app.wiring import Assembled, assemble
from atrium.cli.main import main
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.metrics import McpResponseSize
from atrium.core.store.connection import BUSY_TIMEOUT_MS, open_db
from atrium.core.store.response_sizes import ResponseSizeLog, sizes_since

EVERYTHING = "0000"  # earlier than any `at`
SECRET_QUERY = "보라색코끼리검색어"
SECRET_BODY = "초록색기린본문내용"
COLUMNS = {"id", "at", "tool", "target", "client", "size", "truncated", "outcome", "args"}


def measuring(tmp_path: Path) -> McpTools:
    plain = make_tools(tmp_path)
    return McpTools(plain.service, plain.base_url, plain.text, ResponseSizeLog(plain.service.conn))


def rows(tools: McpTools) -> list[McpResponseSize]:
    return sizes_since(tools.service.conn, EVERYTHING)


def new_page(tools: McpTools, body: str = "짧은 본문") -> str:
    return str(
        ok(tools, "create", type="page", fields={"title": "합성 페이지", "body": body})["id"]
    )


def count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def test_with_the_setting_off_nothing_is_recorded(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    ok(tools, "get", type="page", id=new_page(tools))
    ok(tools, "search", query="본문")
    assert count(tools.service.conn, "mcp_response_sizes") == 0


def test_with_the_setting_on_every_call_gets_its_row(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    page_id = new_page(tools)
    found = tools.call("get", {"type": "page", "id": page_id}, WRITER)
    listed = tools.call("list", {"type": "page"}, WRITER)
    recorded = rows(tools)
    assert [r.tool for r in recorded] == ["create", "get", "list"]
    get = recorded[1]
    assert (get.target, get.client, get.ok, get.truncated) == (page_id, WRITER.client, True, False)
    assert get.size == len(response_text(found.data).encode("utf-8"))
    assert recorded[2].size == len(response_text(listed.data).encode("utf-8"))
    assert all(r.at.endswith("Z") for r in recorded)


def test_a_tool_without_an_id_argument_records_no_target(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    new_page(tools)
    ok(tools, "search", query="본문")
    ok(tools, "describe_schema")
    assert [(r.tool, r.target) for r in rows(tools)] == [
        ("create", None),
        ("search", None),
        ("describe_schema", None),
    ]


def test_a_refusal_is_recorded_as_an_error_with_its_size(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    result = tools.call("get", {"type": "page", "id": "W-999"}, WRITER)
    assert result.error
    (row,) = rows(tools)
    assert (row.tool, row.target, row.ok) == ("get", "W-999", False)
    assert row.size == len(response_text(result.data).encode("utf-8"))


def test_a_cut_answer_is_marked_and_a_whole_one_is_not(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    long_id = new_page(tools, "가" * (TEXT_LIMIT + 500))
    short_id = new_page(tools)
    ok(tools, "get", type="page", id=long_id)
    ok(tools, "get", type="page", id=short_id)
    gets = [r for r in rows(tools) if r.tool == "get"]
    assert [(r.target, r.truncated) for r in gets] == [(long_id, True), (short_id, False)]
    # Hangul is three bytes in UTF-8: the size counts bytes, not characters
    assert gets[0].size is not None and gets[0].size > 3 * TEXT_LIMIT


def test_an_unknown_tool_is_refused_and_not_recorded(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    refused(tools, "no_such_tool")
    assert rows(tools) == []


def test_no_argument_value_and_no_answer_content_reaches_the_table(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    page_id = new_page(tools, f"{SECRET_BODY} 와 그 밖의 문장")
    ok(tools, "get", type="page", id=page_id)
    ok(tools, "search", query=SECRET_QUERY)
    ok(tools, "append_page", id=page_id, content=SECRET_BODY, base_ver=1)
    tools.call("get", {"type": "page", "id": SECRET_QUERY}, WRITER)  # not an id: not kept
    conn = tools.service.conn
    assert {row[1] for row in conn.execute("PRAGMA table_info(mcp_response_sizes)")} == COLUMNS
    stored = conn.execute("SELECT * FROM mcp_response_sizes").fetchall()
    assert len(stored) == 5
    text = repr(stored)
    for secret in (SECRET_QUERY, SECRET_BODY, "합성 페이지", "짧은 본문"):
        assert secret not in text
    assert {row.target for row in rows(tools)} == {None, page_id}


def test_recording_makes_no_commit_no_activity_and_no_search_row(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    page_id = new_page(tools)
    conn = tools.service.conn
    before = {t: count(conn, t) for t in ("commits", "commit_events", "search")}
    ok(tools, "get", type="page", id=page_id)
    ok(tools, "search", query="본문")
    assert {t: count(conn, t) for t in before} == before
    assert count(conn, "mcp_response_sizes") == 3


def test_a_failed_write_is_logged_and_the_answer_stays_whole(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    plain = make_tools(tmp_path)
    page_id = new_page(plain)
    broken = sqlite3.connect(":memory:")  # no mcp_response_sizes table here
    tools = McpTools(plain.service, plain.base_url, plain.text, ResponseSizeLog(broken))
    with caplog.at_level(logging.WARNING, logger="atrium.metrics"):
        result = tools.call("get", {"type": "page", "id": page_id}, WRITER)
    assert not result.error and result.data["id"] == page_id
    assert result.data == plain.call("get", {"type": "page", "id": page_id}, WRITER).data
    assert len(caplog.records) == 1 and "not recorded (get)" in caplog.records[0].getMessage()
    broken.close()
    with caplog.at_level(logging.WARNING, logger="atrium.metrics"):
        assert not tools.call("describe_schema", {}, WRITER).error  # a closed connection too
    assert len(caplog.records) == 2


def test_a_row_never_joins_an_open_transaction(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    tools = make_tools(tmp_path)
    conn = tools.service.conn
    log = ResponseSizeLog(conn)
    row = McpResponseSize("2026-11-24T00:00:00Z", "get", None, "합성", 10, False, True)
    conn.execute("BEGIN")
    with caplog.at_level(logging.WARNING, logger="atrium.metrics"):
        log(row)
    conn.execute("ROLLBACK")
    assert count(conn, "mcp_response_sizes") == 0 and len(caplog.records) == 1
    log(row)
    assert count(conn, "mcp_response_sizes") == 1


def test_a_locked_database_drops_the_row_at_once_and_the_answer_goes_out(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    tools = measuring(tmp_path)
    page_id = new_page(tools)
    conn = tools.service.conn
    other = open_db(Path(conn.execute("PRAGMA database_list").fetchone()[2]))
    other.execute("BEGIN IMMEDIATE")  # another process writing (import apply · lint --write)
    try:
        started = time.monotonic()
        with caplog.at_level(logging.WARNING, logger="atrium.metrics"):
            result = tools.call("get", {"type": "page", "id": page_id}, WRITER)
        waited = time.monotonic() - started
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert not result.error and result.data["id"] == page_id
    assert waited < 1.0  # the busy timeout is five seconds
    assert len(caplog.records) == 1 and "locked" in caplog.records[0].getMessage()
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == BUSY_TIMEOUT_MS
    assert [r.tool for r in rows(tools)] == ["create"]  # the get's row was dropped


def test_a_call_that_raises_is_recorded_as_an_error_and_the_error_goes_on(tmp_path: Path) -> None:
    tools = measuring(tmp_path)

    def broken(*_: object) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    tools._runners["get"] = broken
    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        tools.call("get", {"type": "page", "id": "W-4"}, WRITER)
    (row,) = rows(tools)
    assert (row.tool, row.target, row.size, row.truncated, row.ok) == (
        "get",
        "W-4",
        None,
        False,
        False,
    )


# -- over HTTP, assembled like `atrium serve` --------------------------------------------------


@pytest.fixture
def measured_folder(tmp_path: Path) -> Iterator[Assembled]:
    assert main(["--data", str(tmp_path), "init"]) == 0
    config = DataFolder(tmp_path).config_file
    text = config.read_text(encoding="utf-8")
    assert "mcp_response_sizes = false" in text
    config.write_text(text.replace("mcp_response_sizes = false", "mcp_response_sizes = true"))
    built = assemble(DataFolder(tmp_path))
    yield built
    built.service.conn.close()


@pytest.mark.integration
def test_the_recorded_size_is_the_text_the_client_receives(measured_folder: Assembled) -> None:
    bearer = token(measured_folder)
    with TestClient(measured_folder.console.app(), base_url=HTTP_BASE_URL) as client:
        made: dict[str, Any] = call(
            client, bearer, "create", type="page", fields={"title": "합성", "body": "본문 " * 50}
        )
        page_id = made["structuredContent"]["id"]
        got = call(client, bearer, "get", type="page", id=page_id)
    recorded = sizes_since(measured_folder.service.conn, EVERYTHING)
    assert [(r.tool, r.client) for r in recorded] == [
        ("create", "Claude Code test"),
        ("get", "Claude Code test"),
    ]
    assert recorded[1].target == page_id
    assert recorded[1].size == len(got["content"][0]["text"].encode("utf-8"))


# -- the arguments in short (#183) -------------------------------------------------------------


def _args_of(tools: McpTools, tool: str) -> list[Any]:
    return [json.loads(r.args) for r in rows(tools) if r.tool == tool and r.args is not None]


def test_list_activity_records_its_window_page_and_detail(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    ok(
        tools,
        "list_activity",
        actor="P-1",
        via="mcp",
        since="2026-11-24T00:00:00Z",
        until="2026-11-25",
        limit=50,
        cursor="120",
    )
    ok(tools, "list_activity", detail=True, target="W-3")
    assert _args_of(tools, "list_activity") == [
        {
            "actor": "P-1",
            "cursor": "120",
            "limit": 50,
            "since": "2026-11-24T00:00:00Z",
            "until": "2026-11-25",
            "via": "mcp",
        },
        {"detail": True, "target": "W-3"},
    ]


def test_get_and_search_record_ids_and_numbers_and_free_text_as_its_length(
    tmp_path: Path,
) -> None:
    tools = measuring(tmp_path)
    page_id = new_page(tools, f"# 머리\n\n{SECRET_BODY}")
    ok(tools, "get", type="page", id=page_id, offset=0)
    ok(tools, "get", type="page", id=page_id, section="머리")
    ok(tools, "search", query=SECRET_QUERY, type="page")
    (create,) = _args_of(tools, "create")
    assert create == {"fields": {"body": {"len": 15}, "title": {"len": 6}}, "type": "page"}
    assert _args_of(tools, "get") == [
        {"id": page_id, "offset": 0, "type": "page"},
        {"id": page_id, "section": {"len": 2}, "type": "page"},
    ]
    assert _args_of(tools, "search") == [{"query": {"len": len(SECRET_QUERY)}, "type": "page"}]
    stored = repr(tools.service.conn.execute("SELECT args FROM mcp_response_sizes").fetchall())
    for secret in (SECRET_QUERY, SECRET_BODY, "머리", "합성 페이지"):
        assert secret not in stored


def test_get_records_include_links_and_tail_as_their_values(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    page_id = new_page(tools, SECRET_BODY)
    ok(tools, "get", type="page", id=page_id, include_links=True, tail=500)
    ok(tools, "get", type="page", id=page_id, include_links=False)
    tools.call("get", {"type": "page", "id": page_id, "tail": 5, "offset": 0}, WRITER)
    assert _args_of(tools, "get") == [
        {"id": page_id, "include_links": True, "tail": 500, "type": "page"},
        {"id": page_id, "include_links": False, "type": "page"},
        {"id": page_id, "offset": 0, "tail": 5, "type": "page"},
    ]
    assert [r.ok for r in rows(tools) if r.tool == "get"] == [True, True, False]


def test_a_refused_or_failed_call_still_records_its_arguments(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    tools.call("list_activity", {"detail": True, "limit": 50}, WRITER)
    tools.call("get", {"type": "page", "id": SECRET_QUERY}, WRITER)
    recorded = rows(tools)
    assert [(r.ok, r.args) for r in recorded] == [
        (False, '{"detail":true,"limit":50}'),
        (False, f'{{"id":{{"len":{len(SECRET_QUERY)}}},"type":"page"}}'),
    ]


SECRET_KEY = "sk_live_0123456789abcdef"  # a made-up key shape, not a real one
SECRET_WORD = "mysecretpassphrase"


def _short(tools: McpTools, tool: str, **args: Any) -> Any:
    return json.loads(call_args(args, tools.shapes[tool]))


def test_a_value_outside_the_allowed_ones_is_kept_as_its_length_only(tmp_path: Path) -> None:
    tools = measuring(tmp_path)
    tools.call("list_activity", {"via": SECRET_KEY}, WRITER)
    tools.call("list", {"type": "page", "sort": SECRET_WORD}, WRITER)
    ok(tools, "list_activity", via="mcp")
    ok(tools, "list", type="page", sort="updated_at")
    assert [json.loads(str(r.args)) for r in rows(tools)] == [
        {"via": {"len": len(SECRET_KEY)}},
        {"sort": {"len": len(SECRET_WORD)}, "type": "page"},
        {"via": "mcp"},
        {"sort": "updated_at", "type": "page"},
    ]
    stored = repr(tools.service.conn.execute("SELECT args FROM mcp_response_sizes").fetchall())
    assert SECRET_KEY not in stored and SECRET_WORD not in stored


def test_enum_like_arguments_keep_only_their_schema_or_workspace_values(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    assert _short(tools, "set_task_status", id="T-1", status="done") == {
        "id": "T-1",
        "status": "done",
    }
    assert _short(tools, "set_task_status", status="hunter2") == {"status": {"len": 7}}
    assert _short(tools, "revise_page", kind="note") == {"kind": "note"}
    assert _short(tools, "revise_page", kind="Secretkind") == {"kind": {"len": 10}}
    assert _short(tools, "get", type="page") == {"type": "page"}
    assert _short(tools, "get", type="secret") == {"type": {"len": 6}}
    assert _short(tools, "link", rel="mentions", to="W-2") == {"rel": "mentions", "to": "W-2"}
    assert _short(tools, "link", rel=SECRET_WORD) == {"rel": {"len": len(SECRET_WORD)}}
    assert _short(tools, "list_activity", since="last week", cursor="next") == {
        "since": {"len": 9},
        "cursor": {"len": 4},
    }


def test_a_field_value_is_never_kept_except_an_object_id(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    fields = {
        "title": "합성",
        "body": 1234567890123456,  # a number where a field is: its kind only
        "parent": "W-2",
        "kind": "note",
        "summary": None,
        "tags": ["a", "b"],
        "secret_named_field": "x",
        "Bad Name": 1,
    }
    assert _short(tools, "create", type="page", fields=fields, idempotency_key="abc-123") == {
        "type": "page",
        "idempotency_key": {"len": 7},
        "fields": {
            "title": {"len": 2},
            "body": NUMBER,
            "parent": "W-2",
            "kind": {"len": 4},
            "summary": None,
            MORE: 3,  # `tags` is not a page field either
        },
    }


def test_names_that_are_not_the_tools_parameters_are_only_counted(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    assert _short(tools, "list_activity", limit=5, password="x", my_secret_name=1) == {
        "limit": 5,
        MORE: 2,
    }
    shape = tools.shapes["list_activity"]
    assert call_args({"limit": 1, "via": "mcp"}, shape) == call_args(
        {"via": "mcp", "limit": 1}, shape
    )
    assert call_args({"limit": 1, "via": "mcp"}, shape) == '{"limit":1,"via":"mcp"}'
