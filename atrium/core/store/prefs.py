"""Per-member state that is not company data — `user_prefs` (ARCHITECTURE §4.4 · REQ-074).

Values here (the Review "seen up to" mark, …) are the member's own screen state: they are not
recorded in the change log and do not go through the write function.
"""

import sqlite3


def get_pref(conn: sqlite3.Connection, person_id: str, key: str) -> str | None:
    row = conn.execute(
        "SELECT value FROM user_prefs WHERE person_id = ? AND key = ?", (person_id, key)
    ).fetchone()
    return None if row is None else str(row[0])


def set_pref(conn: sqlite3.Connection, person_id: str, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO user_prefs (person_id, key, value) VALUES (?, ?, ?) "
        "ON CONFLICT (person_id, key) DO UPDATE SET value = excluded.value",
        (person_id, key, value),
    )
