"""The map check of `atrium lint` (#95) on synthetic pages: the map page's broken references, its
age, the map missing or retracted — and no map section at all when `[lint] map_page` is unset."""

from datetime import UTC, datetime, timedelta

import pytest

from atrium.cli.lint import LintCommandError, render, report_page
from atrium.core.config.loader import ConfigError, parse_config
from atrium.core.domain.lint import (
    CHECK_KEYS,
    MAP,
    MAP_STALE_AFTER,
    MAP_STALE_DAYS,
    LintInput,
    LintPage,
    check_map,
    run_checks,
)
from atrium.core.domain.references import site_origin

NOW = datetime(2026, 11, 23, 5, 0, tzinfo=UTC)
MAP_ID = "W-1"
MINIMAL = {"company": {"name": "Example Co"}, "server": {"base_url": "http://localhost:8000"}}


def page(
    page_id: str, body: str = "", updated_at: datetime = NOW, title: str | None = None
) -> LintPage:
    return LintPage(page_id, title or f"Sample {page_id}", body, "note", "Sample", updated_at, 1)


def objects(**states: bool) -> dict[str, bool]:
    """`W_2=False` → {"W-2": False}: every object id → retracted."""
    return {key.replace("_", "-"): retracted for key, retracted in states.items()}


def map_rows(given: LintInput) -> list[tuple[str, str]]:
    by_key = {r.key: r.findings for r in run_checks(given)}
    return [(f.page_id, f.value) for f in by_key[MAP]]


def test_a_healthy_map_has_no_findings() -> None:
    pages = [page(MAP_ID, "Start here: W-2 · T-3 · [guide](/pages/W-2)"), page("W-2")]
    known = objects(W_1=False, W_2=False, T_3=False)
    assert map_rows(LintInput(pages, known, NOW, map_page=MAP_ID)) == []


def test_each_missing_or_retracted_reference_is_its_own_row() -> None:
    body = "Areas: W-2 · W-404 · T-5 · T-6 · `W-500` in code · https://other.example/W-600"
    pages = [page(MAP_ID, body), page("W-2")]
    known = objects(W_1=False, W_2=False, T_5=True, T_6=False)
    assert map_rows(LintInput(pages, known, NOW, map_page=MAP_ID)) == [
        (MAP_ID, "T-5 (철회됨)"),
        (MAP_ID, "W-404 (없음)"),
    ]


def test_references_follow_the_broken_reference_rule_including_own_urls() -> None:
    home = "https://atrium.example.com"
    body = f"[areas]({home}/pages/W-7) · [elsewhere](https://jira.example.com/browse/W-8)"
    given = LintInput([page(MAP_ID, body)], objects(W_1=False), NOW, site_origin(home), MAP_ID)
    assert map_rows(given) == [(MAP_ID, "W-7 (없음)")]


def test_a_map_older_than_the_limit_is_stale_and_not_at_it() -> None:
    at_limit = NOW - MAP_STALE_AFTER
    assert check_map(MAP_ID, [page(MAP_ID, updated_at=at_limit)], objects(W_1=False), NOW) == []
    old = NOW - timedelta(days=MAP_STALE_DAYS + 1)
    found = check_map(MAP_ID, [page(MAP_ID, updated_at=old)], objects(W_1=False), NOW)
    assert [(f.page_id, f.value) for f in found] == [(MAP_ID, "마지막 갱신 2026-11-08 (15일 전)")]


def test_broken_references_come_before_the_staleness_row() -> None:
    old = NOW - timedelta(days=30)
    found = check_map(MAP_ID, [page(MAP_ID, "W-9", old)], objects(W_1=False), NOW)
    assert [f.value for f in found] == ["W-9 (없음)", "마지막 갱신 2026-10-24 (30일 전)"]


def test_a_missing_or_retracted_map_is_a_finding_not_a_failure() -> None:
    missing = LintInput([page("W-2")], objects(W_2=False), NOW, map_page="W-404")
    assert map_rows(missing) == [("W-404", "지도 페이지 없음")]
    retracted = LintInput([page("W-2")], objects(W_2=False, W_404=True), NOW, map_page="W-404")
    assert map_rows(retracted) == [("W-404", "지도 페이지 철회됨")]


def test_without_a_map_page_there_is_no_map_section() -> None:
    given = LintInput([page(MAP_ID, "W-404")], objects(W_1=False), NOW)
    results = run_checks(given)
    assert [r.key for r in results] == list(CHECK_KEYS)
    report = render(results, 1, NOW)
    assert "지도" not in report


def test_the_map_section_comes_last_and_its_count_joins_the_summary() -> None:
    old = NOW - timedelta(days=15)
    pages = [page(MAP_ID, "W-404 · T-5", old, title="Map | start here")]
    results = run_checks(LintInput(pages, objects(W_1=False, T_5=True), NOW, map_page=MAP_ID))
    assert [r.key for r in results] == [*CHECK_KEYS, MAP]
    report = render(results, 1, NOW)
    summary = report.splitlines()[0]
    assert summary.endswith(" · 종류·요약 없음 0 · 민감 참조 0 · 지도 3")
    section = report[report.index("## 지도 (3)") :]
    assert f"| {MAP_ID} | Map \\| start here | T-5 (철회됨) |" in section
    assert f"| {MAP_ID} | Map \\| start here | W-404 (없음) |" in section
    assert f"| {MAP_ID} | Map \\| start here | 마지막 갱신 2026-11-08 (15일 전) |" in section
    assert f"{MAP_STALE_DAYS}일 넘게" in section


def test_the_report_cannot_be_written_onto_the_map_page() -> None:
    assert report_page("W-2", MAP_ID) == "W-2"
    with pytest.raises(LintCommandError, match="is the map page"):
        report_page(MAP_ID, MAP_ID)


def test_the_map_page_setting_is_optional_and_must_be_a_page_id() -> None:
    assert parse_config(MINIMAL).lint.map_page is None
    configured = parse_config({**MINIMAL, "lint": {"map_page": "W-12"}})
    assert configured.lint.map_page == "W-12"
    for wrong in ("T-12", "W-012", "12", ""):
        with pytest.raises(ConfigError) as caught:
            parse_config({**MINIMAL, "lint": {"map_page": wrong}})
        assert caught.value.problems == [f"lint.map_page: has the wrong form: {wrong!r}"]
    with pytest.raises(ConfigError) as caught:
        parse_config({**MINIMAL, "lint": {"page": "W-12"}})
    assert caught.value.problems == ["lint.page: is not a known setting"]
