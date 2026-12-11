"""`atrium lint`'s "큰 응답" section (#98) — per tool calls · median · largest, the ten largest
answers, the count in the summary line; absent when nothing was recorded in the last 7 days.
The other sections and the summary line stay as they were. Synthetic rows only.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_atrium_lint_cli import new_page
from test_lint_report import PAGES, _problem_page

import atrium.cli.main as cli
from atrium.app.wiring import Assembled, assemble
from atrium.cli.lint import REPORT_MAX_LENGTH, SIZES_HEADING, render
from atrium.core.config.loader import parse_config
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.metrics import McpResponseSize
from atrium.core.domain.lint import LintInput, run_checks
from atrium.core.domain.response_sizes import TOP, WINDOW, stamp, summarize
from atrium.core.store.response_sizes import record_size

NOW = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)
MINIMAL = {"company": {"name": "Example Co"}, "server": {"base_url": "http://localhost:8000"}}


def row(
    size: int,
    tool: str = "get",
    ago: timedelta = timedelta(hours=1),
    target: str | None = "W-1",
    client: str = "Sample client",
) -> McpResponseSize:
    return McpResponseSize(stamp(NOW - ago), tool, target, client, size, False, True)


# -- the summary --------------------------------------------------------------------------------


def test_no_rows_or_only_old_rows_mean_no_summary() -> None:
    assert summarize([], NOW) is None
    assert summarize([row(500, ago=WINDOW + timedelta(seconds=1))], NOW) is None


def test_rows_older_than_seven_days_are_left_out() -> None:
    summary = summarize([row(9000, ago=timedelta(days=8)), row(100), row(300)], NOW)
    assert summary is not None and summary.total == 2
    (tool,) = summary.tools
    assert (tool.calls, tool.largest) == (2, 300)
    assert [r.size for r in summary.top] == [300, 100]
    edge = summarize([row(1, ago=WINDOW)], NOW)  # exactly seven days ago still counts
    assert edge is not None and edge.total == 1


def test_median_per_tool_with_odd_and_even_counts() -> None:
    rows = [row(s, "get") for s in (10, 1000, 30)] + [row(s, "search") for s in (10, 20, 31, 40)]
    summary = summarize(rows, NOW)
    assert summary is not None
    stats = {t.tool: (t.calls, t.median, t.largest) for t in summary.tools}
    assert stats == {"get": (3, 30, 1000), "search": (4, 25.5, 40)}
    assert [t.tool for t in summary.tools] == ["get", "search"]  # largest answer first


def test_the_top_ten_are_largest_first_and_a_tie_goes_to_the_later_call() -> None:
    rows = [row(100 * n, target=f"W-{n}", ago=timedelta(hours=n)) for n in range(1, 13)]
    rows += [row(1200, target="W-99", ago=timedelta(minutes=5))]  # ties W-12, but later
    summary = summarize(rows, NOW)
    assert summary is not None and len(summary.top) == TOP
    assert [r.target for r in summary.top] == [
        "W-99",
        "W-12",
        "W-11",
        "W-10",
        "W-9",
        "W-8",
        "W-7",
        "W-6",
        "W-5",
        "W-4",
    ]


def test_a_tie_within_one_second_goes_to_the_row_written_later() -> None:
    same = timedelta(minutes=1)
    rows = [row(500, target="W-1", ago=same), row(500, target="W-2", ago=same), row(400)]
    summary = summarize(rows, NOW)
    assert summary is not None
    assert [r.target for r in summary.top] == ["W-2", "W-1", "W-1"]


def test_calls_without_an_answer_count_but_have_no_size() -> None:
    failed = McpResponseSize(stamp(NOW - timedelta(hours=1)), "list", None, "c", None, False, False)
    rows = [row(300, "get"), failed, row(100, "get"), failed]
    summary = summarize(rows, NOW)
    assert summary is not None and summary.total == 4
    stats = [(t.tool, t.calls, t.median, t.largest) for t in summary.tools]
    assert stats == [("get", 2, 200, 300), ("list", 2, None, None)]
    assert [r.size for r in summary.top] == [300, 100]
    results = run_checks(LintInput([], {}, NOW))
    assert "| list | 2 | — | — |" in render(results, 0, NOW, sizes=summary)


# -- the report -----------------------------------------------------------------------------------


def test_without_rows_the_report_is_exactly_as_before() -> None:
    results = run_checks(LintInput([_problem_page(1)], {}, NOW))
    assert render(results, 1, NOW, sizes=None) == render(results, 1, NOW)
    assert SIZES_HEADING not in render(results, 1, NOW)


def test_the_section_comes_last_and_the_summary_line_counts_the_rows() -> None:
    results = run_checks(LintInput([_problem_page(1)], {}, NOW))
    rows = [row(2048, "get", target="W-7"), row(512, "search", target=None), row(1024, "get")]
    sizes = summarize(rows, NOW)
    report = render(results, 1, NOW, sizes=sizes)
    before = render(results, 1, NOW)
    summary_line = report.splitlines()[0]
    assert summary_line == before.splitlines()[0] + f" · {SIZES_HEADING} 기록 3"
    head, _, section = report.partition(f"## {SIZES_HEADING} (3)")
    assert head.rstrip() == before.rstrip().replace(before.splitlines()[0], summary_line)
    assert "| get | 2 | 1,536 | 2,048 |" in section
    assert "| search | 1 | 512 | 512 |" in section
    top = [
        line for line in section.splitlines() if line.startswith("| get | `W-") or "| — |" in line
    ]
    assert top == [
        f"| get | `W-7` | Sample client | 2,048 | {rows[0].at} |",
        f"| get | `W-1` | Sample client | 1,024 | {rows[2].at} |",
        f"| search | — | Sample client | 512 | {rows[1].at} |",
    ]


def test_a_crowded_report_with_the_section_still_fits_the_report_size() -> None:
    results = run_checks(LintInput([_problem_page(n) for n in range(1, PAGES + 1)], {}, NOW))
    tools = [f"tool_{n:02d}_with_a_rather_long_name" for n in range(20)]
    rows = [row(10_000 + n, tool, client="클라이언트 " * 20) for n, tool in enumerate(tools)]
    sizes = summarize(rows, NOW)
    report = render(results, PAGES, NOW, sizes=sizes)
    assert len(report) <= REPORT_MAX_LENGTH
    assert f"## {SIZES_HEADING} (20)" in report
    assert report.count("| tool_") == len(tools) + TOP


# -- the setting --------------------------------------------------------------------------------


def test_the_setting_is_off_unless_switched_on() -> None:
    assert parse_config(MINIMAL).metrics.mcp_response_sizes is False
    on = parse_config({**MINIMAL, "metrics": {"mcp_response_sizes": True}})
    assert on.metrics.mcp_response_sizes is True


# -- `atrium lint` on a data folder -------------------------------------------------------------


@pytest.fixture
def data(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    assert cli.main(["--data", str(folder), "init"]) == 0
    return folder


@pytest.fixture
def opened(data: Path) -> Iterator[Assembled]:
    assembled = assemble(DataFolder(data))
    try:
        yield assembled
    finally:
        assembled.service.conn.close()


@pytest.mark.integration
def test_lint_reports_recent_sizes_and_leaves_old_ones_out(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    now = datetime.now(UTC)
    fresh = McpResponseSize(
        stamp(now - timedelta(hours=2)), "get", "W-3", "합성 토큰", 4321, True, True
    )
    old = McpResponseSize(
        stamp(now - timedelta(days=9)), "search", None, "합성 토큰", 99999, False, True
    )
    record_size(opened.service.conn, fresh)
    record_size(opened.service.conn, old)
    capsys.readouterr()
    assert cli.main(["--data", str(data), "lint"]) == cli.EXIT_OK
    report = capsys.readouterr().out
    assert report.splitlines()[0].endswith(f" · {SIZES_HEADING} 기록 1")
    assert f"| get | `W-3` | 합성 토큰 | 4,321 | {fresh.at} |" in report
    assert "99,999" not in report


@pytest.mark.integration
def test_lint_without_rows_has_no_section(data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert cli.main(["--data", str(data), "lint"]) == cli.EXIT_OK
    assert SIZES_HEADING not in capsys.readouterr().out


@pytest.mark.integration
def test_the_written_report_page_carries_the_section(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    target = new_page(opened, "Weekly report goes here.", kind="log")
    now = datetime.now(UTC)
    size = McpResponseSize(stamp(now - timedelta(hours=1)), "get", target, "합성", 777, False, True)
    record_size(opened.service.conn, size)
    capsys.readouterr()
    assert cli.main(["--data", str(data), "lint", "--write", target]) == cli.EXIT_OK
    assert capsys.readouterr().out.splitlines()[0].endswith(f" · {SIZES_HEADING} 기록 1")
    body = opened.service.conn.execute("SELECT body FROM pages WHERE id = ?", (target,)).fetchone()
    assert f"## {SIZES_HEADING} (1)" in body[0] and f"| get | `{target}` | 합성 | 777 |" in body[0]


@pytest.mark.integration
def test_the_written_report_neither_mentions_nor_breaks_the_measured_ids(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    target = new_page(opened, "Weekly report goes here.", kind="log")
    measured = new_page(opened, "A page an AI read.")
    at = stamp(datetime.now(UTC) - timedelta(hours=1))
    record_size(opened.service.conn, McpResponseSize(at, "get", measured, "합성", 900, False, True))
    record_size(opened.service.conn, McpResponseSize(at, "get", "W-999", "합성", 120, False, False))
    assert cli.main(["--data", str(data), "lint", "--write", target]) == cli.EXIT_OK
    capsys.readouterr()
    mentions = opened.service.conn.execute(
        "SELECT to_id FROM links WHERE from_id = ? AND rel = 'mentions' AND removed_seq IS NULL",
        (target,),
    ).fetchall()
    assert mentions == []
    assert cli.main(["--data", str(data), "lint"]) == cli.EXIT_OK  # the report page is checked too
    assert "깨진 참조 0" in capsys.readouterr().out.splitlines()[0]
