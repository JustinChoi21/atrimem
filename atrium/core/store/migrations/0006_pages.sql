-- 0006 · Pages and their revisions (ARCHITECTURE §4.3 · REQ-106).
-- Columns follow core/registry/types/page.toml; tests/test_registry_schema.py checks they agree.

CREATE TABLE pages (
  id               TEXT PRIMARY KEY NOT NULL,
  ver              INTEGER NOT NULL CHECK (ver >= 1),
  created_at       TEXT NOT NULL,
  created_by       TEXT NOT NULL,
  created_via      TEXT NOT NULL CHECK (created_via IN ('web', 'mcp', 'cli', 'system')),
  updated_at       TEXT NOT NULL,
  retracted        INTEGER NOT NULL DEFAULT 0 CHECK (retracted IN (0, 1)),
  retracted_reason TEXT,
  title            TEXT NOT NULL,
  body             TEXT NOT NULL DEFAULT ''
);

-- Revisions (`W-5.r4`): every body a page has had, added only — never edited (REQ-106). `n` is the
-- number inside the page; `title` is the page's title when the revision was saved.
CREATE TABLE page_revisions (
  id               TEXT PRIMARY KEY NOT NULL,
  page_id          TEXT NOT NULL REFERENCES pages (id),
  n                INTEGER NOT NULL CHECK (n >= 1),
  title            TEXT NOT NULL,
  body             TEXT NOT NULL,
  author           TEXT NOT NULL,
  via              TEXT NOT NULL CHECK (via IN ('web', 'mcp', 'cli', 'system')),
  client           TEXT,
  at               TEXT NOT NULL,
  created_seq      INTEGER NOT NULL REFERENCES commits (seq),
  UNIQUE (page_id, n)
);
