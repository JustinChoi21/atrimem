"""An MCP call's arguments in short, for the size row's `args` column (0017 — #183).

The point is to tell which caller asks for what (a window, a page size, `detail`), not to keep what
was asked. So only known names and known short values are kept:

- only the tool's own parameters (its input schema's `properties`) by name; any other name is
  counted under `"…"`, never written;
- numbers, booleans and null as they are;
- text that is an object id (`W-5` · `P-1` — person ids among them) as it is;
- text that is one of the parameter's allowed values as it is: the schema's `enum` (`via` ·
  `type` · `status` · `kind`), or for a parameter whose schema has none, the workspace's own
  names (`sort` — a field name; `rel` — a relation name: `CallShape.values`);
- `since` / `until` (and `agenda`'s `from` / `to`) when they look like a date or time, `cursor`
  when it is digits;
- any other text — a search query, a body, a title, an idempotency key, a section heading, a value
  outside the allowed ones — as its length only: `{"len": n}`;
- a list as its length (`{"count": n}`); an object (`fields` · `filters`) one level down, keeping
  only the workspace's field names (`CallShape.nested_names` — others under `"…"`) with object
  ids, booleans and null as they are, numbers as `"number"`, other text as its length and deeper
  objects as their number of names.

The result is compact JSON with sorted names, so two calls with the same arguments give the same
text.
"""

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from atrium.core.contracts.ids import InvalidIdError, parse_entity_id
from atrium.core.contracts.records import JsonValue
from atrium.core.registry.model import ORDERABLE_COMMON
from atrium.core.registry.registry import Registry

MORE = "…"  # how many names were left out
NUMBER = "number"  # a number one level down (a field's value): its kind, not its value
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][0-9:.]{1,15}(?:Z|[+-]\d{2}:?\d{2})?)?")
_DIGITS = re.compile(r"\d{1,20}")
# Parameters whose value is kept when it has this shape (no list of values applies to them).
SHAPED_ARGS: dict[str, re.Pattern[str]] = {
    "since": _TIME,
    "until": _TIME,
    "from": _TIME,  # `agenda`'s days (issue 244)
    "to": _TIME,
    "cursor": _DIGITS,
}


@dataclass(frozen=True, slots=True)
class CallShape:
    """What one tool's arguments may be: its parameters' schemas, the allowed values of the
    parameters whose schema lists none, and the names an object argument may hold."""

    params: Mapping[str, JsonValue]  # name → its JSON schema (the tool's `properties`)
    values: Mapping[str, frozenset[str]] = field(default_factory=dict)
    nested_names: frozenset[str] = frozenset()


def workspace_names(active: Registry) -> tuple[dict[str, frozenset[str]], frozenset[str]]:
    """The allowed values of `sort` (field names and the common columns) and `rel` (relation
    names), and the names `fields` · `filters` may hold — from the switched-on types."""
    fields = frozenset(f.name for t in active.types for f in t.fields) | set(ORDERABLE_COMMON)
    rels = frozenset(r.rel for t in active.types for r in active.relations(t.name))
    return {"sort": fields, "rel": rels}, fields


def call_shapes(
    schemas: Mapping[str, Mapping[str, JsonValue]], active: Registry
) -> dict[str, CallShape]:
    """One `CallShape` per tool, from its input schema and the switched-on types."""
    values, nested = workspace_names(active)
    shapes: dict[str, CallShape] = {}
    for tool, schema in schemas.items():
        properties = schema.get("properties")
        shapes[tool] = CallShape(properties if isinstance(properties, dict) else {}, values, nested)
    return shapes


def call_args(args: Mapping[str, JsonValue], shape: CallShape) -> str:
    """The arguments in short, as compact JSON text (see the module docstring)."""
    kept: dict[str, JsonValue] = {}
    for name in args:
        if name in shape.params:
            kept[name] = _value(name, args[name], shape)
    left_out = len(args) - len(kept)
    if left_out:
        kept[MORE] = left_out
    return json.dumps(kept, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _value(name: str, value: JsonValue, shape: CallShape) -> JsonValue:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value if _known_text(name, value, shape) else {"len": len(value)}
    if isinstance(value, list):
        return {"count": len(value)}
    return _nested(value, shape.nested_names)


def _known_text(name: str, value: str, shape: CallShape) -> bool:
    if _is_object_id(value):
        return True
    allowed = _enum(shape.params.get(name))
    if allowed is not None:
        return value in allowed
    if name in shape.values:
        return value in shape.values[name]
    pattern = SHAPED_ARGS.get(name)
    return pattern is not None and pattern.fullmatch(value) is not None


def _enum(schema: JsonValue) -> frozenset[str] | None:
    """The parameter's allowed text values — its `enum`, or the `enum`s of its `anyOf` parts."""
    if not isinstance(schema, dict):
        return None
    parts = schema.get("anyOf")
    found: set[str] = set()
    for part in [schema, *(parts if isinstance(parts, list) else [])]:
        values = part.get("enum") if isinstance(part, dict) else None
        if isinstance(values, list):
            found |= {str(v) for v in values}
    return frozenset(found) if found else None


def _nested(value: Mapping[str, JsonValue], names: frozenset[str]) -> dict[str, JsonValue]:
    kept: dict[str, JsonValue] = {name: _inner(value[name]) for name in value if name in names}
    left_out = len(value) - len(kept)
    if left_out:
        kept[MORE] = left_out
    return kept


def _inner(value: JsonValue) -> JsonValue:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return NUMBER
    if isinstance(value, str):
        return value if _is_object_id(value) else {"len": len(value)}
    if isinstance(value, list):
        return {"count": len(value)}
    return {"names": len(value)}


def _is_object_id(value: str) -> bool:
    try:
        parse_entity_id(value)
    except InvalidIdError:
        return False
    return True
