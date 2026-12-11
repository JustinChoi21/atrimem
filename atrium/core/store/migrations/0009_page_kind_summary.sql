-- 0009 · A page's kind and one-line summary (REQ-106 · ADR-013 ③ Amendment 2026-11-21 · #43).
-- Columns follow core/registry/types/page.toml; tests/test_registry_schema.py checks they agree.
-- Both are optional and only added: pages that exist keep every value and get NULL (unclassified,
-- no summary). Revisions (`page_revisions`) keep title and body only — kind and summary changes are
-- in the change log (Activity) and undo from there.

ALTER TABLE pages ADD COLUMN kind TEXT
  CHECK (kind IN ('note', 'guide', 'policy', 'reference', 'goal', 'log', 'status'));
ALTER TABLE pages ADD COLUMN summary TEXT;
CREATE INDEX pages_kind ON pages (kind);
