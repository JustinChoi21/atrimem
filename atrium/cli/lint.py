"""`atrium lint` — the weekly recording-rule report over pages (#55). No AI, no fixes.

The checks are `atrium/core/domain/lint.py`; this module reads the pages, renders one markdown
report and, with `--write W-<n>`, saves it as that page's next revision through the write function
as the acting admin (`via=cli` — the actor follows `atrium user`, `atrium/cli/users.py`). Without
`--write` the database is opened read-only. The report page itself is left out of the checks, so
last week's report (which names broken references) does not flag itself. Under its header line the
report carries one backup line — last backup · last off-site check (#89,
`atrium/core/store/offsite.py`). With
`[lint] map_page` set the report carries the map section (#95), and with `[lint.speaker]` set the
speaker section after it (#104) — the speaker check reads each covered page's body as it stood just
before `since` (midnight in the company time zone) from the revision history; without the setting
either section is absent.
Sensitive pages (ADR-021 · #125): unless the report page is itself sensitive, every row about a
sensitive page shows its id only — no title, no text from its body — and so does the printed
report; the check `sensitive_ref` lists pages that are not sensitive naming one.
Last comes "큰 응답" (#98): MCP answer sizes recorded in the last 7 days (`[metrics]
mcp_response_sizes`), per tool and the largest answers — absent when no row is that recent.
"""

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import atrium.cli.users as users
from atrium.app.wiring import Assembled
from atrium.core.config.schema import SpeakerConfig
from atrium.core.contracts.records import Command, Via
from atrium.core.domain.lint import (
    DEFAULT_SIZE_LIMIT,
    DUPLICATE_MIN_LENGTH,
    GET_CUT_LENGTH,
    MAP_STALE_DAYS,
    REWRITE_LIMIT,
    REWRITE_WINDOW,
    SENSITIVE_REF,
    SIZE_LIMITS,
    STALE_STATUS_AFTER,
    CheckResult,
    LintInput,
    LintPage,
    SpeakerInput,
    SpeakerRule,
    hide_sensitive,
    run_checks,
    speaker_pages,
)
from atrium.core.domain.references import REFERENCE_PREFIXES, site_origin
from atrium.core.domain.response_sizes import WINDOW, SizeSummary, summarize, window_start
from atrium.core.registry.registry import Registry
from atrium.core.service import RejectCode, Rejected
from atrium.core.store.offsite import BackupHealth, Health, backup_health
from atrium.core.store.page_audit import (
    body_before,
    live_pages,
    retracted_by_id,
    revision_counts_since,
)
from atrium.core.store.page_revisions import latest_revision
from atrium.core.store.response_sizes import sizes_since
from atrium.core.store.sensitive import marked_roots, sensitive_ids

REPORT_MAX_LENGTH = 7500  # the report page stays inside its own size rule (reference · 7,500)
MAX_ROWS_PER_CHECK = 30  # rows per table at most; fewer when the report would pass the limit
MAX_TITLE_LENGTH = 60
MAX_VALUE_LENGTH = 120
MAX_CLIENT_LENGTH = 40
SIZES_HEADING = "큰 응답"
NO_TARGET = "—"
NO_SIZE = "—"  # a tool whose calls all ended without an answer
_PAGE_ID = re.compile(r"W-[1-9][0-9]*")


class LintCommandError(ValueError):
    """`lint --write` cannot run as asked — the message says what to do instead."""


@dataclass(frozen=True, slots=True)
class SpeakerScope:
    """What the speaker section's criterion line names (#104): the day and the pages covered."""

    since: date
    pages: int


@dataclass(frozen=True, slots=True)
class Report:
    checked: int  # live pages checked
    results: list[CheckResult]
    markdown: str
    sizes: SizeSummary | None = None  # "큰 응답" (#98); None when nothing was recorded lately


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def _speaker_criterion(scope: SpeakerScope | None) -> str:
    where = "설정 [lint.speaker]의 페이지"
    if scope is not None:
        where += f" {scope.pages}개 · {scope.since.isoformat()}부터"
    return (
        f"{where} 더해진 맨 위 목록 줄이 설정한 말한 이 표시(markers)로 시작하지 않음 — "
        "페이지마다 줄 수와 첫 줄 앞부분"
    )


def _criteria(speaker: SpeakerScope | None = None) -> dict[str, tuple[str, str]]:
    """Check key → (heading, what the check counts) — the thresholds come from the constants."""
    limits = " · ".join(f"{kind} {n:,}" for kind, n in SIZE_LIMITS.items())
    return {
        "size": ("크기 초과", f"본문 글자 수: {limits} · 그 밖과 미분류 {DEFAULT_SIZE_LIMIT:,}"),
        "cut": ("get 잘림", f"종류와 상관없이 {GET_CUT_LENGTH:,}자 초과 — MCP get이 자르는 길이"),
        "broken_ref": ("깨진 참조", "본문의 W-숫자 · T-숫자가 없는 객체이거나 철회된 객체"),
        "orphan": ("고아 페이지", "부모 페이지가 철회됐거나 없는데 살아 있는 하위 페이지"),
        "stale_status": (
            "방치된 상태 페이지",
            f"kind = status인데 {STALE_STATUS_AFTER.days}일 넘게 안 바뀜",
        ),
        "rewrites": (
            "잦은 통째 다시 쓰기",
            f"최근 {REWRITE_WINDOW.days}일 리비전이 {REWRITE_LIMIT}개 초과",
        ),
        "duplicate": (
            "페이지 사이 중복 문단",
            f"공백을 정규화한 {DUPLICATE_MIN_LENGTH}자 이상 문단이 두 페이지 이상에 똑같이 있음",
        ),
        "unclassified": ("종류·요약 없음", "kind 또는 summary가 비어 있음"),
        SENSITIVE_REF: (
            "민감 참조",
            "민감이 아닌 페이지 본문의 W-숫자가 민감 페이지(표시된 맨 위 페이지 제외)를 가리킴 — "
            "민감 페이지는 id만 적는다. 이 보고 페이지가 민감이 아니면 어느 표에서나 민감 페이지는 "
            "id만이다",
        ),
        "map": (
            "지도",
            "설정 [lint] map_page 페이지: 본문의 W-숫자 · T-숫자가 없는 객체이거나 철회된 객체 · "
            f"{MAP_STALE_DAYS}일 넘게 안 바뀜 · 지도 페이지가 없거나 철회됨",
        ),
        "speaker": ("말한 이 표시 없음", _speaker_criterion(speaker)),
    }


def gather(
    conn: sqlite3.Connection,
    registry: Registry,
    now: datetime,
    exclude: str | None = None,
    base_url: str | None = None,
    map_page: str | None = None,
    speaker: SpeakerConfig | None = None,
    timezone: str = "UTC",
) -> LintInput:
    """What the checks need, read from the database: live pages, W-/T- objects, recent revisions.
    `base_url` (the server's) makes Atrium's own absolute URLs count as references (#67);
    `map_page` (`[lint] map_page`) switches the map check on (#95), `speaker` (`[lint.speaker]`,
    its day read in `timezone` — the company's) the speaker check (#104)."""
    counts = revision_counts_since(conn, _stamp(now - REWRITE_WINDOW))
    pages = [
        LintPage(
            id=row.id,
            title=row.title,
            body=row.body,
            kind=row.kind,
            summary=row.summary,
            updated_at=datetime.fromisoformat(row.updated_at),
            recent_revisions=counts.get(row.id, 0),
            parent=row.parent,
        )
        for row in live_pages(conn)
        if row.id != exclude
    ]
    objects: dict[str, bool] = {}
    for typedef in registry.types:
        if typedef.prefix.value in REFERENCE_PREFIXES:
            objects.update(retracted_by_id(conn, typedef.table))
    found = None if speaker is None else _speaker_input(conn, pages, speaker, timezone)
    sensitive = sensitive_ids(conn)
    roots = marked_roots(conn, sensitive)
    home = site_origin(base_url)
    return LintInput(pages, objects, now, home, map_page, found, sensitive, roots)


def speaker_start(since: date, timezone: str) -> datetime:
    """The first moment of `since` in the company time zone — lines added from then on count."""
    return datetime.combine(since, time(), ZoneInfo(timezone))


def _speaker_input(
    conn: sqlite3.Connection, pages: Sequence[LintPage], config: SpeakerConfig, timezone: str
) -> SpeakerInput:
    """The covered pages' bodies as they stood just before `since`, from the revision history."""
    rule = SpeakerRule(config.markers, config.title_prefixes, config.kinds)
    start = _stamp(speaker_start(config.since, timezone))
    before = {}
    for page in speaker_pages(pages, rule):
        body = body_before(conn, page.id, start)
        if body is not None:
            before[page.id] = body
    return SpeakerInput(rule, config.since, before)


def _cell(text: str, limit: int) -> str:
    """One table cell: one line, at most `limit` characters before `|` is escaped."""
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text.replace("|", "\\|")


def _section(result: CheckResult, rows: int, criteria: dict[str, tuple[str, str]]) -> list[str]:
    heading, criterion = criteria[result.key]
    lines = [f"## {heading} ({len(result.findings)})", "", f"기준: {criterion}", ""]
    if not result.findings:
        return [*lines, "없음.", ""]
    lines += ["| 페이지 | 제목 | 값 |", "| --- | --- | --- |"]
    for finding in result.findings[:rows]:
        title = _cell(finding.title, MAX_TITLE_LENGTH)
        value = _cell(finding.value, MAX_VALUE_LENGTH)
        lines.append(f"| {finding.page_id} | {title} | {value} |")
    hidden = len(result.findings) - rows
    if hidden > 0:
        lines.append(f"| … | 외 {hidden}건 | |")
    return [*lines, ""]


def backup_line(health: BackupHealth) -> str:
    """`마지막 백업 … · 마지막 오프사이트 확인 …` with each one's ok/warn/err (#89)."""
    made = _stamp(health.last_backup_at) if health.last_backup_at else "없음"
    line = f"백업: 마지막 백업 {made} ({health.backup}) · "
    status = health.offsite
    if status is None:
        return line + "오프사이트 복사 설정 안 됨"
    checked = _stamp(status.last_checked_at) if status.last_checked_at else "없음"
    state = str(health.offsite_health)
    if health.offsite_health is not Health.OK and status.error:
        state += f": {_cell(status.error, MAX_VALUE_LENGTH)}"
    return line + f"마지막 오프사이트 확인 {checked} ({state})"


def _bytes(value: float | None) -> str:
    if value is None:
        return NO_SIZE
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.1f}"


def sizes_section(summary: SizeSummary) -> list[str]:
    """The large-answer section (#98): per tool calls · median · largest, then the largest. Object
    ids are code spans, so a saved report neither mentions them nor counts as a broken reference."""
    lines = [
        f"## {SIZES_HEADING} ({summary.total})",
        "",
        f"기준: 최근 {WINDOW.days}일 MCP 도구 응답 크기(UTF-8 바이트) — "
        "설정 [metrics] mcp_response_sizes가 켜져 있는 동안 기록된 호출",
        "",
        "| 도구 | 호출 | 중앙값 | 최댓값 |",
        "| --- | --- | --- | --- |",
    ]
    for tool in summary.tools:
        median, largest = _bytes(tool.median), _bytes(tool.largest)
        lines.append(
            f"| {_cell(tool.tool, MAX_CLIENT_LENGTH)} | {tool.calls} | {median} | {largest} |"
        )
    lines += [
        "",
        f"가장 큰 응답 {len(summary.top)}건:",
        "",
        "| 도구 | 대상 | 부른 쪽 | 크기 | 시각 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in summary.top:
        name, client = _cell(row.tool, MAX_CLIENT_LENGTH), _cell(row.client, MAX_CLIENT_LENGTH)
        # a code span: the report page names measured objects without mentioning them (#98)
        target = f"`{row.target}`" if row.target else NO_TARGET
        lines.append(f"| {name} | {target} | {client} | {_bytes(row.size)} | {row.at} |")
    return [*lines, ""]


def render(
    results: Sequence[CheckResult],
    checked: int,
    now: datetime,
    backup: str | None = None,
    sizes: SizeSummary | None = None,
    speaker: SpeakerScope | None = None,
) -> str:
    """The report: a bold one-line summary (counts per check), the backup line when given, then
    one table per check — and the "큰 응답" section when `sizes` is given (#98). `speaker` fills
    the speaker section's criterion line (#104).

    Tables lose their last rows (shown as `… 외 N건`) until the report fits `REPORT_MAX_LENGTH`;
    the summary keeps every count.
    """
    for rows in range(MAX_ROWS_PER_CHECK, -1, -1):
        markdown = _render(results, checked, now, rows, backup, sizes, speaker)
        if len(markdown) <= REPORT_MAX_LENGTH:
            break
    return markdown


def _render(
    results: Sequence[CheckResult],
    checked: int,
    now: datetime,
    rows: int,
    backup: str | None,
    sizes: SizeSummary | None,
    speaker: SpeakerScope | None,
) -> str:
    criteria = _criteria(speaker)
    counts = " · ".join(f"{criteria[r.key][0]} {len(r.findings)}" for r in results)
    if sizes is not None:
        counts += f" · {SIZES_HEADING} 기록 {sizes.total}"
    lines = [
        f"**요약:** {counts}",
        "",
        f"`atrium lint` · {_stamp(now)} · 철회되지 않은 페이지 {checked}개 · "
        "코드로만 찾은 목록이다 — 고치기 전에 표시된 페이지를 직접 읽는다.",
        "",
    ]
    if backup is not None:
        lines += [backup, ""]
    for result in results:
        lines += _section(result, rows, criteria)
    if sizes is not None:
        lines += sizes_section(sizes)
    return "\n".join(lines).rstrip() + "\n"


def build_report(
    conn: sqlite3.Connection,
    registry: Registry,
    now: datetime,
    exclude: str | None = None,
    base_url: str | None = None,
    backups_dir: Path | None = None,
    map_page: str | None = None,
    speaker: SpeakerConfig | None = None,
    timezone: str = "UTC",
) -> Report:
    """With `backups_dir`, the report carries the backup line (#89); with `map_page`, the map
    section (#95); with `speaker`, the speaker section (#104); with MCP answer sizes recorded in
    the last 7 days, "큰 응답" (#98). Rows about sensitive pages show their id only unless
    `exclude` (the report page) is itself sensitive — a printed report (no `exclude`) is the one a
    page every connection reads would hold (#125)."""
    given = gather(conn, registry, now, exclude, base_url, map_page, speaker, timezone)
    results = run_checks(given)
    if exclude not in given.sensitive:  # every connection reads the report (#125)
        results = hide_sensitive(results, given.sensitive)
    backup = backup_line(backup_health(backups_dir, now)) if backups_dir is not None else None
    sizes = summarize(sizes_since(conn, window_start(now)), now)
    scope = None
    if given.speaker is not None:
        covered = speaker_pages(given.pages, given.speaker.rule)
        scope = SpeakerScope(given.speaker.since, len(covered))
    markdown = render(results, len(given.pages), now, backup, sizes, scope)
    return Report(len(given.pages), results, markdown, sizes)


def report_page(target: str, map_page: str | None = None) -> str:
    """`--write`'s page id, checked for shape only (the write function checks the page) — and
    never the map page, which the report would overwrite (#95)."""
    if not _PAGE_ID.fullmatch(target):
        raise LintCommandError(f"--write needs a page id like W-12, not {target!r}")
    if target == map_page:
        raise LintCommandError(f"{target} is the map page ([lint] map_page) — choose another page")
    return target


def write_report(
    assembled: Assembled, target: str, body: str, by: str | None
) -> tuple[str, int | None]:
    """Save `body` as `target`'s next revision; (revision id, commit seq).

    The same report twice (two runs within one second) leaves the page as it is: (latest, None).
    """
    admin = users.acting_admin(assembled, by)
    states = retracted_by_id(assembled.service.conn, "pages")
    if target not in states:
        raise LintCommandError(f"{target} is not a page — create the report page first")
    if states[target]:
        raise LintCommandError(f"{target} is retracted — restore it or choose another page")
    command = Command(
        cmd=uuid4().hex,
        action="page.revise",
        actor=admin,
        via=Via.CLI,
        target=target,
        args={"body": body},
    )
    seq: int | None = None
    try:
        seq = assembled.service.apply(command).seq
    except Rejected as refused:
        if refused.code is not RejectCode.NO_CHANGE:
            raise
    revision = latest_revision(assembled.service.conn, target)
    return (revision.id if revision is not None else target, seq)
