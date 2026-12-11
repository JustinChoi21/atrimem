-- 0001 · The sample extension's Organization table (#147) — synthetic, the columns its type defines.
CREATE TABLE organizations (
  id               TEXT PRIMARY KEY NOT NULL,
  ver              INTEGER NOT NULL,
  created_at       TEXT NOT NULL,
  created_by       TEXT NOT NULL,
  created_via      TEXT NOT NULL,
  updated_at       TEXT NOT NULL,
  retracted        INTEGER NOT NULL DEFAULT 0,
  retracted_reason TEXT,
  name             TEXT NOT NULL,
  relationship     TEXT NOT NULL DEFAULT 'prospect' CHECK (relationship IN ('prospect', 'client')),
  founded_on       TEXT,
  next_call_at     TEXT,
  headcount        INTEGER,
  owner            TEXT
);
