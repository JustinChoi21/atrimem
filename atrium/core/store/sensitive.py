"""Which pages, tasks and events are sensitive (ADR-021 · REQ-018 · #121 · ADR-025 ⑥ · #243).

A page is sensitive when it is marked (`pages.sensitive`) or when any page above it is — retracted
pages included, so retracting a marked parent never uncovers what sits under it. A task is
sensitive by its own mark only. An event is sensitive when it is marked or its calendar is one of
the sensitive calendars (`sensitive_calendars` — an admin's setting), the way a page inherits its
ancestor's mark. People are never marked.

`sensitive_ids` gives the whole set in one recursive query; pages number in the hundreds, so a
request can afford it. Every check that needs "is this sensitive?" uses this set, so the write
rules (moves, purge) and the reads that leave sensitive items out (#122) agree. A read that must
not see them puts `leave_out` into its own query, so counts, cursors and ranks have no holes.
Activity does the same with `touching_commits` and `leave_out_seqs` (#123): a commit that touches
a hidden item is left out whole. `marked_roots` names the top of each sensitive subtree, which the
`atrium lint` check `sensitive_ref` lets a page that is not sensitive name (#125).
"""

import json
import sqlite3
from collections.abc import Collection

# Marked pages, then every page under one of them (UNION drops repeats, so a damaged tree that
# loops still ends), then marked tasks, then events marked or in a sensitive calendar.
_SENSITIVE_IDS = """
WITH RECURSIVE under_marked(id) AS (
  SELECT id FROM pages WHERE sensitive = 1
  UNION
  SELECT p.id FROM pages p JOIN under_marked m ON p.parent = m.id
)
SELECT id FROM under_marked
UNION ALL
SELECT id FROM tasks WHERE sensitive = 1
UNION ALL
SELECT id FROM events
WHERE sensitive = 1
   OR calendar IN (SELECT value FROM sensitive_calendars, json_each(sensitive_calendars.names))
"""


def sensitive_ids(conn: sqlite3.Connection) -> frozenset[str]:
    """Every sensitive page, task and event id, retracted ones included."""
    return frozenset(str(row[0]) for row in conn.execute(_SENSITIVE_IDS))


def sensitive_calendars(conn: sqlite3.Connection) -> tuple[str, ...]:
    """The calendar names whose events are sensitive, in name order."""
    row = conn.execute("SELECT names FROM sensitive_calendars WHERE id = 1").fetchone()
    names = [] if row is None else json.loads(str(row[0]))
    return tuple(sorted(str(name) for name in names))


def set_sensitive_calendars(conn: sqlite3.Connection, names: Collection[str]) -> None:
    """Replace the list (in the caller's transaction) — `event.set_sensitive_calendars` only."""
    conn.execute(
        "INSERT INTO sensitive_calendars (id, names) VALUES (1, ?) "
        "ON CONFLICT (id) DO UPDATE SET names = excluded.names",
        (json.dumps(sorted(names), ensure_ascii=False),),
    )


def marked_roots(conn: sqlite3.Connection, hidden: Collection[str]) -> frozenset[str]:
    """The marked pages no page above is sensitive for — the top of each sensitive subtree, which a
    page that is not sensitive may name (`atrium lint` `sensitive_ref` · #125). `hidden` is
    `sensitive_ids`."""
    rows = conn.execute("SELECT id, parent FROM pages WHERE sensitive = 1")
    return frozenset(str(r[0]) for r in rows if r[1] is None or str(r[1]) not in hidden)


def leave_out(column: str, hidden: Collection[str]) -> tuple[str, list[str]]:
    """A SQL condition keeping the rows whose `column` (a fixed column name, never user input) is
    none of `hidden`, and its parameters — `1` (every row) when nothing is hidden."""
    if not hidden:
        return "1", []
    ids = sorted(hidden)
    return f"{column} NOT IN ({', '.join('?' for _ in ids)})", ids


# The id a JSON text value names: the value itself, or what comes before its first dot — a page
# revision (`W-7.r3`) and a task note (`T-4.2`) belong to their page and task.
_ID_PART = (
    "CASE WHEN instr(j.atom, '.') > 0 THEN substr(j.atom, 1, instr(j.atom, '.') - 1) "
    "ELSE j.atom END"
)
_HIDDEN = "(SELECT value FROM json_each(?))"
# Commits whose summary names a hidden id, and commits with an event whose target is one or whose
# before / after values name one. `{column}` is a fixed column name. Only a value that could be an
# id is parsed: `instr` skips the JSON text that holds no string starting with one of the prefixes.
_NAMED_IN = (
    "SELECT x.seq FROM {table} AS x, json_tree(x.{column}) AS j "
    "WHERE x.seq BETWEEN ? AND ? AND ({maybe}) AND j.type = 'text' AND "
    + _ID_PART
    + " IN "
    + _HIDDEN
)
_TARGET_IN = f"SELECT seq FROM commit_events WHERE seq BETWEEN ? AND ? AND target IN {_HIDDEN}"
_ALL_SEQS = (1, 2**63 - 1)  # SQLite INTEGER range — every commit


def _named_in(table: str, column: str, prefixes: list[str]) -> tuple[str, list[str]]:
    maybe = " OR ".join(f"instr(x.{column}, ?) > 0" for _ in prefixes)
    sql = _NAMED_IN.format(table=table, column=column, maybe=maybe)
    return sql, [f'"{prefix}' for prefix in prefixes]


def touching_commits(
    conn: sqlite3.Connection, hidden: Collection[str], seq: int | None = None
) -> frozenset[int]:
    """The commits that touch one of `hidden` — an event targets it, or a summary or event value
    names it or a part of it — every one, or only `seq` when given (ADR-021 ⑧ · #123). One pass
    over the change log, so a caller that needs the set twice (a page and its `total`) reads it
    once."""
    if not hidden:
        return frozenset()
    ids = json.dumps(sorted(hidden))
    span = _ALL_SEQS if seq is None else (seq, seq)
    prefixes = sorted({object_id.partition("-")[0] + "-" for object_id in hidden})
    parts = [_TARGET_IN]
    params: list[object] = [*span, ids]
    for table, value in (
        ("commits", "summary"),
        ("commit_events", "before"),
        ("commit_events", "after"),
    ):
        sql, maybe = _named_in(table, value, prefixes)
        parts.append(sql)
        params += [*span, *maybe, ids]
    return frozenset(int(row[0]) for row in conn.execute(" UNION ".join(parts), params))


def leave_out_seqs(column: str, seqs: Collection[int]) -> tuple[str, list[str]]:
    """A SQL condition keeping the commits whose `seq` (`column`, a fixed column name) is none of
    `seqs`, and its parameter — `1` (every commit) when there are none."""
    if not seqs:
        return "1", []
    return f"{column} NOT IN (SELECT value FROM json_each(?))", [json.dumps(sorted(seqs))]


def live_children(conn: sqlite3.Connection, page_id: str) -> int:
    """How many pages that are not retracted sit directly under `page_id`."""
    row = conn.execute(
        "SELECT count(*) FROM pages WHERE parent = ? AND retracted = 0", (page_id,)
    ).fetchone()
    return int(row[0])
