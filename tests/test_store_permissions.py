"""The database, its WAL/SHM files and every backup file are owner-only (0600)."""

import os
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from atrium.core.config.datafolder import prepare_data_folder
from atrium.core.contracts import DataFolder
from atrium.core.store.backup import create_archive, restore_archive
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import discover, migrate

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.name != "posix", reason="POSIX permissions"),
]

NOW = datetime(2026, 11, 18, 3, 30, tzinfo=UTC)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _side_files(db: Path) -> list[Path]:
    return [Path(f"{db}{suffix}") for suffix in ("-wal", "-shm")]


def test_new_database_and_its_wal_and_shm_are_owner_only(tmp_path: Path) -> None:
    old_umask = os.umask(0o022)
    try:
        db = tmp_path / "atrium.sqlite"
        conn = open_db(db)
        migrate(conn, tmp_path / "backups")
        for path in (db, *_side_files(db)):
            assert path.exists(), path
            assert _mode(path) == 0o600, path
        conn.close()
    finally:
        os.umask(old_umask)


def test_widened_database_permissions_are_tightened_on_open(tmp_path: Path) -> None:
    db = tmp_path / "atrium.sqlite"
    open_db(db).close()
    os.chmod(db, 0o644)
    conn = open_db(db)
    assert _mode(db) == 0o600
    for path in _side_files(db):
        if path.exists():
            assert _mode(path) == 0o600, path
    conn.close()


def test_pre_migration_snapshot_is_owner_only(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    first = discover()[0].path
    (migrations / first.name).write_text(first.read_text(encoding="utf-8"), encoding="utf-8")
    conn = open_db(tmp_path / "atrium.sqlite")
    migrate(conn, tmp_path / "backups", migrations)
    (migrations / "0002_more.sql").write_text("CREATE TABLE extra (x);", encoding="utf-8")
    result = migrate(conn, tmp_path / "backups", migrations)
    conn.close()
    assert result.snapshot is not None
    assert _mode(result.snapshot) == 0o600


def test_backup_archive_and_pre_restore_snapshot_are_owner_only(tmp_path: Path) -> None:
    folder = DataFolder(tmp_path / "data")
    prepare_data_folder(folder)
    conn = open_db(folder.db)
    migrate(conn, folder.backups_dir)
    archive = create_archive(conn, folder, "wed", NOW)
    conn.close()
    assert _mode(archive) == 0o600
    result = restore_archive(archive, folder, NOW, force=True)
    assert result.pre_restore_snapshot is not None
    assert _mode(result.pre_restore_snapshot) == 0o600
    assert _mode(folder.db) == 0o600
