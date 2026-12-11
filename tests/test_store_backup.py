"""Backup archives and restore (REQ-084 · ADR-017 ②)."""

import io
import json
import sqlite3
import stat
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from atrium.core.contracts import DataFolder
from atrium.core.store.backup import BackupError, archive_path, create_archive, restore_archive
from atrium.core.store.connection import open_db
from atrium.core.store.housekeeping import prune_pre_migration_snapshots
from atrium.core.store.migrate import SchemaTooNewError, code_version, migrate

pytestmark = pytest.mark.integration

NOW = datetime(2026, 1, 7, 9, 30, tzinfo=UTC)
SESSION_KEY = "synthetic-session-key\n"


def _make_workspace(root: Path, counter: int) -> DataFolder:
    folder = DataFolder(root)
    for directory in (folder.config_dir, folder.secrets_dir, folder.skins_dir / "plain"):
        directory.mkdir(parents=True)
    folder.config_file.write_text('[company]\nname = "Example Co"\n', encoding="utf-8")
    folder.session_key.write_text(SESSION_KEY, encoding="utf-8")
    (folder.skins_dir / "plain" / "manifest.toml").write_text("name = 'plain'\n", encoding="utf-8")
    conn = open_db(folder.db)
    migrate(conn, folder.backups_dir)
    conn.execute("INSERT INTO id_counters (scope, last) VALUES ('T', ?)", (counter,))
    conn.close()
    return folder


def _counter(folder: DataFolder) -> int:
    conn = open_db(folder.db)
    try:
        return int(conn.execute("SELECT last FROM id_counters WHERE scope = 'T'").fetchone()[0])
    finally:
        conn.close()


def _backup(folder: DataFolder) -> Path:
    conn = open_db(folder.db)
    try:
        return create_archive(conn, folder, "wed", NOW)
    finally:
        conn.close()


def test_archive_holds_snapshot_config_secrets_skins_and_manifest(tmp_path: Path) -> None:
    folder = _make_workspace(tmp_path / "data", 7)
    path = _backup(folder)
    assert path == archive_path(folder, "wed") == folder.backups_dir / "atrium-wed.tar.gz"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with tarfile.open(path) as tar:
        names = set(tar.getnames())
        manifest = json.load(tar.extractfile("manifest.json"))  # type: ignore[arg-type]
    assert {"atrium.sqlite", "config/atrium.toml", "secrets/session_key"} <= names
    assert "skins/plain/manifest.toml" in names
    assert manifest == {
        "format": 1,
        "schema_version": code_version(),
        "created_at": NOW.isoformat(),
        "extensions": [],
    }


def test_backup_of_the_same_slot_replaces_the_previous_archive(tmp_path: Path) -> None:
    folder = _make_workspace(tmp_path / "data", 7)
    _backup(folder)
    _backup(folder)
    assert sorted(p.name for p in folder.backups_dir.iterdir()) == ["atrium-wed.tar.gz"]


def test_restore_into_an_empty_folder_reproduces_the_workspace(tmp_path: Path) -> None:
    archive = _backup(_make_workspace(tmp_path / "old", 7))
    target = DataFolder(tmp_path / "new")
    result = restore_archive(archive, target, NOW)
    assert (result.schema_version, result.pre_restore_snapshot) == (code_version(), None)
    assert _counter(target) == 7
    assert target.session_key.read_text(encoding="utf-8") == SESSION_KEY
    assert stat.S_IMODE(target.secrets_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(target.session_key.stat().st_mode) == 0o600
    assert (target.skins_dir / "plain" / "manifest.toml").is_file()


def test_restore_over_an_existing_database_needs_force(tmp_path: Path) -> None:
    archive = _backup(_make_workspace(tmp_path / "old", 7))
    target = _make_workspace(tmp_path / "live", 99)
    with pytest.raises(BackupError, match="--force"):
        restore_archive(archive, target, NOW)
    assert _counter(target) == 99


def test_forced_restore_keeps_a_pre_restore_snapshot(tmp_path: Path) -> None:
    archive = _backup(_make_workspace(tmp_path / "old", 7))
    target = _make_workspace(tmp_path / "live", 99)
    result = restore_archive(archive, target, NOW, force=True)
    assert _counter(target) == 7
    assert result.pre_restore_snapshot is not None
    saved = sqlite3.connect(result.pre_restore_snapshot)
    try:
        assert saved.execute("SELECT last FROM id_counters").fetchone()[0] == 99
    finally:
        saved.close()


def test_archive_from_a_newer_schema_is_refused(tmp_path: Path) -> None:
    folder = _make_workspace(tmp_path / "old", 7)
    conn = open_db(folder.db)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    archive = _backup(folder)
    target = DataFolder(tmp_path / "new")
    with pytest.raises(SchemaTooNewError, match="newer"):
        restore_archive(archive, target, NOW)
    assert not target.db.exists()


def test_archive_with_entries_outside_the_layout_is_refused(tmp_path: Path) -> None:
    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        data = b"x"
        info = tarfile.TarInfo("../outside.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with pytest.raises(BackupError, match="unexpected entry"):
        restore_archive(archive, DataFolder(tmp_path / "new"), NOW)
    assert not (tmp_path / "outside.txt").exists()


def test_unreadable_archive_is_reported(tmp_path: Path) -> None:
    archive = tmp_path / "broken.tar.gz"
    archive.write_bytes(b"not an archive")
    with pytest.raises(BackupError, match="cannot read archive"):
        restore_archive(archive, DataFolder(tmp_path / "new"), NOW)


def test_only_the_three_newest_pre_migration_snapshots_are_kept(tmp_path: Path) -> None:
    for version in (1, 2, 3, 4, 10):
        (tmp_path / f"pre-migration-{version}.sqlite").write_bytes(b"")
    (tmp_path / "atrium-mon.tar.gz").write_bytes(b"")
    removed = prune_pre_migration_snapshots(tmp_path)
    assert sorted(p.name for p in removed) == ["pre-migration-1.sqlite", "pre-migration-2.sqlite"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "atrium-mon.tar.gz",
        "pre-migration-10.sqlite",
        "pre-migration-3.sqlite",
        "pre-migration-4.sqlite",
    ]
