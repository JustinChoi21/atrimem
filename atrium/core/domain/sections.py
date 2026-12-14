"""Markdown headings and sections — pure functions over a page body (#53 · #54).

A heading is an ATX line (`#` … `######`, up to three leading spaces, then a space or the end of
the line); lines inside fenced code blocks (``` or ~~~) are never headings. A section runs from its
heading line to just before the next heading of the same or a higher level (fewer `#`), or to the
end of the text — so it holds its sub-headings. Positions are character offsets into the text.

`get` (MCP) reads one section with these; `edit_page` replaces one with the same spans.
"""

import re
from dataclasses import dataclass

# Only the `#` prefix is a pattern: the rest of the line is cut by `_heading_words`, so a long line
# of spaces costs linear time (2026-12-12 audit C1 — the one-pattern form was cubic).
_HEADING = re.compile(r" {0,3}(#{1,6})(?=[ \t]|$)")
_BLANKS = " \t"
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# A line ends at `\n`, `\r\n` or `\r` only — not at the other breaks `str.splitlines` knows
# (`\x0c` · `\x85` · U+2028 …), so a heading is never found in the middle of a line.
_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")


@dataclass(frozen=True, slots=True)
class Heading:
    level: int  # 1 for `#` … 6 for `######`
    text: str  # the heading's words, surrounding whitespace removed
    start: int  # offset of the heading line's first character


def _heading_words(rest: str) -> str:
    """A heading's words from what follows its `#` run: blanks around them and an optional closing
    run of `#` (after a blank) removed — `## Plan ##` reads `Plan`, `# C#` keeps its `#`."""
    words = rest.strip(_BLANKS)
    closing = words.rstrip("#")
    if closing != words and closing and closing[-1] in _BLANKS:
        return closing.rstrip(_BLANKS)
    return words


def _line_text(line: str) -> str:
    return line.rstrip("\r\n")


def _fence_closes(opening: str, line: str) -> bool:
    """Whether `line` closes a fence opened by `opening` (same character, at least as long)."""
    found = _FENCE.match(line)
    if found is None:
        return False
    marker = found.group(1)
    rest = line[found.end() :].strip()
    return marker[0] == opening[0] and len(marker) >= len(opening) and not rest


def text_lines(text: str) -> list[str]:
    """The lines of `text`, line breaks removed — split at `\n`, `\r\n` and `\r` only."""
    return [_line_text(raw) for raw in _LINE.findall(text)]


def fence_blocks(text: str) -> list[tuple[int, int]]:
    """Each fenced code block of `text` as `(opening, closing)` line indexes (`text_lines`) — the
    closing index is `len(lines)` when the fence never closes (it runs to the end). The console
    renderer draws these as code; `fence_lines` and so references, lint and mentions skip them."""
    found: list[tuple[int, int]] = []
    fence: str | None = None
    opening = 0
    lines = text_lines(text)
    for index, line in enumerate(lines):
        if fence is not None:
            if _fence_closes(fence, line):
                found.append((opening, index))
                fence = None
        elif (opened := _FENCE.match(line)) is not None:
            fence, opening = opened.group(1), index
    if fence is not None:
        found.append((opening, len(lines)))
    return found


def fence_lines(text: str) -> list[tuple[str, bool]]:
    """Each line of `text` (line break removed) and whether it belongs to a fenced code block —
    the opening and closing fence lines included."""
    inside: set[int] = set()
    for opening, closing in fence_blocks(text):
        inside.update(range(opening, closing + 1))
    return [(line, index in inside) for index, line in enumerate(text_lines(text))]


def headings(text: str) -> list[Heading]:
    """Every heading in `text`, in order — none from inside fenced code blocks."""
    found: list[Heading] = []
    fence: str | None = None
    position = 0
    for raw in _LINE.findall(text):
        line = _line_text(raw)
        if fence is not None:
            if _fence_closes(fence, line):
                fence = None
        elif (opened := _FENCE.match(line)) is not None:
            fence = opened.group(1)
        elif (heading := _HEADING.match(line)) is not None:
            words = _heading_words(line[heading.end() :]).strip()
            found.append(Heading(len(heading.group(1)), words, position))
        position += len(raw)
    return found


def starts_with_heading(text: str) -> bool:
    """Whether the first line of `text` that is not blank (whitespace only) is a heading — what a
    whole new section starts with."""
    lines = _LINE.findall(text)
    start = 0
    for raw in lines:
        if _line_text(raw).strip():
            break
        start += len(raw)
    found = headings(text)
    return bool(found) and found[0].start == start


def section_span(text: str, title: str) -> tuple[int, int] | None:
    """`(start, end)` of the first section whose heading reads `title` (whitespace around either
    ignored, case kept) — None when no heading reads so."""
    wanted = title.strip()
    found = headings(text)
    for index, heading in enumerate(found):
        if heading.text != wanted:
            continue
        end = next(
            (later.start for later in found[index + 1 :] if later.level <= heading.level),
            len(text),
        )
        return heading.start, end
    return None
