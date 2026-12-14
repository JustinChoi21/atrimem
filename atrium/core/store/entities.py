"""Entity rows and id counters (ARCHITECTURE §4.1 · §4.3).

Only `atrium/core/service` calls these, inside the write function's transaction (REQ-005). Table and
column names come from the type registry, so every identifier is checked before it is put into SQL.
Values are stored as given; the caller converts booleans and reads them back by field kind.
"""

import re
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from atrium.core.contracts.records import JsonValue
from atrium.core.store.sensitive import leave_out

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*")

Row = dict[str, Any]


class IdentifierError(ValueError):
    """A table or column name is not a plain lower-case identifier."""


def ident(name: str) -> str:
    """`name` quoted for SQL, after checking it is a plain identifier."""
    if not _IDENTIFIER.fullmatch(name):
        raise IdentifierError(f"not a plain identifier: {name!r}")
    return f'"{name}"'


def _stored(value: JsonValue) -> Any:
    return int(value) if isinstance(value, bool) else value


def next_number(conn: sqlite3.Connection, scope: str) -> int:
    """The next number in `scope` (a type prefix or a parent id). Numbers are never reused."""
    row = conn.execute(
        "INSERT INTO id_counters (scope, last) VALUES (?, 1) "
        "ON CONFLICT (scope) DO UPDATE SET last = last + 1 RETURNING last",
        (scope,),
    ).fetchone()
    return int(row[0])


def peek_number(conn: sqlite3.Connection, scope: str) -> int:
    """The number `next_number` would hand out, without taking it."""
    row = conn.execute("SELECT last FROM id_counters WHERE scope = ?", (scope,)).fetchone()
    return 1 if row is None else int(row[0]) + 1


def insert_entity(conn: sqlite3.Connection, table: str, row: Mapping[str, JsonValue]) -> None:
    columns = ", ".join(ident(name) for name in row)
    marks = ", ".join("?" for _ in row)
    conn.execute(
        f"INSERT INTO {ident(table)} ({columns}) VALUES ({marks})",
        [_stored(value) for value in row.values()],
    )


def update_entity(
    conn: sqlite3.Connection, table: str, entity_id: str, changes: Mapping[str, JsonValue]
) -> None:
    assignments = ", ".join(f"{ident(name)} = ?" for name in changes)
    conn.execute(
        f"UPDATE {ident(table)} SET {assignments} WHERE id = ?",
        [*(_stored(value) for value in changes.values()), entity_id],
    )


def fetch_entity(conn: sqlite3.Connection, table: str, entity_id: str) -> Row | None:
    cursor = conn.execute(f"SELECT * FROM {ident(table)} WHERE id = ?", (entity_id,))
    row = cursor.fetchone()
    if row is None:
        return None
    return {column[0]: value for column, value in zip(cursor.description, row, strict=True)}


def column_values(
    conn: sqlite3.Connection, table: str, column: str, ids: Collection[str]
) -> dict[str, Any]:
    """One column of the rows with these ids (retracted ones included), by id — one query, and
    only that column is read, never a large text such as a page's `body` (#218)."""
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    marks = ", ".join("?" for _ in wanted)
    rows = conn.execute(
        f"SELECT id, {ident(column)} FROM {ident(table)} WHERE id IN ({marks})", wanted
    )
    return {str(row_id): value for row_id, value in rows}


FILTER_CHOICES = 100  # at most this many distinct values for a list filter's choices


def distinct_values(
    conn: sqlite3.Connection,
    table: str,
    column: str,
    hidden: Collection[str] = (),
    limit: int = FILTER_CHOICES,
) -> list[Any]:
    """The distinct non-empty values of one column over live rows (not retracted, not in
    `hidden`), in order, at most `limit` — the choices of a list filter on a text field."""
    where, params = _where({column: {"present": True}}, False, None, hidden)
    rows = conn.execute(
        f"SELECT DISTINCT {ident(column)} FROM {ident(table)} WHERE {where} "
        f"ORDER BY {ident(column)} LIMIT ?",
        [*params, limit],
    )
    return [row[0] for row in rows if row[0] != ""]


def all_rows(conn: sqlite3.Connection, table: str) -> list[Row]:
    """Every row of `table`, retracted ones included, by id — for rebuilding the search index."""
    cursor = conn.execute(f"SELECT * FROM {ident(table)} ORDER BY id")
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def find_ids(conn: sqlite3.Connection, table: str, equals: Mapping[str, JsonValue]) -> list[str]:
    """Ids of rows whose columns equal `equals` (retracted rows included)."""
    where = " AND ".join(f"{ident(name)} = ?" for name in equals) or "1"
    rows = conn.execute(
        f"SELECT id FROM {ident(table)} WHERE {where} ORDER BY id",
        [_stored(value) for value in equals.values()],
    )
    return [str(r[0]) for r in rows]


# Comparison filters a list may use besides equality (atrium/core/service/reads.py checks the
# shape).
COMPARISONS = {"lt": "<", "lte": "<=", "gt": ">", "gte": ">=", "ne": "IS NOT"}


def _condition(name: str, value: Any) -> tuple[list[str], list[Any]]:
    """One filter: a value (=), None (IS NULL), a list (IN) or {op: value} — `present`: bool."""
    column = ident(name)
    if value is None:
        return [f"{column} IS NULL"], []
    if isinstance(value, list):
        if not value:
            return ["0"], []
        return [f"{column} IN ({', '.join('?' for _ in value)})"], [_stored(v) for v in value]
    if isinstance(value, dict):
        conditions: list[str] = []
        params: list[Any] = []
        for op, operand in value.items():
            if op == "present":
                conditions.append(f"{column} IS {'NOT NULL' if operand else 'NULL'}")
            else:
                conditions.append(f"{column} {COMPARISONS[op]} ?")
                params.append(_stored(operand))
        return conditions, params
    return [f"{column} = ?"], [_stored(value)]


def _where(
    equals: Mapping[str, Any],
    include_retracted: bool,
    ids: Sequence[str] | None,
    hidden: Collection[str] = (),
) -> tuple[str, list[Any]]:
    conditions: list[str] = []
    params: list[Any] = []
    for name, value in equals.items():
        found, values = _condition(name, value)
        conditions += found
        params += values
    if not include_retracted:
        conditions.append("retracted = 0")
    if ids is not None:
        conditions.append(f"id IN ({', '.join('?' for _ in ids)})" if ids else "0")
        params += list(ids)
    if hidden:
        condition, values = leave_out("id", hidden)
        conditions.append(condition)
        params += values
    return " AND ".join(conditions) or "1", params


def _position(ids: Sequence[str]) -> tuple[str, list[Any]]:
    """An order term that puts each row at the place of its id in `ids`."""
    cases = " ".join(f"WHEN ? THEN {n}" for n in range(len(ids)))
    return f"CASE id {cases} END", list(ids)


# An entity id's number (`W-12` → 12): ids count up per type, so it orders rows as they were made.
_ID_NUMBER = "CAST(substr(id, instr(id, '-') + 1) AS INTEGER)"


def list_entities(
    conn: sqlite3.Connection,
    table: str,
    equals: Mapping[str, Any],
    include_retracted: bool,
    order_by: Sequence[tuple[str, bool]],
    limit: int,
    offset: int,
    ids: Sequence[str] | None = None,
    ranked: bool = False,
    first: str | None = None,
    hidden: Collection[str] = (),
) -> list[Row]:
    """One page of rows. `order_by` is (column, descending) pairs, empty values last; the id's
    number breaks ties, in the first pair's direction — ids are handed out in order, so a
    descending `created_at` lists two rows made in the same second newest first too (#133).
    `equals` maps a column to a filter (see `_condition`).

    `ids` narrows the rows to those ids (a search result); None means no narrowing. `ranked`
    keeps the rows in the order of `ids` (the search rank, #111) ahead of `order_by`. The row whose
    id is `first` (the object a search query names, #115) comes before every other row. Rows whose
    id is in `hidden` (sensitive items a connection may not read — #122) are not there at all.
    """
    where, params = _where(equals, include_retracted, ids, hidden)
    terms = [f"{ident(c)} {'DESC' if d else 'ASC'} NULLS LAST" for c, d in order_by]
    order_params: list[Any] = []
    if ranked and ids:
        position, order_params = _position(ids)
        terms.insert(0, position)
    if first is not None:
        terms.insert(0, "id = ? DESC")
        order_params.insert(0, first)
    newest_first = bool(order_by) and order_by[0][1]
    order = ", ".join([*terms, f"{_ID_NUMBER} {'DESC' if newest_first else 'ASC'}", "id"])
    cursor = conn.execute(
        f"SELECT * FROM {ident(table)} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
        [*params, *order_params, limit, offset],
    )
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def count_entities(
    conn: sqlite3.Connection,
    table: str,
    equals: Mapping[str, Any],
    include_retracted: bool,
    ids: Sequence[str] | None = None,
    hidden: Collection[str] = (),
) -> int:
    """How many rows `list_entities` pages through with the same conditions."""
    where, params = _where(equals, include_retracted, ids, hidden)
    row = conn.execute(f"SELECT count(*) FROM {ident(table)} WHERE {where}", params).fetchone()
    return int(row[0])
