"""Registry ↔ database schema agreement (REQ-016 · ADR-013 ①).

Tables are made by numbered migrations, not generated from the registry. This check reads a migrated
database and lists every way a type's table differs from its definition: missing or extra columns,
column type affinity, NULL-ability, text defaults, and the `CHECK (<col> IN (...))` value lists of
enum and bool fields. An empty list means they agree.
"""

import re
import sqlite3
from dataclasses import dataclass

from atrium.core.registry.model import COMMON_COLUMNS, FieldDef, FieldKind, TypeDef
from atrium.core.registry.registry import Registry

_INTEGER_KINDS = frozenset({FieldKind.INT, FieldKind.BOOL})
_INTEGER_COMMON = frozenset({"ver", "retracted"})
_NULLABLE_COMMON = frozenset({"retracted_reason"})
_BOOL_VALUES = frozenset({"0", "1"})


@dataclass(frozen=True, slots=True)
class _Column:
    type: str
    notnull: bool
    default: str | None
    pk: bool


def _columns(conn: sqlite3.Connection, table: str) -> dict[str, _Column]:
    rows = conn.execute(
        'SELECT name, type, "notnull", dflt_value, pk FROM pragma_table_info(?)', (table,)
    )
    return {
        name: _Column(str(kind).upper(), bool(notnull), dflt, bool(pk))
        for name, kind, notnull, dflt, pk in rows
    }


def _table_sql(conn: sqlite3.Connection, table: str) -> str | None:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    return None if row is None else str(row[0])


def _check_values(sql: str, column: str) -> list[frozenset[str]]:
    """Every `CHECK (<column> IN (...))` in the table SQL, as sets of unquoted values."""
    pattern = re.compile(
        rf"CHECK\s*\(\s*{re.escape(column)}\s+IN\s*\(([^)]*)\)\s*\)", re.IGNORECASE
    )
    found = []
    for match in pattern.finditer(sql):
        items = (item.strip().strip("'") for item in match.group(1).split(","))
        found.append(frozenset(items))
    return found


def _common_problems(table: str, columns: dict[str, _Column]) -> list[str]:
    problems: list[str] = []
    for name in COMMON_COLUMNS:
        column = columns.get(name)
        if column is None:
            continue
        expected_type = "INTEGER" if name in _INTEGER_COMMON else "TEXT"
        if column.type != expected_type:
            problems.append(f"{table}.{name}: column type {column.type}, expected {expected_type}")
        if column.notnull == (name in _NULLABLE_COMMON):
            want = "NULL" if name in _NULLABLE_COMMON else "NOT NULL"
            problems.append(f"{table}.{name}: must be {want}")
    if "id" in columns and not columns["id"].pk:
        problems.append(f"{table}.id: must be the primary key")
    return problems


def _field_problems(table: str, spec: FieldDef, column: _Column, sql: str) -> list[str]:
    where = f"{table}.{spec.name}"
    problems: list[str] = []
    expected_type = "INTEGER" if spec.kind in _INTEGER_KINDS else "TEXT"
    if column.type != expected_type:
        problems.append(
            f"{where}: column type {column.type}, expected {expected_type} ({spec.kind})"
        )
    if column.notnull == spec.nullable:
        want = "NULL" if spec.nullable else "NOT NULL"
        problems.append(f"{where}: registry says {want}, the table disagrees")
    expected_default = _expected_default(spec)
    if column.default != expected_default:
        problems.append(f"{where}: default {column.default}, registry says {expected_default}")
    problems += _value_list_problems(where, spec, sql)
    return problems


def _expected_default(spec: FieldDef) -> str | None:
    """The column's `DEFAULT` as SQLite reports it: `0` for a bool, a quoted text otherwise."""
    if spec.default is None:
        return None
    if isinstance(spec.default, bool):
        return str(int(spec.default))
    return "'" + str(spec.default).replace("'", "''") + "'"


def _value_list_problems(where: str, spec: FieldDef, sql: str) -> list[str]:
    checks = _check_values(sql, spec.name)
    if spec.kind is FieldKind.ENUM:
        expected = frozenset(spec.values)
    elif spec.kind is FieldKind.BOOL:
        expected = _BOOL_VALUES
    else:
        return [f"{where}: has a CHECK IN value list but is {spec.kind}"] if checks else []
    if len(checks) != 1:
        return [f"{where}: needs exactly one CHECK ({spec.name} IN (...)), found {len(checks)}"]
    if checks[0] != expected:
        return [f"{where}: CHECK values {sorted(checks[0])}, registry says {sorted(expected)}"]
    return []


def type_mismatches(conn: sqlite3.Connection, typedef: TypeDef) -> list[str]:
    sql = _table_sql(conn, typedef.table)
    if sql is None:
        return [f"{typedef.table}: table missing for type {typedef.name}"]
    columns = _columns(conn, typedef.table)
    expected = set(COMMON_COLUMNS) | set(typedef.field_names())
    problems = [f"{typedef.table}.{n}: column missing" for n in sorted(expected - set(columns))]
    problems += [
        f"{typedef.table}.{n}: column not in the registry" for n in sorted(set(columns) - expected)
    ]
    problems += _common_problems(typedef.table, columns)
    for spec in typedef.fields:
        if spec.name in columns:
            problems += _field_problems(typedef.table, spec, columns[spec.name], sql)
    return problems


def schema_mismatches(conn: sqlite3.Connection, registry: Registry) -> list[str]:
    """Every difference between the registry and a migrated database (empty = they agree)."""
    return [problem for typedef in registry.types for problem in type_mismatches(conn, typedef)]
