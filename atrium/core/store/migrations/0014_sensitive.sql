-- 0014 · Sensitive marking and the per-connection sensitive read switch (ADR-021 · REQ-018 · #121).
-- `pages.sensitive` · `tasks.sensitive` follow core/registry/types/page.toml and task.toml;
-- tests/test_registry_schema.py checks they agree. A page is sensitive when it or any ancestor
-- (retracted ones included) is marked; a task only by its own mark (core/store/sensitive.py).
-- `sensitive_read` · `sensitive_read_until` on a personal token and an OAuth grant are that
-- connection's switch: off (0, NULL) · on for one hour (1, the end) · on (1, NULL). The end is
-- checked on every request (core/auth/sensitive_read.py). Only columns are added: every existing
-- page and task stays unmarked and every existing connection reads as off.

ALTER TABLE pages ADD COLUMN sensitive INTEGER NOT NULL DEFAULT 0 CHECK (sensitive IN (0, 1));
ALTER TABLE tasks ADD COLUMN sensitive INTEGER NOT NULL DEFAULT 0 CHECK (sensitive IN (0, 1));

ALTER TABLE personal_tokens ADD COLUMN sensitive_read INTEGER NOT NULL DEFAULT 0
  CHECK (sensitive_read IN (0, 1));
ALTER TABLE personal_tokens ADD COLUMN sensitive_read_until TEXT;

ALTER TABLE oauth_grants ADD COLUMN sensitive_read INTEGER NOT NULL DEFAULT 0
  CHECK (sensitive_read IN (0, 1));
ALTER TABLE oauth_grants ADD COLUMN sensitive_read_until TEXT;
