"""Type-specific rules the registry cannot express (ADR-013 ① · ARCHITECTURE §5.1 step 4).

The registry validates each field on its own. Rules here look at the whole record and, through
`Lookup`, at other rows — state transitions, uniqueness across rows, fields that may not change.
They return `FieldError`s with i18n codes (`validation.<code>`), like the registry validators.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from atrium.core.contracts.records import JsonValue, Via
from atrium.core.domain import page, person, task
from atrium.core.registry.validate import FieldError

# Codes these rules add to the registry's `validation.<code>` keys.
RULE_CODES = ("duplicate", "locked", "not_member", *page.CODES)


class Lookup(Protocol):
    """Read access to other rows inside the write function's transaction."""

    def ids_where(self, type_name: str, equals: Mapping[str, JsonValue]) -> list[str]: ...

    def fetch(self, type_name: str, entity_id: str) -> Mapping[str, object] | None:
        """One stored row (retracted included), or None when there is none."""
        ...


@dataclass(frozen=True, slots=True)
class Change:
    """A create (`current` is None) or an update of one record."""

    type_name: str
    entity_id: str | None  # None on create
    current: Mapping[str, JsonValue] | None
    merged: Mapping[str, JsonValue]  # the record as it will be after the change


Rule = Callable[[Change, Lookup], list[FieldError]]

TYPE_RULES: dict[str, Rule] = {
    "page": page.check,
    "person": person.check,
    "task": task.check,
}

# Values of `managed` fields (the registry's `managed = true`) a create fills in, by type.
MANAGED_VALUES: dict[str, Callable[[Via], dict[str, JsonValue]]] = {
    "task": task.managed_values,
}


def check_rules(change: Change, lookup: Lookup) -> list[FieldError]:
    rule = TYPE_RULES.get(change.type_name)
    return [] if rule is None else rule(change, lookup)


def managed_values(type_name: str, via: Via) -> dict[str, JsonValue]:
    fill = MANAGED_VALUES.get(type_name)
    return {} if fill is None else fill(via)
