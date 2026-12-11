-- 0008 · personal access token ids are never reused (ADR-006 ④ · I-09 did the same for `oauth_grants`).
-- `atrium token revoke <id>` names a token by id. A plain INTEGER PRIMARY KEY hands the highest id
-- out again once housekeeping has removed that row, so a stale revoke could stop a newer token.
-- SQLite cannot add AUTOINCREMENT to an existing column: the table is rebuilt with the same columns
-- and every row keeps its id and hash, so existing tokens keep working. Copying the rows sets
-- `sqlite_sequence` to the highest id kept; ids pruned above it before this migration cannot be known.

CREATE TABLE personal_tokens_next (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,  -- what `atrium token list` / `revoke` name — never reused after pruning
  token_hash     TEXT NOT NULL UNIQUE,
  person_id      TEXT NOT NULL REFERENCES persons (id),
  name           TEXT NOT NULL,                -- the client name commits record (`client`)
  scope          TEXT NOT NULL CHECK (scope IN ('read', 'write')),
  created_at     TEXT NOT NULL,
  expires_at     TEXT,                         -- NULL = no expiry
  last_used_at   TEXT,
  revoked_at     TEXT
);
INSERT INTO personal_tokens_next (id, token_hash, person_id, name, scope, created_at, expires_at,
                                  last_used_at, revoked_at)
  SELECT id, token_hash, person_id, name, scope, created_at, expires_at, last_used_at, revoked_at
  FROM personal_tokens;
DROP TABLE personal_tokens;
ALTER TABLE personal_tokens_next RENAME TO personal_tokens;
CREATE INDEX personal_tokens_person ON personal_tokens (person_id);
