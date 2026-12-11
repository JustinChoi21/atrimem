"""`atrium eval recall` sees the `[search]` ranking (#108) — a synthetic folder where the page a
question expects has the words in its title or summary, and a newer, longer page repeats them in
its body. Equal weights (the old ranking) put the long page first; the defaults do not. Every page
and question here is made up."""

import json
from pathlib import Path
from uuid import uuid4

import pytest

import atrium.cli.main as cli
from atrium.app.wiring import assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, Via

pytestmark = pytest.mark.integration
ADMIN = "P-1"
REPEATS = 30
PAGES: tuple[tuple[str, str, str | None], ...] = (  # W-1 … W-7: (title, body, summary)
    ("Filler note one", "Nothing to see here.", None),
    ("Filler note two", "Nothing here either.", None),
    ("Filler note three", "Still nothing.", None),
    ("Expense policy", "Who approves what, and by when.", None),  # W-4: the title says it
    ("Travel notes", "The expense report lists each expense. " * REPEATS, None),
    ("Quarter close", "Steps.", "Receipt rules for the quarter"),  # W-6: the summary says it
    ("Inbox", "Each receipt waits here. " * REPEATS, None),
)
QUESTIONS = """
[[question]]
id = "title-match"
queries = ["expense"]
type = "page"
expect = ["W-4"]

[[question]]
id = "summary-match"
queries = ["receipt"]
type = "page"
expect = ["W-6"]
"""
EQUAL_WEIGHTS = {"title_weight = 4": "title_weight = 1", "summary_weight = 2": "summary_weight = 1"}


@pytest.fixture
def data(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    assert cli.main(["--data", str(folder), "init"]) == 0
    assembled = assemble(DataFolder(folder))
    try:
        for title, body, summary in PAGES:
            fields: dict[str, JsonValue] = {"title": title, "body": body}
            if summary is not None:
                fields["summary"] = summary
            assembled.service.apply(
                Command(uuid4().hex, "page.create", ADMIN, Via.WEB, args=fields)
            )
    finally:
        assembled.service.conn.close()
    (folder / "eval").mkdir()
    (folder / "eval" / "recall.toml").write_text(QUESTIONS, encoding="utf-8")
    return folder


def run(data: Path, *args: str) -> int:
    return cli.main(
        ["--data", str(data), "eval", "recall", str(data / "eval" / "recall.toml"), *args]
    )


def test_title_and_summary_matches_rank_first_with_the_default_weights(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(data) == 0
    out = capsys.readouterr().out
    assert "title-match: rank 1 · query 1 of 1 · " in out
    assert "summary-match: rank 1 · query 1 of 1 · " in out
    assert "hit@1 2/2 (100%)" in out and "MRR 1.000" in out


def test_the_eval_ranks_with_the_config_weights_and_shows_the_gain(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = data / "config" / "atrium.toml"
    original = config.read_text(encoding="utf-8")
    equal = original
    for default, changed in EQUAL_WEIGHTS.items():  # the example config's `[search]` lines
        assert default in equal
        equal = equal.replace(default, changed)
    config.write_text(equal, encoding="utf-8")
    assert run(data, "--json") == 0
    before = json.loads(capsys.readouterr().out)
    assert {q["id"]: q["rank"] for q in before["questions"]} == {
        "title-match": 2,  # the long page that repeats "expense" wins under equal weights
        "summary-match": 2,
    }
    saved = data / "eval" / "equal.json"
    saved.write_text(json.dumps(before), encoding="utf-8")

    config.write_text(original, encoding="utf-8")
    assert run(data, "--compare", str(saved)) == 0
    out = capsys.readouterr().out
    assert "  better: title-match rank 2 → rank 1 · bytes " in out
    assert "  better: summary-match rank 2 → rank 1 · bytes " in out
    assert "  mrr: 0.500 → 1.000 (+0.500)" in out
