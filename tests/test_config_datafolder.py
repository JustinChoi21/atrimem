"""Data folder creation (ARCHITECTURE §3): private secrets and a stable session key."""

import os
import stat
from pathlib import Path

import pytest

from atrium.core.config.datafolder import prepare_data_folder, write_example_config
from atrium.core.contracts import DataFolder


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_new_folder_gets_layout_private_secrets_and_a_session_key(tmp_path: Path) -> None:
    folder = DataFolder(tmp_path / "data")
    created = prepare_data_folder(folder)
    assert folder.session_key in created
    for directory in (folder.config_dir, folder.skins_dir, folder.backups_dir):
        assert directory.is_dir()
    assert _mode(folder.secrets_dir) == 0o700
    assert _mode(folder.session_key) == 0o600
    assert len(folder.session_key.read_text(encoding="utf-8").strip()) == 64


def test_session_key_survives_a_second_run(tmp_path: Path) -> None:
    folder = DataFolder(tmp_path / "data")
    prepare_data_folder(folder)
    key = folder.session_key.read_text(encoding="utf-8")
    assert prepare_data_folder(folder) == []
    assert folder.session_key.read_text(encoding="utf-8") == key


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_loosened_secret_permissions_are_tightened_again(tmp_path: Path) -> None:
    folder = DataFolder(tmp_path / "data")
    prepare_data_folder(folder)
    os.chmod(folder.secrets_dir, 0o755)
    os.chmod(folder.session_key, 0o644)
    prepare_data_folder(folder)
    assert _mode(folder.secrets_dir) == 0o700
    assert _mode(folder.session_key) == 0o600


def test_example_config_is_written_once_and_never_overwrites(tmp_path: Path) -> None:
    folder = DataFolder(tmp_path / "data")
    assert write_example_config(folder)
    folder.config_file.write_text("# edited\n", encoding="utf-8")
    assert not write_example_config(folder)
    assert folder.config_file.read_text(encoding="utf-8") == "# edited\n"
