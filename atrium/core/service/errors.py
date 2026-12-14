"""Refusals of the write function and reads (ARCHITECTURE §5.1).

A refusal is not recorded in the change log (ADR-003 ⑥) — it goes back to the caller with an i18n
message key (`rejection.<code>`) and, for invalid input, the field errors (`validation.<code>`).
Messages never repeat the refused value, so a refused secret does not reach logs.
"""

from collections.abc import Mapping
from enum import StrEnum

from atrium.core.contracts.records import JsonValue
from atrium.core.domain.boundary import SensitiveKind
from atrium.core.domain.rules import RULE_CODES
from atrium.core.registry.validate import FieldError


class RejectCode(StrEnum):
    UNKNOWN_ACTION = "unknown_action"  # no such action in the catalog
    TYPE_OFF = "type_off"  # the type is defined but switched off in `[types] enabled`
    NOT_A_WRITE = "not_a_write"  # a read action sent to `apply` (or a write to `read`)
    HUMAN_ONLY = "human_only"  # the action is human-grade and came through MCP
    OUT_OF_SCOPE = "out_of_scope"  # the token's scope (`read`) does not allow this grade
    UNKNOWN_ACTOR = "unknown_actor"  # the actor is not an active member
    FORBIDDEN = "forbidden"  # the actor's role is not enough
    INVALID = "invalid"  # field errors — see `errors`
    NOT_FOUND = "not_found"
    RETRACTED = "retracted"  # the target is retracted; restore it first
    NOT_RETRACTED = "not_retracted"
    CONFLICT = "conflict"  # `base_ver` differs from the target's `ver`
    NO_CHANGE = "no_change"  # the command would change nothing
    CMD_REUSED = "cmd_reused"  # the idempotency key belongs to a different command
    LINK_NOT_ALLOWED = "link_not_allowed"  # the registry does not allow this relation
    FIELD_OWNED = "field_owned"  # the relation mirrors a field or a text; change that instead
    NOT_AVAILABLE = "not_available"  # declared, but its implementation lands in a later issue
    CHANGED_AFTER = "changed_after"  # undo: the object changed after the commit (`target`)
    ALREADY_UNDONE = "already_undone"  # undo: a later commit already undid this one
    NOT_UNDOABLE = "not_undoable"  # undo: not a write-grade change this version can reverse
    MARKED_PARENT = "marked_parent"  # purge: a marked page still has live pages under it (ADR-021)
    TOO_MANY_WRITES = "too_many_writes"  # MCP: the connection's hourly write budget is spent


class Rejected(Exception):
    """The command was refused; nothing was written."""

    def __init__(
        self,
        code: RejectCode,
        errors: tuple[FieldError, ...] = (),
        params: Mapping[str, JsonValue] | None = None,
    ) -> None:
        super().__init__(f"{code.value}: {', '.join(f'{e.field}={e.code}' for e in errors)}")
        self.code = code
        self.errors = errors
        self.params: Mapping[str, JsonValue] = params or {}

    @property
    def message_key(self) -> str:
        return f"rejection.{self.code.value}"


# Field error codes the service and domain rules add to the registry's
# (`atrium/core/registry/keys.py`).
SERVICE_VALIDATION_CODES = (
    "sensitive",
    "not_found",
    "not_url",
    "not_cursor",
    "not_filter",
    "out_of_range",
    "match_count",
    "heading_count",
    "heading_required",
    "invalid_bundle",
    "too_many",  # MCP `list_activity` with `detail=true` above its page (#183) · `get`'s `tail`
    "not_together",  # MCP `get`: `tail` with `offset` or `section` (#184)
    "too_few",  # MCP `get`: `tail` below 1 (#184)
    *RULE_CODES,
)


def message_keys() -> set[str]:
    """Every i18n key a refusal may carry, beyond the registry's `ui_keys` (for the en catalog).

    `validation.sensitive` comes with a `kind` parameter; its label is `boundary.<kind>`.
    """
    keys = {f"rejection.{code.value}" for code in RejectCode}
    keys |= {f"validation.{code}" for code in SERVICE_VALIDATION_CODES}
    keys |= {f"boundary.{kind.value}" for kind in SensitiveKind}
    return keys
