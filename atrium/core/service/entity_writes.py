"""Common write actions on one entity — create · update · retract · restore · purge (§5 · §6).

Each handler follows ADR-003 ②: grade (the registry rule, escalated for the actual record) →
permission → registry validation → type rules → boundary → version → row + `links` mirror +
change log + search index. Events are `<type>.created` · `.updated` · `.retracted` · `.restored`.
"""

from collections.abc import Mapping

from atrium.core.contracts.ids import Prefix
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.domain.rules import Change, check_rules, managed_values
from atrium.core.registry.model import FieldKind, Grade, Role, TypeDef
from atrium.core.registry.validate import FieldError, Validated, build_validator
from atrium.core.service.context import MEMBER_KIND, WriteContext, higher, mirror_links, summary
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.page_writes import PAGE, first_revision
from atrium.core.service.records import blank_index_row, fields_of, index_row, text_values
from atrium.core.service.search import normalize
from atrium.core.store import entities, search_index, sensitive
from atrium.core.store.entities import Row

REASON_MAX_LENGTH = 500
ADMIN = Role.ADMIN.value
SENSITIVE = "sensitive"
# The reference a new object may make to an item its caller may not read (ADR-021 ⑧ · #123 —
# owner's decision C): a page created under a sensitive parent. Every other one is `not_found`.
HIDDEN_OK_ON_CREATE = frozenset({(PAGE, "parent")})


def _rule(ctx: WriteContext, verb: str, *records: Mapping[str, JsonValue]) -> tuple[Grade, Role]:
    rule = ctx.typedef.actions[verb]
    resolved = (rule.grade, rule.role)
    for record in records:
        resolved = higher(resolved, rule.resolve(record))
    return resolved


def _ref_errors(
    ctx: WriteContext, typedef: TypeDef, values: Mapping[str, JsonValue], creating: bool
) -> list[FieldError]:
    """Reference fields must name an existing object of a switched-on type — one the caller may
    read, but for `HIDDEN_OK_ON_CREATE` on a create."""
    errors: list[FieldError] = []
    for spec in typedef.fields:
        value = values.get(spec.name)
        if spec.kind is not FieldKind.REF or not isinstance(value, str):
            continue
        hidden_ok = creating and (typedef.name, spec.name) in HIDDEN_OK_ON_CREATE
        try:
            ctx.resolve(value, spec.name, hidden_page_ok=hidden_ok)
        except Rejected:
            errors.append(FieldError(spec.name, "not_found", {"id": value}))
    return errors


def _refuse_managed(typedef: TypeDef, args: Mapping[str, JsonValue]) -> None:
    """Managed fields (Task `source`) are the write function's to set — never a client's."""
    errors = tuple(
        FieldError(s.name, "locked") for s in typedef.fields if s.managed and s.name in args
    )
    if errors:
        raise Rejected(RejectCode.INVALID, errors)


def _checked(
    ctx: WriteContext, typedef: TypeDef, validated: Validated, change: Change
) -> dict[str, JsonValue]:
    errors = list(validated.errors)
    refs = _ref_errors(ctx, typedef, validated.values, creating=change.current is None)
    for found in (refs, check_rules(change, ctx)):
        failed = {e.field for e in errors}  # one error per field: the first check that finds one
        errors += [e for e in found if e.field not in failed]
    if errors:
        raise Rejected(RejectCode.INVALID, tuple(errors))
    return validated.values


def _bootstrap_allowed(ctx: WriteContext, new_id: str, values: Mapping[str, JsonValue]) -> bool:
    """The first member creates itself through `atrium init` (via `system`) — once, as an admin."""
    return (
        ctx.command.via is Via.SYSTEM
        and ctx.typedef.prefix is Prefix.PERSON
        and ctx.command.actor == new_id
        and values.get("kind") == MEMBER_KIND
        and values.get("role") == ADMIN
        and values.get("active") is True
        and ctx.no_members()
    )


def checked_create(
    ctx: WriteContext, typedef: TypeDef, args: Mapping[str, JsonValue]
) -> dict[str, JsonValue]:
    """The values a new object of `typedef` gets from `args` — validated, ruled and checked at the
    boundary; nothing is written. Permission is the caller's (`create` · `page.import`)."""
    _refuse_managed(typedef, args)
    filled = {**args, **managed_values(typedef.name, ctx.command.via)}
    validated = build_validator(typedef).create(filled)
    values = _checked(ctx, typedef, validated, Change(typedef.name, None, None, validated.values))
    ctx.check_boundary(text_values(typedef, values))
    return values


def insert_created(
    ctx: WriteContext, typedef: TypeDef, new_id: str, values: Mapping[str, JsonValue]
) -> None:
    """Write the new object in the open commit: row, `links` mirror, a page's first revision,
    search index and the `<type>.created` event."""
    common: dict[str, JsonValue] = {
        "id": new_id,
        "ver": 1,
        "created_at": ctx.now,
        "created_by": ctx.command.actor,
        "created_via": ctx.command.via.value,
        "updated_at": ctx.now,
    }
    entities.insert_entity(ctx.conn, typedef.table, {**common, **values})
    mirror_links(ctx, typedef, new_id, {}, values)
    first_revision(ctx, typedef, new_id, values)
    search_index.put(ctx.conn, index_row(typedef, new_id, ctx.now, values))
    after = {k: v for k, v in values.items() if v is not None}
    ctx.event(f"{typedef.name}.created", new_id, 1, None, after)


def create(ctx: WriteContext) -> None:
    typedef, args = ctx.typedef, ctx.command.args
    new_id = f"{typedef.prefix.value}-{entities.next_number(ctx.conn, typedef.prefix.value)}"
    if not _bootstrap_allowed(ctx, new_id, args):
        ctx.authorize(*_rule(ctx, "create", args))
    values = checked_create(ctx, typedef, args)
    title = values.get(typedef.title_field)
    ctx.open_commit(summary(f"{typedef.name}.created", target=new_id, title=title))
    insert_created(ctx, typedef, new_id, values)


def _live_target(ctx: WriteContext) -> tuple[TypeDef, Row]:
    typedef = ctx.typedef
    target = ctx.command.target
    if target is None:
        raise Rejected(RejectCode.INVALID, (FieldError("target", "required"),))
    resolved, row = ctx.resolve(target, "target")
    if resolved.name != typedef.name:
        raise Rejected(RejectCode.INVALID, (FieldError("target", "not_ref"),))
    return typedef, row


def update(ctx: WriteContext) -> None:
    typedef, row = _live_target(ctx)
    if row["retracted"]:
        raise Rejected(RejectCode.RETRACTED)
    current = fields_of(typedef, row)
    ctx.authorize(*_rule(ctx, "update", current, {**current, **ctx.command.args}))
    _refuse_managed(typedef, ctx.command.args)
    validated = build_validator(typedef).update(current, ctx.command.args)
    merged = {**current, **validated.values}
    values = _checked(
        ctx, typedef, validated, Change(typedef.name, str(row["id"]), current, merged)
    )
    changes = {k: v for k, v in values.items() if current.get(k) != v}
    if not changes:
        raise Rejected(RejectCode.NO_CHANGE)
    ctx.check_boundary(text_values(typedef, changes))
    ctx.check_version(int(row["ver"]))
    entity_id, ver = str(row["id"]), int(row["ver"]) + 1
    event_type = f"{typedef.name}.updated"
    title = merged.get(typedef.title_field)
    changed: list[JsonValue] = [name for name in sorted(changes)]
    ctx.open_commit(summary(event_type, target=entity_id, title=title, fields=changed))
    entities.update_entity(
        ctx.conn, typedef.table, entity_id, {**changes, "ver": ver, "updated_at": ctx.now}
    )
    mirror_links(ctx, typedef, entity_id, current, changes)
    search_index.put(ctx.conn, index_row(typedef, entity_id, ctx.now, merged))
    ctx.event(event_type, entity_id, ver, {k: current.get(k) for k in changes}, changes)


def _reason(ctx: WriteContext) -> str:
    raw = ctx.command.args.get("reason")
    text = normalize(raw).strip() if isinstance(raw, str) else ""
    if not text:
        raise Rejected(RejectCode.INVALID, (FieldError("reason", "required"),))
    if len(text) > REASON_MAX_LENGTH or "\n" in text:
        code = "too_long" if len(text) > REASON_MAX_LENGTH else "one_line"
        params: dict[str, JsonValue] = {"max": REASON_MAX_LENGTH} if code == "too_long" else {}
        raise Rejected(RejectCode.INVALID, (FieldError("reason", code, params),))
    return text


def retract(ctx: WriteContext) -> None:
    typedef, row = _live_target(ctx)
    ctx.authorize(*_rule(ctx, "retract", fields_of(typedef, row)))
    reason = _reason(ctx)
    if row["retracted"]:
        raise Rejected(RejectCode.RETRACTED)
    ctx.check_boundary({"reason": reason})
    ctx.check_version(int(row["ver"]))
    entity_id, ver = str(row["id"]), int(row["ver"]) + 1
    event_type = f"{typedef.name}.retracted"
    title = row.get(typedef.title_field)
    ctx.open_commit(summary(event_type, target=entity_id, title=title, reason=reason))
    changes: dict[str, JsonValue] = {"retracted": True, "retracted_reason": reason}
    entities.update_entity(
        ctx.conn, typedef.table, entity_id, {**changes, "ver": ver, "updated_at": ctx.now}
    )
    search_index.put(ctx.conn, blank_index_row(typedef, entity_id, ctx.now))
    ctx.event(event_type, entity_id, ver, {"retracted": False}, changes)


def restore(ctx: WriteContext) -> None:
    typedef, row = _live_target(ctx)
    current = fields_of(typedef, row)
    ctx.authorize(*_rule(ctx, "restore", current))
    if not row["retracted"]:
        raise Rejected(RejectCode.NOT_RETRACTED)
    ctx.check_version(int(row["ver"]))
    entity_id, ver = str(row["id"]), int(row["ver"]) + 1
    event_type = f"{typedef.name}.restored"
    title = current.get(typedef.title_field)
    ctx.open_commit(summary(event_type, target=entity_id, title=title))
    changes: dict[str, JsonValue] = {"retracted": False, "retracted_reason": None}
    entities.update_entity(
        ctx.conn, typedef.table, entity_id, {**changes, "ver": ver, "updated_at": ctx.now}
    )
    search_index.put(ctx.conn, index_row(typedef, entity_id, ctx.now, current))
    before: dict[str, JsonValue] = {"retracted": True, "retracted_reason": row["retracted_reason"]}
    ctx.event(event_type, entity_id, ver, before, changes)


def _refuse_marked_root(ctx: WriteContext) -> None:
    """A marked page with live pages under it is never purged — they would lose the mark they
    inherit (ADR-021 · #121). Unmark it, or move or retract the pages under it, first."""
    target = ctx.command.target
    if ctx.typedef.name != PAGE or not isinstance(target, str) or target in ctx.hidden:
        return  # a page the caller may not read is purged like a missing one (#123)
    row = entities.fetch_entity(ctx.conn, ctx.typedef.table, target)
    if row is None or not row[SENSITIVE]:
        return
    ctx.authorize(*_rule(ctx, "purge", fields_of(ctx.typedef, row)))
    count = sensitive.live_children(ctx.conn, target)
    if count:
        raise Rejected(RejectCode.MARKED_PARENT, params={"id": target, "count": count})


def purge(ctx: WriteContext) -> None:
    """Permanent deletion is atrium/core/store/purge.py's job (ADR-004 · I-23) — not available yet.
    The one refusal that already holds: a marked page that still has live children."""
    _refuse_marked_root(ctx)
    raise Rejected(RejectCode.NOT_AVAILABLE, params={"action": ctx.entry.id})


COMMON_HANDLERS = {
    "create": create,
    "update": update,
    "retract": retract,
    "restore": restore,
    "purge": purge,
}
