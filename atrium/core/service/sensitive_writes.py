"""Marking a page or a task sensitive — `page.set_sensitive` · `task.set_sensitive` (ADR-021).

Both are human and admin, with no MCP tool: an AI can never mark, unmark or (through a move —
atrium/core/service/page_writes.py) change what is sensitive. `update`, `revise_page` and every
create refuse the field (it is `managed`), so this is the only path that writes it. The command
names the object as `target` and carries `{"sensitive": true | false}`; a retracted object may be
marked too, so what sits under a retracted page stays covered. The event is
`<type>.sensitivity_changed` with the mark before and after; the Activity line says marked or
unmarked. Being human-grade, the commit has no Undo — the other value is set the same way.
"""

from atrium.core.contracts.records import JsonValue
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import WriteContext, summary
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.records import fields_of, index_row
from atrium.core.store import entities, search_index

SENSITIVE = "sensitive"
CHANGED = "sensitivity_changed"


def _wanted(ctx: WriteContext) -> bool:
    """The command's `sensitive` — a bool, and the only argument."""
    args = ctx.command.args
    unknown = sorted(set(args) - {SENSITIVE})
    if unknown:
        raise Rejected(RejectCode.INVALID, tuple(FieldError(n, "unknown_field") for n in unknown))
    value = args.get(SENSITIVE)
    if not isinstance(value, bool):
        code = "required" if value is None else "not_bool"
        raise Rejected(RejectCode.INVALID, (FieldError(SENSITIVE, code),))
    return value


def set_sensitive(ctx: WriteContext) -> None:
    """Mark or unmark the target page or task (`base_ver` optional)."""
    type_name = ctx.entry.id.partition(".")[0]
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    typedef, row = ctx.resolve(ctx.command.target, "target")
    if typedef.name != type_name:
        raise Rejected(RejectCode.INVALID, (FieldError("target", "not_ref"),))
    wanted = _wanted(ctx)
    if bool(row[SENSITIVE]) == wanted:
        raise Rejected(RejectCode.NO_CHANGE)
    ctx.check_version(int(str(row["ver"])))
    entity_id, ver = str(row["id"]), int(str(row["ver"])) + 1
    key = f"{type_name}.{'marked_sensitive' if wanted else 'unmarked_sensitive'}"
    title = fields_of(typedef, row).get(typedef.title_field)
    ctx.open_commit(summary(key, target=entity_id, title=title))
    entities.update_entity(
        ctx.conn, typedef.table, entity_id, {SENSITIVE: wanted, "ver": ver, "updated_at": ctx.now}
    )
    if not row["retracted"]:  # a retracted object keeps its blank index row
        merged = {**fields_of(typedef, row), SENSITIVE: wanted}
        search_index.put(ctx.conn, index_row(typedef, entity_id, ctx.now, merged))
    before: dict[str, JsonValue] = {SENSITIVE: not wanted}
    ctx.event(f"{type_name}.{CHANGED}", entity_id, ver, before, {SENSITIVE: wanted})


SENSITIVE_HANDLERS = {"page.set_sensitive": set_sensitive, "task.set_sensitive": set_sensitive}
