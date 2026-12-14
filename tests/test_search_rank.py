"""Search ranking by where the words appear (#108 · ADR-014 Amendment) — synthetic pages only.

A word in a page's title outranks the same word in its summary, which outranks the word in the body
alone, however often a longer body repeats it. The weights come from the config's `[search]`; the
same order holds for short words (the `LIKE` path). Each page below is created after the ones it
must rank under, so "most recently updated first" can never be what puts it on top.
"""

from pathlib import Path

import pytest
from service_samples import ALL_TYPES, MEMBER, command, items, make_service

from atrium.core.contracts.records import JsonValue, Via
from atrium.core.contracts.search import SearchWeights
from atrium.core.service import Rejected, Service
from atrium.core.service.search import MAX_QUERY_WORDS

pytestmark = pytest.mark.integration
REPEATS = 30  # how often the long page's body says the word
EQUAL = SearchWeights(title=1.0, summary=1.0, body=1.0)
TITLE_UNCOUNTED = SearchWeights(title=0.0, summary=2.0, body=1.0)


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path, enabled=(*ALL_TYPES, "page"))


def page(service: Service, title: str, body: str, summary: str | None = None) -> str:
    fields: dict[str, JsonValue] = {"title": title, "body": body}
    if summary is not None:
        fields["summary"] = summary
    return service.apply(command("page.create", args=fields)).target


def ranked(service: Service, query: str) -> list[str]:
    return [str(h["id"]) for h in items(service.search(MEMBER, Via.MCP, query, ["page"]))]


def weighted(service: Service, weights: SearchWeights) -> Service:
    """The same workspace searched with other `[search]` weights."""
    return Service(service.conn, service.registry, service.active.names(), search_weights=weights)


def filler(service: Service) -> None:
    """Pages without the query words, so every word is rarer than "on every page"."""
    for n in range(1, 4):
        page(service, f"Filler note {n}", "Nothing to see in this note at all.")


def test_a_title_match_ranks_above_a_longer_page_that_repeats_the_word_in_its_body(
    service: Service,
) -> None:
    filler(service)
    titled = page(service, "Expense policy", "Who approves what, and by when.")
    repeated = page(service, "Travel notes", "The expense report lists each expense. " * REPEATS)
    assert ranked(service, "expense") == [titled, repeated]


def test_a_summary_match_ranks_above_a_body_only_match_and_below_a_title_match(
    service: Service,
) -> None:
    filler(service)
    titled = page(service, "Receipt archive", "Where scans go.")
    summarized = page(service, "Quarter close", "Steps.", summary="Receipt rules for the quarter")
    body_only = page(service, "Inbox", "Each receipt waits here. " * REPEATS)
    assert ranked(service, "receipt") == [titled, summarized, body_only]


def test_a_korean_title_match_ranks_above_a_body_that_repeats_the_word(service: Service) -> None:
    filler(service)
    titled = page(service, "회의록 작성 규칙", "누가 언제 쓰는지 적는다.")
    repeated = page(service, "주간 메모", "회의록을 올리고 회의록을 다시 읽는다. " * REPEATS)
    assert ranked(service, "회의록") == [titled, repeated]


def test_short_words_rank_title_then_summary_then_body_before_newest_first(
    service: Service,
) -> None:
    filler(service)
    titled = page(service, "경비 규정", "누가 승인하는지 적는다.")
    summarized = page(service, "분기 마감", "단계.", summary="경비 처리 한 줄 요약")
    body_only = page(service, "받은 편지함", "경비 경비 경비 " * REPEATS)
    assert ranked(service, "경비") == [titled, summarized, body_only]


def test_more_words_in_the_title_rank_higher(service: Service) -> None:
    filler(service)
    one = page(service, "Backup schedule", "Runs in the nightly window.")
    both = page(service, "Nightly backup schedule", "Runs at two.")
    body = page(service, "Ops log", "The nightly backup ran. " * REPEATS)
    assert ranked(service, "nightly backup") == [both, one, body]


def test_the_weights_come_from_the_config(service: Service) -> None:
    filler(service)
    titled = page(service, "Expense policy", "Who approves what, and by when.")
    repeated = page(service, "Travel notes", "The expense report lists each expense. " * REPEATS)
    assert ranked(weighted(service, TITLE_UNCOUNTED), "expense") == [repeated, titled]
    # Equal weights leave the order to bm25, where the repeating body wins (the #108 complaint).
    assert ranked(weighted(service, EQUAL), "expense") == [repeated, titled]


def test_the_console_list_search_still_narrows_to_the_matching_pages(service: Service) -> None:
    filler(service)
    titled = page(service, "Expense policy", "Who approves what.")
    summarized = page(service, "Quarter close", "Steps.", summary="Expense rules")
    listed = service.read(MEMBER, Via.WEB, "page.list", {"query": "expense"})
    assert {str(item["id"]) for item in items(listed)} == {titled, summarized}


# -- the console list search orders by the same rank (#111) ---------------------------------------


def listed(service: Service, **args: JsonValue) -> list[str]:
    return [str(item["id"]) for item in items(service.read(MEMBER, Via.WEB, "page.list", args))]


def alphabet_against_rank(service: Service) -> tuple[str, str, str]:
    """Three matches whose titles sort the other way round from their rank."""
    filler(service)
    titled = page(service, "Zulu expense policy", "Who approves what.")
    summarized = page(service, "Quarter close", "Steps.", summary="Expense rules")
    body_only = page(service, "Archive", "The expense report lists each expense. " * REPEATS)
    return titled, summarized, body_only


def test_the_list_search_orders_its_matches_like_search_without_a_sort(service: Service) -> None:
    titled, summarized, body_only = alphabet_against_rank(service)
    assert listed(service, query="expense") == [titled, summarized, body_only]
    assert listed(service, query="expense") == ranked(service, "expense")


def test_an_explicit_sort_still_orders_the_list_search_by_the_column(service: Service) -> None:
    titled, summarized, body_only = alphabet_against_rank(service)
    assert listed(service, query="expense", sort="title") == [body_only, summarized, titled]
    descending = listed(service, query="expense", sort="title", descending=True)
    assert descending == [titled, summarized, body_only]


def test_paging_the_ranked_list_search_neither_repeats_nor_skips(service: Service) -> None:
    expected = list(alphabet_against_rank(service))
    pages = [listed(service, query="expense", limit=1, cursor=str(n)) for n in range(3)]
    assert [found for each in pages for found in each] == expected


def test_search_and_the_list_search_refuse_a_query_past_the_word_cap(service: Service) -> None:
    """2026-12-12 internal security audit C6 — every word is one more index scan."""
    wide = " ".join(f"word{n}" for n in range(MAX_QUERY_WORDS + 1))
    with pytest.raises(Rejected) as searched:
        service.search(MEMBER, Via.MCP, wide)
    with pytest.raises(Rejected) as listed_:
        service.read(MEMBER, Via.WEB, "page.list", {"query": wide})
    for refused in (searched.value, listed_.value):
        assert [(e.field, e.code) for e in refused.errors] == [("query", "too_long")]
