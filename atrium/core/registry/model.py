"""What a type definition holds once loaded (ADR-013 ① · ARCHITECTURE §4.3).

These records are the single in-memory form of `atrium/core/registry/types/*.toml`. Validators, MCP
input schemas, `describe_schema`, console screen specs and the schema check are all derived from
them.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from atrium.core.contracts.ids import Prefix
from atrium.core.contracts.records import JsonValue


class Grade(StrEnum):
    """How the MCP path treats an action (ADR-003 ③ · ARCHITECTURE §6)."""

    READ = "read"
    WRITE = "write"
    HUMAN = "human"


GRADE_ORDER: dict[Grade, int] = {Grade.READ: 0, Grade.WRITE: 1, Grade.HUMAN: 2}


class Role(StrEnum):
    MEMBER = "member"
    ADMIN = "admin"


class FieldKind(StrEnum):
    STR = "str"  # one line, surrounding whitespace trimmed
    MARKDOWN = "markdown"  # long text, kept as written
    EMAIL = "email"  # trimmed and lower-cased
    ENUM = "enum"  # one of `values`
    BOOL = "bool"
    INT = "int"
    DATE = "date"  # YYYY-MM-DD
    DATETIME = "datetime"  # UTC ISO-8601 with `Z`
    REF = "ref"  # an entity id of one of the `to` types


# Common actions every type declares (ARCHITECTURE §6). Named actions live in atrium/core/domain.
COMMON_ACTIONS = ("list", "get", "search", "create", "update", "retract", "restore", "purge")
# These three are human for every type — the loader refuses anything else (REQ-007).
ALWAYS_HUMAN_ACTIONS = frozenset({"retract", "restore", "purge"})

# Columns every entity table has (ARCHITECTURE §4.3), in table order.
COMMON_COLUMNS = (
    "id",
    "ver",
    "created_at",
    "created_by",
    "created_via",
    "updated_at",
    "retracted",
    "retracted_reason",
)

# Type name ↔ id prefix: the type name is the `Prefix` member name in lower case.
TYPE_PREFIXES: dict[str, Prefix] = {member.name.lower(): member for member in Prefix}


@dataclass(frozen=True, slots=True)
class Condition:
    """True when the record's `field` holds one of `values`."""

    field: str
    values: tuple[str, ...]

    def holds(self, record: Mapping[str, JsonValue]) -> bool:
        return record.get(self.field) in self.values


@dataclass(frozen=True, slots=True)
class FieldDef:
    name: str
    kind: FieldKind
    required: bool = False
    max_length: int | None = None
    values: tuple[str, ...] = ()  # enum only
    to: tuple[str, ...] = ()  # ref only — type names
    link: str | None = None  # ref only — the relation `links` mirrors this field with
    default: JsonValue = None
    when: Condition | None = None  # the field applies only then; otherwise it must stay empty
    managed: bool = False  # set by the write function, never by a client (Task `source`)

    @property
    def nullable(self) -> bool:
        """Whether the column may hold NULL — required-always and defaulted fields may not."""
        return self.default is None and (self.when is not None or not self.required)


@dataclass(frozen=True, slots=True)
class Relation:
    """An allowed `links` row shape: this type --rel--> one of `to`.

    `from_text` names a markdown field when the relation is drawn from that text — its `W-<n>` ·
    `T-<n>` references (`atrium/core/domain/references.py`) — instead of being linked by hand (#66):
    the write function keeps the rows equal to the text, and `link`/`unlink` refuse it like a
    field's.
    """

    rel: str
    to: tuple[str, ...]
    from_text: str | None = None


@dataclass(frozen=True, slots=True)
class Escalation:
    """When `when` holds for the record, the action needs `grade` and `role` instead."""

    when: Condition
    grade: Grade
    role: Role


@dataclass(frozen=True, slots=True)
class ActionRule:
    grade: Grade
    role: Role = Role.MEMBER
    escalations: tuple[Escalation, ...] = ()

    def resolve(self, record: Mapping[str, JsonValue]) -> tuple[Grade, Role]:
        """The grade and role for this record — the highest escalation that applies."""
        grade, role = self.grade, self.role
        for escalation in self.escalations:
            if (
                escalation.when.holds(record)
                and GRADE_ORDER[escalation.grade] >= GRADE_ORDER[grade]
            ):
                grade = escalation.grade
                role = Role.ADMIN if Role.ADMIN in (role, escalation.role) else role
        return grade, role


@dataclass(frozen=True, slots=True)
class SearchSpec:
    title: str  # the field that fills the `search.title` column
    body: tuple[str, ...]  # fields joined into `search.body`
    summary: str | None = None  # the field that fills the `search.summary` column (#108)


@dataclass(frozen=True, slots=True)
class ListSpec:
    columns: tuple[str, ...]
    filters: tuple[str, ...]
    sort: str
    descending: bool = False
    # Tie-breakers after `sort`: (column, descending) — fields or the common `created_at` ·
    # `updated_at` columns (Task: priority, then due, then most recently updated).
    then: tuple[tuple[str, bool], ...] = ()
    # Rows a list leaves out unless the caller filters `hide.field` itself (Event: `cancelled`).
    hide: Condition | None = None

    def order(self) -> tuple[tuple[str, bool], ...]:
        return ((self.sort, self.descending), *self.then)


# Common columns a list may also order by.
ORDERABLE_COMMON = ("created_at", "updated_at")


@dataclass(frozen=True, slots=True)
class TypeDef:
    name: str  # `person` — also the `[types] enabled` entry and the MCP `type` argument
    prefix: Prefix
    table: str
    route: str  # console path segment: `/people`
    always_on: bool
    title_field: str
    status_field: str | None  # the enum field holding the lifecycle state — shown as a badge
    fields: tuple[FieldDef, ...]
    relations: tuple[Relation, ...]
    search: SearchSpec
    listing: ListSpec
    actions: Mapping[str, ActionRule]
    # A copy of an outside system (ADR-025 ③): its managed fields but `sensitive` are written only
    # by the server's `[mirror] connection`; another caller's write marks the copy `pending`.
    mirror: bool = False

    def field(self, name: str) -> FieldDef:
        for candidate in self.fields:
            if candidate.name == name:
                return candidate
        raise KeyError(f"{self.name} has no field {name!r}")

    def field_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields)
