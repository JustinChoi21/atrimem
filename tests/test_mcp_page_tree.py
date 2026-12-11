"""MCP and the page tree — `revise_page` · `create` take `parent`, `get` shows `path`, `list`
filters by `parent` (#65 · SCREENS §11). Synthetic data only.

`parent` is a page id or null (top level). A loop is refused with the field error, a `read` token
moves nothing, and `link` cannot touch the mirrored relation `child_of`.
"""

from pathlib import Path
from typing import Any

from test_mcp_page_tools import make_tools
from test_mcp_tools import READER, ok, refused

from atrium.app.mcp.tools import McpTools


def _page(tools: McpTools, title: str, parent: str | None = None) -> str:
    fields = {"title": title, "body": f"{title} 본문"} | (
        {} if parent is None else {"parent": parent}
    )
    return str(ok(tools, "create", type="page", fields=fields)["id"])


def _titles(tools: McpTools, parent: str | None) -> list[str]:
    found = ok(tools, "list", type="page", filters={"parent": parent})
    return [str(i["fields"]["title"]) for i in found["items"]]


def test_revise_page_moves_a_page_and_null_makes_it_top_level(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    area, note = _page(tools, "영역"), _page(tools, "메모")
    ok(tools, "revise_page", id=note, parent=area)
    found = ok(tools, "get", type="page", id=note, include_links=True)
    assert found["fields"]["parent"] == area
    assert {"from": note, "rel": "child_of", "to": area, "title": "영역"} in found["links"]
    assert found["path"] == [{"id": area, "title": "영역"}]
    ok(tools, "revise_page", id=note, parent=None)
    assert ok(tools, "get", type="page", id=note)["path"] == []


def test_list_filters_children_and_top_level_pages_by_title(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    area = _page(tools, "영역")
    _page(tools, "하나", area)
    _page(tools, "가나", area)
    assert _titles(tools, area) == ["가나", "하나"]
    assert _titles(tools, None) == ["영역"]


def test_a_loop_a_read_token_and_a_hand_made_child_of_are_refused(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    area = _page(tools, "영역")
    note = _page(tools, "메모", area)
    assert refused(tools, "revise_page", id=area, parent=note) == "invalid"
    assert refused(tools, "revise_page", READER, id=note, parent=None) == "out_of_scope"
    ends: dict[str, Any] = {"from": area, "rel": "child_of", "to": note}
    assert refused(tools, "link", **ends) == "field_owned"
    assert ok(tools, "get", type="page", id=area)["fields"]["parent"] is None
