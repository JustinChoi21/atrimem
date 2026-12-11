"""Read-only queries for `atrium lint` (#55) — pages, object states, recent revision counts and a
page's body before a day (#104) — and for `atrium import plan` (#81) — the pages an earlier
import left.

Nothing here writes. `open_read_only` opens the database with SQLite's `mode=ro`, so a lint run
without `--write` or an import plan cannot change it even by mistake.
"""

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from atrium.core.store.compat import check_sqlite
from atrium.core.store.connection import StoreError
from atrium.core.store.entities import ident
from atrium.core.store.migrate import code_version, ensure_not_newer


@dataclass(frozen=True, slots=True)
class PageRow:
    id: str
    title: str
    body: str
    kind: str | None
    summary: str | None
    updated_at: str
    parent: str | None = None


def open_read_only(path: Path) -> sqlite3.Connection:
    """The database at `path`, read-only; refused when missing or not at this code's schema."""
    check_sqlite()
    if not path.is_file():
        raise StoreError(f"no database at {path} — run `atrium init` first")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        current = ensure_not_newer(conn)
        if current < code_version():
            raise StoreError(
                f"database schema version {current} is older than this Atrium "
                f"({code_version()}) — start the server or run `atrium init` to migrate first"
            )
    except BaseException:
        conn.close()
        raise
    return conn


def live_pages(conn: sqlite3.Connection) -> list[PageRow]:
    """Every page that is not retracted, with its latest body."""
    rows = conn.execute(
        "SELECT id, title, body, kind, summary, updated_at, parent FROM pages WHERE retracted = 0"
    )
    return [
        PageRow(
            id=str(r[0]),
            title=str(r[1]),
            body=str(r[2] or ""),
            kind=None if r[3] is None else str(r[3]),
            summary=None if r[4] is None else str(r[4]),
            updated_at=str(r[5]),
            parent=None if r[6] is None else str(r[6]),
        )
        for r in rows
    ]


def retracted_by_id(conn: sqlite3.Connection, table: str) -> dict[str, bool]:
    """Every object id of a type's table → whether it is retracted."""
    rows = conn.execute(f"SELECT id, retracted FROM {ident(table)}")
    return {str(r[0]): bool(r[1]) for r in rows}


def revision_counts_since(conn: sqlite3.Connection, since: str) -> dict[str, int]:
    """Page id → revisions added at or after `since` (an Atrium timestamp)."""
    rows = conn.execute(
        "SELECT page_id, count(*) FROM page_revisions WHERE at >= ? GROUP BY page_id", (since,)
    )
    return {str(r[0]): int(r[1]) for r in rows}


def body_before(conn: sqlite3.Connection, page_id: str, before: str) -> str | None:
    """The page's body in its last revision saved before `before` (an Atrium timestamp) — None
    when it had none then. The speaker check (#104) counts only the lines added after it."""
    row = conn.execute(
        "SELECT body FROM page_revisions WHERE page_id = ? AND at < ? ORDER BY n DESC LIMIT 1",
        (page_id, before),
    ).fetchone()
    return None if row is None else str(row[0])


@dataclass(frozen=True, slots=True)
class ImportedPageRow:
    """A page with a live external reference from an import (`atrium import plan` — #81)."""

    ext_id: str
    page: PageRow
    retracted: bool
    last_client: str | None  # the client of the newest commit that changed the page
    # (title, body, kind, summary, parent) right after each commit of the importer's client (#82)
    imported: tuple[tuple[str | None, ...], ...] = field(default=())


_MENTIONS_FILLED = "page.mentions_filled"  # drawn from the body, not a change to the page


def prefix_bounds(prefix: str) -> tuple[str, str]:
    """`(low, high)` with `low <= text < high` exactly for the texts that start with `prefix`
    (SQLite's binary order) — a range an index can serve, where `substr` cannot."""
    if not prefix:
        raise ValueError("prefix_bounds needs a non-empty prefix")
    return prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)


def imported_pages(
    conn: sqlite3.Connection, ref_prefix: str, importer: str | None = None
) -> list[ImportedPageRow]:
    """Every page whose live external reference without a System starts with `ref_prefix` —
    retracted pages included — with the client of its newest change and, given `importer`, the
    values each of that client's commits left it with."""
    bounds = prefix_bounds(ref_prefix)
    rows = conn.execute(
        "SELECT r.ext_id, p.id, p.title, p.body, p.kind, p.summary, p.updated_at, p.parent, "
        "p.retracted, (SELECT c.client FROM commit_events e JOIN commits c ON c.seq = e.seq "
        "WHERE e.target = p.id AND e.type != ? ORDER BY e.seq DESC, e.n DESC LIMIT 1) "
        "FROM external_refs r JOIN pages p ON p.id = r.object_id "
        "WHERE r.removed_seq IS NULL AND r.system_id IS NULL "
        "AND r.ext_id >= ? AND r.ext_id < ? ORDER BY p.id",
        (_MENTIONS_FILLED, *bounds),
    ).fetchall()
    states = {} if importer is None else _imported_states(conn, bounds, importer)
    return [
        ImportedPageRow(
            ext_id=str(r[0]),
            page=PageRow(
                id=str(r[1]),
                title=str(r[2]),
                body=str(r[3] or ""),
                kind=None if r[4] is None else str(r[4]),
                summary=None if r[5] is None else str(r[5]),
                updated_at=str(r[6]),
                parent=None if r[7] is None else str(r[7]),
            ),
            retracted=bool(r[8]),
            last_client=None if r[9] is None else str(r[9]),
            imported=tuple(states.get(str(r[1]), ())),
        )
        for r in rows
    ]


_STATE_FIELDS = ("title", "body", "kind", "summary", "parent")


def _imported_states(
    conn: sqlite3.Connection, bounds: tuple[str, str], importer: str
) -> dict[str, list[tuple[str | None, ...]]]:
    """Page id → the (title, body, kind, summary, parent) it had after each of `importer`'s
    commits, replayed from the page's events in order (each event's `after` holds what it set)."""
    rows = conn.execute(
        "SELECT e.target, e.after, c.client FROM commit_events e JOIN commits c ON c.seq = e.seq "
        "WHERE substr(e.type, 1, 5) = 'page.' AND e.target IN (SELECT r.object_id FROM "
        "external_refs r WHERE r.removed_seq IS NULL AND r.system_id IS NULL "
        "AND r.ext_id >= ? AND r.ext_id < ?) ORDER BY e.seq, e.n",
        bounds,
    )
    current: dict[str, dict[str, object]] = {}
    found: dict[str, list[tuple[str | None, ...]]] = {}
    for target, after, client in rows:
        state = current.setdefault(str(target), {"body": ""})
        state.update({k: v for k, v in json.loads(after or "{}").items() if k in _STATE_FIELDS})
        if client == importer:
            values = tuple(None if state.get(k) is None else str(state[k]) for k in _STATE_FIELDS)
            if values not in found.setdefault(str(target), []):
                found[str(target)].append(values)
    return found
