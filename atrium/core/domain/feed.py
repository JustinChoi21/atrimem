"""Which tasks the read-only task feed shows, and how each becomes an event (ADR-023 ④ ⑥ ⑦).

Pure: the tasks come in as the token owner's `task.list` rows read with sensitive reads off (so a
sensitive task is never among them — ADR-023 ⑤), and `atrium/core/domain/ics.py` writes the text.

- **Open with a due date.** Status other than `done`, not retracted, `due` set.
- **The token's filters** (`FeedFilter`, stored on its row): assignee — the owner or nobody (the
  default), the owner only, or anyone; the priorities chosen (none = all); agent mail — tasks whose
  title starts with `[to:` — left out (the default), kept, or the only ones.
- **One all-day event per task.** `UID` `T-<n>@<host>` stays the same however the task changes;
  `SUMMARY` is `[p1] <title>`, or `[p1] Atrium task T-<n>` when titles are masked; `PRIORITY`
  p1 → 1, p2 → 5, p3 → 9; `URL` and `DESCRIPTION` are the console's task address and nothing else;
  `DTSTAMP` is the task's last change.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime

from atrium.core.contracts.records import FeedAgentMail, FeedAssignee, FeedFilter, JsonValue
from atrium.core.domain.ics import AllDayEvent

PRIORITY_LEVELS = {"p1": 1, "p2": 5, "p3": 9}  # RFC 5545 PRIORITY: 1 highest · 9 lowest
FEED_PRIORITIES = tuple(PRIORITY_LEVELS)
DONE_STATUS = "done"
AGENT_MAIL_PREFIX = "[to:"  # a message between agents (task title convention)
TASK_PATH = "/tasks/{id}"
UID_FORMAT = "{id}@{host}"
_STAMP_SUFFIX = "Z"


@dataclass(frozen=True, slots=True)
class FeedTask:
    """What the feed needs of one task row."""

    id: str
    title: str
    status: str
    priority: str
    assignee: str | None
    due: date | None
    updated_at: datetime
    retracted: bool = False


@dataclass(frozen=True, slots=True)
class FeedLinks:
    """The console's address (`[server] base_url`) and the host the UIDs carry."""

    base_url: str
    host: str

    def task_url(self, task_id: str) -> str:
        return self.base_url.rstrip("/") + TASK_PATH.format(id=task_id)


def _date(value: JsonValue) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _moment(value: JsonValue) -> datetime:
    """A stored `…Z` time as an aware UTC moment; the epoch when it cannot be read."""
    text = str(value or "").removesuffix(_STAMP_SUFFIX)
    try:
        return datetime.fromisoformat(text).replace(tzinfo=UTC)
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=UTC)


def _text(value: JsonValue) -> str:
    return "" if value is None else str(value)


def feed_task(row: Mapping[str, JsonValue]) -> FeedTask:
    """One `task.list` item (`entity_json`) as a `FeedTask`."""
    fields = row.get("fields")
    values: Mapping[str, JsonValue] = fields if isinstance(fields, dict) else {}
    assignee = values.get("assignee")
    return FeedTask(
        id=_text(row.get("id")),
        title=_text(values.get("title")),
        status=_text(values.get("status")),
        priority=_text(values.get("priority")),
        assignee=str(assignee) if assignee else None,
        due=_date(values.get("due")),
        updated_at=_moment(row.get("updated_at")),
        retracted=row.get("retracted") is True,
    )


def is_agent_mail(title: str) -> bool:
    """A message between agents: its title starts with `[to:` (case aside)."""
    return title.lstrip().lower().startswith(AGENT_MAIL_PREFIX)


def _assignee_ok(task: FeedTask, owner: str, assignee: FeedAssignee) -> bool:
    if assignee is FeedAssignee.ANYONE:
        return True
    if assignee is FeedAssignee.ME:
        return task.assignee == owner
    return task.assignee in (owner, None)


def _agent_mail_ok(task: FeedTask, agent_mail: FeedAgentMail) -> bool:
    if agent_mail is FeedAgentMail.INCLUDE:
        return True
    return is_agent_mail(task.title) is (agent_mail is FeedAgentMail.ONLY)


def shown(task: FeedTask, owner: str, feed: FeedFilter) -> bool:
    """Whether the feed of `owner`'s token with `feed` shows `task`."""
    open_with_due = task.due is not None and task.status != DONE_STATUS and not task.retracted
    priority_ok = not feed.priorities or task.priority in feed.priorities
    return (
        open_with_due
        and priority_ok
        and _assignee_ok(task, owner, feed.assignee)
        and _agent_mail_ok(task, feed.agent_mail)
    )


def task_event(task: FeedTask, links: FeedLinks, title: str) -> AllDayEvent:
    """The task as one all-day event; `title` is its title, or the masked words."""
    if task.due is None:
        raise ValueError(f"{task.id} has no due date")
    url = links.task_url(task.id)
    marker = f"[{task.priority}] " if task.priority else ""
    return AllDayEvent(
        uid=UID_FORMAT.format(id=task.id, host=links.host),
        day=task.due,
        summary=marker + title,
        stamp=task.updated_at,
        url=url,
        description=url,
        priority=PRIORITY_LEVELS.get(task.priority),
    )


def feed_events(
    tasks: Iterable[FeedTask],
    owner: str,
    feed: FeedFilter,
    links: FeedLinks,
    masked: Callable[[str], str],
) -> list[AllDayEvent]:
    """The events of every task the feed shows, by due date then id. `masked(task_id)` gives the
    words that stand for a title when the token masks titles."""
    kept = sorted(
        (t for t in tasks if shown(t, owner, feed)),
        key=lambda t: (t.due or date.max, _id_number(t.id)),
    )
    return [task_event(t, links, masked(t.id) if feed.mask_titles else t.title) for t in kept]


def _id_number(task_id: str) -> int:
    number = task_id.partition("-")[2]
    return int(number) if number.isdigit() else 0
