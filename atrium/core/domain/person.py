"""Person rules (ARCHITECTURE §4.3).

- `kind` does not change through `update`: a contact becomes a member only by accepting an invite
  (a user-management action), and a member leaves by deactivation, not by becoming a contact.
- A member's email is unique among members — it is the Google login match key.
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol

from atrium.core.contracts.records import JsonValue
from atrium.core.registry.validate import FieldError

if TYPE_CHECKING:
    from atrium.core.domain.rules import Change


class _Lookup(Protocol):
    def ids_where(self, type_name: str, equals: Mapping[str, JsonValue]) -> list[str]: ...


MEMBER = "member"


def check(change: "Change", lookup: _Lookup) -> list[FieldError]:
    errors: list[FieldError] = []
    current, merged = change.current, change.merged
    if current is not None and current.get("kind") != merged.get("kind"):
        errors.append(FieldError("kind", "locked"))
    email = merged.get("email")
    if merged.get("kind") == MEMBER and email is not None:
        others = [
            found
            for found in lookup.ids_where("person", {"kind": MEMBER, "email": email})
            if found != change.entity_id
        ]
        if others:
            errors.append(FieldError("email", "duplicate"))
    return errors
