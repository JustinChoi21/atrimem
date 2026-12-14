"""One reading cycle over every calendar of the account (ADR-025 ③ · REQ-035 · issue 245).

The reader copies Google events into Atrium events through the `[mirror]` connection; it never
writes to Google and never makes a task (outside text — 2026-12-12 security audit, C12). Per
calendar:

1. `events.list` with the calendar's `syncToken` (none yet, or 410 → the window again from
   `PAST_DAYS` ago; the state's `event_copies` turns a re-read into updates, never second copies).
2. A plain event → its copy (made, or updated when Google's `etag` moved). One starting more than
   `FUTURE_DAYS` ahead is left for later.
3. A recurring series (the master: it has `recurrence`) → its instances from `events.instances`
   between `PAST_DAYS` ago and `SERIES_DAYS` ahead, one copy each with the same `series`; changed
   exception instances keep their own times because Google gives them as they are. A copy of the
   series that Google no longer lists in the window is cancelled.
4. Deleted or cancelled in Google → the copy's `status = cancelled` (not withdrawn; links stay).

The whole cycle is planned first and stops before writing when it would make or change more than
`EVENT_LIMIT` copies or cancel more than `CANCEL_LIMIT` (ADR-024 ⑪ by kind); cursors move only after
the plan ran. Logs carry ids, never titles. Subscribed calendars (public holidays and the like) are
skipped (owner decision 3, 2026-12-13); config include/exclude comes with issue 246.
"""

import hashlib
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from integrations.gcal_sync.calendar_read import copy_fields, google_key
from integrations.gcal_sync.google import SyncTokenGone
from integrations.gcal_sync.google_calendars import CalendarInfo, CalendarSource, GoogleJson
from integrations.gcal_sync.state import EventCopy, StateStore

_log = logging.getLogger(__name__)
PAST_DAYS = 90
FUTURE_DAYS = 180
SERIES_DAYS = 90
EVENT_LIMIT = 200
CANCEL_LIMIT = 50
CANCELLED = "cancelled"
TOKEN_PREFIX = "calendar_token:"  # meta key per calendar
SERIES_DAY = "calendar_series_day"  # the local day the series windows last moved on
KEY_PREFIX = "gcal-event:"


class EventsAtrium(Protocol):
    async def create_event(self, fields: Mapping[str, Any], key: str) -> tuple[str, int]: ...

    async def update_event(
        self, event_id: str, fields: Mapping[str, Any], base_ver: int
    ) -> int: ...


class ReaderStop(Exception):
    """The cycle would change more than the limits allow; nothing was written."""

    def __init__(self, kind: str, count: int, limit: int) -> None:
        super().__init__(f"{count} event {kind} in one cycle (limit {limit}); nothing written")
        self.kind, self.count, self.limit = kind, count, limit


@dataclass
class ReaderReport:
    counts: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)

    def count(self, kind: str) -> None:
        self.counts[kind] = self.counts.get(kind, 0) + 1


@dataclass(frozen=True, slots=True)
class Write:
    """One planned copy write: a new copy (`copy` None) or a change to one."""

    key: str
    fields: dict[str, Any]
    copy: EventCopy | None
    series: str
    calendar_key: str

    @property
    def kind(self) -> str:
        if self.copy is None:
            return "created"
        return CANCELLED if self.fields.get("status") == CANCELLED else "updated"


@dataclass(frozen=True, slots=True)
class ReadPlan:
    writes: list[Write]
    tokens: dict[str, str]
    names: dict[str, str]  # calendar id → name, for the import's per-calendar counts
    day: str

    def counts(self) -> dict[str, dict[str, int]]:
        """Per calendar name, how many copies each kind of write makes."""
        found: dict[str, dict[str, int]] = {}
        for write in self.writes:
            per = found.setdefault(self.names.get(write.calendar_key, write.calendar_key), {})
            per[write.kind] = per.get(write.kind, 0) + 1
        return found

    def digest(self) -> str:
        """A short hash of what the plan writes — `--apply --plan` refuses another plan."""
        lines = sorted(f"{w.key}\t{w.kind}\t{w.fields.get('etag') or ''}" for w in self.writes)
        return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:12]


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def _starts_after(item: GoogleJson, limit: datetime) -> bool:
    start = item.get("start") or {}
    text = start.get("dateTime") or start.get("date")
    if not text:
        return False
    moment = datetime.fromisoformat(str(text))
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)) > limit


class CalendarReader:
    """The reading cycle over one Google account, one Atrium connection and one state file."""

    def __init__(
        self,
        google: CalendarSource,
        atrium: EventsAtrium,
        state: StateStore,
        clock: Callable[[], datetime],
        chosen: Callable[[CalendarInfo], bool] | None = None,
    ) -> None:
        self.google = google
        self.atrium = atrium
        self.state = state
        self.clock = clock
        self.chosen = chosen or (lambda calendar: not calendar.subscribed)
        self.report = ReaderReport()

    async def run_cycle(self) -> ReaderReport:
        """Plan, check the limits, write, then move the cursors on."""
        plan = self.plan()
        self._check(plan.writes)
        return await self.apply(plan)

    def plan(self) -> "ReadPlan":
        """Every write the chosen calendars ask for now — nothing written, no cursor moved (the
        import's `--dry-run` shows this, issue 246)."""
        self.report = ReaderReport()
        now = self.clock()
        writes: list[Write] = []
        tokens: dict[str, str] = {}
        names: dict[str, str] = {}
        for calendar in self.google.calendars():
            if not self.chosen(calendar):
                self.report.skipped.append(f"calendar {calendar.key}")
                continue
            found, tokens[calendar.key] = self._read(calendar, now)
            writes += self._daily(calendar, now, {w.key for w in found}) + found
            names[calendar.key] = calendar.name
        return ReadPlan(writes, tokens, names, now.date().isoformat())

    async def apply(self, plan: "ReadPlan") -> ReaderReport:
        """Write a plan (no limit check here — `run_cycle` checks; the import applies a plan the
        owner saw) and move the cursors on."""
        for write in plan.writes:
            await self._apply(write)
        for key, token in plan.tokens.items():
            self.state.put(TOKEN_PREFIX + key, token)
        self.state.put(SERIES_DAY, plan.day)
        return self.report

    def _daily(self, calendar: CalendarInfo, now: datetime, planned: set[str]) -> list[Write]:
        """Once a day the series windows move on a day: each known series' new instances."""
        if self.state.get(SERIES_DAY) in (None, now.date().isoformat()):
            return []
        writes: list[Write] = []
        for series in self.state.series_of(calendar.key):
            found = self._plan_series(calendar, {"id": series}, now)
            writes += [w for w in found if w.key not in planned]
        return writes

    def _read(self, calendar: CalendarInfo, now: datetime) -> tuple[list[Write], str]:
        token = self.state.get(TOKEN_PREFIX + calendar.key)
        since = _iso(now - timedelta(days=PAST_DAYS))
        try:
            items, next_token = self.google.events(calendar.key, token, since)
        except SyncTokenGone:
            _log.warning("calendar %s: sync token expired, reading the window again", calendar.key)
            items, next_token = self.google.events(calendar.key, None, since)
        planned: dict[str, Write] = {}
        for item in items:
            for write in self._plan_item(calendar, item, now):
                planned[write.key] = write
        return list(planned.values()), next_token

    def _plan_item(self, calendar: CalendarInfo, item: GoogleJson, now: datetime) -> list[Write]:
        if item.get("recurrence"):
            return self._plan_series(calendar, item, now)
        if item.get("status") == CANCELLED or "start" not in item:
            return self._plan_cancel(calendar, str(item["id"]))
        if _starts_after(item, now + timedelta(days=FUTURE_DAYS)):
            self.report.skipped.append(f"later event {item['id']}")
            return []
        return self._plan_copy(calendar, item)

    def _plan_copy(self, calendar: CalendarInfo, item: GoogleJson) -> list[Write]:
        key = google_key(calendar.key, str(item["id"]))
        copy = self.state.event_copy(key)
        fields = copy_fields(item, calendar.key, calendar.name, calendar.time_zone)
        if copy is not None and copy.etag == fields["etag"] and not copy.cancelled:
            return []
        series = str(item.get("recurringEventId") or "")
        return [Write(key, fields, copy, series, calendar.key)]

    def _plan_cancel(self, calendar: CalendarInfo, event_id: str) -> list[Write]:
        key = google_key(calendar.key, event_id)
        copy = self.state.event_copy(key)
        if copy is None or copy.cancelled:
            return []
        return [Write(key, {"status": CANCELLED}, copy, copy.series, calendar.key)]

    def _plan_series(
        self, calendar: CalendarInfo, master: GoogleJson, now: datetime
    ) -> list[Write]:
        series = str(master["id"])
        known = self.state.series_copies(calendar.key, series)
        if master.get("status") == CANCELLED:
            return [w for c in known for w in self._plan_cancel_copy(c)]
        start, end = _iso(now - timedelta(days=PAST_DAYS)), _iso(now + timedelta(days=SERIES_DAYS))
        instances = self.google.instances(calendar.key, series, start, end)
        writes: list[Write] = []
        listed: set[str] = set()
        for item in instances:
            item = {**item, "recurringEventId": item.get("recurringEventId") or series}
            listed.add(google_key(calendar.key, str(item["id"])))
            if item.get("status") == CANCELLED:
                writes += self._plan_cancel(calendar, str(item["id"]))
            else:
                writes += self._plan_copy(calendar, item)
        gone = [c for c in known if c.google_key not in listed and start <= c.start <= end]
        return writes + [w for c in gone for w in self._plan_cancel_copy(c)]

    def _plan_cancel_copy(self, copy: EventCopy) -> list[Write]:
        if copy.cancelled:
            return []
        return [Write(copy.google_key, {"status": CANCELLED}, copy, copy.series, copy.calendar_key)]

    def _check(self, writes: Iterable[Write]) -> None:
        kinds = [w.kind for w in writes]
        cancels = kinds.count(CANCELLED)
        changes = len(kinds) - cancels
        if changes > EVENT_LIMIT:
            raise ReaderStop("copies", changes, EVENT_LIMIT)
        if cancels > CANCEL_LIMIT:
            raise ReaderStop("cancellations", cancels, CANCEL_LIMIT)

    async def _apply(self, write: Write) -> None:
        cancelled = write.fields.get("status") == CANCELLED
        etag = str(write.fields.get("etag") or (write.copy.etag if write.copy else ""))
        start = str(write.fields.get("start") or (write.copy.start if write.copy else ""))
        if write.copy is None:
            fields = {k: v for k, v in write.fields.items() if v is not None}
            made, ver = await self.atrium.create_event(fields, _idempotency(write.key))
            copy = EventCopy(write.key, made, ver, etag, write.calendar_key, write.series)
            copy = replace(copy, start=start)
        else:
            ver = await self.atrium.update_event(write.copy.event_id, write.fields, write.copy.ver)
            copy = replace(write.copy, ver=ver, etag=etag, cancelled=cancelled, start=start)
        self.state.save_copy(copy)
        _log.info("event copy %s %s", copy.event_id, write.kind)
        self.report.count(write.kind)


def _idempotency(key: str) -> str:
    """A short, stable key for a copy's first write — Google ids can be long."""
    return KEY_PREFIX + hashlib.sha256(key.encode()).hexdigest()[:32]


Run = Callable[[], Awaitable[ReaderReport]]
