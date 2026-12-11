"""Type registry (ADR-013 ① · REQ-016) — one declarative file per type in `types/`.

Validation, MCP input schemas and `describe_schema`, console screen specs and search index fields
are all derived from it. Tables are made by migrations; `schema_mismatches` reports any drift.
"""

from atrium.core.registry.loader import TYPES_DIR, RegistryError, load_registry, parse_type
from atrium.core.registry.model import (
    COMMON_ACTIONS,
    COMMON_COLUMNS,
    TYPE_PREFIXES,
    ActionRule,
    Condition,
    FieldDef,
    FieldKind,
    Grade,
    Relation,
    Role,
    TypeDef,
)
from atrium.core.registry.registry import Registry, UnknownTypeError
from atrium.core.registry.schema_check import schema_mismatches
from atrium.core.registry.validate import FieldError, Validated, Validator, build_validator

__all__ = [
    "COMMON_ACTIONS",
    "COMMON_COLUMNS",
    "TYPES_DIR",
    "TYPE_PREFIXES",
    "ActionRule",
    "Condition",
    "FieldDef",
    "FieldError",
    "FieldKind",
    "Grade",
    "Registry",
    "RegistryError",
    "Relation",
    "Role",
    "TypeDef",
    "UnknownTypeError",
    "Validated",
    "Validator",
    "build_validator",
    "load_registry",
    "parse_type",
    "schema_mismatches",
]
