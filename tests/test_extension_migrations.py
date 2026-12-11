"""Extension migrations and extension-aware restore (ADR-017 ⑥ · #147) on synthetic data: core
migration 0016, namespaces in `schema_versions`, one snapshot per run, the manifest's `extensions`,
and the round trip through an install without the extension."""

import importlib
import io
import json
import shutil
import sqlite3
import sys
import tarfile
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from age_samples import fake_identity, fake_recipient, install_fake_age

import atrium.cli.main as cli
from atrium.app.extensions import ExtensionError
from atrium.app.wiring import Assembled, assemble, prepare
from atrium.core.contracts import DataFolder
from atrium.core.contracts.extension import Extension
from atrium.core.contracts.records import Command, Via
from atrium.core.store.backup import (
    MANIFEST_NAME,
    ArchivedExtension,
    create_archive,
    restore_archive,
    sidecar_path_in,
)
from atrium.core.store.connection import open_db
from atrium.core.store.daily_backup import BackupPlan, take_backup
from atrium.core.store.housekeeping import prune_pre_migration_snapshots
from atrium.core.store.migrate import (
    MIGRATIONS_DIR,
    MigrationError,
    Namespace,
    SchemaTooNewError,
    code_version,
    migrate,
    namespace_versions,
    schema_version,
    snapshot_name,
)
from atrium.core.store.snapshot import snapshot

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parent / "fixtures"
VERSION = "0.1.0"  # the core version `prepare` checks the sample's `requires_core` against
SCHEMA_VERSIONS = 16  # 0016_schema_versions.sql
NOW = datetime(2026, 11, 27, 9, 30, tzinfo=UTC)
ORG_NAME = "Example Holdings"


def _sample() -> Extension:
    sys.path.insert(0, str(FIXTURES))
    try:
        module = importlib.import_module("sample_extension")
    finally:
        sys.path.remove(str(FIXTURES))
    extension = module.EXTENSION
    assert isinstance(extension, Extension)
    return extension


SAMPLE = _sample()
assert SAMPLE.migrations_dir is not None
SAMPLE_SPACE = Namespace("sample", SAMPLE.migrations_dir)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_db(tmp_path / "atrium.sqlite")
    yield connection
    connection.close()


def _core_before(tmp_path: Path, version: int) -> Path:
    """The core's migrations up to and including `version`."""
    directory = tmp_path / f"core-{version}"
    directory.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if int(path.name[:4]) <= version:
            shutil.copy(path, directory)
    return directory


def _tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {str(row[0]) for row in rows}


def _snapshots(backups: Path) -> list[str]:
    return sorted(p.name for p in backups.glob("pre-migration-*.sqlite"))


def _sample_with_next(tmp_path: Path, sql: str) -> Path:
    """The sample's migrations plus a 0002 — a newer release of the extension."""
    directory = tmp_path / "sample-next"
    shutil.copytree(SAMPLE_SPACE.directory, directory)
    (directory / "0002_more.sql").write_text(sql, encoding="utf-8")
    return directory


# -- core migration 0016 ---------------------------------------------------------------------------


def test_0016_applies_on_a_copy_of_a_schema_15_database_and_moves_nothing_else(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """The rehearsal: a copy of a database at 15 migrates; the original stays as it was."""
    migrate(conn, tmp_path / "backups", _core_before(tmp_path, SCHEMA_VERSIONS - 1))
    conn.execute(
        "INSERT INTO commits (seq, ts, cmd, action, actor, via, summary) VALUES "
        "(1, '2026-11-20T09:00:00Z', 'c-1', 'page.create', 'P-1', 'web', '{}')"
    )
    conn.execute("INSERT INTO id_counters (scope, last) VALUES ('W', 41)")
    copy_path = snapshot(conn, tmp_path / "restored" / "atrium.sqlite")
    copy = open_db(copy_path)
    try:
        result = migrate(copy, tmp_path / "restored-backups", now=NOW)
        assert (result.from_version, result.to_version) == (SCHEMA_VERSIONS - 1, code_version())
        assert result.snapshot is not None
        assert result.snapshot.name == "pre-migration-15-20261127T093000000000Z.sqlite"
        assert (result.namespaces, result.warnings) == ({}, ())
        assert "schema_versions" in _tables(copy)
        assert namespace_versions(copy) == {}
        assert copy.execute("SELECT cmd FROM commits").fetchall() == [("c-1",)]
        assert copy.execute("SELECT last FROM id_counters").fetchall() == [(41,)]
    finally:
        copy.close()
    assert schema_version(conn) == SCHEMA_VERSIONS - 1
    assert "schema_versions" not in _tables(conn)


def test_a_namespace_version_must_be_positive(conn: sqlite3.Connection, tmp_path: Path) -> None:
    migrate(conn, tmp_path / "backups")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO schema_versions (namespace, version) VALUES ('sample', 0)")


# -- extension migrations ----------------------------------------------------------------------


def test_core_then_extension_migrate_in_one_run_with_one_snapshot(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    backups = tmp_path / "backups"
    migrate(conn, backups, _core_before(tmp_path, SCHEMA_VERSIONS - 1))
    result = migrate(conn, backups, namespaces=[SAMPLE_SPACE], now=NOW)
    assert (result.from_version, result.to_version) == (SCHEMA_VERSIONS - 1, code_version())
    assert result.namespaces == {"sample": (0, 1)}
    assert namespace_versions(conn) == {"sample": 1}
    assert "organizations" in _tables(conn)
    assert _snapshots(backups) == [snapshot_name(SCHEMA_VERSIONS - 1, NOW)]


def test_a_fresh_database_gets_the_extension_without_a_snapshot(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    result = migrate(conn, tmp_path / "backups", namespaces=[SAMPLE_SPACE])
    assert (result.from_version, result.snapshot) == (0, None)
    assert namespace_versions(conn) == {"sample": 1}
    again = migrate(conn, tmp_path / "backups", namespaces=[SAMPLE_SPACE])
    assert (again.namespaces, again.snapshot) == ({}, None)


def test_extensions_migrate_in_name_order(conn: sqlite3.Connection, tmp_path: Path) -> None:
    alpha, beta = tmp_path / "alpha", tmp_path / "beta"
    alpha.mkdir()
    beta.mkdir()
    (alpha / "0001_first.sql").write_text("CREATE TABLE alpha_rows (x INTEGER);", encoding="utf-8")
    # beta's migration reads alpha's table, so it only works when alpha ran first
    (beta / "0001_second.sql").write_text(
        "CREATE TABLE beta_rows AS SELECT x FROM alpha_rows;", encoding="utf-8"
    )
    spaces = [Namespace("beta", beta), Namespace("alpha", alpha)]
    result = migrate(conn, tmp_path / "backups", namespaces=spaces)
    assert list(result.namespaces) == ["alpha", "beta"]
    assert namespace_versions(conn) == {"alpha": 1, "beta": 1}


def test_an_extension_upgrade_applies_only_its_remaining_migrations(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    backups = tmp_path / "backups"
    migrate(conn, backups, namespaces=[SAMPLE_SPACE])
    newer = _sample_with_next(tmp_path, "ALTER TABLE organizations ADD COLUMN website TEXT;")
    result = migrate(conn, backups, namespaces=[Namespace("sample", newer)], now=NOW)
    assert (result.from_version, result.to_version) == (code_version(), code_version())
    assert result.namespaces == {"sample": (1, 2)}
    assert _snapshots(backups) == [snapshot_name(code_version(), NOW)]  # extension-only run


def test_a_failed_extension_migration_leaves_its_previous_version(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    migrate(conn, tmp_path / "backups", namespaces=[SAMPLE_SPACE])
    broken = _sample_with_next(tmp_path, "CREATE TABLE half_done (x INTEGER);\nNOT SQL;")
    with pytest.raises(MigrationError, match=r"extension .sample.: migration 0002_more\.sql"):
        migrate(conn, tmp_path / "backups", namespaces=[Namespace("sample", broken)])
    assert namespace_versions(conn) == {"sample": 1}
    assert "half_done" not in _tables(conn)
    assert not conn.in_transaction


def test_a_namespace_newer_than_its_extension_is_refused_before_anything_changes(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    backups = tmp_path / "backups"
    newer = _sample_with_next(tmp_path, "ALTER TABLE organizations ADD COLUMN website TEXT;")
    migrate(conn, backups, namespaces=[Namespace("sample", newer)])
    with pytest.raises(SchemaTooNewError, match="'sample' is at version 2, newer than the"):
        migrate(conn, backups, namespaces=[SAMPLE_SPACE])
    assert namespace_versions(conn) == {"sample": 2}
    assert _snapshots(backups) == []


def test_an_unknown_namespace_is_only_a_warning(conn: sqlite3.Connection, tmp_path: Path) -> None:
    migrate(conn, tmp_path / "backups", namespaces=[SAMPLE_SPACE])
    result = migrate(conn, tmp_path / "backups")
    assert result.warnings == (
        "schema namespace 'sample' (version 1) belongs to no installed extension — its tables "
        "and rows are kept but not shown; installing the extension again shows them",
    )
    assert "organizations" in _tables(conn)


def test_a_missing_or_badly_numbered_migrations_folder_refuses_the_start(tmp_path: Path) -> None:
    gaps = tmp_path / "gaps"
    gaps.mkdir()
    (gaps / "0002_late.sql").write_text("", encoding="utf-8")
    missing = replace(SAMPLE, migrations_dir=tmp_path / "nowhere")
    gapped = replace(SAMPLE, name="other", migrations_dir=gaps, types_dir=None, commands=())
    gapped = replace(gapped, templates_dir=None, locales_dir=None, menu=(), routes=())  # #148
    with pytest.raises(ExtensionError) as caught:
        prepare([missing, replace(gapped, config_sections=())], version=VERSION)
    assert caught.value.problems == [  # in name order
        "extension 'other': migration numbers must run 1, 2, 3, … — expected 0001, found "
        "0002_late.sql",
        f"extension 'sample': migrations_dir {tmp_path / 'nowhere'} is missing",
    ]


# -- snapshots -------------------------------------------------------------------------------------


def test_snapshots_are_kept_by_time_and_older_names_count_as_oldest(tmp_path: Path) -> None:
    names = [
        "pre-migration-14.sqlite",  # before #147: no time in the name
        snapshot_name(16, datetime(2026, 12, 3, tzinfo=UTC)),
        snapshot_name(15, datetime(2026, 12, 1, tzinfo=UTC)),
        snapshot_name(16, datetime(2026, 12, 2, tzinfo=UTC)),
        snapshot_name(16, datetime(2026, 11, 30, tzinfo=UTC)),
    ]
    for name in names:
        (tmp_path / name).write_bytes(b"")
    removed = prune_pre_migration_snapshots(tmp_path)
    assert sorted(p.name for p in removed) == sorted([names[0], names[4]])
    assert _snapshots(tmp_path) == sorted(names[1:4])


# -- the data folder: start, backup, restore -------------------------------------------------------


def _run(data: Path, *args: str, extensions: tuple[Extension, ...] = ()) -> int:
    return cli.main(["--data", str(data), *args], extensions=extensions)


def _workspace(data: Path) -> DataFolder:
    """A synthetic workspace with the sample installed and one organization in it."""
    assert _run(data, "init", extensions=(SAMPLE,)) == 0
    folder = DataFolder(data.resolve())
    text = folder.config_file.read_text(encoding="utf-8")
    folder.config_file.write_text(
        text.replace('enabled = ["page"]', 'enabled = ["page", "organization"]'), encoding="utf-8"
    )
    assembled = _assemble(folder, SAMPLE)
    try:
        assembled.service.apply(
            Command("seed-org", "organization.create", "P-1", Via.CLI, args={"name": ORG_NAME})
        )
    finally:
        assembled.service.conn.close()
    return folder


def _assemble(folder: DataFolder, *extensions: Extension) -> Assembled:
    platform = prepare(extensions, cli.core_commands(), version=VERSION)
    return assemble(folder, platform=platform)


def _organizations(folder: DataFolder) -> int:
    conn = open_db(folder.db)
    try:
        return int(conn.execute("SELECT count(*) FROM organizations").fetchone()[0])
    finally:
        conn.close()


def _found(assembled: Assembled) -> list[str]:
    hits = assembled.service.search("P-1", Via.CLI, ORG_NAME)
    assert isinstance(hits, dict) and isinstance(hits["items"], list)
    return [str(hit["id"]) for hit in hits["items"] if isinstance(hit, dict)]


def _manifest(archive: Path) -> dict[str, object]:
    with tarfile.open(archive) as tar:
        member = tar.extractfile(MANIFEST_NAME)
        assert member is not None
        body = json.load(member)
    assert isinstance(body, dict)
    return body


def _latest_archive(folder: DataFolder) -> Path:
    return max(folder.backups_dir.glob("atrium-*.tar.gz"), key=lambda p: p.stat().st_mtime)


def test_init_and_start_apply_the_extensions_migrations(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    assert _organizations(folder) == 1
    assembled = _assemble(folder, SAMPLE)
    try:
        assert namespace_versions(assembled.service.conn) == {"sample": 1}
        assert assembled.warnings == ()
        assert _found(assembled) == ["O-1"]
    finally:
        assembled.service.conn.close()


def test_the_manifest_lists_the_extensions_and_an_older_manifest_reads_as_none(
    tmp_path: Path,
) -> None:
    folder = _workspace(tmp_path / "data")
    assert _run(folder.root, "backup", extensions=(SAMPLE,)) == 0
    archive = _latest_archive(folder)
    manifest = _manifest(archive)
    assert manifest["format"] == 1
    assert manifest["extensions"] == [{"name": "sample", "version": "0.1.0", "schema": 1}]
    restored = restore_archive(
        archive, DataFolder(tmp_path / "new"), NOW, namespaces=[SAMPLE_SPACE]
    )
    assert restored.extensions == (ArchivedExtension("sample", "0.1.0", 1),)
    old = tmp_path / "old.tar.gz"  # the same archive as an older Atrium wrote it: no `extensions`
    with tarfile.open(archive) as source, tarfile.open(old, "w:gz") as target:
        for member in source.getmembers():
            data = source.extractfile(member) if member.isfile() else None
            if member.name == MANIFEST_NAME:
                body = {k: v for k, v in manifest.items() if k != "extensions"}
                text = json.dumps(body).encode("utf-8")
                member.size = len(text)
                data = io.BytesIO(text)
            target.addfile(member, data)
    result = restore_archive(old, DataFolder(tmp_path / "older"), NOW, namespaces=[SAMPLE_SPACE])
    assert (result.extensions, result.warnings) == ((), ())
    assert _organizations(DataFolder(tmp_path / "older")) == 1


def test_an_archive_older_than_0016_restores_and_migrates(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    folder = DataFolder(tmp_path / "old")
    folder.root.mkdir()
    old = open_db(folder.db)
    try:
        migrate(old, folder.backups_dir, _core_before(tmp_path, SCHEMA_VERSIONS - 1))
        archive = create_archive(old, folder, "wed", NOW)
    finally:
        old.close()
    target = DataFolder(tmp_path / "new")
    result = restore_archive(archive, target, NOW, namespaces=[SAMPLE_SPACE])
    assert (result.schema_version, result.extensions) == (SCHEMA_VERSIONS - 1, ())
    restored = open_db(target.db)
    try:
        moved = migrate(restored, target.backups_dir, namespaces=[SAMPLE_SPACE])
        assert (moved.to_version, moved.namespaces) == (code_version(), {"sample": (0, 1)})
    finally:
        restored.close()


def test_a_start_or_restore_newer_than_the_installed_extension_is_refused(tmp_path: Path) -> None:
    newer = replace(
        SAMPLE,
        version="0.2.0",
        migrations_dir=_sample_with_next(tmp_path, "ALTER TABLE organizations ADD website TEXT;"),
    )
    folder = _workspace(tmp_path / "data")
    _assemble(folder, newer).service.conn.close()  # the newer release migrated the data to 2
    with pytest.raises(SchemaTooNewError, match="'sample' is at version 2"):
        _assemble(folder, SAMPLE)
    assert _run(folder.root, "backup", extensions=(newer,)) == 0
    archive = _latest_archive(folder)
    target = DataFolder(tmp_path / "new")
    with pytest.raises(SchemaTooNewError, match="'sample' is at version 2"):
        restore_archive(archive, target, NOW, namespaces=[SAMPLE_SPACE])
    assert not target.db.exists()
    assert _run(target.root, "restore", str(archive), extensions=(SAMPLE,)) == cli.EXIT_FAILED


def test_the_round_trip_through_an_install_without_the_extension_keeps_every_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _workspace(tmp_path / "data")
    assert _run(folder.root, "backup", extensions=(SAMPLE,)) == 0
    archive = _latest_archive(folder)
    capsys.readouterr()
    # restore into an install without the extension: rows kept, the type not shown
    plain = DataFolder((tmp_path / "plain").resolve())
    assert _run(plain.root, "restore", str(archive)) == 0
    out, err = capsys.readouterr()
    assert "archive extension: sample 0.1.0 (schema 1)" in out
    assert "WARNING: schema namespace 'sample' (version 1) belongs to no installed" in err
    without = assemble(plain)
    try:
        assert "organization" not in without.service.active.names()
        assert _found(without) == []
        assert any("schema namespace 'sample'" in w for w in without.warnings)
    finally:
        without.service.conn.close()
    assert _organizations(plain) == 1
    assert _run(plain.root, "restore-check") == 0
    assert "match: database and files are identical" in capsys.readouterr().out
    # install it again: nothing left to apply, the organization shows again
    again = _assemble(plain, SAMPLE)
    try:
        assert namespace_versions(again.service.conn) == {"sample": 1}
        assert again.warnings == ()
        assert _found(again) == ["O-1"]
    finally:
        again.service.conn.close()
    assert _snapshots(plain.backups_dir) == []  # nothing was pending, so no snapshot either
    assert _run(plain.root, "restore-check", extensions=(SAMPLE,)) == 0
    assert "match: database and files are identical" in capsys.readouterr().out


IDENTITY = fake_identity("synthetic-owner")
RECIPIENT = fake_recipient(IDENTITY)


def test_a_sealed_backup_records_the_extensions_in_its_sidecar_and_restores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_age(tmp_path / "bin", monkeypatch)
    folder = _workspace(tmp_path / "data")
    plan = BackupPlan("00:30", 7, "UTC", (RECIPIENT,), (("sample", "0.1.0"),))
    sealed = take_backup(folder, plan, NOW)
    sidecar = json.loads(sidecar_path_in(folder.backups_dir, "fri").read_text(encoding="utf-8"))
    assert sidecar["format"] == 2
    assert sidecar["extensions"] == [{"name": "sample", "version": "0.1.0", "schema": 1}]
    target = DataFolder(tmp_path / "new")
    result = restore_archive(sealed, target, NOW, identity=IDENTITY, namespaces=[SAMPLE_SPACE])
    assert (result.extensions, result.warnings) == ((ArchivedExtension("sample", "0.1.0", 1),), ())
    assert _organizations(target) == 1
