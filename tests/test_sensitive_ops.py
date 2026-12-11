"""The ops tools and sensitive items (ADR-021 · REQ-018 · #125) on a synthetic data folder: an area
index and a lint report that every connection may read hold no sensitive title or text, the lint
check `sensitive_ref` finds a page naming a sensitive one, and `atrium eval recall --sensitive`
searches as a connection whose sensitive read is on or off. Every page here is made up."""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

import atrium.cli.main as cli
from atrium.app.wiring import Assembled, assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.domain.lint import (
    DUPLICATE_MIN_LENGTH,
    HIDDEN_TITLE,
    SENSITIVE_REF,
    LintInput,
    LintPage,
    SpeakerInput,
    SpeakerRule,
    hide_sensitive,
    run_checks,
)

pytestmark = pytest.mark.integration
ADMIN = "P-1"
SECRET = "Marrowfin"  # in every sensitive title and body — never in what every connection reads
SHARED = (f"{SECRET} clinic visit notes copied word for word between two pages. " * 6)[
    : DUPLICATE_MIN_LENGTH + 20
]
NOW = datetime(2026, 11, 23, 5, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Area:
    areas: str  # a top page with a sensitive area and a normal one under it
    family: str  # marked: the sensitive root
    health: str  # under it: sensitive by inheritance
    clinic: str  # one level deeper
    work: str
    plans: str
    index: str  # the index of `areas` — not sensitive
    family_index: str  # the index of `family` — sensitive, under it
    home: str  # a normal page naming the root and a sensitive child
    report: str  # a lint report page — not sensitive
    private_report: str  # a lint report page under the marked root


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


def new_page(
    assembled: Assembled,
    title: str,
    parent: str | None = None,
    body: str = "",
    kind: str | None = "note",
) -> str:
    fields: dict[str, JsonValue] = {"title": title, "body": body, "summary": f"About {title}"}
    if kind is not None:
        fields["kind"] = kind
    if parent is not None:
        fields["parent"] = parent
    command = Command(uuid4().hex, "page.create", ADMIN, Via.WEB, args=fields)
    return assembled.service.apply(command).target


def mark(assembled: Assembled, page_id: str) -> None:
    command = Command(
        uuid4().hex, "page.set_sensitive", ADMIN, Via.WEB, target=page_id, args={"sensitive": True}
    )
    assembled.service.apply(command)


def build(assembled: Assembled, marked: bool = True) -> Area:
    areas = new_page(assembled, "Areas")
    family = new_page(assembled, f"{SECRET} family area", areas, f"The {SECRET} household.")
    health = new_page(assembled, f"{SECRET} health records", family, SHARED, kind=None)
    clinic = new_page(assembled, f"{SECRET} clinic visits", health, SHARED)
    work = new_page(assembled, "Work area", areas, "Where the work pages live.")
    plans = new_page(assembled, "Work plans", work, "Quarterly work plans and goals.")
    index = new_page(assembled, "Areas index", areas)
    family_index = new_page(assembled, f"{SECRET} family index", family)
    home = new_page(assembled, "Home notes", body=f"See {family} first, then {health}.")
    report = new_page(assembled, "Lint report")
    private_report = new_page(assembled, f"{SECRET} lint report", family)
    if marked:
        mark(assembled, family)
    return Area(
        areas, family, health, clinic, work, plans, index, family_index, home, report,
        private_report,
    )  # fmt: skip


def configure(data: Path, *areas: tuple[str, str]) -> None:
    config = data / "config" / "atrium.toml"
    listed = ", ".join(f'{{ parent = "{p}", page = "{w}" }}' for p, w in areas)
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("\nareas = []", f"\nareas = [{listed}]"), encoding="utf-8")


def body(data: Path, page_id: str) -> str:
    assembled = assemble(DataFolder(data))
    try:
        row = assembled.service.conn.execute("SELECT body FROM pages WHERE id = ?", (page_id,))
        return str(row.fetchone()[0])
    finally:
        assembled.service.conn.close()


# -- atrium index ----------------------------------------------------------------------------------


def test_an_index_page_that_is_not_sensitive_leaves_sensitive_pages_out_of_lines_and_counts(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened)
    configure(data, (area.areas, area.index))
    assert cli.main(["--data", str(data), "index", "--write"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith(f"{area.index} (index of {area.areas}): 2 page(s), 0 without a summary")
    written = body(data, area.index)
    assert SECRET not in written and SECRET not in out
    for hidden in (area.family, area.health, area.clinic, area.family_index):
        assert f"/pages/{hidden})" not in written
    assert f"](/pages/{area.work}) · note · About Work area" in written
    assert f"](/pages/{area.plans})" in written
    assert "아래 페이지 2개의 색인" in written


def test_an_index_page_that_is_sensitive_lists_the_sensitive_pages(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened)
    configure(data, (area.areas, area.index), (area.family, area.family_index))
    assert cli.main(["--data", str(data), "index", "--write"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert f"{area.family_index} (index of {area.family}): 3 page(s)" in out
    written = body(data, area.family_index)
    assert f"[{SECRET} health records](/pages/{area.health})" in written
    assert f"[{SECRET} clinic visits](/pages/{area.clinic})" in written
    assert f"[{SECRET} family area](/pages/{area.family})" in written  # the area, in the head
    assert SECRET not in body(data, area.index)


def test_a_sensitive_area_indexed_into_a_page_that_is_not_names_its_parent_by_id_only(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened)
    configure(data, (area.family, area.report))  # the report page stands in for an outside index
    assert cli.main(["--data", str(data), "index", "--write"]) == cli.EXIT_OK
    assert f"{area.report} (index of {area.family}): 0 page(s)" in capsys.readouterr().out
    written = body(data, area.report)
    assert SECRET not in written
    assert f"[{area.family}](/pages/{area.family})" in written and "하위 페이지 없음." in written


def test_the_index_reads_as_before_while_nothing_is_marked(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened, marked=False)
    configure(data, (area.areas, area.index))
    assert cli.main(["--data", str(data), "index"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith(f"{area.index} (index of {area.areas}): 6 page(s)")
    assert f"[{SECRET} family area](/pages/{area.family})" in out


# -- atrium lint -----------------------------------------------------------------------------------


def test_a_lint_report_page_that_is_not_sensitive_shows_sensitive_pages_by_id_only(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened)
    assert cli.main(["--data", str(data), "lint", "--write", area.report]) == cli.EXIT_OK
    capsys.readouterr()
    report = body(data, area.report)
    assert SECRET not in report
    assert f"| {area.health} | {HIDDEN_TITLE} | kind 없음 |" in report  # unclassified, by id
    assert f"| {area.health} | {HIDDEN_TITLE} | {area.clinic}에도 있음 |" in report  # no excerpt
    assert f"| {area.clinic} | {HIDDEN_TITLE} | {area.health}에도 있음 |" in report


def test_the_printed_lint_report_shows_sensitive_pages_by_id_only(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened)
    capsys.readouterr()
    assert cli.main(["--data", str(data), "lint"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert SECRET not in out and f"| {area.health} | {HIDDEN_TITLE} | kind 없음 |" in out


def test_a_lint_report_page_that_is_sensitive_shows_titles_and_excerpts(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened)
    assert cli.main(["--data", str(data), "lint", "--write", area.private_report]) == cli.EXIT_OK
    capsys.readouterr()
    report = body(data, area.private_report)
    assert f"| {area.health} | {SECRET} health records | kind 없음 |" in report
    assert f'{area.clinic}에도 있음: "{SECRET} clinic' in report


def test_sensitive_ref_finds_a_normal_page_naming_a_sensitive_child_but_not_the_root(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened)
    assert cli.main(["--data", str(data), "lint", "--write", area.report]) == cli.EXIT_OK
    capsys.readouterr()
    report = body(data, area.report)
    section = report[report.index("## 민감 참조 (1)") :].split("\n## ")[0]
    assert f"| {area.home} | Home notes | {area.health} |" in section
    assert f"| {area.home} | Home notes | {area.family}" not in section  # the marked root
    assert "민감 참조 1" in report.splitlines()[0]


def test_sensitive_ref_is_empty_while_nothing_is_marked(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened, marked=False)
    assert cli.main(["--data", str(data), "lint", "--write", area.report]) == cli.EXIT_OK
    capsys.readouterr()
    report = body(data, area.report)
    assert "## 민감 참조 (0)" in report
    assert f"| {area.health} | {SECRET} health records | kind 없음 |" in report


def _lint_page(page_id: str, body: str, title: str = "Sample") -> LintPage:
    return LintPage(page_id, title, body, "note", "Sample", NOW, 1)


def test_sensitive_ref_skips_sensitive_pages_tasks_and_code() -> None:
    pages = [
        _lint_page("W-1", "Root W-2 names W-3"),  # sensitive itself: not checked
        _lint_page("W-4", "Names `W-3` in code and T-9, a marked task"),
        _lint_page("W-5", "Names W-3 and W-6 and W-2"),
    ]
    given = LintInput(
        pages,
        {},
        NOW,
        sensitive=frozenset({"W-1", "W-3", "W-6", "T-9"}),
        sensitive_roots=frozenset({"W-1"}),
    )
    found = {r.key: r for r in run_checks(given)}[SENSITIVE_REF].findings
    assert [(f.page_id, f.value) for f in found] == [("W-5", "W-3, W-6")]


def test_hiding_drops_the_title_and_the_decision_line_of_a_sensitive_page() -> None:
    log = _lint_page("W-7", f"- {SECRET} moved the launch\n", title=f"{SECRET} log")
    rule = SpeakerRule(("사용자",), title_prefixes=(f"{SECRET}",))
    given = LintInput([log], {"W-7": False}, NOW, speaker=SpeakerInput(rule, NOW.date(), {}))
    shown = hide_sensitive(run_checks(given), frozenset({"W-7"}))
    rows = [f for r in shown for f in r.findings]
    assert rows and all(f.title == HIDDEN_TITLE and SECRET not in f.value for f in rows)
    assert {r.key: r for r in shown}["speaker"].findings[0].value == "1줄"


# -- atrium eval recall ----------------------------------------------------------------------------

QUESTIONS = """
[[question]]
id = "health"
queries = ["Marrowfin health records"]
expect = ["W-3"]

[[question]]
id = "plans"
queries = ["quarterly work plans"]
expect = ["W-6"]

[[question]]
id = "either-area"
queries = ["area"]
expect = ["W-2", "W-5"]
"""


def recall(
    data: Path, questions: Path, capsys: pytest.CaptureFixture[str], *args: str
) -> dict[str, Any]:
    capsys.readouterr()
    assert cli.main(["--data", str(data), "eval", "recall", str(questions), "--json", *args]) == 0
    report: dict[str, Any] = json.loads(capsys.readouterr().out)
    return report


def test_recall_allow_equals_the_run_before_marking_and_deny_loses_only_all_sensitive_questions(
    data: Path, opened: Assembled, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    area = build(opened, marked=False)
    assert (area.health, area.plans, area.family, area.work) == ("W-3", "W-6", "W-2", "W-5")
    questions = tmp_path / "recall.toml"
    questions.write_text(QUESTIONS, encoding="utf-8")
    before = recall(data, questions, capsys, "--sensitive", "allow")
    mark(opened, area.family)
    allowed = recall(data, questions, capsys, "--sensitive", "allow")
    denied = recall(data, questions, capsys)  # deny is the default
    assert (allowed["sensitive"], denied["sensitive"]) == ("allow", "deny")
    assert allowed["questions"] == before["questions"]
    assert allowed["summary"] == before["summary"]
    hidden = {area.family, area.health, area.clinic}
    for was, now in zip(allowed["questions"], denied["questions"], strict=True):
        assert was["rank"] is not None
        if set(was["expect"]) <= hidden:
            assert now["rank"] is None  # every expected page is out of a denied connection's reach
        else:
            assert now["rank"] is not None and now["rank"] <= was["rank"]
    by_id = {q["id"]: q for q in denied["questions"]}
    assert by_id["plans"] == {q["id"]: q for q in allowed["questions"]}["plans"]


def test_recall_says_which_sensitive_mode_it_ran(
    data: Path, opened: Assembled, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    build(opened)
    questions = tmp_path / "recall.toml"
    questions.write_text(QUESTIONS, encoding="utf-8")
    saved = tmp_path / "allow.json"
    saved.write_text(json.dumps(recall(data, questions, capsys, "--sensitive", "allow")))
    assert cli.main(["--data", str(data), "eval", "recall", str(questions)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"health: miss · 1 query · {out[0].split(' · ')[-1]}"
    assert out[-1].startswith("sensitive: deny — ")
    args = ["--data", str(data), "eval", "recall", str(questions), "--compare", str(saved)]
    assert cli.main(args) == 0
    shown = capsys.readouterr().out
    assert "  sensitive: allow → deny" in shown and "  worse: health rank 1 → miss" in shown
