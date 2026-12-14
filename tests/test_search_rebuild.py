"""Migration 0013 and the search index rebuild (#108) — synthetic data only.

The migration makes the `search` table again with a `summary` column, empty; the start-up rebuild
fills it from the stored rows with `records.index_row`, so every row equals what the writes
themselves put there. A data folder from before (schema 12, summary inside the body column) comes
up with summary matches ranked above body-only ones.
"""

import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from service_samples import ADMIN, ALL_TYPES, command, items, make_service

import atrium.cli.main as cli
from atrium.app.wiring import assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.service.search_rebuild import rebuild_if_empty
from atrium.core.store.migrate import MIGRATIONS_DIR, code_version, schema_version

pytestmark = pytest.mark.integration
SEARCH_SUMMARY = MIGRATIONS_DIR / "0013_search_summary.sql"
BEFORE = 12  # the schema before the `summary` column
OLD_SEARCH = """
DROP TABLE search;
CREATE VIRTUAL TABLE search USING fts5 (
  type UNINDEXED, id UNINDEXED, updated_at UNINDEXED, title, body,
  tokenize = 'trigram case_sensitive 0'
);
"""
# What 0014 added (#121) — taken off again so the folder really is at schema 12.
LATER_COLUMNS = (
    ("pages", "sensitive"),
    ("tasks", "sensitive"),
    ("personal_tokens", "sensitive_read"),
    ("personal_tokens", "sensitive_read_until"),
    ("oauth_grants", "sensitive_read"),
    ("oauth_grants", "sensitive_read_until"),
    ("mcp_response_sizes", "args"),  # 0017
    ("commit_events", "sets_kind"),  # 0018 — after its trigger and index
    ("tasks", "list"),  # 0021
)
LATER_OBJECTS = (
    "TABLE events",  # 0022
    "TABLE sensitive_calendars",  # 0023
    "INDEX pages_recent",  # 0019
    "INDEX commits_undone",
    "INDEX commits_ts",
    "TRIGGER commit_events_sets_kind",  # 0018
    "INDEX commit_events_routine",
)
ROWS = "SELECT type, id, updated_at, title, summary, body FROM search ORDER BY id"


def index_rows(conn: sqlite3.Connection) -> list[tuple[str, ...]]:
    return [tuple(str(v) for v in row) for row in conn.execute(ROWS)]


def test_the_rebuild_writes_the_rows_the_writes_wrote(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=(*ALL_TYPES, "page"))
    service.apply(command("page.create", title="Expense policy", body="Form W\\-2 goes here."))
    service.apply(command("page.create", title="Close", body="Steps.", summary="Receipt rules"))
    gone = service.apply(command("page.create", title="Old note", body="Gone soon.")).target
    service.apply(command("page.retract", actor=ADMIN, target=gone, reason="duplicate"))
    service.apply(command("organization.create", name="Example Org", memo="A memo."))
    written = index_rows(service.conn)

    service.conn.executescript(SEARCH_SUMMARY.read_text(encoding="utf-8"))
    assert index_rows(service.conn) == []
    assert rebuild_if_empty(service.conn, service.registry) == len(written)
    assert index_rows(service.conn) == written


def test_the_rebuild_leaves_an_index_that_holds_rows_alone(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    assert rebuild_if_empty(service.conn, service.registry) is None


def _create(folder: Path, title: str, body: str, summary: str | None = None) -> str:
    assembled = assemble(DataFolder(folder))
    fields: dict[str, JsonValue] = {"title": title, "body": body}
    if summary is not None:
        fields["summary"] = summary
    try:
        return assembled.service.apply(
            Command(uuid4().hex, "page.create", ADMIN, Via.WEB, args=fields)
        ).target
    finally:
        assembled.service.conn.close()


def _as_schema_12(folder: Path) -> None:
    """Turn the folder's database back into what schema 12 held: the old index, summary first in
    the body column, as the old `index_row` wrote it."""
    conn = sqlite3.connect(folder / "atrium.sqlite", isolation_level=None)
    try:
        rows = conn.execute("SELECT type, id, updated_at, title, summary, body FROM search")
        old = [
            (t, i, at, title, "\n".join(x for x in (s, b) if x)) for t, i, at, title, s, b in rows
        ]
        conn.executescript(OLD_SEARCH)
        conn.executemany("INSERT INTO search VALUES (?, ?, ?, ?, ?)", old)
        for later in LATER_OBJECTS:
            conn.execute(f"DROP {later}")
        for table, column in LATER_COLUMNS:
            conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        conn.execute("DROP TABLE schema_versions")  # 0016
        conn.execute(f"PRAGMA user_version = {BEFORE}")
    finally:
        conn.close()


@pytest.fixture
def older(tmp_path: Path) -> tuple[Path, str, str]:
    """A data folder at schema 12 with a summary match and a newer body-only match."""
    folder = tmp_path / "data"
    assert cli.main(["--data", str(folder), "init"]) == 0
    summarized = _create(folder, "Quarter close", "Steps.", summary="Receipt rules")
    body_only = _create(folder, "Inbox", "Each receipt waits here. " * 30)
    _as_schema_12(folder)
    return folder, summarized, body_only


def test_starting_on_an_older_folder_migrates_and_rebuilds_the_index(
    older: tuple[Path, str, str],
) -> None:
    folder, summarized, body_only = older
    assembled = assemble(DataFolder(folder))
    try:
        conn = assembled.service.conn
        assert schema_version(conn) == code_version()
        assert len(list((folder / "backups").glob(f"pre-migration-{BEFORE}-*.sqlite"))) == 1
        summary, body = conn.execute(
            "SELECT summary, body FROM search WHERE id = ?", (summarized,)
        ).fetchone()
        assert (summary, body) == ("Receipt rules", "Steps.")
        found = items(assembled.service.search(ADMIN, Via.MCP, "receipt", ["page"]))
        assert [str(h["id"]) for h in found] == [summarized, body_only]
    finally:
        assembled.service.conn.close()


def test_init_on_an_older_folder_reports_the_rebuild(
    older: tuple[Path, str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    folder, _, _ = older
    capsys.readouterr()
    assert cli.main(["--data", str(folder), "init"]) == 0
    out = capsys.readouterr().out
    assert f"schema version {BEFORE} -> {code_version()}" in out
    assert "search index rebuilt: 3 row(s)" in out  # the admin and the two pages
