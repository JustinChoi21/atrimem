"""Relation and external reference actions — `link.add/remove` · `external_ref.add/remove`.

A relation is allowed only when the registry allows (from type, rel, to type) (REQ-017); a relation
that mirrors a reference field is changed through that field instead, and one drawn from a text
(`mentions` — #66) through that text. The grade is the higher of the
two ends' `update` grades for the actual records — linking a member Person is human (§6). Events
target the `from` object (or the referenced object) without bumping its `ver`: relations and
references are not fields of the object, so they do not make its open edit forms stale.
"""

from collections.abc import Mapping
from typing import Any

from atrium.core.contracts.ids import Prefix
from atrium.core.contracts.records import ExternalRef, JsonValue, Link
from atrium.core.registry.model import Grade, Role, TypeDef
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import WriteContext, higher, summary
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.records import fields_of
from atrium.core.service.search import normalize
from atrium.core.store import relations
from atrium.core.store.entities import Row

EXT_ID_MAX_LENGTH = 200
URL_MAX_LENGTH = 2000
LABEL_MAX_LENGTH = 200
URL_SCHEMES = ("https://", "http://")


def _update_grade(typedef: TypeDef, row: Mapping[str, Any]) -> tuple[Grade, Role]:
    return typedef.actions["update"].resolve(fields_of(typedef, row))


def _live_end(ctx: WriteContext, object_id: JsonValue, name: str) -> tuple[TypeDef, Row]:
    typedef, row = ctx.resolve(object_id, name)
    if row["retracted"]:
        raise Rejected(RejectCode.RETRACTED, params={"id": str(row["id"])})
    return typedef, row


def _link_ends(ctx: WriteContext) -> tuple[str, str, str, int]:
    """Check both ends and the relation; authorize; return (from, rel, to, from ver)."""
    args = ctx.command.args
    from_type, from_row = _live_end(ctx, args.get("from"), "from")
    to_type, to_row = _live_end(ctx, args.get("to"), "to")
    ctx.authorize(*higher(_update_grade(from_type, from_row), _update_grade(to_type, to_row)))
    rel = args.get("rel")
    if not isinstance(rel, str) or not ctx.active.allows_link(from_type.name, rel, to_type.name):
        raise Rejected(RejectCode.LINK_NOT_ALLOWED, params={"rel": rel})
    if ctx.active.owned(from_type.name, rel):
        raise Rejected(RejectCode.FIELD_OWNED, params={"rel": rel})
    return str(from_row["id"]), rel, str(to_row["id"]), int(from_row["ver"])


def link_add(ctx: WriteContext) -> None:
    from_id, rel, to_id, ver = _link_ends(ctx)
    if relations.live_link(ctx.conn, from_id, rel, to_id):
        raise Rejected(RejectCode.NO_CHANGE)
    seq = ctx.open_commit(summary("link.added", target=from_id, rel=rel, to=to_id))
    relations.add_link(ctx.conn, Link(from_id, rel, to_id, seq))
    ctx.event("link.added", from_id, ver, None, {"rel": rel, "to": to_id})


def link_remove(ctx: WriteContext) -> None:
    from_id, rel, to_id, ver = _link_ends(ctx)
    if not relations.live_link(ctx.conn, from_id, rel, to_id):
        raise Rejected(RejectCode.NOT_FOUND)
    seq = ctx.open_commit(summary("link.removed", target=from_id, rel=rel, to=to_id))
    relations.remove_link(ctx.conn, from_id, rel, to_id, seq)
    ctx.event("link.removed", from_id, ver, {"rel": rel, "to": to_id}, None)


def _ref_text(value: JsonValue, name: str, limit: int, errors: list[FieldError]) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        errors.append(FieldError(name, "not_text"))
        return None
    text = normalize(value).strip()
    if "\n" in text or "\r" in text:
        errors.append(FieldError(name, "one_line"))
    elif len(text) > limit:
        errors.append(FieldError(name, "too_long", {"max": limit}))
    return text


def _ref_fields(ctx: WriteContext) -> tuple[str | None, str | None, str | None]:
    args = ctx.command.args
    errors: list[FieldError] = []
    ext_id = _ref_text(args.get("ext_id"), "ext_id", EXT_ID_MAX_LENGTH, errors)
    url = _ref_text(args.get("url"), "url", URL_MAX_LENGTH, errors)
    label = _ref_text(args.get("label"), "label", LABEL_MAX_LENGTH, errors)
    if url is not None and not url.lower().startswith(URL_SCHEMES):
        errors.append(FieldError("url", "not_url"))
    if ext_id is None and url is None and not errors:
        errors.append(FieldError("ext_id", "required"))
    if errors:
        raise Rejected(RejectCode.INVALID, tuple(errors))
    texts = {k: v for k, v in (("ext_id", ext_id), ("url", url), ("label", label)) if v}
    ctx.check_boundary(texts)
    return ext_id, url, label


def _ref_ends(ctx: WriteContext, system_id: JsonValue) -> tuple[str, str | None, int]:
    """Check the object and the optional System; authorize; return (object, system, object ver)."""
    object_type, object_row = _live_end(ctx, ctx.command.args.get("object"), "object")
    grade = _update_grade(object_type, object_row)
    if system_id is not None:
        system_type, system_row = _live_end(ctx, system_id, "system")
        if system_type.prefix is not Prefix.SYSTEM:
            raise Rejected(RejectCode.INVALID, (FieldError("system", "not_ref"),))
        grade = higher(grade, _update_grade(system_type, system_row))
    ctx.authorize(*grade)
    system = None if system_id is None else str(system_id)
    return str(object_row["id"]), system, int(object_row["ver"])


def ref_json(ref: ExternalRef, ref_id: int) -> dict[str, JsonValue]:
    return {
        "ref": ref_id,
        "system_id": ref.system_id,
        "ext_id": ref.ext_id,
        "url": ref.url,
        "label": ref.label,
    }


def external_ref_add(ctx: WriteContext) -> None:
    object_id, system_id, ver = _ref_ends(ctx, ctx.command.args.get("system"))
    ext_id, url, label = _ref_fields(ctx)
    candidate = ExternalRef(object_id, 0, system_id, ext_id, url, label)
    if relations.find_external_ref(ctx.conn, candidate) is not None:
        raise Rejected(RejectCode.NO_CHANGE)
    seq = ctx.open_commit(summary("external_ref.added", target=object_id, label=label or url))
    ref = ExternalRef(object_id, seq, system_id, ext_id, url, label)
    ref_id = relations.add_external_ref(ctx.conn, ref)
    ctx.event("external_ref.added", object_id, ver, None, ref_json(ref, ref_id))


def external_ref_remove(ctx: WriteContext) -> None:
    args = ctx.command.args
    ref_id = args.get("ref")
    if not isinstance(ref_id, int) or isinstance(ref_id, bool):
        raise Rejected(RejectCode.INVALID, (FieldError("ref", "not_int"),))
    stored = relations.get_external_ref(ctx.conn, ref_id)
    owner = None if stored is None else stored.ref.object_id
    if stored is None or owner != args.get("object") or owner in ctx.hidden:
        raise Rejected(RejectCode.NOT_FOUND)  # a hidden owner is a missing one (#123)
    object_id, _, ver = _ref_ends(ctx, stored.ref.system_id)
    ref = stored.ref
    seq = ctx.open_commit(
        summary("external_ref.removed", target=object_id, label=ref.label or ref.url)
    )
    relations.remove_external_ref(ctx.conn, ref_id, seq)
    ctx.event("external_ref.removed", object_id, ver, ref_json(ref, ref_id), None)


NAMED_HANDLERS = {
    "link.add": link_add,
    "link.remove": link_remove,
    "external_ref.add": external_ref_add,
    "external_ref.remove": external_ref_remove,
}
