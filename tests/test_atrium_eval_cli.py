"""`atrium eval recall` on a synthetic data folder (#105) — ranks, hit@k, MRR and answer sizes
through the MCP `search` tool, without writing anything. Every page here is made up."""

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

import atrium.cli.main as cli
from atrium.app.mcp.tools import Caller, McpTools, measured
from atrium.app.wiring import Assembled, assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import AiConnection, Command, JsonValue, TokenScope, Via

pytestmark = pytest.mark.integration
ADMIN = "P-1"
EXAMPLE = Path(__file__).resolve().parent.parent / "atrium" / "cli" / "recall.example.toml"
PAGES = (  # W-1 … W-4, in this order — the ids atrium/cli/recall.example.toml expects
    ("Nightly backup schedule", "The nightly backup runs at 02:00. Each backup is sealed."),
    ("Restore rehearsal", "How to rehearse a restore from an archive the backup job wrote."),
    ("Coffee machine", "Descale the coffee machine once a month."),
    ("Release checklist", "Tag the release and write the notes."),
)


@pytest.fixture
def data(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    assert cli.main(["--data", str(folder), "init"]) == 0
    assembled = assemble(DataFolder(folder))
    try:
        for title, body in PAGES:
            fields: dict[str, JsonValue] = {"title": title, "body": body, "kind": "note"}
            assembled.service.apply(
                Command(uuid4().hex, "page.create", ADMIN, Via.WEB, args=fields)
            )
    finally:
        assembled.service.conn.close()
    return folder


@pytest.fixture
def opened(data: Path) -> Iterator[Assembled]:
    assembled = assemble(DataFolder(data))
    try:
        yield assembled
    finally:
        assembled.service.conn.close()


def digest(folder: Path) -> str:
    """The database and its write-ahead log — the shared-memory index (`-shm`) holds no data."""
    files = [folder / "atrium.sqlite", folder / "atrium.sqlite-wal"]
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()


def run(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), "eval", "recall", *args])


def search_size(assembled: Assembled, query: str, **extra: JsonValue) -> int:
    """What `[metrics] mcp_response_sizes` would record for this `search` call (#98)."""
    tools = McpTools(assembled.service, "https://atrium.example.com", lambda k, p: k)
    caller = Caller(ADMIN, "test", TokenScope.READ, AiConnection("pat-1", True))
    args: dict[str, JsonValue] = {"query": query, **extra}
    size = measured("search", args, caller, tools.call("search", args, caller), "").size
    assert size is not None
    return size


def test_report_shows_ranks_hits_mrr_misses_and_bytes(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(data, str(EXAMPLE)) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("backup-schedule: rank 1 · query 1 of 1 · ")
    assert out[1].startswith("restore-steps: rank 2 · query 1 of 1 · ")  # W-1 ranks above it
    assert out[2].startswith("coffee-machine: rank 1 · query 2 of 2 · ")  # the fallback found it
    assert out[3].startswith("holiday-calendar: miss · 2 queries · ")
    assert out[4] == (
        "recall: 4 question(s) · hit@1 2/4 (50%) · hit@5 3/4 (75%) · MRR 0.625 · misses 1"
    )
    assert out[5].startswith("bytes: ") and out[5].endswith(" mean per question")
    assert out[6] == "missed: holiday-calendar"


def test_json_report_measures_bytes_as_the_mcp_response_size_metric(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(data, str(EXAMPLE), "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["format"] == "atrium.recall/1"
    by_id = {q["id"]: q for q in report["questions"]}
    assert [by_id[q]["rank"] for q in by_id] == [1, 2, 1, None]
    assert by_id["coffee-machine"]["query"] == 2
    assert by_id["holiday-calendar"]["queries_run"] == 2
    # The example config's base_url is the one the eval uses for each hit's url.
    assert by_id["backup-schedule"]["bytes"] == search_size(opened, "nightly backup")
    assert by_id["restore-steps"]["bytes"] == search_size(opened, "backup", type="page")
    both = search_size(opened, "espresso") + search_size(opened, "coffee machine")
    assert by_id["coffee-machine"]["bytes"] == both
    summary = report["summary"]
    assert summary["hit_at_1"] == 2 and summary["hit_at_5"] == 3 and summary["misses"] == 1
    assert summary["mrr"] == pytest.approx((1 + 0.5 + 1 + 0) / 4)
    assert summary["total_bytes"] == sum(q["bytes"] for q in report["questions"])
    assert summary["mean_bytes"] == pytest.approx(summary["total_bytes"] / 4)


def test_a_run_writes_nothing_to_the_database(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = data / "config" / "atrium.toml"  # even with the size metric on, nothing is recorded
    text = config.read_text(encoding="utf-8")
    config.write_text(
        text.replace("mcp_response_sizes = false", "mcp_response_sizes = true"), encoding="utf-8"
    )
    assembled = assemble(DataFolder(data))  # held open, as a running server would
    try:
        conn = assembled.service.conn
        commits = conn.execute("SELECT count(*) FROM commits").fetchone()[0]
        before = digest(data)
        assert run(data, str(EXAMPLE)) == 0
        assert run(data, str(EXAMPLE), "--json") == 0
        assert digest(data) == before
        assert conn.execute("SELECT count(*) FROM commits").fetchone()[0] == commits
        assert conn.execute("SELECT count(*) FROM mcp_response_sizes").fetchone()[0] == 0
    finally:
        assembled.service.conn.close()


def test_compare_shows_what_got_better_and_worse(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(data, str(EXAMPLE), "--json") == 0
    previous = json.loads(capsys.readouterr().out)
    for question in previous["questions"]:
        if question["id"] == "backup-schedule":
            question["rank"] = 3  # the earlier run found it lower
        if question["id"] == "restore-steps":
            question["rank"] = 1  # the earlier run found it higher
    previous["questions"].append({"id": "retired", "rank": 1, "bytes": 10})
    previous["summary"]["hit_at_1"] = 1
    saved = tmp_path / "previous.json"
    saved.write_text(json.dumps(previous), encoding="utf-8")
    assert run(data, str(EXAMPLE), "--compare", str(saved)) == 0
    out = capsys.readouterr().out
    assert "  better: backup-schedule rank 3 → rank 1 · bytes " in out
    assert "  worse: restore-steps rank 1 → rank 2 · bytes " in out
    assert "  gone: retired" in out
    assert "  hit_at_1: 1 → 2 (+1)" in out


def test_compare_refuses_a_file_that_is_not_a_report(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    saved = tmp_path / "other.json"
    saved.write_text('{"format": "something else"}', encoding="utf-8")
    assert run(data, str(EXAMPLE), "--compare", str(saved)) == 1
    assert "not an `atrium eval recall --json` report" in capsys.readouterr().err


def test_a_broken_questions_file_names_every_problem(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "questions.toml"
    broken.write_text(
        '[[question]]\nid = "a"\nqueries = []\nexpect = ["nope"]\nexpected = ["W-1"]\n',
        encoding="utf-8",
    )
    assert run(data, str(broken)) == 1
    err = capsys.readouterr().err
    assert "question 1: unknown key 'expected'" in err
    assert "question 1: queries must be a non-empty list" in err
    assert "question 1: 'nope' is not an object id" in err


def test_searches_run_as_the_member_named_with_as(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(data, str(EXAMPLE), "--as", "P-99") == 1
    assert "--as P-99 is not an active member" in capsys.readouterr().err
    assert run(data, str(EXAMPLE), "--as", ADMIN) == 0
