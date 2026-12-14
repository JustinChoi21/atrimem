"""`Calendar` over the Google Calendar REST API v3, and the HTTP calls every Google REST adapter
of the bridge shares (`GoogleRest`).

The adapter takes an authorised HTTP session (`google_session.py` builds one from the stored
grant: `google.auth.transport.requests.AuthorizedSession`, which refreshes the access token) — it
imports no Google library itself, so the tests drive it with a fake session and never reach the
network.
"""

from collections.abc import Mapping
from typing import Any, Protocol
from urllib.parse import quote

from integrations.gcal_sync.google import (
    GoogleAuthLost,
    GoogleError,
    GoogleNotFound,
    GoogleScopeMissing,
    SyncTokenGone,
    event_body,
    event_view,
)
from integrations.gcal_sync.model import EventDraft, EventView

API = "https://www.googleapis.com/calendar/v3"
PAGE_SIZE = 250
TIMEOUT_SECONDS = 30
HTTP_UNAUTHORIZED = 401
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
HTTP_GONE = 410
RATE_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"})
SCOPE_REASONS = frozenset({"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"})


class HttpResponse(Protocol):
    status_code: int

    def json(self) -> Any: ...


class HttpSession(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> HttpResponse: ...


def _reason(response: HttpResponse) -> str:
    try:
        errors = response.json()["error"]["errors"]
        return str(errors[0].get("reason", ""))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""


def _raise_for(response: HttpResponse, what: str) -> None:
    status = response.status_code
    if status < 300:
        return
    if status == HTTP_FORBIDDEN and _reason(response) in SCOPE_REASONS:
        raise GoogleScopeMissing(f"{what}: the grant lacks the scope this needs (HTTP {status})")
    if status == HTTP_UNAUTHORIZED or (
        status == HTTP_FORBIDDEN and _reason(response) not in RATE_REASONS
    ):
        raise GoogleAuthLost(f"{what}: Google refused the grant (HTTP {status})")
    if status == HTTP_GONE:
        raise SyncTokenGone(f"{what}: HTTP 410")
    if status == HTTP_NOT_FOUND:
        raise GoogleNotFound(f"{what}: HTTP 404")
    raise GoogleError(f"{what}: HTTP {status}")


class GoogleRest:
    """Calls to one Google REST API at `api` over an authorised session. `auth_errors` are the
    session's own exceptions for a grant that cannot be refreshed (they become `GoogleAuthLost`).
    `RestCalendar` and `google_tasks_rest.RestTasks` build on it."""

    def __init__(
        self,
        session: HttpSession,
        auth_errors: tuple[type[BaseException], ...] = (),
        api: str = API,
    ) -> None:
        self._session = session
        self._auth_errors = auth_errors
        self._api = api

    def _call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> HttpResponse:
        try:
            return self._session.request(
                method, self._api + path, params=params, json=body, timeout=TIMEOUT_SECONDS
            )
        except self._auth_errors as exc:
            raise GoogleAuthLost(f"{method} {path}: {type(exc).__name__}") from exc
        except OSError as exc:  # requests' errors are OSErrors
            raise GoogleError(f"{method} {path}: {type(exc).__name__}") from exc

    def _json(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._call(method, path, **kwargs)
        _raise_for(response, f"{method} {path}")
        return response.json()

    def _delete(self, path: str) -> None:
        """DELETE; a resource that is already gone (404 · 410) is not an error."""
        response = self._call("DELETE", path)
        if response.status_code in (HTTP_NOT_FOUND, HTTP_GONE):
            return
        _raise_for(response, f"DELETE {path}")


class RestCalendar(GoogleRest):
    """The dedicated calendar through the Calendar REST API."""

    def create_calendar(self, name: str, time_zone: str | None) -> str:
        body = {"summary": name} | ({"timeZone": time_zone} if time_zone else {})
        return str(self._json("POST", "/calendars", body=body)["id"])

    def changes(self, calendar_id: str, sync_token: str | None) -> tuple[list[EventView], str]:
        base = {"maxResults": str(PAGE_SIZE)}
        base |= {"syncToken": sync_token} if sync_token else {"showDeleted": "true"}
        events: list[EventView] = []
        page: str | None = None
        while True:
            params = base | ({"pageToken": page} if page else {})
            answer = self._json("GET", _events(calendar_id), params=params)
            events.extend(event_view(item) for item in answer.get("items", []))
            page = answer.get("nextPageToken")
            if not page:
                return events, str(answer["nextSyncToken"])

    def insert(self, calendar_id: str, draft: EventDraft) -> EventView:
        return event_view(self._json("POST", _events(calendar_id), body=event_body(draft)))

    def update(self, calendar_id: str, event_id: str, draft: EventDraft) -> EventView:
        path = _events(calendar_id, event_id)
        current = self._json("GET", path) if draft.day is not None else None
        return event_view(self._json("PATCH", path, body=event_body(draft, current)))

    def delete(self, calendar_id: str, event_id: str) -> None:
        self._delete(_events(calendar_id, event_id))

    def delete_calendar(self, calendar_id: str) -> None:
        self._delete(f"/calendars/{quote(calendar_id, safe='')}")


def _events(calendar_id: str, event_id: str | None = None) -> str:
    path = f"/calendars/{quote(calendar_id, safe='')}/events"
    return path if event_id is None else f"{path}/{quote(event_id, safe='')}"
