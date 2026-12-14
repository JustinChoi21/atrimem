"""A fake Google Tasks for the bridge's tests — never the network (ADR-025 ④).

Like `gcal_fakes.FakeCalendar` it keeps tasks as Google's own JSON resources and goes through the
bridge's real translation (`gtask_body` / `gtask_view`), so what the sync reads is shaped like the
real API's answers. Its clock is `now` (move it with `tick`): every change stamps `updated` with
it, and `changed` answers with the same `updatedMin` rule the REST adapter sends. The `user_*`
methods play the owner using Google's own Tasks app. `withheld` and `unlisted` play a listing that
comes back short (a cut-off page, a list missing from one answer).
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from integrations.gcal_sync.google import GoogleAuthLost, GoogleNotFound, GoogleScopeMissing
from integrations.gcal_sync.google_tasks import (
    COMPLETED,
    GTask,
    GTaskDraft,
    TaskList,
    gtask_body,
    gtask_view,
    task_list_view,
    updated_min,
)

START = datetime(2026, 12, 14, 9, tzinfo=UTC)


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class FakeTasks:
    def __init__(self, now: datetime = START) -> None:
        self.now = now
        self.lists: dict[str, dict[str, Any]] = {}
        self.items: dict[str, dict[str, Any]] = {}  # task id → the resource
        self.where: dict[str, str] = {}  # task id → its list id
        self.writes: list[tuple[str, str]] = []  # (operation, task id) the bridge made
        self.asked: list[tuple[str, datetime | None]] = []  # `changed` calls: (list id, since)
        self.auth_lost = False
        self.scope_missing = False  # the grant lacks this API's scope (HTTP 403)
        self.withheld: set[str] = set()  # task ids `changed` leaves out, as a cut-off page would
        self.unlisted: set[str] = set()  # list ids `task_lists` leaves out of its answer
        self._next = 0

    def tick(self, delta: timedelta) -> None:
        self.now += delta

    # --- the GoogleTasks interface ---------------------------------------------------------

    def _check(self) -> None:
        if self.auth_lost:
            raise GoogleAuthLost("grant revoked")
        if self.scope_missing:
            raise GoogleScopeMissing("insufficient permissions")

    def task_lists(self) -> list[TaskList]:
        self._check()
        return [task_list_view(i) for k, i in self.lists.items() if k not in self.unlisted]

    def task_list(self, list_id: str) -> TaskList:
        self._check()
        if list_id not in self.lists:
            raise GoogleNotFound(f"task list {list_id}: HTTP 404")
        return task_list_view(self.lists[list_id])

    def changed(self, list_id: str, since: datetime | None) -> list[GTask]:
        self._check()
        assert list_id in self.lists, list_id
        self.asked.append((list_id, since))
        floor = None if since is None else updated_min(since)
        return [
            gtask_view(item, list_id)
            for task_id, item in self.items.items()
            if self.where[task_id] == list_id
            and task_id not in self.withheld
            and (floor is None or datetime.fromisoformat(item["updated"]) >= floor)
        ]

    def insert(self, list_id: str, draft: GTaskDraft) -> GTask:
        self._check()
        item = self._new(list_id, gtask_body(draft))
        self.writes.append(("insert", item["id"]))
        return gtask_view(item, list_id)

    def patch(self, list_id: str, task_id: str, draft: GTaskDraft) -> GTask:
        self._check()
        assert self.where[task_id] == list_id
        self._apply(self.items[task_id], gtask_body(draft))
        self.writes.append(("patch", task_id))
        return gtask_view(self.items[task_id], list_id)

    def delete(self, list_id: str, task_id: str) -> None:
        self._check()
        if task_id in self.items and not self.items[task_id].get("deleted"):
            self._remove(task_id)
        self.writes.append(("delete", task_id))

    def move(self, list_id: str, task_id: str, to_list_id: str) -> GTask:
        self._check()
        assert self.where[task_id] == list_id and to_list_id in self.lists
        self.where[task_id] = to_list_id
        item = self.items[task_id]
        item.pop("parent", None)
        self._touch(item)
        self.writes.append(("move", task_id))
        return gtask_view(item, to_list_id)

    # --- the owner in Google's app ---------------------------------------------------------

    def user_list(self, title: str) -> str:
        self._next += 1
        list_id = f"list{self._next}"
        self.lists[list_id] = {"id": list_id, "title": title, "updated": _stamp(self.now)}
        return list_id

    def user_rename_list(self, list_id: str, title: str) -> None:
        self.lists[list_id] |= {"title": title, "updated": _stamp(self.now)}

    def user_delete_list(self, list_id: str) -> None:
        """Google removes the list and its tasks without a `deleted` item for any of them."""
        del self.lists[list_id]
        for task_id in [k for k, where in self.where.items() if where == list_id]:
            del self.items[task_id], self.where[task_id]

    def user_create(
        self,
        list_id: str,
        title: str,
        *,
        due: date | None = None,
        notes: str = "",
        parent: str | None = None,
    ) -> str:
        body = gtask_body(GTaskDraft(title=title, notes=notes, due=due))
        if parent is not None:
            body["parent"] = parent
        return str(self._new(list_id, body)["id"])

    def user_edit(self, task_id: str, draft: GTaskDraft) -> None:
        self._apply(self.items[task_id], gtask_body(draft))

    def user_clear_completed(self, list_id: str) -> None:
        """Google's "Delete all completed tasks": completed tasks become hidden."""
        for task_id, item in self.items.items():
            if self.where[task_id] == list_id and item.get("status") == COMPLETED:
                item["hidden"] = True
                self._touch(item)

    def user_delete(self, task_id: str) -> None:
        self._remove(task_id)

    # --- inside ----------------------------------------------------------------------------

    def _new(self, list_id: str, body: dict[str, Any]) -> dict[str, Any]:
        assert list_id in self.lists, list_id
        self._next += 1
        item = {"status": "needsAction"} | body
        item |= {"id": f"task{self._next}", "webViewLink": f"https://tasks.example/{self._next}"}
        self.items[item["id"]] = item
        self.where[item["id"]] = list_id
        self._touch(item)
        return item

    def _apply(self, item: dict[str, Any], body: dict[str, Any]) -> None:
        for key, value in body.items():
            if value is None:
                item.pop(key, None)
            else:
                item[key] = value
        if item.get("status") == COMPLETED and "completed" not in item:
            item["completed"] = _stamp(self.now)
        self._touch(item)

    def _remove(self, task_id: str) -> None:
        item = self.items[task_id]
        item["deleted"] = True
        self._touch(item)

    def _touch(self, item: dict[str, Any]) -> None:
        item["updated"] = _stamp(self.now)
