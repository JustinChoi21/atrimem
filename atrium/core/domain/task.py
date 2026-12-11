"""Task rules (ARCHITECTURE §4.3 · REQ-030).

- The assignee is a team member — a contact Person cannot hold a task.
- `source` says where a task came from and is the write function's to set: `ai` when it arrives
  over MCP, `direct` from the console or CLI (`meeting` comes with meeting outcomes — I-13).
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol

from atrium.core.contracts.records import JsonValue, Via
from atrium.core.registry.validate import FieldError

if TYPE_CHECKING:
    from atrium.core.domain.rules import Change


class _Lookup(Protocol):
    def ids_where(self, type_name: str, equals: Mapping[str, JsonValue]) -> list[str]: ...


MEMBER = "member"
STATUSES = ("backlog", "ready", "in_progress", "done")
DONE = "done"
SOURCE_BY_VIA = {Via.MCP: "ai"}
DEFAULT_SOURCE = "direct"


def assignee_errors(assignee: JsonValue, lookup: _Lookup) -> list[FieldError]:
    if not isinstance(assignee, str):
        return []
    if lookup.ids_where("person", {"id": assignee, "kind": MEMBER}):
        return []
    return [FieldError("assignee", "not_member")]


def check(change: "Change", lookup: _Lookup) -> list[FieldError]:
    current, merged = change.current, change.merged
    if current is not None and current.get("assignee") == merged.get("assignee"):
        return []
    return assignee_errors(merged.get("assignee"), lookup)


def managed_values(via: Via) -> dict[str, JsonValue]:
    """The managed fields of a new task made through `via`."""
    return {"source": SOURCE_BY_VIA.get(via, DEFAULT_SOURCE), "source_ref": None}
