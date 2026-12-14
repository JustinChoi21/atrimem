"""`atrium restore-check` — the restore rehearsal on a synthetic workspace (REQ-084 · ADR-016 ④)."""

import sqlite3
from pathlib import Path

import pytest

import atrium.cli.main as cli
from atrium.cli.restore_check import database_digest, differences
from atrium.core.config.loader import load_config
from atrium.core.contracts import DataFolder
from atrium.core.contracts.records import Command, Via
from atrium.core.registry import load_registry
from atrium.core.service import Service
from atrium.core.store.connection import open_db

pytestmark = pytest.mark.integration

TASK_TITLES = ("Draft the welcome note", "견적서 검토", "Book the quarterly review")


def _run(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), *args])


def _workspace_with_tasks(data: Path) -> DataFolder:
    assert _run(data, "init") == 0
    folder = DataFolder(data.resolve())
    config = load_config(folder.config_file)
    conn = open_db(folder.db)
    try:
        service = Service(conn, load_registry(), config.enabled_types)
        for number, title in enumerate(TASK_TITLES, start=1):
            service.apply(
                Command(f"seed-{number}", "task.create", "P-1", Via.CLI, args={"title": title})
            )
    finally:
        conn.close()
    return folder


def test_rehearsal_backs_up_restores_and_reports_a_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _workspace_with_tasks(tmp_path / "data")
    capsys.readouterr()
    assert _run(folder.root, "restore-check") == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "backup: " in out
    assert "restore into a fresh folder: " in out
    assert "match: database and files are identical" in out
    leftovers = [p.name for p in folder.backups_dir.iterdir() if p.name.startswith(".")]
    assert leftovers == []


def test_rehearsal_of_an_older_archive_names_what_changed_since(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _workspace_with_tasks(tmp_path / "data")
    assert _run(folder.root, "backup") == 0
    archive = next(folder.backups_dir.glob("atrium-*.tar.gz"))
    (folder.config_dir / "branding").mkdir(exist_ok=True)
    (folder.config_dir / "branding" / "note.txt").write_text("added later", encoding="utf-8")
    capsys.readouterr()
    assert _run(folder.root, "restore-check", str(archive)) == cli.EXIT_FAILED
    out = capsys.readouterr().out
    assert "backup: " not in out
    assert "MISMATCH:" in out
    assert "file config/branding/note.txt differs" in out


def test_differences_name_a_table_whose_rows_changed(tmp_path: Path) -> None:
    source = _workspace_with_tasks(tmp_path / "a")
    assert _run(source.root, "backup") == 0
    archive = next(source.backups_dir.glob("atrium-*.tar.gz"))
    restored = DataFolder((tmp_path / "b").resolve())
    assert _run(restored.root, "restore", str(archive)) == 0
    assert differences(source, restored) == []
    conn = open_db(source.db)
    conn.execute("INSERT INTO id_counters (scope, last) VALUES ('Z', 1)")
    conn.commit()
    conn.close()
    assert any(item.startswith("table id_counters:") for item in differences(source, restored))


def test_the_digest_ignores_the_order_the_schema_lists_indexes_and_triggers(tmp_path: Path) -> None:
    """A backup (`VACUUM INTO`) may list an index before a trigger made earlier (#218): the same
    tables, rows, indexes and triggers in another `sqlite_master` order are the same database."""
    table = "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)"
    trigger = "CREATE TRIGGER t_set AFTER INSERT ON t BEGIN UPDATE t SET v = v WHERE 0; END"
    index = "CREATE INDEX t_v ON t (v)"
    digests = []
    for name, order in (("a.sqlite", (trigger, index)), ("b.sqlite", (index, trigger))):
        conn = sqlite3.connect(tmp_path / name)
        conn.executescript(";\n".join((table, *order, "INSERT INTO t (v) VALUES ('x')")) + ";")
        conn.close()
        digests.append(database_digest(tmp_path / name))
    assert digests[0] == digests[1]
    other = sqlite3.connect(tmp_path / "b.sqlite")
    other.execute("INSERT INTO t (v) VALUES ('y')")
    other.commit()
    other.close()
    assert database_digest(tmp_path / "b.sqlite").dump_sha256 != digests[0].dump_sha256
