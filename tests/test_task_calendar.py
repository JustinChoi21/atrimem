"""The calendar's dates and links (SCR-013 · issue 220): which days a month or week shows, where
Previous / Next / Today lead, and how tasks fall into days. Pure functions, no workspace."""

from datetime import date

import pytest

from atrium.app.web.task_calendar import (
    MONTH,
    WEEK,
    CalendarQuery,
    calendar_days,
    shift_month,
    shifted,
    visible_days,
    weekday_keys,
)
from atrium.core.registry import load_registry
from atrium.core.registry.screens import CALENDAR_FILTERS, calendar_screen

MONDAY, SUNDAY = 0, 6
PATH = "/tasks/calendar"


def test_a_month_grid_is_whole_weeks_from_the_week_of_the_first_to_the_week_of_the_last() -> None:
    # November 2026 starts on a Sunday and ends on a Monday.
    days = visible_days(MONTH, date(2026, 11, 18), MONDAY)
    assert (days[0], days[-1], len(days)) == (date(2026, 10, 26), date(2026, 12, 6), 42)
    days = visible_days(MONTH, date(2026, 11, 18), SUNDAY)
    assert (days[0], days[-1], len(days)) == (date(2026, 11, 1), date(2026, 12, 5), 35)


def test_a_month_that_fills_its_weeks_exactly_has_no_padding() -> None:
    # February 2026: Sunday the 1st to Saturday the 28th — four whole Sunday-first weeks.
    days = visible_days(MONTH, date(2026, 2, 10), SUNDAY)
    assert (days[0], days[-1], len(days)) == (date(2026, 2, 1), date(2026, 2, 28), 28)


def test_a_week_is_seven_days_from_the_companys_first_weekday() -> None:
    assert visible_days(WEEK, date(2026, 11, 18), MONDAY)[0] == date(2026, 11, 16)
    assert visible_days(WEEK, date(2026, 11, 18), SUNDAY)[0] == date(2026, 11, 15)
    across = visible_days(WEEK, date(2026, 12, 31), MONDAY)
    assert (across[0], across[-1]) == (date(2026, 12, 28), date(2027, 1, 3))


def test_previous_and_next_cross_year_boundaries() -> None:
    assert shift_month(date(2026, 12, 1), 1) == date(2027, 1, 1)
    assert shift_month(date(2027, 1, 1), -1) == date(2026, 12, 1)
    assert shifted(MONTH, date(2026, 3, 31), -1) == date(2026, 2, 1)  # no 31 February
    assert shifted(WEEK, date(2026, 12, 30), 1) == date(2027, 1, 6)
    assert shifted(WEEK, date(2026, 1, 2), -1) == date(2025, 12, 26)


def test_the_column_heads_start_with_the_first_weekday() -> None:
    assert weekday_keys(MONDAY)[0] == "tasks.calendar.weekday.mon"
    assert weekday_keys(SUNDAY)[:2] == ("tasks.calendar.weekday.sun", "tasks.calendar.weekday.mon")


def test_the_query_falls_back_to_month_and_today_and_drops_unknown_filters() -> None:
    query = CalendarQuery.parse({"view": "year", "date": "2026-13-01", "source": "ai"})
    assert (query.span, query.anchor, dict(query.filters)) == (MONTH, None, {})
    assert query.day(date(2026, 11, 18)) == date(2026, 11, 18)
    assert CalendarQuery.parse({"date": "0001-01-01"}).anchor is None  # too far to page from
    assert query.url(PATH) == PATH


def test_links_keep_the_view_and_the_filters() -> None:
    query = CalendarQuery.parse(
        {"view": "week", "date": "2026-11-18", "assignee": "me", "priority": "p1"}
    )
    assert query.filters == {"assignee": "me", "priority": "p1"}
    next_week = query.url(PATH, anchor=shifted(WEEK, date(2026, 11, 18), 1))
    assert next_week == f"{PATH}?view=week&date=2026-11-25&assignee=me&priority=p1"
    assert query.url(PATH, anchor=None) == f"{PATH}?view=week&assignee=me&priority=p1"
    assert query.url(PATH, span=MONTH) == f"{PATH}?date=2026-11-18&assignee=me&priority=p1"


def test_days_hold_their_tasks_and_know_the_period_and_today() -> None:
    rows: list[dict[str, str | None]] = [
        {"id": "T-1", "due": "2026-11-18"},
        {"id": "T-2", "due": "2026-10-31"},
        {"id": "T-3", "due": "2026-11-18"},
        {"id": "T-4", "due": None},
    ]
    days = {
        d.iso: d for d in calendar_days(MONTH, date(2026, 11, 1), MONDAY, date(2026, 11, 18), rows)
    }
    assert [r["id"] for r in days["2026-11-18"].tasks] == ["T-1", "T-3"]
    assert days["2026-11-18"].is_today and days["2026-11-18"].in_period
    assert not days["2026-10-31"].in_period and [r["id"] for r in days["2026-10-31"].tasks] == [
        "T-2"
    ]
    assert days["2026-11-18"].weekday_key == "tasks.calendar.weekday.wed"
    week = calendar_days(WEEK, date(2026, 11, 30), MONDAY, date(2026, 11, 18), [])
    assert all(d.in_period for d in week) and not any(d.is_today for d in week)


def test_the_calendar_screen_comes_from_the_task_type() -> None:
    screen = calendar_screen(load_registry(), "task", "due")
    assert (screen.path, screen.date_field) == ("/tasks/calendar", "due")
    assert tuple(f.name for f in screen.filters) == CALENDAR_FILTERS
    assert screen.title_key == "tasks.calendar.title"


def test_a_calendar_needs_a_date_field() -> None:
    with pytest.raises(ValueError, match="not a date field"):
        calendar_screen(load_registry(), "task", "title")
