"""MCP long reads — `get` with `offset` · `section`, `list` without bodies, `search` excerpts (#53).

The 8,000-character cap stays (ADR-010 ⑥); a cut `get` says where to read on (`ranges` ·
`next_offset`, a page's `outline`), `offset` reads on and `section` reads one section of a page.
`list` over MCP leaves out markdown fields — the console list keeps them. `search` hits carry an
`excerpt` around the first match. Synthetic data only.
"""

from pathlib import Path
from typing import Any

from service_samples import ADMIN, items
from test_mcp_page_tools import make_tools
from test_mcp_tools import ok, refused

from atrium.app.mcp.longtext import TEXT_LIMIT
from atrium.app.mcp.tools import McpTools
from atrium.core.contracts.records import Via
from atrium.core.service.search import EXCERPT_LENGTH, excerpt, prepare
from atrium.core.store import search_index

LONG_LENGTH = 20_000
LINE = 79  # a newline after every LINE characters of the long body
HANGUL_FIRST = 0xAC00
HANGUL_COUNT = 11_172
FILLER = "가나다라 마바사 "  # holds none of the searched words


def _long_body(length: int = LONG_LENGTH) -> str:
    """Varied Hangul, so a dropped or doubled character at a cut would show."""
    chars = [
        "\n" if i % (LINE + 1) == LINE else chr(HANGUL_FIRST + (i * 7) % HANGUL_COUNT)
        for i in range(length)
    ]
    return "".join(chars)


def _page(tools: McpTools, body: str, title: str = "긴 기록") -> str:
    return str(ok(tools, "create", type="page", fields={"title": title, "body": body})["id"])


def _get(tools: McpTools, page_id: str, **args: Any) -> dict[str, Any]:
    return ok(tools, "get", type="page", id=page_id, **args)


SECTIONED = (
    "# 안내\n머리말\n## 준비\n설치한다\n### 세부\n```\n# 코드 속 줄\n```\n끝\n## 사용\n실행한다\n"
)

# -- get ---------------------------------------------------------------------------------------


def test_reading_on_from_next_offset_rebuilds_a_long_body_exactly(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    body = _long_body()
    page_id = _page(tools, body)
    parts: list[str] = []
    offset: int | None = 0
    while offset is not None:
        found = _get(tools, page_id, offset=offset)
        part = found["fields"]["body"]
        assert len(part) <= TEXT_LIMIT
        parts.append(part)
        offset = found["ranges"]["body"]["next_offset"]
    assert "".join(parts) == body and len(parts) == 3


def test_a_cut_get_names_the_field_and_says_where_to_read_on(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, "## 첫 절\n" + _long_body())
    found = _get(tools, page_id)
    assert found["truncated"] == ["body"]
    assert len(found["fields"]["body"]) == TEXT_LIMIT
    assert found["ranges"]["body"] == {
        "offset": 0,
        "length": LONG_LENGTH + len("## 첫 절\n"),
        "next_offset": TEXT_LIMIT,
    }
    assert found["outline"] == [{"level": 2, "text": "첫 절", "start": 0}]
    last = _get(tools, page_id, offset=2 * TEXT_LIMIT)
    assert last["truncated"] == [] and last["ranges"]["body"]["next_offset"] is None


def test_a_short_get_answers_as_before(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    found = _get(tools, _page(tools, SECTIONED))
    assert found["fields"]["body"] == SECTIONED
    assert not {"truncated", "ranges", "outline", "section"} & set(found)


def test_section_reads_one_section_with_its_sub_headings(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, SECTIONED)
    found = _get(tools, page_id, section=" 준비 ")
    assert found["fields"]["body"] == "## 준비\n설치한다\n### 세부\n```\n# 코드 속 줄\n```\n끝\n"
    assert found["section"] == {
        "title": "준비",
        "start": SECTIONED.index("## 준비"),
        "length": len(found["fields"]["body"]),
    }
    assert [h["text"] for h in found["outline"]] == ["안내", "준비", "세부", "사용"]
    assert found["truncated"] == []


def test_a_missing_section_is_refused_and_code_lines_are_not_headings(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, SECTIONED)
    assert refused(tools, "get", type="page", id=page_id, section="없는 절") == "not_found"
    assert refused(tools, "get", type="page", id=page_id, section="코드 속 줄") == "not_found"
    task = ok(tools, "create", type="task", fields={"title": "Send the quote"})["id"]
    assert refused(tools, "get", type="task", id=task, section="준비") == "invalid"


def test_offset_counts_inside_a_section(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    tail = _long_body(TEXT_LIMIT + 500)
    body = "# 앞\n짧다\n# 긴 절\n" + tail + "\n# 뒤\n끝\n"
    page_id = _page(tools, body)
    first = _get(tools, page_id, section="긴 절")
    section = "# 긴 절\n" + tail + "\n"
    assert first["fields"]["body"] == section[:TEXT_LIMIT]
    assert first["truncated"] == ["body"]
    following = first["ranges"]["body"]["next_offset"]
    rest = _get(tools, page_id, section="긴 절", offset=following)
    assert rest["fields"]["body"] == section[TEXT_LIMIT:]
    assert rest["ranges"]["body"] == {
        "offset": following,
        "length": len(section),
        "next_offset": None,
    }


def test_a_bad_offset_is_refused_and_the_very_end_reads_empty(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, SECTIONED)
    for bad in (-1, "-1", "1.5", " 10", "10 ", "십", "²", "", 1.5, True, len(SECTIONED) + 1):
        assert refused(tools, "get", type="page", id=page_id, offset=bad) == "invalid", bad
    end = _get(tools, page_id, offset=len(SECTIONED))
    assert end["fields"]["body"] == ""
    assert end["ranges"]["body"]["next_offset"] is None


def test_exactly_the_limit_answers_as_before_and_one_more_is_cut(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    at_limit = _long_body(TEXT_LIMIT)
    found = _get(tools, _page(tools, at_limit))
    assert found["fields"]["body"] == at_limit
    assert not {"truncated", "ranges", "outline"} & set(found)
    over = _get(tools, _page(tools, at_limit + "끝", title="하나 더"))
    assert over["truncated"] == ["body"] and over["fields"]["body"] == at_limit
    assert over["ranges"]["body"] == {
        "offset": 0,
        "length": TEXT_LIMIT + 1,
        "next_offset": TEXT_LIMIT,
    }
    assert _get(tools, over["id"], offset=TEXT_LIMIT)["fields"]["body"] == "끝"


def test_a_digit_string_offset_reads_like_the_number(tmp_path: Path) -> None:
    """A client with an older tool list sends `offset` as text (#58)."""
    tools = make_tools(tmp_path)
    page_id = _page(tools, _long_body())
    as_text = _get(tools, page_id, offset=str(TEXT_LIMIT))
    as_number = _get(tools, page_id, offset=TEXT_LIMIT)
    assert as_text["fields"]["body"] == as_number["fields"]["body"]
    assert as_text["ranges"] == as_number["ranges"]
    assert _get(tools, page_id, offset="0")["fields"] == _get(tools, page_id)["fields"]
    too_far = str(LONG_LENGTH + 1)
    assert refused(tools, "get", type="page", id=page_id, offset=too_far) == "invalid"


# -- list ---------------------------------------------------------------------------------------


def test_list_over_mcp_leaves_out_markdown_fields_but_keeps_the_rest(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, SECTIONED)
    ok(tools, "update", type="page", id=page_id, fields={"kind": "guide", "summary": "쓰는 법"})
    ok(tools, "create", type="task", fields={"title": "Send the quote", "description": "길다"})
    page = ok(tools, "list", type="page")["items"][0]
    assert set(page["fields"]) == {"title", "kind", "summary", "parent", "sensitive"}
    assert (page["id"], page["ver"], page["url"]) == (page_id, 2, f"{tools.base_url}/pages/W-1")
    task = ok(tools, "list", type="task")["items"][0]
    assert "description" not in task["fields"] and task["fields"]["title"] == "Send the quote"
    assert task["note_count"] == 0


def test_the_console_list_still_carries_bodies(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    _page(tools, SECTIONED)
    listed = tools.service.read(ADMIN, Via.WEB, "page.list", {})
    assert items(listed)[0]["fields"]["body"] == SECTIONED


def test_the_console_in_list_search_reads_ids_without_bodies(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, FILLER + "청사진")
    prepared = prepare("청사진", ["page"])
    assert prepared is not None
    bare = search_index.run(tools.service.conn, prepared)
    assert [(h.id, h.body) for h in bare] == [(page_id, "")]
    full = search_index.run(tools.service.conn, prepared, with_body=True)
    assert "청사진" in full[0].body


# -- search -------------------------------------------------------------------------------------


def test_search_hits_carry_an_excerpt_around_a_match_in_the_middle(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    body = FILLER * 300 + "새 청사진을 그린다. " + FILLER * 300
    page_id = _page(tools, body, title="설계 메모")
    for query in ("청사진", "사진", "청사진을"):  # three letters, two letters (LIKE), a particle
        hit = next(i for i in ok(tools, "search", query=query)["items"] if i["id"] == page_id)
        assert "청사진" in hit["excerpt"], query
        assert len(hit["excerpt"]) <= EXCERPT_LENGTH + 2  # plus an ellipsis at each end
        assert hit["excerpt"].startswith("…") and hit["excerpt"].endswith("…")


def test_a_title_only_hit_shows_the_beginning_of_the_body(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools, "첫 줄\n둘째 줄", title="청사진 모음")
    hit = next(i for i in ok(tools, "search", query="청사진")["items"] if i["id"] == page_id)
    assert hit["excerpt"] == "첫 줄 둘째 줄"


def test_excerpt_is_deterministic_case_insensitive_and_empty_for_an_empty_body() -> None:
    text = "x" * 500 + " The Blueprint " + "y" * 500
    assert excerpt(text, "blueprint") == excerpt(text, "blueprint")
    assert "Blueprint" in excerpt(text, "blueprint")
    assert excerpt("", "blueprint") == ""
    assert excerpt("short body", "nothing") == "short body"
