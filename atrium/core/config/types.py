"""Which entity types a workspace can switch on, and what they need (ARCHITECTURE §8).

The names come from the type registry, not from a table here (#146): the start order is registry →
config, and `atrium.app.wiring.type_catalog` hands the loader a `TypeCatalog` built from the loaded
registry — the core's types plus every extension's. A type is switchable when the registry defines
it and it is not always on; it needs the types its always-required `ref` fields point to (one of
each field's `to`) — e.g. an Engagement must name an Organization and a BusinessLine.

`[types] enabled` may name any of the thirteen reserved types (ADR-013 ③). One that no installed
code defines is ignored with a start-up warning; a name outside the thirteen is an error.

The catalog also carries the page type's `kind` values, so `[review] skip_page_kinds` can be
checked against the registry rather than a list kept here (#155).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from atrium.core.contracts.ids import Prefix

RESERVED_TYPES = frozenset(member.name.lower() for member in Prefix)  # the thirteen (ADR-013 ③)
Needs = tuple[frozenset[str], ...]  # required ref fields, each as the types it may point to


@dataclass(frozen=True, slots=True)
class TypeCatalog:
    defined: frozenset[str]  # every type the registry defines
    always_on: frozenset[str]  # defined types that cannot be switched off
    # type → its always-required ref fields
    requires: Mapping[str, Needs] = field(default_factory=dict)
    # The page type's `kind` values (`[review] skip_page_kinds` — #155); None = not checked
    page_kinds: frozenset[str] | None = None

    @property
    def switchable(self) -> frozenset[str]:
        """The names `[types] enabled` switches on — also its default."""
        return self.defined - self.always_on

    def missing_dependencies(self, enabled: frozenset[str]) -> dict[str, Needs]:
        """For each type that is on, the required refs none of whose targets is on."""
        on = (enabled & self.defined) | self.always_on
        gaps = {
            name: tuple(targets for targets in needs if not targets & on)
            for name, needs in self.requires.items()
            if name in on
        }
        return {name: missing for name, missing in gaps.items() if missing}


def needs_text(missing: Needs) -> str:
    """`business_line, organization` — or `organization or person` for a field with two targets."""
    return ", ".join(sorted(" or ".join(sorted(targets)) for targets in missing))
