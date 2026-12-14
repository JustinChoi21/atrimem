"""Google Tasks as the bridge sees it, and the Tasks JSON it is made of (ADR-025 ④).

`GoogleTasks` is the small interface the sync uses: `google_tasks_rest.py` implements it over the
Tasks REST API v1, the tests with a fake. The translation between Google's task resources and
`GTask` / `GTaskDraft` is here and pure, and so are the two rules for finding changes without a
`syncToken`: ask from the last run minus `OVERLAP` (clocks differ), and skip what was already seen.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

from integrations.gcal_sync.model import EPOCH

COMPLETED = "completed"
NEEDS_ACTION = "needsAction"
OVERLAP = timedelta(minutes=2)  # `updatedMin` reaches back this far before the last run
TITLE_MAX = 1024  # Google's limits on a task's text
NOTES_MAX = 8192
GoogleJson = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TaskList:
    """One of the owner's Google task lists."""

    id: str
    title: str
    updated: datetime


@dataclass(frozen=True, slots=True)
class GTask:
    """One Google task (`tasks.list` item). `due` is a date only — Google calls it the scheduled
    date. `parent` is set for a subtask (output only; changed by `move`). `assigned` is a task
    assigned from Docs or Chat, which Google lets the bridge read but not edit."""

    id: str
    list_id: str
    title: str
    updated: datetime
    notes: str = ""
    completed: bool = False
    due: date | None = None
    deleted: bool = False
    hidden: bool = False
    parent: str | None = None
    web_link: str = ""
    assigned: bool = False


@dataclass(frozen=True, slots=True)
class GTaskDraft:
    """What to write to a task; None leaves a part as it is. `clear_due` removes the date."""

    title: str | None = None
    notes: str | None = None
    completed: bool | None = None
    due: date | None = None
    clear_due: bool = False


class GoogleTasks(Protocol):
    """The owner's Google task lists and tasks (ADR-025 ④). Errors are `google.GoogleError` and
    `google.GoogleAuthLost`, as for the calendar."""

    def task_lists(self) -> list[TaskList]: ...

    def task_list(self, list_id: str) -> TaskList:
        """One list, asked for by id; `google.GoogleNotFound` when Google no longer has it."""
        ...

    def changed(self, list_id: str, since: datetime | None) -> list[GTask]:
        """Every task of the list (deleted · hidden · completed included) whose `updated` is not
        before `updated_min(since)`; every task when `since` is None."""
        ...

    def insert(self, list_id: str, draft: GTaskDraft) -> GTask:
        """A new top-level task at the top of the list."""
        ...

    def patch(self, list_id: str, task_id: str, draft: GTaskDraft) -> GTask: ...

    def delete(self, list_id: str, task_id: str) -> None:
        """Delete; a task that is already gone is not an error."""
        ...

    def move(self, list_id: str, task_id: str, to_list_id: str) -> GTask:
        """Move a task to the top level of another list (Google's `move` with
        `destinationTasklist` — the task keeps its id)."""
        ...


# -- finding changes without a sync token ---------------------------------------------------------


def updated_min(since: datetime) -> datetime:
    """The `updatedMin` to ask with after a run at `since`: `OVERLAP` earlier, so a change stamped
    by a clock a little behind ours is not missed."""
    return since - OVERLAP


def rfc3339(moment: datetime) -> str:
    """A moment as Google's query parameters take it (UTC, `Z`, milliseconds)."""
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def skip_seen(tasks: Iterable[GTask], seen: Mapping[str, datetime]) -> list[GTask]:
    """The tasks whose `updated` is not the one last seen for their id — the overlap brings the
    unchanged ones back on every run."""
    return [t for t in tasks if seen.get(t.id) != t.updated]


# -- Google's JSON --------------------------------------------------------------------------------


def _moment(text: str | None) -> datetime:
    if not text:
        return EPOCH
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return EPOCH


def _day(text: str | None) -> date | None:
    """Google writes the scheduled date as a midnight timestamp; only its date counts."""
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def task_list_view(item: GoogleJson) -> TaskList:
    return TaskList(str(item["id"]), str(item.get("title") or ""), _moment(item.get("updated")))


def gtask_view(item: GoogleJson, list_id: str) -> GTask:
    """One `tasks` resource of `list_id` as a `GTask`."""
    return GTask(
        id=str(item["id"]),
        list_id=list_id,
        title=str(item.get("title") or ""),
        updated=_moment(item.get("updated")),
        notes=str(item.get("notes") or ""),
        completed=item.get("status") == COMPLETED,
        due=_day(item.get("due")),
        deleted=bool(item.get("deleted")),
        hidden=bool(item.get("hidden")),
        parent=item.get("parent") or None,
        web_link=str(item.get("webViewLink") or ""),
        assigned=bool(item.get("assignmentInfo")),
    )


def gtask_body(draft: GTaskDraft) -> dict[str, Any]:
    """The JSON to insert or patch. Text longer than Google takes is cut to its limit; reopening a
    task clears its completion time, as Google's own app does."""
    body: dict[str, Any] = {}
    if draft.title is not None:
        body["title"] = draft.title[:TITLE_MAX]
    if draft.notes is not None:
        body["notes"] = draft.notes[:NOTES_MAX]
    if draft.completed is not None:
        body["status"] = COMPLETED if draft.completed else NEEDS_ACTION
        if not draft.completed:
            body["completed"] = None
    if draft.clear_due:
        body["due"] = None
    elif draft.due is not None:
        body["due"] = f"{draft.due.isoformat()}T00:00:00.000Z"
    return body
