-- 0017 · The arguments of each measured MCP call, in short (#183). One nullable column on
-- `mcp_response_sizes`: a compact JSON object of the tool's own argument names and short values
-- only — numbers, booleans, object ids (person ids among them), a value from the argument's
-- allowed list (`via` · `type` · `status` · `kind` · `sort` · `rel`), `since` / `until` times.
-- Any other text (a search query, a body, a title, an idempotency key) is kept as its length
-- only: `{"len": n}`. No secret and no body is ever kept.
-- Only a column is added: rows written before stay as they were, with NULL here.

ALTER TABLE mcp_response_sizes ADD COLUMN args TEXT;
