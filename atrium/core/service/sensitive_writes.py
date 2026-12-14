"""Marking a page, a task or an event sensitive — `page.set_sensitive` · `task.set_sensitive` ·
`event.set_sensitive` (ADR-021) — and the sensitive calendars, `event.set_sensitive_calendars`
(ADR-025 ⑥ · #243).

Both are human and admin, with no MCP tool: an AI can never mark, unmark or (through a move —
atrium/core/service/page_writes.py) change what is sensitive. `update`, `revise_page` and every
create refuse the field (it is `managed`), so this is the only path that writes it. The command
names the object as `target` and carries `{"sensitive": true | false}`; a retracted object may be
marked too, so what sits under a retracted page stays covered. The event is
`<type>.sensitivity_changed` with the mark before and after; the Activity line says marked or
unmarked. Being human-grade, the commit has no Undo — the other value is set the same way.

The sensitive calendars are a list of calendar names (`{"calendars": [...]}`, the whole list each
time): every event of a listed calendar is sensitive (atrium/core/store/sensitive.py). Same grade —
human, admin, no MCP tool — so no AI can shrink the list to read what it hides.
"""

from atrium.core.contracts.records import JsonValue
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import WriteContext, summary
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.records import fields_of, index_row
from atrium.core.store import entities, search_index, sensitive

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


CALENDARS = "calendars"
CALENDARS_TARGET = "sensitive_calendars"  # the setting, as an Activity event names it
CALENDARS_VER = 1  # a setting has no version of its own
MAX_CALENDARS = 100
MAX_CALENDAR_NAME = 100  # the event's `calendar` field holds at most this


def _calendar_names(ctx: WriteContext) -> frozenset[str]:
    """The command's `calendars` — a list of names, each trimmed, one line, at most 100 long."""
    args = ctx.command.args
    unknown = sorted(set(args) - {CALENDARS})
    if unknown:
        raise Rejected(RejectCode.INVALID, tuple(FieldError(n, "unknown_field") for n in unknown))
    value = args.get(CALENDARS)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise Rejected(RejectCode.INVALID, (FieldError(CALENDARS, "not_text"),))
    names = frozenset(str(v).strip() for v in value) - {""}
    too_long = any(len(n) > MAX_CALENDAR_NAME or "\n" in n for n in names)
    if too_long or len(names) > MAX_CALENDARS:
        params: dict[str, JsonValue] = {"max": MAX_CALENDAR_NAME}
        raise Rejected(RejectCode.INVALID, (FieldError(CALENDARS, "too_long", params),))
    return names


def set_sensitive_calendars(ctx: WriteContext) -> None:
    """Replace the list of sensitive calendars."""
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    wanted = _calendar_names(ctx)
    current = sensitive.sensitive_calendars(ctx.conn)
    if frozenset(current) == wanted:
        raise Rejected(RejectCode.NO_CHANGE)
    ctx.open_commit(summary("event.sensitive_calendars_set", count=len(wanted)))
    sensitive.set_sensitive_calendars(ctx.conn, wanted)
    was: list[JsonValue] = [*current]
    now: list[JsonValue] = [*sorted(wanted)]
    ctx.event(
        f"event.{CALENDARS_TARGET}_changed",
        CALENDARS_TARGET,
        CALENDARS_VER,
        {CALENDARS: was},
        {CALENDARS: now},
    )


SENSITIVE_HANDLERS = {
    "page.set_sensitive": set_sensitive,
    "task.set_sensitive": set_sensitive,
    "event.set_sensitive": set_sensitive,
    "event.set_sensitive_calendars": set_sensitive_calendars,
}
