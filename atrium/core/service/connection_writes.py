"""A connection's sensitive read switch — `connection.set_sensitive_read` (ADR-021 ⑥ · #124).

Human and admin with no MCP tool, and only the console's Settings > Connections sends it, so no AI
and no CLI command turns a switch. The command names the connection as `target` (`pat-<n>` ·
`oauth-<n>`) and carries `{"value": "off" | "hour" | "on"}`. The switch itself lives in the token
and OAuth stores (`WriteContext.connections`, joined in atrium/app/wiring.py); this handler writes
it in the same transaction as its commit, so the change and its Activity line land together or not
at all. Setting `hour` again starts a new hour; any other unchanged value is `no_change`. The event
is
`connection.sensitive_read_changed` with the value (and the hour's end) before and after; being
human-grade, the commit has no Undo — the other value is set the same way.
"""

from atrium.core.contracts.records import ConnectionSwitch, JsonValue
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import WriteContext, summary
from atrium.core.service.errors import RejectCode, Rejected

VALUE = "value"
VALUES = ("off", "hour", "on")
HOUR = "hour"
CHANGED = "connection.sensitive_read_changed"
CONNECTION_VER = 0  # connections are not versioned objects; the event still needs a number


def _wanted(ctx: WriteContext) -> str:
    """The command's `value` — one of `VALUES`, and the only argument."""
    args = ctx.command.args
    unknown = sorted(set(args) - {VALUE})
    if unknown:
        raise Rejected(RejectCode.INVALID, tuple(FieldError(n, "unknown_field") for n in unknown))
    value = args.get(VALUE)
    if not isinstance(value, str) or value not in VALUES:
        code = "required" if value is None else "not_in_values"
        raise Rejected(RejectCode.INVALID, (FieldError(VALUE, code),))
    return value


def _state(switch: ConnectionSwitch) -> dict[str, JsonValue]:
    return {"sensitive_read": switch.value, "until": switch.until}


def set_sensitive_read(ctx: WriteContext) -> None:
    """Turn the target connection's switch off, on for one hour, or on."""
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    key = ctx.command.target
    if ctx.connections is None or not isinstance(key, str):
        raise Rejected(RejectCode.NOT_FOUND, params={"id": str(key)})
    wanted = _wanted(ctx)
    current = ctx.connections.switch_of(key)
    if current is None:
        raise Rejected(RejectCode.NOT_FOUND, params={"id": key})
    if current.value == wanted and wanted != HOUR:
        raise Rejected(RejectCode.NO_CHANGE)
    after = ctx.connections.set_switch(key, wanted)
    if after is None:
        raise Rejected(RejectCode.NOT_FOUND, params={"id": key})
    ctx.open_commit(
        summary(
            f"connection.sensitive_read_{wanted}", target=key, title=after.name, until=after.until
        )
    )
    ctx.event(CHANGED, key, CONNECTION_VER, _state(current), _state(after))


CONNECTION_HANDLERS = {"connection.set_sensitive_read": set_sensitive_read}
