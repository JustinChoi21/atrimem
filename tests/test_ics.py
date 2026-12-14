"""`atrium/core/domain/ics.py` — iCalendar text for the task feed (RFC 5545 · ADR-023 ④): line
folding at 75 octets, TEXT escaping, all-day dates and the calendar's frame. Synthetic values."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from atrium.core.domain.ics import (
    CRLF,
    MAX_LINE_OCTETS,
    AllDayEvent,
    IcsError,
    calendar,
    escape_text,
    event_lines,
    fold,
    unfold,
)

STAMP = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)


def event(**changes: object) -> AllDayEvent:
    base: dict[str, object] = {
        "uid": "T-7@example.com",
        "day": date(2026, 12, 20),
        "summary": "[p2] Sample errand",
        "stamp": STAMP,
        "url": "https://atrium.example.com/tasks/T-7",
        "description": "https://atrium.example.com/tasks/T-7",
        "priority": 5,
    }
    return AllDayEvent(**(base | changes))  # type: ignore[arg-type]


def physical_lines(text: str) -> list[str]:
    assert text.endswith(CRLF)
    return text.split(CRLF)[:-1]


# -- folding --------------------------------------------------------------------------------------


def test_a_short_line_is_kept_whole_and_ends_in_crlf() -> None:
    assert fold("SUMMARY:short") == "SUMMARY:short\r\n"


def test_a_line_of_exactly_75_octets_is_not_folded() -> None:
    line = "X" * MAX_LINE_OCTETS
    assert fold(line) == line + CRLF


def test_a_long_line_folds_at_75_octets_with_a_leading_space() -> None:
    line = "DESCRIPTION:" + "a" * 200
    lines = physical_lines(fold(line))
    assert len(lines) > 1
    assert all(len(p.encode("utf-8")) <= MAX_LINE_OCTETS for p in lines)
    assert len(lines[0].encode("utf-8")) == MAX_LINE_OCTETS
    assert all(p.startswith(" ") for p in lines[1:])
    assert unfold(fold(line)) == [line]


def test_folding_never_splits_a_multibyte_character() -> None:
    line = "SUMMARY:" + "할 일 견본 " * 30 + "🗓️" * 10
    folded = fold(line)
    for physical in physical_lines(folded):
        assert len(physical.encode("utf-8")) <= MAX_LINE_OCTETS
        physical.encode("utf-8").decode("utf-8")  # each piece is whole characters
    assert unfold(folded) == [line]


# -- escaping -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "escaped"),
    [
        ("a, b; c", "a\\, b\\; c"),
        ("back\\slash", "back\\\\slash"),
        ("two\nlines", "two\\nlines"),
        ("windows\r\nbreak", "windows\\nbreak"),
        ("old\rmac", "old\\nmac"),
        ("tab\tkept", "tab\tkept"),
        ("bell\x07 and del\x7f gone", "bell and del gone"),
        ("한글 그대로", "한글 그대로"),
    ],
)
def test_text_values_are_escaped(raw: str, escaped: str) -> None:
    assert escape_text(raw) == escaped


def test_a_summary_with_a_line_break_stays_one_content_line() -> None:
    text = calendar([event(summary="first\nsecond; third")], "-//Sample//EN")
    assert "SUMMARY:first\\nsecond\\; third" in unfold(text)


def test_a_url_with_a_line_break_is_refused() -> None:
    with pytest.raises(IcsError):
        event_lines(event(url="https://atrium.example.com/x\r\nX-EVIL:1"))


# -- dates ----------------------------------------------------------------------------------------


def test_an_all_day_event_ends_on_the_next_day() -> None:
    lines = event_lines(event(day=date(2026, 12, 31)))
    assert "DTSTART;VALUE=DATE:20261231" in lines
    assert "DTEND;VALUE=DATE:20270101" in lines


def test_a_leap_day_ends_on_the_first_of_march() -> None:
    lines = event_lines(event(day=date(2028, 2, 29)))
    assert "DTEND;VALUE=DATE:20280301" in lines


def test_the_stamp_is_written_in_utc() -> None:
    seoul = timezone(timedelta(hours=9))
    lines = event_lines(event(stamp=datetime(2026, 12, 13, 2, 30, tzinfo=seoul)))
    assert "DTSTAMP:20261212T173000Z" in lines
    naive = event_lines(event(stamp=datetime(2026, 12, 12, 9, 30)))
    assert "DTSTAMP:20261212T093000Z" in naive


# -- UID and the frame ----------------------------------------------------------------------------


def test_the_uid_is_the_one_given_whatever_else_changes() -> None:
    before = event_lines(event())
    after = event_lines(
        event(summary="[p1] Renamed", day=date(2027, 1, 5), stamp=datetime.now(UTC))
    )
    uid = [line for line in before if line.startswith("UID:")]
    assert uid == ["UID:T-7@example.com"]
    assert [line for line in after if line.startswith("UID:")] == uid


def test_priority_out_of_range_is_refused_and_none_is_left_out() -> None:
    with pytest.raises(IcsError):
        event_lines(event(priority=10))
    assert not any(line.startswith("PRIORITY") for line in event_lines(event(priority=None)))


def test_a_calendar_has_the_frame_and_every_event_in_order() -> None:
    text = calendar([event(), event(uid="T-8@example.com")], "-//Sample//EN", "Mine")
    lines = unfold(text)
    assert lines[:5] == [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sample//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    assert "X-WR-CALNAME:Mine" in lines and lines[-1] == "END:VCALENDAR"
    uids = [line for line in lines if line.startswith("UID:")]
    assert uids == ["UID:T-7@example.com", "UID:T-8@example.com"]
    assert lines.count("BEGIN:VEVENT") == lines.count("END:VEVENT") == 2
    assert "\n" not in text.replace(CRLF, "")  # every line ends in CRLF, never a bare LF


def test_an_empty_calendar_is_still_valid() -> None:
    assert unfold(calendar([], "-//Sample//EN")) == [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sample//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "END:VCALENDAR",
    ]
