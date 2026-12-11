"""The `search` FTS5 table — writing index rows and running a prepared query (ADR-014).

The table uses the `trigram` tokenizer (case-insensitive) over three columns: `title`, `summary`
and `body` (#108). The caller normalizes text to NFC and turns the user's words into quoted
phrases and `LIKE` patterns (`atrium/core/service/search.py`); this module only runs them. A
retracted object keeps an empty index row so it is never found, and restoring it fills the row
again. Only
`atrium/core/service` writes here.

Ranking (#108): a hit's score is the sum, over the query's words, of the weight
(`SearchWeights`) of every column the word appears in — a long word is looked up per column with
an FTS5 column filter (`title : "word"`), a short one with `LIKE` — highest first. `bm25` with the
same column weights breaks ties among `MATCH` queries, then the most recently updated.
"""

import sqlite3
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field

from atrium.core.contracts.search import SearchWeights
from atrium.core.store.sensitive import leave_out

LIKE_ESCAPE = "\\"
# The indexed columns in table order; `type`, `id` and `updated_at` (unindexed) come before them,
# and `bm25` takes one weight per column of the table.
INDEXED_COLUMNS = ("title", "summary", "body")
UNINDEXED_COUNT = 3


@dataclass(frozen=True, slots=True)
class IndexRow:
    type: str
    id: str
    updated_at: str
    title: str
    summary: str
    body: str


@dataclass(frozen=True, slots=True)
class Hit:
    type: str
    id: str
    title: str
    updated_at: str
    body: str = ""  # the indexed body, only when `run` is asked for it (a hit's excerpt)


def put(conn: sqlite3.Connection, row: IndexRow) -> None:
    """Insert or replace the index row of one object."""
    found = conn.execute("SELECT rowid FROM search WHERE id = ?", (row.id,)).fetchone()
    if found is None:
        insert(conn, [row])
        return
    conn.execute(
        "UPDATE search SET type = ?, updated_at = ?, title = ?, summary = ?, body = ? "
        "WHERE rowid = ?",
        (row.type, row.updated_at, row.title, row.summary, row.body, found[0]),
    )


def insert(conn: sqlite3.Connection, rows: Iterable[IndexRow]) -> int:
    """Add rows without looking for existing ones — for an empty index (`is_empty`). How many."""
    values = [(r.type, r.id, r.updated_at, r.title, r.summary, r.body) for r in rows]
    conn.executemany(
        "INSERT INTO search (type, id, updated_at, title, summary, body) VALUES (?, ?, ?, ?, ?, ?)",
        values,
    )
    return len(values)


def is_empty(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM search LIMIT 1").fetchone() is None


@dataclass(frozen=True, slots=True)
class SearchQuery:
    """A prepared query: `phrases` for words of three or more characters (quoted FTS5 phrases),
    `likes` for shorter words (already escaped `%…%` patterns) — all ANDed."""

    phrases: Sequence[str]
    likes: Sequence[str]
    types: Sequence[str]
    limit: int
    offset: int
    weights: SearchWeights = field(default_factory=SearchWeights)

    @property
    def match(self) -> str | None:
        """The `MATCH` expression of every phrase, or None when there is none."""
        return " AND ".join(self.phrases) if self.phrases else None


def _columns(weights: SearchWeights) -> list[tuple[str, float]]:
    """Each indexed column with its weight — a column weighted 0 adds nothing to a score."""
    found = zip(INDEXED_COLUMNS, (weights.title, weights.summary, weights.body), strict=True)
    return [(column, weight) for column, weight in found if weight]


def _score(query: SearchQuery) -> tuple[str, list[object]]:
    """The score expression: per word, the weight of each column the word appears in."""
    terms: list[str] = []
    params: list[object] = []
    for phrase in query.phrases:
        for column, weight in _columns(query.weights):
            terms.append("(rowid IN (SELECT rowid FROM search WHERE search MATCH ?)) * ?")
            params += [f"{column} : {phrase}", weight]
    for pattern in query.likes:
        for column, weight in _columns(query.weights):
            terms.append(f"({column} LIKE ? ESCAPE '{LIKE_ESCAPE}') * ?")
            params += [pattern, weight]
    return (" + ".join(terms) or "0"), params


def _order(query: SearchQuery) -> tuple[str, list[object]]:
    score, params = _score(query)
    if query.match is None:
        return f"{score} DESC, updated_at DESC", params
    w = query.weights
    unindexed = ", ".join("0" for _ in range(UNINDEXED_COUNT))
    bm25 = f"bm25(search, {unindexed}, ?, ?, ?)"
    return f"{score} DESC, {bm25}, updated_at DESC", [*params, w.title, w.summary, w.body]


def _where(query: SearchQuery, hidden: Collection[str]) -> tuple[str, list[object]]:
    conditions: list[str] = []
    params: list[object] = []
    if query.match is not None:
        conditions.append("search MATCH ?")
        params.append(query.match)
    for pattern in query.likes:
        either = " OR ".join(f"{c} LIKE ? ESCAPE '{LIKE_ESCAPE}'" for c in INDEXED_COLUMNS)
        conditions.append(f"({either})")
        params += [pattern] * len(INDEXED_COLUMNS)
    if query.types:
        conditions.append(f"type IN ({', '.join('?' for _ in query.types)})")
        params += list(query.types)
    if hidden:
        condition, ids = leave_out("id", hidden)
        conditions.append(condition)
        params += ids
    return " AND ".join(conditions), params


def hit_of(conn: sqlite3.Connection, entity_id: str) -> Hit | None:
    """One object's index row as a hit, body included — None when it has no row."""
    row = conn.execute(
        "SELECT type, id, title, updated_at, body FROM search WHERE id = ?", (entity_id,)
    ).fetchone()
    if row is None:
        return None
    type_name, found_id, title, updated_at, body = row
    return Hit(str(type_name), str(found_id), str(title), str(updated_at), str(body))


def run(
    conn: sqlite3.Connection,
    query: SearchQuery,
    with_body: bool = False,
    hidden: Collection[str] = (),
) -> list[Hit]:
    """Hits ranked by where their words appear (see the module docstring).

    `with_body` also reads each hit's indexed body (up to the longest page) — only for callers
    that show an excerpt; the console's in-list search needs ids alone. Objects in `hidden`
    (sensitive items a connection may not read — #122) are left out inside the query, so the
    page and its ranks are those of the rest.
    """
    if query.match is None and not query.likes:
        return []
    where, where_params = _where(query, hidden)
    order, order_params = _order(query)
    body = "body" if with_body else "''"
    rows = conn.execute(
        f"SELECT type, id, title, updated_at, {body} FROM search "
        f"WHERE {where} ORDER BY {order}, id LIMIT ? OFFSET ?",
        [*where_params, *order_params, query.limit, query.offset],
    )
    return [Hit(str(t), str(i), str(title), str(at), str(b)) for t, i, title, at, b in rows]
