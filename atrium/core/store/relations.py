"""Relations (`links`) and external references (`external_refs`) — ADR-013 ② · ARCHITECTURE §4.4.

Removing marks the row with the removing commit's `seq` (`removed_seq`) instead of deleting it —
deleting rows is reserved for the purge and housekeeping modules (ADR-004 ③). Only live rows
(`removed_seq IS NULL`) count. Only `atrium/core/service` writes here.
"""

import json
import sqlite3
from collections.abc import Collection
from dataclasses import dataclass

from atrium.core.contracts.records import ExternalRef, Link
from atrium.core.store.entities import ident
from atrium.core.store.sensitive import leave_out


def live_link(conn: sqlite3.Connection, from_id: str, rel: str, to_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM links WHERE from_id = ? AND rel = ? AND to_id = ? AND removed_seq IS NULL",
        (from_id, rel, to_id),
    ).fetchone()
    return row is not None


def live_targets(conn: sqlite3.Connection, from_id: str, rel: str) -> set[str]:
    """The `to` ends of the object's live `rel` links."""
    rows = conn.execute(
        "SELECT to_id FROM links WHERE from_id = ? AND rel = ? AND removed_seq IS NULL",
        (from_id, rel),
    )
    return {str(to_id) for (to_id,) in rows}


def add_link(conn: sqlite3.Connection, link: Link) -> None:
    """Add a live link, or revive a removed one with the new `created_seq`."""
    conn.execute(
        "INSERT INTO links (from_id, rel, to_id, created_seq) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (from_id, rel, to_id) DO UPDATE "
        "SET created_seq = excluded.created_seq, removed_seq = NULL",
        (link.from_id, link.rel, link.to_id, link.created_seq),
    )


def remove_link(conn: sqlite3.Connection, from_id: str, rel: str, to_id: str, seq: int) -> None:
    conn.execute(
        "UPDATE links SET removed_seq = ? "
        "WHERE from_id = ? AND rel = ? AND to_id = ? AND removed_seq IS NULL",
        (seq, from_id, rel, to_id),
    )


def links_of(conn: sqlite3.Connection, object_id: str, hidden: Collection[str] = ()) -> list[Link]:
    """Live links where the object is either end, oldest first — ties (one commit can add hundreds)
    in relation and id order, so a cut list is always the same. A link with an end in `hidden`
    (sensitive items a connection may not read — #122) is left out."""
    from_kept, from_ids = leave_out("from_id", hidden)
    to_kept, to_ids = leave_out("to_id", hidden)
    rows = conn.execute(
        "SELECT from_id, rel, to_id, created_seq FROM links "
        f"WHERE (from_id = ? OR to_id = ?) AND removed_seq IS NULL AND {from_kept} AND {to_kept} "
        "ORDER BY created_seq, rel, from_id, to_id",
        (object_id, object_id, *from_ids, *to_ids),
    )
    return [Link(f, r, t, int(s)) for f, r, t, s in rows]


def outgoing(
    conn: sqlite3.Connection, from_ids: Collection[str], rel: str, hidden: Collection[str] = ()
) -> dict[str, list[str]]:
    """The `to` ends of each object's live `rel` links, in `links_of` order — for many objects in
    one query (#218). A link with an end in `hidden` is left out, as `links_of` leaves it out."""
    wanted = sorted(set(from_ids))
    if not wanted:
        return {}
    from_kept, from_hidden = leave_out("from_id", hidden)
    to_kept, to_hidden = leave_out("to_id", hidden)
    marks = ", ".join("?" for _ in wanted)
    rows = conn.execute(
        "SELECT from_id, to_id FROM links "
        f"WHERE from_id IN ({marks}) AND rel = ? AND removed_seq IS NULL "
        f"AND {from_kept} AND {to_kept} ORDER BY created_seq, rel, from_id, to_id",
        (*wanted, rel, *from_hidden, *to_hidden),
    )
    found: dict[str, list[str]] = {}
    for from_id, to_id in rows:
        found.setdefault(str(from_id), []).append(str(to_id))
    return found


@dataclass(frozen=True, slots=True)
class LinkedRow:
    """The far end of a live link, as one type's table holds it."""

    title: str | None
    retracted: bool


def linked_rows(
    conn: sqlite3.Connection, table: str, title_column: str, object_id: str
) -> dict[str, LinkedRow]:
    """Rows of `table` at the far end of the object's live links, either direction — one query
    per type instead of one per link."""
    rows = conn.execute(
        f"SELECT id, {ident(title_column)}, retracted FROM {ident(table)} WHERE id IN ("
        "SELECT to_id FROM links WHERE from_id = ? AND removed_seq IS NULL "
        "UNION SELECT from_id FROM links WHERE to_id = ? AND removed_seq IS NULL)",
        (object_id, object_id),
    )
    return {str(i): LinkedRow(None if t is None else str(t), bool(r)) for i, t, r in rows}


@dataclass(frozen=True, slots=True)
class StoredRef:
    """A live external reference and its storage key (`external_refs.id`)."""

    id: int
    ref: ExternalRef


_REF_COLUMNS = "id, object_id, created_seq, system_id, ext_id, url, label"


def _stored_ref(row: tuple[object, ...]) -> StoredRef:
    ref_id, object_id, seq, system_id, ext_id, url, label = row
    return StoredRef(
        int(str(ref_id)),
        ExternalRef(
            object_id=str(object_id),
            created_seq=int(str(seq)),
            system_id=None if system_id is None else str(system_id),
            ext_id=None if ext_id is None else str(ext_id),
            url=None if url is None else str(url),
            label=None if label is None else str(label),
        ),
    )


def find_external_ref(conn: sqlite3.Connection, ref: ExternalRef) -> StoredRef | None:
    """The live reference with the same identity (object · system · ext_id · url), if any."""
    row = conn.execute(
        f"SELECT {_REF_COLUMNS} FROM external_refs WHERE object_id = ? "
        "AND coalesce(system_id, '') = ? AND coalesce(ext_id, '') = ? AND coalesce(url, '') = ? "
        "AND removed_seq IS NULL",
        (ref.object_id, ref.system_id or "", ref.ext_id or "", ref.url or ""),
    ).fetchone()
    return None if row is None else _stored_ref(row)


def get_external_ref(conn: sqlite3.Connection, ref_id: int) -> StoredRef | None:
    row = conn.execute(
        f"SELECT {_REF_COLUMNS} FROM external_refs WHERE id = ? AND removed_seq IS NULL",
        (ref_id,),
    ).fetchone()
    return None if row is None else _stored_ref(row)


def add_external_ref(conn: sqlite3.Connection, ref: ExternalRef) -> int:
    cursor = conn.execute(
        "INSERT INTO external_refs (object_id, system_id, ext_id, url, label, created_seq) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (ref.object_id, ref.system_id, ref.ext_id, ref.url, ref.label, ref.created_seq),
    )
    if cursor.lastrowid is None:
        raise RuntimeError("external reference insert returned no id")
    return cursor.lastrowid


def remove_external_ref(conn: sqlite3.Connection, ref_id: int, seq: int) -> None:
    conn.execute(
        "UPDATE external_refs SET removed_seq = ? WHERE id = ? AND removed_seq IS NULL",
        (seq, ref_id),
    )


def external_refs_of(conn: sqlite3.Connection, object_id: str) -> list[StoredRef]:
    rows = conn.execute(
        f"SELECT {_REF_COLUMNS} FROM external_refs WHERE object_id = ? AND removed_seq IS NULL "
        "ORDER BY id",
        (object_id,),
    )
    return [_stored_ref(row) for row in rows]


def objects_with_ref(conn: sqlite3.Connection, system_id: str | None, ext_id: str) -> list[str]:
    """The objects that carry the live reference `ext_id` in `system_id` (None: no System) — the
    reverse lookup (index `external_refs_ext`, migration 0011), oldest reference first."""
    rows = conn.execute(
        "SELECT object_id FROM external_refs WHERE system_id IS ? AND ext_id = ? "
        "AND removed_seq IS NULL ORDER BY id",
        (system_id, ext_id),
    )
    return [str(object_id) for (object_id,) in rows]


def live_external_refs(conn: sqlite3.Connection, hidden: Collection[str] = ()) -> list[StoredRef]:
    """Every live reference, oldest first — those on an object in `hidden` (sensitive items a
    connection may not read — ADR-021 ⑧) left out in the query (#221)."""
    kept, hidden_ids = leave_out("object_id", hidden)
    rows = conn.execute(
        f"SELECT {_REF_COLUMNS} FROM external_refs WHERE removed_seq IS NULL AND {kept} "
        "ORDER BY id",
        hidden_ids,
    )
    return [_stored_ref(row) for row in rows]


def live_titles(
    conn: sqlite3.Connection, table: str, title_column: str, ids: Collection[str]
) -> dict[str, str | None]:
    """The title of each row of `table` with one of `ids` that is not retracted — one query."""
    wanted = json.dumps(sorted(set(ids)))
    rows = conn.execute(
        f"SELECT id, {ident(title_column)} FROM {ident(table)} "
        "WHERE id IN (SELECT value FROM json_each(?)) AND retracted = 0",
        (wanted,),
    )
    return {str(i): None if t is None else str(t) for i, t in rows}
