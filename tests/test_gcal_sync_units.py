"""The Google Calendar bridge's pure parts: titles, the merge, Google's JSON, the REST adapter
over a fake HTTP session, and the state file (ADR-024). No network."""

import stat
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from integrations.gcal_sync.google import (
    GoogleAuthLost,
    GoogleError,
    GoogleScopeMissing,
    SyncTokenGone,
    event_body,
    event_view,
)
from integrations.gcal_sync.google_rest import API, RestCalendar
from integrations.gcal_sync.mapping import goes_out, merge, parse_summary, summary_of
from integrations.gcal_sync.model import EventDraft, Pair, TaskView, Values
from integrations.gcal_sync.state import CALENDAR_ID, LAST_SUCCESS, SYNC_TOKEN, StateStore

T0 = datetime(2026, 12, 12, 10, tzinfo=UTC)
T1 = datetime(2026, 12, 12, 11, tzinfo=UTC)
D = date(2026, 12, 20)
SYNCED = Values("Plan", "p2", D, "ready")


def _task(**changes: Any) -> TaskView:
    base: dict[str, Any] = {
        "id": "T-1",
        "ver": 1,
        "title": "Plan",
        "status": "ready",
        "priority": "p2",
        "assignee": None,
        "due": D,
        "updated_at": T0,
    }
    return TaskView(**(base | changes))


# --- titles and the filter ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        ("[p1] Write", ("Write", "p1")),
        ("  [P3]Write  ", ("Write", "p3")),
        ("Write [p1]", ("Write [p1]", None)),
        ("[p4] Write", ("[p4] Write", None)),
        ("[p2]", ("Untitled", "p2")),
        ("", ("Untitled", None)),
    ],
)
def test_an_event_title_carries_the_priority_as_a_prefix(
    summary: str, expected: tuple[str, str | None]
) -> None:
    assert parse_summary(summary) == expected


def test_a_task_title_gets_its_priority_prefix() -> None:
    assert summary_of("Write", "p1") == "[p1] Write"


@pytest.mark.parametrize(
    ("changes", "out"),
    [
        ({}, True),
        ({"assignee": "P-1"}, True),
        ({"assignee": "P-2"}, False),
        ({"due": None}, False),
        ({"status": "done"}, False),
        ({"retracted": True}, False),
        ({"sensitive": True}, False),
        ({"title": "[to:Agent] hello"}, False),
        ({"title": " [TO:agent] hello"}, False),
    ],
)
def test_the_outgoing_filter_is_the_feed_default(changes: dict[str, Any], out: bool) -> None:
    assert goes_out(_task(**changes), "P-1") is out


# --- the merge ----------------------------------------------------------------------------------


def test_a_change_on_one_side_goes_to_the_other() -> None:
    google = Values("Plan more", "p2", D, "ready")
    result = merge(SYNCED, google, SYNCED, T1, T0)
    assert result.to_atrium == {"title": "Plan more"} and not result.to_google
    atrium = Values("Plan", "p1", date(2026, 12, 21), "ready")
    result = merge(SYNCED, SYNCED, atrium, T0, T1)
    assert result.to_atrium == {} and result.to_google
    assert result.values == atrium and result.notes == ()


def test_different_fields_changed_on_each_side_both_survive() -> None:
    google = Values("Plan more", "p2", D, "ready")
    atrium = Values("Plan", "p2", date(2026, 12, 22), "ready")
    result = merge(SYNCED, google, atrium, T0, T1)
    assert result.values == Values("Plan more", "p2", date(2026, 12, 22), "ready")
    assert result.to_atrium == {"title": "Plan more"} and result.to_google
    assert result.notes == ()


def test_the_same_change_on_both_sides_is_no_conflict() -> None:
    same = Values("Plan more", "p2", D, "ready")
    result = merge(SYNCED, same, same, T0, T1)
    assert result.notes == () and result.to_atrium == {} and not result.to_google


@pytest.mark.parametrize(("google_at", "winner"), [(T1, "google"), (T0, "atrium")])
def test_a_conflict_goes_to_the_later_change_and_notes_the_loser(
    google_at: datetime, winner: str
) -> None:
    google = Values("From Google", "p2", D, "ready")
    atrium = Values("From Atrium", "p2", D, "ready")
    result = merge(SYNCED, google, atrium, google_at, T0 if winner == "google" else T1)
    expected = google if winner == "google" else atrium
    lost = atrium if winner == "google" else google
    assert result.values.title == expected.title
    (note,) = result.notes
    assert f'"{lost.title}"' in note


def test_a_tie_goes_to_atrium() -> None:
    google = Values("From Google", "p2", D, "ready")
    atrium = Values("From Atrium", "p2", D, "ready")
    assert merge(SYNCED, google, atrium, T0, T0).values.title == "From Atrium"


# --- Google's JSON ------------------------------------------------------------------------------


def test_an_all_day_event_reads_as_its_date() -> None:
    item = {
        "id": "e1",
        "summary": "[p1] Go",
        "start": {"date": "2026-12-20"},
        "end": {"date": "2026-12-21"},
        "updated": "2026-12-12T10:00:00.000Z",
        "extendedProperties": {"private": {"atriumTask": "T-9"}},
    }
    view = event_view(item)
    assert (view.day, view.timed, view.task_id, view.cancelled) == (D, False, "T-9", False)
    assert view.updated == datetime(2026, 12, 12, 10, tzinfo=UTC)


def test_a_cancelled_or_recurring_event_says_so() -> None:
    assert event_view({"id": "e", "status": "cancelled"}).cancelled
    assert event_view({"id": "e", "recurrence": ["RRULE:FREQ=DAILY"]}).recurring
    assert event_view({"id": "e", "recurringEventId": "e0"}).recurring


def test_a_new_date_keeps_a_timed_events_time_length_and_zone() -> None:
    current = {
        "start": {"dateTime": "2026-12-20T23:00:00-08:00", "timeZone": "America/Los_Angeles"},
        "end": {"dateTime": "2026-12-21T00:30:00-08:00", "timeZone": "America/Los_Angeles"},
    }
    body = event_body(EventDraft(day=date(2026, 12, 24)), current)
    assert body["start"] == {
        "dateTime": "2026-12-24T23:00:00-08:00",
        "timeZone": "America/Los_Angeles",
    }
    assert body["end"]["dateTime"] == "2026-12-25T00:30:00-08:00"


def test_a_draft_writes_only_what_it_names() -> None:
    assert event_body(EventDraft(task_id="T-3")) == {
        "extendedProperties": {"private": {"atriumTask": "T-3"}}
    }
    body = event_body(EventDraft(summary="[p2] Go", day=D, description="x"))
    assert body["start"] == {"date": "2026-12-20"} and body["end"] == {"date": "2026-12-21"}


# --- the REST adapter over a fake session -------------------------------------------------------


class _Response:
    def __init__(self, status: int, body: Any = None) -> None:
        self.status_code = status
        self._body = body if body is not None else {}

    def json(self) -> Any:
        return self._body


class _Session:
    def __init__(self, *answers: _Response | BaseException) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, str, Mapping[str, str] | None, Any]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> _Response:
        self.calls.append((method, url, params, json))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


CAL = "abc#x@group.calendar.example"
CAL_PATH = f"{API}/calendars/abc%23x%40group.calendar.example/events"


def test_changes_pages_through_and_returns_the_next_sync_token() -> None:
    session = _Session(
        _Response(200, {"items": [{"id": "a"}], "nextPageToken": "p2"}),
        _Response(200, {"items": [{"id": "b", "status": "cancelled"}], "nextSyncToken": "s9"}),
    )
    events, token = RestCalendar(session).changes(CAL, "s1")
    assert [e.id for e in events] == ["a", "b"] and token == "s9"
    assert session.calls[0][1] == CAL_PATH
    assert session.calls[0][2] == {"maxResults": "250", "syncToken": "s1"}
    assert session.calls[1][2] == {"maxResults": "250", "syncToken": "s1", "pageToken": "p2"}


def test_a_full_listing_asks_for_deleted_events_too() -> None:
    session = _Session(_Response(200, {"items": [], "nextSyncToken": "s1"}))
    RestCalendar(session).changes(CAL, None)
    assert session.calls[0][2] == {"maxResults": "250", "showDeleted": "true"}


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (_Response(410), SyncTokenGone),
        (_Response(401), GoogleAuthLost),
        (
            _Response(403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}}),
            GoogleScopeMissing,
        ),
        (
            _Response(403, {"error": {"errors": [{"reason": "accessNotConfigured"}]}}),
            GoogleAuthLost,
        ),
        (_Response(403, {"error": {"errors": [{"reason": "rateLimitExceeded"}]}}), GoogleError),
        (_Response(503), GoogleError),
        (ConnectionError("down"), GoogleError),
    ],
)
def test_google_failures_become_the_bridges_errors(
    answer: _Response | BaseException, error: type[Exception]
) -> None:
    with pytest.raises(error):
        RestCalendar(_Session(answer)).changes(CAL, "s1")


def test_a_grant_that_cannot_be_refreshed_is_auth_lost() -> None:
    class RefreshFailed(Exception):
        pass

    calendar = RestCalendar(_Session(RefreshFailed("invalid_grant")), auth_errors=(RefreshFailed,))
    with pytest.raises(GoogleAuthLost):
        calendar.create_calendar("Atrium tasks", None)


def test_insert_update_delete_and_create_calendar_send_the_right_calls() -> None:
    timed = {
        "id": "e1",
        "start": {"dateTime": "2026-12-20T09:00:00-08:00"},
        "end": {"dateTime": "2026-12-20T10:00:00-08:00"},
    }
    session = _Session(
        _Response(200, {"id": "cal-new"}),
        _Response(200, {"id": "e1", "start": {"date": "2026-12-20"}}),
        _Response(200, timed),
        _Response(200, timed),
        _Response(404),
    )
    calendar = RestCalendar(session)
    assert calendar.create_calendar("Atrium tasks", "Etc/UTC") == "cal-new"
    calendar.insert(CAL, EventDraft(summary="[p1] Go", day=D))
    calendar.update(CAL, "e1", EventDraft(day=date(2026, 12, 21)))
    calendar.delete(CAL, "e1")  # already gone: not an error
    methods = [(m, url.removeprefix(API)) for m, url, _, _ in session.calls]
    assert methods == [
        ("POST", "/calendars"),
        ("POST", CAL_PATH.removeprefix(API)),
        ("GET", CAL_PATH.removeprefix(API) + "/e1"),
        ("PATCH", CAL_PATH.removeprefix(API) + "/e1"),
        ("DELETE", CAL_PATH.removeprefix(API) + "/e1"),
    ]
    assert session.calls[0][3] == {"summary": "Atrium tasks", "timeZone": "Etc/UTC"}
    assert session.calls[3][3]["start"] == {"dateTime": "2026-12-21T09:00:00-08:00"}


def test_deleting_the_calendar_is_one_call_and_already_gone_is_not_an_error() -> None:
    session = _Session(_Response(204), _Response(404))
    calendar = RestCalendar(session)
    calendar.delete_calendar(CAL)
    calendar.delete_calendar(CAL)
    path = CAL_PATH.removesuffix("/events")
    assert [(m, url) for m, url, _, _ in session.calls] == [("DELETE", path), ("DELETE", path)]


# --- the state file -----------------------------------------------------------------------------


def test_the_state_file_is_private_and_keeps_pairs_and_cursors(tmp_path: Path) -> None:
    path = tmp_path / "bridge" / "state.sqlite"
    state = StateStore(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    state.save(Pair("T-1", "e1", SYNCED))
    state.put(CALENDAR_ID, "cal")
    state.put(LAST_SUCCESS, "2026-12-12T10:00:00Z")
    state.close()
    again = StateStore(path)
    assert again.pair_of_task("T-1") == Pair("T-1", "e1", SYNCED)
    assert again.pair_of_event("e1") == Pair("T-1", "e1", SYNCED)
    assert again.get(CALENDAR_ID) == "cal"
    again.save(Pair("T-2", "e1", SYNCED))  # an event belongs to one task
    assert [p.task_id for p in again.pairs()] == ["T-2"]
    again.put(SYNC_TOKEN, "s1")
    assert again.forget_all() == 1
    assert again.count() == 0 and again.get(SYNC_TOKEN) is None and again.get(CALENDAR_ID) is None
    assert again.get(LAST_SUCCESS) == "2026-12-12T10:00:00Z"
    again.close()
