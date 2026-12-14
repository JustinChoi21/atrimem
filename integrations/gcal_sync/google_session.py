"""An authorised Google session from the stored grant — the only file that imports Google's
library (`google-auth`, optional extra `gcal`; ADR-024 ①). Imported lazily, so the engine and its
tests run on a default install."""

from dataclasses import dataclass
from typing import Any

from integrations.gcal_sync.google_calendars import RestCalendars
from integrations.gcal_sync.google_rest import RestCalendar
from integrations.gcal_sync.google_tasks_rest import RestTasks

SCOPE_APP_CREATED = "https://www.googleapis.com/auth/calendar.app.created"
SCOPE_EVENTS = "https://www.googleapis.com/auth/calendar.events"
# Reading every calendar (ADR-025 ③ · issue 246): the list of calendars and their events, read only.
SCOPE_CALENDAR_LIST = "https://www.googleapis.com/auth/calendar.calendarlist.readonly"
SCOPE_EVENTS_READ = "https://www.googleapis.com/auth/calendar.events.readonly"
SCOPE_TASKS = "https://www.googleapis.com/auth/tasks"  # Google Tasks read and write (ADR-025 ⑧)
TOKEN_URI = "https://oauth2.googleapis.com/token"


@dataclass(frozen=True, slots=True)
class Grant:
    """The installed-app OAuth client and the refresh token the owner granted (kept in the
    keychain, never in a file of the repo or the Atrium database — ADR-024 ⑩)."""

    client_id: str
    client_secret: str
    refresh_token: str
    scopes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Consent:
    """What `auth` got back from Google's consent screen: the refresh token and the scopes the
    owner actually allowed — the screen lets them untick some (ADR-025 ⑧). `granted` is `None`
    when Google did not say."""

    refresh_token: str
    granted: tuple[str, ...] | None


def _session(grant: Grant) -> tuple[Any, tuple[type[BaseException], ...]]:
    """An `AuthorizedSession` that refreshes the access token from `grant`, and the error a grant
    that cannot be refreshed raises."""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.credentials import Credentials

    credentials = Credentials(
        token=None,
        refresh_token=grant.refresh_token,
        client_id=grant.client_id,
        client_secret=grant.client_secret,
        token_uri=TOKEN_URI,
        scopes=list(grant.scopes),
    )
    return AuthorizedSession(credentials), (RefreshError,)


def rest_calendar(grant: Grant) -> RestCalendar:
    """A `RestCalendar` whose session refreshes the access token from `grant`."""
    session, auth_errors = _session(grant)
    return RestCalendar(session, auth_errors=auth_errors)


def rest_calendars(grant: Grant) -> RestCalendars:
    """The calendar reader's Google side (issue 246) — needs the two read-only calendar scopes."""
    session, auth_errors = _session(grant)
    return RestCalendars(session, auth_errors=auth_errors)


def rest_tasks(grant: Grant) -> RestTasks:
    """A `RestTasks` whose session refreshes the access token from `grant` (needs `SCOPE_TASKS`)."""
    session, auth_errors = _session(grant)
    return RestTasks(session, auth_errors=auth_errors)
