"""`[search]` in the config (#108) — ranking weights with defaults, checked like every section.
Synthetic values only."""

import pytest

from atrium.core.config.loader import ConfigError, parse_config
from atrium.core.contracts.search import SearchWeights

MINIMAL = {"company": {"name": "Example Co"}, "server": {"base_url": "http://localhost:8000"}}


def _search(**keys: object) -> dict[str, object]:
    return {**MINIMAL, "search": dict(keys)}


def _problems(raw: dict[str, object]) -> list[str]:
    with pytest.raises(ConfigError) as caught:
        parse_config(raw)
    return caught.value.problems


def test_no_search_section_takes_the_default_weights() -> None:
    weights = parse_config(MINIMAL).search.weights
    assert weights == SearchWeights()
    assert weights.title > weights.summary + weights.body  # a title beats summary-and-body
    assert weights.summary > weights.body


def test_weights_are_read_as_integers_or_decimals() -> None:
    config = parse_config(_search(title_weight=8, summary_weight=2.5, body_weight=0))
    assert config.search.weights == SearchWeights(title=8.0, summary=2.5, body=0.0)


def test_a_weight_left_out_keeps_its_default() -> None:
    config = parse_config(_search(title_weight=10))
    assert config.search.weights == SearchWeights(title=10.0)


@pytest.mark.parametrize(
    ("keys", "expected"),
    [
        ({"title_weight": "4"}, "search.title_weight: must be a number, got str"),
        ({"summary_weight": True}, "search.summary_weight: must be a number, got bool"),
        ({"body_weight": -1}, "search.body_weight: must be between 0 and 100; got -1"),
        ({"title_weight": 1000}, "search.title_weight: must be between 0 and 100; got 1000"),
        ({"title_weight": float("nan")}, "search.title_weight: must be between 0 and 100; got nan"),
        ({"weights": {"title": 4}}, "search.weights: is not a known setting"),
    ],
)
def test_bad_search_settings_name_the_key_and_reason(
    keys: dict[str, object], expected: str
) -> None:
    assert expected in _problems(_search(**keys))


def test_the_search_section_must_be_a_table() -> None:
    assert "search: must be a table" in _problems({**MINIMAL, "search": 4})
