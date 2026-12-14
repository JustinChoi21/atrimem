"""Short object ids — `T-42`, `T-42.3`, `M-7.r2` (ARCHITECTURE §4.1).

An id is a type prefix and a positive number. Three kinds of child records number inside their
parent: task progress notes (`T-42.3`), meeting note revisions (`M-7.r2`) and page revisions
(`W-5.r4`). Numbers never have leading zeros, so every id has exactly one spelling.
"""

import re
from dataclasses import dataclass
from enum import StrEnum


class Prefix(StrEnum):
    """The thirteen entity types, by their id prefix (ADR-013 ③ — Event `C` from the Amendment of
    2026-12-13)."""

    PERSON = "P"
    ORGANIZATION = "O"
    BUSINESS_LINE = "B"
    ENGAGEMENT = "E"
    PROJECT = "J"
    TASK = "T"
    MEETING = "M"
    DECISION = "D"
    FACT = "K"
    FINANCE = "F"
    SYSTEM = "S"
    PAGE = "W"
    EVENT = "C"  # a copy of an outside calendar event (ADR-025 ③ · REQ-035)


class ChildKind(StrEnum):
    """Records numbered inside a parent entity."""

    NOTE = "note"  # T-42.3
    REVISION = "revision"  # M-7.r2 · W-5.r4


# Which parent prefix may carry which child kind, and the separator that spells it.
CHILD_KINDS: dict[Prefix, ChildKind] = {
    Prefix.TASK: ChildKind.NOTE,
    Prefix.MEETING: ChildKind.REVISION,
    Prefix.PAGE: ChildKind.REVISION,
}
_CHILD_SEPARATOR: dict[ChildKind, str] = {ChildKind.NOTE: ".", ChildKind.REVISION: ".r"}

_NUMBER = r"[1-9][0-9]*"
_ID_PATTERN = re.compile(
    rf"(?P<prefix>[A-Z])-(?P<number>{_NUMBER})(?:(?P<sep>\.r?)(?P<child>{_NUMBER}))?"
)


class InvalidIdError(ValueError):
    """The text is not a well-formed object id."""


@dataclass(frozen=True, slots=True)
class EntityId:
    prefix: Prefix
    number: int

    def __post_init__(self) -> None:
        if self.number < 1:
            raise InvalidIdError(f"id number must be positive: {self.number}")

    def __str__(self) -> str:
        return f"{self.prefix.value}-{self.number}"


@dataclass(frozen=True, slots=True)
class ChildId:
    parent: EntityId
    kind: ChildKind
    number: int

    def __post_init__(self) -> None:
        if self.number < 1:
            raise InvalidIdError(f"child number must be positive: {self.number}")
        if CHILD_KINDS.get(self.parent.prefix) is not self.kind:
            raise InvalidIdError(f"{self.parent} cannot have a {self.kind.value} child")

    def __str__(self) -> str:
        return f"{self.parent}{_CHILD_SEPARATOR[self.kind]}{self.number}"


ObjectId = EntityId | ChildId


def parse_id(text: str) -> ObjectId:
    """Parse an id; `str()` of the result gives back the same text."""
    match = _ID_PATTERN.fullmatch(text)
    if match is None:
        raise InvalidIdError(f"not an object id: {text!r}")
    try:
        prefix = Prefix(match["prefix"])
    except ValueError:
        raise InvalidIdError(f"unknown id prefix: {text!r}") from None
    parent = EntityId(prefix, int(match["number"]))
    if match["sep"] is None:
        return parent
    kind = ChildKind.NOTE if match["sep"] == "." else ChildKind.REVISION
    return ChildId(parent, kind, int(match["child"]))


def parse_entity_id(text: str) -> EntityId:
    """Parse an id that must name an entity, not a child record."""
    parsed = parse_id(text)
    if not isinstance(parsed, EntityId):
        raise InvalidIdError(f"expected an entity id, got a child id: {text!r}")
    return parsed
