-- 0022 · Events (C): copies of outside calendar events (ADR-025 ③ · ADR-013 ③ Amendment 2026-12-13 ·
-- REQ-035 · #242). Columns follow core/registry/types/event.toml; tests/test_registry_schema.py
-- checks they agree. Only a new table and its indexes: no existing row changes. `end` is an SQL
-- keyword, so it is quoted here (the store quotes every column name).

CREATE TABLE events (
  id               TEXT PRIMARY KEY NOT NULL,
  ver              INTEGER NOT NULL CHECK (ver >= 1),
  created_at       TEXT NOT NULL,
  created_by       TEXT NOT NULL,
  created_via      TEXT NOT NULL CHECK (created_via IN ('web', 'mcp', 'cli', 'system')),
  updated_at       TEXT NOT NULL,
  retracted        INTEGER NOT NULL DEFAULT 0 CHECK (retracted IN (0, 1)),
  retracted_reason TEXT,
  title            TEXT NOT NULL,
  start            TEXT NOT NULL,
  "end"            TEXT,
  day              TEXT,
  all_day          INTEGER NOT NULL DEFAULT 0 CHECK (all_day IN (0, 1)),
  time_zone        TEXT,
  calendar         TEXT,
  location         TEXT,
  conference_url   TEXT,
  description      TEXT NOT NULL DEFAULT '',
  attendees        TEXT NOT NULL DEFAULT '',
  organizer        TEXT,
  my_response      TEXT CHECK (my_response IN ('accepted', 'declined', 'tentative', 'needsAction')),
  kind             TEXT NOT NULL DEFAULT 'default' CHECK (kind IN ('default', 'birthday',
                   'out_of_office', 'focus_time', 'working_location', 'from_gmail')),
  status           TEXT NOT NULL DEFAULT 'confirmed'
                   CHECK (status IN ('confirmed', 'tentative', 'cancelled')),
  series           TEXT,
  recurrence       TEXT,
  sync_state       TEXT NOT NULL DEFAULT 'synced' CHECK (sync_state IN ('synced', 'pending',
                   'awaiting_approval', 'conflict', 'failed')),
  sync_note        TEXT,
  google_id        TEXT,
  etag             TEXT,
  calendar_key     TEXT,
  html_link        TEXT,
  sensitive        INTEGER NOT NULL DEFAULT 0 CHECK (sensitive IN (0, 1))
);
-- The list's default order and the agenda window; the day filter; a calendar's events.
CREATE INDEX events_start ON events (start);
CREATE INDEX events_day ON events (day);
CREATE INDEX events_calendar ON events (calendar);
CREATE INDEX events_sync_state ON events (sync_state);
