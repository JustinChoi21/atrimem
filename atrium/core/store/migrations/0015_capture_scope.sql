-- 0015 · A personal access token may have the scope `capture` (ADR-022 · REQ-113 · #133). Such a
-- token only saves notes through `POST /capture`: it cannot read and `/mcp` refuses it.
-- SQLite cannot change a CHECK constraint: the table is rebuilt with the same columns, and every row
-- keeps its id, hash and sensitive read switch, so existing tokens keep working. The id counter
-- (`sqlite_sequence`) is carried over too, so an id housekeeping pruned is still never handed out
-- again (0008).

CREATE TABLE personal_tokens_next (
  id                   INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused after pruning (0008)
  token_hash           TEXT NOT NULL UNIQUE,
  person_id            TEXT NOT NULL REFERENCES persons (id),
  name                 TEXT NOT NULL,                -- the client name commits record (`client`)
  scope                TEXT NOT NULL CHECK (scope IN ('read', 'write', 'capture')),
  created_at           TEXT NOT NULL,
  expires_at           TEXT,                         -- NULL = no expiry
  last_used_at         TEXT,
  revoked_at           TEXT,
  sensitive_read       INTEGER NOT NULL DEFAULT 0 CHECK (sensitive_read IN (0, 1)),  -- 0014
  sensitive_read_until TEXT
);
INSERT INTO personal_tokens_next (id, token_hash, person_id, name, scope, created_at, expires_at,
                                  last_used_at, revoked_at, sensitive_read, sensitive_read_until)
  SELECT id, token_hash, person_id, name, scope, created_at, expires_at, last_used_at, revoked_at,
         sensitive_read, sensitive_read_until
  FROM personal_tokens;
-- The copy set the new counter to the highest id kept; the old counter may be higher still.
UPDATE sqlite_sequence
  SET seq = max(seq, coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'personal_tokens'), 0))
  WHERE name = 'personal_tokens_next';
INSERT INTO sqlite_sequence (name, seq)
  SELECT 'personal_tokens_next', seq FROM sqlite_sequence
  WHERE name = 'personal_tokens'
    AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'personal_tokens_next');
DROP TABLE personal_tokens;
ALTER TABLE personal_tokens_next RENAME TO personal_tokens;
CREATE INDEX personal_tokens_person ON personal_tokens (person_id);
