"""MCP `get` links — the far end's title and a cap on how many one answer carries (#67).

Each link names the `title` of the object at its other end. One answer carries at most
`LINK_LIMIT` links (the list tools' maximum — ADR-010 ⑥): the object's own links first, then the
ones other objects make to it; `links_total` counts them all and `links_truncated` says whether some
were left out. Synthetic data only.
"""

from pathlib import Path

import pytest
from test_mcp_page_tools import make_tools
from test_mcp_tools import ok

from atrium.app.mcp.longtext import LINK_LIMIT
from atrium.app.mcp.tools import McpTools

pytestmark = pytest.mark.integration


def _page(tools: McpTools, title: str, body: str = "") -> str:
    return str(ok(tools, "create", type="page", fields={"title": title, "body": body})["id"])


def test_each_link_carries_the_title_of_its_other_end(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    guide = _page(tools, "합성 안내")
    note = _page(tools, "합성 메모", f"{guide} 참고")
    found = ok(tools, "get", type="page", id=guide, include_links=True)
    assert found["links"] == [{"from": note, "rel": "mentions", "to": guide, "title": "합성 메모"}]
    assert (found["links_total"], found["links_truncated"]) == (1, False)
    mine = ok(tools, "get", type="page", id=note, include_links=True)
    assert mine["links"][0]["title"] == "합성 안내"


def test_a_hub_page_keeps_its_own_links_first_and_says_how_many_there_are(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    hub, elsewhere = _page(tools, "허브"), _page(tools, "다른 곳")
    extra = 5
    for n in range(LINK_LIMIT + extra):
        _page(tools, f"언급 {n}", f"{hub} 참고")
    found = ok(tools, "get", type="page", id=hub, include_links=True)
    assert (found["links_total"], found["links_truncated"]) == (LINK_LIMIT + extra, True)
    ok(tools, "revise_page", id=hub, body=f"{elsewhere}로 이어진다", base_ver=found["ver"])
    found = ok(tools, "get", type="page", id=hub, include_links=True)
    assert len(found["links"]) == LINK_LIMIT
    assert found["links"][0] == {
        "from": hub,
        "rel": "mentions",
        "to": elsewhere,
        "title": "다른 곳",
    }
    assert (found["links_total"], found["links_truncated"]) == (LINK_LIMIT + extra + 1, True)
    assert all(isinstance(link["title"], str) for link in found["links"])
