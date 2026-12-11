-- 0011 · Finding objects by their external reference (#82 · ADR-019 ③). An import finds the page it
-- made before by `ext_id` (`import:<root_label>/<origin>`, no System), so live references get an
-- index on (system_id, ext_id) — `core/store/relations.py` `objects_with_ref` and the prefix scan
-- in `core/store/page_audit.py` use it. Only an index is added: no row changes.

CREATE INDEX external_refs_ext ON external_refs (system_id, ext_id) WHERE removed_seq IS NULL;
