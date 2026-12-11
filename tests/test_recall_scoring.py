"""Recall scoring (#105) — the questions file, ranks over queries tried in order, the summary and
comparing two reports. Pure functions over made-up ids."""

import pytest

from atrium.core.domain.recall import (
    Answer,
    Question,
    RecallFileError,
    compare,
    parse_questions,
    report_json,
    score,
    summarize,
)

QUESTION = Question("q", ("first", "second", "third"), frozenset({"W-2", "W-9"}))


def test_questions_file_reads_every_field_in_file_order() -> None:
    found = parse_questions(
        '[[question]]\nid = "a"\nqueries = ["x"]\nexpect = ["W-1"]\n'
        '[[question]]\nid = "b"\nqueries = ["y", "z"]\ntype = "task"\nexpect = ["T-3", "W-4"]\n'
    )
    assert found == [
        Question("a", ("x",), frozenset({"W-1"})),
        Question("b", ("y", "z"), frozenset({"T-3", "W-4"}), "task"),
    ]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("not toml [", "not TOML"),
        ("", "no [[question]] tables"),
        ('title = "x"\n[[question]]\nid = "a"\nqueries = ["x"]\nexpect = ["W-1"]', "'title'"),
        ('[[question]]\nqueries = ["x"]\nexpect = ["W-1"]', "id must be a non-empty string"),
        ('[[question]]\nid = "a"\nqueries = [" "]\nexpect = ["W-1"]', "queries must be"),
        ('[[question]]\nid = "a"\nqueries = ["x"]\nexpect = []', "expect must be"),
        ('[[question]]\nid = "a"\nqueries = ["x"]\ntype = ""\nexpect = ["W-1"]', "type must be"),
        (
            '[[question]]\nid = "a"\nqueries = ["x"]\nexpect = ["W-1"]\n'
            '[[question]]\nid = "a"\nqueries = ["y"]\nexpect = ["W-2"]',
            "question 2: id 'a' is used twice",
        ),
    ],
)
def test_a_broken_questions_file_is_refused_with_the_reason(text: str, problem: str) -> None:
    with pytest.raises(RecallFileError) as refused:
        parse_questions(text)
    assert problem in str(refused.value)


def test_the_first_query_that_finds_an_expected_id_sets_the_rank() -> None:
    answers = [Answer(("W-1",), 10), Answer(("W-5", "W-9", "W-2"), 20), Answer(("W-2",), 30)]
    outcome = score(QUESTION, answers)
    assert (outcome.rank, outcome.query, outcome.queries_run, outcome.size) == (2, 2, 2, 30)


def test_a_question_no_query_finds_is_a_miss_that_pays_for_every_answer() -> None:
    answers = [Answer((), 10), Answer(("W-1",), 20), Answer((), 5, error="invalid")]
    outcome = score(QUESTION, answers)
    assert (outcome.rank, outcome.query, outcome.queries_run, outcome.size) == (None, None, 3, 35)
    assert outcome.errors == ("invalid",)


def test_summary_counts_hits_mrr_misses_and_bytes() -> None:
    outcomes = [
        score(QUESTION, [Answer(("W-2",), 100)]),
        score(QUESTION, [Answer(tuple(f"W-{n}" for n in (3, 4, 5, 9)), 200)]),
        score(QUESTION, [Answer((*(f"W-{n}" for n in range(10, 20)), "W-2"), 300)]),
        score(QUESTION, [Answer((), 40)]),
    ]
    summary = summarize(outcomes)
    assert summary.hits == {1: 1, 5: 2}
    assert summary.mrr == pytest.approx((1 + 1 / 4 + 1 / 11 + 0) / 4)
    assert (summary.misses, summary.total_bytes, summary.mean_bytes) == (1, 640, 160)


def test_comparing_reports_lists_changed_new_and_gone_questions() -> None:
    other = Question("r", ("x",), frozenset({"W-1"}))
    before = report_json([score(QUESTION, [Answer(("W-2",), 10)]), score(other, [Answer((), 5)])])
    renamed = Question("s", ("x",), frozenset({"W-1"}))
    after = report_json(
        [score(QUESTION, [Answer(("W-1", "W-2"), 12)]), score(renamed, [Answer(("W-1",), 5)])]
    )
    found = compare(after, before)
    assert [(c.id, c.before, c.after, c.worse) for c in found.changes] == [("q", 1, 2, True)]
    assert (found.added, found.dropped) == (["s"], ["r"])
    assert found.before["hit_at_1"] == 1 and found.after["hit_at_1"] == 1


def test_a_miss_that_becomes_a_hit_is_better() -> None:
    before = report_json([score(QUESTION, [Answer((), 10)])])
    after = report_json([score(QUESTION, [Answer(("W-9",), 10)])])
    (change,) = compare(after, before).changes
    assert change.better and not change.worse
