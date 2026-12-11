"""The loaded set of types and the questions every client asks of it (ADR-013 ①).

A workspace switches types on in `[types] enabled` (ARCHITECTURE §8). Everything that faces a client
— relations offered, MCP schemas, screens — looks only at types that are both defined here and on.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from atrium.core.contracts.ids import EntityId, Prefix
from atrium.core.registry.model import Relation, TypeDef


class UnknownTypeError(KeyError):
    """No type of that name or prefix is defined."""


@dataclass(frozen=True, slots=True)
class Registry:
    types: tuple[TypeDef, ...]

    def names(self) -> tuple[str, ...]:
        return tuple(t.name for t in self.types)

    def get(self, name: str) -> TypeDef:
        for typedef in self.types:
            if typedef.name == name:
                return typedef
        raise UnknownTypeError(name)

    def by_prefix(self, prefix: Prefix) -> TypeDef:
        for typedef in self.types:
            if typedef.prefix is prefix:
                return typedef
        raise UnknownTypeError(prefix.value)

    def type_of(self, entity: EntityId) -> TypeDef:
        return self.by_prefix(entity.prefix)

    def active(self, enabled: Iterable[str]) -> "Registry":
        """The types that are on: always-on ones plus those named in `[types] enabled`."""
        on = set(enabled)
        return Registry(tuple(t for t in self.types if t.always_on or t.name in on))

    def relations(self, name: str) -> tuple[Relation, ...]:
        """Outgoing relations of `name`, narrowed to target types in this registry."""
        defined = set(self.names())
        found: list[Relation] = []
        for relation in self.get(name).relations:
            targets = tuple(t for t in relation.to if t in defined)
            if targets:
                found.append(Relation(relation.rel, targets, relation.from_text))
        return tuple(found)

    def incoming(self, name: str) -> tuple[tuple[str, str], ...]:
        """(from type, rel) pairs that may point at `name`."""
        return tuple(
            (typedef.name, relation.rel)
            for typedef in self.types
            for relation in self.relations(typedef.name)
            if name in relation.to
        )

    def owned(self, from_type: str, rel: str) -> bool:
        """Whether the write function keeps this relation (REQ-017 · #66): it mirrors a reference
        field (`link`) or is drawn from a text (`from_text`) — `link`/`unlink` refuse it."""
        if from_type not in self.names():
            return False
        typedef = self.get(from_type)
        return any(spec.link == rel for spec in typedef.fields) or any(
            r.rel == rel and r.from_text is not None for r in typedef.relations
        )

    def allows_link(self, from_type: str, rel: str, to_type: str) -> bool:
        """Whether a `links` row (from_type --rel--> to_type) is allowed (REQ-017)."""
        if from_type not in self.names():
            return False
        return any(r.rel == rel and to_type in r.to for r in self.relations(from_type))
