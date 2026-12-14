"""The calendar side as the engine sees it, and the Google Calendar JSON it is made of.

`Calendar` is the small interface the engine talks to: `google_rest.py` implements it over the
Calendar REST API, the tests with a fake. The translation between Google's event resources and
`EventView` / `EventDraft` is here and pure.
"""

from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from integrations.gcal_sync.model import EPOCH, EventDraft, EventView

TASK_PROPERTY = "atriumTask"  # private extended property: the task an event belongs to
CANCELLED = "cancelled"
ONE_DAY = timedelta(days=1)
GoogleJson = Mapping[str, Any]


class GoogleError(Exception):
    """Google could not answer now (network, 5xx, rate limit) — try again later."""


class GoogleAuthLost(GoogleError):
    """Google refused the bridge's grant (revoked, expired) — stop and tell someone (ADR-024 ⑪)."""


class GoogleScopeMissing(GoogleAuthLost):
    """The grant lacks the scope a call needs (the owner left it unticked at consent, HTTP 403
    `insufficientPermissions`) — only the part that needs it turns off (ADR-025 ⑧)."""


class GoogleNotFound(GoogleError):
    """Google no longer has the item (HTTP 404) — a task or event deleted under the bridge."""


class SyncTokenGone(GoogleError):
    """Google no longer knows the `syncToken` (HTTP 410) — list everything again."""


class Calendar(Protocol):
    """The dedicated calendar's operations (ADR-024 ③)."""

    def create_calendar(self, name: str, time_zone: str | None) -> str: ...

    def changes(self, calendar_id: str, sync_token: str | None) -> tuple[list[EventView], str]:
        """Events changed since `sync_token` (all events, deleted ones included, without it) and
        the next token."""
        ...

    def insert(self, calendar_id: str, draft: EventDraft) -> EventView: ...

    def update(self, calendar_id: str, event_id: str, draft: EventDraft) -> EventView: ...

    def delete(self, calendar_id: str, event_id: str) -> None:
        """Delete; an event that is already gone is not an error."""
        ...

    def delete_calendar(self, calendar_id: str) -> None:
        """Delete a calendar this app made, with its events (`retire-calendar`, ADR-025 ⑨); one
        that is already gone is not an error."""
        ...


def _moment(text: str | None) -> datetime:
    if not text:
        return EPOCH
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return EPOCH


def _start(item: GoogleJson) -> tuple[date | None, bool]:
    start = item.get("start") or {}
    if start.get("date"):
        return date.fromisoformat(start["date"]), False
    if start.get("dateTime"):
        return datetime.fromisoformat(start["dateTime"]).date(), True
    return None, False


def event_view(item: GoogleJson) -> EventView:
    """One `events` resource as an `EventView`. A timed event's day is the date of its start in
    the time it is written in (ADR-024 ⑤)."""
    day, timed = _start(item)
    private = (item.get("extendedProperties") or {}).get("private") or {}
    return EventView(
        id=str(item["id"]),
        summary=str(item.get("summary") or ""),
        day=day,
        updated=_moment(item.get("updated")),
        cancelled=item.get("status") == CANCELLED,
        timed=timed,
        recurring=bool(item.get("recurrence") or item.get("recurringEventId")),
        description=str(item.get("description") or ""),
        task_id=private.get(TASK_PROPERTY),
        mine=bool((item.get("creator") or {}).get("self")),
        event_type=str(item.get("eventType") or "default"),
    )


def _moved(value: str, day: date) -> tuple[str, timedelta]:
    start = datetime.fromisoformat(value)
    moved = datetime.combine(day, start.timetz())
    return moved.isoformat(), moved - start


def _day_part(draft_day: date, current: GoogleJson | None) -> dict[str, Any]:
    """The `start` / `end` of a new date: all-day, or for a timed event the same time and length
    on the new date."""
    start = (current or {}).get("start") or {}
    end = (current or {}).get("end") or {}
    if not start.get("dateTime") or not end.get("dateTime"):
        return {
            "start": {"date": draft_day.isoformat()},
            "end": {"date": (draft_day + ONE_DAY).isoformat()},
        }
    new_start, shift = _moved(start["dateTime"], draft_day)
    new_end = (datetime.fromisoformat(end["dateTime"]) + shift).isoformat()
    return {
        "start": {k: v for k, v in start.items() if k != "dateTime"} | {"dateTime": new_start},
        "end": {k: v for k, v in end.items() if k != "dateTime"} | {"dateTime": new_end},
    }


def event_body(draft: EventDraft, current: GoogleJson | None = None) -> dict[str, Any]:
    """The JSON to insert or patch. `current` is the event as it is now (needed to keep a timed
    event's time when its date moves)."""
    body: dict[str, Any] = {}
    if draft.summary is not None:
        body["summary"] = draft.summary
    if draft.description is not None:
        body["description"] = draft.description
    if draft.day is not None:
        body |= _day_part(draft.day, current)
    if draft.task_id is not None:
        body["extendedProperties"] = {"private": {TASK_PROPERTY: draft.task_id}}
    return body
