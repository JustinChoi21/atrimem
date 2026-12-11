"""Recording-rule checks (`atrium/core/domain/lint.py` · #55) on synthetic pages — each check is
caught at its threshold and not just below it."""

from datetime import UTC, datetime, timedelta

import pytest

from atrium.core.domain.lint import (
    DUPLICATE_MIN_LENGTH,
    GET_CUT_LENGTH,
    MAX_LISTED,
    REWRITE_LIMIT,
    STALE_STATUS_AFTER,
    LintInput,
    LintPage,
    check_broken_refs,
    check_cut,
    check_duplicates,
    check_orphans,
    check_rewrites,
    check_size,
    check_stale_status,
    check_unclassified,
    run_checks,
)
from atrium.core.domain.references import references, site_origin

NOW = datetime(2026, 11, 23, 5, 0, tzinfo=UTC)


def page(
    page_id: str = "W-1",
    body: str = "",
    kind: str | None = "note",
    summary: str | None = "Sample summary",
    updated_at: datetime = NOW,
    recent_revisions: int = 1,
    parent: str | None = None,
) -> LintPage:
    title = f"Sample {page_id}"
    return LintPage(page_id, title, body, kind, summary, updated_at, recent_revisions, parent)


def flagged(findings: list) -> list[str]:  # type: ignore[type-arg]
    return [f.page_id for f in findings]


@pytest.mark.parametrize(
    ("kind", "limit"),
    [
        ("status", 3000),
        ("policy", 5000),
        ("guide", 5000),
        ("note", 7500),
        ("log", 7500),
        (None, 7500),
    ],
)
def test_size_is_flagged_past_the_kind_limit_and_not_at_it(kind: str | None, limit: int) -> None:
    at_limit = page("W-1", "가" * limit, kind)
    over = page("W-2", "가" * (limit + 1), kind)
    assert flagged(check_size([at_limit, over])) == ["W-2"]


def test_a_body_past_the_get_cut_is_flagged_separately_whatever_its_kind() -> None:
    at_cut = page("W-1", "a" * GET_CUT_LENGTH, "reference")
    over = page("W-2", "a" * (GET_CUT_LENGTH + 1), "reference")
    assert flagged(check_cut([at_cut, over])) == ["W-2"]
    assert "8,001자 > 8,000" in check_cut([over])[0].value


def test_references_include_site_paths_but_not_code_or_other_prefixes() -> None:
    body = (
        "See W-3 and W-3.r2.\n\n```\nopen T-7\n```\n\n[link](/pages/W-12)\n"
        "ADR-015 · REQ-001 · AW-4 · P-1 · W-0 · `T-9` · 자세한 것은 W-99와 T-8을 본다(W-100)."
    )
    assert references(body) == ["T-8", "W-3", "W-12", "W-99", "W-100"]


def test_a_reference_to_an_existing_object_is_not_flagged_even_in_a_url() -> None:
    body = "[x](https://example.com/W-3) and T-7"
    objects = {"W-3": False, "T-7": False}
    assert check_broken_refs([page("W-1", body)], objects) == []


def test_missing_and_retracted_references_are_broken() -> None:
    body = "Moved to W-9. Old task T-4. [link](/pages/W-8) Fine: W-1."
    objects = {"W-1": False, "T-4": True}
    found = check_broken_refs([page("W-1", body)], objects)
    assert [f.value for f in found] == ["T-4 (철회됨), W-8 (없음), W-9 (없음)"]


def test_a_status_page_is_stale_past_fourteen_days_and_only_a_status_page() -> None:
    edge = NOW - STALE_STATUS_AFTER
    fresh = page("W-1", kind="status", updated_at=edge)
    stale = page("W-2", kind="status", updated_at=edge - timedelta(seconds=1))
    old_note = page("W-3", kind="note", updated_at=NOW - timedelta(days=90))
    assert flagged(check_stale_status([fresh, stale, old_note], NOW)) == ["W-2"]


def test_more_rewrites_than_the_limit_in_the_window_are_flagged() -> None:
    at_limit = page("W-1", recent_revisions=REWRITE_LIMIT)
    over = page("W-2", recent_revisions=REWRITE_LIMIT + 1)
    assert flagged(check_rewrites([at_limit, over])) == ["W-2"]


def _paragraph(length: int) -> str:
    """Exactly `length` characters once whitespace is collapsed (no space at either end)."""
    return ("반복되는 문단 " * length)[: length - 1] + "끝"


def test_a_paragraph_of_the_minimum_length_in_two_pages_is_a_duplicate() -> None:
    shared = _paragraph(DUPLICATE_MIN_LENGTH)
    spaced = "  " + shared.replace(" ", "\n", 3) + "  "  # whitespace differs, words do not
    pages = [page("W-1", f"intro\n\n{shared}\n\nend"), page("W-2", spaced), page("W-3", "other")]
    found = check_duplicates(pages)
    assert flagged(found) == ["W-1", "W-2"]
    assert found[0].value.startswith("W-2에도 있음")


def test_a_shorter_paragraph_or_one_repeated_inside_a_page_is_not_a_duplicate() -> None:
    short = _paragraph(DUPLICATE_MIN_LENGTH - 1)
    long = _paragraph(DUPLICATE_MIN_LENGTH)
    pages = [page("W-1", short), page("W-2", short), page("W-3", f"{long}\n\n{long}")]
    assert check_duplicates(pages) == []


def test_a_page_without_kind_or_summary_is_unclassified() -> None:
    pages = [
        page("W-1"),
        page("W-2", kind=None),
        page("W-3", summary="  "),
        page("W-4", kind=None, summary=None),
    ]
    found = check_unclassified(pages)
    assert [(f.page_id, f.value) for f in found] == [
        ("W-2", "kind 없음"),
        ("W-3", "summary 없음"),
        ("W-4", "kind 없음 · summary 없음"),
    ]


def test_run_checks_returns_every_check_in_order_with_findings_in_page_order() -> None:
    pages = [page("W-10", kind=None), page("W-2", kind=None)]
    results = run_checks(LintInput(pages, {}, NOW))
    assert [r.key for r in results] == [
        "size", "cut", "broken_ref", "orphan", "stale_status", "rewrites", "duplicate",
        "unclassified", "sensitive_ref",
    ]  # fmt: skip
    by_key = {r.key: r for r in results}
    assert flagged(by_key["unclassified"].findings) == ["W-2", "W-10"]
    assert all(not r.findings for r in results if r.key != "unclassified")


def test_a_long_list_of_ids_in_one_finding_ends_with_how_many_more() -> None:
    body = " ".join(f"W-{n}" for n in range(101, 101 + MAX_LISTED + 3))
    found = check_broken_refs([page("W-1", body)], {})
    assert found[0].value.endswith("W-105 (없음) … 외 3")
    shared = _paragraph(DUPLICATE_MIN_LENGTH)
    holders = [page(f"W-{n}", shared) for n in range(1, MAX_LISTED + 4)]
    first = check_duplicates(holders)[0]
    assert first.value.startswith("W-2, W-3, W-4, W-5, W-6 … 외 2에도 있음")


def test_a_missing_reference_inside_code_is_not_broken() -> None:
    body = "`W-404` and\n\n```\nT-404\n```\n\n~~~\nW-405\n~~~\n"
    assert check_broken_refs([page("W-1", body)], {"W-1": False}) == []


# -- orphans (#67) ---------------------------------------------------------------------------------


def test_a_page_under_a_retracted_parent_is_an_orphan_and_one_under_a_live_parent_is_not() -> None:
    pages = [page("W-2", parent="W-1"), page("W-4", parent="W-3"), page("W-5")]
    objects = {"W-1": True, "W-2": False, "W-3": False, "W-4": False, "W-5": False}
    found = check_orphans(pages, objects)
    assert [(f.page_id, f.value) for f in found] == [("W-2", "W-1 (철회됨)")]


def test_a_page_whose_parent_names_no_page_is_an_orphan() -> None:
    found = check_orphans([page("W-2", parent="W-9")], {"W-2": False})
    assert [(f.page_id, f.value) for f in found] == [("W-2", "W-9 (없음)")]


# -- what counts as a reference (#67) --------------------------------------------------------------


def test_a_reference_inside_an_absolute_url_does_not_count() -> None:
    body = "Ticket https://jira.example.com/browse/T-12 and <https://wiki.example.com/W-4> · W-5"
    assert references(body) == ["W-5"]


def test_a_link_counts_by_its_site_path_target_only() -> None:
    assert references("[W-11](/pages/W-12)") == ["W-12"]
    assert references("[설계 문서](/pages/W-12)") == ["W-12"]
    assert references("[T-12](https://jira.example.com/browse/T-12)") == []
    assert references("![W-3 그림](/files/x.png) 그리고 W-4") == ["W-4"]


def test_a_letter_right_after_the_number_ends_no_reference() -> None:
    assert references("T-3rd · W-12_draft · W-7b") == []
    assert references("T-3, W-12와 W-7.") == ["T-3", "W-7", "W-12"]


HOME = "https://atrium.example.com"


def test_an_absolute_url_on_atriums_own_origin_counts_like_a_site_path() -> None:
    assert site_origin("HTTPS://Atrium.Example.com:443/pages") == HOME
    bare = "본문 https://atrium.example.com/pages/W-30 참고"
    linked = "[설계](https://atrium.example.com/pages/W-31) · [W-9](https://jira.example.com/W-32)"
    other = "https://atrium.example.com.other.example/pages/W-33 · http://atrium.example.com/W-34"
    assert references(bare, HOME) == ["W-30"]
    assert references(linked, HOME) == ["W-31"]
    assert references(other, HOME) == []
    assert references(bare) == []  # an install without base_url: every absolute URL is foreign


def test_a_url_ends_before_trailing_punctuation_a_comma_or_a_non_ascii_letter() -> None:
    assert references("https://x.example.com/T-1)와W-2") == ["W-2"]
    assert references("see https://x.example.com/a,W-5") == ["W-5"]
    assert references("(https://x.example.com/T-9). W-6") == ["W-6"]


def test_broken_refs_read_atriums_own_urls_with_home() -> None:
    body = "https://atrium.example.com/pages/W-8"
    assert check_broken_refs([page("W-1", body)], {"W-1": False}) == []
    found = check_broken_refs([page("W-1", body)], {"W-1": False}, HOME)
    assert [f.value for f in found] == ["W-8 (없음)"]
