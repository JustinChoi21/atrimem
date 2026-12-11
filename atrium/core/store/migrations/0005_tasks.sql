-- 0005 · Tasks and their progress notes (ARCHITECTURE §4.3 · REQ-030 · REQ-031).
-- Columns follow core/registry/types/task.toml; tests/test_registry_schema.py checks they agree.

CREATE TABLE tasks (
  id               TEXT PRIMARY KEY NOT NULL,
  ver              INTEGER NOT NULL CHECK (ver >= 1),
  created_at       TEXT NOT NULL,
  created_by       TEXT NOT NULL,
  created_via      TEXT NOT NULL CHECK (created_via IN ('web', 'mcp', 'cli', 'system')),
  updated_at       TEXT NOT NULL,
  retracted        INTEGER NOT NULL DEFAULT 0 CHECK (retracted IN (0, 1)),
  retracted_reason TEXT,
  title            TEXT NOT NULL,
  description      TEXT NOT NULL DEFAULT '',
  status           TEXT NOT NULL DEFAULT 'backlog'
                   CHECK (status IN ('backlog', 'ready', 'in_progress', 'done')),
  priority         TEXT NOT NULL DEFAULT 'p2' CHECK (priority IN ('p1', 'p2', 'p3')),
  assignee         TEXT,
  due              TEXT,
  project          TEXT,
  owed_to          TEXT,
  source           TEXT NOT NULL DEFAULT 'direct' CHECK (source IN ('direct', 'meeting', 'ai')),
  source_ref       TEXT
);
CREATE INDEX tasks_status ON tasks (status, priority);
CREATE INDEX tasks_assignee ON tasks (assignee);

-- Progress notes (`T-42.3`): added only — a correction is a new note, a retraction is a mark
-- with its reason and commit (REQ-031). `n` is the number inside the task, for ordering.
CREATE TABLE task_notes (
  id               TEXT PRIMARY KEY NOT NULL,
  task_id          TEXT NOT NULL REFERENCES tasks (id),
  n                INTEGER NOT NULL CHECK (n >= 1),
  body             TEXT NOT NULL,
  author           TEXT NOT NULL,
  via              TEXT NOT NULL CHECK (via IN ('web', 'mcp', 'cli', 'system')),
  client           TEXT,
  at               TEXT NOT NULL,
  created_seq      INTEGER NOT NULL REFERENCES commits (seq),
  retracted        INTEGER NOT NULL DEFAULT 0 CHECK (retracted IN (0, 1)),
  retracted_reason TEXT,
  retracted_seq    INTEGER REFERENCES commits (seq),
  UNIQUE (task_id, n)
);
