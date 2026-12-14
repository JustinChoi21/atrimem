"""The change log — `commits` and `commit_events` (ADR-002 ② · ARCHITECTURE §4.2).

Append-only: these functions only add rows and read them back. Masking event values on a purge is
the one exception and lives in atrium/core/store/purge.py (ADR-004). Only `atrium/core/service`
writes here.
"""

import json
import sqlite3
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace

from atrium.core.contracts.records import Commit, CommitEvent, JsonValue, Via
from atrium.core.store.sensitive import leave_out_seqs, touching_commits


@dataclass(frozen=True, slots=True)
class NewCommit:
    ts: str
    cmd: str
    action: str
    actor: str
    via: Via
    client: str | None
    summary: Mapping[str, JsonValue]
    undo_of: int | None = None


def _dump(value: Mapping[str, JsonValue] | None) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True)


def _load(text: str | None) -> dict[str, JsonValue] | None:
    if text is None:
        return None
    loaded = json.loads(text)
    return loaded if isinstance(loaded, dict) else {"value": loaded}


def insert_commit(conn: sqlite3.Connection, commit: NewCommit) -> int:
    """Add a commit row and return its `seq` (1, 2, 3, … without gaps — failed writes roll back)."""
    cursor = conn.execute(
        "INSERT INTO commits (ts, cmd, action, actor, via, client, undo_of, summary) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            commit.ts,
            commit.cmd,
            commit.action,
            commit.actor,
            commit.via.value,
            commit.client,
            commit.undo_of,
            _dump(commit.summary),
        ),
    )
    seq = cursor.lastrowid
    if seq is None:
        raise RuntimeError("commit insert returned no seq")
    return seq


def insert_event(conn: sqlite3.Connection, event: CommitEvent) -> None:
    conn.execute(
        "INSERT INTO commit_events (seq, n, type, target, ver, before, after) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            event.seq,
            event.n,
            event.type,
            event.target,
            event.ver,
            _dump(event.before),
            _dump(event.after),
        ),
    )


# An event's `before` · `after` (whole page bodies for a revision) — or neither, for a reader
# that wants only what an event touched (#218).
_EVENT_VALUES = {True: "before, after", False: "NULL, NULL"}


def _events(conn: sqlite3.Connection, seq: int, values: bool = True) -> tuple[CommitEvent, ...]:
    rows = conn.execute(
        f"SELECT seq, n, type, target, ver, {_EVENT_VALUES[values]} FROM commit_events "
        "WHERE seq = ? ORDER BY n",
        (seq,),
    )
    return tuple(
        CommitEvent(s, n, kind, target, ver, _load(before), _load(after))
        for s, n, kind, target, ver, before, after in rows
    )


_MAX_SEQ = 2**63 - 1  # SQLite INTEGER upper bound — "no earlier page"
_COMMIT_COLUMNS = (
    "seq, ts, cmd, action, actor, via, summary, client, undo_of, "
    "(SELECT u.seq FROM commits AS u WHERE u.undo_of = commits.seq ORDER BY u.seq LIMIT 1)"
)


def _head(row: tuple[object, ...]) -> Commit:
    """A commit row as it is, without its events."""
    seq, ts, cmd, action, actor, via, summary, client, undo_of, undone_by = row
    return Commit(
        seq=int(str(seq)),
        ts=str(ts),
        cmd=str(cmd),
        action=str(action),
        actor=str(actor),
        via=Via(str(via)),
        summary=str(summary),
        client=None if client is None else str(client),
        undo_of=None if undo_of is None else int(str(undo_of)),
        undone_by=None if undone_by is None else int(str(undone_by)),
    )


def _commit(conn: sqlite3.Connection, row: tuple[object, ...], values: bool = True) -> Commit:
    """A commit row with its events — their `before` · `after` left None unless `values`."""
    head = _head(row)
    return replace(head, events=_events(conn, head.seq, values))


def find_commit(conn: sqlite3.Connection, cmd: str) -> Commit | None:
    """The commit an earlier command with this idempotency key made, if any."""
    row = conn.execute(f"SELECT {_COMMIT_COLUMNS} FROM commits WHERE cmd = ?", (cmd,)).fetchone()
    return None if row is None else _commit(conn, row)


def get_commit(conn: sqlite3.Connection, seq: int, hidden: Collection[str] = ()) -> Commit | None:
    """One commit — None as well when it touches one of `hidden` (sensitive items a connection may
    not read — ADR-021 ⑧ · #123)."""
    if seq in touching_commits(conn, hidden, seq):
        return None
    row = conn.execute(f"SELECT {_COMMIT_COLUMNS} FROM commits WHERE seq = ?", (seq,)).fetchone()
    return None if row is None else _commit(conn, row)


@dataclass(frozen=True, slots=True)
class RoutineUpdates:
    """Updates a reader leaves out (Review — #155): an event of one of `event_types` on a row of
    `table` whose `kind` is now one of `kinds`, when the event does not set the kind itself (its
    `after` has no `kind` — the stored `commit_events.sets_kind`, 0018 · #195).
    A commit is left out only when every event in it is such an update."""

    table: str
    event_types: frozenset[str]
    kinds: frozenset[str]


def _routine_clause(routine: RoutineUpdates, after_seq: int | None) -> tuple[str, list[object]]:
    """Leaves out the commits whose events are all routine updates; a commit with no event or with
    any other event stays. One pass over the events newer than `after_seq`, grouped by commit —
    not a correlated look-up per commit. It reads the `sets_kind` flag the database stores with
    each event, never `after` (a whole page body), and the index `commit_events_routine` holds
    every column it needs, so the event rows themselves are not read (0018 · #195)."""
    routine_event = (
        "e.type IN (SELECT value FROM json_each(?)) AND e.sets_kind = 0 "
        f"AND e.target IN (SELECT id FROM {routine.table} "
        "WHERE kind IN (SELECT value FROM json_each(?)))"
    )
    clause = (
        "seq NOT IN (SELECT e.seq FROM commit_events e WHERE e.seq > ? "
        f"GROUP BY e.seq HAVING min({routine_event}) = 1)"
    )
    values: list[object] = [
        after_seq if after_seq is not None else 0,
        json.dumps(sorted(routine.event_types)),
        json.dumps(sorted(routine.kinds)),
    ]
    return clause, values


@dataclass(frozen=True, slots=True)
class CommitFilter:
    """Narrows the change log (REQ-070): who made a commit, through which path, what it touched
    and when. Every condition given must hold.

    `actor_prefix` is an id prefix (`P` people · `S` Systems); `target_prefix` keeps commits with an
    event on an object of that prefix (one type); `since` · `until` bound `ts` (UTC ISO strings,
    `until` exclusive); `after_seq` keeps commits newer than a seq; `text` matches the summary.
    `left_out` drops those commit seqs — the ones touching sensitive items a connection may not
    read (`sensitive.touching_commits` — ADR-021 ⑧ · #123), in the query, so `total` and the pages
    have no holes. `routine` leaves out commits made only of routine updates (`RoutineUpdates` —
    Review, #155), in the query as well.
    """

    actor: str | None = None
    via: Via | None = None
    target: str | None = None
    actor_prefix: str | None = None
    target_prefix: str | None = None
    since: str | None = None
    until: str | None = None
    after_seq: int | None = None
    text: str | None = None
    left_out: frozenset[int] = frozenset()
    routine: RoutineUpdates | None = None
    exclude_client: str | None = None  # leaves out one client's commits — e.g. a sync bridge's


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _where(only: CommitFilter) -> tuple[list[str], list[object]]:
    where: list[str] = []
    params: list[object] = []
    simple = (
        ("actor = ?", only.actor),
        ("via = ?", None if only.via is None else only.via.value),
        ("seq IN (SELECT seq FROM commit_events WHERE target = ?)", only.target),
        ("ts >= ?", only.since),
        ("ts < ?", only.until),
        ("seq > ?", only.after_seq),
    )
    for clause, value in simple:
        if value is not None:
            where.append(clause)
            params.append(value)
    if only.actor_prefix is not None:
        where.append("actor LIKE ? ESCAPE '\\'")
        params.append(f"{_escape_like(only.actor_prefix)}-%")
    if only.target_prefix is not None:
        where.append("seq IN (SELECT seq FROM commit_events WHERE target LIKE ? ESCAPE '\\')")
        params.append(f"{_escape_like(only.target_prefix)}-%")
    if only.exclude_client is not None:
        where.append("(client IS NULL OR client != ?)")
        params.append(only.exclude_client)
    if only.text:
        where.append("summary LIKE ? ESCAPE '\\'")
        params.append(f"%{_escape_like(only.text)}%")
    if only.left_out:
        kept, values = leave_out_seqs("seq", only.left_out)
        where.append(kept)
        params += values
    if only.routine is not None and only.routine.event_types and only.routine.kinds:
        routine, routine_values = _routine_clause(only.routine, only.after_seq)
        where.append(routine)
        params += routine_values
    return where, params


def recent_commits(
    conn: sqlite3.Connection,
    limit: int,
    before_seq: int | None,
    only: CommitFilter | None = None,
    offset: int = 0,
    values: bool = True,
) -> list[Commit]:
    """Newest first; `before_seq` continues an earlier page, `offset` skips that many matches.
    Without `values` the events say what they touched but carry no `before` · `after` (#218)."""
    where, params = _where(only or CommitFilter())
    where.insert(0, "seq < ?")
    params.insert(0, before_seq if before_seq is not None else _MAX_SEQ)
    rows = conn.execute(
        f"SELECT {_COMMIT_COLUMNS} FROM commits WHERE {' AND '.join(where)} "
        "ORDER BY seq DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    return [_commit(conn, row, values) for row in rows]


def latest_commits(
    conn: sqlite3.Connection, targets: Collection[str], left_out: Collection[int] = ()
) -> dict[str, Commit]:
    """The newest commit touching each of `targets` — the first of `recent_commits` with that
    `target` — for any number of targets in two queries (#218). The newest seq per target comes
    from the index `commit_events_target (target, seq)` alone; the commits carry no events.
    `left_out` drops commit seqs as `CommitFilter.left_out` does."""
    wanted = sorted(set(targets))
    if not wanted:
        return {}
    kept, values = leave_out_seqs("seq", left_out)
    rows = conn.execute(
        f"SELECT target, max(seq) FROM commit_events WHERE target IN ({_marks(wanted)}) "
        f"AND {kept} GROUP BY target",
        (*wanted, *values),
    ).fetchall()
    newest = {str(target): int(seq) for target, seq in rows}
    seqs = sorted(set(newest.values()))
    if not seqs:
        return {}
    found = conn.execute(
        f"SELECT {_COMMIT_COLUMNS} FROM commits WHERE seq IN ({_marks(seqs)})", seqs
    ).fetchall()
    commits = {c.seq: c for c in (_head(row) for row in found)}
    return {target: commits[seq] for target, seq in newest.items() if seq in commits}


def _marks(values: Collection[object]) -> str:
    return ", ".join("?" for _ in values)


def count_commits(conn: sqlite3.Connection, only: CommitFilter | None = None) -> int:
    where, params = _where(only or CommitFilter())
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    return int(conn.execute(f"SELECT count(*) FROM commits{clause}", params).fetchone()[0])


def commit_count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM commits").fetchone()[0])
