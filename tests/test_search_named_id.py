"""A search whose whole query is one object id lists that object first (#115) — synthetic data only.

Agents name pages and tasks by id (`W-1`, `T-1`). Searching such an id finds the pages that mention
it; the object itself has no reason to match its own id, so it comes first ahead of them — in
`<type>.list` with `query` (the console's list search, the MCP `list` tool) and in `search`. An id
that does not exist, or names a retracted object while retracted ones are hidden, searches as text.
"""

from pathlib import Path

import pytest
from service_samples import ALL_TYPES, MEMBER, as_object, command, items, make_service

from atrium.core.contracts.ids import EntityId, Prefix
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.service import Service
from atrium.core.service.search import named_id

pytestmark = pytest.mark.integration


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path, enabled=(*ALL_TYPES, "page"))


def page(service: Service, title: str, body: str) -> str:
    return service.apply(command("page.create", args={"title": title, "body": body})).target


def task(service: Service, title: str) -> str:
    return service.apply(command("task.create", args={"title": title})).target


def listed(service: Service, type_name: str = "page", **args: JsonValue) -> list[str]:
    found = service.read(MEMBER, Via.WEB, f"{type_name}.list", args)
    return [str(item["id"]) for item in items(found)]


def searched(
    service: Service,
    query: str,
    types: list[str],
    limit: int | None = None,
    cursor: str | None = None,
) -> list[str]:
    found = service.search(MEMBER, Via.MCP, query, types, limit=limit, cursor=cursor)
    return [str(h["id"]) for h in items(found)]


def named_and_mentions(service: Service) -> tuple[str, str, str]:
    """A page that never says its own id, and two pages that mention it."""
    named = page(service, "Kickoff plan", "Agenda and owners.")
    first = page(service, "Weekly notes", f"We agreed on {named} today.")
    second = page(service, "Retro", f"Follow {named} next time, as {named} says.")
    return named, first, second


# -- which queries name an object ------------------------------------------------------------------


@pytest.mark.parametrize("query", ["W-97", "w-97", "  W-97 ", "\tw-97\n"])
def test_a_whole_query_that_spells_an_id_names_that_object(query: str) -> None:
    assert named_id(query) == EntityId(Prefix.PAGE, 97)


@pytest.mark.parametrize(
    "query", ["W-97 plan", "W-97.r2", "T-3.1", "X-5", "W-0", "W 97", "W97", ""]
)
def test_other_queries_name_nothing(query: str) -> None:
    assert named_id(query) is None


# -- list with query -------------------------------------------------------------------------------


@pytest.mark.parametrize("spelled", [str.upper, str.lower, lambda text: f"  {text} "])
def test_the_list_search_puts_the_named_page_first_then_the_pages_that_mention_it(
    service: Service, spelled: object
) -> None:
    named, first, second = named_and_mentions(service)
    page(service, "Unrelated", "Nothing here.")
    assert callable(spelled)
    found = listed(service, query=spelled(named))
    assert found[0] == named and set(found[1:]) == {first, second}
    total = as_object(service.read(MEMBER, Via.WEB, "page.list", {"query": named}))["total"]
    assert total == 3


def test_the_named_page_stays_first_under_an_explicit_sort(service: Service) -> None:
    named, first, second = named_and_mentions(service)
    assert listed(service, query=named, sort="title") == [named, second, first]
    assert listed(service, query=named, sort="title", descending=True) == [named, first, second]


def test_paging_the_list_search_shows_the_named_page_once(service: Service) -> None:
    named, *_ = named_and_mentions(service)
    pages = [listed(service, query=named, limit=1, cursor=str(n)) for n in range(4)]
    flat = [found for each in pages for found in each]
    assert flat[0] == named and len(flat) == len(set(flat)) == 3


def test_the_task_list_search_puts_the_named_task_first(service: Service) -> None:
    named = task(service, "Send the quote")
    mentioning = task(service, f"Follow up on {named}")
    assert listed(service, "task", query=named) == [named, mentioning]
    assert listed(service, "task", query=named.lower()) == [named, mentioning]


def test_a_page_id_does_not_put_a_page_into_the_task_list(service: Service) -> None:
    named, *_ = named_and_mentions(service)
    assert listed(service, "task", query=named) == []


def test_an_unknown_id_lists_the_text_matches_without_error(service: Service) -> None:
    page(service, "Weekly notes", "We agreed on W-99 today.")
    expected = searched(service, "W-99", ["page"])
    assert listed(service, query="W-99") == expected and len(expected) == 1


def test_a_retracted_named_page_is_left_out_while_retracted_pages_are_hidden(
    service: Service,
) -> None:
    named, first, second = named_and_mentions(service)
    service.apply(command("page.retract", target=named, reason="Duplicate"))
    assert set(listed(service, query=named)) == {first, second}
    assert listed(service, query=named, include_retracted=True)[0] == named


def test_other_filters_still_apply_to_the_named_page(service: Service) -> None:
    named, first, _ = named_and_mentions(service)
    service.apply(command("page.revise", target=first, kind="guide"))
    assert listed(service, query=named, filters={"kind": "guide"}) == [first]


# -- search ----------------------------------------------------------------------------------------


def test_search_returns_the_named_page_first_with_an_excerpt(service: Service) -> None:
    named, first, second = named_and_mentions(service)
    found = items(service.search(MEMBER, Via.MCP, f" {named.lower()} ", ["page", "task"]))
    assert found[0]["id"] == named
    assert {h["id"] for h in found[1:]} == {first, second}
    assert found[0]["title"] == "Kickoff plan" and found[0]["excerpt"] == "Agenda and owners."


def test_search_returns_the_named_task_first(service: Service) -> None:
    named = task(service, "Send the quote")
    mentioning = page(service, "Sales notes", f"Waiting on {named}.")
    assert searched(service, named, ["page", "task"]) == [named, mentioning]


def test_search_skips_the_named_object_when_its_type_is_not_searched(service: Service) -> None:
    named, *_ = named_and_mentions(service)
    assert searched(service, named, ["task"]) == []


def test_paging_search_shows_the_named_page_once_and_every_match(service: Service) -> None:
    named, *_ = named_and_mentions(service)
    whole = searched(service, named, ["page"])
    pages = [searched(service, named, ["page"], limit=1, cursor=str(n)) for n in range(4)]
    assert [found for each in pages for found in each] == whole
    assert whole[0] == named and len(whole) == len(set(whole)) == 3


def test_search_for_an_unknown_or_retracted_id_is_a_text_search(service: Service) -> None:
    named, first, second = named_and_mentions(service)
    assert searched(service, "W-99", ["page"]) == []
    service.apply(command("page.retract", target=named, reason="Duplicate"))
    assert set(searched(service, named, ["page"])) == {first, second}
