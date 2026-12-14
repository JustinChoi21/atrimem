"""Today — the console's first screen at `/` (SCR-001 · issue 158).

It answers "what do I do today" with no clicks, from read actions the console already has, as the
signed-in member (`via=web`), so the viewer's permissions and the sensitive marks apply as on
every other screen:

- **Handed to me** — open tasks assigned to the viewer that an AI made (`source = ai`), newest
  first. The stand-in for "decisions waiting" until a Decisions type exists.
- **Today's tasks** — the viewer's open tasks: overdue, then due today, then by priority.
- **Agent changes** — commits through MCP since yesterday 00:00 in the company time zone, grouped
  by AI client (by actor when a commit names no client). At most `MAX_LIMIT` commits are read;
  past that the screen says how many there were and links to Activity.
- **Recently changed pages** — when Pages are switched on.
- **Quick note** — when `[capture] inbox` is set (the template shows it; `POST /capture` saves).
- **Review count** — the same number as the sidebar badge, with a link to `/review`.

A workspace with no tasks and no pages shows the Welcome checklist in place of the task and page
blocks.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4
from zoneinfo import ZoneInfo

from atrium.app.web.activity_pages import REVIEW_COUNT, ActivityPages
from atrium.app.web.capture import SCREEN_SECRET_KINDS
from atrium.app.web.entity_display import Shown, parse_utc, relative_time
from atrium.app.web.entity_pages import EntityPages, Render, Request
from atrium.app.web.task_pages import ME, OPEN_STATUSES, TASKS, TaskPages
from atrium.app.web.viewer import Viewer
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.service import Service
from atrium.core.service.search import MAX_LIMIT

HANDED_LIMIT = 5
TODAY_LIMIT = 10
PAGES_LIMIT = 8
AGENT_LIMIT = MAX_LIMIT  # one `activity.list` call; past it the screen shows `total`
AI_SOURCE = "ai"
PAGE_TYPE = "page"
ACTIVITY_PATH = "/activity"
REVIEW_PATH = "/review"
CONNECTIONS_PATH = "/settings/connections"
NOTE_FIELD = "note"  # `/?note=<problem>` after a no-JS quick note that was refused
NOTE_PROBLEMS = ("secret", "invalid", "limit", "failed")
HANDED_LINK = f"{TASKS}?{urlencode({'assignee': ME, 'source': AI_SOURCE})}"
MINE_LINK = f"{TASKS}?{urlencode({'assignee': ME})}"
WELCOME_TYPES = ("task", "organization", "page")  # first steps, as their types are switched on


@dataclass(frozen=True, slots=True)
class TaskLine:
    title: Shown
    priority: str
    due: str | None
    overdue: bool
    due_today: bool


@dataclass(frozen=True, slots=True)
class AgentGroup:
    who: Shown  # the AI client (data) or, without one, the actor linked to its screen
    commits: int
    objects: int
    last: Shown


@dataclass(frozen=True, slots=True)
class PageLine:
    title: Shown
    summary: str
    when: Shown


@dataclass(frozen=True, slots=True)
class WelcomeStep:
    key: str
    href: str


def since_yesterday(now: datetime, zone: ZoneInfo) -> str:
    """Yesterday 00:00 in `zone`, as the UTC ISO time `activity.list` takes for `since`."""
    local = now.astimezone(zone).date() - timedelta(days=1)
    start = datetime.combine(local, time(), zone).astimezone(UTC)
    return start.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def group_commits(commits: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Commits by AI client — the actor when a commit names none: count, objects, last time.
    Newest group first; the commits arrive newest first, so a group's first commit is its last."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for commit in commits:
        client = commit.get("client")
        key = ("client", str(client)) if client else ("actor", str(commit["actor"]))
        group = groups.setdefault(
            key, {"kind": key[0], "name": key[1], "commits": 0, "targets": set(), "last": ""}
        )
        group["commits"] += 1
        group["targets"] |= {str(e["target"]) for e in commit.get("events") or ()}
        group["last"] = max(group["last"], str(commit["ts"]))
    return sorted(groups.values(), key=lambda g: g["last"], reverse=True)


def order_today(lines: Sequence[TaskLine]) -> list[TaskLine]:
    """Overdue, then due today, then the rest — each by priority, then due date."""

    def rank(line: TaskLine) -> tuple[int, str, str]:
        group = 0 if line.overdue else 1 if line.due_today else 2
        return group, line.priority, line.due or "9999-12-31"

    return sorted(lines, key=rank)


class TodayPages:
    def __init__(
        self,
        service: Service,
        entities: EntityPages,
        tasks: TaskPages,
        activity: ActivityPages,
        zone: ZoneInfo,
        connections: bool = False,
    ) -> None:
        self.service = service
        self.entities = entities
        self.tasks = tasks
        self.activity = activity
        self.zone = zone
        self.connections = connections  # Settings > Connections exists (a Welcome step)

    def _read(self, viewer: Viewer, action: str, args: Mapping[str, JsonValue]) -> Any:
        return self.service.read(viewer.id, Via.WEB, action, args)

    def _pages_on(self) -> bool:
        return PAGE_TYPE in self.service.active.names()

    def _pages_link(self) -> str | None:
        on = {t.name: t.route for t in self.service.active.types}
        return f"/{on[PAGE_TYPE]}" if PAGE_TYPE in on else None

    # -- tasks ------------------------------------------------------------------------------------

    def _line(self, item: Mapping[str, Any], today: date) -> TaskLine:
        values = item["fields"]
        due = values.get("due") if isinstance(values.get("due"), str) else None
        title = Shown(
            text=str(values.get("title") or item["id"]),
            href=self.entities.detail_path(str(item["id"])),
            title=str(item["id"]),
        )
        return TaskLine(
            title=title,
            priority=str(values.get("priority") or ""),
            due=due,
            overdue=self.tasks.overdue(values),
            due_today=due == today.isoformat(),
        )

    def _mine(self, viewer: Viewer) -> dict[str, JsonValue]:
        return {"assignee": viewer.id, "status": list(OPEN_STATUSES)}

    def handed(self, viewer: Viewer) -> tuple[list[TaskLine], int]:
        """Open tasks an AI made and handed to the viewer, newest first."""
        args: dict[str, JsonValue] = {
            "filters": {**self._mine(viewer), "source": AI_SOURCE},
            "sort": "created_at",
            "descending": True,
            "limit": HANDED_LIMIT,
        }
        found = self._read(viewer, "task.list", args)
        today = self.tasks.today()
        return [self._line(i, today) for i in found["items"]], int(found["total"])

    def today_tasks(self, viewer: Viewer) -> tuple[list[TaskLine], int]:
        """Due by today first (the earliest `TODAY_LIMIT`), then the rest in the registry's
        order (priority, due); `total` counts all the viewer's open tasks."""
        today = self.tasks.today()
        due_args: dict[str, JsonValue] = {
            "filters": {**self._mine(viewer), "due": {"lte": today.isoformat()}},
            "sort": "due",
            "limit": TODAY_LIMIT,
        }
        due = self._read(viewer, "task.list", due_args)["items"]
        taken = {str(i["id"]) for i in due}
        rest_args: dict[str, JsonValue] = {
            "filters": self._mine(viewer),
            "limit": TODAY_LIMIT + len(due),
        }
        found = self._read(viewer, "task.list", rest_args)
        rest = [i for i in found["items"] if str(i["id"]) not in taken]
        lines = [self._line(i, today) for i in [*due, *rest]]
        return order_today(lines)[:TODAY_LIMIT], int(found["total"])

    # -- agents · pages · welcome -----------------------------------------------------------------

    def agents(self, viewer: Viewer, now: str) -> tuple[list[AgentGroup], int, int]:
        """MCP commits since yesterday 00:00 by client: the groups, commits read, commits found."""
        moment = parse_utc(now) or datetime.now(UTC)
        args: dict[str, JsonValue] = {
            "via": Via.MCP.value,
            "since": since_yesterday(moment, self.zone),
            "limit": AGENT_LIMIT,
        }
        # Only what each commit touched is counted: no event values, so no page bodies (issue 218).
        found: Any = self.service.activity_brief(viewer.id, Via.WEB, args)
        groups = [
            AgentGroup(
                who=Shown(text=g["name"])
                if g["kind"] == "client"
                else self.entities.title(viewer, g["name"]),
                commits=g["commits"],
                objects=len(g["targets"]),
                last=relative_time(g["last"], now),
            )
            for g in group_commits(found["items"])
        ]
        return groups, len(found["items"]), int(found["total"])

    def recent_pages(self, viewer: Viewer, now: str) -> list[PageLine]:
        if not self._pages_on():
            return []
        args: dict[str, JsonValue] = {"sort": "updated_at", "descending": True}
        found = self._read(viewer, "page.list", {**args, "limit": PAGES_LIMIT})
        return [
            PageLine(
                title=Shown(
                    text=str(i["fields"].get("title") or i["id"]),
                    href=self.entities.detail_path(str(i["id"])),
                    title=str(i["id"]),
                ),
                summary=str(i["fields"].get("summary") or ""),
                when=relative_time(str(i["updated_at"]), now),
            )
            for i in found["items"]
        ]

    def empty(self, viewer: Viewer) -> bool:
        """No tasks and no pages the viewer can see — a new workspace."""
        if self._read(viewer, "task.list", {"limit": 1})["total"]:
            return False
        return not self._pages_on() or not self._read(viewer, "page.list", {"limit": 1})["total"]

    def welcome(self) -> list[WelcomeStep]:
        on = {t.name: t.route for t in self.service.active.types}
        steps = [
            WelcomeStep(f"today.welcome.{n}", f"/{on[n]}/new") for n in WELCOME_TYPES if n in on
        ]
        if self.connections:
            steps.append(WelcomeStep("today.welcome.connect", CONNECTIONS_PATH))
        return steps

    # -- the screen -------------------------------------------------------------------------------

    def page(self, request: Request) -> Render:
        viewer, now = request.viewer, self.service.now()
        groups, read, total = self.agents(viewer, now)
        empty = self.empty(viewer)
        handed, handed_total = ([], 0) if empty else self.handed(viewer)
        mine, mine_total = ([], 0) if empty else self.today_tasks(viewer)
        problem = request.query.get(NOTE_FIELD)
        context = {
            "empty": empty,
            "welcome": self.welcome() if empty else [],
            "handed": handed,
            "handed_total": handed_total,
            "handed_link": HANDED_LINK,
            "mine": mine,
            "mine_total": mine_total,
            "mine_link": MINE_LINK,
            "agents": groups,
            "agent_commits": read,
            "agent_total": total,
            "activity_link": ACTIVITY_PATH,
            "pages_on": self._pages_on(),
            "pages_link": self._pages_link(),
            "pages": [] if empty else self.recent_pages(viewer, now),
            REVIEW_COUNT: self.activity.review_count(viewer),
            "review_link": REVIEW_PATH,
            "note_key": uuid4().hex,  # one key per screen: a double submit saves one note
            "note_problem": problem if problem in NOTE_PROBLEMS else None,
            "secret_kinds": SCREEN_SECRET_KINDS,  # the words `capture.js` shows for a 422
        }
        return Render("home.html", context)
