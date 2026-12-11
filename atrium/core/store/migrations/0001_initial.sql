-- 0001 · first schema: people, change log, id counters, relations, search, user prefs.
-- Applied by core/store/migrate.py inside one transaction (ADR-002 ④).

-- Person (P) — internal members and outside contacts (ARCHITECTURE §4.3).
CREATE TABLE persons (
  id               TEXT PRIMARY KEY NOT NULL,  -- SQLite lets a TEXT primary key hold NULL otherwise
  ver              INTEGER NOT NULL CHECK (ver >= 1),
  created_at       TEXT NOT NULL,
  created_by       TEXT NOT NULL,
  created_via      TEXT NOT NULL CHECK (created_via IN ('web', 'mcp', 'cli', 'system')),
  updated_at       TEXT NOT NULL,
  retracted        INTEGER NOT NULL DEFAULT 0 CHECK (retracted IN (0, 1)),
  retracted_reason TEXT,
  name             TEXT NOT NULL,
  kind             TEXT NOT NULL CHECK (kind IN ('member', 'contact')),
  email            TEXT CHECK (email = lower(email)),
  phone            TEXT,
  title            TEXT,
  role             TEXT CHECK (role IN ('admin', 'member')),
  active           INTEGER CHECK (active IN (0, 1)),
  locale           TEXT,
  timezone         TEXT,
  memo             TEXT NOT NULL DEFAULT '',
  -- role · active · locale · timezone belong to members only; members always have role and active.
  CHECK (kind = 'member' OR (role IS NULL AND active IS NULL AND locale IS NULL AND timezone IS NULL)),
  CHECK (kind = 'contact' OR (role IS NOT NULL AND active IS NOT NULL))
);
-- Email is the Google login match key, so it is unique among members.
CREATE UNIQUE INDEX persons_member_email ON persons (email)
  WHERE kind = 'member' AND email IS NOT NULL;

-- Change log (ARCHITECTURE §4.2). Append-only; only core/store/purge.py may mask event values.
CREATE TABLE commits (
  seq      INTEGER PRIMARY KEY,
  ts       TEXT NOT NULL,
  cmd      TEXT NOT NULL UNIQUE,
  action   TEXT NOT NULL,
  actor    TEXT NOT NULL,
  via      TEXT NOT NULL CHECK (via IN ('web', 'mcp', 'cli', 'system')),
  client   TEXT,
  undo_of  INTEGER REFERENCES commits (seq),
  summary  TEXT NOT NULL
);
CREATE TABLE commit_events (
  seq     INTEGER NOT NULL REFERENCES commits (seq),
  n       INTEGER NOT NULL CHECK (n >= 1),
  type    TEXT NOT NULL,
  target  TEXT NOT NULL,
  ver     INTEGER NOT NULL,
  before  TEXT,
  after   TEXT,
  PRIMARY KEY (seq, n)
);
CREATE INDEX commit_events_target ON commit_events (target, seq);

-- Id counters (ARCHITECTURE §4.1). `scope` is a type prefix (`T`) or a parent id for child
-- records (`T-42` for notes, `M-7` · `W-5` for revisions). Numbers are never reused.
CREATE TABLE id_counters (
  scope TEXT PRIMARY KEY,
  last  INTEGER NOT NULL CHECK (last >= 0)
) WITHOUT ROWID;

-- Relations between objects (ADR-013 ②). Allowed (from type, rel, to type) come from the registry.
CREATE TABLE links (
  from_id     TEXT NOT NULL,
  rel         TEXT NOT NULL,
  to_id       TEXT NOT NULL,
  created_seq INTEGER NOT NULL REFERENCES commits (seq),
  PRIMARY KEY (from_id, rel, to_id)
) WITHOUT ROWID;
CREATE INDEX links_to ON links (to_id, rel);

-- What an object is in an outside system. No secrets or tokens (REQ-008).
CREATE TABLE external_refs (
  id          INTEGER PRIMARY KEY,
  object_id   TEXT NOT NULL,
  system_id   TEXT,
  ext_id      TEXT,
  url         TEXT,
  label       TEXT,
  created_seq INTEGER NOT NULL REFERENCES commits (seq),
  CHECK (ext_id IS NOT NULL OR url IS NOT NULL)
);
CREATE UNIQUE INDEX external_refs_identity ON external_refs (
  object_id, coalesce(system_id, ''), coalesce(ext_id, ''), coalesce(url, '')
);

-- Full-text search (ADR-014). Text is NFC-normalized by the writer before it lands here.
CREATE VIRTUAL TABLE search USING fts5 (
  type UNINDEXED,
  id UNINDEXED,
  updated_at UNINDEXED,
  title,
  body,
  tokenize = 'trigram case_sensitive 0'
);

-- Per-user state that is not company data — not recorded in the change log.
CREATE TABLE user_prefs (
  person_id TEXT NOT NULL REFERENCES persons (id) ON DELETE CASCADE,
  key       TEXT NOT NULL,
  value     TEXT NOT NULL,
  PRIMARY KEY (person_id, key)
) WITHOUT ROWID;
