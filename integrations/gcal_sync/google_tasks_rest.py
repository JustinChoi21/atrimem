"""`GoogleTasks` over the Google Tasks REST API v1 (ADR-025 ④).

Like `google_rest.RestCalendar` it takes an authorised HTTP session and imports no Google library,
so the tests drive it with a fake session. Google Tasks has no `syncToken`: `changed` asks one
list with `updatedMin` (the last run minus `google_tasks.OVERLAP`) and deleted · hidden · completed
tasks included; the caller drops what it already saw with `google_tasks.skip_seen`.
"""

from datetime import datetime
from typing import Any
from urllib.parse import quote

from integrations.gcal_sync.google_rest import GoogleRest, HttpSession
from integrations.gcal_sync.google_tasks import (
    GTask,
    GTaskDraft,
    TaskList,
    gtask_body,
    gtask_view,
    rfc3339,
    task_list_view,
    updated_min,
)

TASKS_API = "https://tasks.googleapis.com/tasks/v1"
LISTS_PAGE = 1000  # Google's largest page of task lists
TASKS_PAGE = 100  # Google's largest page of tasks
TRUE = "true"


class RestTasks(GoogleRest):
    """The owner's task lists and tasks through the Tasks REST API."""

    def __init__(
        self, session: HttpSession, auth_errors: tuple[type[BaseException], ...] = ()
    ) -> None:
        super().__init__(session, auth_errors, TASKS_API)

    def _pages(self, path: str, params: dict[str, str]) -> list[Any]:
        """Every item of a paged listing."""
        found: list[Any] = []
        page: str | None = None
        while True:
            asked = params | ({"pageToken": page} if page else {})
            answer = self._json("GET", path, params=asked)
            found.extend(answer.get("items", []))
            page = answer.get("nextPageToken")
            if not page:
                return found

    def task_lists(self) -> list[TaskList]:
        items = self._pages("/users/@me/lists", {"maxResults": str(LISTS_PAGE)})
        return [task_list_view(item) for item in items]

    def task_list(self, list_id: str) -> TaskList:
        return task_list_view(self._json("GET", f"/users/@me/lists/{quote(list_id, safe='')}"))

    def changed(self, list_id: str, since: datetime | None) -> list[GTask]:
        params = {
            "maxResults": str(TASKS_PAGE),
            "showDeleted": TRUE,
            "showHidden": TRUE,
            "showCompleted": TRUE,
        }
        if since is not None:
            params["updatedMin"] = rfc3339(updated_min(since))
        return [gtask_view(item, list_id) for item in self._pages(_tasks(list_id), params)]

    def insert(self, list_id: str, draft: GTaskDraft) -> GTask:
        made = self._json("POST", _tasks(list_id), body=gtask_body(draft))
        return gtask_view(made, list_id)

    def patch(self, list_id: str, task_id: str, draft: GTaskDraft) -> GTask:
        changed = self._json("PATCH", _tasks(list_id, task_id), body=gtask_body(draft))
        return gtask_view(changed, list_id)

    def delete(self, list_id: str, task_id: str) -> None:
        self._delete(_tasks(list_id, task_id))

    def move(self, list_id: str, task_id: str, to_list_id: str) -> GTask:
        params = {"destinationTasklist": to_list_id}  # no `parent`: the top level of that list
        moved = self._json("POST", _tasks(list_id, task_id) + "/move", params=params)
        return gtask_view(moved, to_list_id)


def _tasks(list_id: str, task_id: str | None = None) -> str:
    path = f"/lists/{quote(list_id, safe='')}/tasks"
    return path if task_id is None else f"{path}/{quote(task_id, safe='')}"
