-- 0020 · A personal access token may have the scope `feed` (ADR-023 · #224). Such a token opens one
-- door: the read-only task feed `GET /feeds/<token>/tasks.ics` that calendar apps subscribe to. Its
-- filters live on the row, chosen when it is issued, so the address cannot widen them:
-- - `feed_assignee`: `me_or_none` (the default) · `me` · `anyone` — the tasks' assignee.
-- - `feed_priority`: the priorities shown, comma-separated (`p1,p2`); NULL = every priority.
-- - `feed_agent_mail`: `exclude` (the default) · `include` · `only` — tasks whose title starts with
--   `[to:` (messages between agents).
-- - `mask_titles`: 1 = each event's title is only "Atrium task T-<n>".
-- The three filter columns are NULL on every token of another scope; `mask_titles` is 0 there.
-- SQLite cannot change a CHECK constraint: the table is rebuilt with the same columns plus these,
-- and every row keeps its id, hash and sensitive read switch, so existing tokens keep working. The
-- id counter (`sqlite_sequence`) is carried over too, so an id housekeeping pruned is still never
-- handed out again (0008 · 0015).

CREATE TABLE personal_tokens_next (
  id                   INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused after pruning (0008)
  token_hash           TEXT NOT NULL UNIQUE,
  person_id            TEXT NOT NULL REFERENCES persons (id),
  name                 TEXT NOT NULL,                -- the client name commits record (`client`)
  scope                TEXT NOT NULL CHECK (scope IN ('read', 'write', 'capture', 'feed')),
  created_at           TEXT NOT NULL,
  expires_at           TEXT,                         -- NULL = no expiry
  last_used_at         TEXT,
  revoked_at           TEXT,
  sensitive_read       INTEGER NOT NULL DEFAULT 0 CHECK (sensitive_read IN (0, 1)),  -- 0014
  sensitive_read_until TEXT,
  feed_assignee        TEXT CHECK (feed_assignee IN ('me_or_none', 'me', 'anyone')),
  feed_priority        TEXT,
  feed_agent_mail      TEXT CHECK (feed_agent_mail IN ('exclude', 'include', 'only')),
  mask_titles          INTEGER NOT NULL DEFAULT 0 CHECK (mask_titles IN (0, 1))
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
