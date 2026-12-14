"""The `mirror` rule (ADR-025 ③ · ADR-013 ① Amendment 2026-12-13 · REQ-035 · #242).

A mirror type (Event) is a copy of an outside system kept by a bridge outside the core. Its managed
fields — the sync state and note, the outside id, version and address — belong to that bridge: only
the server's `[mirror] connection` may write them, on a create or an update. Any other caller (an
AI connection, a person in the console) writes the ordinary fields only, and its write is a request:
the copy's `sync_state` becomes `pending` so the bridge carries it out. `sensitive` stays a
person's mark (`<type>.set_sensitive`) — not even the mirror connection writes it. Nothing here
knows which outside system the bridge talks to.
"""

from collections.abc import Mapping

from atrium.core.contracts.records import JsonValue
from atrium.core.registry.model import TypeDef
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import WriteContext
from atrium.core.service.errors import RejectCode, Rejected

SYNC_STATE = "sync_state"
PENDING = "pending"
PEOPLE_ONLY = frozenset({"sensitive"})  # managed, but never the mirror connection's


def from_mirror(ctx: WriteContext) -> bool:
    """Whether this call comes through the configured `[mirror] connection`."""
    connection = ctx.command.connection
    return (
        ctx.mirror_connection is not None
        and connection is not None
        and connection.key == ctx.mirror_connection
    )


def refuse_managed(ctx: WriteContext, typedef: TypeDef, args: Mapping[str, JsonValue]) -> None:
    """Managed fields are the write function's to set — never a client's, except a mirror type's
    for the mirror connection."""
    allowed = (
        {s.name for s in typedef.fields if s.managed} - PEOPLE_ONLY
        if typedef.mirror and from_mirror(ctx)
        else set()
    )
    errors = tuple(
        FieldError(s.name, "locked")
        for s in typedef.fields
        if s.managed and s.name in args and s.name not in allowed
    )
    if errors:
        raise Rejected(RejectCode.INVALID, errors)


def request_marks(ctx: WriteContext, typedef: TypeDef) -> dict[str, JsonValue]:
    """What a write by anyone but the mirror connection sets on a mirror type: `pending`."""
    if not typedef.mirror or from_mirror(ctx):
        return {}
    return {SYNC_STATE: PENDING}
