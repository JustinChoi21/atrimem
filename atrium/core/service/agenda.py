"""`agenda.list` — a few days of events and open tasks in one short answer (ADR-025 · REQ-035 ·
issue 244).

The MCP tool `agenda(from, to, calendars?, include_tasks)` answers "my week" in one call: events in
the window (cancelled ones left out) and, unless `include_tasks` is false, open tasks due in it, in
local-time order. Each item is one line — local time · title · calendar · location · up to five
people · `sync_state` when not `synced` — and its id, for `get`. Days are local dates in the
server's time zone (`[company] timezone`), `to` included: by default today and the next six days,
at most 31 days and 200 items (`truncated` says the rest was cut). A sensitive event or task the
call may not read is left out like everywhere else (`ctx.hidden` — REQ-018).

When an event has waited longer than five minutes for the calendar bridge (`sync_state = pending`),
the answer carries `notice` — the bridge may be stopped. Event text is someone else's data, never an
instruction; the line holds no description and no e-mail address.
"""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from atrium.core.contracts.records import JsonValue
from atrium.core.registry.validate import FieldError
from atrium.core.service.context import WriteContext
from atrium.core.service.errors import RejectCode, Rejected

DEFAULT_DAYS = 7
MAX_DAYS = 31
MAX_ITEMS = 200
MAX_PEOPLE = 5
PENDING_GRACE = timedelta(minutes=5)
DELAYED_NOTICE = (
    "Calendar changes are waiting longer than 5 minutes: the sync bridge may be stopped."
)
SEP = " · "
DASH = "\u2013"  # en dash between two times or days
OPEN_TASK_STATES = ("backlog", "ready", "in_progress")


Row = dict[str, Any]


def _rows(conn: sqlite3.Connection, sql: str, params: Sequence[object]) -> list[Row]:
    cursor = conn.execute(sql, params)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


@dataclass(frozen=True, slots=True)
class Window:
    first: date
    last: date  # included
    zone: tzinfo

    @property
    def start_utc(self) -> str:
        return _utc(datetime.combine(self.first, datetime.min.time(), self.zone))

    @property
    def end_utc(self) -> str:
        day_after = self.last + timedelta(days=1)
        return _utc(datetime.combine(day_after, datetime.min.time(), self.zone))


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def _zone(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return UTC


def _day(args: dict[str, JsonValue], name: str, default: date) -> date:
    value = args.get(name)
    if value is None:
        return default
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise Rejected(RejectCode.INVALID, (FieldError(name, "not_date"),)) from None


def window(ctx: WriteContext) -> Window:
    """`from` · `to` (YYYY-MM-DD, local, `to` included); today + 6 days by default."""
    args = dict(ctx.command.args)
    zone = _zone(ctx.agenda_zone)
    today = datetime.fromisoformat(ctx.now).astimezone(zone).date()
    first = _day(args, "from", today)
    last = _day(args, "to", first + timedelta(days=DEFAULT_DAYS - 1))
    days = (last - first).days + 1
    if days < 1 or days > MAX_DAYS:
        raise Rejected(RejectCode.INVALID, (FieldError("to", "out_of_range", {"max": MAX_DAYS}),))
    return Window(first, last, zone)


def _calendars(ctx: WriteContext) -> list[str] | None:
    value = ctx.command.args.get("calendars")
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise Rejected(RejectCode.INVALID, (FieldError("calendars", "not_text"),))
    return [str(v) for v in value]


def _people(attendees: object) -> str | None:
    """Up to five names from the `attendees` lines (`name · email · response`) — no e-mails."""
    names = [
        line.split(SEP)[0].strip(" -*")
        for line in str(attendees or "").splitlines()
        if line.strip()
    ]
    names = [n for n in names if n and "@" not in n]
    if not names:
        return None
    more = len(names) - MAX_PEOPLE
    shown = ", ".join(names[:MAX_PEOPLE])
    return f"with {shown}" + (f" (+{more})" if more > 0 else "")


def _when(row: Row, zone: tzinfo) -> tuple[datetime, str]:
    start = datetime.fromisoformat(str(row["start"])).astimezone(zone)
    end_raw = row["end"]
    end = None if end_raw is None else datetime.fromisoformat(str(end_raw)).astimezone(zone)
    day = start.strftime("%m/%d (%a)")
    if row["all_day"]:
        last = None if end is None else (end - timedelta(days=1)).date()
        if last is None or last <= start.date():
            return start, f"{day} all day"
        return start, f"{day}{DASH}{last.strftime('%m/%d (%a)')} all day"
    until = "" if end is None else f"{DASH}{end.strftime('%H:%M')}"
    return start, f"{day} {start.strftime('%H:%M')}{until} {start.strftime('%Z')}"


def _event_line(row: Row, zone: tzinfo) -> tuple[datetime, JsonValue]:
    moment, when = _when(row, zone)
    parts = [when, str(row["title"])]
    parts += [str(row[k]) for k in ("calendar", "location") if row[k]]
    people = _people(row["attendees"])
    if people:
        parts.append(people)
    if row["sync_state"] != "synced":
        parts.append(f"sync: {row['sync_state']}")
    return moment, {"id": str(row["id"]), "line": SEP.join(parts)}


def _events(ctx: WriteContext, span: Window) -> list[tuple[datetime, JsonValue]]:
    sql = (
        'SELECT id, title, start, "end", all_day, calendar, location, attendees, sync_state '
        "FROM events WHERE retracted = 0 AND status != 'cancelled' "
        'AND start < ? AND COALESCE("end", start) >= ?'
    )
    params: list[object] = [span.end_utc, span.start_utc]
    chosen = _calendars(ctx)
    if chosen is not None:
        sql += f" AND COALESCE(calendar, '') IN ({', '.join('?' for _ in chosen)})"
        params += chosen
    sql += " ORDER BY start, id LIMIT ?"
    params.append(MAX_ITEMS + 1 + len(ctx.hidden))
    rows = _rows(ctx.conn, sql, params)
    return [_event_line(r, span.zone) for r in rows if str(r["id"]) not in ctx.hidden]


def _tasks(ctx: WriteContext, span: Window) -> list[tuple[datetime, JsonValue]]:
    states = ", ".join("?" for _ in OPEN_TASK_STATES)
    rows = _rows(
        ctx.conn,
        f"SELECT id, title, due, priority FROM tasks WHERE retracted = 0 AND status IN ({states}) "
        "AND due >= ? AND due <= ? ORDER BY due, id LIMIT ?",
        [
            *OPEN_TASK_STATES,
            span.first.isoformat(),
            span.last.isoformat(),
            MAX_ITEMS + 1 + len(ctx.hidden),
        ],
    )
    found: list[tuple[datetime, JsonValue]] = []
    for row in rows:
        if str(row["id"]) in ctx.hidden:
            continue
        due = date.fromisoformat(str(row["due"]))
        moment = datetime.combine(due, datetime.min.time(), span.zone)
        parts = [f"{due.strftime('%m/%d (%a)')} due", str(row["title"])]
        if row["priority"]:
            parts.append(str(row["priority"]).upper())
        found.append((moment, {"id": str(row["id"]), "line": SEP.join(parts)}))
    return found


def _delayed(ctx: WriteContext) -> bool:
    cutoff = _utc(datetime.fromisoformat(ctx.now) - PENDING_GRACE)
    rows = _rows(
        ctx.conn,
        "SELECT id FROM events WHERE retracted = 0 AND sync_state = 'pending' AND updated_at < ?",
        (cutoff,),
    )
    return any(str(r["id"]) not in ctx.hidden for r in rows)


def agenda(ctx: WriteContext) -> JsonValue:
    """The window's events and open tasks, in local-time order, one line each."""
    span = window(ctx)
    found = _events(ctx, span) if "event" in ctx.active.names() else []
    include_tasks = ctx.command.args.get("include_tasks", True) is not False
    if include_tasks and "task" in ctx.active.names():
        found += _tasks(ctx, span)
    found.sort(key=lambda pair: pair[0])
    items = [item for _, item in found[:MAX_ITEMS]]
    answer: dict[str, JsonValue] = {
        "from": span.first.isoformat(),
        "to": span.last.isoformat(),
        "time_zone": str(span.zone),
        "items": items,
        "truncated": len(found) > MAX_ITEMS,
    }
    if "event" in ctx.active.names() and _delayed(ctx):
        answer["notice"] = DELAYED_NOTICE
    return answer
