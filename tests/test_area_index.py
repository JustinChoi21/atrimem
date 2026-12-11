"""Area index bodies from a synthetic page tree (#94) — one line per page, children indented once,
siblings by title, `(요약 없음)` for a page without a summary. Every page here is made up."""

from datetime import UTC, datetime, timedelta

from atrium.core.domain.area_index import (
    INDEX_DEPTH,
    MARKER,
    MAX_SUMMARY_LENGTH,
    NO_SUMMARY,
    TreePage,
    build_index,
    is_generated,
    same_content,
)

NOW = datetime(2026, 1, 5, 3, 0, tzinfo=UTC)
AREA = TreePage("W-1", "Sample area", "reference", "Everything about the sample area", None)


def page(
    n: int, title: str, parent: str | None, summary: str | None = "Read for details"
) -> TreePage:
    return TreePage(f"W-{n}", title, "note", summary, parent)


def sample_tree() -> list[TreePage]:
    """Area W-1 with its index W-2, two children (one with a child and a grandchild), a page
    elsewhere, and no retracted page — the caller passes live pages only."""
    return [
        AREA,
        page(2, "Area index", "W-1"),
        page(3, "beta guide", "W-1", "Read when setting up beta"),
        page(4, "Alpha notes", "W-1", None),
        page(5, "Beta details", "W-3", "  Read for\nthe   details "),
        page(6, "Deep page", "W-5"),
        page(7, "Elsewhere", None),
    ]


def test_the_index_lists_children_and_grandchildren_by_title_with_kind_and_summary() -> None:
    index = build_index(AREA, sample_tree(), "W-2", NOW)
    assert index.body == (
        "**요약:** [Sample area](/pages/W-1) 아래 페이지 3개의 색인. "
        "줄마다 제목 · 종류 · 언제 읽을지(요약) — 여기서 필요한 페이지를 골라 읽는다.\n"
        "\n"
        f"{MARKER}2026-01-05T03:00:00Z\n"
        "\n"
        "- [Alpha notes](/pages/W-4) · note · (요약 없음)\n"
        "- [beta guide](/pages/W-3) · note · Read when setting up beta\n"
        "  - [Beta details](/pages/W-5) · note · Read for the details · 하위 1개\n"
    )
    assert (index.listed, index.without_summary) == (3, 1)
    assert INDEX_DEPTH == 2  # the expected body above stops at grandchildren


def test_a_retracted_page_and_its_children_are_not_listed() -> None:
    live = [p for p in sample_tree() if p.id != "W-3"]  # W-3 retracted: W-5 hangs off nothing live
    body = build_index(AREA, live, "W-2", NOW).body
    assert "W-3" not in body and "W-5" not in body and "/pages/W-4" in body


def test_an_area_without_children_says_so() -> None:
    index = build_index(AREA, [AREA, page(2, "Area index", "W-1")], "W-2", NOW)
    assert index.listed == 0 and index.body.endswith("하위 페이지 없음.\n")


def test_titles_cannot_break_the_link_and_long_summaries_are_cut() -> None:
    long = "x" * (MAX_SUMMARY_LENGTH + 10)
    tree = [AREA, TreePage("W-9", "Odd [draft] title", None, long, "W-1")]
    line = build_index(AREA, tree, "W-2", NOW).body.splitlines()[-1]
    assert line.startswith("- [Odd \\[draft\\] title](/pages/W-9) · (종류 없음) · ")
    assert line.endswith("x…") and len(line.split(" · ")[-1]) == MAX_SUMMARY_LENGTH


def test_a_blank_summary_counts_as_missing() -> None:
    index = build_index(AREA, [AREA, page(3, "Blank", "W-1", "   ")], "W-2", NOW)
    assert index.without_summary == 1 and index.body.endswith(f"· {NO_SUMMARY}\n")


def test_only_the_marker_time_may_differ_for_the_same_content() -> None:
    first = build_index(AREA, sample_tree(), "W-2", NOW).body
    later = build_index(AREA, sample_tree(), "W-2", NOW + timedelta(days=7)).body
    assert first != later and same_content(first, later)
    renamed = [*sample_tree()[:-1], page(7, "Elsewhere", "W-1")]
    assert not same_content(first, build_index(AREA, renamed, "W-2", NOW).body)
    assert not same_content("hand-written text", first)


def test_only_an_empty_body_or_an_index_counts_as_generated() -> None:
    assert is_generated("") and is_generated("  \n")
    assert is_generated(build_index(AREA, sample_tree(), "W-2", NOW).body)
    assert not is_generated("**요약:** a page people wrote\n\nNotes.\n")
    assert not is_generated("**요약:** 크기 초과 0\n\n`atrium lint` · 2026-01-05T03:00:00Z\n")
    assert not is_generated(f"**요약:** x\n\nIntro.\n\nLater: {MARKER}2026\n")  # not in the head
