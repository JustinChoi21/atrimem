-- 0004 · personal access tokens for MCP clients (ADR-006 ④ · REQ-009 · ARCHITECTURE §7).
-- The holder keeps the token; the table keeps its SHA-256 only. Revoking fills `revoked_at`;
-- core/store/housekeeping.py removes revoked and expired rows (REQ-004).

CREATE TABLE personal_tokens (
  id             INTEGER PRIMARY KEY,          -- what `atrium token list` / `revoke` name
  token_hash     TEXT NOT NULL UNIQUE,
  person_id      TEXT NOT NULL REFERENCES persons (id),
  name           TEXT NOT NULL,                -- the client name commits record (`client`)
  scope          TEXT NOT NULL CHECK (scope IN ('read', 'write')),
  created_at     TEXT NOT NULL,
  expires_at     TEXT,                         -- NULL = no expiry
  last_used_at   TEXT,
  revoked_at     TEXT
);
CREATE INDEX personal_tokens_person ON personal_tokens (person_id);
