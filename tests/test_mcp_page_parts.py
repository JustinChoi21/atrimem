"""MCP `edit_page` · `append_page` — part of a page body as its next revision (#54). Synthetic data.

They run `page.edit` · `page.append` as the token's member with `via=mcp`; `edit_page` needs
`base_ver`; results have the write shape (`id` · `commit` · `ver` · `url` · `replayed` · `undo`);
an `idempotency_key` replays instead of applying twice; a `read` token writes nothing.
"""

from pathlib import Path
from typing import Any

from test_mcp_page_tools import make_tools
from test_mcp_tools import BASE_URL, READER, WRITER, ok, refused

from atrium.app.mcp.tools import MESSAGE_LOCALE, McpTools
from atrium.core.i18n import Catalog

LOG = "# 작업 기록\n- 11-22 시작\n"
GUIDE = "# 안내\n## 준비\n설치한다\n## 사용\n실행한다\n"


def _page(tools: McpTools, body: str) -> str:
    return str(
        ok(tools, "create", type="page", fields={"title": "합성 페이지", "body": body})["id"]
    )


def _get(tools: McpTools, page_id: str) -> dict[str, Any]:
    return ok(tools, "get", type="page", id=page_id)


def test_both_tools_have_their_schemas_and_actions(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    edit, append = tools.tools["edit_page"], tools.tools["append_page"]
    assert (edit.actions, edit.read_only) == (("page.edit",), False)
    assert (append.actions, append.read_only) == (("page.append",), False)
    assert edit.input_schema["required"] == ["id", "base_ver"]
    assert set(edit.input_schema["properties"]) == {
        "id",
        "section",
        "content",
        "old",
        "new",
        "base_ver",
        "idempotency_key",
    }
    assert append.input_schema["required"] == ["id", "content"]
    assert set(append.input_schema["properties"]) == {
        "id",
        "content",
        "base_ver",
        "idempotency_key",
    }


def test_edit_page_replaces_a_section_or_a_string_as_new_revisions(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, GUIDE)
    section = ok(
        tools, "edit_page", id=page_id, base_ver=1, section="준비", content="## 준비\n새로\n"
    )
    assert (section["id"], section["ver"], section["url"]) == (page_id, 2, f"{BASE_URL}/pages/W-1")
    assert section["replayed"] is False and "undo" in section
    ok(tools, "edit_page", id=page_id, base_ver=2, old="실행한다", new="돌린다")
    found = _get(tools, page_id)
    assert found["fields"]["body"] == "# 안내\n## 준비\n새로\n## 사용\n돌린다\n"
    assert found["revision_count"] == 3
    assert (found["revision"]["via"], found["revision"]["client"]) == ("mcp", WRITER.client)


def test_edit_page_refuses_without_base_ver_a_stale_one_and_a_repeated_string(
    tmp_path: Path,
) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, GUIDE)
    assert refused(tools, "edit_page", id=page_id, old="실행한다", new="x") == "invalid"
    ok(tools, "append_page", id=page_id, content="더함")
    assert refused(tools, "edit_page", id=page_id, base_ver=1, old="실행한다", new="x") == (
        "conflict"
    )
    result = tools.call(
        "edit_page", {"id": page_id, "base_ver": 2, "old": "한다", "new": "x"}, WRITER
    )
    error: Any = result.data["fields"]
    assert result.error and error[0]["code"] == "match_count"
    assert "{'count': 2}" in str(error[0]["message"])
    assert _get(tools, page_id)["revision_count"] == 2


def test_the_count_reaches_the_ai_as_an_english_sentence(catalog: Catalog) -> None:
    sentence = catalog.text(MESSAGE_LOCALE, "validation.match_count", {"count": 2})
    assert sentence == "This text appears 2 times; it must appear exactly once."


def test_tool_descriptions_say_which_page_tool_to_use(catalog: Catalog) -> None:
    for tool in ("revise_page", "edit_page", "append_page"):
        text = catalog.text(MESSAGE_LOCALE, f"mcp.tools.{tool}")
        assert "edit_page" in text or tool == "edit_page", tool
        assert "append_page" in text or tool == "append_page", tool


def test_append_page_adds_after_a_blank_line_without_base_ver(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, LOG)
    ok(tools, "append_page", id=page_id, content="- 11-23 이어서")
    assert _get(tools, page_id)["fields"]["body"] == LOG + "\n- 11-23 이어서"


def test_an_idempotency_key_replays_instead_of_appending_twice(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, LOG)
    args: dict[str, Any] = {"id": page_id, "content": "- 한 번만", "idempotency_key": "log-1123"}
    first, again = ok(tools, "append_page", **args), ok(tools, "append_page", **args)
    assert (first["replayed"], again["replayed"]) == (False, True)
    assert again["commit"] == first["commit"]
    assert _get(tools, page_id)["fields"]["body"].count("- 한 번만") == 1
    edit: dict[str, Any] = {"id": page_id, "base_ver": 2, "old": "시작", "new": "출발"}
    edit["idempotency_key"] = "edit-1123"
    assert ok(tools, "edit_page", **edit)["replayed"] is False
    assert ok(tools, "edit_page", **edit)["replayed"] is True


def test_a_read_token_writes_nothing(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, LOG)
    assert refused(tools, "append_page", READER, id=page_id, content="x") == "out_of_scope"
    assert refused(tools, "edit_page", READER, id=page_id, base_ver=1, old="시작", new="x") == (
        "out_of_scope"
    )
    assert _get(tools, page_id)["revision_count"] == 1


def test_get_still_reads_the_first_of_two_equal_headings_but_edit_refuses(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, "## 준비\n첫째\n## 준비\n둘째\n")
    first = ok(tools, "get", type="page", id=page_id, section="준비")
    assert first["fields"]["body"] == "## 준비\n첫째\n"
    result = tools.call(
        "edit_page",
        {"id": page_id, "base_ver": 1, "section": "준비", "content": "## 준비\n새\n"},
        WRITER,
    )
    error: Any = result.data["fields"]
    assert result.error and error[0]["code"] == "heading_count"


def test_the_heading_count_reaches_the_ai_as_an_english_sentence(catalog: Catalog) -> None:
    sentence = catalog.text(MESSAGE_LOCALE, "validation.heading_count", {"count": 2})
    assert sentence == "2 sections have this heading; it must name exactly one."
