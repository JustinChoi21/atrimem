-- 0003 · auth tables for sign-in (ADR-006 ①③ · REQ-009 · ARCHITECTURE §7).
-- Credentials live here only, as hashes: passwords as scrypt, session and link tokens as SHA-256.
-- Rows are revoked by filling `revoked_at`, never deleted here; core/store/housekeeping.py removes
-- expired and revoked rows (REQ-004).

-- One password per member Person (`kind = 'member'`).
CREATE TABLE credentials (
  person_id      TEXT PRIMARY KEY NOT NULL REFERENCES persons (id),
  password_hash  TEXT NOT NULL,                -- scrypt$<n>$<r>$<p>$<salt hex>$<hash hex>
  updated_at     TEXT NOT NULL
);

-- Server-side sessions: the cookie holds 32 random bytes, the table holds their SHA-256.
CREATE TABLE sessions (
  token_hash     TEXT PRIMARY KEY NOT NULL,
  person_id      TEXT NOT NULL REFERENCES persons (id),
  created_at     TEXT NOT NULL,
  last_seen_at   TEXT NOT NULL,                -- idle expiry counts from here (14 days)
  revoked_at     TEXT
);
CREATE INDEX sessions_person ON sessions (person_id);

-- One-time links an admin makes: the first password (`invite`) or a new one (`reset`).
CREATE TABLE invites (
  token_hash     TEXT PRIMARY KEY NOT NULL,
  person_id      TEXT NOT NULL REFERENCES persons (id),
  purpose        TEXT NOT NULL CHECK (purpose IN ('invite', 'reset')),
  created_at     TEXT NOT NULL,
  created_by     TEXT NOT NULL,                -- the admin's Person id
  expires_at     TEXT NOT NULL,                -- created_at + 72 hours
  used_at        TEXT,
  revoked_at     TEXT
);
CREATE INDEX invites_person ON invites (person_id);
