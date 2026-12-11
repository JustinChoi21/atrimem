"""MCP input schemas and the `describe_schema` result from the registry (ADR-013 ⑤ · SCREENS §11).

Pass a registry already narrowed to the workspace's types (`Registry.active`), so switched-off
types and relations towards them never reach the AI. Plain JSON-compatible dicts only — the MCP SDK
adapter in atrium/app/mcp turns them into tool definitions.

What the MCP path may do follows the grades (ARCHITECTURE §6): an action whose grade is human is not
offered, and a field value that escalates an action to human (a Person of kind `member`) is left out
of the create schema, so the AI is never invited to call something that will be refused.
"""

from typing import Any

from atrium.core.registry.model import (
    COMMON_ACTIONS,
    ORDERABLE_COMMON,
    TYPE_PREFIXES,
    FieldDef,
    FieldKind,
    Grade,
    TypeDef,
)
from atrium.core.registry.registry import Registry

JsonSchema = dict[str, Any]

# Common tools that take a `type` argument, and the common action each one runs (SCREENS §11).
TYPED_TOOLS: dict[str, str] = {
    "search": "search",
    "get": "get",
    "list": "list",
    "create": "create",
    "update": "update",
}
LIST_LIMIT_MAX = 100  # one page of `list` — larger lists use the cursor

_BASE_TYPES: dict[FieldKind, JsonSchema] = {
    FieldKind.STR: {"type": "string"},
    FieldKind.MARKDOWN: {"type": "string", "contentMediaType": "text/markdown"},
    FieldKind.EMAIL: {"type": "string", "format": "email"},
    FieldKind.ENUM: {"type": "string"},
    FieldKind.BOOL: {"type": "boolean"},
    FieldKind.INT: {"type": "integer"},
    FieldKind.DATE: {"type": "string", "format": "date"},
    FieldKind.DATETIME: {"type": "string", "format": "date-time"},
    FieldKind.REF: {"type": "string"},
}


def field_schema(spec: FieldDef, values: tuple[str, ...] | None = None) -> JsonSchema:
    """JSON Schema for one field. `values` narrows an enum (for the MCP create schema)."""
    schema: JsonSchema = dict(_BASE_TYPES[spec.kind])
    if spec.max_length is not None:
        schema["maxLength"] = spec.max_length
    if spec.kind is FieldKind.ENUM:
        schema["enum"] = list(values if values is not None else spec.values)
    if spec.kind is FieldKind.REF:
        prefixes = "|".join(TYPE_PREFIXES[name].value for name in spec.to)
        schema["pattern"] = f"^({prefixes})-[1-9][0-9]*$"
        schema["description"] = "id of a " + " or ".join(spec.to)
    nullable = spec.nullable or spec.default is not None
    return {"anyOf": [schema, {"type": "null"}]} if nullable else schema


def _human_values(typedef: TypeDef, action: str) -> dict[str, set[str]]:
    """field → enum values that make `action` human for this type."""
    found: dict[str, set[str]] = {}
    for escalation in typedef.actions[action].escalations:
        if escalation.grade is Grade.HUMAN:
            found.setdefault(escalation.when.field, set()).update(escalation.when.values)
    return found


def _mcp_fields(typedef: TypeDef, action: str) -> list[tuple[FieldDef, tuple[str, ...] | None]]:
    """Fields offered to the AI for `action`, each with its narrowed enum values (or None)."""
    human = _human_values(typedef, action)
    offered: list[tuple[FieldDef, tuple[str, ...] | None]] = []
    for spec in typedef.fields:
        if spec.managed:
            continue  # the write function sets it (Task `source`)
        if spec.when is not None and set(spec.when.values) <= human.get(spec.when.field, set()):
            continue  # only applies when the action is human anyway
        narrowed = None
        if spec.name in human:
            narrowed = tuple(v for v in spec.values if v not in human[spec.name])
        offered.append((spec, narrowed))
    return offered


def create_input_schema(typedef: TypeDef) -> JsonSchema:
    """`fields` schema for `create` over MCP."""
    offered = _mcp_fields(typedef, "create")
    required = [s.name for s, _ in offered if s.required and s.when is None and s.default is None]
    return {
        "type": "object",
        "properties": {spec.name: field_schema(spec, narrowed) for spec, narrowed in offered},
        "required": required,
        "additionalProperties": False,
    }


def update_input_schema(typedef: TypeDef) -> JsonSchema:
    """`fields` schema for `update` over MCP — every field optional; send only what changes."""
    offered = _mcp_fields(typedef, "update")
    return {
        "type": "object",
        "properties": {spec.name: field_schema(spec, narrowed) for spec, narrowed in offered},
        "additionalProperties": False,
        "minProperties": 1,
    }


def mcp_types(registry: Registry, action: str) -> tuple[str, ...]:
    """Types whose `action` the MCP path may run at all (its base grade is not human)."""
    return tuple(t.name for t in registry.types if t.actions[action].grade is not Grade.HUMAN)


def typed_tool_schemas(registry: Registry) -> dict[str, JsonSchema]:
    """Input schemas of the common tools that take a `type` argument."""
    schemas: dict[str, JsonSchema] = {}
    for tool, action in TYPED_TOOLS.items():
        properties: JsonSchema = {
            "type": {"type": "string", "enum": list(mcp_types(registry, action))}
        }
        # `search` without a type looks through every type the AI may search (SCREENS §11).
        required = [] if action == "search" else ["type"]
        properties.update(_tool_arguments(action))
        required += [name for name in ("id", "fields") if name in properties]
        if action == "search":
            required.append("query")  # `list` takes an optional `query` (#115)
        schemas[tool] = {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }
    return schemas


# `get`'s `tail` at most — the MCP projection's text cap (`atrium/app/mcp/longtext.py` TEXT_LIMIT,
# which core cannot import; a test keeps the two equal — #184).
GET_TAIL_MAX = 8000


def _tool_arguments(action: str) -> JsonSchema:
    if action == "get":
        return {
            "id": {"type": "string"},
            "offset": {
                "type": "integer",
                "minimum": 0,
                "description": "read long text from this character on (next_offset of a cut get)",
            },
            "section": {
                "type": "string",
                "minLength": 1,
                "description": "a page only: the heading whose section to read (outline text)",
            },
            "tail": {
                "type": "integer",
                "minimum": 1,
                "maximum": GET_TAIL_MAX,
                "description": "read the last N characters of long text (at most 8,000); "
                "not with offset or section",
            },
            "include_links": {
                "type": "boolean",
                "description": "true: also the links (relations), at most 100; "
                "otherwise only links_total",
            },
        }
    if action == "search":
        return {"query": {"type": "string", "minLength": 1}}
    if action == "list":
        return {
            "filters": {
                "type": "object",
                "description": "field → a value, null (empty), a list (any of) or "
                "{lt|lte|gt|gte|ne: value, present: bool}; fields: describe_schema list_filters",
            },
            "include_retracted": {"type": "boolean"},
            "query": {
                "type": "string",
                "minLength": 1,
                "description": "only the objects search finds, best match first; "
                "an object id (W-12) lists that object first",
            },
            "sort": {
                "type": "string",
                "description": "order by this field — describe_schema list_sort; "
                "without it the type's own order (or the best match first with query)",
            },
            "descending": {
                "type": "boolean",
                "description": "with sort: largest, latest or newest first",
            },
            "cursor": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": LIST_LIMIT_MAX},
        }
    fields = {"fields": {"type": "object", "description": "see describe_schema"}}
    key = {"idempotency_key": {"type": "string"}}
    if action == "create":
        return fields | key
    return {"id": {"type": "string"}, "base_ver": {"type": "integer", "minimum": 1}} | fields | key


def _field_entry(spec: FieldDef) -> JsonSchema:
    entry: JsonSchema = {"name": spec.name, "kind": spec.kind.value, "required": spec.required}
    if spec.max_length is not None:
        entry["max_length"] = spec.max_length
    if spec.values:
        entry["values"] = list(spec.values)
    if spec.to:
        entry["to"] = list(spec.to)
    if spec.default is not None:
        entry["default"] = spec.default
    if spec.when is not None:
        entry["applies_when"] = {"field": spec.when.field, "in": list(spec.when.values)}
    if spec.managed:
        entry["managed"] = True  # read-only: set by Atrium
    return entry


def _action_entry(typedef: TypeDef, action: str) -> JsonSchema:
    rule = typedef.actions[action]
    entry: JsonSchema = {"grade": rule.grade.value}
    human_when = [
        {"field": e.when.field, "in": list(e.when.values)}
        for e in rule.escalations
        if e.grade is Grade.HUMAN
    ]
    if human_when and rule.grade is not Grade.HUMAN:
        entry["human_when"] = human_when
    return entry


def describe_type(registry: Registry, typedef: TypeDef) -> JsonSchema:
    actions = {name: _action_entry(typedef, name) for name in COMMON_ACTIONS}
    described: JsonSchema = {
        "type": typedef.name,
        "prefix": typedef.prefix.value,
        "title_field": typedef.title_field,
        "fields": [_field_entry(spec) for spec in typedef.fields],
        "relations": [{"rel": r.rel, "to": list(r.to)} for r in registry.relations(typedef.name)],
        "incoming": [{"from": f, "rel": r} for f, r in registry.incoming(typedef.name)],
        "list_filters": list(typedef.listing.filters),
        "list_sort": list(dict.fromkeys((*typedef.listing.columns, *ORDERABLE_COMMON))),
        "actions": actions,
        "ai_actions": [name for name, a in actions.items() if a["grade"] != Grade.HUMAN.value],
    }
    if typedef.actions["create"].grade is not Grade.HUMAN:
        described["create_input"] = create_input_schema(typedef)
    if typedef.actions["update"].grade is not Grade.HUMAN:
        described["update_input"] = update_input_schema(typedef)
    return described


def describe_schema(registry: Registry) -> JsonSchema:
    """The `describe_schema` tool result: the switched-on types and what the AI may do with each."""
    return {"types": [describe_type(registry, t) for t in registry.types]}
