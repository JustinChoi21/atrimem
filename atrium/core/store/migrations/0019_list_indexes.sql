-- 0019 · Indexes for what the console's lists ask on every screen (#218). Each list read every row
-- it could have shown — whole page bodies included — because no index answered its question:
-- - `pages_recent`: the Pages list and Today open newest first (`retracted = 0 ORDER BY updated_at
--   DESC`), and count the live pages. Both sorted or counted every page row, reading every body.
-- - `commits_undone`: every commit read names the later commit that undid it (`undone_by`, a
--   look-up by `undo_of`), which scanned the whole `commits` table once per commit shown.
-- - `commits_ts`: Today counts the AI commits since yesterday (`ts >= ?`), which scanned every
--   commit. Only `ts`: an index led by `via` would draw the planner away from reading commits
--   newest first by `seq` for the lists that filter by `via` alone (Review), where nearly every
--   commit matches.
-- Only indexes are added: no table, column or row changes.

CREATE INDEX pages_recent ON pages (retracted, updated_at);
CREATE INDEX commits_undone ON commits (undo_of) WHERE undo_of IS NOT NULL;
CREATE INDEX commits_ts ON commits (ts);
