"""A member's own language — `person.set_locale` (issue 170).

The sidebar's language switch writes the member's `locale` on their own person record. The common
`person.update` cannot serve it: on a member it is human and admin, so a plain member could not
change their own language. This action is narrow instead: human (no MCP tool — the AI never
changes it), any member, only the caller's own record (`target` must be the actor), and only
`locale`, a non-empty value the person type's field accepts. Which locales exist is the console's
knowledge (`atrium.core.i18n`, a layer the service does not import): `POST /nav/language` sends only
a locale the console ships.

It runs the same checks as the common update for the one field it writes: the field's rules, the
person type's rules (`check_rules`) on the record as it will be, and the REQ-008 boundary.

It is recorded like any other edit of a person record: the event is `person.updated` with the
locale before and after, and the Activity line is the common "updated" sentence. Being human-grade,
the commit has no Undo — the other language is set the same way. Made through the console (`via`
web), it never enters Review (REQ-074 lists only MCP commits).
"""

from atrium.core.contracts.records import JsonValue
from atrium.core.domain.rules import Change, check_rules
from atrium.core.registry.validate import FieldError, build_validator
from atrium.core.service.context import WriteContext, summary
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.records import fields_of, index_row
from atrium.core.store import entities, search_index

PERSON = "person"
LOCALE = "locale"


def _wanted(ctx: WriteContext, current: dict[str, JsonValue]) -> str:
    """The command's `locale` — the only argument, non-empty, checked by the person type's field
    rules (text, length)."""
    args = ctx.command.args
    unknown = sorted(set(args) - {LOCALE})
    if unknown:
        raise Rejected(RejectCode.INVALID, tuple(FieldError(n, "unknown_field") for n in unknown))
    validated = build_validator(ctx.active.get(PERSON)).update(current, {LOCALE: args.get(LOCALE)})
    errors = tuple(e for e in validated.errors if e.field == LOCALE)
    if errors:
        raise Rejected(RejectCode.INVALID, errors)
    value = validated.values.get(LOCALE)
    if not isinstance(value, str) or not value:
        raise Rejected(RejectCode.INVALID, (FieldError(LOCALE, "required"),))
    return value


def set_locale(ctx: WriteContext) -> None:
    """Set the actor's own `locale` (`target` = the actor; `base_ver` optional)."""
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    if ctx.command.target != ctx.command.actor:
        raise Rejected(RejectCode.FORBIDDEN, params={"action": ctx.entry.id})
    typedef, row = ctx.resolve(ctx.command.target, "target")
    if typedef.name != PERSON:
        raise Rejected(RejectCode.INVALID, (FieldError("target", "not_ref"),))
    current = fields_of(typedef, row)
    wanted = _wanted(ctx, current)
    if current.get(LOCALE) == wanted:
        raise Rejected(RejectCode.NO_CHANGE)
    merged = {**current, LOCALE: wanted}
    errors = check_rules(Change(PERSON, str(row["id"]), current, merged), ctx)
    if errors:
        raise Rejected(RejectCode.INVALID, tuple(errors))
    ctx.check_boundary({LOCALE: wanted})  # REQ-008, as every update of a free-text field
    ctx.check_version(int(str(row["ver"])))
    entity_id, ver = str(row["id"]), int(str(row["ver"])) + 1
    event_type = f"{PERSON}.updated"
    title = current.get(typedef.title_field)
    ctx.open_commit(summary(event_type, target=entity_id, title=title, fields=[LOCALE]))
    entities.update_entity(
        ctx.conn, typedef.table, entity_id, {LOCALE: wanted, "ver": ver, "updated_at": ctx.now}
    )
    search_index.put(ctx.conn, index_row(typedef, entity_id, ctx.now, merged))
    ctx.event(event_type, entity_id, ver, {LOCALE: current.get(LOCALE)}, {LOCALE: wanted})


LOCALE_HANDLERS = {"person.set_locale": set_locale}
