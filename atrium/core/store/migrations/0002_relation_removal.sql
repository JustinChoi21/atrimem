-- 0002 · removing a relation or an external reference marks the row instead of deleting it.
-- Deleting rows is reserved for core/store/purge.py and core/store/housekeeping.py (ADR-004 ③), so
-- `link.remove` and `external_ref.remove` set `removed_seq` to the commit that removed them.
-- The change log (`link.removed` · `external_ref.removed` events) remains the history; a removed
-- link that is added again is revived in place with the new `created_seq`.

ALTER TABLE links ADD COLUMN removed_seq INTEGER REFERENCES commits (seq);

ALTER TABLE external_refs ADD COLUMN removed_seq INTEGER REFERENCES commits (seq);

-- Only live references must be unique: the same reference may be added again after removal.
DROP INDEX external_refs_identity;
CREATE UNIQUE INDEX external_refs_identity ON external_refs (
  object_id, coalesce(system_id, ''), coalesce(ext_id, ''), coalesce(url, '')
) WHERE removed_seq IS NULL;
CREATE INDEX external_refs_object ON external_refs (object_id) WHERE removed_seq IS NULL;
