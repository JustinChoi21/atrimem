"""`list_external_refs` (#222) — the agents' read of external references over MCP.

It answers "which pages and tasks link to this Drive folder?" in one call: references with the
objects that carry them, narrowed by host, `ext_id` prefix, exact `ext_id` or link, label or object.
It is read only, leaves out what a connection without sensitive read may not see (ADR-021), pages
like `list` and keeps its answer small. Synthetic names and links only.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, ALL_TYPES, command, make_service
from test_mcp_tools import BASE_URL, READER, WRITER, _text, ok, refused

from atrium.app.mcp.tools import DEFAULT_PAGE, REF_OBJECTS, Caller, McpTools, response_text
from atrium.core.contracts.records import AiConnection, JsonValue, TokenScope
from atrium.core.service import ref_reads

pytestmark = pytest.mark.integration
TOOL = "list_external_refs"
DRIVE = "https://drive.google.com/drive/folders/"
CODE = "https://code.example.com/sample/repo"
SEES_SENSITIVE = Caller(
    WRITER.person_id, "Trusted test", TokenScope.READ, AiConnection("pat-3", True)
)
PAGE_BYTES = 40_000  # a default page of the busiest synthetic store below


@pytest.fixture
def tools(tmp_path: Path) -> Iterator[McpTools]:
    service = make_service(tmp_path, enabled=(*ALL_TYPES, "page"))
    yield McpTools(service, BASE_URL, _text)
    service.conn.close()


def _page(tools: McpTools, title: str) -> str:
    return tools.service.apply(command("page.create", title=title, body="Body")).target


def _ref(tools: McpTools, target: str, **ref: JsonValue) -> None:
    tools.service.apply(command("external_ref.add", args={"object": target, **ref}))


@pytest.fixture
def linked(tools: McpTools) -> dict[str, str]:
    ids = {"plan": _page(tools, "Garden plan"), "notes": _page(tools, "Kitchen notes")}
    ids["errand"] = tools.service.apply(command("task.create", title="Buy seed trays")).target
    folder = {"ext_id": "gdrive:abc", "label": "workspace/garden"}
    _ref(tools, ids["plan"], url=DRIVE + "abc", **folder)
    _ref(tools, ids["errand"], url="https://drive.google.com/drive/u/0/folders/abc", **folder)
    _ref(tools, ids["notes"], url=DRIVE + "xyz", ext_id="gdrive:xyz", label="workspace/kitchen")
    _ref(tools, ids["plan"], url=CODE, label="Sample repo")
    return ids


def _labels(found: dict[str, Any]) -> list[str]:
    return [item["label"] for item in found["items"]]


def test_the_tool_is_read_only_and_a_read_token_may_call_it(
    tools: McpTools, linked: dict[str, str]
) -> None:
    tool = tools.tools[TOOL]
    assert tool.read_only and tool.actions == ("external_ref.list",)
    assert tool.description == f"mcp.tools.{TOOL}"
    found = ok(tools, TOOL, READER)
    assert set(found) == {"items", "total", "next_cursor", "hosts"}
    garden = found["items"][1]
    assert [o["id"] for o in garden["objects"]] == [linked["plan"], linked["errand"]]
    assert {k: garden["objects"][0][k] for k in ("id", "type", "title")} == {
        "id": linked["plan"],
        "type": "page",
        "title": "Garden plan",
    }


def test_filters_by_host_prefix_exact_id_link_label_and_object(
    tools: McpTools, linked: dict[str, str]
) -> None:
    assert _labels(ok(tools, TOOL, host="drive.google.com")) == [
        "workspace/garden",
        "workspace/kitchen",
    ]
    assert _labels(ok(tools, TOOL, ext_id_prefix="gdrive:", label="kitchen")) == [
        "workspace/kitchen"
    ]
    by_id = ok(tools, TOOL, ext_id="gdrive:abc")["items"]
    by_url = ok(tools, TOOL, url="https://drive.google.com/drive/u/0/folders/abc")["items"]
    assert by_id == by_url and len(by_id) == 1 and by_id[0]["object_count"] == 2
    assert _labels(ok(tools, TOOL, object=linked["plan"])) == ["Sample repo", "workspace/garden"]
    assert ok(tools, TOOL, host="code.example.com", ext_id_prefix="gdrive:")["items"] == []
    assert refused(tools, TOOL, host="") == "invalid"


def test_a_connection_without_sensitive_read_does_not_see_sensitive_items(
    tools: McpTools, linked: dict[str, str]
) -> None:
    mark = command("page.set_sensitive", actor=ADMIN, target=linked["plan"], sensitive=True)
    tools.service.apply(mark)
    blind = ok(tools, TOOL, READER)
    assert _labels(blind) == ["workspace/garden", "workspace/kitchen"]
    assert [o["id"] for o in blind["items"][0]["objects"]] == [linked["errand"]]
    assert blind["total"] == 2 and [h["host"] for h in blind["hosts"]] == ["drive.google.com"]
    assert ok(tools, TOOL, READER, object=linked["plan"])["items"] == []
    assert "Garden plan" not in response_text(blind)
    seen = ok(tools, TOOL, SEES_SENSITIVE)
    assert seen["total"] == 3 and seen["items"][1]["objects"][0]["sensitive"] is True


def test_pages_like_list_and_keeps_the_answer_small(tools: McpTools) -> None:
    pages = [_page(tools, f"Page {n:02d} " + "x" * 150) for n in range(ref_reads.MAX_OBJECTS + 2)]
    for n in range(DEFAULT_PAGE + 5):
        for page in pages:
            _ref(tools, page, url=f"https://docs.example.com/d/{n:02d}", label=f"Doc {n:02d}")
    first = ok(tools, TOOL)
    assert len(first["items"]) == DEFAULT_PAGE and first["next_cursor"] == str(DEFAULT_PAGE)
    assert first["total"] == DEFAULT_PAGE + 5
    assert all(len(i["objects"]) == REF_OBJECTS for i in first["items"])
    assert all(i["object_count"] == len(pages) for i in first["items"])
    assert len(response_text(first).encode("utf-8")) < PAGE_BYTES
    (one,) = ok(tools, TOOL, url="https://docs.example.com/d/03")["items"]
    assert len(one["objects"]) == ref_reads.MAX_OBJECTS and one["object_count"] == len(pages)
    rest = ok(tools, TOOL, cursor=first["next_cursor"], limit=100)
    assert len(rest["items"]) == 5 and rest["next_cursor"] is None
    assert refused(tools, TOOL, limit=101) == "invalid"
    assert refused(tools, TOOL, cursor="next") == "invalid"
