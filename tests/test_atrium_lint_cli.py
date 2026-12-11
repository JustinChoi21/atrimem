"""`atrium lint` on a synthetic data folder (#55) — reads only, unless `--write W-<n>` saves the
report as one revision by the acting admin over `cli`. Every page here is made up."""

import hashlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

import atrium.cli.lint as lint
import atrium.cli.main as cli
from atrium.app.wiring import Assembled, assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.domain.lint import REWRITE_LIMIT, STALE_STATUS_AFTER, LintInput, run_checks
from atrium.core.registry import load_registry
from atrium.core.service import Service
from atrium.core.store.connection import open_db

pytestmark = pytest.mark.integration
ADMIN = "P-1"
LONG_STATUS = "현황 " * 1600  # 4,800 characters: over the status limit, under the get cut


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


def apply(assembled: Assembled, action: str, target: str | None = None, **args: JsonValue) -> str:
    command = Command(uuid4().hex, action, ADMIN, Via.WEB, target=target, args=args)
    return assembled.service.apply(command).target


def new_page(assembled: Assembled, body: str, kind: str | None = "note") -> str:
    fields: dict[str, JsonValue] = {"title": "Sample page", "body": body, "summary": "Sample"}
    if kind is not None:
        fields["kind"] = kind
    command = Command(uuid4().hex, "page.create", ADMIN, Via.WEB, args=fields)
    return assembled.service.apply(command).target


def scalar(assembled: Assembled, sql: str, *params: object) -> object:
    return assembled.service.conn.execute(sql, params).fetchone()[0]


def count(assembled: Assembled, sql: str, *params: object) -> int:
    value = scalar(assembled, sql, *params)
    assert isinstance(value, int)
    return value


def digest(folder: Path) -> str:
    files = sorted(folder.glob("atrium.sqlite*"))
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()


def run(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), "lint", *args])


def test_lint_prints_the_report_and_writes_nothing(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    status = new_page(opened, LONG_STATUS, kind="status")
    new_page(opened, f"See {status} and W-404.", kind=None)
    commits = scalar(opened, "SELECT count(*) FROM commits")
    before = digest(data)
    capsys.readouterr()
    assert run(data) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("**요약:** 크기 초과 1 · get 잘림 0 · 깨진 참조 1 ·")
    assert f"| {status} | Sample page | 4,800자 > 3,000 (status) |" in out
    assert "W-404 (없음)" in out and "kind 없음" in out
    assert scalar(opened, "SELECT count(*) FROM commits") == commits
    assert digest(data) == before


def test_a_clean_folder_still_gets_a_report(data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert run(data) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.count("없음.") == len(run_checks(LintInput([], {}, datetime.now(UTC))))


def test_retracted_pages_are_skipped_and_references_to_them_are_broken(opened: Assembled) -> None:
    gone = new_page(opened, "", kind=None)
    apply(opened, "page.retract", target=gone, reason="Duplicate")
    pointer = new_page(opened, f"Moved from {gone}.")
    report = lint.build_report(opened.service.conn, opened.service.registry, datetime.now(UTC))
    by_key = {r.key: r.findings for r in report.results}
    assert report.checked == 1
    assert [(f.page_id, f.value) for f in by_key["broken_ref"]] == [(pointer, f"{gone} (철회됨)")]
    assert by_key["unclassified"] == []


def test_revision_counts_and_staleness_come_from_the_database(opened: Assembled) -> None:
    busy = new_page(opened, "v0")
    for n in range(1, REWRITE_LIMIT + 1):
        apply(opened, "page.revise", target=busy, body=f"v{n}")
    calm = new_page(opened, "only once", kind="status")
    conn, registry, now = opened.service.conn, opened.service.registry, datetime.now(UTC)
    today = {r.key: r.findings for r in lint.build_report(conn, registry, now).results}
    assert [f.page_id for f in today["rewrites"]] == [busy]  # r1 + 10 revisions = 11
    later = now + STALE_STATUS_AFTER + timedelta(minutes=1)
    weeks_on = {r.key: r.findings for r in lint.build_report(conn, registry, later).results}
    assert [f.page_id for f in weeks_on["stale_status"]] == [calm]
    assert weeks_on["rewrites"] == []


def test_write_saves_one_revision_over_cli_as_the_admin(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assembled = assemble(DataFolder(data))
    try:
        target = new_page(assembled, "Weekly report goes here.", kind="log")
        new_page(assembled, "Points at W-999.")
        revisions = count(
            assembled, "SELECT count(*) FROM page_revisions WHERE page_id = ?", target
        )
    finally:
        assembled.service.conn.close()
    capsys.readouterr()
    assert run(data, "--write", target) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert f"report saved to {target} as {target}.r2" in out
    assembled = assemble(DataFolder(data))
    try:
        assert count(
            assembled, "SELECT count(*) FROM page_revisions WHERE page_id = ?", target
        ) == revisions + 1  # fmt: skip
        actor, via = assembled.service.conn.execute(
            "SELECT actor, via FROM commits ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        assert (actor, via) == (ADMIN, "cli")
        body = str(scalar(assembled, "SELECT body FROM pages WHERE id = ?", target))
        assert body.startswith("**요약:**") and "W-999 (없음)" in body
    finally:
        assembled.service.conn.close()
    assert run(data, "--write", target) == cli.EXIT_OK  # the report page is not checked itself
    assert "깨진 참조 1 ·" in capsys.readouterr().out


def test_write_to_a_missing_retracted_or_malformed_page_is_refused(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    gone = new_page(opened, "Old report.")
    apply(opened, "page.retract", target=gone, reason="Replaced")
    commits = scalar(opened, "SELECT count(*) FROM commits")
    capsys.readouterr()
    assert run(data, "--write", "W-999") == cli.EXIT_FAILED
    assert "W-999 is not a page" in capsys.readouterr().err
    assert run(data, "--write", gone) == cli.EXIT_FAILED
    assert "is retracted" in capsys.readouterr().err
    assert run(data, "--write", "T-1") == cli.EXIT_FAILED
    assert "page id like W-12" in capsys.readouterr().err
    assert scalar(opened, "SELECT count(*) FROM commits") == commits


def test_lint_refuses_a_folder_without_a_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(tmp_path / "empty") == cli.EXIT_FAILED
    assert "run `atrium init` first" in capsys.readouterr().err


def set_map_page(data: Path, page_id: str) -> None:
    """Switch the map check on (#95) by naming `page_id` in the folder's config."""
    config = DataFolder(data).config_file
    text = config.read_text(encoding="utf-8")
    assert '# map_page = "W-1"' in text
    config.write_text(text.replace('# map_page = "W-1"', f'map_page = "{page_id}"'), "utf-8")


def test_the_map_section_appears_only_when_a_map_page_is_set(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = new_page(opened, "An area index.")
    gone = new_page(opened, "Old area.")
    apply(opened, "page.retract", target=gone, reason="Merged")
    atlas = new_page(opened, f"Start here: {area} · {gone} · W-404.")
    capsys.readouterr()
    assert run(data) == cli.EXIT_OK
    assert "지도" not in capsys.readouterr().out
    set_map_page(data, atlas)
    assert run(data) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.splitlines()[0].endswith(" · 지도 2")
    section = out[out.index("## 지도 (2)") :]
    assert f"| {atlas} | Sample page | {gone} (철회됨) |" in section
    assert f"| {atlas} | Sample page | W-404 (없음) |" in section


def test_a_retracted_map_page_is_reported_and_write_refuses_the_map_page(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    atlas = new_page(opened, "Start here.")
    report = new_page(opened, "Weekly report goes here.", kind="log")
    apply(opened, "page.retract", target=atlas, reason="Replaced")
    set_map_page(data, atlas)
    capsys.readouterr()
    assert run(data, "--write", atlas) == cli.EXIT_FAILED
    assert "is the map page" in capsys.readouterr().err
    assert run(data, "--write", report) == cli.EXIT_OK
    assert capsys.readouterr().out.splitlines()[0].endswith(" · 지도 1")
    body = str(scalar(opened, "SELECT body FROM pages WHERE id = ?", report))
    assert f"| {atlas} | — | 지도 페이지 철회됨 |" in body


SPEAKER_SETTING = """
[lint.speaker]
since = 2026-11-20
title_prefixes = ["[Decisions]"]
markers = ["Owner(", "Proposal:"]
"""
# Each revision of the synthetic decision log, and when it was saved (the folder's company time
# zone is America/Chicago, so 11-20 03:00 UTC is still 11-19 there — before `since`).
LOG_REVISIONS = (
    (datetime(2026, 11, 19, 12, 0, tzinfo=UTC), "- Picked the blue theme\n"),
    (datetime(2026, 11, 20, 3, 0, tzinfo=UTC), "- Dropped the beta flag\n"),
    (datetime(2026, 11, 21, 12, 0, tzinfo=UTC), '- Owner(2026-11-21): "go"\n- Moved launch\n'),
)


def write_decision_log(data: Path) -> str:
    """A `[Decisions]` log page appended to over three days — plus an unmarked log page that the
    title filter leaves out. Returns the decision log's id."""
    moment = [LOG_REVISIONS[0][0]]
    folder = DataFolder(data)
    conn = open_db(folder.db)
    service = Service(conn, load_registry(), ("page",), clock=lambda: moment[0])

    def write(action: str, target: str | None = None, **args: JsonValue) -> str:
        return service.apply(
            Command(uuid4().hex, action, ADMIN, Via.WEB, target=target, args=args)
        ).target

    try:
        body = LOG_REVISIONS[0][1]
        log = write("page.create", title="[Decisions] Sample", body=body, kind="log")
        for at, added in LOG_REVISIONS[1:]:
            moment[0], body = at, body + added
            write("page.revise", log, body=body)
        write("page.create", title="Other log", body="- Unmarked, not a decision log\n", kind="log")
    finally:
        conn.close()
    return log


def test_the_speaker_section_reports_only_unmarked_lines_added_since_the_day(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log = write_decision_log(data)
    capsys.readouterr()
    assert run(data) == cli.EXIT_OK
    assert "말한 이 표시" not in capsys.readouterr().out  # off until configured
    config = DataFolder(data).config_file
    config.write_text(config.read_text(encoding="utf-8") + SPEAKER_SETTING, "utf-8")
    before = digest(data)
    assert run(data) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.splitlines()[0].endswith(" · 말한 이 표시 없음 1")
    section = out[out.index("## 말한 이 표시 없음 (1)") :]
    assert "페이지 1개 · 2026-11-20부터" in section
    assert f'| {log} | [Decisions] Sample | 1줄 · 첫 줄 "Moved launch…" |' in section
    assert "blue theme" not in out and "beta flag" not in out
    assert digest(data) == before
