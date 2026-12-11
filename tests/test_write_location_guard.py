"""Location guard (REQ-005 · ARCHITECTURE §5.1) — where write SQL may live.

SQL that writes company data, relations, the change log, the search index or id counters appears
only in `atrium/core/store` and `atrium/core/service`.

Everything else reaches those tables through `atrium/core/service.Service.apply`. The scan reads the
source of `atrium/` and `ops/` for upper-case `INSERT INTO` · `INSERT OR … INTO` ·
`REPLACE INTO` · `UPDATE` statements whose table is a guarded one, or is built at run time
(`{table}` in an f-string) — a dynamic table name could be any of them.
"""

import re
from pathlib import Path

from atrium.core.registry import load_registry

REPO_ROOT = Path(__file__).resolve().parent.parent
SCANNED_DIRS = ("atrium", "ops")
ALLOWED_DIRS = ("atrium/core/store/", "atrium/core/service/")

# ARCHITECTURE §4.4 — company data (all twelve types and their child tables), relations,
# change log, search and id counters. Registry tables are added below so a new type is covered.
GUARDED_TABLES = {
    "persons", "organizations", "business_lines", "engagements", "projects", "tasks",
    "task_notes", "meetings", "agenda_items", "meeting_note_revisions", "decisions", "facts",
    "finance_entries", "systems", "pages", "page_revisions", "id_counters",
    "links", "external_refs", "commits", "commit_events", "search",
}  # fmt: skip

_WRITE = re.compile(
    r"\b(?:INSERT(?:\s+OR\s+[A-Z]+)?\s+INTO|REPLACE\s+INTO|UPDATE)\s+[\"'`]?(?P<table>\{|[A-Za-z_]+)"
)


def guarded_tables() -> set[str]:
    return GUARDED_TABLES | {typedef.table for typedef in load_registry().types}


def write_hits(text: str, tables: set[str]) -> list[str]:
    """`<table>` for every guarded write statement in `text` (`{` for a dynamic table)."""
    return [
        match["table"]
        for match in _WRITE.finditer(text)
        if match["table"] == "{" or match["table"] in tables
    ]


def test_write_sql_lives_only_in_store_and_service() -> None:
    tables = guarded_tables()
    violations: list[str] = []
    for directory in SCANNED_DIRS:
        for path in sorted((REPO_ROOT / directory).rglob("*.py")):
            rel = path.relative_to(REPO_ROOT).as_posix()
            if rel.startswith(ALLOWED_DIRS):
                continue
            hits = write_hits(path.read_text(encoding="utf-8"), tables)
            violations += [f"{rel}: writes {table}" for table in hits]
    assert not violations, (
        "write SQL outside atrium/core/store and atrium/core/service:\n" + "\n".join(violations)
    )


def test_guard_catches_static_and_dynamic_writes() -> None:
    tables = guarded_tables()
    assert write_hits('conn.execute("INSERT INTO commits (seq) VALUES (1)")', tables) == ["commits"]
    assert write_hits('"UPDATE persons SET name = ?"', tables) == ["persons"]
    assert write_hits('"INSERT OR REPLACE INTO links VALUES (?)"', tables) == ["links"]
    assert write_hits('f"UPDATE {table} SET x = 1"', tables) == ["{"]
    assert write_hits('"INSERT INTO user_prefs VALUES (?)"', tables) == []
    assert write_hits("We update the docs and insert into notes.", tables) == []


def test_guard_covers_every_registry_table() -> None:
    assert {typedef.table for typedef in load_registry().types} <= guarded_tables()
