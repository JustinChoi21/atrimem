"""`atrium init` · `backup` · `restore` end to end on a synthetic data folder."""

import sqlite3
from pathlib import Path

import pytest

import atrium.cli.main as cli
from atrium.core.store.compat import UnsupportedSQLiteError
from atrium.core.store.migrate import code_version

pytestmark = pytest.mark.integration


def _run(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), *args])


def test_init_creates_a_ready_workspace_and_is_repeatable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    assert _run(data, "init") == 0
    assert "ready: Example Co" in capsys.readouterr().out
    conn = sqlite3.connect(data / "atrium.sqlite")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == code_version()
    conn.close()
    assert (data / "config" / "atrium.toml").is_file()
    assert (data / "secrets" / "session_key").is_file()
    assert _run(data, "init") == 0
    assert f"schema version {code_version()} -> {code_version()}" in capsys.readouterr().out


def test_init_refuses_to_start_on_unsupported_sqlite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse() -> None:
        raise UnsupportedSQLiteError("SQLite 3.31.1 is too old")

    monkeypatch.setattr(cli, "check_sqlite", refuse)
    assert _run(tmp_path / "data", "init") == cli.EXIT_FAILED
    assert "SQLite 3.31.1 is too old" in capsys.readouterr().err
    assert not (tmp_path / "data").exists()


def test_init_refuses_an_invalid_config_and_names_the_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    (data / "config").mkdir(parents=True)
    (data / "config" / "atrium.toml").write_text("[company]\n", encoding="utf-8")
    assert _run(data, "init") == cli.EXIT_FAILED
    assert "company.name: is required" in capsys.readouterr().err
    assert not (data / "atrium.sqlite").exists()


def test_backup_then_restore_moves_a_workspace(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    assert _run(old, "init") == 0
    assert _run(old, "backup") == 0
    archives = sorted((old / "backups").glob("atrium-*.tar.gz"))
    assert len(archives) == 1
    assert _run(new, "restore", str(archives[0])) == 0
    assert (new / "secrets" / "session_key").read_bytes() == (
        old / "secrets" / "session_key"
    ).read_bytes()
    assert _run(new, "restore", str(archives[0])) == cli.EXIT_FAILED
    assert "--force" in capsys.readouterr().err
    assert _run(new, "restore", str(archives[0]), "--force") == 0
