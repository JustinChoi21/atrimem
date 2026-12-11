"""The shared list query and macro (SCREENS §1 · REQ-023) — links keep the rest of the query."""

from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

from atrium.app.web.listing import Column, Filter, FilterOption, ListQuery, ListView
from atrium.app.web.templates import Renderer
from atrium.core.i18n import Catalog

COLUMNS = (Column("name", "types.person.fields.name"), Column("kind", "types.person.fields.kind"))
KIND = Filter(
    "kind",
    "types.person.fields.kind",
    (
        FilterOption("member", "types.person.values.kind.member"),
        FilterOption("contact", "types.person.values.kind.contact"),
    ),
)
ROLE = Filter("role", "types.person.fields.role", ())


def _params(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def test_parse_reads_known_parameters_and_drops_the_rest() -> None:
    query = ListQuery.parse(
        {"q": " 회의록 ", "kind": "member", "bogus": "x", "page": "abc", "desc": "1"}, ["kind"]
    )
    assert query.search == "회의록"
    assert query.filters == {"kind": "member"}
    assert query.page == 1
    assert query.descending


def test_parse_never_goes_below_page_one() -> None:
    assert ListQuery.parse({"page": "-4"}, []).page == 1


def _view(total: int = 120, **params: str) -> ListView:
    return ListView(
        "/people", ListQuery.parse(params, ["kind", "role"]), COLUMNS, (KIND, ROLE), total
    )


def test_a_chip_removes_only_its_own_filter_and_returns_to_page_one() -> None:
    view = _view(q="dana", kind="member", role="admin", page="2")
    chips = {c.label_key: c for c in view.chips()}
    kind = chips["types.person.fields.kind"]
    assert kind.value_key == "types.person.values.kind.member"
    assert _params(kind.remove_url) == {"q": "dana", "role": "admin"}


def test_sort_headers_sort_ascending_then_flip_the_current_column() -> None:
    links = {link.column.name: link for link in _view(sort="name").sort_links()}
    assert _params(links["name"].url) == {"sort": "name", "desc": "1"}
    assert _params(links["kind"].url) == {"sort": "kind"}
    assert links["name"].current and not links["name"].descending


def test_a_default_sort_shows_as_current_and_flips_without_entering_the_urls() -> None:
    view = replace(_view(kind="member"), default_sort=("kind", True))
    links = {link.column.name: link for link in view.sort_links()}
    assert links["kind"].current and links["kind"].descending
    assert _params(links["kind"].url) == {"kind": "member", "sort": "kind"}
    assert _params(links["name"].url) == {"kind": "member", "sort": "name"}
    assert not links["name"].current
    assert "sort" not in _params(view.page_url(2)) and "sort" not in _params(view.retracted_url())


def test_a_default_sort_gives_way_to_a_chosen_sort_and_to_a_search() -> None:
    chosen = replace(_view(sort="name"), default_sort=("kind", True))
    assert [link.current for link in chosen.sort_links()] == [True, False]
    searched = replace(_view(q="dana"), default_sort=("kind", True))
    assert not any(link.current for link in searched.sort_links())
    assert searched.query.ordered(("kind", True)) == (None, False)


def test_pages_and_the_retracted_toggle_keep_the_query() -> None:
    view = _view(total=120, kind="contact")
    assert view.pages == 3
    assert _params(view.page_url(2)) == {"kind": "contact", "page": "2"}
    assert _params(view.retracted_url()) == {"kind": "contact", "retracted": "1"}
    assert view.clear_url() == "/people"


def _render(catalog: Catalog, view: ListView, rows: list[dict[str, str]]) -> str:
    renderer = Renderer(catalog)
    template = renderer.env.from_string(
        '{% from "_list.html" import list_query with context %}'
        "{{ list_query(view, rows, 'home.empty.title', 'home.empty.body') }}"
    )
    return template.render(view=view, rows=rows, locale="en")


def test_the_macro_draws_search_filters_chips_headers_count_and_pages(catalog: Catalog) -> None:
    html = _render(
        catalog,
        _view(kind="member", sort="name"),
        [{"name": "Dana Example", "kind": "Team member"}],
    )
    assert 'type="search" name="q"' in html
    assert "<summary>Filters</summary>" in html
    assert "Kind: Team member" in html
    assert 'aria-sort="ascending"' in html
    assert "120 results" in html
    assert "Page 1 of 3" in html
    assert 'data-label="Name">Dana Example</td>' in html


def test_an_empty_filtered_list_offers_to_clear_filters(catalog: Catalog) -> None:
    html = _render(catalog, _view(total=0, kind="member"), [])
    assert "No matches" in html and 'href="/people">Clear filters' in html


def test_an_empty_list_shows_its_empty_state(catalog: Catalog) -> None:
    html = _render(catalog, _view(total=0), [])
    assert "Nothing here yet" in html and "0 results" in html


def test_row_values_are_escaped(catalog: Catalog) -> None:
    html = _render(catalog, _view(total=1), [{"name": "<script>x</script>", "kind": ""}])
    assert "<script>x" not in html and "&lt;script&gt;" in html
