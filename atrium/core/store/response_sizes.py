"""MCP answer sizes (#98) — written while `[metrics] mcp_response_sizes` is on, read by lint.

A row is a measurement, not a change to workspace data: it goes straight into
`mcp_response_sizes`, outside the write function, so it makes no commit, no activity entry and no
search row. Rows are kept (ADR-004). A row that cannot be written is logged and dropped — the tool
call it measures has already been answered and is never failed by it. The write never waits for a
lock another process holds (`atrium import apply` · `index --write` · `lint --write`): the console
runs on one event loop, so waiting would hold up every MCP call; the row is dropped instead.
"""

import logging
import sqlite3

from atrium.core.contracts.metrics import McpResponseSize

OK = "ok"
ERROR = "error"
LOGGER = logging.getLogger("atrium.metrics")
NO_WAIT_MS = 0  # busy timeout while a row is written: give up at once when the database is locked
_COLUMNS = "at, tool, target, client, size, truncated, outcome, args"  # args: 0017 (#183)


def record_size(conn: sqlite3.Connection, row: McpResponseSize) -> None:
    """Add one row in its own statement (the connection is in autocommit mode)."""
    conn.execute(
        f"INSERT INTO mcp_response_sizes ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            row.at,
            row.tool,
            row.target,
            row.client,
            row.size,  # None: the call ended without an answer
            int(row.truncated),
            OK if row.ok else ERROR,
            row.args,  # None: not summarized
        ),
    )


def sizes_since(conn: sqlite3.Connection, since: str) -> list[McpResponseSize]:
    """Every row at or after `since` (UTC ISO-8601 with `Z`), in the order they were written."""
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM mcp_response_sizes WHERE at >= ? ORDER BY at, id", (since,)
    )
    return [
        McpResponseSize(
            at=str(r[0]),
            tool=str(r[1]),
            target=None if r[2] is None else str(r[2]),
            client=str(r[3]),
            size=None if r[4] is None else int(r[4]),
            truncated=bool(r[5]),
            ok=r[6] == OK,
            args=None if r[7] is None else str(r[7]),
        )
        for r in rows
    ]


class ResponseSizeLog:
    """The recorder `atrium/app/mcp/tools.py` calls after each answer. Never raises on a store
    problem."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def __call__(self, row: McpResponseSize) -> None:
        try:
            if self.conn.in_transaction:  # never join a write that is still open
                LOGGER.warning("MCP response size not recorded (%s): a write is open", row.tool)
                return
            self._write(row)
        except sqlite3.Error as exc:  # a closed connection, a missing table, a locked database
            LOGGER.warning("MCP response size not recorded (%s): %s", row.tool, exc)

    def _write(self, row: McpResponseSize) -> None:
        """`record_size` without waiting for a lock; the connection's busy timeout is put back."""
        waited = int(self.conn.execute("PRAGMA busy_timeout").fetchone()[0])
        self.conn.execute(f"PRAGMA busy_timeout = {NO_WAIT_MS}")
        try:
            record_size(self.conn, row)
        finally:
            self.conn.execute(f"PRAGMA busy_timeout = {waited}")
