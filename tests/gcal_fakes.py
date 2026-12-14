"""A fake Google Calendar for the bridge's tests — never the network (ADR-024).

It keeps events as Google's own JSON resources and goes through the bridge's real translation
(`event_body` / `event_view`), so what the engine reads is shaped like the real API's answers.
The `user_*` methods play the owner editing the calendar in Google's app.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from integrations.gcal_sync.google import (
    CANCELLED,
    ONE_DAY,
    TASK_PROPERTY,
    GoogleAuthLost,
    GoogleScopeMissing,
    SyncTokenGone,
    event_body,
    event_view,
)
from integrations.gcal_sync.model import EventDraft, EventView

CALENDAR_ID = "calendar-1@group.calendar.example"


def _stamp(at: datetime | None) -> str:
    return (at or datetime.now(UTC)).isoformat()


class FakeCalendar:
    def __init__(self) -> None:
        self.events: dict[str, dict[str, Any]] = {}
        self.log: list[str] = []  # event ids in the order they changed (the sync token = length)
        self.writes: list[tuple[str, str]] = []  # (operation, event id) the bridge made
        self.created_calendars: list[str] = []
        self.deleted_calendars: list[str] = []
        self.auth_lost = False
        self.scope_missing = False  # the grant lacks this API's scope (HTTP 403)
        self.forget_tokens = False
        self._next = 0

    # --- the Calendar interface ---------------------------------------------------------

    def _check(self) -> None:
        if self.auth_lost:
            raise GoogleAuthLost("grant revoked")
        if self.scope_missing:
            raise GoogleScopeMissing("insufficient permissions")

    def create_calendar(self, name: str, time_zone: str | None) -> str:
        self._check()
        self.created_calendars.append(name)
        return CALENDAR_ID

    def changes(self, calendar_id: str, sync_token: str | None) -> tuple[list[EventView], str]:
        self._check()
        assert calendar_id == CALENDAR_ID
        if sync_token is None:
            ids = list(self.events)
        elif self.forget_tokens or not sync_token.isdigit():
            raise SyncTokenGone("410")
        else:
            ids = list(dict.fromkeys(self.log[int(sync_token) :]))
        return [event_view(self.events[i]) for i in ids], str(len(self.log))

    def insert(self, calendar_id: str, draft: EventDraft) -> EventView:
        self._check()
        item = self._new(event_body(draft))
        self.writes.append(("insert", item["id"]))
        return event_view(item)

    def update(self, calendar_id: str, event_id: str, draft: EventDraft) -> EventView:
        self._check()
        item = self.events[event_id]
        body = event_body(draft, item)
        props = body.pop("extendedProperties", None)
        item.update(body)
        if props:
            item.setdefault("extendedProperties", {}).setdefault("private", {}).update(
                props["private"]
            )
        self._touch(item)
        self.writes.append(("update", event_id))
        return event_view(item)

    def delete(self, calendar_id: str, event_id: str) -> None:
        self._check()
        self.events[event_id]["status"] = CANCELLED
        self._touch(self.events[event_id])
        self.writes.append(("delete", event_id))

    def delete_calendar(self, calendar_id: str) -> None:
        """Google removes the calendar and every event in it: a sync that still read it would
        see each event as deleted."""
        self._check()
        self.deleted_calendars.append(calendar_id)
        for item in self.events.values():
            if item.get("status") != CANCELLED:
                item["status"] = CANCELLED
                self._touch(item)
        self.writes.append(("delete_calendar", calendar_id))

    # --- the owner in Google's app ---------------------------------------------------------

    def user_create(
        self,
        summary: str,
        day: date,
        *,
        time: str | None = None,
        description: str = "",
        recurrence: list[str] | None = None,
        at: datetime | None = None,
        by_someone_else: bool = False,
        event_type: str | None = None,
    ) -> str:
        """An event in Google's app: the owner's own unless `by_someone_else` (an invitation, a
        shared calendar's event); `event_type` as Google's `eventType` (`fromGmail`, …)."""
        body: dict[str, Any] = {"summary": summary, "description": description}
        body["creator"] = {"email": "guest@example.com"} if by_someone_else else {"self": True}
        if event_type is not None:
            body["eventType"] = event_type
        if time is None:
            body["start"] = {"date": day.isoformat()}
            body["end"] = {"date": (day + ONE_DAY).isoformat()}
        else:
            start = datetime.fromisoformat(f"{day.isoformat()}T{time}")
            body["start"] = {"dateTime": start.isoformat(), "timeZone": "America/Los_Angeles"}
            end = start + timedelta(hours=1)
            body["end"] = {"dateTime": end.isoformat(), "timeZone": "America/Los_Angeles"}
        if recurrence:
            body["recurrence"] = recurrence
        return str(self._new(body, at)["id"])

    def user_edit(
        self,
        event_id: str,
        *,
        summary: str | None = None,
        day: date | None = None,
        at: datetime | None = None,
    ) -> None:
        item = self.events[event_id]
        item.update(event_body(EventDraft(summary=summary, day=day), item))
        self._touch(item, at)

    def user_delete(self, event_id: str, at: datetime | None = None) -> None:
        self.events[event_id]["status"] = CANCELLED
        self._touch(self.events[event_id], at)

    # --- reading back ----------------------------------------------------------------------

    def live(self) -> list[dict[str, Any]]:
        return [e for e in self.events.values() if e.get("status") != CANCELLED]

    def live_of(self, task_id: str) -> dict[str, Any] | None:
        found = [e for e in self.live() if _task_of(e) == task_id]
        assert len(found) <= 1, found
        return found[0] if found else None

    def _new(self, body: dict[str, Any], at: datetime | None = None) -> dict[str, Any]:
        self._next += 1
        item = body | {"id": f"evt{self._next}", "status": "confirmed"}
        self.events[item["id"]] = item
        self._touch(item, at)
        return item

    def _touch(self, item: dict[str, Any], at: datetime | None = None) -> None:
        item["updated"] = _stamp(at)
        self.log.append(item["id"])


def _task_of(item: dict[str, Any]) -> str | None:
    private: dict[str, str] = (item.get("extendedProperties") or {}).get("private") or {}
    return private.get(TASK_PROPERTY)
