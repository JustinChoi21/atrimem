-- 0018 · Review's badge without reading page bodies (#195). `sets_kind` says whether an event's
-- `after` value carries a `kind` (a page whose kind was set or changed): `[review] skip_page_kinds`
-- (#155) keeps such an event, so the count had to parse every event's `after` — whole page bodies —
-- on each screen. Now the database fills the flag once, when the event is written (the trigger), and
-- for the rows already there (the UPDATE), by the same test the query used before
-- (`json_type(after, '$.kind') IS NOT NULL`). The code that writes events does not change.
-- The index covers what Review asks of an event (its commit, the flag, type and target), so the
-- count never reads the event rows themselves, whose `before` / `after` texts are large.
-- Nothing else changes: every row keeps its values.

ALTER TABLE commit_events ADD COLUMN sets_kind INTEGER NOT NULL DEFAULT 0
  CHECK (sets_kind IN (0, 1));
UPDATE commit_events SET sets_kind = 1 WHERE json_type(after, '$.kind') IS NOT NULL;
CREATE INDEX commit_events_routine ON commit_events (seq, sets_kind, type, target);
CREATE TRIGGER commit_events_sets_kind AFTER INSERT ON commit_events
  WHEN json_type(NEW.after, '$.kind') IS NOT NULL
BEGIN
  UPDATE commit_events SET sets_kind = 1 WHERE seq = NEW.seq AND n = NEW.n;
END;
