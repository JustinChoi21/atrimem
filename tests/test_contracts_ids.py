"""Object id parsing and formatting (ARCHITECTURE §4.1)."""

import pytest

from atrium.core.contracts import (
    ChildId,
    ChildKind,
    EntityId,
    InvalidIdError,
    Prefix,
    parse_entity_id,
    parse_id,
)


@pytest.mark.parametrize("prefix", list(Prefix))
def test_every_prefix_round_trips(prefix: Prefix) -> None:
    text = f"{prefix.value}-42"
    parsed = parse_id(text)
    assert parsed == EntityId(prefix, 42)
    assert str(parsed) == text


def test_there_are_exactly_thirteen_prefixes() -> None:
    assert sorted(p.value for p in Prefix) == sorted("POBEJTMDKFSWC")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("T-42.3", ChildId(EntityId(Prefix.TASK, 42), ChildKind.NOTE, 3)),
        ("M-7.r2", ChildId(EntityId(Prefix.MEETING, 7), ChildKind.REVISION, 2)),
        ("W-5.r4", ChildId(EntityId(Prefix.PAGE, 5), ChildKind.REVISION, 4)),
    ],
)
def test_child_ids_round_trip(text: str, expected: ChildId) -> None:
    assert parse_id(text) == expected
    assert str(expected) == text


@pytest.mark.parametrize(
    "text",
    [
        "",
        "T42",
        "T-",
        "T-0",
        "T-042",
        "t-42",
        "X-1",
        "T-42.",
        "T-42.0",
        "T-42.r3",  # tasks have notes, not revisions
        "M-7.2",  # meetings have revisions, not notes
        "P-1.1",  # people have no child records
        "W-5.r04",
        " T-42",
        "T-42 ",
        "T-1-2",
    ],
)
def test_malformed_ids_are_rejected(text: str) -> None:
    with pytest.raises(InvalidIdError):
        parse_id(text)


def test_constructing_an_impossible_child_is_rejected() -> None:
    with pytest.raises(InvalidIdError):
        ChildId(EntityId(Prefix.PERSON, 1), ChildKind.NOTE, 1)
    with pytest.raises(InvalidIdError):
        EntityId(Prefix.TASK, 0)


def test_entity_id_parser_refuses_child_ids() -> None:
    assert parse_entity_id("O-12") == EntityId(Prefix.ORGANIZATION, 12)
    with pytest.raises(InvalidIdError):
        parse_entity_id("T-42.3")


def test_large_numbers_round_trip() -> None:
    assert str(parse_id("F-1234567")) == "F-1234567"
    assert str(parse_id("W-1234.r5678")) == "W-1234.r5678"
