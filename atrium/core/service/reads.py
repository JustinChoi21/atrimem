"""Read actions — `<type>.get` · `.list` · `.search` · `schema.describe` · `activity.list`.

Results are JSON-compatible dicts: the shape the MCP tools (I-08) and the console (I-06) build on.
Retracted objects are left out of lists and search by default; a direct `get` still shows them.
A `get` leaves out the mentions (`from_text` relations — #66) that come from a retracted object: a
retracted page no longer speaks, though its rows stay for when it is restored. Each link carries the
`title` of the object at its other end (#67).

A call that may not read sensitive items (an AI connection with its switch off — ADR-021 ⑧ · #122)
finds them nowhere: `get` and `page.history` answer the same `not_found` as for a missing id, and
lists, counts, search hits and links leave them out inside the store queries (`ctx.hidden`).
Activity leaves out every commit that touches one of them, whole (#123).
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace

from atrium.core.contracts.ids import InvalidIdError, Prefix, parse_entity_id
from atrium.core.contracts.records import Commit, JsonValue, Link, Via
from atrium.core.domain.page import ancestors
from atrium.core.registry.mcp import describe_schema
from atrium.core.registry.model import ORDERABLE_COMMON, TypeDef
from atrium.core.registry.registry import UnknownTypeError
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import StoreLookup, WriteContext
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.page_writes import PAGE, UPDATE_EVENTS
from atrium.core.service.records import entity_json, entity_of
from atrium.core.service.search import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    excerpt,
    named_id,
    prepare,
    query_problem,
)
from atrium.core.service.task_writes import note_json
from atrium.core.store import (
    changelog,
    entities,
    page_revisions,
    relations,
    search_index,
    task_notes,
)
from atrium.core.store.entities import COMPARISONS
from atrium.core.store.sensitive import touching_commits

# `actor_kind` → the actor id prefix: team members are Persons, service tokens act as Systems.
ACTOR_KINDS = {"person": Prefix.PERSON.value, "system": Prefix.SYSTEM.value}
# A list narrowed by `query` looks at this many search hits at most (the console's in-list search).
LIST_SEARCH_LIMIT = 1000
# Fields a search hit of these types carries besides its title, so a result says what it is (#43).
HIT_FIELDS: dict[str, tuple[str, ...]] = {"page": ("kind", "summary")}


def _limit(args: Mapping[str, JsonValue]) -> int:
    value = args.get("limit", DEFAULT_LIMIT)
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_LIMIT:
        raise Rejected(RejectCode.INVALID, (FieldError("limit", "not_int", {"max": MAX_LIMIT}),))
    return value


def _offset(args: Mapping[str, JsonValue]) -> int:
    cursor = args.get("cursor")
    if cursor is None:
        return 0
    if not isinstance(cursor, str) or not cursor.isdigit():
        raise Rejected(RejectCode.INVALID, (FieldError("cursor", "not_cursor"),))
    return int(cursor)


def _page(items: list[JsonValue], limit: int, offset: int) -> dict[str, JsonValue]:
    next_cursor = str(offset + limit) if len(items) == limit else None
    return {"items": items, "next_cursor": next_cursor}


def _linked(ctx: WriteContext, entity_id: str, links: list[Link]) -> dict[str, relations.LinkedRow]:
    """Title and state of every object at the far end of `links` — one query per switched-on type
    found there, however many links there are (#67)."""
    prefixes = {other.partition("-")[0] for k in links for other in (k.from_id, k.to_id)}
    found: dict[str, relations.LinkedRow] = {}
    for typedef in ctx.active.types:
        if typedef.prefix.value in prefixes:
            title = typedef.title_field
            found |= relations.linked_rows(ctx.conn, typedef.table, title, entity_id)
    return found


def _from_retracted_text(
    ctx: WriteContext, entity_id: str, link: Link, linked: Mapping[str, relations.LinkedRow]
) -> bool:
    """A mention of `entity_id` (a `from_text` relation) made by a retracted object (#66)."""
    if link.to_id != entity_id:
        return False
    try:
        source = ctx.active.type_of(parse_entity_id(link.from_id))
    except (InvalidIdError, UnknownTypeError):
        return False
    if not any(r.rel == link.rel and r.from_text for r in source.relations):
        return False
    row = linked.get(link.from_id)
    return row is None or row.retracted


def _links(ctx: WriteContext, entity_id: str) -> list[JsonValue]:
    """The object's live links, each with the far end's `title` (None for a switched-off type)."""
    links = relations.links_of(ctx.conn, entity_id, ctx.hidden)
    linked = _linked(ctx, entity_id, links)
    found: list[JsonValue] = []
    for link in links:
        if _from_retracted_text(ctx, entity_id, link, linked):
            continue
        other = linked.get(link.to_id if link.from_id == entity_id else link.from_id)
        title = None if other is None else other.title
        found.append({"from": link.from_id, "rel": link.rel, "to": link.to_id, "title": title})
    return found


def _visible(ctx: WriteContext) -> tuple[TypeDef, dict[str, object]]:
    """The object the `id` argument names, as `ctx.resolve` finds it — and, for a call that may not
    read it, the very refusal a missing id gets (ADR-021 ⑧), before anything else is checked."""
    object_id = ctx.command.args.get("id")
    if isinstance(object_id, str) and object_id in ctx.hidden:
        raise Rejected(RejectCode.NOT_FOUND, params={"id": object_id})
    return ctx.resolve(object_id, "id")


def get(ctx: WriteContext) -> JsonValue:
    typedef, row = _visible(ctx)
    if typedef.name != ctx.typedef.name:
        raise Rejected(RejectCode.INVALID, (FieldError("id", "not_ref"),))
    entity_id = str(row["id"])
    links = _links(ctx, entity_id)
    refs: list[JsonValue] = [
        {
            "ref": s.id,
            "system_id": s.ref.system_id,
            "ext_id": s.ref.ext_id,
            "url": s.ref.url,
            "label": s.ref.label,
        }
        for s in relations.external_refs_of(ctx.conn, entity_id)
    ]
    found: dict[str, JsonValue] = {"type": typedef.name, **entity_json(entity_of(typedef, row))}
    found |= {"links": links, "external_refs": refs}
    if typedef.prefix is Prefix.TASK:
        found["notes"] = [_note_entry(n) for n in task_notes.notes_of(ctx.conn, entity_id)]
    if typedef.prefix is Prefix.PAGE:
        latest = page_revisions.latest_revision(ctx.conn, entity_id)
        found["revision"] = None if latest is None else _revision_entry(latest)
        found["revision_count"] = page_revisions.revision_count(ctx.conn, entity_id)
        found["path"] = page_path(ctx, entity_id)
    return found


def page_path(ctx: WriteContext, page_id: str) -> list[JsonValue]:
    """The page's ancestors from the top-level page down to its parent — `id` · `title` (#65)."""
    lookup = StoreLookup(ctx.conn, ctx.active)
    path: list[JsonValue] = []
    for ancestor in reversed(ancestors(page_id, lookup)):
        row = lookup.fetch("page", ancestor)
        title = None if row is None else str(row.get("title"))
        path.append({"id": ancestor, "title": title})
    return path


def _revision_entry(revision: page_revisions.Revision) -> dict[str, JsonValue]:
    """A page revision without its body — who saved it, when and through which path."""
    return {
        "revision": revision.id,
        "n": revision.n,
        "title": revision.title,
        "author": revision.author,
        "via": revision.via.value,
        "client": revision.client,
        "at": revision.at,
        "commit": revision.created_seq,
    }


def page_history(ctx: WriteContext) -> JsonValue:
    """`page.history` — `id` · every revision newest first, and with `n` that revision's body."""
    typedef, row = _visible(ctx)
    if typedef.prefix is not Prefix.PAGE:
        raise Rejected(RejectCode.INVALID, (FieldError("id", "not_ref"),))
    page_id = str(row["id"])
    items: list[JsonValue] = [
        _revision_entry(r) for r in page_revisions.revisions_of(ctx.conn, page_id)
    ]
    found: dict[str, JsonValue] = {"id": page_id, "items": items, "selected": None}
    n = _optional_int(ctx.command.args, "n")
    if n is not None:
        chosen = page_revisions.get_revision(ctx.conn, page_id, n)
        if chosen is None:
            raise Rejected(RejectCode.NOT_FOUND, params={"id": f"{page_id}.r{n}"})
        found["selected"] = {**_revision_entry(chosen), "body": chosen.body}
    return found


def _note_entry(note: task_notes.Note) -> JsonValue:
    """A progress note for `get` — retracted ones stay, marked, with their reason (REQ-031)."""
    return {
        **note_json(note),
        "retracted": note.retracted,
        "retracted_reason": note.retracted_reason,
    }


_OPERAND = (str, int, float)
_FILTER_OPS = frozenset(COMPARISONS) | {"present"}


def _filter_ok(value: JsonValue) -> bool:
    """A value (=), null (empty), a list of values (any of) or {lt|lte|gt|gte|ne|present}."""
    if value is None or isinstance(value, (*_OPERAND, bool)):
        return True
    if isinstance(value, list):
        return all(isinstance(v, _OPERAND) for v in value)
    if isinstance(value, dict) and value and set(value) <= _FILTER_OPS:
        return all(
            isinstance(v, bool) if op == "present" else isinstance(v, (*_OPERAND, type(None)))
            for op, v in value.items()
        )
    return False


def _filters(ctx: WriteContext) -> dict[str, JsonValue]:
    given = ctx.command.args.get("filters") or {}
    allowed = set(ctx.typedef.listing.filters) | set(ORDERABLE_COMMON)
    if not isinstance(given, dict) or not set(given) <= allowed:
        raise Rejected(RejectCode.INVALID, (FieldError("filters", "unknown_field"),))
    bad = sorted(name for name, value in given.items() if not _filter_ok(value))
    if bad:
        raise Rejected(RejectCode.INVALID, tuple(FieldError(n, "not_filter") for n in bad))
    hide = ctx.typedef.listing.hide  # e.g. cancelled events, unless `status` is filtered (#242)
    if hide is not None and hide.field not in given:
        return {**given, hide.field: {"ne": hide.values[0]}}
    return dict(given)


def _order(ctx: WriteContext) -> list[tuple[str, bool]]:
    """`sort` (a list column, `created_at` or `updated_at`) and `descending`; the registry's
    order (with its tie-breakers) when `sort` is absent."""
    listing, args = ctx.typedef.listing, ctx.command.args
    sort = args.get("sort")
    if sort is None:
        return list(listing.order())
    if not isinstance(sort, str) or sort not in (*listing.columns, *ORDERABLE_COMMON):
        raise Rejected(RejectCode.INVALID, (FieldError("sort", "unknown_field"),))
    return [(sort, args.get("descending") is True)]


def _named(ctx: WriteContext, query: str, types: Sequence[str]) -> tuple[TypeDef, str] | None:
    """The type and id of the object the whole `query` names (#115) when it is one of `types` —
    None for any other query. Whether that object exists is the caller's question."""
    entity = named_id(query)
    if entity is None:
        return None
    try:
        typedef = ctx.active.type_of(entity)
    except UnknownTypeError:
        return None
    return (typedef, str(entity)) if typedef.name in types else None


def _check_query(query: str) -> None:
    """Refuse a query past the search cost limits (`query_problem` — audit C6)."""
    problem = query_problem(query)
    if problem is not None:
        raise Rejected(RejectCode.INVALID, (problem,))


def _matching_ids(ctx: WriteContext) -> tuple[list[str] | None, str | None]:
    """Ids of this type the `query` words find, best rank first (ADR-014 · #108), led by the id the
    whole query names when it is of this type (#115); and that id. (None, None) without a query."""
    query = ctx.command.args.get("query")
    if query is None:
        return None, None
    if not isinstance(query, str):
        raise Rejected(RejectCode.INVALID, (FieldError("query", "not_text"),))
    _check_query(query)
    prepared = prepare(query, [ctx.typedef.name], weights=ctx.search_weights)
    if prepared is None:
        return None, None
    wide = replace(prepared, limit=LIST_SEARCH_LIMIT, offset=0)
    found = [hit.id for hit in search_index.run(ctx.conn, wide, hidden=ctx.hidden)]
    named = _named(ctx, query, [ctx.typedef.name])
    if named is None or named[1] in ctx.hidden:
        return found, None
    first = named[1]
    return [first, *(i for i in found if i != first)], first


def list_(ctx: WriteContext) -> JsonValue:
    """One page in the registry's order, or by `sort`; `query` narrows it like `search` and,
    without `sort`, orders it by the same rank (#111 — the search index decides the order). A
    `query` that is one id of this type lists that object first, sorted or not, when the other
    conditions keep it (#115).

    `total` counts every row the same conditions match, for the console's result count and pages.
    """
    typedef, args = ctx.typedef, ctx.command.args
    limit, offset = _limit(args), _offset(args)
    filters, (ids, first) = _filters(ctx), _matching_ids(ctx)
    retracted = args.get("include_retracted") is True
    rows = entities.list_entities(
        ctx.conn,
        typedef.table,
        filters,
        include_retracted=retracted,
        order_by=_order(ctx),
        limit=limit,
        offset=offset,
        ids=ids,
        ranked=args.get("sort") is None,
        first=first,
        hidden=ctx.hidden,
    )
    items: list[JsonValue] = [entity_json(entity_of(typedef, row)) for row in rows]
    if typedef.prefix is Prefix.TASK:
        counts = task_notes.live_counts(ctx.conn, [str(row["id"]) for row in rows])
        items = [
            {**item, "note_count": counts.get(str(row["id"]), 0)}
            for item, row in zip(items, rows, strict=True)
            if isinstance(item, dict)
        ]
    total = entities.count_entities(ctx.conn, typedef.table, filters, retracted, ids, ctx.hidden)
    return {**_page(items, limit, offset), "total": total}


def search(ctx: WriteContext, types: list[str]) -> JsonValue:
    args = ctx.command.args
    query = args.get("query")
    if not isinstance(query, str):
        raise Rejected(RejectCode.INVALID, (FieldError("query", "not_text"),))
    _check_query(query)
    limit, offset = _limit(args), _offset(args)
    named = _named_hit(ctx, query, types)
    prepared = prepare(query, types, limit, offset, ctx.search_weights)
    if named is not None and prepared is not None:
        # The named object holds the first place, so this page's text matches start one earlier.
        prepared = replace(prepared, limit=offset + limit, offset=0)
    hits = (
        []
        if prepared is None
        else search_index.run(ctx.conn, prepared, with_body=True, hidden=ctx.hidden)
    )
    if named is not None:
        hits = [named, *(h for h in hits if h.id != named.id)][offset : offset + limit]
    items: list[JsonValue] = [_hit(ctx, h, query) for h in hits]
    return _page(items, limit, offset)


def _named_hit(ctx: WriteContext, query: str, types: list[str]) -> search_index.Hit | None:
    """The live object the whole `query` names (#115) as a search hit — None when the query is no
    id of `types`, or the object does not exist, is retracted or is hidden from this call."""
    named = _named(ctx, query, types)
    if named is None:
        return None
    typedef, entity_id = named
    if entity_id in ctx.hidden:
        return None
    row = entities.fetch_entity(ctx.conn, typedef.table, entity_id)
    if row is None or row.get("retracted"):
        return None
    return search_index.hit_of(ctx.conn, entity_id)


def _hit(ctx: WriteContext, hit: search_index.Hit, query: str) -> JsonValue:
    found: dict[str, JsonValue] = {
        "type": hit.type,
        "id": hit.id,
        "title": hit.title,
        "updated_at": hit.updated_at,
        "excerpt": excerpt(hit.body, query),
    }
    return found | _hit_fields(ctx, hit.type, hit.id)


def _hit_fields(ctx: WriteContext, type_name: str, entity_id: str) -> dict[str, JsonValue]:
    """The `HIT_FIELDS` of one hit as they are now — empty for other types."""
    names = HIT_FIELDS.get(type_name, ())
    if not names or type_name not in ctx.active.names():
        return {}
    row = entities.fetch_entity(ctx.conn, ctx.active.get(type_name).table, entity_id)
    return {name: None if row is None else row.get(name) for name in names}


def describe(ctx: WriteContext) -> JsonValue:
    described: JsonValue = json.loads(json.dumps(describe_schema(ctx.active)))
    return described


def _commit_json(commit: Commit) -> JsonValue:
    return {
        "seq": commit.seq,
        "ts": commit.ts,
        "cmd": commit.cmd,
        "action": commit.action,
        "actor": commit.actor,
        "via": commit.via.value,
        "client": commit.client,
        "undo_of": commit.undo_of,
        "undone_by": commit.undone_by,
        "summary": json.loads(commit.summary),
        "events": [
            {
                "n": e.n,
                "type": e.type,
                "target": e.target,
                "ver": e.ver,
                "before": dict(e.before) if e.before is not None else None,
                "after": dict(e.after) if e.after is not None else None,
            }
            for e in commit.events
        ],
    }


def _optional_text(args: Mapping[str, JsonValue], name: str) -> str | None:
    value = args.get(name)
    if value is not None and not isinstance(value, str):
        raise Rejected(RejectCode.INVALID, (FieldError(name, "not_text"),))
    return value


def _optional_int(args: Mapping[str, JsonValue], name: str) -> int | None:
    value = args.get(name)
    if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
        raise Rejected(RejectCode.INVALID, (FieldError(name, "not_int"),))
    return value


def _choice(args: Mapping[str, JsonValue], name: str, allowed: Mapping[str, str]) -> str | None:
    value = _optional_text(args, name)
    if value is not None and value not in allowed:
        raise Rejected(RejectCode.INVALID, (FieldError(name, "not_in_values"),))
    return None if value is None else allowed[value]


def _routine(ctx: WriteContext) -> changelog.RoutineUpdates | None:
    """`skip_page_kinds` — page kinds whose updates are left out (Review — `[review]` · #155): a
    list of the page type's `kind` values. The console's Review passes it; MCP's `list_activity`
    has no such argument. Nothing is left out when the list is empty or pages are off."""
    raw = ctx.command.args.get("skip_page_kinds")
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(kind, str) for kind in raw):
        raise Rejected(RejectCode.INVALID, (FieldError("skip_page_kinds", "not_text"),))
    if PAGE not in ctx.active.names():
        return None
    typedef = ctx.active.get(PAGE)
    known = {value for spec in typedef.fields if spec.name == "kind" for value in spec.values}
    if not set(raw) <= known:
        raise Rejected(RejectCode.INVALID, (FieldError("skip_page_kinds", "not_in_values"),))
    kinds = frozenset(str(kind) for kind in raw)
    return changelog.RoutineUpdates(typedef.table, UPDATE_EVENTS, kinds) if kinds else None


def _commit_filter(ctx: WriteContext) -> changelog.CommitFilter:
    """`actor` (P-n · S-n) · `actor_kind` (person · system) · `via` (web · mcp · cli · system) ·
    `target` (an object id) · `type` (a switched-on type) · `since` · `until` (UTC ISO times,
    `until` exclusive) · `after` (commits newer than this seq) · `query` (text in the summary) ·
    `skip_page_kinds` (`_routine`) · `exclude_client` (not this client's commits — issue 244).
    """
    args = ctx.command.args
    vias = {v.value: v.value for v in Via}
    prefixes = {t.name: t.prefix.value for t in ctx.active.types}
    via = _choice(args, "via", vias)
    return changelog.CommitFilter(
        actor=_optional_text(args, "actor"),
        via=None if via is None else Via(via),
        target=_optional_text(args, "target"),
        actor_prefix=_choice(args, "actor_kind", ACTOR_KINDS),
        target_prefix=_choice(args, "type", prefixes),
        since=_optional_text(args, "since"),
        until=_optional_text(args, "until"),
        after_seq=_optional_int(args, "after"),
        text=_optional_text(args, "query") or None,
        routine=_routine(ctx),
        exclude_client=_optional_text(args, "exclude_client") or None,
    )


def activity(ctx: WriteContext, values: bool = True) -> JsonValue:
    """Commits newest first (REQ-070). `before` (a seq) or `cursor` (an offset) pages; `total`
    counts every commit the filters match. A call that may not read sensitive items finds no
    commit touching one — left out whole, in the query, by the marks as they are now (#123).
    Without `values` (the console's Today — #218) each event's `before` · `after` is None."""
    args = ctx.command.args
    limit, offset = _limit(args), _offset(args)
    before = _optional_int(args, "before")
    left_out = touching_commits(ctx.conn, ctx.hidden)  # once, for the page and its `total`
    only = replace(_commit_filter(ctx), left_out=left_out)
    commits = changelog.recent_commits(ctx.conn, limit, before, only, offset, values)
    items = [_commit_json(c) for c in commits]
    next_before = commits[-1].seq if len(commits) == limit else None
    page = _page(items, limit, offset)
    total = changelog.count_commits(ctx.conn, only)
    return {**page, "next_before": next_before, "total": total}


def commit(ctx: WriteContext) -> JsonValue:
    """One commit with its events (SCR-051) — `seq`; one touching an item this call may not read
    is `not_found` like a missing seq (#123)."""
    seq = _optional_int(ctx.command.args, "seq")
    found = None if seq is None else changelog.get_commit(ctx.conn, seq, ctx.hidden)
    if found is None:
        raise Rejected(RejectCode.NOT_FOUND, params={"seq": seq})
    return _commit_json(found)


# -- the console's lists, many rows at once (#218) ------------------------------------------------
# Each answers, for every id given, what one `<type>.get` or `activity.list` call answers about
# it — the parts a list row shows — in one or two queries. `Service` authorizes the call as that
# action first. A person's path only; an id in `ctx.hidden` is left out all the same.


def titles(ctx: WriteContext, ids: Sequence[str]) -> dict[str, JsonValue]:
    """The title field of each object of `ctx.typedef` that `get` finds — `fields[title_field]`.
    An id it would not find is not in the answer."""
    typedef = ctx.typedef
    kept = [object_id for object_id in ids if object_id not in ctx.hidden]
    found = entities.column_values(ctx.conn, typedef.table, typedef.title_field, kept)
    return {str(object_id): value for object_id, value in found.items()}


def filter_values(ctx: WriteContext, name: str, limit: int) -> list[JsonValue]:
    """The distinct values `name` holds on the objects `list` would show (live, not hidden), in
    order, at most `limit`. `name` must be one of the type's list filters."""
    if name not in ctx.typedef.listing.filters:
        raise Rejected(RejectCode.INVALID, (FieldError("filters", "unknown_field"),))
    found = entities.distinct_values(ctx.conn, ctx.typedef.table, name, ctx.hidden, limit)
    return list(found)


def outgoing(ctx: WriteContext, ids: Sequence[str], rel: str) -> dict[str, list[str]]:
    """The far ends of each object's live `rel` links from it — the `to` of `get`'s `links` whose
    `from` is the object and `rel` is `rel`, in the same order."""
    kept = [object_id for object_id in ids if object_id not in ctx.hidden]
    return relations.outgoing(ctx.conn, kept, rel, ctx.hidden)


def last_changes(ctx: WriteContext, targets: Sequence[str]) -> dict[str, JsonValue]:
    """The newest commit touching each target — the first item `activity.list` with that `target`
    gives — without its events. A target no commit touches is not in the answer."""
    left_out = touching_commits(ctx.conn, ctx.hidden)
    found = changelog.latest_commits(ctx.conn, targets, left_out)
    return {target: _commit_json(commit) for target, commit in found.items()}
