"""Task actions — `task.set_status` · `task.assign` · `task.add_note` · `task.retract_note`.

Status and assignee changes take one task (`target`) or a list (`tasks` — the console's bulk
Set status / Assign / Claim): either way they are one command and one commit, with one event per
task that changes, so one Undo reverses all of them (SCREENS §5 · REQ-032). Tasks already in the
asked state are skipped; when none changes the command is refused as `no_change`.

Progress notes are child records (`T-42.3`) that are only added (REQ-031). Their events target the
task without bumping its `ver` — a note does not make the task's open edit form stale.
"""

from collections.abc import Mapping, Sequence

from atrium.core.contracts.ids import InvalidIdError, parse_id
from atrium.core.contracts.records import JsonValue
from atrium.core.domain import task as task_rules
from atrium.core.registry.model import Grade, Role, TypeDef
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import WriteContext, summary
from atrium.core.service.entity_writes import REASON_MAX_LENGTH
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.service.records import fields_of, index_row
from atrium.core.service.search import normalize
from atrium.core.store import entities, search_index, task_notes
from atrium.core.store.entities import Row
from atrium.core.store.task_notes import Note

TASK = "task"
MAX_BULK = 100  # tasks one bulk command may change — two list pages
NOTE_MAX_LENGTH = 5000


def _task_type(ctx: WriteContext) -> TypeDef:
    return ctx.active.get(TASK)


def _task_ids(ctx: WriteContext) -> list[str]:
    """The command's tasks: `target`, or the `tasks` list (duplicates dropped, order kept)."""
    listed = ctx.command.args.get("tasks")
    if listed is None:
        if ctx.command.target is None:
            raise Rejected(RejectCode.INVALID, (FieldError("target", "required"),))
        return [ctx.command.target]
    if not isinstance(listed, list) or not listed or len(listed) > MAX_BULK:
        raise Rejected(RejectCode.INVALID, (FieldError("tasks", "not_in_values"),))
    if not all(isinstance(item, str) for item in listed):
        raise Rejected(RejectCode.INVALID, (FieldError("tasks", "not_ref"),))
    return list(dict.fromkeys(str(item) for item in listed))


def _live_task(ctx: WriteContext, task_id: str) -> Row:
    typedef, row = ctx.resolve(task_id, "target")
    if typedef.name != TASK:
        raise Rejected(RejectCode.INVALID, (FieldError("target", "not_ref"),))
    if row["retracted"]:
        raise Rejected(RejectCode.RETRACTED, params={"id": task_id})
    return row


def _live_tasks(ctx: WriteContext) -> list[Row]:
    rows = [_live_task(ctx, task_id) for task_id in _task_ids(ctx)]
    if len(rows) == 1:
        ctx.check_version(int(rows[0]["ver"]))
    return rows


def _set_field(ctx: WriteContext, row: Row, name: str, value: JsonValue, event: str) -> None:
    """Write one field of one task, keep its search row and record `task.<event>`."""
    typedef = _task_type(ctx)
    task_id, ver = str(row["id"]), int(row["ver"]) + 1
    entities.update_entity(
        ctx.conn, typedef.table, task_id, {name: value, "ver": ver, "updated_at": ctx.now}
    )
    merged = {**fields_of(typedef, row), name: value}
    search_index.put(ctx.conn, index_row(typedef, task_id, ctx.now, merged))
    ctx.event(f"{TASK}.{event}", task_id, ver, {name: row[name]}, {name: value})


def _summary_args(rows: Sequence[Row], **args: JsonValue) -> dict[str, JsonValue]:
    """One task: its id and title · several: how many (the first one is the target)."""
    first = rows[0]
    found: dict[str, JsonValue] = {"target": str(first["id"]), **args}
    if len(rows) == 1:
        found["title"] = str(first["title"])
    else:
        found["count"] = len(rows)
    return found


def set_status(ctx: WriteContext) -> None:
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    status = ctx.command.args.get("status")
    if not isinstance(status, str) or status not in task_rules.STATUSES:
        values: list[JsonValue] = list(task_rules.STATUSES)
        raise Rejected(
            RejectCode.INVALID, (FieldError("status", "not_in_values", {"values": values}),)
        )
    rows = [row for row in _live_tasks(ctx) if row["status"] != status]
    if not rows:
        raise Rejected(RejectCode.NO_CHANGE)
    key = "task.status_changed" if len(rows) == 1 else "task.bulk_status"
    before = str(rows[0]["status"]) if len(rows) == 1 else None
    args = _summary_args(rows, enum="status", before=before, after=status)
    ctx.open_commit(summary(key, **args))
    for row in rows:
        _set_field(ctx, row, "status", status, "status_changed")


def assign(ctx: WriteContext) -> None:
    """`assignee` = a member's id, or null to unassign. Claim is `assignee` = the actor."""
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    assignee = ctx.command.args.get("assignee")
    if assignee is not None and not isinstance(assignee, str):
        raise Rejected(RejectCode.INVALID, (FieldError("assignee", "not_ref"),))
    errors = task_rules.assignee_errors(assignee, ctx)
    if errors:
        raise Rejected(RejectCode.INVALID, tuple(errors))
    rows = [row for row in _live_tasks(ctx) if row["assignee"] != assignee]
    if not rows:
        raise Rejected(RejectCode.NO_CHANGE)
    verb = "assigned" if assignee is not None else "unassigned"
    key = f"task.{verb}" if len(rows) == 1 else f"task.bulk_{verb}"
    ctx.open_commit(summary(key, **_summary_args(rows, to=assignee)))
    for row in rows:
        _set_field(ctx, row, "assignee", assignee, "assigned")


def _note_body(ctx: WriteContext) -> str:
    raw = ctx.command.args.get("body")
    if not isinstance(raw, str) or not raw.strip():
        code = "required" if raw is None or isinstance(raw, str) else "not_text"
        raise Rejected(RejectCode.INVALID, (FieldError("body", code),))
    body = normalize(raw).strip()
    if len(body) > NOTE_MAX_LENGTH:
        params: dict[str, JsonValue] = {"max": NOTE_MAX_LENGTH}
        raise Rejected(RejectCode.INVALID, (FieldError("body", "too_long", params),))
    return body


def note_json(note: Note) -> dict[str, JsonValue]:
    return {
        "note": note.id,
        "body": note.body,
        "author": note.author,
        "via": note.via.value,
        "client": note.client,
        "at": note.at,
    }


def add_note(ctx: WriteContext) -> None:
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    row = _live_task(ctx, ctx.command.target or "")
    body = _note_body(ctx)
    ctx.check_boundary({"body": body})
    task_id = str(row["id"])
    n = entities.next_number(ctx.conn, task_id)
    command = ctx.command
    seq = ctx.open_commit(
        summary("task.note_added", target=task_id, title=str(row["title"]), note=f"{task_id}.{n}")
    )
    note = Note(
        f"{task_id}.{n}", task_id, n, body, command.actor, command.via, command.client, ctx.now, seq
    )
    task_notes.insert_note(ctx.conn, note)
    ctx.event("task.note_added", task_id, int(row["ver"]), None, note_json(note))


def _note_arg(ctx: WriteContext) -> Note:
    raw = ctx.command.args.get("note")
    try:
        parsed = parse_id(raw) if isinstance(raw, str) else None
    except InvalidIdError:
        parsed = None
    note = None if parsed is None else task_notes.get_note(ctx.conn, str(parsed))
    if note is None:
        raise Rejected(RejectCode.NOT_FOUND, params={"id": raw if isinstance(raw, str) else None})
    return note


def _reason(args: Mapping[str, JsonValue]) -> str:
    raw = args.get("reason")
    text = normalize(raw).strip() if isinstance(raw, str) else ""
    if not text:
        raise Rejected(RejectCode.INVALID, (FieldError("reason", "required"),))
    if len(text) > REASON_MAX_LENGTH or "\n" in text:
        code = "too_long" if len(text) > REASON_MAX_LENGTH else "one_line"
        params: dict[str, JsonValue] = {"max": REASON_MAX_LENGTH} if code == "too_long" else {}
        raise Rejected(RejectCode.INVALID, (FieldError("reason", code, params),))
    return text


def mark_note_retracted(ctx: WriteContext, note: Note, reason: str, ver: int) -> None:
    """Retract a note in the open commit (also what undoing `task.note_added` does)."""
    seq = ctx.seq if ctx.seq is not None else 0
    task_notes.retract_note(ctx.conn, note.id, reason, seq)
    before: dict[str, JsonValue] = {"note": note.id, "retracted": False}
    after: dict[str, JsonValue] = {"note": note.id, "retracted": True, "reason": reason}
    ctx.event("task.note_retracted", note.task_id, ver, before, after)


def retract_note(ctx: WriteContext) -> None:
    """Human: the note's author retracts it, or an admin does (SCR-011)."""
    note = _note_arg(ctx)
    if note.task_id != ctx.command.target:
        raise Rejected(RejectCode.NOT_FOUND, params={"id": note.id})
    role = Role.MEMBER if note.author == ctx.command.actor else Role.ADMIN
    ctx.authorize(Grade.HUMAN, role)
    reason = _reason(ctx.command.args)
    if note.retracted:
        raise Rejected(RejectCode.RETRACTED, params={"id": note.id})
    ctx.check_boundary({"reason": reason})
    row = _live_task(ctx, note.task_id)
    ctx.open_commit(
        summary(
            "task.note_retracted",
            target=note.task_id,
            title=str(row["title"]),
            note=note.id,
            reason=reason,
        )
    )
    mark_note_retracted(ctx, note, reason, int(row["ver"]))


TASK_HANDLERS = {
    "task.set_status": set_status,
    "task.assign": assign,
    "task.add_note": add_note,
    "task.retract_note": retract_note,
}
