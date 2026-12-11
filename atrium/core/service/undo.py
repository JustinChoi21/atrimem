"""Undo — `commit.undo{seq}` (ADR-003 ④ · ARCHITECTURE §5.3 · REQ-071).

An undo is a new commit (`undo_of = seq`) that writes back what the original commit's events
changed, newest event first:

- `<type>.updated` · `.retracted` · `.restored` → the fields go back to their `before` values
- `<type>.created` → the object is retracted with the reason "Undone" (nothing is deleted)
- `link.added` ↔ `link.removed` · `external_ref.added` ↔ `external_ref.removed` → the opposite
- `task.status_changed` · `task.assigned` → the field goes back, like an update
- `task.note_added` → the note is retracted with the reason "Undone"
- `page.revised` · `page.renamed` · `page.described` · `page.moved` → title, body, kind, summary
  and parent go back, like an update; a body that goes back is a new revision (revisions are only
  added — REQ-106)

It is refused when an object changed after the commit (its `ver` moved on, or the relation is no
longer as the commit left it), when the commit was already undone, when it is itself an undo, when
a page's parent that goes back would now close a loop or pass the depth limit — checked on the tree
with every parent of the commit back in place, so a commit that swapped two pages undoes (also
`changed_after` — the tree changed after the commit; atrium/core/domain/page.py), or when the change
was not `write` grade (for the records as they are now) — a move back into or out of a marked
subtree counts as human (ADR-021), so it is `not_undoable`. Members undo their own
commits — their AI's included, which carry the member as actor; anyone else's needs an admin.
`blocker` gives the same answer without writing, so screens can grey the button out with a reason.
"""

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass

from atrium.core.contracts.ids import InvalidIdError, parse_entity_id
from atrium.core.contracts.records import Commit, CommitEvent, ExternalRef, JsonValue, Link
from atrium.core.domain.page import PARENT, is_sensitive, tree_errors
from atrium.core.registry.model import Grade, Role, TypeDef
from atrium.core.registry.registry import Registry, UnknownTypeError
from atrium.core.registry.validate import FieldError
from atrium.core.service.catalog import build_catalog
from atrium.core.service.context import StoreLookup, WriteContext, higher, mirror_links, summary
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.page_writes import PAGE, add_revision
from atrium.core.service.records import blank_index_row, fields_of, index_row
from atrium.core.service.task_writes import mark_note_retracted
from atrium.core.store import changelog, entities, relations, search_index, task_notes
from atrium.core.store.entities import Row

UNDO_ACTION = "commit.undo"
UNDONE_REASON = "Undone"
# Field events: a type's own field changes (`task.status_changed`) undo like an update.
FIELD_VERBS = frozenset(
    {
        "created",
        "updated",
        "retracted",
        "restored",
        "status_changed",
        "assigned",
        "revised",
        "renamed",
        "described",
        "moved",
    }
)
NOTE_ADDED = "task.note_added"
RELATION_EVENTS = frozenset(
    {"link.added", "link.removed", "external_ref.added", "external_ref.removed"}
)
# An event that reverses a field event: retracting undoes a restore and the other way round.
_INVERSE_VERB = {
    "created": "retracted",
    "updated": "updated",
    "retracted": "restored",
    "restored": "retracted",
    "status_changed": "status_changed",
    "assigned": "assigned",
    "revised": "revised",
    "renamed": "renamed",
    "described": "described",
    "moved": "moved",
}
_STATE_COLUMNS = ("retracted", "retracted_reason")


@dataclass(frozen=True, slots=True)
class Viewer:
    """Who asks to undo: the member's id and whether they are an admin."""

    id: str
    is_admin: bool


def _type_of(active: Registry, object_id: object) -> TypeDef | None:
    if not isinstance(object_id, str):
        return None
    try:
        return active.type_of(parse_entity_id(object_id))
    except (InvalidIdError, UnknownTypeError):
        return None


def _row(conn: sqlite3.Connection, active: Registry, object_id: object) -> Row | None:
    typedef = _type_of(active, object_id)
    return None if typedef is None else entities.fetch_entity(conn, typedef.table, str(object_id))


def _field_verb(active: Registry, event: CommitEvent) -> str | None:
    """`created` · `updated` · … when the event changes the target's own row, else None."""
    type_name, _, verb = event.type.rpartition(".")
    typedef = _type_of(active, event.target)
    if verb not in FIELD_VERBS or typedef is None or typedef.name != type_name:
        return None
    return verb


def _touched(event: CommitEvent) -> list[object]:
    """Every object an event involves: the target, a link's other end, a reference's System."""
    values = {**(event.before or {}), **(event.after or {})}
    extra = [values.get("to")] if event.type.startswith("link.") else [values.get("system_id")]
    return [event.target, *(v for v in extra if v is not None)]


def _grade(conn: sqlite3.Connection, active: Registry, commit: Commit) -> Grade:
    """The commit's action grade, raised by the `update` rule of every object as it is now."""
    entry = build_catalog(active).get(commit.action)
    if entry is None:
        return Grade.HUMAN
    resolved: tuple[Grade, Role] = (entry.grade, entry.role)
    for event in commit.events:
        for object_id in _touched(event):
            typedef, row = _type_of(active, object_id), _row(conn, active, object_id)
            if typedef is not None and row is not None:
                rule = typedef.actions["update"].resolve(fields_of(typedef, row))
                resolved = higher(resolved, rule)
    return resolved[0]


def _changed(conn: sqlite3.Connection, active: Registry, commit: Commit) -> str | None:
    """The first object that is no longer as the commit left it, or None."""
    last_ver: dict[str, int] = {}
    for event in commit.events:
        if _field_verb(active, event) is not None:
            last_ver[event.target] = event.ver
    for event in commit.events:
        values = event.after or event.before or {}
        if event.target in last_ver:
            row = _row(conn, active, event.target)
            if row is None or int(row["ver"]) != last_ver[event.target]:
                return event.target
        elif event.type in ("link.added", "link.removed"):
            live = relations.live_link(
                conn, event.target, str(values.get("rel")), str(values.get("to"))
            )
            if live != (event.type == "link.added"):
                return event.target
        elif event.type.startswith("external_ref.") and _ref_state_moved(conn, event):
            return event.target
        elif event.type == NOTE_ADDED:
            note = task_notes.get_note(conn, str(values.get("note")))
            if note is None or note.retracted:
                return str(values.get("note"))
    return None


@dataclass(frozen=True, slots=True)
class _WrittenBack:
    """The stored rows, with the parents an undo would write back (`parents`) already in place."""

    lookup: StoreLookup
    parents: Mapping[str, JsonValue]

    def fetch(self, type_name: str, entity_id: str) -> Mapping[str, object] | None:
        row = self.lookup.fetch(type_name, entity_id)
        if row is None or type_name != PAGE or entity_id not in self.parents:
            return row
        return {**row, PARENT: self.parents[entity_id]}

    def ids_where(self, type_name: str, equals: Mapping[str, JsonValue]) -> list[str]:
        found = self.lookup.ids_where(type_name, equals)
        if type_name != PAGE or set(equals) != {PARENT}:
            return found
        stay = [i for i in found if i not in self.parents]
        moved = [i for i, parent in self.parents.items() if parent == equals[PARENT]]
        return sorted({*stay, *moved})


def _parents_back(active: Registry, commit: Commit) -> dict[str, JsonValue]:
    """Page → the parent an undo of `commit` leaves it with, in commit order: its first event's
    `before` (the undo writes the events back newest first, so that one is written last)."""
    found: dict[str, JsonValue] = {}
    for event in commit.events:
        verb = _field_verb(active, event)
        if verb is None or verb == "created" or PARENT not in (event.after or {}):
            continue
        typedef = _type_of(active, event.target)
        if typedef is not None and typedef.name == PAGE and event.target not in found:
            found[event.target] = (event.before or {}).get(PARENT)
    return found


def _tree_broken(conn: sqlite3.Connection, active: Registry, commit: Commit) -> str | None:
    """The first page whose parent, written back, would break the tree (#65) — checked on the
    tree as it is once every parent of the commit is back, so an import that swapped two pages
    can be undone (#82)."""
    parents = _parents_back(active, commit)
    lookup = _WrittenBack(StoreLookup(conn, active), parents)
    for page_id, parent in parents.items():
        if tree_errors(page_id, parent, lookup):
            return page_id
    return None


def _moves_sensitivity(conn: sqlite3.Connection, active: Registry, commit: Commit) -> bool:
    """Whether a page's parent, written back, would make it sensitive or no longer sensitive —
    a human, admin change (ADR-021), which a write-grade undo never makes."""
    parents = _parents_back(active, commit)
    stored = StoreLookup(conn, active)
    back = _WrittenBack(stored, parents)
    return any(is_sensitive(page_id, stored) != is_sensitive(page_id, back) for page_id in parents)


def _stored_ref(event: CommitEvent) -> ExternalRef:
    values = event.after or event.before or {}

    def text(name: str) -> str | None:
        value = values.get(name)
        return value if isinstance(value, str) else None

    return ExternalRef(
        event.target, 0, text("system_id"), text("ext_id"), text("url"), text("label")
    )


def _ref_state_moved(conn: sqlite3.Connection, event: CommitEvent) -> bool:
    if event.type == "external_ref.added":
        ref_id = (event.after or {}).get("ref")
        return not isinstance(ref_id, int) or relations.get_external_ref(conn, ref_id) is None
    return relations.find_external_ref(conn, _stored_ref(event)) is not None


def _reversal_blocker(
    conn: sqlite3.Connection, active: Registry, commit: Commit
) -> Rejected | None:
    """Why this commit cannot be reversed as the data is now — permission aside."""
    if commit.undo_of is not None or commit.action == UNDO_ACTION or not commit.events:
        return Rejected(RejectCode.NOT_UNDOABLE)
    if commit.undone_by is not None:
        return Rejected(RejectCode.ALREADY_UNDONE, params={"seq": commit.undone_by})
    known = all(
        _field_verb(active, e) is not None or e.type in RELATION_EVENTS or e.type == NOTE_ADDED
        for e in commit.events
    )
    if not known or _grade(conn, active, commit) is not Grade.WRITE:
        return Rejected(RejectCode.NOT_UNDOABLE)
    target = _changed(conn, active, commit) or _tree_broken(conn, active, commit)
    if target is not None:
        return Rejected(RejectCode.CHANGED_AFTER, params={"target": target})
    if _moves_sensitivity(conn, active, commit):
        return Rejected(RejectCode.NOT_UNDOABLE)
    return None


def required_role(commit: Commit, actor: str) -> Role:
    """Your own commits (and your AI's) are yours to undo; anyone else's needs an admin."""
    return Role.MEMBER if commit.actor == actor else Role.ADMIN


def blocker(
    conn: sqlite3.Connection, active: Registry, commit: Commit, viewer: Viewer
) -> Rejected | None:
    """The refusal `commit.undo` would give this viewer now, or None when it would run."""
    if required_role(commit, viewer.id) is Role.ADMIN and not viewer.is_admin:
        return Rejected(RejectCode.FORBIDDEN, params={"action": UNDO_ACTION})
    return _reversal_blocker(conn, active, commit)


# -- writing the reversal -------------------------------------------------------------------------


def _state(row: Row, name: str) -> JsonValue:
    value = row.get(name)
    return bool(value) if name == "retracted" else value


def _revert_fields(ctx: WriteContext, event: CommitEvent, verb: str) -> None:
    typedef = _type_of(ctx.active, event.target)
    row = _row(ctx.conn, ctx.active, event.target)
    if typedef is None or row is None:
        raise Rejected(RejectCode.CHANGED_AFTER, params={"target": event.target})
    if verb == "created":
        back: dict[str, JsonValue] = {"retracted": True, "retracted_reason": UNDONE_REASON}
    else:
        back = {name: (event.before or {}).get(name) for name in event.after or {}}
    current = fields_of(typedef, row)
    now = {name: current[name] if name in current else _state(row, name) for name in back}
    ver = int(row["ver"]) + 1
    entities.update_entity(
        ctx.conn, typedef.table, event.target, {**back, "ver": ver, "updated_at": ctx.now}
    )
    field_changes = {k: v for k, v in back.items() if k not in _STATE_COLUMNS}
    mirror_links(ctx, typedef, event.target, current, field_changes)
    merged = {**current, **field_changes}
    if typedef.name == PAGE and "body" in field_changes:
        add_revision(ctx, event.target, str(merged["title"]), str(merged["body"] or ""))
    if back.get("retracted", bool(row["retracted"])):
        search_index.put(ctx.conn, blank_index_row(typedef, event.target, ctx.now))
    else:
        search_index.put(ctx.conn, index_row(typedef, event.target, ctx.now, merged))
    kind = f"{typedef.name}.{_INVERSE_VERB[verb]}"
    ctx.event(kind, event.target, ver, now, back)


def _object_ver(ctx: WriteContext, object_id: str) -> int:
    row = _row(ctx.conn, ctx.active, object_id)
    if row is None:
        raise Rejected(RejectCode.CHANGED_AFTER, params={"target": object_id})
    return int(row["ver"])


def _revert_link(ctx: WriteContext, event: CommitEvent) -> None:
    values = event.after if event.type == "link.added" else event.before
    rel, to = str((values or {}).get("rel")), str((values or {}).get("to"))
    seq = ctx.seq if ctx.seq is not None else 0
    ver = _object_ver(ctx, event.target)
    payload: dict[str, JsonValue] = {"rel": rel, "to": to}
    if event.type == "link.added":
        relations.remove_link(ctx.conn, event.target, rel, to, seq)
        ctx.event("link.removed", event.target, ver, payload, None)
    else:
        relations.add_link(ctx.conn, Link(event.target, rel, to, seq))
        ctx.event("link.added", event.target, ver, None, payload)


def _revert_ref(ctx: WriteContext, event: CommitEvent) -> None:
    seq = ctx.seq if ctx.seq is not None else 0
    ver = _object_ver(ctx, event.target)
    if event.type == "external_ref.added":
        values = dict(event.after or {})
        ref_id = values.get("ref")
        if isinstance(ref_id, int):
            relations.remove_external_ref(ctx.conn, ref_id, seq)
        ctx.event("external_ref.removed", event.target, ver, values, None)
        return
    old = _stored_ref(event)
    ref = ExternalRef(event.target, seq, old.system_id, old.ext_id, old.url, old.label)
    ref_id = relations.add_external_ref(ctx.conn, ref)
    after: dict[str, JsonValue] = {**dict(event.before or {}), "ref": ref_id}
    ctx.event("external_ref.added", event.target, ver, None, after)


def _revert_note(ctx: WriteContext, event: CommitEvent) -> None:
    note = task_notes.get_note(ctx.conn, str((event.after or {}).get("note")))
    if note is None or note.retracted:
        raise Rejected(RejectCode.CHANGED_AFTER, params={"target": event.target})
    mark_note_retracted(ctx, note, UNDONE_REASON, _object_ver(ctx, event.target))


def _seq_arg(args: Mapping[str, JsonValue]) -> int:
    seq = args.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        raise Rejected(RejectCode.INVALID, (FieldError("seq", "not_int"),))
    return seq


def undo(ctx: WriteContext) -> None:
    """`commit.undo` — write back what commit `seq` changed, as one new commit."""
    seq = _seq_arg(ctx.command.args)
    commit = changelog.get_commit(ctx.conn, seq)
    if commit is None:
        raise Rejected(RejectCode.NOT_FOUND, params={"seq": seq})
    ctx.authorize(Grade.HUMAN, required_role(commit, ctx.command.actor))
    refused = _reversal_blocker(ctx.conn, ctx.active, commit)
    if refused is not None:
        raise refused
    first = commit.events[0].target
    ctx.open_commit(summary("commit.undone", target=first, seq=seq), undo_of=seq)
    for event in reversed(commit.events):
        verb = _field_verb(ctx.active, event)
        if verb is not None:
            _revert_fields(ctx, event, verb)
        elif event.type.startswith("link."):
            _revert_link(ctx, event)
        elif event.type == NOTE_ADDED:
            _revert_note(ctx, event)
        else:
            _revert_ref(ctx, event)


UNDO_HANDLERS = {UNDO_ACTION: undo}
