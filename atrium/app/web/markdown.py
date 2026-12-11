"""A small, safe markdown renderer for page bodies (SCR-077 — stdlib only, ADR-007).

Everything typed is HTML-escaped first; only the markup below is turned into tags, so a body can
never inject HTML or script. Links keep only `http(s):` · `mailto:` · same-site paths and anchors.

Blocks: headings (`#` … — one level below the page title, so `#` is `<h2>`) · paragraphs (a
single line break stays a `<br>`) · `-` `*` `+` and `1.` lists · `>` quotes · fenced code (``` or
~~~) · `---` rules · pipe tables. Fences follow `atrium/core/domain/sections.py` (`fence_blocks`) —
the rule that references, lint and mentions use — so what shows as code is exactly what they skip
(#67): an opening fence has at most three leading spaces, it closes on the same character at least
as long with nothing after it, and a fence inside a quote is text.
Tables (GitHub style, issue 116): a header row, then a delimiter row with one `---` cell per header
cell (`:---` · `:---:` · `---:` align the column), then body rows up to a blank line or a block.
Both the header and the delimiter row hold a `|`; leading and trailing pipes are optional. A row
with fewer cells is padded, extra cells are dropped. `\\|` is a literal pipe and a `|` inside a code
span stays in its cell. Cells take the inline markup and references below like any other text. The
alignment is a class, never a `style` attribute (the console's CSP allows no inline styles).
Inline: `code` · **bold** · *italic* / _italic_ · [text](link).
References: with `paths` (`W` → `/pages` …), a bare `W-12` · `T-3` becomes a link to its detail
screen (#66) — the matches of `atrium/core/domain/references.py`, never inside code, a fence or a
link. An escaped reference (`W\\-2` — `unescape_references` of the same module) shows as `W-2` and
is never a link, so what the page shows as plain text is exactly what `mentions` leaves out; inside
code it stays as written.
"""

import html
import re
from collections.abc import Callable, Iterator, Mapping

from atrium.core.domain.references import bare_references, site_origin, unescape_references
from atrium.core.domain.sections import fence_blocks, text_lines

MAX_HEADING = 6
_HEADING = re.compile(r"(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"[-*+]\s+(.*)")
_NUMBERED = re.compile(r"\d{1,9}[.)]\s+(.*)")
_QUOTE = re.compile(r">\s?(.*)")
_RULE = re.compile(r"(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,}")
_CODE_SPAN = re.compile(r"(`+)(.+?)\1")
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|__(?=\S)(.+?)(?<=\S)__")
_ITALIC = re.compile(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?!\*)|(?<!\w)_(?=\S)(.+?)(?<=\S)_(?!\w)")
_SAFE_LINK = re.compile(r"(?:https?:|mailto:|/(?!/)|#)", re.IGNORECASE)
_DELIMITER_CELL = re.compile(r":?-+:?")
# (starts with `:`, ends with `:`) → the column's alignment class
_ALIGNMENTS = {(True, False): "left", (True, True): "center", (False, True): "right"}
_TAG = re.compile(r"<(/?)([a-z0-9]+)[^>]*>")
_EXTERNAL = ' rel="noopener noreferrer" target="_blank"'
_EXTERNAL_LINK = re.compile(r'<a href="(?P<href>[^"]*)"' + re.escape(_EXTERNAL) + ">")
_NO_REFERENCE_LINKS = frozenset({"a", "code", "pre"})  # text inside these keeps its references
_CODE_TAGS = frozenset({"code", "pre"})  # text inside these is shown as written


def _link(match: re.Match[str]) -> str:
    text, target = match[1], html.unescape(match[2])
    if not _SAFE_LINK.match(target):
        return match[0]
    external = _EXTERNAL if "://" in target else ""
    return f'<a href="{html.escape(target)}"{external}>{text}</a>'


def _emphasis(escaped: str) -> str:
    """Bold, italic and links on text that is already escaped (no code spans inside)."""
    escaped = _LINK.sub(_link, escaped)
    escaped = _BOLD.sub(lambda m: f"<strong>{m[1] or m[2]}</strong>", escaped)
    return _ITALIC.sub(lambda m: f"<em>{m[1] or m[2]}</em>", escaped)


def inline(text: str) -> str:
    """One line of text with its inline markup; code spans are kept as written."""
    parts: list[str] = []
    last = 0
    for match in _CODE_SPAN.finditer(text):
        parts.append(_emphasis(html.escape(text[last : match.start()])))
        parts.append(f"<code>{html.escape(match[2].strip())}</code>")
        last = match.end()
    parts.append(_emphasis(html.escape(text[last:])))
    return "".join(parts)


def _take(lines: list[str], start: int, pattern: re.Pattern[str]) -> tuple[list[str], int]:
    """The lines from `start` that match `pattern` (their first group), and where they end."""
    found: list[str] = []
    end = start
    while end < len(lines) and (match := pattern.fullmatch(lines[end].strip())):
        found.append(match[1])
        end += 1
    return found, end


def _fence(lines: list[str], start: int, closing: int) -> tuple[str, int]:
    code = "\n".join(lines[start + 1 : closing])
    return f"<pre><code>{html.escape(code)}</code></pre>", closing + 1


def _list(items: list[str], tag: str) -> str:
    return f"<{tag}>" + "".join(f"<li>{inline(item)}</li>" for item in items) + f"</{tag}>"


def _cells(row: str) -> list[str]:
    """A table row's cells — `\\|` is a literal pipe and a `|` inside a code span stays in it."""
    text = row.strip().removeprefix("|")
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    cells: list[str] = []
    current: list[str] = []
    index = 0
    while index < len(text):
        if text.startswith("\\|", index):
            current.append("|")
            index += 2
        elif span := _CODE_SPAN.match(text, index):
            current.append(span[0].replace("\\|", "|"))
            index = span.end()
        elif text[index] == "|":
            cells.append("".join(current).strip())
            current = []
            index += 1
        else:
            current.append(text[index])
            index += 1
    cells.append("".join(current).strip())
    return cells


def _alignments(lines: list[str], index: int) -> list[str] | None:
    """The column alignments ("" for none) when `lines[index]` heads a table — a header row with a
    `|`, then a delimiter row with a `|` and one `---` cell per header cell; otherwise None."""
    if index + 1 >= len(lines) or "|" not in lines[index] or "|" not in lines[index + 1]:
        return None
    delimiter = _cells(lines[index + 1])
    if len(delimiter) != len(_cells(lines[index])):
        return None
    if not all(_DELIMITER_CELL.fullmatch(cell) for cell in delimiter):
        return None
    return [_ALIGNMENTS.get((cell[0] == ":", cell[-1] == ":"), "") for cell in delimiter]


def _row(cells: list[str], aligns: list[str], tag: str) -> str:
    """One table row: padded to the header's width, extra cells dropped (GFM)."""
    padded = (cells + [""] * len(aligns))[: len(aligns)]
    drawn = (
        (f'<{tag} class="md-align-{align}">' if align else f"<{tag}>") + inline(cell) + f"</{tag}>"
        for cell, align in zip(padded, aligns, strict=True)
    )
    return "<tr>" + "".join(drawn) + "</tr>"


def _table(
    lines: list[str], start: int, aligns: list[str], fences: Mapping[int, int]
) -> tuple[str, int]:
    """The pipe table headed at `start`; its body rows run to a blank line or another block."""
    end = start + 2
    while end < len(lines) and lines[end].strip() and not _starts_block(lines, end, fences):
        end += 1
    head = _row(_cells(lines[start]), aligns, "th")
    body = "".join(_row(_cells(line), aligns, "td") for line in lines[start + 2 : end])
    rows = f"<thead>{head}</thead>" + (f"<tbody>{body}</tbody>" if body else "")
    return f'<div class="md-table"><table>{rows}</table></div>', end


def _paragraph(lines: list[str], start: int, fences: Mapping[int, int]) -> tuple[str, int]:
    end = start
    while end < len(lines) and lines[end].strip() and not _starts_block(lines, end, fences):
        end += 1
    end = max(end, start + 1)
    text = "<br>".join(inline(line.strip()) for line in lines[start:end])
    return f"<p>{text}</p>", end


def _starts_block(lines: list[str], index: int, fences: Mapping[int, int]) -> bool:
    stripped = lines[index].strip()
    return (
        index in fences
        or any(p.fullmatch(stripped) for p in (_HEADING, _BULLET, _NUMBERED, _QUOTE, _RULE))
        or _alignments(lines, index) is not None
    )


def _block(lines: list[str], start: int, fences: Mapping[int, int]) -> tuple[str, int]:
    """The HTML of the block that starts at `start`, and the index after it. `fences` maps each
    fence's opening line to its closing line."""
    stripped = lines[start].strip()
    if start in fences:
        return _fence(lines, start, fences[start])
    if heading := _HEADING.fullmatch(stripped):
        level = min(len(heading[1]) + 1, MAX_HEADING)
        return f"<h{level}>{inline(heading[2])}</h{level}>", start + 1
    if _RULE.fullmatch(stripped):
        return "<hr>", start + 1
    simple: tuple[tuple[re.Pattern[str], Callable[[list[str]], str]], ...] = (
        (_BULLET, lambda items: _list(items, "ul")),
        (_NUMBERED, lambda items: _list(items, "ol")),
        (
            _QUOTE,
            lambda items: f"<blockquote>{_html(chr(10).join(items), fenced=False)}</blockquote>",
        ),
    )
    for pattern, draw in simple:
        if pattern.fullmatch(stripped):
            items, end = _take(lines, start, pattern)
            return draw(items), end
    if (aligns := _alignments(lines, start)) is not None:
        return _table(lines, start, aligns, fences)
    return _paragraph(lines, start, fences)


def _blocks(lines: list[str], fences: Mapping[int, int]) -> Iterator[str]:
    index = 0
    while index < len(lines):
        if not lines[index].strip():
            index += 1
            continue
        drawn, index = _block(lines, index, fences)
        yield drawn


def _html(text: str, fenced: bool = True) -> str:
    """The blocks of `text`; without `fenced` (a quote's lines) no line opens a fence."""
    fences = dict(fence_blocks(text)) if fenced else {}
    return "".join(_blocks(text_lines(text), fences))


def _linked(text: str, paths: Mapping[str, str], home: str | None) -> str:
    def link(match: re.Match[str]) -> str:
        base = paths.get(match["prefix"])
        return match[0] if base is None else f'<a href="{base}/{match[0]}">{match[0]}</a>'

    parts: list[str] = []
    last = 0
    for match in bare_references(text, home):
        parts += [text[last : match.start()], link(match)]
        last = match.end()
    return "".join([*parts, text[last:]])


def _outside(rendered: str, skipped: frozenset[str], change: Callable[[str], str]) -> str:
    """`rendered` HTML with `change` applied to its text — not inside the `skipped` tags. Only for
    this module's own output, where `<` in text is always escaped."""
    parts: list[str] = []
    depth, last = 0, 0
    for tag in _TAG.finditer(rendered):
        text = rendered[last : tag.start()]
        parts.append(text if depth else change(text))
        if tag[2] in skipped:
            depth += -1 if tag[1] else 1
        parts.append(tag[0])
        last = tag.end()
    tail = rendered[last:]
    parts.append(tail if depth else change(tail))
    return "".join(parts)


def link_references(rendered: str, paths: Mapping[str, str], home: str | None = None) -> str:
    """`rendered` HTML with each bare reference in its text linked — not inside `<a>` · `<code>` ·
    `<pre>`. Only for this module's own output, where `<` in text is always escaped."""
    return _outside(rendered, _NO_REFERENCE_LINKS, lambda text: _linked(text, paths, home))


def _unescaped(rendered: str) -> str:
    """`rendered` with each escaped reference (`W\\-2`) shown as `W-2` — not inside code.
    Run after `link_references`, so what it shows is never linked."""
    return _outside(rendered, _CODE_TAGS, unescape_references)


def _internal(rendered: str, home: str | None) -> str:
    """`rendered` with links to Atrium's own origin (`home`) opening in place, not apart (#67)."""
    if home is None:
        return rendered

    def keep(match: re.Match[str]) -> str:
        own = site_origin(html.unescape(match["href"])) == home
        return f'<a href="{match["href"]}">' if own else match[0]

    return _EXTERNAL_LINK.sub(keep, rendered)


def render(text: str, paths: Mapping[str, str] | None = None, home: str | None = None) -> str:
    """The HTML of a markdown text — safe to put on the page as it is. With `paths` (reference
    prefix → detail path, e.g. `W` → `/pages`), bare references link to their objects; `home` is
    Atrium's own origin (`site_origin` of `base_url`), whose URLs count like site paths (#67)."""
    rendered = _internal(_html(text), home)
    return _unescaped(link_references(rendered, paths, home) if paths else rendered)
