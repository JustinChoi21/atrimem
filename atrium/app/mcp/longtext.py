"""Long text over MCP — `get`'s windows (`offset` · `section` · `tail`) and `list` without bodies
(#53 · #184).

One answer stays at most `TEXT_LIMIT` characters per text field (ADR-010 ⑥); what changes is that
the rest can be read. A cut `get` names the cut fields under `truncated` (as before), gives each
read field's `{offset, length, next_offset}` under `ranges`, and a page adds the `outline` of its
body (every heading: level, text, start). `offset` reads a markdown field from that character on;
`section` reads one section of a page body (`atrium/core/domain/sections.py`), and `offset` then
counts inside that section. `tail` reads the last N characters (at most `TEXT_LIMIT`) of each
markdown field and is sent alone — never with `offset` or `section` (#184). A `get` that is not
cut and sends none of these arguments answers as before.

Positions count characters (Unicode code points), so no cut splits a character. A read field's
`next_offset` is where its next window starts, or null when the read reached the field's end — a
`tail` read always does, and its `offset` is where the last N characters start.

`links` too stays within `LINK_LIMIT` (#67): the object's own links first, then the links other
objects make to it (a hub page's mentions), each group oldest first. `links_total` counts every
link, and `links_truncated` says whether some were left out. By default `get` leaves `links` out
and keeps only `links_total` (`links_count_only` — #184); `include_links=true` gives them as above.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from atrium.core.contracts.records import JsonValue
from atrium.core.domain.sections import headings, section_span
from atrium.core.registry.model import FieldKind, TypeDef
from atrium.core.registry.validate import FieldError
from atrium.core.service import RejectCode, Rejected

TEXT_LIMIT = 8000  # longer text values in `get` are cut and listed under `truncated`
LINK_LIMIT = 100  # links one `get` carries at most — the list tools' maximum (ADR-010 ⑥ · #67)
PAGE_BODY = "body"  # the page field `section` reads and `outline` describes
LINKS_DROPPED = ("links", "links_truncated")  # what `get` leaves out without `include_links`


@dataclass(frozen=True, slots=True)
class Window:
    """What part of the long text a `get` asked for: from `offset`, inside `section` if given — or
    the last `tail` characters."""

    offset: int
    section: str | None
    tail: int | None = None

    @property
    def asked(self) -> bool:
        return self.offset > 0 or self.section is not None or self.tail is not None


def markdown_fields(typedef: TypeDef) -> tuple[str, ...]:
    """The type's long text fields (`kind = "markdown"` in the registry)."""
    return tuple(f.name for f in typedef.fields if f.kind is FieldKind.MARKDOWN)


def is_page(typedef: TypeDef) -> bool:
    return typedef.name == "page"


def without_bodies(page: JsonValue, names: tuple[str, ...]) -> JsonValue:
    """A `list` page whose items leave out the `names` fields — read those with `get`."""
    if not names or not isinstance(page, dict) or not isinstance(page.get("items"), list):
        return page
    items = page["items"]
    assert isinstance(items, list)
    slim: list[JsonValue] = []
    for item in items:
        fields = item.get("fields") if isinstance(item, dict) else None
        if isinstance(item, dict) and isinstance(fields, dict):
            kept = {k: v for k, v in fields.items() if k not in names}
            item = {**item, "fields": kept}
        slim.append(item)
    return {**page, "items": slim}


def _whole_number(value: JsonValue, name: str = "offset") -> int:
    """`offset` (or `tail`) as an int — 0 when absent. A string of ASCII digits only (`"16000"`)
    counts too: a client holding an older tool list does not know the type and sends text (#58)."""
    if value is None:
        return 0
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    if not isinstance(value, int) or isinstance(value, bool):
        raise Rejected(RejectCode.INVALID, (FieldError(name, "not_int"),))
    return value


def _tail_of(args: Mapping[str, JsonValue]) -> int | None:
    """`tail` — 1 to TEXT_LIMIT characters, sent without `offset` and `section` (#184)."""
    if args.get("tail") is None:
        return None
    for other in ("offset", "section"):
        if args.get(other) is not None:
            error = FieldError("tail", "not_together", {"other": other})
            raise Rejected(RejectCode.INVALID, (error,))
    tail = _whole_number(args["tail"], "tail")
    if tail < 1:
        raise Rejected(RejectCode.INVALID, (FieldError("tail", "too_few", {"min": 1}),))
    if tail > TEXT_LIMIT:
        raise Rejected(RejectCode.INVALID, (FieldError("tail", "too_many", {"max": TEXT_LIMIT}),))
    return tail


def window_of(args: Mapping[str, JsonValue], typedef: TypeDef) -> Window:
    """`offset` (a whole number, 0 or more), `section` (a page heading) or `tail` alone (1 to
    TEXT_LIMIT) — refused otherwise."""
    tail = _tail_of(args)
    offset = _whole_number(args.get("offset"))
    if offset < 0:
        raise Rejected(RejectCode.INVALID, (FieldError("offset", "out_of_range"),))
    section = args.get("section")
    if section is not None and (not isinstance(section, str) or not section.strip()):
        raise Rejected(RejectCode.INVALID, (FieldError("section", "not_text"),))
    if section is not None and not is_page(typedef):
        raise Rejected(RejectCode.INVALID, (FieldError("section", "not_applicable"),))
    return Window(offset, section, tail)


def _range(offset: int, length: int) -> dict[str, JsonValue]:
    end = offset + TEXT_LIMIT
    return {"offset": offset, "length": length, "next_offset": end if end < length else None}


def _windowed(fields: dict[str, Any], names: tuple[str, ...], window: Window) -> dict[str, Any]:
    """Each read field's text and range. A `section` narrows the page body to that section."""
    texts = {n: fields[n] for n in names if isinstance(fields.get(n), str)}
    section: dict[str, JsonValue] | None = None
    if window.section is not None:
        body = texts.get(PAGE_BODY, "")
        span = section_span(body, window.section)
        if span is None:
            raise Rejected(RejectCode.NOT_FOUND, (FieldError("section", "not_found"),))
        texts = {PAGE_BODY: body[span[0] : span[1]]}
        section = {"title": window.section.strip(), "start": span[0], "length": span[1] - span[0]}
    if window.tail is not None:
        starts = {n: max(0, len(t) - window.tail) for n, t in texts.items()}
    else:
        longest = max((len(t) for t in texts.values()), default=0)
        if window.offset > longest:
            raise Rejected(RejectCode.INVALID, (FieldError("offset", "out_of_range"),))
        starts = dict.fromkeys(texts, window.offset)
    read = {n: t[starts[n] : starts[n] + TEXT_LIMIT] for n, t in texts.items()}
    ranges = {n: _range(starts[n], len(t)) for n, t in texts.items()}
    return {"read": read, "ranges": ranges, "section": section}


def _outline(fields: Mapping[str, Any]) -> list[JsonValue]:
    body = fields.get(PAGE_BODY)
    if not isinstance(body, str):
        return []
    return [{"level": h.level, "text": h.text, "start": h.start} for h in headings(body)]


def cut_long_text(found: dict[str, Any], typedef: TypeDef, window: Window) -> dict[str, Any]:
    """`get`'s answer within TEXT_LIMIT per field, saying where to read on (ADR-010 ⑥ · #53)."""
    fields = found.get("fields")
    if not isinstance(fields, dict):
        return found
    long = tuple(k for k, v in fields.items() if isinstance(v, str) and len(v) > TEXT_LIMIT)
    if not long and not window.asked:
        return found
    names = markdown_fields(typedef) if window.asked else long
    shaped = _windowed(fields, names, window)
    read, ranges = shaped["read"], shaped["ranges"]
    # In section mode, other markdown fields of a page come back whole (pages have only `body`).
    rest = {k: (v[:TEXT_LIMIT] if k in long and k not in names else v) for k, v in fields.items()}
    cut = [k for k in fields if k in long and k not in names]
    cut += [k for k in read if ranges[k]["next_offset"] is not None]
    answer = {**found, "fields": rest | read, "truncated": cut, "ranges": ranges}
    if shaped["section"] is not None:
        answer["section"] = shaped["section"]
    if is_page(typedef):
        answer["outline"] = _outline(fields)
    return answer


def cap_links(found: dict[str, Any], object_id: str) -> dict[str, Any]:
    """`get`'s `links` within LINK_LIMIT — outgoing first — with `links_total` and
    `links_truncated`."""
    links = found.get("links")
    if not isinstance(links, list):
        return found
    outgoing = [k for k in links if isinstance(k, dict) and k.get("from") == object_id]
    incoming = [k for k in links if not (isinstance(k, dict) and k.get("from") == object_id)]
    kept = [*outgoing, *incoming][:LINK_LIMIT]
    return {
        **found,
        "links": kept,
        "links_total": len(links),
        "links_truncated": len(links) > LINK_LIMIT,
    }


def links_count_only(found: dict[str, Any]) -> dict[str, Any]:
    """`get`'s answer without `links` (and `links_truncated`), keeping `links_total` (#184) — the
    same count `cap_links` gives, so it says no more about hidden items than that answer does."""
    return {k: v for k, v in found.items() if k not in LINKS_DROPPED}
