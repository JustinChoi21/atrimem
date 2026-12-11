"""Read-only project docs in the console (SCR-095 · REQ-087 · issue #49) — stdlib only.

With `[docs] enabled = true` the console shows three folders of the server checkout's `docs/`: the
dashboard pages (`derived/` — html · css · svg · png, sent inert: the console's docs list links
each page, and its scripts never run on the console origin, issue 198) and the canonical
documents (`official/` · `decisions/` — markdown drawn inside the console).

Nothing outside those three folders can ever be sent. A request path is refused (None) when any
part is empty, `.` or `..`, hidden (`.name`) or a draft folder; when it has a backslash or a NUL;
when its extension is not on the allow list; when the file or any folder on the way is a symbolic
link; or when the resolved real path is not inside the folder's resolved real path.
"""

import html
import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from atrium.app.web.markdown import render as render_markdown

DERIVED = "derived"
OFFICIAL = "official"
DECISIONS = "decisions"
RENDERED = (OFFICIAL, DECISIONS)  # markdown folders drawn in the console
DOCS_PATH = "/docs"
HUB_INDEX = "index.html"
MARKDOWN = ".md"
# The dashboard's file types and how they are sent (issue #49). Scripts are not on the list: the
# hub's `.js` works only from `file://`, never from the console's origin (issue 198).
DERIVED_TYPES: Mapping[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
PAGE_SUFFIX = ".html"
SKIPPED_PARTS = frozenset({"drafts", "_local"})  # never committed — may hold unreviewed captures
MAX_DOC_BYTES = 2 * 1024 * 1024  # far above the largest document; a guard, not a format rule
_TITLE = re.compile(r"#{1,2}\s+(.+?)\s*#*\s*$")
TITLE_SEARCH_LINES = 8  # a title is the first heading within this many opening lines
PAGE_HEAD_BYTES = 4096  # a dashboard page's `<title>` is in its head, near the top
_HTML_TITLE = re.compile(r"<title[^>]*>([^<]*)</title>", re.IGNORECASE)
_FENCE = "```"
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:", re.IGNORECASE)
# A line that starts its own block (heading · list item · quote · table row · fence · rule) …
_BLOCK_START = re.compile(r"#{1,6}\s|[-*+]\s|\d{1,9}[.)]\s|>|\||```|(?:[-*_]\s*){3,}$")
# … and one that the next line never continues (heading · table row · fence · rule).
_CLOSED_LINE = re.compile(r"#{1,6}\s|\||```|(?:[-*_]\s*){3,}$")


@dataclass(frozen=True, slots=True)
class DocFile:
    body: bytes
    media_type: str


@dataclass(frozen=True, slots=True)
class DocEntry:
    folder: str
    name: str  # file name, e.g. "SCREENS.md"
    title: str  # its first `# ` heading, or the name

    @property
    def path(self) -> str:
        return f"{DOCS_PATH}/{self.folder}/{self.name}"


@dataclass(frozen=True, slots=True)
class Doc:
    entry: DocEntry
    text: str  # markdown without its title line


def _safe_parts(relative: str) -> tuple[str, ...] | None:
    if not relative or "\\" in relative or "\x00" in relative or relative.startswith("/"):
        return None
    parts = tuple(relative.split("/"))
    for part in parts:
        if part in ("", ".", "..") or part.startswith(".") or part in SKIPPED_PARTS:
            return None
    return parts


def _no_links_on_the_way(base: Path, parts: tuple[str, ...]) -> bool:
    current = base
    if current.is_symlink():
        return False
    for part in parts:
        current = current / part
        if current.is_symlink():
            return False
    return True


class DocsLibrary:
    """The three doc folders under `root` (the checkout's `docs/`)."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def locate(self, folder: str, relative: str, allowed: frozenset[str]) -> Path | None:
        """The real file for `relative` inside `folder`, or None when it may not be sent."""
        if folder not in (DERIVED, *RENDERED):
            return None
        parts = _safe_parts(relative)
        if parts is None or posixpath.splitext(parts[-1])[1].lower() not in allowed:
            return None
        base = self.root / folder
        if self.root.is_symlink() or not _no_links_on_the_way(base, parts):
            return None
        try:
            real_base = base.resolve(strict=True)
            real = base.joinpath(*parts).resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        if not real.is_relative_to(real_base) or not real.is_file():
            return None
        return real

    def asset(self, relative: str) -> DocFile | None:
        """A dashboard file (`/docs/derived/<relative>`)."""
        found = self.locate(DERIVED, relative, frozenset(DERIVED_TYPES))
        if found is None:
            return None
        try:
            body = found.read_bytes()
        except OSError:
            return None
        return DocFile(body, DERIVED_TYPES[found.suffix.lower()])

    def dashboard_pages(self) -> tuple[DocEntry, ...]:
        """The dashboard's pages (`derived/*.html` but the script hub), by name, titled by their
        `<title>` — the console lists them in place of the hub (issue 198)."""
        base = self.root / DERIVED
        if not base.is_dir():
            return ()
        allowed = frozenset({PAGE_SUFFIX})
        found: list[DocEntry] = []
        for path in sorted(base.iterdir(), key=lambda p: p.name):
            if path.name == HUB_INDEX or self.locate(DERIVED, path.name, allowed) is None:
                continue
            found.append(DocEntry(DERIVED, path.name, _page_title(path) or path.name))
        return tuple(found)

    def doc(self, folder: str, name: str) -> Doc | None:
        """A canonical document (`/docs/official/<name>.md` · `/docs/decisions/<name>.md`)."""
        if folder not in RENDERED or "/" in name:
            return None
        found = self.locate(folder, name, frozenset({MARKDOWN}))
        if found is None:
            return None
        try:
            if found.stat().st_size > MAX_DOC_BYTES:
                return None
            text = found.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        title, body = _split_title(text)
        return Doc(DocEntry(folder, name, title or name), body)

    def entries(self, folder: str) -> tuple[DocEntry, ...]:
        """The documents of a rendered folder, by name — only the ones `doc` would show."""
        base = self.root / folder
        if folder not in RENDERED or not base.is_dir():
            return ()
        found: list[DocEntry] = []
        for path in sorted(base.iterdir(), key=lambda p: p.name):
            if self.locate(folder, path.name, frozenset({MARKDOWN})) is None:
                continue
            found.append(DocEntry(folder, path.name, _first_title(path) or path.name))
        return tuple(found)


def _title_at(lines: list[str]) -> tuple[int, str] | None:
    """The first heading in the opening lines — `# Title` for documents, `## ADR-n: …` after an
    ADR's summary quote."""
    for index, line in enumerate(lines[:TITLE_SEARCH_LINES]):
        if line.strip().startswith(_FENCE):
            return None
        if match := _TITLE.fullmatch(line.strip()):
            return index, match[1]
    return None


def _split_title(text: str) -> tuple[str | None, str]:
    """The title and the text without its line (the screen draws the title itself)."""
    lines = text.replace("\r\n", "\n").split("\n")
    found = _title_at(lines)
    if found is None:
        return None, "\n".join(lines)
    index, title = found
    return title, "\n".join(lines[:index] + lines[index + 1 :])


def _first_title(path: Path) -> str | None:
    try:
        with path.open(encoding="utf-8") as handle:
            lines = [handle.readline() for _ in range(TITLE_SEARCH_LINES)]
    except (OSError, UnicodeDecodeError):
        return None
    found = _title_at(lines)
    return found[1] if found else None


def _page_title(path: Path) -> str | None:
    try:
        with path.open("rb") as handle:
            head = handle.read(PAGE_HEAD_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None
    match = _HTML_TITLE.search(head)
    title = html.unescape(match[1]).strip() if match else ""
    return title or None


def doc_link(folder: str, target: str) -> str | None:
    """A relative link in `docs/<folder>/` as a console path — only into the three folders."""
    if not target or target.startswith(("/", "#")) or _SCHEME.match(target):
        return None
    path, hash_mark, fragment = target.partition("#")
    joined = posixpath.normpath(posixpath.join(f"{DOCS_PATH}/{folder}", path))
    for allowed in (DERIVED, *RENDERED):
        if joined.startswith(f"{DOCS_PATH}/{allowed}/"):
            return joined + (hash_mark + fragment)
    return None


def _relink(folder: str, line: str) -> str:
    def swap(match: re.Match[str]) -> str:
        target = doc_link(folder, match[2])
        return match[0] if target is None else f"[{match[1]}]({target})"

    return _LINK.sub(swap, line)


def _unwrap(lines: list[str]) -> list[str]:
    """Join hard-wrapped lines: the documents wrap at 100 columns, but the page-body renderer keeps
    every line break. A line that starts a block, or follows one that cannot go on, stays apart."""
    joined: list[str] = []
    in_fence = False
    for line in lines:
        stripped = line.strip()
        fence = stripped.startswith(_FENCE)
        previous = joined[-1].strip() if joined else ""
        can_join = (
            not in_fence
            and not fence
            and stripped
            and previous
            and not _BLOCK_START.match(stripped)
            and not _CLOSED_LINE.match(previous)
        )
        if can_join:
            joined[-1] = f"{joined[-1].rstrip()} {stripped}"
        else:
            joined.append(line)
        if fence:
            in_fence = not in_fence
    return joined


def render_doc(text: str, folder: str) -> str:
    """A document's HTML: the page-body markdown (`atrium/app/web/markdown.py` — everything escaped,
    pipe tables included, issue 116), plus joined hard wraps and relative links that stay inside the
    doc folders."""
    relinked: list[str] = []
    in_fence = False
    for line in _unwrap(text.replace("\r\n", "\n").split("\n")):
        if line.strip().startswith(_FENCE):
            in_fence = not in_fence
        relinked.append(line if in_fence else _relink(folder, line))
    return render_markdown("\n".join(relinked))
