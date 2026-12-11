"""Creating the data folder (ARCHITECTURE §3): folders, private secrets, the session key."""

import os
import secrets
import shutil
from pathlib import Path

from atrium.core.contracts.datafolder import SECRET_FILE_MODE, SECRETS_DIR_MODE, DataFolder

EXAMPLE_CONFIG = Path(__file__).resolve().parent / "atrium.example.toml"
SESSION_KEY_BYTES = 32


def _write_secret(path: Path, content: str) -> None:
    """Create a secret file readable by the owner only; never overwrite an existing one."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, SECRET_FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(path, SECRET_FILE_MODE)  # the umask may have narrowed or widened os.open's mode


def prepare_data_folder(folder: DataFolder) -> list[Path]:
    """Create whatever is missing; leave what exists. Returns the paths it created.

    Existing secrets are kept (a new session key would log everyone out), but their permissions
    are tightened back to 0700/0600 every time.
    """
    created: list[Path] = []
    for directory in (folder.root, folder.config_dir, folder.skins_dir, folder.backups_dir):
        if not directory.is_dir():
            directory.mkdir(parents=True)
            created.append(directory)
    if not folder.secrets_dir.is_dir():
        folder.secrets_dir.mkdir(mode=SECRETS_DIR_MODE)
        created.append(folder.secrets_dir)
    os.chmod(folder.secrets_dir, SECRETS_DIR_MODE)
    if not folder.session_key.exists():
        _write_secret(folder.session_key, secrets.token_hex(SESSION_KEY_BYTES) + "\n")
        created.append(folder.session_key)
    for path in folder.secrets_dir.iterdir():
        if path.is_file():
            os.chmod(path, SECRET_FILE_MODE)
    return created


def write_example_config(folder: DataFolder) -> bool:
    """Copy the synthetic example config into place unless a config already exists."""
    if folder.config_file.exists():
        return False
    folder.config_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(EXAMPLE_CONFIG, folder.config_file)
    return True
