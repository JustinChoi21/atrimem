"""The `atrium lint` report (`atrium/cli/lint.py` · #55) stays inside the report page's own size
rule however many pages it flags — synthetic pages only."""

from datetime import UTC, datetime, timedelta

from atrium.cli.lint import MAX_VALUE_LENGTH, REPORT_MAX_LENGTH, render
from atrium.core.domain.lint import DUPLICATE_MIN_LENGTH, LintInput, LintPage, run_checks

NOW = datetime(2026, 11, 23, 5, 0, tzinfo=UTC)
PAGES = 400
HIDDEN = "W-8000"  # a sensitive page under a marked one — every problem page names it


def _problem_page(n: int) -> LintPage:
    """A page that every check flags: long, stale status, rewritten, shared text, broken refs, a
    sensitive page named (`HIDDEN`)."""
    shared = ("같은 절차를 여러 페이지에 그대로 옮겨 적은 문단 " * 20)[:DUPLICATE_MIN_LENGTH] + "끝"
    refs = " ".join(f"W-{9000 + k}와 T-{9000 + k}" for k in range(20)) + f" — 페이지 {n}"
    refs += f" · {HIDDEN}"
    filler = (f"페이지 {n}의 본문 " * 2000)[:12000]  # differs per page: not a duplicate
    body = f"{shared}\n\n{refs}\n\n{filler}"
    title = f"합성 문제 페이지 {n} | " + "아주 긴 제목 " * 30
    stale = NOW - timedelta(days=30)
    return LintPage(f"W-{n}", title, body, "status", None, stale, 25, parent="W-99999")


def _given(pages: list[LintPage]) -> LintInput:
    return LintInput(pages, {}, NOW, sensitive=frozenset({HIDDEN}))


def test_hundreds_of_flagged_pages_still_fit_the_report_size_and_keep_every_count() -> None:
    results = run_checks(_given([_problem_page(n) for n in range(1, PAGES + 1)]))
    assert all(len(r.findings) == PAGES for r in results)
    report = render(results, PAGES, NOW)
    assert len(report) <= REPORT_MAX_LENGTH
    summary = report.splitlines()[0]
    assert summary.startswith("**요약:**") and summary.count(f" {PAGES}") == len(results)
    assert report.count("## ") == len(results)
    rows = [line for line in report.splitlines() if line.startswith("| W-")]
    values = [line.removesuffix(" |").split(" | ")[-1].replace("\\|", "|") for line in rows]
    assert rows and all(len(value) <= MAX_VALUE_LENGTH for value in values)
    hidden = [line for line in report.splitlines() if line.startswith("| … | 외 ")]
    assert len(hidden) == len(results)


def test_a_small_report_keeps_all_its_rows() -> None:
    results = run_checks(_given([_problem_page(1), _problem_page(2)]))
    report = render(results, 2, NOW)
    assert "| … | 외 " not in report
    rows = [line for line in report.splitlines() if line.startswith("| W-")]
    assert len(rows) == 2 * len(results)  # every check flags both pages
