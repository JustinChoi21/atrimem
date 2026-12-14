"""A fake Google account with several calendars, for the calendar reader's tests (issue 245).

Events are Google `events` resources (dicts). `events` answers like `events.list` with
`singleEvents = false`: a recurring series is one master with `recurrence`, and changed instances
(exceptions) are their own items with `recurringEventId`. `instances` expands a weekly master
(`RRULE:FREQ=WEEKLY;COUNT=n`) and lays the exceptions over it, as Google does. `expire_token`
makes the next incremental read answer 410. Synthetic data only."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from integrations.gcal_sync.google import SyncTokenGone
from integrations.gcal_sync.google_calendars import CalendarInfo

Item = dict[str, Any]
WEEK = timedelta(days=7)


def timed(start: str, hours: int = 1, zone: str = "America/Los_Angeles") -> dict[str, Any]:
    begin = datetime.fromisoformat(start)
    end = begin + timedelta(hours=hours)
    return {
        "start": {"dateTime": begin.isoformat(), "timeZone": zone},
        "end": {"dateTime": end.isoformat(), "timeZone": zone},
    }


@dataclass
class FakeCalendars:
    infos: list[CalendarInfo] = field(default_factory=list)
    items: dict[str, dict[str, Item]] = field(default_factory=dict)
    changes: list[tuple[str, str]] = field(default_factory=list)  # (calendar, event id) in order
    expire_token: bool = False
    reads: list[str] = field(default_factory=list)

    def add_calendar(self, key: str, name: str, access: str = "owner") -> None:
        self.infos.append(CalendarInfo(key, name, access, "America/Los_Angeles"))
        self.items[key] = {}

    def put(self, calendar: str, event_id: str, **body: Any) -> None:
        """Make or change an event as the owner would in Google's app."""
        old = self.items[calendar].get(event_id, {})
        item = {"status": "confirmed", "creator": {"self": True}} | old | body
        item |= {"id": event_id, "etag": f'"{len(self.changes) + 1}"'}
        self.items[calendar][event_id] = item
        self.changes.append((calendar, event_id))

    def cancel(self, calendar: str, event_id: str) -> None:
        self.put(calendar, event_id, status="cancelled")

    # --- the CalendarSource side -----------------------------------------------------------

    def calendars(self) -> list[CalendarInfo]:
        return list(self.infos)

    def events(
        self, calendar_key: str, sync_token: str | None, time_min: str
    ) -> tuple[list[Item], str]:
        self.reads.append("incremental" if sync_token else "full")
        if sync_token and self.expire_token:
            self.expire_token = False
            raise SyncTokenGone("HTTP 410")
        since = int(sync_token) if sync_token else 0
        ids = dict.fromkeys(e for c, e in self.changes[since:] if c == calendar_key)
        found = [self.items[calendar_key][i] for i in ids]
        if not sync_token:
            found = [i for i in found if i.get("status") != "cancelled"]
        return found, str(len(self.changes))

    def instances(
        self, calendar_key: str, event_id: str, time_min: str, time_max: str
    ) -> list[Item]:
        master = self.items[calendar_key][event_id]
        count = int(master["recurrence"][0].rsplit("COUNT=", 1)[1])
        first = datetime.fromisoformat(master["start"]["dateTime"])
        length = datetime.fromisoformat(master["end"]["dateTime"]) - first
        found: list[Item] = []
        for n in range(count):
            begin = first + n * WEEK
            instance_id = f"{event_id}_{begin.strftime('%Y%m%d')}"
            item = self.items[calendar_key].get(instance_id) or {
                "id": instance_id,
                "summary": master.get("summary"),
                "status": "confirmed",
                "creator": master.get("creator"),
                "recurringEventId": event_id,
                "etag": f"{master['etag']}-{n}",
                "start": {"dateTime": begin.isoformat(), "timeZone": master["start"]["timeZone"]},
                "end": {
                    "dateTime": (begin + length).isoformat(),
                    "timeZone": master["start"]["timeZone"],
                },
            }
            found.append(item)
        return found
