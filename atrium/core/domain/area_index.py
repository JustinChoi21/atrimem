"""Area index pages (#94) — the child pages of one parent page, as one markdown list.

An AI looking for a page starts at the map, goes to the area's index, and from there to the page it
needs. The index lists the parent's live child pages, one line each — `[title](/pages/W-n)` · kind ·
summary — and their children one level deeper, indented (`INDEX_DEPTH`). The summary doubles as
"read this when …" (the recording rules' bold summary); a page without one shows `(요약 없음)`. A
page at the last level that has children of its own says how many (`하위 N개`). Siblings read by
title, as everywhere in the page tree (#65); retracted pages are not here (the caller passes live
pages only), so neither are their children.

The links use the site path `/pages/W-n`, so the relation `mentions` follows them (#66) like any
body reference. The body starts with a bold summary line and a marker line that says it is
generated and when; `same_content` compares two bodies without that time, so a run that finds the
same tree writes nothing.

Sensitive pages (ADR-021 · #125): every connection may read an index page that is not itself
sensitive, so the caller passes the sensitive pages as `hidden` for such a page — they get no line
and no count (`하위 N개` included), and a sensitive area parent is named by its id only. An index
page that is itself sensitive lists them.

`is_generated` tells an index body from a page people wrote: only an empty body or one with the
marker line in its head (under the summary line) may be overwritten (#94 review — a config typo
must not replace a hand-written page).
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

INDEX_DEPTH = 2  # children, and their children indented one step
INDENT = "  "
MAX_SUMMARY_LENGTH = 160  # one line per page; a longer summary is cut with `…`
NO_SUMMARY = "(요약 없음)"
NO_KIND = "(종류 없음)"
MARKER_HEAD_LINES = 3  # the marker sits under the summary line and one blank line
MARKER = "> 자동 생성 — 손으로 고치지 말 것 · `atrium index` · 만든 시각 "
_MARKER_LINE = re.compile(rf"^{re.escape(MARKER)}.*$", re.MULTILINE)
_LINK_TEXT = str.maketrans({"[": "\\[", "]": "\\]"})


@dataclass(frozen=True, slots=True)
class TreePage:
    id: str
    title: str
    kind: str | None
    summary: str | None
    parent: str | None


@dataclass(frozen=True, slots=True)
class AreaIndex:
    parent: str
    listed: int  # pages on the index
    without_summary: int  # of them, how many show `(요약 없음)`
    body: str


def stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def _one_line(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _sort_key(page: TreePage) -> tuple[str, int]:
    """By title, as siblings read (#65); the page number breaks a tie."""
    number = page.id.partition("-")[2]
    return page.title.casefold(), int(number) if number.isdigit() else 0


def children_of(
    pages: Iterable[TreePage], skip: frozenset[str] = frozenset()
) -> dict[str, list[TreePage]]:
    """Parent id → its pages in sibling order, leaving out `skip` (the index page itself)."""
    found: dict[str, list[TreePage]] = {}
    for page in pages:
        if page.parent is not None and page.id not in skip:
            found.setdefault(page.parent, []).append(page)
    return {parent: sorted(kids, key=_sort_key) for parent, kids in found.items()}


def _line(page: TreePage, level: int, more: int) -> str:
    title = _one_line(page.title, MAX_SUMMARY_LENGTH).translate(_LINK_TEXT) or page.id
    summary = _one_line(page.summary or "", MAX_SUMMARY_LENGTH) or NO_SUMMARY
    line = f"{INDENT * level}- [{title}](/pages/{page.id}) · {page.kind or NO_KIND} · {summary}"
    return line + (f" · 하위 {more}개" if more else "")


def _listed(
    parent: str, tree: Mapping[str, list[TreePage]], level: int
) -> list[tuple[int, TreePage]]:
    """(level, page) for the area's pages in reading order, down to `INDEX_DEPTH` levels."""
    listed: list[tuple[int, TreePage]] = []
    for page in tree.get(parent, []):
        listed.append((level, page))
        if level + 1 < INDEX_DEPTH:
            listed += _listed(page.id, tree, level + 1)
    return listed


def build_index(
    parent: TreePage,
    pages: Iterable[TreePage],
    index_page: str,
    now: datetime,
    hidden: frozenset[str] = frozenset(),
) -> AreaIndex:
    """The index body of `parent`'s area, written into `index_page` (left out of its own list).
    The pages in `hidden` are not there at all — no line, no count (#125); a hidden `parent` is
    named by its id only."""
    tree = children_of(pages, frozenset({index_page}) | hidden)
    listed = _listed(parent.id, tree, 0)
    last = INDEX_DEPTH - 1
    lines = [_line(p, n, len(tree.get(p.id, [])) if n == last else 0) for n, p in listed]
    missing = sum(not _one_line(p.summary or "", MAX_SUMMARY_LENGTH) for _, p in listed)
    shown = "" if parent.id in hidden else parent.title
    title = _one_line(shown, MAX_SUMMARY_LENGTH).translate(_LINK_TEXT) or parent.id
    head = [
        f"**요약:** [{title}](/pages/{parent.id}) 아래 페이지 {len(lines)}개의 색인. "
        "줄마다 제목 · 종류 · 언제 읽을지(요약) — 여기서 필요한 페이지를 골라 읽는다.",
        "",
        MARKER + stamp(now),
        "",
    ]
    body = "\n".join([*head, *(lines or ["하위 페이지 없음."])]) + "\n"
    return AreaIndex(parent.id, len(lines), missing, body)


def same_content(current: str, generated: str) -> bool:
    """True when the two bodies differ at most in the marker line's time."""
    return _MARKER_LINE.sub(MARKER, current) == _MARKER_LINE.sub(MARKER, generated)


def is_generated(body: str) -> bool:
    """True for an empty body or an index this module wrote (the marker line in its head)."""
    if not body.strip():
        return True
    return any(line.startswith(MARKER) for line in body.splitlines()[:MARKER_HEAD_LINES])
