-- 0013 · The search index gets its own `summary` column, between `title` and `body`, so a word in a
-- page's one-line summary ranks above the same word in the body alone (#108 · ADR-014 Amendment).
-- FTS5 cannot add a column, so the table is made again — empty. The index is derived data (never in
-- the change log): right after migrating, `atrium serve` and `atrium init` refill it from the stored
-- rows with the code every write uses (`core/service/search_rebuild.py`) before serving anything,
-- and any later start does the same while it is still empty. Company data is not touched; the
-- pre-migration snapshot is taken as usual.

DROP TABLE search;
CREATE VIRTUAL TABLE search USING fts5 (
  type UNINDEXED,
  id UNINDEXED,
  updated_at UNINDEXED,
  title,
  summary,
  body,
  tokenize = 'trigram case_sensitive 0'
);
