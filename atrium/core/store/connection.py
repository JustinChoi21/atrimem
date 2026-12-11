"""Opening the canonical database (ADR-002 ①): WAL, foreign keys, busy timeout, owner-only files."""

import os
import sqlite3
from pathlib import Path

from atrium.core.contracts.datafolder import DB_FILE_MODE, DB_SIDE_SUFFIXES
from atrium.core.store.compat import check_sqlite

BUSY_TIMEOUT_MS = 5000


class StoreError(RuntimeError):
    """The database could not be opened in the required mode."""


def _create_private(path: Path) -> None:
    """Create an empty database file readable by the owner only, unless it already exists.

    SQLite gives the `-wal` and `-shm` files the main file's permissions, so creating the main file
    as 0600 before SQLite touches it keeps the side files private too.
    """
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, DB_FILE_MODE)
    except FileExistsError:
        return
    os.close(fd)


def _tighten(path: Path) -> None:
    """Narrow the database and its side files back to 0600 — a umask or a copy may widen them."""
    for candidate in (path, *(Path(f"{path}{suffix}") for suffix in DB_SIDE_SUFFIXES)):
        if candidate.exists():
            os.chmod(candidate, DB_FILE_MODE)


def open_db(path: Path, any_thread: bool = False) -> sqlite3.Connection:
    """Open (or create) the database with Atrium's connection settings.

    The connection is in autocommit mode (`isolation_level=None`): callers open transactions
    explicitly with `BEGIN IMMEDIATE` (ADR-003 ②). The database file and its WAL/SHM files are
    owner-only (0600) because they hold credential hashes.

    `any_thread` lets the console's connection be used from the thread that runs the ASGI app,
    which is not always the one that opened it; the console runs one worker, so calls never overlap.
    """
    check_sqlite()
    _create_private(path)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=not any_thread)
    try:
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA foreign_keys = ON")
        mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise StoreError(f"could not switch {path} to WAL journal mode (got {mode!r})")
        _tighten(path)
    except BaseException:
        conn.close()
        raise
    return conn
