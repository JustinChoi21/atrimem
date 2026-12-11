"""Data folder layout (ARCHITECTURE §3 · ADR-017 ①) — one workspace, one folder.

Both `atrium/core/config` (which creates the folder) and `atrium/core/store` (which backs it up)
need the same paths, so the layout is a contract. Creating and securing the folder is
`atrium/core/config`'s job.
"""

from dataclasses import dataclass
from pathlib import Path

DB_NAME = "atrium.sqlite"
CONFIG_DIR = "config"
SKINS_DIR = "skins"
SECRETS_DIR = "secrets"
BACKUPS_DIR = "backups"
# Import bundles waiting to be previewed or applied (`imports/<batch>/` — ADR-019). Not archived:
# a bundle is made again from its source.
IMPORTS_DIR = "imports"
# Folders that travel inside a backup archive next to the database snapshot (REQ-084).
ARCHIVED_DIRS = (CONFIG_DIR, SECRETS_DIR, SKINS_DIR)
SECRETS_DIR_MODE = 0o700
SECRET_FILE_MODE = 0o600
# The database, its WAL/SHM side files and every snapshot hold credential hashes — owner only.
DB_FILE_MODE = 0o600
DB_SIDE_SUFFIXES = ("-wal", "-shm")


@dataclass(frozen=True, slots=True)
class DataFolder:
    root: Path

    @property
    def db(self) -> Path:
        return self.root / DB_NAME

    @property
    def config_dir(self) -> Path:
        return self.root / CONFIG_DIR

    @property
    def config_file(self) -> Path:
        return self.config_dir / "atrium.toml"

    @property
    def branding_dir(self) -> Path:
        return self.config_dir / "branding"

    @property
    def skins_dir(self) -> Path:
        return self.root / SKINS_DIR

    @property
    def secrets_dir(self) -> Path:
        return self.root / SECRETS_DIR

    @property
    def session_key(self) -> Path:
        return self.secrets_dir / "session_key"

    @property
    def backups_dir(self) -> Path:
        return self.root / BACKUPS_DIR

    @property
    def imports_dir(self) -> Path:
        return self.root / IMPORTS_DIR
