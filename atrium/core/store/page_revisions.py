"""Page revisions — the `page_revisions` rows (ARCHITECTURE §4.3 · REQ-106).

Only `atrium/core/service` calls these, inside the write function's transaction (REQ-005). A
revision is added and never edited: the page's `body` column is the latest one, these rows are every
one.
"""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from atrium.core.contracts.records import Via


@dataclass(frozen=True, slots=True)
class Revision:
    id: str  # W-5.r4
    page_id: str
    n: int
    title: str
    body: str
    author: str
    via: Via
    client: str | None
    at: str
    created_seq: int


_META = "id, page_id, n, title, author, via, client, at, created_seq"


def _revision(row: Sequence[object], body: str = "") -> Revision:
    return Revision(
        id=str(row[0]),
        page_id=str(row[1]),
        n=int(str(row[2])),
        title=str(row[3]),
        body=body,
        author=str(row[4]),
        via=Via(str(row[5])),
        client=None if row[6] is None else str(row[6]),
        at=str(row[7]),
        created_seq=int(str(row[8])),
    )


def insert_revision(conn: sqlite3.Connection, revision: Revision) -> None:
    conn.execute(
        "INSERT INTO page_revisions (id, page_id, n, title, body, author, via, client, at, "
        "created_seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            revision.id,
            revision.page_id,
            revision.n,
            revision.title,
            revision.body,
            revision.author,
            revision.via.value,
            revision.client,
            revision.at,
            revision.created_seq,
        ),
    )


def get_revision(conn: sqlite3.Connection, page_id: str, n: int) -> Revision | None:
    """One revision with its body."""
    row = conn.execute(
        f"SELECT {_META}, body FROM page_revisions WHERE page_id = ? AND n = ?", (page_id, n)
    ).fetchone()
    return None if row is None else _revision(row, str(row[9]))


def revisions_of(conn: sqlite3.Connection, page_id: str) -> list[Revision]:
    """Every revision of a page, newest first — without bodies (the history list)."""
    rows = conn.execute(
        f"SELECT {_META} FROM page_revisions WHERE page_id = ? ORDER BY n DESC", (page_id,)
    )
    return [_revision(row) for row in rows]


def latest_revision(conn: sqlite3.Connection, page_id: str) -> Revision | None:
    """The newest revision of a page, without its body (the page's `body` column holds it)."""
    row = conn.execute(
        f"SELECT {_META} FROM page_revisions WHERE page_id = ? ORDER BY n DESC LIMIT 1",
        (page_id,),
    ).fetchone()
    return None if row is None else _revision(row)


def revision_count(conn: sqlite3.Connection, page_id: str) -> int:
    row = conn.execute("SELECT count(*) FROM page_revisions WHERE page_id = ?", (page_id,))
    return int(row.fetchone()[0])
