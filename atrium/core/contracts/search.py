"""Search ranking weights (#108) — a contract because `atrium/core/config` reads them from
`[search]` and
`atrium/core/store` ranks by them.

A hit's rank is first the sum, over the query's words, of the weight of every index column the word
appears in; `bm25` with the same column weights breaks ties, then the most recently updated. The
defaults double from field to field, so for one word a title match outranks a summary-and-body
match (4 > 2 + 1) and a summary match outranks a body-only match, however often the body repeats it.
"""

from dataclasses import dataclass

DEFAULT_TITLE_WEIGHT = 4.0
DEFAULT_SUMMARY_WEIGHT = 2.0
DEFAULT_BODY_WEIGHT = 1.0


@dataclass(frozen=True, slots=True)
class SearchWeights:
    """How much a query word found in each index column counts (`[search]` in the config)."""

    title: float = DEFAULT_TITLE_WEIGHT
    summary: float = DEFAULT_SUMMARY_WEIGHT
    body: float = DEFAULT_BODY_WEIGHT
