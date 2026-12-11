"""Recording-rule checks for pages — `atrium lint` (#55). Deterministic: no AI, no writes.

The checks find where pages drift from the recording rules so an AI reads only the marked pages
instead of every page. They report; they never fix. Every threshold is a named constant here.

- `size`: a body longer than its kind allows — `status` 3,000 · `policy` · `guide` 5,000 · any other
  kind or none 7,500 characters (`size_over` — MCP page writes' `size_warning` uses it too, #185).
- `cut`: a body longer than 8,000 characters, whatever its kind — the MCP `get` cuts it there.
- `broken_ref`: a `W-<n>` or `T-<n>` in the body (link URLs included, code not —
  `atrium/core/domain/references.py`, the rule the relation `mentions` follows) that names no object
  or a retracted one.
- `orphan`: a page whose parent page (`parent` — #65) is retracted or names no page. Retracting a
  parent leaves its children where they are, so they are found here instead.
- `stale_status`: a `status` page unchanged for more than 14 days.
- `rewrites`: more than 10 revisions in the last 7 days.
- `duplicate`: a paragraph (a block between blank lines, whitespace collapsed, 200 characters or
  more) that two or more pages hold word for word.
- `unclassified`: no `kind` or no `summary`.
- `sensitive_ref` (#125): a page that is not sensitive whose body names a sensitive page (the
  `broken_ref` reference rule) other than a marked root — the top of a sensitive subtree, which a
  map or a list may name. Every connection reads such a body, so the owner tidies it; the row names
  the sensitive pages by id only. Tasks are marked one by one, so each is its own root and is not
  reported.
- `map` (#95, only when `[lint] map_page` names a page): the map page every AI starts from — each
  `W-<n>` · `T-<n>` in its body that names no object or a retracted one (the `broken_ref` rule, one
  row per reference), a last update more than 14 days ago, or the map page itself missing or
  retracted (a finding, not a failure of the run).
- `speaker` (#104, only when `[lint.speaker]` is set): decision lines without a speaker marker on
  the configured log pages. A decision line is a top-level list item (`-` · `*` · `+` · `1.` ·
  `1)` at the start of the line, outside fenced code); it is marked when its text — leading `*` ·
  `_` emphasis set aside — starts with one of the configured markers. Log pages are append-only, so
  only lines added since `since` count: the lines of the latest body minus the lines the page held
  in its last revision before `since` (as a multiset — an old line edited later counts as added).
  One row per page: how many, and the start of the first one.

Retracted pages are never checked; the caller leaves them out of `LintInput.pages`.

`hide_sensitive` (#125) turns each row about a sensitive page into its id only: no title, and no
text from its body (`Finding.bare` — the duplicate preview, the speaker line). The report goes into
a page every connection may read unless that page is itself sensitive.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from atrium.core.domain.references import references
from atrium.core.domain.sections import fence_lines

STATUS = "status"
SIZE_LIMITS: Mapping[str, int] = {"status": 3000, "policy": 5000, "guide": 5000}
DEFAULT_SIZE_LIMIT = 7500
GET_CUT_LENGTH = 8000
STALE_STATUS_AFTER = timedelta(days=14)
REWRITE_WINDOW = timedelta(days=7)
REWRITE_LIMIT = 10
DUPLICATE_MIN_LENGTH = 200
MAP_STALE_DAYS = 14
MAP_STALE_AFTER = timedelta(days=MAP_STALE_DAYS)
MAP = "map"  # the check key, present only when a map page is set (#95)
SENSITIVE_REF = "sensitive_ref"
HIDDEN_TITLE = "—"  # a sensitive page's row shows its id only (#125)
MAX_LISTED = 5  # ids one finding names before "… 외 N" (broken references, duplicate holders)
SPEAKER = "speaker"  # the check key, present only when `[lint.speaker]` is set (#104)

_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n")
_PREVIEW_LENGTH = 40
# A top-level list item: a bullet or an ordered number at the very start of the line, then text.
_TOP_ITEM = re.compile(r"(?:[-*+]|[0-9]{1,9}[.)])[ \t]+(?P<text>\S.*)")
_EMPHASIS = "*_"  # set aside before the marker comparison: `**사용자(…)**:` reads as `사용자(…)**:`
_THEMATIC_BREAK = "*-_ \t"  # `* * *` is a rule, not an item


@dataclass(frozen=True, slots=True)
class LintPage:
    """One live page as the checks see it."""

    id: str
    title: str
    body: str
    kind: str | None
    summary: str | None
    updated_at: datetime
    recent_revisions: int  # revisions added within REWRITE_WINDOW before `LintInput.now`
    parent: str | None = None  # the parent page's id (#65)


@dataclass(frozen=True, slots=True)
class SpeakerRule:
    """`[lint.speaker]` (#104): which pages are decision logs, and which line starts mark a speaker.
    A page is covered when it passes every filter that is set — a title prefix, a kind."""

    markers: tuple[str, ...]
    title_prefixes: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()

    def covers(self, page: LintPage) -> bool:
        if self.title_prefixes and not page.title.startswith(self.title_prefixes):
            return False
        return not self.kinds or page.kind in self.kinds


@dataclass(frozen=True, slots=True)
class SpeakerInput:
    rule: SpeakerRule
    since: date  # the day lines start to count (company time) — shown in the report
    before: Mapping[str, str]  # covered page id → its body in its last revision before `since`
    # (no entry: the page had no revision before `since`, so every line in it is new)


@dataclass(frozen=True, slots=True)
class LintInput:
    pages: Sequence[LintPage]
    objects: Mapping[str, bool]  # every W-/T- object id → retracted
    now: datetime
    home: str | None = None  # Atrium's own origin — its absolute URLs name objects (#67)
    map_page: str | None = None  # `[lint] map_page` — the map check runs only when set (#95)
    speaker: SpeakerInput | None = None  # `[lint.speaker]` — the speaker check runs only when set
    sensitive: frozenset[str] = frozenset()  # every sensitive page and task id (ADR-021)
    sensitive_roots: frozenset[str] = frozenset()  # marked pages with nothing sensitive above


@dataclass(frozen=True, slots=True)
class Finding:
    page_id: str
    title: str
    value: str
    bare: str | None = None  # `value` without text from the page, when it holds some (#125)


@dataclass(frozen=True, slots=True)
class CheckResult:
    key: str
    findings: list[Finding] = field(default_factory=list)


CHECK_KEYS = (
    "size",
    "cut",
    "broken_ref",
    "orphan",
    "stale_status",
    "rewrites",
    "duplicate",
    "unclassified",
    SENSITIVE_REF,
)


def size_limit(kind: str | None) -> int:
    return SIZE_LIMITS.get(kind or "", DEFAULT_SIZE_LIMIT)


def _number(page_id: str) -> tuple[str, int]:
    prefix, _, n = page_id.partition("-")
    return prefix, int(n) if n.isdigit() else 0


def _sorted(pages: Sequence[LintPage]) -> list[LintPage]:
    return sorted(pages, key=lambda p: _number(p.id))


@dataclass(frozen=True, slots=True)
class SizeOver:
    """A body over its kind's size budget: its length, the budget and the kind (None: none)."""

    length: int
    limit: int
    kind: str | None


def size_over(body: str, kind: str | None) -> SizeOver | None:
    """The `size` rule for one body — None within the budget. Length is in characters (code
    points, `len`); the MCP write answers use the same rule (`size_warning` — #185)."""
    limit = size_limit(kind)
    return SizeOver(len(body), limit, kind) if len(body) > limit else None


def check_size(pages: Sequence[LintPage]) -> list[Finding]:
    found = []
    for page in pages:
        over = size_over(page.body, page.kind)
        if over is not None:
            detail = f"{over.length:,}자 > {over.limit:,} ({over.kind or '미분류'})"
            found.append(Finding(page.id, page.title, detail))
    return found


def check_cut(pages: Sequence[LintPage]) -> list[Finding]:
    return [
        Finding(page.id, page.title, f"{len(page.body):,}자 > {GET_CUT_LENGTH:,}")
        for page in pages
        if len(page.body) > GET_CUT_LENGTH
    ]


def listed(items: Sequence[str]) -> str:
    """The first `MAX_LISTED` items, then `… 외 N` for the rest."""
    shown = ", ".join(items[:MAX_LISTED])
    rest = len(items) - MAX_LISTED
    return f"{shown} … 외 {rest}" if rest > 0 else shown


def _broken(body: str, objects: Mapping[str, bool], home: str | None) -> list[str]:
    """`W-3 (없음)` · `T-4 (철회됨)` for each reference in `body` that is broken."""
    broken = []
    for ref in references(body, home):
        if ref not in objects:
            broken.append(f"{ref} (없음)")
        elif objects[ref]:
            broken.append(f"{ref} (철회됨)")
    return broken


def check_broken_refs(
    pages: Sequence[LintPage], objects: Mapping[str, bool], home: str | None = None
) -> list[Finding]:
    found = []
    for page in pages:
        broken = _broken(page.body, objects, home)
        if broken:
            found.append(Finding(page.id, page.title, listed(broken)))
    return found


def check_orphans(pages: Sequence[LintPage], objects: Mapping[str, bool]) -> list[Finding]:
    """Live pages under a retracted parent, or under a parent that names no page."""
    found = []
    for page in pages:
        if page.parent is None:
            continue
        if page.parent not in objects:
            found.append(Finding(page.id, page.title, f"{page.parent} (없음)"))
        elif objects[page.parent]:
            found.append(Finding(page.id, page.title, f"{page.parent} (철회됨)"))
    return found


def check_stale_status(pages: Sequence[LintPage], now: datetime) -> list[Finding]:
    found = []
    for page in pages:
        idle = now - page.updated_at
        if page.kind == STATUS and idle > STALE_STATUS_AFTER:
            when = page.updated_at.date().isoformat()
            found.append(Finding(page.id, page.title, f"{when} ({idle.days}일 전)"))
    return found


def check_rewrites(pages: Sequence[LintPage]) -> list[Finding]:
    days = REWRITE_WINDOW.days
    return [
        Finding(page.id, page.title, f"최근 {days}일 {page.recent_revisions}회")
        for page in pages
        if page.recent_revisions > REWRITE_LIMIT
    ]


def paragraphs(body: str) -> set[str]:
    """The body's paragraphs long enough to compare, whitespace collapsed."""
    blocks = (" ".join(block.split()) for block in _PARAGRAPH_BREAK.split(body))
    return {block for block in blocks if len(block) >= DUPLICATE_MIN_LENGTH}


def check_duplicates(pages: Sequence[LintPage]) -> list[Finding]:
    holders: dict[str, list[LintPage]] = defaultdict(list)
    for page in pages:
        for paragraph in paragraphs(page.body):
            holders[paragraph].append(page)
    found = []
    for paragraph, held in holders.items():
        if len(held) < 2:
            continue
        preview = paragraph[:_PREVIEW_LENGTH].rstrip()
        for page in held:
            others = listed([p.id for p in held if p is not page])
            shown = f"{others}에도 있음"
            found.append(Finding(page.id, page.title, f'{shown}: "{preview}…"', shown))
    return sorted(found, key=lambda f: (_number(f.page_id), f.value))


def check_unclassified(pages: Sequence[LintPage]) -> list[Finding]:
    found = []
    for page in pages:
        missing = [name for name in ("kind", "summary") if not (getattr(page, name) or "").strip()]
        if missing:
            found.append(
                Finding(page.id, page.title, " · ".join(f"{name} 없음" for name in missing))
            )
    return found


def check_sensitive_refs(
    pages: Sequence[LintPage],
    sensitive: frozenset[str],
    roots: frozenset[str],
    home: str | None = None,
) -> list[Finding]:
    """Pages that are not sensitive naming a sensitive page other than a marked root — the named
    pages by id, in id order."""
    found = []
    for page in pages:
        if page.id in sensitive:
            continue
        named = [
            ref
            for ref in references(page.body, home)
            if ref.startswith("W-") and ref in sensitive and ref not in roots
        ]
        if named:
            found.append(Finding(page.id, page.title, listed(named)))
    return found


def hide_sensitive(results: Sequence[CheckResult], sensitive: frozenset[str]) -> list[CheckResult]:
    """Every row about a sensitive page by its id only — no title, no text from its body."""
    return [
        CheckResult(
            result.key,
            [_bare(found) if found.page_id in sensitive else found for found in result.findings],
        )
        for result in results
    ]


def _bare(found: Finding) -> Finding:
    return Finding(found.page_id, HIDDEN_TITLE, found.bare or found.value)


def check_map(
    map_page: str,
    pages: Sequence[LintPage],
    objects: Mapping[str, bool],
    now: datetime,
    home: str | None = None,
) -> list[Finding]:
    """The map page (#95): missing or retracted; else one row per broken reference in its body,
    then one row when it has not changed for more than `MAP_STALE_AFTER`."""
    found = next((page for page in pages if page.id == map_page), None)
    if found is None:
        state = "철회됨" if objects.get(map_page) else "없음"
        return [Finding(map_page, "—", f"지도 페이지 {state}")]  # no title to show
    rows = [Finding(found.id, found.title, ref) for ref in _broken(found.body, objects, home)]
    idle = now - found.updated_at
    if idle > MAP_STALE_AFTER:
        when = found.updated_at.date().isoformat()
        rows.append(Finding(found.id, found.title, f"마지막 갱신 {when} ({idle.days}일 전)"))
    return rows


def decision_lines(body: str) -> list[str]:
    """The text of every top-level list item in `body`, in order, whitespace collapsed."""
    found = []
    for line, fenced in fence_lines(body):
        item = None if fenced else _TOP_ITEM.fullmatch(line.rstrip())
        if item is not None and item["text"].strip(_THEMATIC_BREAK):
            found.append(" ".join(item["text"].split()))
    return found


def added_lines(before: Sequence[str], now: Sequence[str]) -> list[str]:
    """The lines of `now` that `before` does not account for, counting repeats, in `now`'s order."""
    left = Counter(before)
    added = []
    for line in now:
        if left[line] > 0:
            left[line] -= 1
        else:
            added.append(line)
    return added


def marked(line: str, markers: Sequence[str]) -> bool:
    return line.lstrip(_EMPHASIS).startswith(tuple(markers))


def speaker_pages(pages: Sequence[LintPage], rule: SpeakerRule) -> list[LintPage]:
    return [page for page in pages if rule.covers(page)]


def check_speaker(pages: Sequence[LintPage], speaker: SpeakerInput) -> list[Finding]:
    """One row per covered page with unmarked decision lines added since `speaker.since`: the count
    and the start of the first one — never a whole line."""
    found = []
    for page in speaker_pages(pages, speaker.rule):
        before = decision_lines(speaker.before.get(page.id, ""))
        added = added_lines(before, decision_lines(page.body))
        unmarked = [line for line in added if not marked(line, speaker.rule.markers)]
        if unmarked:
            preview = unmarked[0][:_PREVIEW_LENGTH].rstrip()
            count = f"{len(unmarked)}줄"
            found.append(Finding(page.id, page.title, f'{count} · 첫 줄 "{preview}…"', count))
    return found


def run_checks(given: LintInput) -> list[CheckResult]:
    """Every check over the live pages, in `CHECK_KEYS` order, findings in page-id order — then
    the map check when `given.map_page` is set and the speaker check when `given.speaker` is."""
    pages = _sorted(given.pages)
    results = {
        "size": check_size(pages),
        "cut": check_cut(pages),
        "broken_ref": check_broken_refs(pages, given.objects, given.home),
        "orphan": check_orphans(pages, given.objects),
        "stale_status": check_stale_status(pages, given.now),
        "rewrites": check_rewrites(pages),
        "duplicate": check_duplicates(pages),
        "unclassified": check_unclassified(pages),
        SENSITIVE_REF: check_sensitive_refs(
            pages, given.sensitive, given.sensitive_roots, given.home
        ),
    }
    checked = [CheckResult(key, results[key]) for key in CHECK_KEYS]
    if given.map_page is not None:
        found = check_map(given.map_page, pages, given.objects, given.now, given.home)
        checked.append(CheckResult(MAP, found))
    if given.speaker is not None:
        checked.append(CheckResult(SPEAKER, check_speaker(pages, given.speaker)))
    return checked
