"""Search query preparation (ADR-014 ③) — pure functions, no database."""

import unicodedata

from atrium.core.service.search import (
    MAX_LIMIT,
    MAX_QUERY_LENGTH,
    MAX_QUERY_WORDS,
    like_pattern,
    prepare,
    query_problem,
    words,
)


def test_query_is_nfc_normalized_and_split_on_whitespace() -> None:
    decomposed = unicodedata.normalize("NFD", "회의록  고객\t계약")
    assert words(decomposed) == ["회의록", "고객", "계약"]


def test_long_words_become_one_match_of_quoted_phrases_and_short_words_likes() -> None:
    query = prepare("회의록 고객 Atrium 세", ["person"])
    assert query is not None
    assert query.match == '"회의록" AND "Atrium"'
    assert list(query.likes) == ["%고객%", "%세%"]
    assert list(query.types) == ["person"]


def test_fts5_operator_characters_stay_literal() -> None:
    query = prepare('"quoted" NEAR( a*b -x col:val', [])
    assert query is not None
    assert query.match == '"""quoted""" AND "NEAR(" AND "a*b" AND "col:val"'
    assert list(query.likes) == ["%-x%"]


def test_like_wildcards_and_the_escape_character_are_escaped() -> None:
    assert like_pattern("%") == "%\\%%"
    assert like_pattern("a_") == "%a\\_%"
    assert like_pattern("\\") == "%\\\\%"


def test_blank_query_does_not_search() -> None:
    assert prepare("   \n ", []) is None


def test_limit_and_offset_are_kept_in_range() -> None:
    query = prepare("abc", [], limit=10_000, offset=-5)
    assert query is not None
    assert (query.limit, query.offset) == (MAX_LIMIT, 0)


# -- cost limits (2026-12-12 internal security audit C6) -----------------------------------------


def test_a_repeated_word_counts_once() -> None:
    assert words("abc ABC abc 회의 회의") == ["abc", "ABC", "회의"]
    query = prepare(" ".join(["회의록"] * 1_000), [])
    assert query is not None and query.match == '"회의록"'


def test_a_query_past_the_length_or_word_cap_is_a_problem() -> None:
    assert query_problem("x" * MAX_QUERY_LENGTH) is None
    too_long = query_problem("x" * (MAX_QUERY_LENGTH + 1))
    assert too_long is not None and too_long.code == "too_long"
    widest = " ".join(f"w{n}" for n in range(MAX_QUERY_WORDS))
    assert query_problem(widest) is None
    too_wide = query_problem(widest + " one-more")
    assert too_wide is not None and too_wide.field == "query" and too_wide.code == "too_long"
    assert query_problem(" ".join(["same"] * (MAX_QUERY_WORDS * 4))) is None
