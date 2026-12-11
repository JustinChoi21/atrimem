-- 0016 · Extension schema versions (ADR-017 ⑥ · #147). The core keeps counting in `PRAGMA
-- user_version`; each extension counts its own migrations here, under its name, from 1. A row is
-- written in the same transaction as the extension migration it records. The table starts empty:
-- an install without extensions never writes to it, and no existing row changes.

CREATE TABLE schema_versions (
  namespace TEXT PRIMARY KEY NOT NULL,             -- the extension's name ([a-z][a-z0-9_]*)
  version   INTEGER NOT NULL CHECK (version >= 1)  -- the number of its last applied migration
);
