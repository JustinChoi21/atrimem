"""Obsidian note text — front matter and wiki links (#83 · ADR-019). Pure: no file is read here.

Front matter is the YAML block between `---` lines at the top of a note. Only the subset notes use
is read: `key: value`, inline lists `[a, b]`, block lists (`- item`), quoted scalars, and literal or
folded blocks and nested maps (joined into one line). Anything else makes the block unreadable, and
the converter then keeps it in the body as it was.

A wiki link is `[[target#heading|shown]]` (`\\|` inside a table); `![[…]]` embeds. A target is
looked up among the vault's notes in this order, ignoring case as Obsidian does:

1. the exact path from the vault's top, for a target with a folder in it (`Projects/Alpha/plan`)
2. a path suffix (`Alpha/plan`, or a bare name `plan`) — when several notes match, the one in the
   linking note's own folder
3. steps 1 and 2 again without a first segment that is the vault's own folder name
   (`<vault>/Projects/Alpha/plan` — Obsidian takes both, #110)
4. the file name alone, for a path that matches nothing (`Old/place/plan` finds `plan`) — among
   several, those whose folders end most like the path written, then the linking note's folder
5. a note's front matter `aliases`

More than one match left is ambiguous; none is broken — unless the target names a file that is not
a note (`![[diagram.png]]`). A markdown link to a note (`[a](plan.md)`, `[a](<sub/my plan.md>)`)
is looked up relative to the linking note's folder first, then (unless it starts with `./` or
`../`) by the same order; a link out of the vault, to another file or with a scheme (`https:`) is
left alone. `rewrite_links` turns a link
that finds a page into the bundle's placeholder `[shown](atrium-import:<key>)` and leaves every
other one as it was; code — fenced, indented by four spaces or a tab, or inline — is left alone.
A converted link without a `#heading` that finds the page it is written in is also listed as a
self-link (`SELF`) — almost always a resolution mistake (#110); one to a heading is not.
"""

import posixpath
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from urllib.parse import quote, unquote

from atrium.core.domain.import_bundle import LINK_SCHEME, nfc
from atrium.core.domain.sections import fence_lines

FrontValue = str | tuple[str, ...]
NOTE, FILE, BROKEN, AMBIGUOUS, IN_PAGE, LEFT_OUT, SELF = (
    "note",
    "file",
    "broken",
    "ambiguous",
    "in_page",
    "left_out",
    "self",
)
NOTE_SUFFIX = ".md"
FRONT_OPEN = "---"
FRONT_CLOSE = ("---", "...")
_BLOCK_SCALARS = frozenset({"|", ">", "|-", ">-", "|+", ">+"})
_NULLS = frozenset({"", "~", "null", "Null", "NULL"})
_KEY_LINE = re.compile(r"(?P<key>[^\s#'\"\[\]{}:,-][^:]*?)[ \t]*:(?:[ \t]+(?P<value>.*))?")
_LIST_ITEM = re.compile(r"-(?:[ \t]+(?P<item>.*))?")
_COMMENT = re.compile(r"[ \t]+#.*$")
WIKILINK = re.compile(r"(?P<embed>!?)\[\[(?P<inner>[^\[\]\n]+?)\]\]")
MARKDOWN_LINK = re.compile(
    r"(?<!!)\[(?P<text>[^\[\]\n]*)\]\((?P<target><[^<>\n]+>|[^()\s<>]+)(?P<title>\s+\"[^\"\n]*\")?\)"
)
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
_LIST_ITEM_LINE = re.compile(r"[ \t]*(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
CODE_INDENT = 4  # columns that make an indented code block (CommonMark)
TAB_WIDTH = 4
_INLINE_CODE = re.compile(r"(`+)(?:.+?)\1")
# One line with its line break — the line rule of atrium/core/domain/sections.py, so it pairs with
# `fence_lines` line for line.
_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")


class _Unreadable(ValueError):
    """The front matter uses YAML this reader does not take."""


# --- front matter ---


def split_front_matter(text: str) -> tuple[str | None, str]:
    """(the front matter block without its `---` lines, the rest) — (None, text) when the note has
    none. A block that never closes is not front matter."""
    lines = text.split("\n")
    if lines[0].rstrip() != FRONT_OPEN:
        return None, text
    for index in range(1, len(lines)):
        if lines[index].rstrip() in FRONT_CLOSE:
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1 :]).lstrip("\n")
    return None, text


def _skippable(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def _scalar(raw: str) -> str | None:
    text = raw.strip()
    if text[:1] in ("'", '"'):
        quote_mark = text[0]
        if len(text) < 2 or text[-1] != quote_mark:
            raise _Unreadable("unclosed quote")
        inner = text[1:-1]
        if quote_mark == "'":
            return inner.replace("''", "'")
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    text = _COMMENT.sub("", text) if not text.startswith("#") else ""
    return None if text in _NULLS else text


def _flow_items(raw: str) -> list[str]:
    """The items of an inline list `[a, "b, c"]`, split at commas outside quotes."""
    if not raw.endswith("]"):
        raise _Unreadable("unclosed list")
    items: list[str] = []
    current: list[str] = []
    quote_mark: str | None = None
    for char in raw[1:-1]:
        if quote_mark is None and char == ",":
            items.append("".join(current))
            current = []
            continue
        if char in ("'", '"') and quote_mark in (None, char):
            quote_mark = None if quote_mark == char else char
        current.append(char)
    items.append("".join(current))
    return [item for item in items if item.strip()]


def _listed(values: Iterable[str | None]) -> tuple[str, ...]:
    return tuple(value for value in values if value)


def _block(lines: Sequence[str]) -> FrontValue | None:
    """The value of a key written on the lines under it: a block list, else one joined line."""
    filled = [line.strip() for line in lines if not _skippable(line)]
    if not filled:
        return None
    items = [_LIST_ITEM.fullmatch(line) for line in filled]
    if all(item is not None for item in items):
        return _listed(_scalar(item["item"] or "") for item in items if item is not None)
    return "; ".join(filled)


def _value(raw: str, nested: Sequence[str]) -> FrontValue | None:
    if raw in _BLOCK_SCALARS:
        joined = " ".join(line.strip() for line in nested if line.strip())
        return joined or None
    if not raw:
        return _block(nested)
    if raw.startswith("[") and not raw.startswith("[["):  # `[[a]]` unquoted is a link, not a list
        flow = " ".join([raw, *(line.strip() for line in nested if line.strip())])
        return _listed(_scalar(item) for item in _flow_items(flow))
    if raw.startswith("{"):
        return " ".join([raw, *(line.strip() for line in nested if line.strip())])
    more = [line.strip() for line in nested if not _skippable(line)]
    return _scalar(" ".join([raw, *more]))


def _nested(lines: Sequence[str], start: int) -> int:
    """Where the lines that belong to the key before `start` end: indented, blank or list lines."""
    end = start
    while end < len(lines):
        line = lines[end]
        if line.strip() and not line[0].isspace() and not line.startswith("-"):
            break
        end += 1
    return end


def parse_front_matter(block: str) -> dict[str, FrontValue] | None:
    """The front matter's values in the order written — None when it is not readable."""
    values: dict[str, FrontValue] = {}
    lines = block.split("\n")
    index = 0
    try:
        while index < len(lines):
            line = lines[index].rstrip()
            if _skippable(line):
                index += 1
                continue
            match = _KEY_LINE.fullmatch(line)
            if match is None:
                return None
            end = _nested(lines, index + 1)
            value = _value((match["value"] or "").strip(), lines[index + 1 : end])
            if value is not None and value != ():
                values[match["key"].strip()] = value
            index = end
    except _Unreadable:
        return None
    return values


def as_list(value: FrontValue | None, split: bool = True) -> tuple[str, ...]:
    """A front matter value as a list — a scalar `a, b` is split at commas when `split`."""
    if value is None:
        return ()
    if isinstance(value, tuple):
        return value
    parts = value.split(",") if split else [value]
    return tuple(part.strip() for part in parts if part.strip())


def as_text(value: FrontValue | None) -> str | None:
    if value is None:
        return None
    return ", ".join(value) if isinstance(value, tuple) else value


# --- wiki links ---


@dataclass(frozen=True, slots=True)
class WikiLink:
    target: str  # the path or name as written, `.md` dropped (NFC)
    heading: str | None  # after `#` (a `^block` reference too)
    shown: str | None  # after `|`
    embed: bool

    def text(self) -> str:
        """What the link shows: the text after `|`, else the target and heading as written."""
        if self.shown:
            return self.shown
        if self.heading:
            return f"{self.target}#{self.heading}" if self.target else self.heading
        return self.target


def parse_wikilink(inner: str, embed: bool = False) -> WikiLink:
    target, bar, shown = inner.partition("|")
    target = target.removesuffix("\\")  # `[[a\|b]]` inside a table
    target, _, heading = target.partition("#")
    target = nfc(target.strip()).strip("/")
    if target.casefold().endswith(NOTE_SUFFIX):
        target = target[: -len(NOTE_SUFFIX)]
    return WikiLink(
        target, heading.strip() or None, (shown.strip() or None) if bar else None, embed
    )


def folder_of(path: str) -> str:
    return path.rpartition("/")[0]


def name_of(path: str) -> str:
    return path.rpartition("/")[2]


def _suffixes(path: str) -> list[str]:
    parts = path.casefold().split("/")
    return ["/".join(parts[start:]) for start in range(len(parts))]


@dataclass(frozen=True, slots=True)
class NoteIndex:
    """The vault's notes (paths without `.md`) and other files, indexed for `resolve`."""

    by_path: Mapping[str, tuple[str, ...]]
    by_suffix: Mapping[str, tuple[str, ...]]
    by_alias: Mapping[str, tuple[str, ...]]
    files: frozenset[str]  # every suffix of every other file's path, case folded
    vault_name: str = ""  # the vault folder's name, case folded — a link may start with it

    @classmethod
    def of(
        cls, notes: Mapping[str, Sequence[str]], files: Iterable[str], vault_name: str = ""
    ) -> "NoteIndex":
        """`notes` maps each note's path to its aliases; `vault_name` is the vault folder's."""
        by_path: dict[str, list[str]] = {}
        by_suffix: dict[str, list[str]] = {}
        by_alias: dict[str, list[str]] = {}
        for path, aliases in notes.items():
            by_path.setdefault(path.casefold(), []).append(path)
            for suffix in _suffixes(path):
                by_suffix.setdefault(suffix, []).append(path)
            for alias in {nfc(alias).casefold() for alias in aliases}:
                by_alias.setdefault(alias, []).append(path)
        frozen = cls._frozen
        known = frozenset(suffix for file in files for suffix in _suffixes(nfc(file)))
        name = nfc(vault_name).casefold()
        return cls(frozen(by_path), frozen(by_suffix), frozen(by_alias), known, name)

    @staticmethod
    def _frozen(found: Mapping[str, list[str]]) -> dict[str, tuple[str, ...]]:
        return {key: tuple(sorted(paths)) for key, paths in found.items()}

    def _spellings(self, folded: str) -> list[str]:
        """The target as written, then without a first segment that is the vault's name."""
        head, slash, rest = folded.partition("/")
        if self.vault_name and slash and rest and head == self.vault_name:
            return [folded, rest]
        return [folded]

    def resolve(self, target: str, folder: str) -> tuple[str, str | None]:
        """(`note`, path) · (`ambiguous` | `broken` | `file` | `in_page`, None) for a link
        written in a note of `folder` — the order is the module's."""
        if not target:
            return IN_PAGE, None
        folded = target.casefold()
        spellings = self._spellings(folded)
        for written in spellings:
            exact = self.by_path.get(written, ()) if "/" in written else ()
            if len(exact) == 1:
                return NOTE, exact[0]
            found = exact or self.by_suffix.get(written, ())
            if found:
                return _pick(found, folder)
        named = self.by_suffix.get(name_of(folded), ()) if "/" in folded else ()
        if named:
            return _pick(_closest(named, spellings[-1]), folder)
        aliases = self.by_alias.get(folded, ())
        if aliases:
            return _pick(aliases, folder)
        in_files = any(written in self.files for written in spellings)
        return (FILE if in_files else BROKEN), None


def _shared_tail(path: str, written: str) -> int:
    """How many trailing segments `path` and the case-folded `written` share."""
    shared = 0
    for mine, theirs in zip(
        reversed(path.casefold().split("/")), reversed(written.split("/")), strict=False
    ):
        if mine != theirs:
            break
        shared += 1
    return shared


def _closest(candidates: Sequence[str], written: str) -> list[str]:
    """The candidates whose paths end most like `written` — a link to `x/a/b c/overview` finds
    `a/b c/overview` before a top `overview`, wherever the link is written (#110)."""
    best = max(_shared_tail(path, written) for path in candidates)
    return [path for path in candidates if _shared_tail(path, written) == best]


def _pick(candidates: Sequence[str], folder: str) -> tuple[str, str | None]:
    if len(candidates) == 1:
        return NOTE, candidates[0]
    here = [path for path in candidates if folder_of(path) == folder]
    return (NOTE, here[0]) if len(here) == 1 else (AMBIGUOUS, None)


def placeholder(text: str, key: str, heading: str | None) -> str:
    """The bundle's link to the page `key` — `[text](atrium-import:<key>#<heading>)`."""
    anchor = f"#{quote(heading, safe='')}" if heading else ""
    return f"[{text}]({LINK_SCHEME}{quote(key, safe='/')}{anchor})"


@dataclass(frozen=True, slots=True)
class LinkProblem:
    page: str  # the key or path of the note the link is in
    status: str  # broken · ambiguous · left_out · self (resolved, to the page it is in)
    target: str  # as written


@dataclass(slots=True)
class LinkCount:
    links: int = 0  # every wiki link and embed
    embeds: int = 0
    resolved: int = 0
    files: int = 0  # to a file that is not a note — kept as text
    in_page: int = 0  # `[[#heading]]` — kept as text
    markdown: int = 0  # markdown links to a `.md` file
    markdown_resolved: int = 0  # … that became placeholders; the rest are kept as they are
    problems: list[LinkProblem] = field(default_factory=list)

    def of(self, status: str) -> list[LinkProblem]:
        return [problem for problem in self.problems if problem.status == status]


@dataclass(frozen=True, slots=True)
class LinkContext:
    """Where a note's links are read: its page (for problems), its folder and how a note path
    becomes a page key (None — that note is left out of the bundle)."""

    page: str
    folder: str
    index: NoteIndex
    key_of: Callable[[str], str | None]
    count: LinkCount


def _rewrite_one(match: re.Match[str], context: LinkContext) -> str:
    link = parse_wikilink(match["inner"], bool(match["embed"]))
    count = context.count
    count.links += 1
    count.embeds += int(link.embed)
    status, path = context.index.resolve(link.target, context.folder)
    key = None if path is None else context.key_of(path)
    if status == NOTE and key is not None:
        count.resolved += 1
        _note_self(context, key, link.target, link.heading)
        return placeholder(link.text(), key, link.heading)
    if status == FILE:
        count.files += 1
    elif status == IN_PAGE:
        count.in_page += 1
    else:
        problem = LEFT_OUT if status == NOTE else status
        count.problems.append(LinkProblem(context.page, problem, link.target))
    return match[0]


def _note_self(context: LinkContext, key: str, target: str, heading: str | None) -> None:
    """List a resolved link to the page it is written in, without a heading — almost always a
    resolution mistake (#110); the link is still converted."""
    if key == context.page and heading is None:
        context.count.problems.append(LinkProblem(context.page, SELF, target))


def _markdown_target(raw: str) -> tuple[str, str | None] | None:
    """(the note path a markdown link names, without `.md`, its heading) — None when the link is
    not to a `.md` file in the vault (a URL, another file, an anchor only)."""
    target = raw[1:-1] if raw.startswith("<") else raw
    if not target or target.startswith("#") or _SCHEME.match(target):
        return None
    path, _, heading = unquote(target).partition("#")
    if not path.casefold().endswith(NOTE_SUFFIX):
        return None
    return nfc(path[: -len(NOTE_SUFFIX)]), heading.strip() or None


def _relative(path: str, folder: str) -> str | None:
    """`path` read from `folder` (`/x` from the vault's top) — None when it leaves the vault."""
    joined = posixpath.normpath(path.lstrip("/") if path.startswith("/") else f"{folder}/{path}")
    if joined.startswith("../") or joined in ("..", "."):
        return None
    return "/".join(part.strip() for part in joined.lstrip("/").split("/"))


def _rewrite_markdown(match: re.Match[str], context: LinkContext) -> str:
    found = _markdown_target(match["target"])
    if found is None:
        return match[0]
    path, heading = found
    context.count.markdown += 1
    index = context.index
    relative = _relative(path, context.folder)
    exact = index.by_path.get(relative.casefold(), ()) if relative is not None else ()
    note: str | None
    if len(exact) == 1:
        status, note = NOTE, exact[0]
    elif relative is None or path.startswith(".") or "/." in path:
        return match[0]  # out of the vault, or a relative path that finds nothing: as Obsidian
    else:
        status, note = index.resolve(path, context.folder)  # a "shortest path" link
    key = None if note is None or status != NOTE else context.key_of(note)
    if key is None:
        return match[0]
    context.count.markdown_resolved += 1
    _note_self(context, key, path, heading)
    return placeholder(match["text"], key, heading)


def _rewrite_prose(prose: str, context: LinkContext) -> str:
    linked = WIKILINK.sub(lambda m: _rewrite_one(m, context), prose)
    return MARKDOWN_LINK.sub(lambda m: _rewrite_markdown(m, context), linked)


def rewrite_line(line: str, context: LinkContext) -> str:
    """`line` with its wiki and markdown links rewritten — inline code is left as it is."""
    parts: list[str] = []
    position = 0
    for code in _INLINE_CODE.finditer(line):
        parts += [_rewrite_prose(line[position : code.start()], context), code[0]]
        position = code.end()
    parts.append(_rewrite_prose(line[position:], context))
    return "".join(parts)


def _indent(line: str) -> int:
    width = 0
    for char in line:
        if char == " ":
            width += 1
        elif char == "\t":
            width += TAB_WIDTH - width % TAB_WIDTH
        else:
            break
    return width


def code_lines(text: str) -> list[bool]:
    """For each line of `text`, whether it is code: inside a fence (`fence_lines`) or in an indented
    code block — lines indented by four columns or more that follow a blank line, outside a list
    (in a list such lines continue the item, as CommonMark reads them)."""
    found: list[bool] = []
    in_list = in_block = False
    blank_before = True
    for line, in_fence in fence_lines(text):
        blank = not line.strip()
        if in_fence:
            in_block = in_list = False
        elif not blank and _indent(line) >= CODE_INDENT:
            in_block = in_block or (blank_before and not in_list)
        elif not blank:
            in_block = False
            in_list = bool(_LIST_ITEM_LINE.match(line)) or (in_list and line[:1].isspace())
        found.append(in_fence or (in_block and not blank))
        blank_before = blank
    return found


def rewrite_links(text: str, context: LinkContext) -> str:
    """`text` with every link outside code rewritten (`rewrite_line`)."""
    parts = [
        raw if in_code else rewrite_line(raw, context)
        for raw, in_code in zip(_LINE.findall(text), code_lines(text), strict=True)
    ]
    return "".join(parts)
