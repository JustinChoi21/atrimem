"""Consistent single-file database snapshots with `VACUUM INTO` (ADR-002 ⑤)."""

import os
import sqlite3
import tempfile
from pathlib import Path

from atrium.core.contracts.datafolder import DB_FILE_MODE


def snapshot(conn: sqlite3.Connection, dest: Path) -> Path:
    """Write a consistent copy of the database to `dest`, replacing any file already there.

    The copy is made in a temporary folder next to `dest` and moved into place, so a crash never
    leaves a half-written `dest` and the temporary folder is always cleaned up.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=dest.parent) as tmp:
        staged = Path(tmp) / dest.name
        conn.execute("VACUUM INTO ?", (str(staged),))
        os.chmod(staged, DB_FILE_MODE)
        os.replace(staged, dest)
    return dest
