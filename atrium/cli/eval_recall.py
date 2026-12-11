"""`atrium eval recall <questions.toml>` — does search return the expected pages? (#105) No AI.

The questions file format and the scoring are in `atrium/core/domain/recall.py`. This module runs
every query through the MCP `search` tool itself (`atrium/app/mcp/tools.py` `McpTools.call`) with
the same defaults an agent gets — every searchable type unless the question names one, the default
page of
`DEFAULT_PAGE` hits, the config's `base_url` in each hit's `url`, the config's `[search]` weights
(#108) — and measures each answer the way `[metrics] mcp_response_sizes` does (`measured`: UTF-8
bytes of the answer's text, #98). Nothing is recorded: the database is opened read-only and no
size recorder is passed.

The search runs as an active member (`--as P-<n>`, default the lowest-numbered active member) with a
read-scope caller; search answers do not depend on who asks. It asks as an AI connection would
(`Caller.connection`, ADR-021): `--sensitive deny` (the default — what a connection whose sensitive
read switch is off gets) leaves sensitive items out of every answer, `--sensitive allow` counts them
as a connection with the switch on does, and as every search did before ADR-021 (#125). The
connection is the evaluation's own; no connection's switch is read or changed.

Output: one line per question (rank or miss, the query that found it, bytes), then the summary
and the `--sensitive` mode; `--json` prints the report as JSON instead (the mode as `sensitive`),
to keep and compare; `--compare <previous.json>` adds what got better or worse since that report.

Registered here (`add_parser` · `run`) so `atrium/cli/main.py` only names it.
"""

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from atrium.app.mcp.tools import MESSAGE_LOCALE, Caller, McpTools, measured
from atrium.app.wiring import LOCALES_DIR, Platform, prepare, read_config
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.ids import InvalidIdError, parse_entity_id
from atrium.core.contracts.records import AiConnection, JsonValue, TokenScope
from atrium.core.domain.recall import (
    HIT_RANKS,
    REPORT_FORMAT,
    Answer,
    Comparison,
    Outcome,
    Question,
    RecallFileError,
    compare,
    parse_questions,
    report_json,
    score,
    summarize,
)
from atrium.core.i18n import load_catalog
from atrium.core.service import Service
from atrium.core.store.page_audit import open_read_only

COMMAND = "eval"
SEARCH_TOOL = "search"
CLIENT = "atrium eval recall"  # the caller's client name — not recorded anywhere
CONNECTION_KEY = "eval-recall"  # the evaluation's own connection — no token or grant has this key
ALLOW = "allow"  # `--sensitive allow`: a connection whose sensitive read switch is on
DENY = "deny"  # `--sensitive deny`: one whose switch is off — the default (ADR-021 ⑤)
SENSITIVE_MODES = (DENY, ALLOW)


def connection(mode: str) -> AiConnection:
    """The connection the searches come through: sensitive read on for `allow`, off for `deny`."""
    if mode not in SENSITIVE_MODES:
        raise EvalCommandError(f"--sensitive must be one of {', '.join(SENSITIVE_MODES)}")
    return AiConnection(CONNECTION_KEY, mode == ALLOW)


class EvalCommandError(ValueError):
    """`atrium eval` cannot run — the message says what to fix."""


def read_questions(path: Path) -> list[Question]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as missing:
        raise EvalCommandError(f"cannot read {path}: {missing.strerror}") from missing
    try:
        return parse_questions(text)
    except RecallFileError as invalid:
        raise EvalCommandError(f"{path}: " + "; ".join(invalid.problems)) from invalid


def read_previous(path: Path) -> dict[str, JsonValue]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except OSError as missing:
        raise EvalCommandError(f"cannot read {path}: {missing.strerror}") from missing
    except json.JSONDecodeError as broken:
        raise EvalCommandError(f"{path}: not JSON: {broken}") from broken
    if not isinstance(found, dict) or found.get("format") != REPORT_FORMAT:
        raise EvalCommandError(f"{path}: not an `atrium eval recall --json` report")
    return found


def _number(person_id: str) -> int:
    try:
        return parse_entity_id(person_id).number
    except InvalidIdError:
        return 0


def searcher(service: Service, wanted: str | None) -> str:
    """The member the searches run as: `wanted`, or the lowest-numbered active member."""
    active = []
    for person_id in service.members():
        row = service.member_record(person_id=person_id)
        if row is not None and row.get("active") and not row.get("retracted"):
            active.append(person_id)
    if wanted is not None:
        if wanted not in active:
            raise EvalCommandError(f"--as {wanted} is not an active member")
        return wanted
    if not active:
        raise EvalCommandError("no active member to search as — run `atrium init` first")
    return min(active, key=_number)


def _ids(data: Mapping[str, JsonValue]) -> tuple[str, ...]:
    items = data.get("items")
    if not isinstance(items, list):
        return ()
    return tuple(str(i["id"]) for i in items if isinstance(i, dict) and "id" in i)


def ask(tools: McpTools, caller: Caller, question: Question, query: str) -> Answer:
    """One `search` call as an agent makes it, and its answer's size as the metric measures it."""
    args: dict[str, JsonValue] = {"query": query}
    if question.type is not None:
        args["type"] = question.type
    result = tools.call(SEARCH_TOOL, args, caller)
    size = measured(SEARCH_TOOL, args, caller, result, "").size or 0
    error = result.data.get("error") if result.error else None
    return Answer(_ids(result.data), size, None if error is None else str(error))


def evaluate(tools: McpTools, caller: Caller, questions: Sequence[Question]) -> list[Outcome]:
    outcomes = []
    for question in questions:
        answers: list[Answer] = []
        for query in question.queries:
            answers.append(ask(tools, caller, question, query))
            if score(question, answers).rank is not None:
                break  # the agent found it — it sends no further query
        outcomes.append(score(question, answers))
    return outcomes


def run_questions(
    folder: DataFolder,
    questions: Sequence[Question],
    actor: str | None,
    sensitive: str = DENY,
    platform: Platform | None = None,
) -> list[Outcome]:
    """Every question against the data folder's database, opened read-only, through a connection
    whose sensitive read is on (`allow`) or off (`deny`)."""
    through = connection(sensitive)
    platform = prepare() if platform is None else platform
    config = read_config(folder.config_file, platform)
    catalog = load_catalog(LOCALES_DIR)

    def text(key: str, params: Mapping[str, object] | None) -> str:
        return catalog.text(MESSAGE_LOCALE, key, params)

    conn = open_read_only(folder.db)
    try:
        service = Service(
            conn,
            platform.registry,
            config.enabled_types,
            base_url=config.server.base_url,
            search_weights=config.search.weights,  # the server's ranking (#108)
        )
        tools = McpTools(service, config.server.base_url, text)  # no size recorder: nothing kept
        caller = Caller(searcher(service, actor), CLIENT, TokenScope.READ, through)
        return evaluate(tools, caller, questions)
    finally:
        conn.close()


# -- the text report -------------------------------------------------------------------------------


SENSITIVE_SHOWN = {
    ALLOW: "searched as a connection whose sensitive read is on",
    DENY: "searched as a connection whose sensitive read is off (sensitive items left out)",
}
SENSITIVE_KEY = "sensitive"  # the `--json` report's mode, so two runs can be told apart


def _rate(found: int, total: int) -> str:
    return f"{found}/{total} ({found / total:.0%})" if total else "0/0"


def _rank_text(rank: int | None) -> str:
    return "miss" if rank is None else f"rank {rank}"


def outcome_line(outcome: Outcome) -> str:
    asked = len(outcome.question.queries)
    if outcome.rank is None:
        how = f"miss · {outcome.queries_run} quer{'y' if outcome.queries_run == 1 else 'ies'}"
    else:
        how = f"rank {outcome.rank} · query {outcome.query} of {asked}"
    refused = f" · refused: {', '.join(outcome.errors)}" if outcome.errors else ""
    return f"{outcome.question.id}: {how} · {outcome.size:,} bytes{refused}"


def report_lines(outcomes: Sequence[Outcome], sensitive: str = DENY) -> list[str]:
    summary = summarize(outcomes)
    count = summary.questions
    hits = " · ".join(f"hit@{cut} {_rate(summary.hits[cut], count)}" for cut in HIT_RANKS)
    lines = [outcome_line(o) for o in outcomes]
    lines.append(
        f"recall: {count} question(s) · {hits} · MRR {summary.mrr:.3f} · misses {summary.misses}"
    )
    lines.append(
        f"bytes: {summary.total_bytes:,} total · {summary.mean_bytes:,.0f} mean per question"
    )
    missed = [o.question.id for o in outcomes if o.rank is None]
    if missed:
        lines.append("missed: " + ", ".join(missed))
    lines.append(f"sensitive: {sensitive} — {SENSITIVE_SHOWN[sensitive]}")
    return lines


def _delta(before: JsonValue, after: JsonValue, digits: int) -> str:
    if not isinstance(before, int | float) or not isinstance(after, int | float):
        return f"{after}"
    sign = "+" if after >= before else "-"
    return f"{before:,.{digits}f} → {after:,.{digits}f} ({sign}{abs(after - before):,.{digits}f})"


def comparison_lines(
    found: Comparison, sensitive: JsonValue = None, before: JsonValue = None
) -> list[str]:
    lines = ["compared with the previous report:"]
    if before is not None and before != sensitive:
        lines.append(f"  sensitive: {before} → {sensitive}")
    for label, picked in (("better", True), ("worse", False)):
        for change in found.changes:
            if change.better is picked:
                lines.append(
                    f"  {label}: {change.id} {_rank_text(change.before)} → "
                    f"{_rank_text(change.after)} · bytes {change.bytes_before:,} → "
                    f"{change.bytes_after:,}"
                )
    if found.added:
        lines.append("  new: " + ", ".join(found.added))
    if found.dropped:
        lines.append("  gone: " + ", ".join(found.dropped))
    if not (found.changes or found.added or found.dropped):
        lines.append("  no rank changed")
    for key, digits in (*((f"hit_at_{cut}", 0) for cut in HIT_RANKS), ("mrr", 3)):
        lines.append(f"  {key}: {_delta(found.before.get(key), found.after.get(key), digits)}")
    for key in ("total_bytes", "mean_bytes"):
        lines.append(f"  {key}: {_delta(found.before.get(key), found.after.get(key), 0)}")
    return lines


# -- the command -----------------------------------------------------------------------------------


def run(folder: DataFolder, args: argparse.Namespace, platform: Platform | None = None) -> bool:
    """`atrium eval recall <questions> [--json | --compare <previous.json>] [--as P-n]`."""
    questions = read_questions(args.questions)
    previous = None if args.compare is None else read_previous(args.compare)
    outcomes = run_questions(folder, questions, args.actor, args.sensitive, platform)
    report = {**report_json(outcomes), SENSITIVE_KEY: args.sensitive}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return True
    lines = report_lines(outcomes, args.sensitive)
    if previous is not None:
        try:
            found = compare(report, previous)
            lines.extend(comparison_lines(found, args.sensitive, previous.get(SENSITIVE_KEY)))
        except RecallFileError as invalid:
            raise EvalCommandError(f"{args.compare}: " + "; ".join(invalid.problems)) from invalid
    for line in lines:
        print(line)
    return True


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    group = commands.add_parser(COMMAND, help="measure how well Atrium serves agents (reads only)")
    actions = group.add_subparsers(dest="eval_command", required=True)
    recall = actions.add_parser(
        "recall", help="does search return the expected pages? (a questions file — TOML)"
    )
    recall.add_argument(
        "questions", type=Path, help="the questions file (keep it in the data folder)"
    )
    shown = recall.add_mutually_exclusive_group()
    shown.add_argument("--json", action="store_true", help="print the report as JSON, to keep")
    shown.add_argument(
        "--compare",
        type=Path,
        metavar="PREVIOUS.json",
        help="also show what changed since that report",
    )
    recall.add_argument(
        "--sensitive",
        choices=SENSITIVE_MODES,
        default=DENY,
        help="search as a connection whose sensitive read is off (deny, the default) or on (allow)",
    )
    recall.add_argument(
        "--as",
        dest="actor",
        metavar="P-n",
        help="search as this member (default: the first active)",
    )
