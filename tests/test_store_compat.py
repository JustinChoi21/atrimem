"""SQLite startup check (ADR-014 ④): too old or no trigram → refuse with the reason."""

import pytest

from atrium.core.store.compat import UnsupportedSQLiteError, check_sqlite, probe_trigram


def test_this_runtime_supports_atrium() -> None:
    assert probe_trigram()
    check_sqlite()


def test_sqlite_older_than_3_34_is_refused_with_the_reason() -> None:
    with pytest.raises(UnsupportedSQLiteError, match=r"3\.33\.0 is too old.*3\.34\.0"):
        check_sqlite(version=(3, 33, 0), trigram_probe=lambda: True)


def test_sqlite_without_trigram_is_refused_with_the_reason() -> None:
    with pytest.raises(UnsupportedSQLiteError, match="no FTS5 trigram tokenizer"):
        check_sqlite(version=(3, 45, 1), trigram_probe=lambda: False)


def test_exactly_3_34_with_trigram_passes() -> None:
    check_sqlite(version=(3, 34, 0), trigram_probe=lambda: True)
