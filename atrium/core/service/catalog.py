"""The action catalog — common actions from the registry plus named actions (ADR-003 ③ · §6).

Every action a client may run is one entry here: id · grade · required role · MCP tool. Common
actions are `<type>.<verb>` for each type in the given registry; named actions come from
`atrium/core/domain/actions.py` and join only while the types they need are present. The grade of a
common action is the type's base grade; the write function resolves escalations per record.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from atrium.core.domain.actions import NAMED_ACTIONS
from atrium.core.registry.mcp import TYPED_TOOLS
from atrium.core.registry.model import COMMON_ACTIONS, ActionRule, Grade, Role
from atrium.core.registry.registry import Registry

# Common actions that change company data and leave a commit.
COMMON_WRITES = frozenset({"create", "update", "retract", "restore", "purge"})
_TOOL_OF_VERB = {verb: tool for tool, verb in TYPED_TOOLS.items()}


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    id: str
    grade: Grade
    role: Role
    mcp_tool: str | None  # None = no MCP path
    writes: bool
    type_name: str | None = None  # common actions only
    verb: str | None = None  # common actions only
    rule: ActionRule | None = None  # common actions only — escalations per record


def _common_entries(registry: Registry) -> list[CatalogEntry]:
    entries: list[CatalogEntry] = []
    for typedef in registry.types:
        for verb in COMMON_ACTIONS:
            rule = typedef.actions[verb]
            tool = None if rule.grade is Grade.HUMAN else _TOOL_OF_VERB.get(verb)
            entries.append(
                CatalogEntry(
                    id=f"{typedef.name}.{verb}",
                    grade=rule.grade,
                    role=rule.role,
                    mcp_tool=tool,
                    writes=verb in COMMON_WRITES,
                    type_name=typedef.name,
                    verb=verb,
                    rule=rule,
                )
            )
    return entries


def build_catalog(registry: Registry) -> Mapping[str, CatalogEntry]:
    """The catalog for the types in `registry` (pass `Registry.active(...)` for a workspace)."""
    defined = set(registry.names())
    entries = _common_entries(registry)
    entries += [
        CatalogEntry(
            a.id, a.grade, a.role, None if a.grade is Grade.HUMAN else a.mcp_tool, a.writes
        )
        for a in NAMED_ACTIONS
        if set(a.needs) <= defined
    ]
    catalog = {entry.id: entry for entry in entries}
    if len(catalog) != len(entries):
        raise ValueError("action ids in the catalog must be unique")
    return catalog
