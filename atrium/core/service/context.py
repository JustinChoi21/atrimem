"""One command inside the write function's transaction — the shared steps every handler uses.

Handlers call these in the order ADR-003 ② fixes: grade → permission (`authorize`) → validation →
boundary (`check_boundary`) → version (`check_version`) → rows, links, change log and index
(`open_commit` · `event`). Any `Rejected` raised along the way rolls the transaction back.
"""

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from atrium.core.contracts.ids import InvalidIdError, Prefix, parse_entity_id
from atrium.core.contracts.records import (
    Command,
    CommitEvent,
    ConnectionSwitches,
    JsonValue,
    Link,
    TokenScope,
    Via,
)
from atrium.core.contracts.search import SearchWeights
from atrium.core.domain.boundary import find_sensitive
from atrium.core.domain.references import references
from atrium.core.registry.model import GRADE_ORDER, Grade, Relation, Role, TypeDef
from atrium.core.registry.registry import Registry, UnknownTypeError
from atrium.core.registry.validate import FieldError
from atrium.core.service.catalog import CatalogEntry
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.store import changelog, entities, relations
from atrium.core.store.changelog import NewCommit
from atrium.core.store.member_access import revoke_member_access
from atrium.core.store.sensitive import sensitive_ids

MEMBER_KIND = "member"
PERSON = "person"
# What a `capture` token may run (ADR-022 · REQ-113): `POST /capture` makes a page and nothing else.
CAPTURE_ACTIONS = frozenset({"page.create"})


def higher(a: tuple[Grade, Role], b: tuple[Grade, Role]) -> tuple[Grade, Role]:
    """The stricter of two (grade, role) pairs — the higher grade, and admin if either needs it."""
    grade = a[0] if GRADE_ORDER[a[0]] >= GRADE_ORDER[b[0]] else b[0]
    role = Role.ADMIN if Role.ADMIN in (a[1], b[1]) else Role.MEMBER
    return grade, role


@dataclass(frozen=True, slots=True)
class StoreLookup:
    """Read access to stored rows for the domain rules (atrium/core/domain/rules.py `Lookup`)."""

    conn: sqlite3.Connection
    active: Registry

    def ids_where(self, type_name: str, equals: Mapping[str, JsonValue]) -> list[str]:
        return entities.find_ids(self.conn, self.active.get(type_name).table, equals)

    def fetch(self, type_name: str, entity_id: str) -> Mapping[str, object] | None:
        return entities.fetch_entity(self.conn, self.active.get(type_name).table, entity_id)


@dataclass
class WriteContext:
    conn: sqlite3.Connection
    active: Registry  # the switched-on types
    command: Command
    entry: CatalogEntry
    now: str
    seq: int | None = None
    _events: list[CommitEvent] = field(default_factory=list)
    home: str | None = None  # Atrium's own origin, for references in text (#67)
    search_weights: SearchWeights = field(default_factory=SearchWeights)  # `[search]` (#108)
    # The connections' sensitive read switches (ADR-021 ⑥ · #124) — only
    # `connection.set_sensitive_read` uses them; None when the service runs without the stores.
    connections: ConnectionSwitches | None = None
    # `[mirror] connection` (ADR-025 ③): the one connection that writes a mirror type's managed
    # fields — atrium/core/service/mirror.py.
    mirror_connection: str | None = None
    agenda_zone: str = "UTC"  # `[company] timezone`: the local days of `agenda.list` (issue 244)

    @property
    def events(self) -> tuple[CommitEvent, ...]:
        return tuple(self._events)

    @property
    def reads_sensitive(self) -> bool:
        """Whether this call may see sensitive pages and tasks (ADR-021): always on a person's path
        (console, CLI), and on an AI connection only while its switch is on. Reads, Activity and
        writes act on it through `hidden` (#122 · #123)."""
        connection = self.command.connection
        return connection is None or connection.sensitive_read

    @cached_property
    def hidden(self) -> frozenset[str]:
        """The ids this call treats as missing (ADR-021 ⑧ · #122): every sensitive page and task
        when the call may not read them, none otherwise. Read once per call, so every query of
        one answer leaves out the same set."""
        return frozenset() if self.reads_sensitive else sensitive_ids(self.conn)

    @property
    def typedef(self) -> TypeDef:
        if self.entry.type_name is None:
            raise RuntimeError(f"{self.entry.id} is not a common action")
        return self.active.get(self.entry.type_name)

    # -- reading other rows -------------------------------------------------------------------

    def ids_where(self, type_name: str, equals: Mapping[str, JsonValue]) -> list[str]:
        return StoreLookup(self.conn, self.active).ids_where(type_name, equals)

    def fetch(self, type_name: str, entity_id: str) -> Mapping[str, object] | None:
        return StoreLookup(self.conn, self.active).fetch(type_name, entity_id)

    def resolve(
        self, object_id: JsonValue, field_name: str, *, hidden_page_ok: bool = False
    ) -> tuple[TypeDef, dict[str, object]]:
        """The switched-on type and stored row of an object id given in the command.

        An id this call may not read (`hidden`) is refused exactly as a missing one (ADR-021 ⑧ ·
        #123) — unless it is a page and `hidden_page_ok`: the two writes a connection without read
        may still make, a page under a sensitive parent and an append to a sensitive page (owner's
        decision C). A hidden task is never accepted: it answers just as a missing id."""
        try:
            entity = parse_entity_id(object_id) if isinstance(object_id, str) else None
            typedef = self.active.type_of(entity) if entity is not None else None
        except (InvalidIdError, UnknownTypeError):
            typedef = None
        if typedef is None or not isinstance(object_id, str):
            raise Rejected(RejectCode.INVALID, (FieldError(field_name, "not_ref"),))
        page_ok = hidden_page_ok and typedef.prefix is Prefix.PAGE
        if object_id in self.hidden and not page_ok:
            raise Rejected(RejectCode.NOT_FOUND, params={"id": object_id})
        row = entities.fetch_entity(self.conn, typedef.table, object_id)
        if row is None:
            raise Rejected(RejectCode.NOT_FOUND, params={"id": object_id})
        return typedef, row

    # -- permission -----------------------------------------------------------------------------

    def _actor_row(self) -> dict[str, object] | None:
        try:
            actor = parse_entity_id(self.command.actor)
        except InvalidIdError:
            return None
        if actor.prefix is not Prefix.PERSON:
            return None  # System actors arrive with service tokens (I-20)
        person = self.active.by_prefix(Prefix.PERSON)
        return entities.fetch_entity(self.conn, person.table, self.command.actor)

    def authorize(self, grade: Grade, role: Role) -> None:
        """Refuse unless path and token allow `grade` and the actor's current role allows `role`.

        The token's scope only narrows the role (REQ-007): a `read` token runs read actions only,
        a `capture` token only `CAPTURE_ACTIONS` (ADR-022), a `feed` token nothing (ADR-023 ② — it
        reads through the feed only).
        """
        scope = self.command.scope
        if self.command.via is Via.MCP and grade is Grade.HUMAN:
            raise Rejected(RejectCode.HUMAN_ONLY, params={"action": self.entry.id})
        if scope is TokenScope.READ and grade is not Grade.READ:
            raise Rejected(RejectCode.OUT_OF_SCOPE, params={"action": self.entry.id})
        if scope is TokenScope.CAPTURE and self.entry.id not in CAPTURE_ACTIONS:
            raise Rejected(RejectCode.OUT_OF_SCOPE, params={"action": self.entry.id})
        if scope is TokenScope.FEED:
            raise Rejected(RejectCode.OUT_OF_SCOPE, params={"action": self.entry.id})
        row = self._actor_row()
        active_member = (
            row is not None
            and row["kind"] == MEMBER_KIND
            and bool(row["active"])
            and not bool(row["retracted"])
        )
        if row is None or not active_member:
            raise Rejected(RejectCode.UNKNOWN_ACTOR)
        if role is Role.ADMIN and row["role"] != Role.ADMIN.value:
            raise Rejected(RejectCode.FORBIDDEN, params={"action": self.entry.id})

    def no_members(self) -> bool:
        person = self.active.by_prefix(Prefix.PERSON)
        return not entities.find_ids(self.conn, person.table, {"kind": MEMBER_KIND})

    # -- boundary and version ---------------------------------------------------------------------

    def check_boundary(self, texts: Mapping[str, str]) -> None:
        """Refuse when any free-text value holds a secret or sensitive identifier (REQ-008)."""
        errors = tuple(
            FieldError(name, "sensitive", {"kind": finding.kind.value})
            for name, text in texts.items()
            for finding in find_sensitive(text)
        )
        if errors:
            raise Rejected(RejectCode.INVALID, errors)

    def check_version(self, current_ver: int) -> None:
        base = self.command.base_ver
        if base is not None and base != current_ver:
            raise Rejected(RejectCode.CONFLICT, params={"base_ver": base, "ver": current_ver})

    # -- change log -------------------------------------------------------------------------------

    def open_commit(
        self,
        summary: Mapping[str, JsonValue],
        actor: str | None = None,
        undo_of: int | None = None,
    ) -> int:
        """Add the commit row; rows written next can name its `seq`."""
        self.seq = changelog.insert_commit(
            self.conn,
            NewCommit(
                ts=self.now,
                cmd=self.command.cmd,
                action=self.entry.id,
                actor=actor or self.command.actor,
                via=self.command.via,
                client=self.command.client,
                summary=summary,
                undo_of=undo_of,
            ),
        )
        return self.seq

    def event(
        self,
        kind: str,
        target: str,
        ver: int,
        before: Mapping[str, JsonValue] | None,
        after: Mapping[str, JsonValue] | None,
    ) -> None:
        if self.seq is None:
            raise RuntimeError("open_commit must come before events")
        recorded = CommitEvent(self.seq, len(self._events) + 1, kind, target, ver, before, after)
        changelog.insert_event(self.conn, recorded)
        self._events.append(recorded)
        if kind.startswith(f"{PERSON}.") and _leaves(after):
            revoke_member_access(self.conn, target, self.now)


def _leaves(after: Mapping[str, JsonValue] | None) -> bool:
    """Whether a person event's new values make the person inactive — deactivated or retracted.
    Their credentials end with it."""
    return after is not None and (after.get("active") is False or after.get("retracted") is True)


def summary(event_type: str, **args: JsonValue) -> dict[str, JsonValue]:
    """An Activity line: key `activity.<event type>` and its arguments (ARCHITECTURE §4.2)."""
    return {"key": f"activity.{event_type}", "args": json.loads(json.dumps(args))}


def mirror_links(
    ctx: WriteContext,
    typedef: TypeDef,
    entity_id: str,
    before: Mapping[str, JsonValue],
    after: Mapping[str, Any],
) -> None:
    """Keep `links` equal to reference fields that declare `link` (REQ-017) and to texts that
    relations are drawn from (`from_text` — #66). `after` holds the fields being written."""
    seq = ctx.seq if ctx.seq is not None else 0
    for spec in typedef.fields:
        if spec.link is None or spec.name not in after or before.get(spec.name) == after[spec.name]:
            continue
        old, new = before.get(spec.name), after[spec.name]
        if isinstance(old, str):
            relations.remove_link(ctx.conn, entity_id, spec.link, old, seq)
        if isinstance(new, str):
            relations.add_link(ctx.conn, Link(entity_id, spec.link, new, seq))
    for relation in typedef.relations:
        if relation.from_text is not None and relation.from_text in after:
            text = after[relation.from_text]
            mirror_text(ctx.conn, ctx.active, seq, entity_id, relation, text, ctx.home)


def _active_target(active: Registry, relation: Relation, object_id: str) -> bool:
    """Whether `object_id` is of a switched-on type `relation` may point at."""
    try:
        typedef = active.type_of(parse_entity_id(object_id))
    except (InvalidIdError, UnknownTypeError):
        return False
    return typedef.name in relation.to


def mentioned(
    lookup: StoreLookup, entity_id: str, relation: Relation, text: object, home: str | None = None
) -> set[str]:
    """The objects `text` names that `relation` may point at: an existing object (retracted or not)
    of a switched-on type in `relation.to`, never `entity_id` itself (#66). `home` is Atrium's own
    origin — its absolute URLs name objects too (#67)."""
    found: set[str] = set()
    for ref in references(text if isinstance(text, str) else "", home):
        if ref == entity_id or not _active_target(lookup.active, relation, ref):
            continue
        if lookup.fetch(lookup.active.type_of(parse_entity_id(ref)).name, ref):
            found.add(ref)
    return found


def text_decided(
    conn: sqlite3.Connection, active: Registry, entity_id: str, relation: Relation
) -> set[str]:
    """The object's live `relation` rows its text decides — those to a switched-on type. A row to a
    type switched off stays as it is, neither removed nor made, until the type is on again (#67)."""
    live = relations.live_targets(conn, entity_id, relation.rel)
    return {to_id for to_id in live if _active_target(active, relation, to_id)}


def mirror_text(
    conn: sqlite3.Connection,
    active: Registry,
    seq: int,
    entity_id: str,
    relation: Relation,
    text: object,
    home: str | None = None,
) -> tuple[list[str], list[str]]:
    """Make the object's live `relation` rows equal to what `text` names, as commit `seq` — rows
    no longer named are marked removed (`remove_link`), named ones are added or revived. Rows to
    a switched-off type are left alone (`text_decided`). Returns (added, removed) in id order."""
    wanted = mentioned(StoreLookup(conn, active), entity_id, relation, text, home)
    live = text_decided(conn, active, entity_id, relation)
    added, removed = sorted(wanted - live), sorted(live - wanted)
    for to_id in removed:
        relations.remove_link(conn, entity_id, relation.rel, to_id, seq)
    for to_id in added:
        relations.add_link(conn, Link(entity_id, relation.rel, to_id, seq))
    return added, removed
