-- 0012 · How large each MCP tool answer was (#98). With `[metrics] mcp_response_sizes = true` every
-- call to a known tool adds one row: when (UTC), the tool, the object id when the call named one
-- with `id`, the caller (the same `client` commits record), the answer's size in UTF-8 bytes
-- (NULL when the call ended in an unexpected error, so there was no answer to measure),
-- whether the answer was cut, and ok or error. Argument values and answer contents are never kept.
-- Not a change to data: no commit, no activity entry, no search row. Rows stay (ADR-004);
-- `atrium lint` reads the last 7 days. Only a table and its index are added: no row changes.

CREATE TABLE mcp_response_sizes (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  tool TEXT NOT NULL,
  target TEXT,
  client TEXT NOT NULL,
  size INTEGER CHECK (size >= 0),
  truncated INTEGER NOT NULL CHECK (truncated IN (0, 1)),
  outcome TEXT NOT NULL CHECK (outcome IN ('ok', 'error'))
);
CREATE INDEX mcp_response_sizes_at ON mcp_response_sizes (at);
