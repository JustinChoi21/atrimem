"""The write function `apply` and the read entry point `read` (ADR-003 · ARCHITECTURE §5 · §6).

Console, MCP and CLI all call these (REQ-005). `apply` runs one command in one SQLite transaction
(`BEGIN IMMEDIATE`): idempotency → catalog (action exists · type switched on) → the action's handler
(grade → permission → validation → type rules → boundary → version → rows + links + change log +
search index) → COMMIT. Any refusal or error rolls back, so nothing of a failed command remains.
"""

import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from atrium.core.contracts.ids import InvalidIdError, Prefix, parse_entity_id
from atrium.core.contracts.records import (
    AiConnection,
    Command,
    Commit,
    ConnectionSwitches,
    JsonValue,
    Via,
)
from atrium.core.contracts.search import SearchWeights
from atrium.core.domain.references import site_origin
from atrium.core.registry.model import Role
from atrium.core.registry.registry import Registry, UnknownTypeError
from atrium.core.service import agenda, graph_reads, reads, ref_reads
from atrium.core.service.catalog import CatalogEntry, build_catalog
from atrium.core.service.connection_writes import CONNECTION_HANDLERS
from atrium.core.service.context import WriteContext
from atrium.core.service.entity_writes import COMMON_HANDLERS
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.import_writes import IMPORT_HANDLERS
from atrium.core.service.locale_writes import LOCALE_HANDLERS
from atrium.core.service.mention_writes import MENTION_HANDLERS
from atrium.core.service.page_writes import PAGE_HANDLERS, VERB_HANDLERS
from atrium.core.service.relation_writes import NAMED_HANDLERS
from atrium.core.service.sensitive_writes import SENSITIVE_HANDLERS
from atrium.core.service.task_writes import TASK_HANDLERS
from atrium.core.service.undo import UNDO_HANDLERS
from atrium.core.service.undo import Viewer as UndoViewer
from atrium.core.service.undo import blocker as undo_blocker
from atrium.core.store import changelog, entities, prefs
from atrium.core.store.entities import FILTER_CHOICES
from atrium.core.store.sensitive import sensitive_ids

Clock = Callable[[], datetime]
# The writes a connection without sensitive read may make to a sensitive item (owner's decision C —
# ADR-021 ⑧ · #123): a page under a sensitive parent, and an append to a sensitive page.
PAGE_CREATE, PAGE_APPEND = "page.create", "page.append"
BLIND_WRITES = frozenset({PAGE_CREATE, PAGE_APPEND})
WriteHandler = Callable[[WriteContext], None]
ReadHandler = Callable[[WriteContext], JsonValue]


def _same_place(prior: Commit, command: Command) -> bool:
    """Whether `command` aims where the earlier `prior` did: the page it appends to, or the parent
    it creates a page under (`BLIND_WRITES`)."""
    first = prior.events[0]
    if prior.action == PAGE_APPEND:
        return command.target == first.target
    parent = None if first.after is None else first.after.get("parent")
    return parent is not None and command.args.get("parent") == parent


def utc_now() -> datetime:
    return datetime.now(UTC)


def _timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


@dataclass(frozen=True, slots=True)
class Applied:
    """What a command did: its commit, the object it targeted and that object's `ver` after it.

    `replayed` is True when the idempotency key had already been applied and nothing new happened.
    `hidden` is True when the caller may not read the target (a connection without sensitive read
    that created a page under a sensitive parent or appended to a sensitive page — ADR-021 ⑧ ·
    #123): its answer then carries only the id, the commit, the ver and the link.
    """

    seq: int
    target: str
    ver: int
    replayed: bool = False
    hidden: bool = False


class Service:
    """The only entry to company data. Pass the full registry and the switched-on type names."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        registry: Registry,
        enabled: Iterable[str],
        clock: Clock = utc_now,
        base_url: str | None = None,
        search_weights: SearchWeights | None = None,
        mirror_connection: str | None = None,
        agenda_zone: str = "UTC",
    ) -> None:
        """`base_url` (the server's) makes Atrium's own absolute URLs count as references (#67).
        `search_weights` (the config's `[search]`, the defaults when None) rank every search —
        console, MCP and `atrium eval recall` alike (#108)."""
        self.conn = conn
        self.search_weights = SearchWeights() if search_weights is None else search_weights
        self.home = site_origin(base_url)
        self.mirror_connection = mirror_connection  # `[mirror] connection` (ADR-025 ③)
        self.agenda_zone = agenda_zone  # `[company] timezone` — `agenda`'s local days (issue 244)
        self.registry = registry
        self.active = registry.active(enabled)
        self.catalog: Mapping[str, CatalogEntry] = build_catalog(self.active)
        self._defined: Mapping[str, CatalogEntry] = build_catalog(registry)
        self._clock = clock
        # The token and OAuth stores' switches (ADR-021 ⑥ · #124). They are built over this
        # service (their members are its Persons), so atrium/app/wiring.py joins them after it.
        self.connections: ConnectionSwitches | None = None

    # -- catalog ----------------------------------------------------------------------------------

    def _entry(self, action: str) -> CatalogEntry:
        entry = self.catalog.get(action)
        if entry is not None:
            return entry
        code = RejectCode.TYPE_OFF if action in self._defined else RejectCode.UNKNOWN_ACTION
        raise Rejected(code, params={"action": action})

    def write_handler(self, entry: CatalogEntry) -> WriteHandler | None:
        if entry.verb is not None and entry.writes:
            own = VERB_HANDLERS.get((entry.type_name or "", entry.verb))
            return own or COMMON_HANDLERS.get(entry.verb)
        return (
            NAMED_HANDLERS.get(entry.id)
            or TASK_HANDLERS.get(entry.id)
            or PAGE_HANDLERS.get(entry.id)
            or MENTION_HANDLERS.get(entry.id)
            or IMPORT_HANDLERS.get(entry.id)
            or SENSITIVE_HANDLERS.get(entry.id)
            or CONNECTION_HANDLERS.get(entry.id)
            or LOCALE_HANDLERS.get(entry.id)
            or UNDO_HANDLERS.get(entry.id)
        )

    def read_handler(self, entry: CatalogEntry) -> ReadHandler | None:
        if entry.verb == "get":
            return reads.get
        if entry.verb == "list":
            return reads.list_
        if entry.verb == "search":
            return lambda ctx: reads.search(ctx, [ctx.typedef.name])
        return {
            "schema.describe": reads.describe,
            "activity.list": reads.activity,
            "activity.get": reads.commit,
            "page.history": reads.page_history,
            "graph.overview": graph_reads.overview,
            "external_ref.list": ref_reads.list_refs,
            "agenda.list": agenda.agenda,
        }.get(entry.id)

    def handles(self, action: str) -> bool:
        """Whether a catalog action has a handler (REQ-007 — every catalog action is runnable)."""
        entry = self.catalog[action]
        handler = self.write_handler(entry) if entry.writes else self.read_handler(entry)
        return handler is not None

    # -- transactions -----------------------------------------------------------------------------

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    def _replay(self, prior: Commit, command: Command) -> Applied:
        """What the earlier command with this key did.

        Every AI connection comes in as the same member, so they share the key space. For a caller
        that may not read sensitive items, a commit that touches one is replayed only when it is a
        write that caller may make itself (a page under a sensitive parent, an append) aimed at the
        same place — the same page to append to, the same parent to create under. Anything else
        is `not_found`, naming nothing: the commit is as missing to it as in Activity (#123)."""
        first = prior.events[0]
        hidden = self._hidden_from(command)
        if hidden and changelog.get_commit(self.conn, prior.seq, hidden) is None:
            blind = prior.action in BLIND_WRITES and first.target in hidden
            if not (blind and prior.action == command.action and _same_place(prior, command)):
                raise Rejected(RejectCode.NOT_FOUND)
        if prior.action != command.action or prior.actor != command.actor:
            raise Rejected(RejectCode.CMD_REUSED)
        return Applied(
            prior.seq, first.target, first.ver, replayed=True, hidden=first.target in hidden
        )

    def _hidden_from(self, command: Command) -> frozenset[str]:
        """The sensitive ids, as now, when `command`'s connection may not read them — else none."""
        connection = command.connection
        if connection is None or connection.sensitive_read:
            return frozenset()
        return sensitive_ids(self.conn)

    def apply(self, command: Command) -> Applied:
        """Run one write command in one transaction and return what it did."""
        with self._transaction():
            prior = changelog.find_commit(self.conn, command.cmd)
            if prior is not None:
                return self._replay(prior, command)
            entry = self._entry(command.action)
            handler = self.write_handler(entry) if entry.writes else None
            if handler is None:
                raise Rejected(RejectCode.NOT_A_WRITE, params={"action": command.action})
            ctx = self._context(command, entry)
            handler(ctx)
            if ctx.seq is None or not ctx.events:
                raise RuntimeError(f"{entry.id} finished without recording a commit")
            first = ctx.events[0]
            hidden = first.target in self._hidden_from(command)  # read again: a new page counts
            return Applied(ctx.seq, first.target, first.ver, hidden=hidden)

    def read(
        self,
        actor: str,
        via: Via,
        action: str,
        args: Mapping[str, JsonValue] | None = None,
        connection: AiConnection | None = None,
    ) -> JsonValue:
        """Run one read action as `actor` — permission is checked again on every call. An MCP call
        passes its `connection` (ADR-021); a person's path (console, CLI) passes none."""
        entry = self._entry(action)
        handler = None if entry.writes else self.read_handler(entry)
        if handler is None:
            raise Rejected(RejectCode.NOT_A_WRITE, params={"action": action})
        command = Command(
            cmd="", action=action, actor=actor, via=via, args=args or {}, connection=connection
        )
        ctx = self._context(command, entry)
        ctx.authorize(entry.grade, entry.role)
        return handler(ctx)

    def search(
        self,
        actor: str,
        via: Via,
        query: str,
        /,
        types: Iterable[str] | None = None,
        connection: AiConnection | None = None,
        *,
        limit: JsonValue = None,
        cursor: JsonValue = None,
    ) -> JsonValue:
        """Search across switched-on types (all of them when `types` is None) — ADR-014. An MCP
        call passes its `connection` (ADR-021). `limit` and `cursor` page the hits (checked by
        `reads.search`); they are the only paging arguments, so nothing else can be passed as one
        and no argument can take another's place."""
        chosen = list(types) if types is not None else list(self.active.names())
        entries = [self._entry(f"{name}.search") for name in chosen]
        entry = entries[0] if entries else self._entry(f"{Prefix.PERSON.name.lower()}.search")
        page = {"limit": limit, "cursor": cursor}
        args: dict[str, JsonValue] = {"query": query}
        args |= {name: value for name, value in page.items() if value is not None}
        command = Command("", entry.id, actor, via, args=args, connection=connection)
        ctx = self._context(command, entry)
        ctx.authorize(entry.grade, entry.role)
        return reads.search(ctx, chosen)

    # -- the console's lists, many rows at once (#218) ---------------------------------------------

    def _screen(
        self, actor: str, via: Via, action: str, args: Mapping[str, JsonValue] | None = None
    ) -> WriteContext:
        """A read context for `action`, authorized as `read` authorizes it: the helpers below
        answer what that action answers, for many objects in one query. A person's path only."""
        entry = self._entry(action)
        command = Command(cmd="", action=action, actor=actor, via=via, args=args or {})
        ctx = self._context(command, entry)
        ctx.authorize(entry.grade, entry.role)
        return ctx

    def _by_type(self, ids: Iterable[str]) -> dict[str, list[str]]:
        """The ids of switched-on types, by type name; any other id is left out."""
        found: dict[str, list[str]] = {}
        for object_id in dict.fromkeys(ids):
            try:
                typedef = self.active.type_of(parse_entity_id(object_id))
            except (InvalidIdError, UnknownTypeError):
                continue
            found.setdefault(typedef.name, []).append(object_id)
        return found

    def titles(self, actor: str, via: Via, ids: Iterable[str]) -> dict[str, JsonValue]:
        """Each object's title field as `<type>.get` shows it; an id `get` would not find (missing,
        hidden, of a type that is off) is not in the answer. One query per type."""
        found: dict[str, JsonValue] = {}
        for name, chosen in self._by_type(ids).items():
            found |= reads.titles(self._screen(actor, via, f"{name}.get"), chosen)
        return found

    def filter_values(
        self, actor: str, via: Via, type_name: str, name: str, limit: int = FILTER_CHOICES
    ) -> list[JsonValue]:
        """The distinct values a list filter field holds on the objects `<type>.list` shows, for a
        filter's choices (a task's `list` — #237). One query."""
        return reads.filter_values(self._screen(actor, via, f"{type_name}.list"), name, limit)

    def outgoing(self, actor: str, via: Via, ids: Iterable[str], rel: str) -> dict[str, list[str]]:
        """Each object's live `rel` links from it, as `<type>.get`'s `links` list them (their `to`
        ends, in order). One query per type."""
        found: dict[str, list[str]] = {}
        for name, chosen in self._by_type(ids).items():
            found |= reads.outgoing(self._screen(actor, via, f"{name}.get"), chosen, rel)
        return found

    def last_changes(self, actor: str, via: Via, targets: Iterable[str]) -> dict[str, JsonValue]:
        """The newest commit touching each target, as `activity.list` with that `target` and
        `limit` 1 gives it, without events — for a list's "Updated … by …" in two queries."""
        ctx = self._screen(actor, via, "activity.list")
        return reads.last_changes(ctx, list(dict.fromkeys(targets)))

    def activity_brief(self, actor: str, via: Via, args: Mapping[str, JsonValue]) -> JsonValue:
        """`activity.list` whose events carry no `before` · `after` (each is None): what a screen
        needs to count commits and the objects they touched, without reading page bodies."""
        return reads.activity(self._screen(actor, via, "activity.list", args), values=False)

    # -- undo · per-member state ------------------------------------------------------------------

    def undo_blockers(self, actor: str, seqs: Iterable[int]) -> dict[int, Rejected | None]:
        """For each commit, the refusal `commit.undo` would give `actor` now (None = it would run).

        Lets a screen grey out an Undo button with its reason (REQ-071) without writing anything.
        """
        row = self.member_record(person_id=actor)
        viewer = UndoViewer(actor, row is not None and row.get("role") == Role.ADMIN.value)
        found: dict[int, Rejected | None] = {}
        for seq in seqs:
            commit = changelog.get_commit(self.conn, seq)
            found[seq] = (
                Rejected(RejectCode.NOT_FOUND)
                if commit is None
                else undo_blocker(self.conn, self.active, commit, viewer)
            )
        return found

    def user_pref(self, person_id: str, key: str) -> str | None:
        """A member's own screen state (`user_prefs`) — not company data, not in the change log."""
        return prefs.get_pref(self.conn, person_id, key)

    def set_user_pref(self, person_id: str, key: str, value: str) -> None:
        with self._transaction():
            prefs.set_pref(self.conn, person_id, key, value)

    # -- helpers ----------------------------------------------------------------------------------

    def now(self) -> str:
        return _timestamp(self._clock())

    def _context(self, command: Command, entry: CatalogEntry) -> WriteContext:
        return WriteContext(
            self.conn,
            self.active,
            command,
            entry,
            self.now(),
            home=self.home,
            search_weights=self.search_weights,
            connections=self.connections,
            mirror_connection=self.mirror_connection,
            agenda_zone=self.agenda_zone,
        )

    def next_id(self, type_name: str) -> str:
        """The id the next `create` of this type will get (used by the bootstrap actor)."""
        prefix = self.registry.get(type_name).prefix
        return f"{prefix.value}-{entities.peek_number(self.conn, prefix.value)}"

    def members(self) -> list[str]:
        person = self.registry.by_prefix(Prefix.PERSON)
        return entities.find_ids(self.conn, person.table, {"kind": "member"})

    def member_record(
        self, person_id: str | None = None, email: str | None = None
    ) -> dict[str, JsonValue] | None:
        """One member Person by id or by (lower-case) email, retracted ones included — for sign-in.

        Contacts are never returned: an account is a member (ARCHITECTURE §7).
        """
        if person_id is None and email is None:
            raise ValueError("member_record needs a person_id or an email")
        person = self.registry.by_prefix(Prefix.PERSON)
        equals: dict[str, JsonValue] = {"kind": "member"}
        if person_id is not None:
            equals["id"] = person_id
        if email is not None:
            equals["email"] = email
        found = entities.find_ids(self.conn, person.table, equals)
        if len(found) != 1:
            return None
        row = entities.fetch_entity(self.conn, person.table, found[0])
        return None if row is None else dict(row)
