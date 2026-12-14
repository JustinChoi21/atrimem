"""The bridge's own state: one SQLite file in its folder (ADR-024 ⑩). No secrets live here.

- `pairs` — kind `event`: task id ↔ event id and the values last synced (title · priority · due ·
  status).
- `gtask_pairs` — kind `gtask` (ADR-025 ④): task id ↔ (list id, Google task id), the values last
  synced and Google's `updated` last seen. A separate table rather than a `kind` column on `pairs`,
  so an older bridge still reads a state file this one wrote.
- `gtask_lists` — each Google task list's id, title and change cursor (the newest `updated` seen).
- `gtask_released` — Google tasks the bridge let go of without deleting (their task was marked
  sensitive): a later change there does not come back as a new task.
- `event_copies` (ADR-025 ③ · issue 245): each Google event read from the calendars ↔ its Atrium
  copy `C-<n>`, the copy's `ver`, Google's `etag` last written and the series it belongs to — so a
  full re-read (after a 410) updates copies instead of making second ones.
- `meta` — the calendar id, Google's `syncToken`, the Atrium activity cursors and the run record
  (last success, last error); after `retire-calendar`, the retired calendar and when.

This is not Atrium's database: the bridge never opens that (ADR-024 ①).
"""

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from integrations.gcal_sync.model import GtaskPair, Pair, TaskValues, Values

STATE_FILE = "state.sqlite"
FILE_MODE = 0o600
_SCHEMA = """
CREATE TABLE IF NOT EXISTS pairs (
    task_id  TEXT PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    title    TEXT NOT NULL,
    priority TEXT NOT NULL,
    due      TEXT NOT NULL,
    status   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS gtask_pairs (
    task_id     TEXT PRIMARY KEY,
    gtask_id    TEXT NOT NULL UNIQUE,
    list_id     TEXT NOT NULL,
    title       TEXT NOT NULL,
    priority    TEXT NOT NULL,
    due         TEXT,
    done        INTEGER NOT NULL,
    description TEXT NOT NULL,
    list        TEXT NOT NULL,
    seen        TEXT NOT NULL,
    readonly    INTEGER NOT NULL DEFAULT 0,
    noted       TEXT NOT NULL DEFAULT '',
    from_google INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS gtask_lists (
    list_id TEXT PRIMARY KEY,
    title   TEXT NOT NULL,
    since   TEXT
);
CREATE TABLE IF NOT EXISTS event_copies (
    google_key   TEXT PRIMARY KEY,
    event_id     TEXT NOT NULL UNIQUE,
    ver          INTEGER NOT NULL,
    etag         TEXT NOT NULL,
    series       TEXT NOT NULL DEFAULT '',
    calendar_key TEXT NOT NULL,
    cancelled    INTEGER NOT NULL DEFAULT 0,
    start        TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS gtask_released (
    gtask_id TEXT PRIMARY KEY,
    list_id  TEXT NOT NULL
);
"""
CALENDAR_ID = "calendar_id"
SYNC_TOKEN = "sync_token"
ACTIVITY_TS = "activity_ts"
ACTIVITY_SEQ = "activity_seq"
LAST_SUCCESS = "last_success"
LAST_ERROR = "last_error"
LAST_ERROR_AT = "last_error_at"
STOP_NOTICE = "stop_notice"  # the reason a stop notice was already sent for (ADR-024 ⑪)
GTASKS_ACTIVITY_TS = "gtasks_activity_ts"  # the Google Tasks sync's own Atrium cursor
GTASKS_ACTIVITY_SEQ = "gtasks_activity_seq"
GTASKS_FULL_AT = "gtasks_full_at"  # the last full check of every Google task (once a day)
GTASKS_META = (GTASKS_ACTIVITY_TS, GTASKS_ACTIVITY_SEQ, GTASKS_FULL_AT)
RETIRING_CALENDAR = "retiring_calendar"  # the calendar `retire-calendar` still has to delete
CALENDAR_RETIRED_AT = "calendar_retired_at"
CALENDAR_META = (CALENDAR_ID, SYNC_TOKEN, ACTIVITY_TS, ACTIVITY_SEQ)


@dataclass(frozen=True, slots=True)
class ListMark:
    """A Google task list as the bridge last saw it: its title and its change cursor."""

    title: str
    since: datetime | None


def _gtask_pair(row: sqlite3.Row) -> GtaskPair:
    due = date.fromisoformat(row["due"]) if row["due"] else None
    synced = TaskValues(
        row["title"], row["priority"], due, bool(row["done"]), row["description"], row["list"]
    )
    return GtaskPair(
        row["task_id"],
        row["gtask_id"],
        row["list_id"],
        synced,
        datetime.fromisoformat(row["seen"]),
        bool(row["readonly"]),
        row["noted"],
        bool(row["from_google"]),
    )


def _pair(row: sqlite3.Row) -> Pair:
    synced = Values(row["title"], row["priority"], date.fromisoformat(row["due"]), row["status"])
    return Pair(row["task_id"], row["event_id"], synced)


@dataclass(frozen=True, slots=True)
class EventCopy:
    """One Google event's Atrium copy (issue 245)."""

    google_key: str
    event_id: str
    ver: int
    etag: str
    calendar_key: str
    series: str = ""
    cancelled: bool = False
    start: str = ""  # the copy's `start` (UTC ISO) — which copies a series window covers


def _copy(row: sqlite3.Row) -> EventCopy:
    return EventCopy(
        str(row["google_key"]),
        str(row["event_id"]),
        int(row["ver"]),
        str(row["etag"]),
        str(row["calendar_key"]),
        str(row["series"]),
        bool(row["cancelled"]),
        str(row["start"]),
    )


class StateStore:
    """Pairs and cursors. Each write commits at once, so a cycle that stops half way keeps the
    pairs it already made."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        path.chmod(FILE_MODE)

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._conn:
            yield self._conn

    def get(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def put(self, key: str, value: str | None) -> None:
        with self._write() as conn:
            if value is None:
                conn.execute("DELETE FROM meta WHERE key = ?", (key,))
            else:
                conn.execute(
                    "INSERT INTO meta (key, value) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )

    def event_copy(self, google_key: str) -> EventCopy | None:
        row = self._conn.execute(
            "SELECT * FROM event_copies WHERE google_key = ?", (google_key,)
        ).fetchone()
        return None if row is None else _copy(row)

    def series_copies(self, calendar_key: str, series: str) -> list[EventCopy]:
        rows = self._conn.execute(
            "SELECT * FROM event_copies WHERE calendar_key = ? AND series = ? ORDER BY google_key",
            (calendar_key, series),
        )
        return [_copy(row) for row in rows]

    def series_of(self, calendar_key: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT series FROM event_copies WHERE calendar_key = ? AND series != ''"
            " ORDER BY series",
            (calendar_key,),
        )
        return [str(row[0]) for row in rows]

    def save_copy(self, copy: EventCopy) -> None:
        with self._write() as conn:
            conn.execute(
                "INSERT INTO event_copies"
                " (google_key, event_id, ver, etag, series, calendar_key, cancelled, start)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(google_key) DO UPDATE SET"
                " event_id = excluded.event_id, ver = excluded.ver, etag = excluded.etag,"
                " series = excluded.series, calendar_key = excluded.calendar_key,"
                " cancelled = excluded.cancelled, start = excluded.start",
                (
                    copy.google_key,
                    copy.event_id,
                    copy.ver,
                    copy.etag,
                    copy.series,
                    copy.calendar_key,
                    int(copy.cancelled),
                    copy.start,
                ),
            )

    def copy_count(self) -> int:
        return int(self._conn.execute("SELECT count(*) FROM event_copies").fetchone()[0])

    def pair_of_task(self, task_id: str) -> Pair | None:
        row = self._conn.execute("SELECT * FROM pairs WHERE task_id = ?", (task_id,)).fetchone()
        return None if row is None else _pair(row)

    def pair_of_event(self, event_id: str) -> Pair | None:
        row = self._conn.execute("SELECT * FROM pairs WHERE event_id = ?", (event_id,)).fetchone()
        return None if row is None else _pair(row)

    def pairs(self) -> list[Pair]:
        return [_pair(r) for r in self._conn.execute("SELECT * FROM pairs ORDER BY task_id")]

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM pairs").fetchone()[0])

    def save(self, pair: Pair) -> None:
        v = pair.synced
        with self._write() as conn:
            conn.execute(
                "DELETE FROM pairs WHERE event_id = ? AND task_id != ?",
                (pair.event_id, pair.task_id),
            )
            conn.execute(
                "INSERT INTO pairs (task_id, event_id, title, priority, due, status)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(task_id) DO UPDATE SET"
                " event_id = excluded.event_id, title = excluded.title,"
                " priority = excluded.priority, due = excluded.due, status = excluded.status",
                (pair.task_id, pair.event_id, v.title, v.priority, v.due.isoformat(), v.status),
            )

    def forget(self, task_id: str) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM pairs WHERE task_id = ?", (task_id,))

    def forget_all(self) -> int:
        """Forget every pair and cursor but keep the run record (`unlink`)."""
        keys = (CALENDAR_ID, SYNC_TOKEN, ACTIVITY_TS, ACTIVITY_SEQ, STOP_NOTICE, *GTASKS_META)
        with self._write() as conn:
            gone = conn.execute("DELETE FROM pairs").rowcount
            gone += conn.execute("DELETE FROM gtask_pairs").rowcount
            conn.execute("DELETE FROM gtask_lists")
            conn.execute("DELETE FROM gtask_released")
            conn.execute(f"DELETE FROM meta WHERE key IN ({', '.join('?' * len(keys))})", keys)
        return gone

    def retire_calendar(self, delete_later: str | None) -> int:
        """Forget every calendar pair and the calendar's link and cursors in one transaction
        (`retire-calendar`, ADR-025 ⑨): nothing left can mark a task done when the calendar's
        events disappear. `delete_later` is the calendar still to delete in Google."""
        keys = CALENDAR_META
        with self._write() as conn:
            gone = conn.execute("DELETE FROM pairs").rowcount
            conn.execute(f"DELETE FROM meta WHERE key IN ({', '.join('?' * len(keys))})", keys)
            if delete_later:
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    (RETIRING_CALENDAR, delete_later),
                )
        return int(gone)

    # --- Google Tasks (ADR-025 ④) ---------------------------------------------------------

    def gtask_pair(self, task_id: str) -> GtaskPair | None:
        row = self._conn.execute(
            "SELECT * FROM gtask_pairs WHERE task_id = ?", (task_id,)
        ).fetchone()
        return None if row is None else _gtask_pair(row)

    def gtask_pairs(self) -> list[GtaskPair]:
        rows = self._conn.execute("SELECT * FROM gtask_pairs ORDER BY task_id")
        return [_gtask_pair(r) for r in rows]

    def gtask_count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM gtask_pairs").fetchone()[0])

    def save_gtask(self, pair: GtaskPair) -> None:
        v = pair.synced
        due = v.due.isoformat() if v.due else None
        values: tuple[str | int | None, ...] = (pair.task_id, pair.gtask_id, pair.list_id)
        values += (v.title, v.priority, due, int(v.done), v.description, v.list)
        values += (pair.seen.isoformat(), int(pair.readonly), pair.noted, int(pair.from_google))
        with self._write() as conn:
            conn.execute(
                "DELETE FROM gtask_pairs WHERE gtask_id = ? AND task_id != ?",
                (pair.gtask_id, pair.task_id),
            )
            conn.execute(
                "INSERT OR REPLACE INTO gtask_pairs (task_id, gtask_id, list_id, title, priority,"
                " due, done, description, list, seen, readonly, noted, from_google)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                values,
            )
            conn.execute("DELETE FROM gtask_released WHERE gtask_id = ?", (pair.gtask_id,))

    def forget_gtask(self, task_id: str) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM gtask_pairs WHERE task_id = ?", (task_id,))

    def gtask_lists(self) -> dict[str, ListMark]:
        rows = self._conn.execute("SELECT * FROM gtask_lists")
        return {
            r["list_id"]: ListMark(
                r["title"], datetime.fromisoformat(r["since"]) if r["since"] else None
            )
            for r in rows
        }

    def save_gtask_lists(self, marks: Mapping[str, ListMark]) -> None:
        """Replace the lists with `marks` (a list gone from Google is gone here too)."""
        rows = [(k, m.title, m.since.isoformat() if m.since else None) for k, m in marks.items()]
        with self._write() as conn:
            conn.execute("DELETE FROM gtask_lists")
            conn.executemany("INSERT INTO gtask_lists VALUES (?, ?, ?)", rows)

    def released(self) -> dict[str, str]:
        """Google task id → list id of the Google tasks the bridge let go of."""
        rows = self._conn.execute("SELECT gtask_id, list_id FROM gtask_released")
        return {r["gtask_id"]: r["list_id"] for r in rows}

    def release(self, gtask_id: str, list_id: str) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM gtask_pairs WHERE gtask_id = ?", (gtask_id,))
            conn.execute("INSERT OR REPLACE INTO gtask_released VALUES (?, ?)", (gtask_id, list_id))

    def unrelease(self, gtask_id: str) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM gtask_released WHERE gtask_id = ?", (gtask_id,))
