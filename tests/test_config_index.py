"""`[index] areas` in the config (#94) — page numbers are settings; an area's index page is
neither its own parent nor shared with another area. Synthetic values only."""

import pytest

from atrium.core.config.loader import ConfigError, parse_config
from atrium.core.config.schema import IndexArea

MINIMAL = {"company": {"name": "Example Co"}, "server": {"base_url": "http://localhost:8000"}}


def _areas(*areas: object) -> dict[str, object]:
    return {**MINIMAL, "index": {"areas": list(areas)}}


def _problems(raw: dict[str, object]) -> list[str]:
    with pytest.raises(ConfigError) as caught:
        parse_config(raw)
    return caught.value.problems


def test_no_index_section_means_no_areas() -> None:
    assert parse_config(MINIMAL).index.areas == ()


def test_areas_are_read_in_order() -> None:
    config = parse_config(
        _areas({"parent": "W-1", "page": "W-2"}, {"parent": "W-3", "page": "W-4"})
    )
    assert config.index.areas == (IndexArea("W-1", "W-2"), IndexArea("W-3", "W-4"))


def test_an_index_page_that_is_its_own_parent_is_refused() -> None:
    problems = _problems(_areas({"parent": "W-5", "page": "W-5"}))
    assert problems == [
        "index.areas[0].page: is the area's own parent page W-5 — choose another page"
    ]


def test_two_areas_cannot_share_an_index_page() -> None:
    problems = _problems(_areas({"parent": "W-1", "page": "W-9"}, {"parent": "W-3", "page": "W-9"}))
    assert problems == ["index.areas: each area needs its own index page; shared: W-9"]


@pytest.mark.parametrize(
    ("areas", "fragment"),
    [
        ("W-1", "index.areas: must be an array of tables"),
        (["W-1"], "index.areas[0]: must be a table with parent and page"),
        ([{"parent": "W-1"}], "index.areas[0].page: is required"),
        ([{"parent": "T-1", "page": "W-2"}], "index.areas[0].parent: has the wrong form: 'T-1'"),
        ([{"parent": "W-1", "page": "W-02"}], "index.areas[0].page: has the wrong form: 'W-02'"),
        ([{"parent": "W-1", "page": "W-2", "depth": 3}], "index.areas[0].depth: is not a known"),
    ],
)
def test_bad_areas_name_the_entry_and_reason(areas: object, fragment: str) -> None:
    raw = {**MINIMAL, "index": {"areas": areas}}
    assert any(p.startswith(fragment) for p in _problems(raw))


def test_unknown_index_keys_are_reported() -> None:
    raw = {**MINIMAL, "index": {"area": []}}
    assert _problems(raw) == ["index.area: is not a known setting"]


def test_the_map_page_cannot_be_an_index_page() -> None:
    raw = {**_areas({"parent": "W-1", "page": "W-3"}), "lint": {"map_page": "W-3"}}
    assert _problems(raw) == [
        "index.areas: W-3 is the [lint] map_page — the map is written by hand; "
        "choose another index page"
    ]
    fine = {**_areas({"parent": "W-1", "page": "W-3"}), "lint": {"map_page": "W-1"}}
    assert parse_config(fine).lint.map_page == "W-1"
