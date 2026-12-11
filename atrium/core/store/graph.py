"""Whole-store reads for the memory map (`graph.overview` · #159) — one query per question.

The map reads every live page, task and person at once, so each question here is one query over a
whole table instead of one per object: live rows of one type, live links, revision counts and the
newest revision times, and the last `via=mcp` commit per object. Only `atrium/core/service` calls
these. Nothing here is filtered for sensitive items — the caller decides what to show.
"""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from atrium.core.contracts.records import Via
from atrium.core.store.entities import ident

_COMMON_COLUMNS = ("id", "created_at", "updated_at")


@dataclass(frozen=True, slots=True)
class LiveLink:
    from_id: str
    rel: str
    to_id: str
    created_seq: int


def live_rows(
    conn: sqlite3.Connection, table: str, title_column: str, extra: Sequence[str] = ()
) -> list[dict[str, object]]:
    """Every row of `table` that is not retracted: `id` · `title` (from `title_column`) ·
    `created_at` · `updated_at` and the `extra` columns, by id."""
    names = [*_COMMON_COLUMNS, *extra]
    columns = ", ".join([*(ident(n) for n in names), ident(title_column)])
    rows = conn.execute(f"SELECT {columns} FROM {ident(table)} WHERE retracted = 0 ORDER BY id")
    return [dict(zip([*names, "title"], row, strict=True)) for row in rows]


def live_links(conn: sqlite3.Connection) -> list[LiveLink]:
    """Every live link (`removed_seq IS NULL`), oldest first — ties in relation and id order."""
    rows = conn.execute(
        "SELECT from_id, rel, to_id, created_seq FROM links WHERE removed_seq IS NULL "
        "ORDER BY created_seq, rel, from_id, to_id"
    )
    return [LiveLink(str(f), str(r), str(t), int(s)) for f, r, t, s in rows]


def revision_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """How many revisions each page has."""
    rows = conn.execute("SELECT page_id, count(*) FROM page_revisions GROUP BY page_id")
    return {str(page_id): int(count) for page_id, count in rows}


def recent_revision_times(conn: sqlite3.Connection, keep: int) -> dict[str, list[str]]:
    """The `at` of each page's newest `keep` revisions, newest first."""
    rows = conn.execute(
        "SELECT page_id, at FROM (SELECT page_id, at, n, row_number() OVER "
        "(PARTITION BY page_id ORDER BY n DESC) AS place FROM page_revisions) "
        "WHERE place <= ? ORDER BY page_id, n DESC",
        (keep,),
    )
    found: dict[str, list[str]] = {}
    for page_id, at in rows:
        found.setdefault(str(page_id), []).append(str(at))
    return found


def agent_touches(conn: sqlite3.Connection, since: str) -> dict[str, str]:
    """For each object a `via=mcp` commit at or after `since` touched (an event's `target`), the
    time of the latest such commit."""
    rows = conn.execute(
        "SELECT e.target, max(c.ts) FROM commits AS c JOIN commit_events AS e ON e.seq = c.seq "
        "WHERE c.via = ? AND c.ts >= ? GROUP BY e.target",
        (Via.MCP.value, since),
    )
    return {str(target): str(ts) for target, ts in rows}
