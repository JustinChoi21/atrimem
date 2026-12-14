"""Search query preparation — Korean and English substring search (ADR-014 ②③ · REQ-028·029).

- Text and query are NFC-normalized, so decomposed Hangul (NFD) finds the same syllables.
- The query splits on whitespace; every word must match (AND).
- Words of three or more characters go into one FTS5 `MATCH` over the trigram index, each as a
  quoted phrase — FTS5 operators typed by the user (`AND`, `*`, `"`, `-`, `NEAR`, `:`) are literal.
- Words of one or two characters cannot use the trigram index; they become `LIKE '%word%'` on the
  same table, with `%`, `_` and the escape character escaped.
- Ranking (#108): by where the words appear — each word adds the configured weight
  (`[search]`, `SearchWeights`) of every column it is in: title, summary, body — then `bm25` with
  the same weights when any `MATCH` word exists, then most recently updated first
  (`atrium/core/store/search_index.py`).
- Each hit carries an `excerpt` of its indexed body around the first matching word (#53).
- Cost limits (2026-12-12 internal security audit C6): repeated words count once, and a query
  longer than `MAX_QUERY_LENGTH` characters or with more than `MAX_QUERY_WORDS` distinct words is
  refused (`query_problem`) — each word is one more scan of the index.
- A query that is one object id and nothing else (`W-97`, ` w-97 `) names that object: `search` and
  a list's `query` put it first, ahead of the text matches (#115 — `named_id`).
"""

import re
import unicodedata
from collections.abc import Sequence

from atrium.core.contracts.ids import EntityId, InvalidIdError, parse_entity_id
from atrium.core.contracts.search import SearchWeights
from atrium.core.registry.validate import FieldError
from atrium.core.store.search_index import LIKE_ESCAPE, SearchQuery

TRIGRAM_LENGTH = 3  # shortest word the trigram index can match
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
MAX_QUERY_LENGTH = 500  # characters — far past any real search, short of a pasted document
MAX_QUERY_WORDS = 16  # distinct words; every word is one more FTS phrase or LIKE scan


def normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def words(query: str) -> list[str]:
    """The query's distinct words in order — a repeated word adds nothing to an AND."""
    return list(dict.fromkeys(normalize(query).split()))


def query_problem(query: str) -> FieldError | None:
    """`too_long` past `MAX_QUERY_LENGTH` characters or `MAX_QUERY_WORDS` distinct words."""
    if len(query) > MAX_QUERY_LENGTH:
        return FieldError("query", "too_long", {"max": MAX_QUERY_LENGTH})
    if len(words(query)) > MAX_QUERY_WORDS:
        return FieldError("query", "too_long", {"max_words": MAX_QUERY_WORDS})
    return None


def named_id(query: str) -> EntityId | None:
    """The object id the whole query spells — case and surrounding spaces aside — or None (#115)."""
    try:
        return parse_entity_id(normalize(query).strip().upper())
    except InvalidIdError:
        return None


def _phrase(word: str) -> str:
    return '"' + word.replace('"', '""') + '"'


def like_pattern(word: str) -> str:
    escaped = "".join(
        LIKE_ESCAPE + char if char in (LIKE_ESCAPE, "%", "_") else char for char in word
    )
    return f"%{escaped}%"


def prepare(
    query: str,
    types: Sequence[str],
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    weights: SearchWeights | None = None,
) -> SearchQuery | None:
    """The store query for `query`, or None when it has no words (blank queries do not search).
    `weights` rank the hits (the config's `[search]`; the defaults when None)."""
    found = words(query)
    if not found:
        return None
    long_words = [w for w in found if len(w) >= TRIGRAM_LENGTH]
    short_words = [w for w in found if len(w) < TRIGRAM_LENGTH]
    return SearchQuery(
        phrases=[_phrase(w) for w in long_words],
        likes=[like_pattern(w) for w in short_words],
        types=list(types),
        limit=max(1, min(limit, MAX_LIMIT)),
        offset=max(0, offset),
        weights=SearchWeights() if weights is None else weights,
    )


EXCERPT_LENGTH = 160  # characters of body around the first match in a search hit (#53)
EXCERPT_BEFORE = 60  # of those, how many come before the match
ELLIPSIS = "…"


def _first_match(text: str, query: str) -> int | None:
    """Offset of the earliest place any query word appears in `text` (case-insensitive)."""
    found = [
        hit.start()
        for word in words(query)
        if (hit := re.search(re.escape(word), text, re.IGNORECASE)) is not None
    ]
    return min(found) if found else None


def excerpt(body: str, query: str, length: int = EXCERPT_LENGTH) -> str:
    """A short, deterministic piece of `body` around the first place a query word appears — the
    beginning of `body` when no word appears there (the hit was in the title or summary).
    Whitespace runs become one space; `…` marks a cut end."""
    text = normalize(body)
    match = _first_match(text, query)
    start = 0 if match is None else max(0, match - EXCERPT_BEFORE)
    start = max(0, min(start, len(text) - length))
    end = min(len(text), start + length)
    piece = " ".join(text[start:end].split())
    head = ELLIPSIS if start > 0 else ""
    tail = ELLIPSIS if end < len(text) else ""
    return f"{head}{piece}{tail}" if piece else ""
