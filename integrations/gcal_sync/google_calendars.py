"""Reading every calendar of the account (ADR-025 ③ · issue 245) — the reader's view of Google.

`CalendarSource` is what the reader engine needs; `RestCalendars` gives it over the Calendar REST
API (scopes `calendar.calendarlist.readonly` · `calendar.events.readonly`), the tests a fake. Reads
only: the reader never writes to Google. Changes come per calendar from `events.list` with
`singleEvents = false` and a `syncToken` (410 → `SyncTokenGone`, the engine reads the window again);
a recurring series' instances come from `events.instances` in a window, so the core never expands a
rule.
"""

from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import quote

from integrations.gcal_sync.google_rest import PAGE_SIZE, GoogleRest

GoogleJson = dict[str, Any]
# Google's own read-only calendars (public holidays, sports, …) live under this domain; the
# contacts' birthdays calendar does too but is kept (owner decision 3, 2026-12-13).
PUBLIC_DOMAIN = "@group.v.calendar.google.com"
BIRTHDAYS_PREFIX = "addressbook#contacts"


@dataclass(frozen=True, slots=True)
class CalendarInfo:
    key: str  # Google's calendar id
    name: str  # what the owner sees (their own name for it first)
    access: str  # owner · writer · reader · freeBusyReader
    time_zone: str | None = None
    primary: bool = False

    @property
    def subscribed(self) -> bool:
        """A calendar Google publishes (holidays and the like) — not imported by default."""
        return self.key.endswith(PUBLIC_DOMAIN) and not self.key.startswith(BIRTHDAYS_PREFIX)


class CalendarSource(Protocol):
    def calendars(self) -> list[CalendarInfo]: ...

    def events(
        self, calendar_key: str, sync_token: str | None, time_min: str
    ) -> tuple[list[GoogleJson], str]: ...

    def instances(
        self, calendar_key: str, event_id: str, time_min: str, time_max: str
    ) -> list[GoogleJson]: ...


def calendar_info(item: GoogleJson) -> CalendarInfo:
    return CalendarInfo(
        key=str(item["id"]),
        name=str(item.get("summaryOverride") or item.get("summary") or ""),
        access=str(item.get("accessRole") or "reader"),
        time_zone=item.get("timeZone"),
        primary=bool(item.get("primary")),
    )


def _path(calendar_key: str, *rest: str) -> str:
    parts = [f"/calendars/{quote(calendar_key, safe='')}/events"]
    parts += [quote(part, safe="") for part in rest]
    return "/".join(parts)


class RestCalendars(GoogleRest):
    """`CalendarSource` over the Calendar REST API — every request a read."""

    def _pages(self, path: str, params: dict[str, str]) -> tuple[list[GoogleJson], GoogleJson]:
        items: list[GoogleJson] = []
        page: str | None = None
        while True:
            query = params | ({"pageToken": page} if page else {})
            answer = self._json("GET", path, params=query)
            items.extend(answer.get("items", []))
            page = answer.get("nextPageToken")
            if not page:
                return items, answer

    def calendars(self) -> list[CalendarInfo]:
        items, _ = self._pages("/users/me/calendarList", {"maxResults": str(PAGE_SIZE)})
        return [calendar_info(item) for item in items]

    def events(
        self, calendar_key: str, sync_token: str | None, time_min: str
    ) -> tuple[list[GoogleJson], str]:
        params = {"maxResults": str(PAGE_SIZE), "singleEvents": "false", "showDeleted": "true"}
        params |= {"syncToken": sync_token} if sync_token else {"timeMin": time_min}
        items, last = self._pages(_path(calendar_key), params)
        return items, str(last["nextSyncToken"])

    def instances(
        self, calendar_key: str, event_id: str, time_min: str, time_max: str
    ) -> list[GoogleJson]:
        params = {
            "maxResults": str(PAGE_SIZE),
            "showDeleted": "true",
            "timeMin": time_min,
            "timeMax": time_max,
        }
        items, _ = self._pages(_path(calendar_key, event_id, "instances"), params)
        return items
