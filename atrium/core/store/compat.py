"""Startup check: the SQLite library must support the search index (ADR-014 ④).

Search uses the FTS5 `trigram` tokenizer, which arrived in SQLite 3.34. The app and `atrium init`
run this check before touching the data folder and refuse to start with the reason when it fails.
"""

import sqlite3
from collections.abc import Callable

MIN_SQLITE_VERSION = (3, 34, 0)


class UnsupportedSQLiteError(RuntimeError):
    """The SQLite library cannot run Atrium. The message says why."""


def probe_trigram() -> bool:
    """Whether this SQLite build can create an FTS5 table with the trigram tokenizer."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE probe USING fts5(body, tokenize = 'trigram')")
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()
    return True


def _format_version(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


def check_sqlite(
    version: tuple[int, int, int] = sqlite3.sqlite_version_info,
    trigram_probe: Callable[[], bool] = probe_trigram,
) -> None:
    """Raise `UnsupportedSQLiteError` unless SQLite is new enough and has the trigram tokenizer."""
    if version < MIN_SQLITE_VERSION:
        raise UnsupportedSQLiteError(
            f"SQLite {_format_version(version)} is too old: Atrium needs "
            f"{_format_version(MIN_SQLITE_VERSION)} or newer for the FTS5 trigram search index. "
            "Use a Python build linked against a newer SQLite."
        )
    if not trigram_probe():
        raise UnsupportedSQLiteError(
            f"SQLite {_format_version(version)} has no FTS5 trigram tokenizer: Atrium's search "
            "index needs it. Use a Python build whose SQLite includes FTS5."
        )
