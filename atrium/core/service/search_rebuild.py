"""Refilling an empty search index from the stored rows (#108).

Migration 0013 makes the `search` table again (FTS5 cannot add a column), empty. The index is
derived data — never in the change log — so it is rebuilt, not migrated: every object of every
defined type gets the row its last write would have written (`records.index_row`, the one place
rows are built; a retracted object's row is blank), with the object's own `updated_at`. `atrium
serve` and `atrium init` call this after migrating; it does nothing while the index holds any row,
so it runs once, and again on the next start if that run was interrupted (one transaction).
"""

import sqlite3

from atrium.core.registry.registry import Registry
from atrium.core.service.records import blank_index_row, fields_of, index_row
from atrium.core.store import entities, search_index
from atrium.core.store.search_index import IndexRow


def _rows(conn: sqlite3.Connection, registry: Registry) -> list[IndexRow]:
    rows: list[IndexRow] = []
    for typedef in registry.types:
        for row in entities.all_rows(conn, typedef.table):
            entity_id, updated_at = str(row["id"]), str(row["updated_at"])
            if row["retracted"]:
                rows.append(blank_index_row(typedef, entity_id, updated_at))
            else:
                rows.append(index_row(typedef, entity_id, updated_at, fields_of(typedef, row)))
    return rows


def rebuild_if_empty(conn: sqlite3.Connection, registry: Registry) -> int | None:
    """Fill the index when it holds no row; how many rows were written (None: it was not empty).

    `registry` is every defined type, switched on or not — a type switched off keeps its rows
    findable once it is switched on again, as before the rebuild.
    """
    if not search_index.is_empty(conn):
        return None  # the usual start: no write lock taken
    conn.execute("BEGIN IMMEDIATE")
    try:
        written = (
            search_index.insert(conn, _rows(conn, registry))
            if search_index.is_empty(conn)  # again, now that no one else can write
            else None
        )
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return written
