"""MCP `get` without links by default, and `tail` for the end of long text (#184).

`get` leaves `links` (and `links_truncated`) out and keeps their count, `links_total`;
`include_links=true` answers exactly as `get` did before. `tail=N` reads the last N characters of
each markdown field and says where they start (`ranges`), by the same cutting rules as `offset`;
it is refused together with `offset` or `section`. Synthetic data only.
"""

from pathlib import Path
from typing import Any

import pytest
from test_mcp_page_tools import make_tools
from test_mcp_tools import WRITER, ok, refused

from atrium.app.mcp.longtext import TEXT_LIMIT, cap_links, cut_long_text, window_of
from atrium.app.mcp.tools import McpTools, response_text
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.i18n import Catalog
from atrium.core.registry.mcp import GET_TAIL_MAX

pytestmark = pytest.mark.integration

HUB_LINKS = 64
LONG_LENGTH = 20_000
HANGUL_FIRST = 0xAC00
HANGUL_COUNT = 11_172
DROPPED = {"links", "links_truncated"}


def _page(tools: McpTools, title: str, body: str = "") -> str:
    return str(ok(tools, "create", type="page", fields={"title": title, "body": body})["id"])


def _get(tools: McpTools, object_id: str, **args: Any) -> dict[str, Any]:
    return ok(tools, "get", type="page", id=object_id, **args)


def _long_body(length: int = LONG_LENGTH) -> str:
    """Varied Hangul with a newline now and then, so a dropped or doubled character would show."""
    return "".join(
        "\n" if i % 80 == 79 else chr(HANGUL_FIRST + (i * 7) % HANGUL_COUNT) for i in range(length)
    )


def _hub(tools: McpTools, body: str = "## 개요\n허브 페이지\n") -> str:
    """A page with exactly HUB_LINKS links: half its own mentions, half mentions of it."""
    hub = _page(tools, "허브", body)
    targets = [_page(tools, f"대상 {n}") for n in range(HUB_LINKS // 2)]
    mentions = " ".join(targets)
    ver = _get(tools, hub)["ver"]
    ok(tools, "revise_page", id=hub, body=f"{body}\n{mentions}\n", base_ver=ver)
    for n in range(HUB_LINKS // 2):
        _page(tools, f"언급 {n}", f"{hub} 참고")
    return hub


def _size(answer: JsonValue) -> int:
    assert isinstance(answer, dict)
    return len(response_text(answer).encode("utf-8"))


# -- links -----------------------------------------------------------------------------------------


def test_a_default_get_leaves_the_links_out_and_says_how_many_there_are(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    hub = _hub(tools)
    slim = _get(tools, hub)
    full = _get(tools, hub, include_links=True)
    assert slim["links_total"] == HUB_LINKS == full["links_total"]
    assert DROPPED.isdisjoint(slim)
    assert len(full["links"]) == HUB_LINKS and full["links_truncated"] is False
    links_share = len(response_text({"links": full["links"]}).encode("utf-8"))
    assert _size(full) - _size(slim) >= links_share
    assert _size(slim) < _size(full) / 2  # on a hub page the links are most of the answer


def test_include_links_answers_exactly_as_get_did_before(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    hub = _hub(tools, "## 개요\n" + _long_body())
    typedef = tools.service.active.get("page")
    for window in ({}, {"offset": TEXT_LIMIT}, {"section": "개요"}):
        args: dict[str, JsonValue] = {"id": hub}
        found = tools.service.read(WRITER.person_id, Via.MCP, "page.get", args, WRITER.connection)
        assert isinstance(found, dict)
        # What `get` did before #184, step by step.
        before = cut_long_text(
            cap_links({**found, "url": tools.url(hub)}, hub), typedef, window_of(window, typedef)
        )
        full = _get(tools, hub, include_links=True, **window)
        assert full == before, window
        slim = _get(tools, hub, **window)
        assert slim == {k: v for k, v in full.items() if k not in DROPPED}, window


def test_include_links_false_is_the_default_and_anything_else_is_refused(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    hub = _hub(tools)
    assert _get(tools, hub, include_links=False) == _get(tools, hub)
    for bad in ("true", 1, "yes"):
        result = tools.call("get", {"type": "page", "id": hub, "include_links": bad}, WRITER)
        assert result.error and result.data["fields"] == [
            {"field": "include_links", "code": "not_bool", "message": "validation.not_bool"}
        ]


def test_a_task_and_a_person_also_count_their_links_without_listing_them(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    task = ok(tools, "create", type="task", fields={"title": "합성 작업"})["id"]
    _page(tools, "작업 메모", f"{task} 참고")
    found = ok(tools, "get", type="task", id=task)
    assert found["links_total"] == 1 and DROPPED.isdisjoint(found)
    full = ok(tools, "get", type="task", id=task, include_links=True)
    assert [link["to"] for link in full["links"]] == [task]


# -- tail ------------------------------------------------------------------------------------------


def test_tail_reads_the_last_characters_and_says_where_they_start(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    body = _long_body()
    page_id = _page(tools, "긴 기록", body)
    n = 1_500
    found = _get(tools, page_id, tail=n)
    assert found["fields"]["body"] == body[-n:]
    assert found["ranges"]["body"] == {
        "offset": LONG_LENGTH - n,
        "length": LONG_LENGTH,
        "next_offset": None,
    }
    assert found["truncated"] == [] and "outline" in found
    # The same cutting rules as `offset`: reading from the start it names gives the same text.
    again = _get(tools, page_id, offset=found["ranges"]["body"]["offset"])
    assert again["fields"]["body"] == found["fields"]["body"]


def test_tail_of_the_whole_limit_and_of_more_than_the_text(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    body = _long_body()
    page_id = _page(tools, "긴 기록", body)
    most = _get(tools, page_id, tail=TEXT_LIMIT)
    assert most["fields"]["body"] == body[-TEXT_LIMIT:]
    assert most["ranges"]["body"]["offset"] == LONG_LENGTH - TEXT_LIMIT
    short_id = _page(tools, "짧은 기록", "한 줄짜리 기록")
    whole = _get(tools, short_id, tail=500)
    assert whole["fields"]["body"] == "한 줄짜리 기록"
    assert whole["ranges"]["body"] == {"offset": 0, "length": 8, "next_offset": None}


def test_tail_never_splits_a_character(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    body = "기록 시작\n" + "🙂👍🏽" * 3_000  # characters outside the BMP and a modifier sequence
    page_id = _page(tools, "그림 문자", body)
    found = _get(tools, page_id, tail=5)
    assert found["fields"]["body"] == body[-5:] and len(found["fields"]["body"]) == 5
    assert found["ranges"]["body"]["offset"] == len(body) - 5
    response_text(found).encode("utf-8")  # whole code points only: no lone surrogate


def test_tail_reads_a_tasks_description_too(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    description = "준비\n" + "실행 단계 " * 2_000
    task = ok(tools, "create", type="task", fields={"title": "긴 작업", "description": description})
    found = ok(tools, "get", type="task", id=task["id"], tail=10)
    assert found["fields"]["description"] == description[-10:]
    assert found["ranges"]["description"]["offset"] == len(description) - 10


def test_tail_as_digits_counts_like_offset(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, "긴 기록", _long_body())
    assert _get(tools, page_id, tail="300") == _get(tools, page_id, tail=300)


def _refusal(tools: McpTools, page_id: str, **args: Any) -> list[JsonValue]:
    result = tools.call("get", {"type": "page", "id": page_id, **args}, WRITER)
    assert result.error and result.data["error"] == "invalid", result.data
    fields = result.data["fields"]
    assert isinstance(fields, list)
    return fields


def test_tail_with_offset_or_section_is_refused_with_a_clear_error(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, "긴 기록", "## 개요\n" + _long_body())
    for other, value in (("offset", 0), ("offset", 8000), ("section", "개요")):
        assert _refusal(tools, page_id, tail=10, **{other: value}) == [
            {
                "field": "tail",
                "code": "not_together",
                "message": f"validation.not_together {{'other': '{other}'}}",
            }
        ], other
    assert refused(tools, "get", type="page", id=page_id, tail=10, offset=0) == "invalid"


def test_a_tail_outside_one_to_the_limit_or_not_a_number_is_refused(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, "긴 기록", _long_body())
    assert _refusal(tools, page_id, tail=0)[0] == {
        "field": "tail",
        "code": "too_few",
        "message": "validation.too_few {'min': 1}",
    }
    assert _refusal(tools, page_id, tail=TEXT_LIMIT + 1)[0] == {
        "field": "tail",
        "code": "too_many",
        "message": f"validation.too_many {{'max': {TEXT_LIMIT}}}",
    }
    for bad in (-3, "-3", 2.5, True, "열"):
        code = _refusal(tools, page_id, tail=bad)[0]
        assert isinstance(code, dict) and code["field"] == "tail", bad
        assert code["code"] in {"not_int", "too_few"}, bad


def test_the_schema_caps_tail_at_the_text_limit(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    tail = tools.tools["get"].input_schema["properties"]["tail"]
    assert GET_TAIL_MAX == TEXT_LIMIT == tail["maximum"] and tail["minimum"] == 1


def test_the_get_description_says_how_to_find_links_and_child_pages(catalog: Catalog) -> None:
    for locale in ("en", "ko"):
        text = catalog.text(locale, "mcp.tools.get")
        for needed in ("include_links=true", "child_of", "`list`", "`parent`", "`tail`"):
            assert needed in text, (locale, needed)
