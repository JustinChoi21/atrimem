"""Connection settings and the migration runner (ADR-002 ④ · REQ-013)."""

import shutil
import sqlite3
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path

import pytest

from atrium.core.contracts import Commit, CommitEvent, ExternalRef, Link
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.store import changelog
from atrium.core.store.connection import BUSY_TIMEOUT_MS, open_db
from atrium.core.store.migrate import (
    MIGRATIONS_DIR,
    MigrationError,
    SchemaTooNewError,
    code_version,
    discover,
    migrate,
    schema_version,
)
from atrium.core.store.snapshot import snapshot

pytestmark = pytest.mark.integration

FIRST_SCHEMA_TABLES = {
    "persons",
    "commits",
    "commit_events",
    "id_counters",
    "links",
    "external_refs",
    "search",
    "user_prefs",
}


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_db(tmp_path / "atrium.sqlite")
    yield connection
    connection.close()


LATEST = code_version()
SNAPSHOT_AT = datetime(2026, 11, 27, 9, 30, tzinfo=UTC)
NEXT_NAME = f"{LATEST + 1:04d}_more.sql"


def _migrations_with_next(tmp_path: Path, next_sql: str) -> Path:
    """The real migrations plus one more after the last."""
    directory = tmp_path / "migrations"
    directory.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        shutil.copy(path, directory)
    (directory / NEXT_NAME).write_text(next_sql, encoding="utf-8")
    return directory


def _tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row[0] for row in rows}


def test_connection_uses_wal_foreign_keys_and_busy_timeout(conn: sqlite3.Connection) -> None:
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == BUSY_TIMEOUT_MS


def test_fresh_database_gets_the_first_schema_without_a_snapshot(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    result = migrate(conn, tmp_path / "backups")
    assert (result.from_version, result.to_version, result.snapshot) == (0, LATEST, None)
    assert schema_version(conn) == code_version() == LATEST
    assert _tables(conn) >= FIRST_SCHEMA_TABLES
    assert not (tmp_path / "backups").exists()


def test_migrating_twice_is_a_no_op(conn: sqlite3.Connection, tmp_path: Path) -> None:
    migrate(conn, tmp_path / "backups")
    result = migrate(conn, tmp_path / "backups")
    assert (result.from_version, result.to_version, result.snapshot) == (LATEST, LATEST, None)


def test_existing_schema_is_snapshotted_before_a_new_migration(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    backups = tmp_path / "backups"
    migrate(conn, backups)
    conn.execute("INSERT INTO id_counters (scope, last) VALUES ('T', 41)")
    directory = _migrations_with_next(tmp_path, "CREATE TABLE extra (x INTEGER);")
    result = migrate(conn, backups, directory, now=SNAPSHOT_AT)
    assert result.snapshot == backups / f"pre-migration-{LATEST}-20261127T093000000000Z.sqlite"
    assert schema_version(conn) == LATEST + 1
    saved = sqlite3.connect(result.snapshot)
    try:
        assert saved.execute("PRAGMA user_version").fetchone()[0] == LATEST
        assert saved.execute("SELECT last FROM id_counters WHERE scope = 'T'").fetchone()[0] == 41
        assert "extra" not in _tables(saved)
    finally:
        saved.close()


def test_failed_migration_leaves_the_previous_version_intact(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    migrate(conn, tmp_path / "backups")
    directory = _migrations_with_next(
        tmp_path, "CREATE TABLE half_done (x INTEGER);\nTHIS IS NOT SQL;"
    )
    with pytest.raises(MigrationError, match=NEXT_NAME.replace(".", r"\.")):
        migrate(conn, tmp_path / "backups", directory)
    assert schema_version(conn) == LATEST
    assert "half_done" not in _tables(conn)
    assert not conn.in_transaction


def test_database_newer_than_the_code_is_refused(conn: sqlite3.Connection, tmp_path: Path) -> None:
    migrate(conn, tmp_path / "backups")
    conn.execute("PRAGMA user_version = 99")
    with pytest.raises(SchemaTooNewError, match="99 is newer"):
        migrate(conn, tmp_path / "backups")
    assert schema_version(conn) == 99


def test_gaps_in_migration_numbers_are_refused(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("", encoding="utf-8")
    (tmp_path / "0003_c.sql").write_text("", encoding="utf-8")
    with pytest.raises(MigrationError, match="expected 0002"):
        discover(tmp_path)


def test_badly_named_migration_is_refused(tmp_path: Path) -> None:
    (tmp_path / "1_first.sql").write_text("", encoding="utf-8")
    with pytest.raises(MigrationError, match="NNNN_"):
        discover(tmp_path)


def test_search_table_finds_korean_substrings_with_trigram(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    migrate(conn, tmp_path / "backups")
    body = unicodedata.normalize("NFC", "신규고객사 회의록을 정리했다")
    conn.execute(
        "INSERT INTO search (type, id, updated_at, title, body) VALUES (?, ?, ?, ?, ?)",
        ("page", "W-1", "2026-01-01T00:00:00Z", "Weekly notes", body),
    )
    for term in ("고객사", "회의록", "WEEKLY"):
        hits = conn.execute("SELECT id FROM search WHERE search MATCH ?", (f'"{term}"',))
        assert [row[0] for row in hits] == ["W-1"], term


def test_member_email_is_unique_and_lower_case(conn: sqlite3.Connection, tmp_path: Path) -> None:
    migrate(conn, tmp_path / "backups")
    insert = (
        "INSERT INTO persons (id, ver, created_at, created_by, created_via, updated_at, name, kind,"
        " email, role, active) VALUES (?, 1, 't', 'P-1', 'cli', 't', 'Sam Sample', 'member', ?,"
        " 'admin', 1)"
    )
    conn.execute(insert, ("P-1", "sam@example.com"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, ("P-2", "sam@example.com"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, ("P-3", "Upper@example.com"))


@pytest.mark.parametrize(
    ("table", "record", "extra_columns"),
    [
        ("commits", Commit, {"events", "undone_by"}),  # derived, not stored
        ("commit_events", CommitEvent, set()),
        ("links", Link, set()),
        ("external_refs", ExternalRef, set()),
    ],
)
def test_contract_records_match_their_tables(
    conn: sqlite3.Connection, tmp_path: Path, table: str, record: type, extra_columns: set[str]
) -> None:
    migrate(conn, tmp_path / "backups")
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    columns.discard("id")  # external_refs' surrogate key is storage-only
    columns.discard("removed_seq")  # removal marker — only live rows become records
    columns.discard("sets_kind")  # Review's flag the database fills (0018) — storage-only
    assert {f.name for f in fields(record)} - extra_columns == columns


PAGE_KIND_SUMMARY = 9  # 0009_page_kind_summary.sql


def test_page_kind_and_summary_are_added_and_existing_pages_stay_unclassified(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    before = tmp_path / "before-0009"
    before.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if int(path.name[:4]) < PAGE_KIND_SUMMARY:
            shutil.copy(path, before)
    migrate(conn, tmp_path / "backups", before)
    conn.execute(
        "INSERT INTO pages (id, ver, created_at, created_by, created_via, updated_at, title, body)"
        " VALUES ('W-1', 3, '2026-11-20T09:00:00Z', 'P-1', 'web', '2026-11-21T09:00:00Z',"
        " '합성 위키 페이지', '합성 본문')"
    )
    migrate(conn, tmp_path / "backups")
    row = conn.execute(
        "SELECT ver, updated_at, title, body, kind, summary FROM pages WHERE id = 'W-1'"
    ).fetchone()
    assert tuple(row) == (3, "2026-11-21T09:00:00Z", "합성 위키 페이지", "합성 본문", None, None)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE pages SET kind = 'memo' WHERE id = 'W-1'")


EXTERNAL_REF_LOOKUP = 11  # 0011_external_ref_lookup.sql (#82)


def test_the_external_reference_lookup_index_leaves_every_reference_as_it_was(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    before = tmp_path / "before-0011"
    before.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if int(path.name[:4]) < EXTERNAL_REF_LOOKUP:
            shutil.copy(path, before)
    migrate(conn, tmp_path / "backups", before)
    conn.execute(
        "INSERT INTO commits (seq, ts, cmd, action, actor, via, summary) VALUES "
        "(1, '2026-11-20T09:00:00Z', 'c-1', 'external_ref.add', 'P-1', 'web', '{}')"
    )
    refs = [
        ("W-1", None, "import:sample-wiki/Home.md", None, None, 1, None),
        ("W-1", None, "import:sample-wiki/Old.md", None, None, 1, 1),
        ("O-2", "S-1", "X-1", "https://example.com/x/1", "Example", 1, None),
    ]
    conn.executemany(
        "INSERT INTO external_refs (object_id, system_id, ext_id, url, label, created_seq, "
        "removed_seq) VALUES (?, ?, ?, ?, ?, ?, ?)",
        refs,
    )
    migrate(conn, tmp_path / "backups")
    stored = conn.execute(
        "SELECT object_id, system_id, ext_id, url, label, created_seq, removed_seq "
        "FROM external_refs ORDER BY id"
    ).fetchall()
    assert [tuple(row) for row in stored] == refs
    indexes = {row[1] for row in conn.execute("PRAGMA index_list(external_refs)")}
    assert "external_refs_ext" in indexes
    plan = " ".join(
        str(row[-1])
        for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT object_id FROM external_refs "
            "WHERE system_id IS NULL AND ext_id = 'x' AND removed_seq IS NULL"
        )
    )
    assert "external_refs_ext" in plan


MCP_RESPONSE_SIZES = 12  # 0012_mcp_response_sizes.sql (#98)


def test_the_response_size_table_is_added_on_a_restored_copy_and_nothing_else_moves(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """The rehearsal: a copy of a database at 0011 migrates; the live one stays as it was."""
    before = tmp_path / "before-0012"
    before.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if int(path.name[:4]) < MCP_RESPONSE_SIZES:
            shutil.copy(path, before)
    migrate(conn, tmp_path / "backups", before)
    conn.execute(
        "INSERT INTO commits (seq, ts, cmd, action, actor, via, summary) VALUES "
        "(1, '2026-11-20T09:00:00Z', 'c-1', 'page.create', 'P-1', 'web', '{}')"
    )
    copy_path = snapshot(conn, tmp_path / "restored" / "atrium.sqlite")
    copy = open_db(copy_path)
    try:
        result = migrate(copy, tmp_path / "restored-backups")
        assert (result.from_version, result.to_version) == (MCP_RESPONSE_SIZES - 1, LATEST)
        assert "mcp_response_sizes" in _tables(copy)
        assert copy.execute("SELECT count(*) FROM mcp_response_sizes").fetchone()[0] == 0
        assert copy.execute("SELECT cmd FROM commits").fetchall() == [("c-1",)]
        indexes = {row[1] for row in copy.execute("PRAGMA index_list(mcp_response_sizes)")}
        assert "mcp_response_sizes_at" in indexes
    finally:
        copy.close()
    assert schema_version(conn) == MCP_RESPONSE_SIZES - 1
    assert "mcp_response_sizes" not in _tables(conn)


def test_a_response_size_row_outside_its_value_rules_is_refused(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    migrate(conn, tmp_path / "backups")
    insert = (
        "INSERT INTO mcp_response_sizes (at, tool, target, client, size, truncated, outcome) "
        "VALUES ('2026-11-24T00:00:00Z', 'get', NULL, 'Sample', ?, ?, ?)"
    )
    conn.execute(insert, (10, 0, "ok"))
    for bad in ((-1, 0, "ok"), (10, 2, "ok"), (10, 0, "maybe")):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, bad)


MCP_RESPONSE_ARGS = 17  # 0017_mcp_response_args.sql (#183)


def _schema(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name")
    return {str(name): str(sql) for name, sql in rows}


def test_the_argument_column_is_added_on_a_schema_16_copy_and_nothing_else_moves(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """The rehearsal: a copy of a database at 0016 migrates; only `mcp_response_sizes.args` is
    added, rows written before keep their values with NULL there; the live one stays at 16."""
    before = tmp_path / "before-0017"
    before.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if int(path.name[:4]) < MCP_RESPONSE_ARGS:
            shutil.copy(path, before)
    migrate(conn, tmp_path / "backups", before)
    row = ("2026-11-24T00:00:00Z", "list_activity", None, "Sample", 1200, 0, "ok")
    conn.execute(
        "INSERT INTO mcp_response_sizes (at, tool, target, client, size, truncated, outcome) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        row,
    )
    old_schema = _schema(conn)
    upto = tmp_path / "upto-0017"  # this migration alone — later ones move other tables
    upto.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if int(path.name[:4]) <= MCP_RESPONSE_ARGS:
            shutil.copy(path, upto)
    copy_path = snapshot(conn, tmp_path / "restored" / "atrium.sqlite")
    copy = open_db(copy_path)
    try:
        result = migrate(copy, tmp_path / "restored-backups", upto)
        assert result.from_version == MCP_RESPONSE_ARGS - 1
        assert result.to_version == MCP_RESPONSE_ARGS
        new_schema = _schema(copy)
        assert set(new_schema) == set(old_schema)
        moved = {name for name in old_schema if old_schema[name] != new_schema[name]}
        assert moved == {"mcp_response_sizes"}
        columns = [r[1] for r in copy.execute("PRAGMA table_info(mcp_response_sizes)")]
        assert columns[-1] == "args" and len(columns) == 9
        stored = copy.execute(
            "SELECT at, tool, target, client, size, truncated, outcome, args "
            "FROM mcp_response_sizes"
        ).fetchall()
        assert [tuple(r) for r in stored] == [(*row, None)]
    finally:
        copy.close()
    assert schema_version(conn) == MCP_RESPONSE_ARGS - 1
    assert "args" not in {r[1] for r in conn.execute("PRAGMA table_info(mcp_response_sizes)")}


COMMIT_EVENT_SETS_KIND = 18  # 0018_commit_event_sets_kind.sql (#195)
EVENT_ROWS = "SELECT seq, n, type, target, ver, before, after FROM commit_events ORDER BY seq, n"


def _migrations(folder: Path, keep: Callable[[int], bool]) -> Path:
    folder.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if keep(int(path.name[:4])):
            shutil.copy(path, folder)
    return folder


def _event(conn: sqlite3.Connection, n: int, kind: str, after: dict[str, JsonValue] | None) -> None:
    changelog.insert_event(conn, CommitEvent(1, n, kind, "W-1", n, None, after))


def test_the_kind_flag_is_filled_on_a_schema_17_copy_and_kept_for_new_events(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """The rehearsal: a copy at 0017 migrates; `commit_events` gains `sets_kind` (filled from each
    row's `after`), its index and its trigger, and nothing else moves; every row keeps its values
    and the live database stays at 17."""
    before = _migrations(tmp_path / "before-0018", lambda n: n < COMMIT_EVENT_SETS_KIND)
    migrate(conn, tmp_path / "backups", before)
    new = changelog.NewCommit("2026-12-10T00:00:00Z", "c1", "page.create", "P-1", Via.MCP, None, {})
    changelog.insert_commit(conn, new)
    _event(conn, 1, "page.created", {"title": "Sample", "kind": "status"})
    _event(conn, 2, "page.revised", {"body": "A kind of note, no kind key"})
    _event(conn, 3, "page.restored", None)
    old_schema, old_rows = _schema(conn), conn.execute(EVENT_ROWS).fetchall()
    upto = _migrations(tmp_path / "upto-0018", lambda n: n <= COMMIT_EVENT_SETS_KIND)
    copy = open_db(snapshot(conn, tmp_path / "restored" / "atrium.sqlite"))
    try:
        result = migrate(copy, tmp_path / "restored-backups", upto)
        assert (result.from_version, result.to_version) == (17, COMMIT_EVENT_SETS_KIND)
        new_schema = _schema(copy)
        assert set(new_schema) - set(old_schema) == {
            "commit_events_routine",
            "commit_events_sets_kind",
        }
        assert {name for name in old_schema if old_schema[name] != new_schema[name]} == {
            "commit_events"
        }
        assert copy.execute(EVENT_ROWS).fetchall() == old_rows
        flags = "SELECT sets_kind FROM commit_events ORDER BY seq, n"
        assert [r[0] for r in copy.execute(flags)] == [1, 0, 0]
        _event(copy, 4, "page.described", {"kind": "log", "summary": "Now a log"})
        _event(copy, 5, "page.revised", {"body": "Plain"})
        assert [r[0] for r in copy.execute(flags)] == [1, 0, 0, 1, 0]
    finally:
        copy.close()
    assert schema_version(conn) == COMMIT_EVENT_SETS_KIND - 1
    assert "sets_kind" not in {r[1] for r in conn.execute("PRAGMA table_info(commit_events)")}


LIST_INDEXES = 19  # 0019_list_indexes.sql (#218)
# What the console's lists ask on every screen, and the index each must now be answered from.
LIST_QUERIES = {
    "pages_recent": "SELECT * FROM pages WHERE retracted = 0 "
    "ORDER BY updated_at DESC NULLS LAST, CAST(substr(id, instr(id, '-') + 1) AS INTEGER) DESC, id "
    "LIMIT 50",
    "commits_undone": "SELECT seq, (SELECT u.seq FROM commits AS u WHERE u.undo_of = commits.seq "
    "ORDER BY u.seq LIMIT 1) FROM commits WHERE seq IN (1, 2)",
    "commits_ts": "SELECT count(*) FROM commits WHERE via = 'mcp' AND ts >= '2026-12-10T00:00:00Z'",
}


def _plan(conn: sqlite3.Connection, sql: str) -> str:
    return " | ".join(str(row[3]) for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}"))


def test_the_list_indexes_are_added_on_a_schema_18_copy_and_nothing_else_moves(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """The rehearsal: a copy at 0018 migrates; only the three indexes appear, the lists' queries
    read through them instead of scanning, and the live database stays at 18."""
    migrate(conn, tmp_path / "backups", _migrations(tmp_path / "upto-0018", lambda n: n < 19))
    old_schema = _schema(conn)
    assert "SCAN pages" in _plan(conn, LIST_QUERIES["pages_recent"])  # every row, every body
    copy = open_db(snapshot(conn, tmp_path / "restored" / "atrium.sqlite"))
    try:
        upto = _migrations(tmp_path / "upto-0019", lambda n: n <= LIST_INDEXES)
        result = migrate(copy, tmp_path / "restored-backups", upto)
        assert (result.from_version, result.to_version) == (LIST_INDEXES - 1, LIST_INDEXES)
        new_schema = _schema(copy)
        assert set(new_schema) - set(old_schema) == set(LIST_QUERIES)
        assert all(old_schema[name] == new_schema[name] for name in old_schema)
        for index, sql in LIST_QUERIES.items():
            plan = _plan(copy, sql)
            assert index in plan, plan
            assert "SCAN pages" not in plan and "SCAN commits" not in plan, plan
    finally:
        copy.close()
    assert schema_version(conn) == LIST_INDEXES - 1
