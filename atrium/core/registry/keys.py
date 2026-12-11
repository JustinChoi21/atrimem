"""i18n message keys for registry-derived UI (ADR-008 ①).

The registry holds no English text. Screens and messages name keys built here, and the catalog
(`atrium/app/web/locales/en.toml` — the canonical set) must hold every key `ui_keys` returns.
"""

from atrium.core.registry.model import TypeDef
from atrium.core.registry.registry import Registry

VALIDATION_CODES = (
    "required",
    "not_applicable",
    "unknown_field",
    "not_text",
    "one_line",
    "too_long",
    "not_email",
    "not_in_values",
    "not_bool",
    "not_int",
    "not_date",
    "not_datetime",
    "datetime_needs_offset",
    "not_ref",
)


def type_label(type_name: str, plural: bool = False) -> str:
    return f"types.{type_name}.{'plural' if plural else 'singular'}"


def field_label(type_name: str, field: str) -> str:
    return f"types.{type_name}.fields.{field}"


def value_label(type_name: str, field: str, value: str) -> str:
    return f"types.{type_name}.values.{field}.{value}"


def relation_label(rel: str) -> str:
    """The relation seen from its `from` end — "Works at"."""
    return f"relations.{rel}"


def relation_in_label(rel: str) -> str:
    """The same relation seen from its `to` end — "People who work here" (a detail panel)."""
    return f"relations_in.{rel}"


def validation_key(code: str) -> str:
    return f"validation.{code}"


def type_keys(typedef: TypeDef) -> set[str]:
    keys = {type_label(typedef.name), type_label(typedef.name, plural=True)}
    for spec in typedef.fields:
        keys.add(field_label(typedef.name, spec.name))
        keys.update(value_label(typedef.name, spec.name, value) for value in spec.values)
    return keys


def ui_keys(registry: Registry) -> set[str]:
    """Every key registry-derived screens and messages may show."""
    keys = {validation_key(code) for code in VALIDATION_CODES}
    for typedef in registry.types:
        keys |= type_keys(typedef)
        keys.update(relation_label(r.rel) for r in typedef.relations)
        keys.update(relation_in_label(r.rel) for r in typedef.relations)
    return keys
