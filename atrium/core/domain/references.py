"""`W-<n>` · `T-<n>` references in a markdown text — one rule for lint, `mentions` and the renderer.

A reference is an upper-case `W` or `T`, a hyphen and a number without a leading zero, with no
ASCII letter, digit or `_` right before or right after it (`T-3rd` is not `T-3` — #67). A Korean
particle right after the number (`W-12와`) still counts — `\\b` would not allow it.

Not every match is a reference:

- Code is not prose: nothing inside a fenced block (``` or ~~~ — the fence rule of
  `atrium/core/domain/sections.py`) or an inline code span (`` `T-3` ``) counts.
- An absolute URL on another host (`https://jira.example.com/browse/T-12`) points at another
  system, so nothing in it counts (#67). A site path (`/pages/W-12`) is Atrium's own, and so is an
  absolute URL on Atrium's own origin (`home` — the server's `base_url`: same scheme, host and
  port), which is read as its path. Without `home` every absolute URL is another host's.
- A URL ends at a space, an angle bracket, a comma or a character outside ASCII, and loses trailing
  punctuation (`.` `:` `;` `!` `?` `'` `"` `*` `_` `~`) and a closing `)` it did not open — close to
  the GFM autolink rule, so `https://x.com/T-1)와 W-2` names W-2 (#67).
- A markdown link `[text](target)` counts once, by its target: `[W-11](/pages/W-12)` names W-12
  only, and a link to another host names nothing — its text is the label of that URL (#67).
- An escaped reference — a backslash before the hyphen, as markdown escapes it (`Form W\\-2`) — is
  text: no rule here matches it, and the renderer shows it as `W-2` without a link
  (`unescape_references`) — the search index holds it the same way (`shown_references`), so a
  search for `W-2` finds the page that shows `Form W-2`. It is how a body names a form or a code
  that only looks like an id (#101).
  Inside code it stays as written, backslash and all, as markdown keeps code.
  `escape_references` writes that form for every reference a text would link as bare text — what
  `atrium import convert` does to a source's text (#101); links, URLs and code are left alone.

`references` is what `atrium lint` checks for broken references (#55) and what the relation
`mentions` follows (#66); the console renderer links the same bare matches (`bare_references`) and
leaves links and code as they are. Every caller passes the same `home` (`site_origin(base_url)`).
"""

import re
from collections.abc import Iterator
from urllib.parse import urlsplit

from atrium.core.domain.sections import fence_lines

REFERENCE_PREFIXES = ("W", "T")
# ASCII boundaries, not `\b` — see the module docstring.
REFERENCE = re.compile(r"(?<![A-Za-z0-9_])(?P<prefix>[WT])-(?P<n>[1-9][0-9]*)(?![A-Za-z0-9_])")
# A reference with its hyphen escaped (`W\-2`): text that shows as `W-2` and names nothing (#101).
ESCAPED_REFERENCE = re.compile(
    r"(?<![A-Za-z0-9_])(?P<prefix>[WT])\\-(?P<n>[1-9][0-9]*)(?![A-Za-z0-9_])"
)
ESCAPED_HYPHEN = "\\-"
# One line with its line break — the line rule of atrium/core/domain/sections.py, so it pairs with
# `fence_lines` line for line.
_RAW_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")
# An inline code span: a run of backticks, then text, then the same run (one line at a time).
CODE_SPAN = re.compile(r"(`+)(.+?)\1")
# A markdown link or image: `[text](target)` — the target without spaces (as the renderer reads it).
LINK = re.compile(r"!?\[[^\]\n]*\]\((?P<target>[^)\s]*)\)")
# An absolute URL (`scheme://…`): printable ASCII except `,` `<` `>` — `url_spans` trims its end.
ABSOLUTE_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[!-+\--;=?-~]*")
URL_TRAILING = ".:;!?'\"*_~"  # dropped from a URL's end, as GFM does
DEFAULT_PORTS = {"http": 80, "https": 443}


def reference_number(object_id: str) -> tuple[str, int]:
    """`("W", 12)` for `W-12` — the order references are listed in."""
    prefix, _, n = object_id.partition("-")
    return prefix, int(n) if n.isdigit() else 0


def site_origin(url: str | None) -> str | None:
    """`scheme://host[:port]` of `url`, lower-cased, a default port left out — None for no URL."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    scheme, host = parts.scheme.lower(), (parts.hostname or "").lower()
    if not scheme or not host:
        return None
    shown = "" if port is None or DEFAULT_PORTS.get(scheme) == port else f":{port}"
    return f"{scheme}://{host}{shown}"


def _trimmed(url: str) -> str:
    """`url` without trailing punctuation or a closing `)` it did not open."""
    while url:
        if url[-1] in URL_TRAILING or (url[-1] == ")" and url.count(")") > url.count("(")):
            url = url[:-1]
        else:
            break
    return url


def url_spans(text: str) -> list[tuple[int, int]]:
    """`(start, end)` of every absolute URL in `text`."""
    spans = []
    for match in ABSOLUTE_URL.finditer(text):
        end = match.start() + len(_trimmed(match[0]))
        spans.append((match.start(), end))
    return spans


def own_path(url: str, home: str | None) -> str | None:
    """The part of `url` after Atrium's own origin (`home`) — None for another host's URL."""
    if home is None or site_origin(url) != home:
        return None
    rest = url.split("://", 1)[1]
    slash = rest.find("/")
    return "/" if slash < 0 else rest[slash:]


def _link_target(match: re.Match[str], home: str | None) -> str:
    """A link as the text it names: its target when that is a site path or Atrium's own URL."""
    target = match["target"]
    if not ABSOLUTE_URL.match(target):
        return f" {target} "
    path = own_path(target, home)
    return " " if path is None else f" {path} "


def _without_foreign_urls(line: str, home: str | None) -> str:
    """`line` with another host's URLs blanked and Atrium's own read as their paths."""
    parts, last = [], 0
    for start, end in url_spans(line):
        path = own_path(line[start:end], home)
        parts += [line[last:start], " " if path is None else f" {path} "]
        last = end
    return "".join([*parts, line[last:]])


def prose(text: str, home: str | None = None) -> str:
    """`text` with fenced blocks and inline code spans blanked out, each link replaced by what it
    names, and other hosts' URLs blanked (each line break kept)."""
    kept = []
    for line, in_fence in fence_lines(text):
        if in_fence:
            kept.append("")
            continue
        line = LINK.sub(lambda m: _link_target(m, home), CODE_SPAN.sub(" ", line))
        kept.append(_without_foreign_urls(line, home))
    return "\n".join(kept)


def bare_references(text: str, home: str | None = None) -> Iterator[re.Match[str]]:
    """The reference matches in one run of plain text that are not inside another host's URL."""
    foreign = [(a, b) for a, b in url_spans(text) if own_path(text[a:b], home) is None]
    for match in REFERENCE.finditer(text):
        if not any(start <= match.start() < end for start, end in foreign):
            yield match


def references(text: str, home: str | None = None) -> list[str]:
    """Every distinct `W-<n>` · `T-<n>` the text names, in id order (`T` first, then number).
    `home` is Atrium's own origin (`site_origin` of the server's `base_url`)."""
    found = {f"{m['prefix']}-{m['n']}" for m in REFERENCE.finditer(prose(text, home))}
    return sorted(found, key=reference_number)


def _blank(line: str, spans: Iterator[tuple[int, int]]) -> str:
    """`line` with each `(start, end)` span replaced by as many spaces — offsets stay the same."""
    chars = list(line)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def _bare_text(line: str) -> str:
    """`line` with its code spans, links and URLs blanked to spaces of the same length, in the
    order `prose` takes them — what is left is where a bare reference can be."""
    line = _blank(line, (m.span() for m in CODE_SPAN.finditer(line)))
    line = _blank(line, (m.span() for m in LINK.finditer(line)))
    return _blank(line, iter(url_spans(line)))


def _prose_lines(text: str) -> Iterator[tuple[str, str | None]]:
    """Each raw line of `text` (line break kept) with its bare text — None inside a fence."""
    for raw, (line, in_fence) in zip(_RAW_LINE.findall(text), fence_lines(text), strict=True):
        yield raw, None if in_fence else _bare_text(line)


def escape_references(text: str) -> tuple[str, int]:
    """`text` with every bare reference escaped (`W-2` → `W\\-2`), and how many there were. Code,
    fenced blocks, links (target and text) and URLs are left as they are, so a link the author
    wrote keeps working; only text that would link by itself becomes plain text (#101)."""
    parts: list[str] = []
    count = 0
    for raw, bare in _prose_lines(text):
        hyphens = [] if bare is None else [m.end("prefix") for m in REFERENCE.finditer(bare)]
        line = raw
        for hyphen in reversed(hyphens):
            line = line[:hyphen] + ESCAPED_HYPHEN + line[hyphen + 1 :]
        parts.append(line)
        count += len(hyphens)
    return "".join(parts), count


def unescape_references(text: str) -> str:
    """`text` — known to hold no code — with each escaped reference as it shows (`W\\-2` →
    `W-2`). The renderer runs it on its text outside `<code>` · `<pre>`."""
    return ESCAPED_REFERENCE.sub(r"\g<prefix>-\g<n>", text)


def _shown_line(line: str) -> str:
    parts: list[str] = []
    last = 0
    for span in CODE_SPAN.finditer(line):
        parts += [unescape_references(line[last : span.start()]), span[0]]
        last = span.end()
    return "".join([*parts, unescape_references(line[last:])])


def shown_references(text: str) -> str:
    """A markdown `text` with its escaped references as the page shows them (`W\\-2` → `W-2`),
    code spans and fenced blocks as written — the renderer's rule, for the search index (#101):
    a page that shows `Form W-2` is found by `W-2`."""
    lines = zip(_RAW_LINE.findall(text), fence_lines(text), strict=True)
    return "".join(raw if in_fence else _shown_line(raw) for raw, (_, in_fence) in lines)


def escaped_count(text: str) -> int:
    """How many escaped references (`W\\-2`) `text` holds where `escape_references` writes them."""
    return sum(
        len(ESCAPED_REFERENCE.findall(bare)) for _, bare in _prose_lines(text) if bare is not None
    )
