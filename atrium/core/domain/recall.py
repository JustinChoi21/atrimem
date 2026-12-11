"""Recall evaluation (#105) — does search return the pages an agent should find? No AI.

A questions file (TOML, your own — it names real pages, so it lives in the data folder,
never in this repo) holds one `[[question]]` table per question:

    [[question]]
    id = "backup-schedule"          # unique, any text
    queries = ["nightly backup", "backup"]  # what an agent would send, tried in order
    type = "page"                   # optional: the MCP `search` tool's `type`; omitted = every type
    expect = ["W-12", "W-40"]       # object ids; any one of them counts as found

No other key is allowed, so a typo is an error rather than a silent default.

Queries are tried in order, the way an agent retries: the first answer that holds an expected id
ends the question, and its 1-based position in that answer is the question's rank (the earliest
query that finds a page wins, even when a later one would rank it higher — the agent stops there).
The question's bytes are the sum of every answer read until then, so a miss pays for all of its
queries. A question no query finds is a miss: rank None, reciprocal rank 0.

Summary: hit@1 and hit@5 (questions whose rank is at most 1 · 5), MRR (mean of 1/rank, misses 0),
misses, total and mean bytes per question. `compare` puts two runs side by side by question id.
"""

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from atrium.core.contracts.ids import InvalidIdError, parse_entity_id
from atrium.core.contracts.records import JsonValue

REPORT_FORMAT = "atrium.recall/1"  # the `--json` report's `format`
HIT_RANKS = (1, 5)  # hit@1 · hit@5
QUESTION_KEYS = frozenset({"id", "queries", "type", "expect"})


class RecallFileError(ValueError):
    """A questions file or a previous report cannot be read; `problems` names each thing to fix."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    queries: tuple[str, ...]
    expect: frozenset[str]
    type: str | None = None


@dataclass(frozen=True, slots=True)
class Answer:
    """One search answer as the agent got it: the ids in order, its size, a refusal code."""

    ids: tuple[str, ...]
    size: int
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Outcome:
    question: Question
    rank: int | None  # 1-based position of the first expected id; None = miss
    query: int | None  # 1-based index of the query that found it
    queries_run: int
    size: int  # bytes of every answer read
    errors: tuple[str, ...] = ()  # refusal codes, in query order


@dataclass(frozen=True, slots=True)
class Summary:
    questions: int
    hits: dict[int, int]  # rank cut-off → questions found at or above it
    mrr: float
    misses: int
    total_bytes: int
    mean_bytes: float


# -- the questions file ----------------------------------------------------------------------------


def _texts(value: object) -> list[str] | None:
    """`value` as a non-empty list of non-empty strings, else None."""
    if not isinstance(value, list) or not value:
        return None
    if not all(isinstance(item, str) and item.strip() for item in value):
        return None
    return list(value)


def _object_id(value: str) -> bool:
    try:
        parse_entity_id(value)
    except InvalidIdError:
        return False
    return True


def _question_problems(where: str, table: Mapping[str, object]) -> list[str]:
    found = [f"{where}: unknown key {key!r}" for key in sorted(set(table) - QUESTION_KEYS)]
    if not isinstance(table.get("id"), str) or not str(table.get("id")).strip():
        found.append(f"{where}: id must be a non-empty string")
    if _texts(table.get("queries")) is None:
        found.append(f"{where}: queries must be a non-empty list of non-empty strings")
    if "type" in table and (not isinstance(table["type"], str) or not table["type"]):
        found.append(f"{where}: type must be a non-empty string")
    expect = _texts(table.get("expect"))
    if expect is None:
        found.append(f"{where}: expect must be a non-empty list of object ids")
    else:
        found.extend(
            f"{where}: {item!r} is not an object id" for item in expect if not _object_id(item)
        )
    return found


def parse_questions(text: str) -> list[Question]:
    """The questions in `text` (TOML), in file order; RecallFileError names every problem."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as broken:
        raise RecallFileError([f"not TOML: {broken}"]) from broken
    tables = data.get("question")
    problems = [f"unknown top-level key {key!r}" for key in sorted(set(data) - {"question"})]
    if not isinstance(tables, list) or not tables:
        raise RecallFileError([*problems, "no [[question]] tables"])
    seen: set[str] = set()
    for number, table in enumerate(tables, start=1):
        where = f"question {number}"
        problems.extend(_question_problems(where, table))
        name = table.get("id")
        if isinstance(name, str) and name in seen:
            problems.append(f"{where}: id {name!r} is used twice")
        seen.add(str(name))
    if problems:
        raise RecallFileError(problems)
    return [
        Question(t["id"], tuple(t["queries"]), frozenset(t["expect"]), t.get("type"))
        for t in tables
    ]


# -- scoring ---------------------------------------------------------------------------------------


def first_rank(ids: Sequence[str], expect: frozenset[str]) -> int | None:
    return next((n for n, found in enumerate(ids, start=1) if found in expect), None)


def score(question: Question, answers: Sequence[Answer]) -> Outcome:
    """The question's outcome from the answers to its queries, in order — scoring stops at the
    first answer that finds an expected id (answers after it are not counted)."""
    size = 0
    errors: list[str] = []
    for number, answer in enumerate(answers, start=1):
        size += answer.size
        if answer.error is not None:
            errors.append(answer.error)
        rank = first_rank(answer.ids, question.expect)
        if rank is not None:
            return Outcome(question, rank, number, number, size, tuple(errors))
    return Outcome(question, None, None, len(answers), size, tuple(errors))


def summarize(outcomes: Sequence[Outcome]) -> Summary:
    count = len(outcomes)
    total = sum(o.size for o in outcomes)
    reciprocal = sum(1 / o.rank for o in outcomes if o.rank is not None)
    return Summary(
        questions=count,
        hits={
            cut: sum(1 for o in outcomes if o.rank is not None and o.rank <= cut)
            for cut in HIT_RANKS
        },
        mrr=reciprocal / count if count else 0.0,
        misses=sum(1 for o in outcomes if o.rank is None),
        total_bytes=total,
        mean_bytes=total / count if count else 0.0,
    )


# -- the JSON report and comparing two ------------------------------------------------------------


def report_json(outcomes: Sequence[Outcome]) -> dict[str, JsonValue]:
    summary = summarize(outcomes)
    questions: list[JsonValue] = [
        {
            "id": o.question.id,
            "type": o.question.type,
            "expect": list[JsonValue](sorted(o.question.expect)),
            "rank": o.rank,
            "query": o.query,
            "queries_run": o.queries_run,
            "bytes": o.size,
            "errors": list[JsonValue](o.errors),
        }
        for o in outcomes
    ]
    totals: dict[str, JsonValue] = {
        "questions": summary.questions,
        **{f"hit_at_{cut}": found for cut, found in summary.hits.items()},
        "mrr": summary.mrr,
        "misses": summary.misses,
        "total_bytes": summary.total_bytes,
        "mean_bytes": summary.mean_bytes,
    }
    return {"format": REPORT_FORMAT, "questions": questions, "summary": totals}


@dataclass(frozen=True, slots=True)
class Change:
    id: str
    before: int | None  # rank in the previous run (None = miss)
    after: int | None
    bytes_before: int
    bytes_after: int

    @property
    def better(self) -> bool:
        return _rank_key(self.after) < _rank_key(self.before)

    @property
    def worse(self) -> bool:
        return _rank_key(self.after) > _rank_key(self.before)


@dataclass(frozen=True, slots=True)
class Comparison:
    changes: list[Change]  # questions in both runs whose rank changed, in this run's order
    added: list[str]  # in this run only
    dropped: list[str]  # in the previous run only
    before: Mapping[str, JsonValue]  # the previous run's summary
    after: Mapping[str, JsonValue]


def _rank_key(rank: int | None) -> float:
    return float("inf") if rank is None else float(rank)


def _questions_of(previous: Mapping[str, JsonValue]) -> dict[str, Mapping[str, JsonValue]]:
    if previous.get("format") != REPORT_FORMAT:
        raise RecallFileError([f"the previous report is not {REPORT_FORMAT} (atrium eval --json)"])
    listed = previous.get("questions")
    if not isinstance(listed, list) or not isinstance(previous.get("summary"), dict):
        raise RecallFileError(["the previous report has no questions or summary"])
    return {str(q["id"]): q for q in listed if isinstance(q, dict) and "id" in q}


def _int_or_none(value: JsonValue) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def compare(current: Mapping[str, JsonValue], previous: Mapping[str, JsonValue]) -> Comparison:
    """What changed from `previous` to `current` (both `report_json` reports), by question id."""
    before = _questions_of(previous)
    now = _questions_of(current)
    changes = [
        Change(
            qid,
            _int_or_none(before[qid].get("rank")),
            _int_or_none(q.get("rank")),
            _int_or_none(before[qid].get("bytes")) or 0,
            _int_or_none(q.get("bytes")) or 0,
        )
        for qid, q in now.items()
        if qid in before and before[qid].get("rank") != q.get("rank")
    ]
    before_summary = previous["summary"]
    after_summary = current["summary"]
    assert isinstance(before_summary, dict) and isinstance(after_summary, dict)
    return Comparison(
        changes=changes,
        added=[qid for qid in now if qid not in before],
        dropped=[qid for qid in before if qid not in now],
        before=before_summary,
        after=after_summary,
    )
