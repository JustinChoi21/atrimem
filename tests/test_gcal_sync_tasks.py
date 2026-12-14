"""The bridge's Google Tasks client (ADR-025 ④): Google's task JSON, finding changes without a sync
token (the 2-minute `updatedMin` overlap and skipping what was already seen), the REST adapter over
a fake HTTP session, and the fake Google Tasks the sync's tests will use. No network."""

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from gtasks_fakes import START, FakeTasks

from integrations.gcal_sync.google import GoogleAuthLost, GoogleError, GoogleNotFound
from integrations.gcal_sync.google_tasks import (
    NOTES_MAX,
    OVERLAP,
    TITLE_MAX,
    GTask,
    GTaskDraft,
    gtask_body,
    gtask_view,
    rfc3339,
    skip_seen,
    updated_min,
)
from integrations.gcal_sync.google_tasks_rest import TASKS_API, RestTasks

DAY = date(2026, 12, 20)
LIST = "list#1@example"
LIST_PATH = f"{TASKS_API}/lists/list%231%40example/tasks"


# -- Google's JSON ---------------------------------------------------------------------------------


def test_a_task_reads_its_scheduled_date_state_and_links() -> None:
    task = gtask_view(
        {
            "id": "t1",
            "title": "Send the quote",
            "notes": "Two pages",
            "status": "completed",
            "due": "2026-12-20T00:00:00.000Z",
            "updated": "2026-12-14T09:00:00.000Z",
            "parent": "t0",
            "hidden": True,
            "webViewLink": "https://tasks.example/t1",
            "assignmentInfo": {"surfaceType": "DOCUMENT"},
        },
        LIST,
    )
    assert (task.id, task.list_id, task.title, task.notes) == (
        "t1",
        LIST,
        "Send the quote",
        "Two pages",
    )
    assert task.completed and task.hidden and not task.deleted and task.assigned
    assert (task.due, task.parent, task.web_link) == (DAY, "t0", "https://tasks.example/t1")
    assert task.updated == datetime(2026, 12, 14, 9, tzinfo=UTC)


def test_a_bare_task_has_empty_defaults() -> None:
    task = gtask_view({"id": "t2", "deleted": True}, LIST)
    assert (task.title, task.notes, task.due, task.parent, task.web_link) == (
        "",
        "",
        None,
        None,
        "",
    )
    assert task.deleted and not task.completed and not task.assigned


def test_a_draft_writes_only_what_it_names() -> None:
    assert gtask_body(GTaskDraft()) == {}
    assert gtask_body(GTaskDraft(title="Plan", due=DAY)) == {
        "title": "Plan",
        "due": "2026-12-20T00:00:00.000Z",
    }
    assert gtask_body(GTaskDraft(completed=True)) == {"status": "completed"}


def test_reopening_clears_the_completion_and_clear_due_removes_the_date() -> None:
    assert gtask_body(GTaskDraft(completed=False, clear_due=True)) == {
        "status": "needsAction",
        "completed": None,
        "due": None,
    }


def test_text_longer_than_google_takes_is_cut_to_its_limits() -> None:
    body = gtask_body(GTaskDraft(title="t" * (TITLE_MAX + 5), notes="n" * (NOTES_MAX + 5)))
    assert len(body["title"]) == TITLE_MAX and len(body["notes"]) == NOTES_MAX


# -- finding changes without a sync token ----------------------------------------------------------


def test_updated_min_reaches_two_minutes_before_the_last_run() -> None:
    assert timedelta(minutes=2) == OVERLAP
    assert updated_min(START) == START - timedelta(minutes=2)
    assert rfc3339(datetime(2026, 12, 14, 3, 0, tzinfo=UTC)) == "2026-12-14T03:00:00.000Z"


def _seen(task: GTask) -> dict[str, datetime]:
    return {task.id: task.updated}


def test_a_task_whose_updated_did_not_change_is_skipped() -> None:
    same = GTask("t1", LIST, "Plan", START)
    later = GTask("t2", LIST, "Draft", START + timedelta(seconds=1))
    new = GTask("t3", LIST, "Fresh", START)
    seen = {"t1": START, "t2": START}
    assert skip_seen([same, later, new], seen) == [later, new]


def test_the_overlap_catches_a_change_stamped_by_a_slow_clock_and_skips_the_seen_ones() -> None:
    google = FakeTasks()
    work = google.user_list("Work")
    before = google.user_create(work, "Already synced")
    google.tick(timedelta(minutes=5))
    last_run = google.now
    first = google.changed(work, None)
    seen = {t.id: t.updated for t in first}
    # Google's clock is 1 minute behind ours: an edit made after our run is stamped before it.
    google.now = last_run - timedelta(minutes=1)
    slow = google.user_create(work, "Stamped early")
    google.now = last_run - timedelta(minutes=3)
    too_old = google.user_create(work, "Outside the overlap")
    google.now = last_run + timedelta(minutes=1)
    found = google.changed(work, last_run)
    assert {t.id for t in found} == {slow}
    google.user_edit(before, GTaskDraft(title="Renamed"))  # now inside the window
    again = google.changed(work, last_run)
    assert {t.id for t in again} == {slow, before}
    assert {t.id for t in skip_seen(again, seen | _seen(found[0]))} == {before}
    assert too_old in {t.id for t in google.changed(work, None)}  # a full listing has it


def test_changed_includes_deleted_hidden_and_completed_tasks() -> None:
    google = FakeTasks()
    home = google.user_list("Home")
    done = google.user_create(home, "Done")
    gone = google.user_create(home, "Gone")
    google.user_edit(done, GTaskDraft(completed=True))
    google.user_clear_completed(home)
    google.user_delete(gone)
    found = {t.id: t for t in google.changed(home, None)}
    assert found[done].completed and found[done].hidden
    assert found[gone].deleted


# -- the fake as the sync will use it --------------------------------------------------------------


def test_the_bridge_creates_patches_moves_and_deletes_through_the_fake() -> None:
    google = FakeTasks()
    work, home = google.user_list("Work"), google.user_list("Home")
    made = google.insert(work, GTaskDraft(title="Plan", due=DAY))
    assert (made.title, made.due, made.completed) == ("Plan", DAY, False)
    patched = google.patch(work, made.id, GTaskDraft(completed=True, clear_due=True))
    assert patched.completed and patched.due is None
    moved = google.move(work, made.id, home)
    assert (moved.id, moved.list_id) == (made.id, home)  # the same task, now in the other list
    assert [t.id for t in google.changed(home, None)] == [made.id]
    assert google.changed(work, None) == []
    google.delete(home, made.id)
    google.delete(home, made.id)  # already gone: not an error
    assert google.changed(home, None)[0].deleted
    assert google.writes == [
        (op, made.id) for op in ("insert", "patch", "move", "delete", "delete")
    ]


def test_the_fake_reports_a_revoked_grant() -> None:
    google = FakeTasks()
    google.auth_lost = True
    with pytest.raises(GoogleAuthLost):
        google.task_lists()


def test_a_subtask_reads_its_parent_and_a_renamed_list_its_new_title() -> None:
    google = FakeTasks()
    work = google.user_list("Work")
    top = google.user_create(work, "Top")
    child = google.user_create(work, "Child", parent=top)
    assert {t.id: t.parent for t in google.changed(work, None)} == {top: None, child: top}
    google.user_rename_list(work, "Office")
    assert [(t.id, t.title) for t in google.task_lists()] == [(work, "Office")]


# -- the REST adapter over a fake session ----------------------------------------------------------


class _Response:
    def __init__(self, status_code: int, body: Any = None) -> None:
        self.status_code = status_code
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


def test_task_lists_pages_through_every_list() -> None:
    session = _Session(
        _Response(200, {"items": [{"id": "a", "title": "Work"}], "nextPageToken": "p2"}),
        _Response(200, {"items": [{"id": "b", "title": "Home"}]}),
    )
    lists = RestTasks(session).task_lists()
    assert [(t.id, t.title) for t in lists] == [("a", "Work"), ("b", "Home")]
    assert session.calls[0][1] == f"{TASKS_API}/users/@me/lists"
    assert session.calls[0][2] == {"maxResults": "1000"}
    assert session.calls[1][2] == {"maxResults": "1000", "pageToken": "p2"}


def test_one_list_is_asked_for_by_id_and_a_deleted_one_is_not_found() -> None:
    session = _Session(_Response(200, {"id": LIST, "title": "Work"}), _Response(404))
    tasks = RestTasks(session)
    assert tasks.task_list(LIST).title == "Work"
    with pytest.raises(GoogleNotFound):
        tasks.task_list(LIST)
    assert session.calls[0][:2] == ("GET", f"{TASKS_API}/users/@me/lists/list%231%40example")


def test_the_fake_answers_short_when_told_and_forgets_a_deleted_list() -> None:
    google = FakeTasks()
    work = google.user_list("Work")
    kept, cut = google.user_create(work, "Kept"), google.user_create(work, "Cut")
    google.withheld.add(cut)
    assert [t.id for t in google.changed(work, None)] == [kept]
    google.unlisted.add(work)
    assert google.task_lists() == [] and google.task_list(work).title == "Work"
    google.user_delete_list(work)
    with pytest.raises(GoogleNotFound):
        google.task_list(work)
    assert google.items == {}


def test_changed_asks_from_two_minutes_before_the_last_run_with_everything_shown() -> None:
    session = _Session(
        _Response(200, {"items": [{"id": "t1"}], "nextPageToken": "p2"}),
        _Response(200, {"items": [{"id": "t2", "deleted": True}]}),
    )
    found = RestTasks(session).changed(LIST, datetime(2026, 12, 14, 9, 0, 30, tzinfo=UTC))
    assert [(t.id, t.list_id, t.deleted) for t in found] == [
        ("t1", LIST, False),
        ("t2", LIST, True),
    ]
    method, url, params, _ = session.calls[0]
    assert (method, url) == ("GET", LIST_PATH)
    assert params == {
        "maxResults": "100",
        "showDeleted": "true",
        "showHidden": "true",
        "showCompleted": "true",
        "updatedMin": "2026-12-14T08:58:30.000Z",
    }
    assert session.calls[1][2] == {**params, "pageToken": "p2"}


def test_a_first_listing_has_no_updated_min() -> None:
    session = _Session(_Response(200, {}))
    assert RestTasks(session).changed(LIST, None) == []
    assert "updatedMin" not in (session.calls[0][2] or {})


def test_insert_patch_move_and_delete_send_the_right_calls() -> None:
    task = {"id": "t1", "title": "Plan", "updated": "2026-12-14T09:00:00.000Z"}
    session = _Session(
        _Response(200, task),
        _Response(200, task | {"status": "completed"}),
        _Response(200, task),
        _Response(204),
        _Response(404),
    )
    tasks = RestTasks(session)
    assert tasks.insert(LIST, GTaskDraft(title="Plan")).id == "t1"
    assert tasks.patch(LIST, "t1", GTaskDraft(completed=True)).completed
    assert tasks.move(LIST, "t1", "home").list_id == "home"
    tasks.delete(LIST, "t1")
    tasks.delete(LIST, "t1")  # already gone
    assert session.calls == [
        ("POST", LIST_PATH, None, {"title": "Plan"}),
        ("PATCH", f"{LIST_PATH}/t1", None, {"status": "completed"}),
        ("POST", f"{LIST_PATH}/t1/move", {"destinationTasklist": "home"}, None),
        ("DELETE", f"{LIST_PATH}/t1", None, None),
        ("DELETE", f"{LIST_PATH}/t1", None, None),
    ]


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (_Response(401), GoogleAuthLost),
        (
            _Response(403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}}),
            GoogleAuthLost,
        ),
        (_Response(403, {"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}), GoogleError),
        (_Response(500), GoogleError),
        (ConnectionError("down"), GoogleError),
    ],
)
def test_google_failures_become_the_bridges_errors(
    answer: _Response | BaseException, error: type[Exception]
) -> None:
    with pytest.raises(error):
        RestTasks(_Session(answer)).task_lists()


def test_a_grant_that_cannot_be_refreshed_is_auth_lost() -> None:
    class RefreshFailed(Exception):
        pass

    with pytest.raises(GoogleAuthLost):
        RestTasks(_Session(RefreshFailed()), auth_errors=(RefreshFailed,)).changed(LIST, None)
