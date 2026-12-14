"""`external_ref.list` — every external reference with the objects that carry it (#221).

The console's `/links` screen and its "also on" lines on detail screens read it. A reference is one
thing outside (`atrium/core/domain/external_refs.py`): the rows with the same System and `ext_id`,
or without an `ext_id` the same `url`. Only live rows on live (not retracted) objects of switched-on
types count; a call that may not read sensitive items (ADR-021 ⑧) finds none of the references on
them — in the query, so `total` and `hosts` have no holes either. The server never fetches a link.

Arguments, all optional, every one given must match: `host` (the link's host, case ignored) ·
`label` (a part of any of its labels, case ignored) · `ext_id_prefix` (`gdrive:`) · `ext_id` and
`url` (exactly) · `object` (an object that carries it) · `limit` (1 to 100, default 50) · `cursor`.

Answer: `items` — each `host` · `url` · `ext_id` · `system_id` · `label` · `objects` (at most
`MAX_OBJECTS`, oldest first: `id` · `type` · `title` · `sensitive`) · `object_count` — in list
order (host, references without a link last, then name); `total` (references matched);
`next_cursor`; `hosts` — the hosts of the references every other argument matches, each with its
`count`, in list order, at most `MAX_HOSTS`. No bodies, so an answer stays small.
"""

from collections import Counter
from collections.abc import Mapping, Sequence

from atrium.core.contracts.records import JsonValue
from atrium.core.domain.external_refs import Reference, RefFilter, group
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import WriteContext
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.search import DEFAULT_LIMIT, MAX_LIMIT
from atrium.core.store import relations
from atrium.core.store.sensitive import sensitive_ids

MAX_OBJECTS = 20  # objects listed per reference; `object_count` says how many in all
MAX_HOSTS = 100  # hosts listed in `hosts`
TEXT_ARGS = ("host", "label", "ext_id_prefix", "ext_id", "url", "object")


def _text(args: Mapping[str, JsonValue], name: str) -> str | None:
    value = args.get(name)
    if value is not None and not isinstance(value, str):
        raise Rejected(RejectCode.INVALID, (FieldError(name, "not_text"),))
    if value is None:
        return None
    return value.strip() or None


def _paging(args: Mapping[str, JsonValue]) -> tuple[int, int]:
    limit, cursor = args.get("limit", DEFAULT_LIMIT), args.get("cursor")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise Rejected(RejectCode.INVALID, (FieldError("limit", "not_int", {"max": MAX_LIMIT}),))
    if cursor is not None and not (isinstance(cursor, str) and cursor.isdigit()):
        raise Rejected(RejectCode.INVALID, (FieldError("cursor", "not_cursor"),))
    return limit, int(cursor or 0)


def ref_filter(args: Mapping[str, JsonValue]) -> RefFilter:
    found = {name: _text(args, name) for name in TEXT_ARGS}
    return RefFilter(
        host=found["host"],
        label=found["label"],
        ext_id_prefix=found["ext_id_prefix"],
        ext_id=found["ext_id"],
        url=found["url"],
        object_id=found["object"],
    )


def _holders(ctx: WriteContext, ids: set[str]) -> dict[str, tuple[str, str | None]]:
    """Type name and title of each of `ids` that is a live object of a switched-on type — one
    query per type found among them."""
    prefixes = {object_id.partition("-")[0] for object_id in ids}
    found: dict[str, tuple[str, str | None]] = {}
    for typedef in ctx.active.types:
        if typedef.prefix.value not in prefixes:
            continue
        mine = {i for i in ids if i.partition("-")[0] == typedef.prefix.value}
        titles = relations.live_titles(ctx.conn, typedef.table, typedef.title_field, mine)
        found |= {object_id: (typedef.name, title) for object_id, title in titles.items()}
    return found


def _item(
    ref: Reference, holders: Mapping[str, tuple[str, str | None]], sensitive: frozenset[str]
) -> JsonValue:
    objects: list[JsonValue] = [
        {
            "id": object_id,
            "type": holders[object_id][0],
            "title": holders[object_id][1],
            "sensitive": object_id in sensitive,
        }
        for object_id in ref.objects[:MAX_OBJECTS]
    ]
    return {
        "host": ref.host,
        "url": ref.url,
        "ext_id": ref.ext_id,
        "system_id": ref.system_id,
        "label": ref.label,
        "objects": objects,
        "object_count": len(ref.objects),
    }


def _hosts(references: Sequence[Reference]) -> list[JsonValue]:
    counts = Counter(r.host for r in references)  # in list order: hosts first seen in that order
    found: list[JsonValue] = [{"host": h, "count": n} for h, n in counts.items()]
    return found[:MAX_HOSTS]


def list_refs(ctx: WriteContext) -> JsonValue:
    """`external_ref.list` — see the module docstring."""
    args = ctx.command.args
    limit, offset = _paging(args)
    wanted = ref_filter(args)
    rows = relations.live_external_refs(ctx.conn, ctx.hidden)
    holders = _holders(ctx, {s.ref.object_id for s in rows})
    references = group(s.ref for s in rows if s.ref.object_id in holders)
    others = [r for r in references if wanted.keeps(r, by_host=False)]
    chosen = [r for r in others if wanted.keeps(r)]
    shown = chosen[offset : offset + limit]
    sensitive = sensitive_ids(ctx.conn) if shown else frozenset()
    following = offset + limit
    return {
        "items": [_item(r, holders, sensitive) for r in shown],
        "total": len(chosen),
        "next_cursor": str(following) if following < len(chosen) else None,
        "hosts": _hosts(others),
    }
