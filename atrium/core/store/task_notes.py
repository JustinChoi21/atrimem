"""Task progress notes — the `task_notes` rows (ARCHITECTURE §4.3 · REQ-031).

Only `atrium/core/service` calls these, inside the write function's transaction (REQ-005). A note is
added and never edited; retracting it fills `retracted` · `retracted_reason` · `retracted_seq`.
"""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from atrium.core.contracts.records import Via


@dataclass(frozen=True, slots=True)
class Note:
    id: str  # T-42.3
    task_id: str
    n: int
    body: str
    author: str
    via: Via
    client: str | None
    at: str
    created_seq: int
    retracted: bool = False
    retracted_reason: str | None = None
    retracted_seq: int | None = None


_COLUMNS = (
    "id, task_id, n, body, author, via, client, at, created_seq, retracted, retracted_reason, "
    "retracted_seq"
)


def _note(row: Sequence[object]) -> Note:
    return Note(
        id=str(row[0]),
        task_id=str(row[1]),
        n=int(str(row[2])),
        body=str(row[3]),
        author=str(row[4]),
        via=Via(str(row[5])),
        client=None if row[6] is None else str(row[6]),
        at=str(row[7]),
        created_seq=int(str(row[8])),
        retracted=bool(row[9]),
        retracted_reason=None if row[10] is None else str(row[10]),
        retracted_seq=None if row[11] is None else int(str(row[11])),
    )


def insert_note(conn: sqlite3.Connection, note: Note) -> None:
    conn.execute(
        "INSERT INTO task_notes (id, task_id, n, body, author, via, client, at, created_seq) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            note.id,
            note.task_id,
            note.n,
            note.body,
            note.author,
            note.via.value,
            note.client,
            note.at,
            note.created_seq,
        ),
    )


def retract_note(conn: sqlite3.Connection, note_id: str, reason: str, seq: int) -> None:
    conn.execute(
        "UPDATE task_notes SET retracted = 1, retracted_reason = ?, retracted_seq = ? WHERE id = ?",
        (reason, seq, note_id),
    )


def get_note(conn: sqlite3.Connection, note_id: str) -> Note | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM task_notes WHERE id = ?", (note_id,)).fetchone()
    return None if row is None else _note(row)


def notes_of(conn: sqlite3.Connection, task_id: str) -> list[Note]:
    """Every note of a task, oldest first — retracted ones included (they show as retracted)."""
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM task_notes WHERE task_id = ? ORDER BY n", (task_id,)
    )
    return [_note(row) for row in rows]


def live_counts(conn: sqlite3.Connection, task_ids: Sequence[str]) -> dict[str, int]:
    """How many notes that are not retracted each task has (tasks without notes are left out)."""
    if not task_ids:
        return {}
    marks = ", ".join("?" for _ in task_ids)
    rows = conn.execute(
        f"SELECT task_id, count(*) FROM task_notes WHERE retracted = 0 AND task_id IN ({marks}) "
        "GROUP BY task_id",
        list(task_ids),
    )
    return {str(task_id): int(count) for task_id, count in rows}
