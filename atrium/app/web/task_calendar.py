"""Tasks' due-date calendar (SCR-013 · issue 220) — the dates and links behind `/tasks/calendar`.

Pure date work: which days a month or week view shows, where Previous / Next / Today lead, and how
tasks fall into days. `TaskPages` reads the tasks (`task.list`, as the viewer — the same read and
filters as the task list) and draws `task_calendar.html`. Every link this module builds keeps the
filters and the view, so they survive navigation.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode

from atrium.core.registry.screens import CALENDAR_FILTERS

MONTH, WEEK = "month", "week"
SPANS = (MONTH, WEEK)
SPAN, ANCHOR = "view", "date"  # query parameters: month or week · a day inside the period shown
DAYS_IN_WEEK = 7
MONTHS_IN_YEAR = 12
# Far enough from `date.min` · `date.max` that a shifted period or a padded month never overflows.
EARLIEST = date(1000, 1, 1)
LATEST = date(9998, 12, 1)
WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_KEYS = tuple(f"tasks.calendar.weekday.{d}" for d in WEEKDAY_NAMES)
MONTH_KEYS = tuple(f"tasks.calendar.month_name.m{m}" for m in range(1, MONTHS_IN_YEAR + 1))


@dataclass(frozen=True, slots=True)
class Day:
    """One cell: a day, whether it belongs to the period shown, and its tasks' rows."""

    day: date
    in_period: bool  # false for the neighbouring months' days that pad a month grid
    is_today: bool
    tasks: tuple[Mapping[str, Any], ...]

    @property
    def iso(self) -> str:
        return self.day.isoformat()

    @property
    def weekday_key(self) -> str:
        return WEEKDAY_KEYS[self.day.weekday()]


@dataclass(frozen=True, slots=True)
class CalendarQuery:
    """The calendar's query string: view, anchor day and the task list's filters."""

    span: str = MONTH
    anchor: date | None = None  # None = today (links stay short and "Today" keeps working)
    filters: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, params: Mapping[str, str]) -> "CalendarQuery":
        """Unknown views fall back to month, a bad or far-off date to today, unknown filters
        are dropped."""
        span = params.get(SPAN, MONTH)
        return cls(
            span=span if span in SPANS else MONTH,
            anchor=parse_day(params.get(ANCHOR, "")),
            filters={n: params[n] for n in CALENDAR_FILTERS if params.get(n)},
        )

    def day(self, today: date) -> date:
        return self.anchor or today

    def params(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if self.span != MONTH:
            out[SPAN] = self.span
        if self.anchor is not None:
            out[ANCHOR] = self.anchor.isoformat()
        return out | dict(self.filters)

    def url(self, path: str, **changes: Any) -> str:
        query = urlencode(replace(self, **changes).params())
        return f"{path}?{query}" if query else path


def parse_day(value: str) -> date | None:
    try:
        found = date.fromisoformat(value)
    except ValueError:
        return None
    return found if EARLIEST <= found <= LATEST else None


def week_start_of(day: date, week_start: int) -> date:
    """The first day of `day`'s week; `week_start` is 0 for Monday, 6 for Sunday."""
    return day - timedelta(days=(day.weekday() - week_start) % DAYS_IN_WEEK)


def visible_days(span: str, anchor: date, week_start: int) -> tuple[date, ...]:
    """A week: its seven days. A month: whole weeks from the week of the 1st to the week of the
    last day, so the grid has no gaps (the days of the neighbouring months are shown dimmed)."""
    if span == WEEK:
        first = week_start_of(anchor, week_start)
        return tuple(first + timedelta(days=n) for n in range(DAYS_IN_WEEK))
    start = week_start_of(anchor.replace(day=1), week_start)
    end = shift_month(anchor.replace(day=1), 1) - timedelta(days=1)
    days = (end - start).days + 1
    weeks = -(-days // DAYS_IN_WEEK)
    return tuple(start + timedelta(days=n) for n in range(weeks * DAYS_IN_WEEK))


def shift_month(first: date, step: int) -> date:
    """The 1st of the month `step` months from `first`'s month."""
    months = first.year * MONTHS_IN_YEAR + first.month - 1 + step
    return date(months // MONTHS_IN_YEAR, months % MONTHS_IN_YEAR + 1, 1)


def shifted(span: str, anchor: date, step: int) -> date:
    """Previous (-1) or next (+1) period: a month goes to its 1st, a week moves 7 days."""
    if span == WEEK:
        return anchor + timedelta(days=DAYS_IN_WEEK * step)
    return shift_month(anchor.replace(day=1), step)


def weekday_keys(week_start: int) -> tuple[str, ...]:
    """The column heads in order, starting with the company's first day of the week."""
    return WEEKDAY_KEYS[week_start:] + WEEKDAY_KEYS[:week_start]


def by_day(rows: Iterable[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """Rows keyed by their `due` (an ISO date), each day's rows in the order given."""
    found: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        due = row.get("due")
        if isinstance(due, str):
            found.setdefault(due, []).append(row)
    return found


def calendar_days(
    span: str,
    anchor: date,
    week_start: int,
    today: date,
    rows: Iterable[Mapping[str, Any]],
) -> tuple[Day, ...]:
    """The cells of the view, each holding the rows due that day."""
    grouped = by_day(rows)
    return tuple(
        Day(
            day,
            in_period=span == WEEK or day.month == anchor.month,
            is_today=day == today,
            tasks=tuple(grouped.get(day.isoformat(), ())),
        )
        for day in visible_days(span, anchor, week_start)
    )
