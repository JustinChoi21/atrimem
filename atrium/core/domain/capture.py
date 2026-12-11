"""What a captured note becomes (ADR-022 · REQ-113) — pure functions, no I/O.

`POST /capture` takes a note as it was typed or shared, and the server never rewrites it or asks an
AI about it (ADR-004). The page it saves is made from the note by fixed rules:

- title: the prefix (`[Note] ` · `[메모] ` — the capturing member's language) and the first
  `TITLE_CHARS` characters of the note's first line that is not blank;
- summary: the first `SUMMARY_CHARS` characters of that line, so the page is never unclassified;
- body: the note unchanged, then the link on its own paragraph, then one footer line
  (`Captured: <source> · <time>`).
"""

import re
import unicodedata
from dataclasses import dataclass

TITLE_CHARS = 60
SUMMARY_CHARS = 200  # the page summary's maximum length (atrium/core/registry/types/page.toml)
URL_MAX_LENGTH = 2000
KEY_MAX_LENGTH = 200  # as the MCP tools' `idempotency_key`
_URL = re.compile(r"https?://[^\s]+", re.IGNORECASE)
_SOURCE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
PARAGRAPH = "\n\n"
FORMAT_CATEGORY = "Cf"  # zero-width and other invisible format characters (U+200B · U+FEFF …)


@dataclass(frozen=True, slots=True)
class Note:
    """One capture as received, already checked (`note_problem`)."""

    text: str
    url: str | None = None
    source: str | None = None


@dataclass(frozen=True, slots=True)
class NotePage:
    """The page fields a note is saved as."""

    title: str
    summary: str
    body: str


def note_problem(note: Note) -> str | None:
    """The field that is not acceptable (`text` · `url` · `source`), or None."""
    if not visible(note.text):
        return "text"
    if note.url is not None and (len(note.url) > URL_MAX_LENGTH or not _URL.fullmatch(note.url)):
        return "url"
    if note.source is not None and not _SOURCE.fullmatch(note.source):
        return "source"
    return None


def visible(text: str) -> str:
    """`text` without format characters and the spaces around it — "" when nothing shows."""
    kept = "".join(c for c in text if unicodedata.category(c) != FORMAT_CATEGORY)
    return kept.strip()


def first_line(text: str) -> str:
    """The first line of `text` that shows something (not only spaces or format characters), with
    the spaces and format characters around it removed. Cut by code points (`TITLE_CHARS`)."""
    for line in text.splitlines():
        if visible(line):
            return _trimmed(line)
    return ""


def _trimmed(line: str) -> str:
    """`line` without spaces or format characters at either end — those inside stay."""
    edge = 0
    while edge < len(line) and (line[edge].isspace() or _is_format(line[edge])):
        edge += 1
    end = len(line)
    while end > edge and (line[end - 1].isspace() or _is_format(line[end - 1])):
        end -= 1
    return line[edge:end]


def _is_format(char: str) -> bool:
    return unicodedata.category(char) == FORMAT_CATEGORY


def after_paragraph(body: str, part: str) -> str:
    """`part` after a blank line — the text before it stays exactly as it was."""
    if body.endswith(PARAGRAPH):
        return body + part
    return body + ("\n" if body.endswith("\n") else PARAGRAPH) + part


def note_page(note: Note, prefix: str, footer: str) -> NotePage:
    """The page for `note`: `prefix` starts the title, `footer` is the body's last line."""
    line = first_line(note.text)
    body = note.text
    if note.url is not None:
        body = after_paragraph(body, note.url)
    return NotePage(
        title=prefix + line[:TITLE_CHARS],
        summary=line[:SUMMARY_CHARS],
        body=after_paragraph(body, footer),
    )
