"""Splitting a body too long for one page into child pages (#82 · ADR-019 Amendment 2026-11-23).

A page body holds at most `BODY_MAX_LENGTH` characters. Applying an import splits a longer one: the
text is cut before each level-2 heading (`##`); a piece still too long is cut before its level-3
headings (`###`), and one still too long at its blank lines (paragraphs), never inside fenced code.
A paragraph longer than a part is cut at the last line break (or space) that fits, as a last resort
— moved before a link placeholder or a fenced code block it would fall inside (#82).
Neighbouring pieces are then packed into parts of at most `PART_MAX_LENGTH` characters, in order.

The text before the first heading of the level the cut starts at — the preamble — stays on the page
itself when it is short enough (`HEAD_MAX_LENGTH`); the page then lists its parts after it
(atrium/core/domain/import_apply.py). Nothing is lost or reordered: `head + "".join(parts) == body`.
"""

import re
from dataclasses import dataclass
from itertools import pairwise

from atrium.core.domain.import_bundle import LINK
from atrium.core.domain.import_plan import BODY_MAX_LENGTH
from atrium.core.domain.sections import fence_blocks, fence_lines, headings

# Room for a rendered link (`/pages/W-n` instead of `atrium-import:<key>`) to grow a part a little.
PART_MAX_LENGTH = BODY_MAX_LENGTH - 2_000
HEAD_MAX_LENGTH = BODY_MAX_LENGTH // 2  # the rest of the page is the list of its parts
SPLIT_LEVELS = (2, 3)
_RAW_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")  # as atrium/core/domain/sections.py


@dataclass(frozen=True, slots=True)
class Split:
    head: str  # what stays on the page, before its list of parts ("" when nothing)
    parts: tuple[str, ...]  # each part's text, in order


def needs_split(body: str) -> bool:
    return len(body) > BODY_MAX_LENGTH


def _at_headings(text: str, level: int) -> list[str]:
    """`text` cut before every heading of `level` (outside fenced code); the first piece is the
    text before the first such heading, left out when empty."""
    starts = [h.start for h in headings(text) if h.level == level]
    bounds = [0, *starts, len(text)]
    pieces = [text[a:b] for a, b in pairwise(bounds)]
    return [piece for piece in pieces if piece]


def _paragraphs(text: str) -> list[str]:
    """`text` cut after each blank line outside fenced code — every line kept, in order."""
    pieces: list[str] = []
    current = ""
    for raw, (line, in_fence) in zip(_RAW_LINE.findall(text), fence_lines(text), strict=True):
        current += raw
        if not in_fence and not line.strip():
            pieces.append(current)
            current = ""
    if current:
        pieces.append(current)
    return pieces


def _kept_whole(text: str) -> list[tuple[int, int]]:
    """`(start, end)` of what a cut must not fall inside: fenced code blocks and link
    placeholders outside them, in order."""
    lines = _RAW_LINE.findall(text)
    offsets = [0]
    for raw in lines:
        offsets.append(offsets[-1] + len(raw))
    fences = [(offsets[a], offsets[min(b + 1, len(lines))]) for a, b in fence_blocks(text)]
    links = [
        (m.start(), m.end())
        for m in LINK.finditer(text)
        if not any(a <= m.start() < b for a, b in fences)
    ]
    return sorted(fences + links)


def _safe(cut: int, spans: list[tuple[int, int]], limit: int) -> int:
    """`cut` moved before the span it falls inside — or after it when the span starts the text
    and fits in `limit`; a longer one is cut where it is (nothing else fits)."""
    for start, end in spans:
        if start < cut < end:
            if start > 0:
                return start
            return end if end <= limit else cut
    return cut


def _hard_cut(text: str, limit: int) -> list[str]:
    """A piece longer than `limit`, cut at the last line break (else space) that fits — never
    inside a link placeholder or a fenced code block when it can be helped."""
    pieces: list[str] = []
    while len(text) > limit:
        window = text[:limit]
        at = max(window.rfind("\n"), window.rfind(" "))
        cut = _safe(at + 1 if at > 0 else limit, _kept_whole(text), limit)
        pieces.append(text[:cut])
        text = text[cut:]
    return [*pieces, text] if text else pieces


def _pieces(text: str, limit: int, level_index: int = 0) -> list[str]:
    """`text` as pieces of at most `limit` characters: headings first, then paragraphs."""
    if len(text) <= limit:
        return [text]
    if level_index < len(SPLIT_LEVELS):
        cut = _at_headings(text, SPLIT_LEVELS[level_index])
        if len(cut) == 1:
            return _pieces(text, limit, level_index + 1)
        return [p for piece in cut for p in _pieces(piece, limit, level_index + 1)]
    found: list[str] = []
    for paragraph in _paragraphs(text):
        found += _hard_cut(paragraph, limit)
    return found


def _packed(pieces: list[str], limit: int) -> list[str]:
    """Neighbouring pieces joined while they fit in `limit`."""
    parts: list[str] = []
    for piece in pieces:
        if parts and len(parts[-1]) + len(piece) <= limit:
            parts[-1] += piece
        else:
            parts.append(piece)
    return parts


def _head(body: str) -> tuple[str, str]:
    """(preamble kept on the page, the rest): the text before the first `##` (or `###`) heading
    when it is short enough, else nothing."""
    for level in SPLIT_LEVELS:
        found = [h for h in headings(body) if h.level == level]
        if found:
            start = found[0].start
            if start > 0 and len(body[:start]) <= HEAD_MAX_LENGTH:
                return body[:start], body[start:]
            return "", body
    return "", body


def split_body(body: str) -> Split:
    """The page's head and its parts — call it on a body that `needs_split`."""
    head, rest = _head(body)
    return Split(head, tuple(_packed(_pieces(rest, PART_MAX_LENGTH), PART_MAX_LENGTH)))


def part_title(page_title: str, part: str, n: int, limit: int) -> str:
    """A part's title: its first heading's words, else "<page title> (part n)" — at most `limit`."""
    found = headings(part)
    words = found[0].text if found else ""
    title = words or f"{page_title} (part {n})"
    return title if len(title) <= limit else title[: limit - 1].rstrip() + "…"
