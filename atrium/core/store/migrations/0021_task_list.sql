-- 0021 · A task may name the outside to-do list it belongs to (ADR-025 ④ · REQ-030 · #237).
-- `tasks.list` follows core/registry/types/task.toml; tests/test_registry_schema.py checks they
-- agree. Plain text (at most 100 characters, checked by the registry), a list filter, not searched.
-- Only a column is added: every existing task keeps an empty value (NULL).

ALTER TABLE tasks ADD COLUMN list TEXT;
