-- 0010 · A page's parent page — the page tree (ARCHITECTURE §4.3 · ADR-013 ③ Amendment 2026-11-23 ·
-- #65). Columns follow core/registry/types/page.toml; tests/test_registry_schema.py checks they agree.
-- Only added: pages that exist get NULL (top level). The relation `child_of` in `links` mirrors the
-- field (REQ-017); the write function keeps the two equal and checks the tree (core/domain/page.py).

ALTER TABLE pages ADD COLUMN parent TEXT;
CREATE INDEX pages_parent ON pages (parent);
