"""`page.import` — apply an import bundle as one commit (#82 · ADR-019 Amendment 2026-11-23).

`atrium import apply --yes` runs it as an admin through the CLI with the importer's client
(`IMPORT_CLIENT` — required: it is how a later import tells its own pages from edited ones). The
arguments are the bundle as read: `manifest` (the parsed JSON), `bodies` (key → text), an optional
`recommendation` and `plan` — the `digest` of the writes the dry run showed. Inside the transaction
the handler checks the bundle again, reads the pages an earlier import left and builds the same
writes (atrium/core/domain/import_apply.py); when they are not the ones the dry run showed (`plan`
differs — Atrium changed in between) it refuses with `conflict`.

It refuses, before writing anything, a bundle with a sensitive value anywhere, more than
`MAX_IMPORT_PAGES` writes, a tree too deep, a new parent retracted in Atrium, or nothing to write
(`no_change`). Then one commit: for each page in order (parents first), `page.created` with its
`external_ref.added` (the import reference), or the update event (`page.revised` · `.moved` · …).
Every create and update goes through the same checks as `page.create` and `page.revise`
(`checked_create` · `checked_changes`). Last, the `mentions` of every written page are drawn from
its body again in the same commit — a page may name one created after it.

The action is `write` grade and admin-only, with no MCP tool: an admin undoes the whole import with
one `commit.undo` from the console (created pages retracted, updates written back, references
removed) — refused with `changed_after` once any of its pages changed after it.
"""

import sqlite3
from collections.abc import Mapping

from atrium.core.contracts.records import ExternalRef, JsonValue
from atrium.core.domain.import_apply import (
    MAX_IMPORT_PAGES,
    PARENT_RETRACTED,
    REF_TOO_LONG,
    SENSITIVE,
    TOO_DEEP,
    TOO_MANY,
    ImportOps,
    PageWrite,
    build_ops,
)
from atrium.core.domain.import_bundle import (
    IMPORT_CLIENT,
    IMPORT_REF_PREFIX,
    BundleError,
    Manifest,
    Recommendation,
    parse_manifest,
    parse_recommendation,
)
from atrium.core.domain.import_plan import CREATE, ExistingPage
from atrium.core.registry.model import TypeDef
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import WriteContext, mirror_text, summary
from atrium.core.service.entity_writes import checked_create, insert_created
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.page_writes import PAGE, checked_changes, write_change
from atrium.core.service.records import fields_of
from atrium.core.service.relation_writes import ref_json
from atrium.core.store import entities, relations
from atrium.core.store.page_audit import imported_pages

IMPORT_ACTION = "page.import"
IMPORTED = "page.imported"
ARGUMENTS = frozenset({"manifest", "bodies", "recommendation", "plan"})
_REFUSAL_ERRORS: Mapping[str, FieldError] = {
    TOO_MANY: FieldError("pages", "out_of_range", {"max": MAX_IMPORT_PAGES}),
    TOO_DEEP: FieldError("parent", "too_deep"),
    PARENT_RETRACTED: FieldError("parent", "parent_retracted"),
    REF_TOO_LONG: FieldError("ext_id", "too_long"),
}


def existing_pages(conn: sqlite3.Connection, root_label: str) -> list[ExistingPage]:
    """The Atrium pages an earlier import of this source left (by external reference)."""
    rows = imported_pages(conn, f"{IMPORT_REF_PREFIX}{root_label}/", IMPORT_CLIENT)
    return [
        ExistingPage(
            id=row.page.id,
            ext_id=row.ext_id,
            title=row.page.title,
            body=row.page.body,
            kind=row.page.kind,
            summary=row.page.summary,
            parent=row.page.parent,
            retracted=row.retracted,
            last_client=row.last_client,
            imported=tuple((t[0], t[1], t[2], t[3], t[4]) for t in row.imported),
        )
        for row in rows
    ]


def _parsed(args: Mapping[str, JsonValue]) -> tuple[Manifest, Recommendation | None]:
    try:
        manifest = parse_manifest(args.get("manifest"))
    except BundleError as invalid:
        raise Rejected(RejectCode.INVALID, (FieldError("manifest", "invalid_bundle"),)) from invalid
    raw = args.get("recommendation")
    try:
        return manifest, None if raw is None else parse_recommendation(raw, manifest)
    except BundleError as invalid:
        raise Rejected(
            RejectCode.INVALID, (FieldError("recommendation", "invalid_bundle"),)
        ) from invalid


def _bodies(args: Mapping[str, JsonValue], manifest: Manifest) -> dict[str, str]:
    """`bodies` — one text for every page of the manifest, nothing else."""
    raw = args.get("bodies")
    ok = (
        isinstance(raw, dict)
        and set(raw) == set(manifest.keys())
        and all(isinstance(text, str) for text in raw.values())
    )
    if not ok or not isinstance(raw, dict):
        raise Rejected(RejectCode.INVALID, (FieldError("bodies", "invalid_bundle"),))
    return {str(key): str(text) for key, text in raw.items()}


def _ops(ctx: WriteContext, typedef: TypeDef) -> ImportOps:
    args = ctx.command.args
    unknown = sorted(set(args) - ARGUMENTS)
    if unknown:
        raise Rejected(RejectCode.INVALID, tuple(FieldError(n, "unknown_field") for n in unknown))
    if ctx.command.client != IMPORT_CLIENT:  # how a later import tells its own pages apart
        raise Rejected(RejectCode.INVALID, (FieldError("client", "not_applicable"),))
    manifest, recommendation = _parsed(args)
    bodies = _bodies(args, manifest)
    existing = existing_pages(ctx.conn, manifest.root_label)
    number = entities.peek_number(ctx.conn, typedef.prefix.value)
    return build_ops(manifest, bodies, existing, recommendation, number)


def _refuse(ops: ImportOps, expected: JsonValue) -> None:
    """Refuse an import that may not be applied, or that is not the one the dry run showed."""
    refusals = ops.refusals()
    if SENSITIVE in refusals:
        kinds = sorted({kind for _, found in ops.plan.sensitive for kind in found})
        errors = tuple(FieldError("pages", "sensitive", {"kind": kind}) for kind in kinds)
        raise Rejected(RejectCode.INVALID, errors)
    if refusals:
        raise Rejected(RejectCode.INVALID, tuple(_REFUSAL_ERRORS[code] for code in refusals))
    if expected != ops.digest:
        raise Rejected(RejectCode.CONFLICT, params={"plan": ops.digest})
    if not ops.writes:
        raise Rejected(RejectCode.NO_CHANGE)


def _create(ctx: WriteContext, typedef: TypeDef, write: PageWrite) -> None:
    if relations.objects_with_ref(ctx.conn, None, write.ext_id):  # on an object of another type
        raise Rejected(RejectCode.CONFLICT, (FieldError("ext_id", "duplicate"),))
    fields = {name: value for name, value in write.fields().items() if value is not None}
    values = checked_create(ctx, typedef, fields)
    new_id = f"{typedef.prefix.value}-{entities.next_number(ctx.conn, typedef.prefix.value)}"
    if new_id != write.id:
        raise RuntimeError(f"page ids moved while importing: {new_id} is not {write.id}")
    insert_created(ctx, typedef, new_id, values)
    seq = ctx.seq if ctx.seq is not None else 0
    ref = ExternalRef(new_id, seq, None, write.ext_id, None, None)
    ref_id = relations.add_external_ref(ctx.conn, ref)
    ctx.event("external_ref.added", new_id, 1, None, ref_json(ref, ref_id))


def _update(ctx: WriteContext, typedef: TypeDef, write: PageWrite) -> None:
    row = entities.fetch_entity(ctx.conn, typedef.table, write.id)
    if row is None:
        raise Rejected(RejectCode.NOT_FOUND, params={"id": write.id})
    current = fields_of(typedef, row)
    changes = checked_changes(ctx, typedef, row, current, write.fields())
    write_change(ctx, typedef, row, current, changes)


def _fill_mentions(ctx: WriteContext, typedef: TypeDef, page_ids: list[str]) -> None:
    """Draw each written page's text relations from its body once more, now that every page of
    the import exists (an earlier page may name a later one)."""
    seq = ctx.seq if ctx.seq is not None else 0
    for relation in (r for r in typedef.relations if r.from_text is not None):
        for page_id in page_ids:
            row = entities.fetch_entity(ctx.conn, typedef.table, page_id)
            text = None if row is None else row.get(str(relation.from_text))
            mirror_text(ctx.conn, ctx.active, seq, page_id, relation, text, ctx.home)


def import_pages(ctx: WriteContext) -> None:
    """`page.import` — every write of the bundle as one commit."""
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    typedef = ctx.active.get(PAGE)
    ops = _ops(ctx, typedef)
    _refuse(ops, ctx.command.args.get("plan"))
    created, updated = ops.count(CREATE), len(ops.writes) - ops.count(CREATE)
    args: dict[str, JsonValue] = {
        "target": ops.writes[0].id,
        "count": len(ops.writes),
        "created": created,
        "updated": updated,
        "source": ops.source,
    }
    ctx.open_commit(summary(IMPORTED, **args))
    for write in ops.writes:
        (_create if write.action == CREATE else _update)(ctx, typedef, write)
    _fill_mentions(ctx, typedef, [write.id for write in ops.writes])


IMPORT_HANDLERS = {IMPORT_ACTION: import_pages}
