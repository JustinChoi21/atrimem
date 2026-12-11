"""The demo workspace as a list of dated writes — the same content, moment and seed value always
give the same list (#190).

History is drawn over the last `DAYS` days and stops `QUIET` before the seeding moment; what is
newer is written out in the content (`[[recent]]`, `new`), so the last 24 hours look the same
whatever the seed value. `AGENT_COMMITS` of the writes are an AI client's (`via=mcp`).
"""

import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from ops.demo.content import FIRST, Content, Item

DAYS = 90
OLDEST = DAYS - 13  # the other pages are at most this many days old: FIRST takes the first days
NEWEST = 2
QUIET = timedelta(hours=24, minutes=30)
AGENT_COMMITS = 200
CLIENTS = {"Claude": 9, "ChatGPT": 6, "Claude Code": 3, "Gemini CLI": 2}  # name → weight
TIDY_CLIENT = "Claude"  # keeps the contents lists and "see also" lines
NIGHT_ENDS, NIGHT_STARTS = 5, 23  # drawn writes stay out of these local hours
SATURDAY = 5
_REFERENCE = re.compile(r"\{([wt]):([a-z-]+)\}")
_DAY = re.compile(r"\{d([+-]\d+)\}")
_MARKER = re.compile(r"\||- |\d+\. ")
_ROUTES = {"w": "pages", "t": "tasks"}


@dataclass(slots=True)
class Step:
    """One write. `key` names the page, task or person; text in `args` still holds references."""

    at: datetime
    action: str
    key: str
    args: Item
    client: str | None = None
    open_to_agents: bool = False  # may be drawn as an AI client's


@dataclass(slots=True)
class _Draft:
    """A page's body while its revisions are drawn."""

    text: str
    lines: list[str] = field(default_factory=list)  # log lines, newest first
    foot: str = ""

    def add(self, block: str) -> None:
        """A table row or list item joins the last one like it; anything else is a paragraph."""
        rows = self.text.split("\n")
        marker = _MARKER.match(block)
        alike = [i for i, row in enumerate(rows) if marker and _same_marker(row, block)]
        if alike:
            rows.insert(alike[-1] + 1, block)
            self.text = "\n".join(rows)
        else:
            self.text += "\n\n" + block

    def tick(self) -> None:
        if "☐" not in self.text:
            raise ValueError(f"nothing left to tick: {self.text[:40]!r}")
        self.text = self.text.replace("☐", "☑", 1)

    def body(self) -> str:
        return "\n\n".join(part for part in (self.text, "\n".join(self.lines), self.foot) if part)


def _same_marker(row: str, block: str) -> bool:
    a, b = _MARKER.match(row), _MARKER.match(block)
    return a is not None and b is not None and a[0][-2:] == b[0][-2:]


def _dated(page: Item) -> bool:
    """Whether the content says when the page is made (a log page: from its lines)."""
    return any(name in page for name in ("age", "new", "log", "entries"))


class Planner:
    def __init__(self, content: Content, now: datetime, zone: ZoneInfo, seed: int) -> None:
        self.content = content
        self.now = now.astimezone(UTC).replace(microsecond=0)
        self.zone = zone
        self.today = self.now.astimezone(zone).date()
        self.rng = random.Random(seed)
        self.steps: list[Step] = []
        self.created: dict[str, datetime] = {}
        self.drafts: dict[str, _Draft] = {}

    # -- time and words ---------------------------------------------------------------------------

    def ago(self, days: float) -> datetime:
        """That many days ago, moved out of the night and never inside the last day."""
        moment = min(self.now - timedelta(days=days), self.now - QUIET)
        hour = moment.astimezone(self.zone).hour
        if hour < NIGHT_ENDS or hour >= NIGHT_STARTS:
            moment -= timedelta(hours=self.rng.uniform(6, 14))
        return moment.replace(microsecond=0)

    def on(self, offset: int, hour: int) -> datetime:
        """Some minute of `hour` (local time) `offset` days from the seeding day."""
        day = self.today + timedelta(days=offset)
        local = datetime(day.year, day.month, day.day, hour, self.rng.randrange(60))
        return local.replace(tzinfo=self.zone).astimezone(UTC)

    def day(self, when: date) -> str:
        words = self.content.workspace
        name = words["weekdays"][when.weekday()]
        return str(words["date"].format(m=when.month, d=when.day, w=name))

    def dated(self, text: str) -> str:
        return _DAY.sub(lambda m: self.day(self.today + timedelta(days=int(m[1]))), text)

    def after(self, moment: datetime, text: str) -> datetime:
        """`moment`, or later when an item the text links to is made after it."""
        made = [self.created[m[2]] for m in _REFERENCE.finditer(text)]
        return max([moment, *(at + timedelta(minutes=7) for at in made)])

    def link(self, key: str) -> str:
        kind, items = ("t", self.content.tasks) if key in self.content.tasks else ("w", self.pages)
        return f"[{items[key]['title']}]({{{kind}:{key}}})"

    @property
    def pages(self) -> dict[str, Item]:
        return self.content.pages

    def step(
        self,
        at: datetime,
        action: str,
        key: str,
        args: Item,
        client: str | None = None,
        agents: bool = False,
    ) -> None:
        self.steps.append(Step(at, action, key, args, client, agents and client is None))

    # -- creation times ---------------------------------------------------------------------------

    def date_items(self) -> None:
        """When everything is made — spread evenly, so the map's replay grows at a steady pace,
        and known before any text links to it."""
        for n, key in enumerate(FIRST):  # two a day
            self.created[key] = self.on(1 - DAYS + n // 2, 9 if n % 2 == 0 else 17)
        self._date_pages()
        for key, task in self.content.tasks.items():
            for back in range(task.get("repeat", 0), 0, -1):
                due = task["due"] - task["every"] * back
                self.created[f"{key}~{back}"] = self.ago(5 - due)
            self.created[key] = self.after(self._task_made(task), task.get("text", ""))
        self._date_people()

    def _date_pages(self) -> None:
        drawn = [k for k, p in self.pages.items() if k not in FIRST and not _dated(p)]
        step = (OLDEST - NEWEST) / len(drawn)
        ages = [NEWEST + step * (n + self.rng.random()) for n in range(len(drawn))]
        for key, page in self.pages.items():
            if key in FIRST:
                continue
            parent = self.created[page["parent"]]
            if _dated(page):
                made = self._page_made(page)
            else:
                oldest = self.days_since(parent)
                age = self.rng.choice([a for a in ages if a < oldest] or ages)
                ages.remove(age)
                made = self.ago(age)
            self.created[key] = max(made, parent + timedelta(minutes=9))

    def _page_made(self, page: Item) -> datetime:
        if "new" in page:
            return self.now - timedelta(minutes=page["new"])
        if "age" in page:
            return self.ago(page["age"])
        count = page["log"]["times"] if "log" in page else len(page["entries"])
        every = page["log"]["every"] if "log" in page else page["entries_every"]
        closed = 7 / 6 if "closed" in page.get("log", {}) else 1
        return self.ago(min(count * every * closed + 2, OLDEST))

    def _task_made(self, task: Item) -> datetime:
        if "new" in task:
            return self.now - timedelta(minutes=task["new"])
        if "done" in task:
            return self.ago(self.rng.uniform(3, 12) - task["done"])
        oldest = 6 if "repeat" in task else OLDEST if task["status"] == "backlog" else 45
        return self.ago(task.get("age", self.rng.uniform(4, oldest)))

    def _date_people(self) -> None:
        """One every few days, each before the first task owed to them."""
        step = (DAYS - 10) / len(self.content.people)
        for n, key in enumerate(self.content.people):
            made = self.ago(DAYS - 1 - step * (n + self.rng.random()))
            owed = [self.created[t] for t in self.created if self._owed_to(t) == key]
            self.created[key] = min([made, *(at - timedelta(minutes=10) for at in owed)])

    def _owed_to(self, key: str) -> str | None:
        task = self.content.tasks.get(key.partition("~")[0], {})
        return task.get("owed")

    def days_since(self, moment: datetime) -> float:
        return (self.now - moment).total_seconds() / 86400

    # -- pages ------------------------------------------------------------------------------------

    def page(self, key: str, page: Item) -> None:
        made, client = self.created[key], page.get("by")
        draft = self.drafts[key] = _Draft(self.dated(page["body"][0]))
        private = self.is_private(key)
        args: Item = {name: page[name] for name in ("title", "summary") if name in page}
        args |= {"kind": page.get("kind", "note"), "parent": page["parent"], "body": draft.body()}
        self.step(made, "page.create", key, args, client, agents=not private)
        if page.get("sensitive"):
            self.step(made + timedelta(minutes=2), "page.set_sensitive", key, {"sensitive": True})
        for person in page.get("about", ()):
            at = max(made + timedelta(minutes=3), self.created[person] + timedelta(minutes=1))
            args = {"rel": "about", "to": person}
            self.step(at, "link.add", key, args, agents=not private)
        if "log" in page or "entries" in page:
            self._log(key, page, draft)
        else:
            self._revisions(key, page, draft, private)

    def is_private(self, key: str | None) -> bool:
        while key is not None:
            if self.pages[key].get("sensitive"):
                return True
            key = self.pages[key]["parent"]
        return False

    def _revisions(self, key: str, page: Item, draft: _Draft, private: bool) -> None:
        changes: list[tuple[str, Callable[[], None]]] = []
        for block in page["body"][1:]:
            text = self.dated(block)
            changes.append((text, lambda text=text: draft.add(text)))  # type: ignore[misc]
        changes += [("", draft.tick)] * page.get("ticks", 0)
        age = self.days_since(self.created[key])
        # squared: most changes come soon after the page is made, a few much later
        days = sorted((age * (1 - self.rng.random() ** 2) for _ in changes), reverse=True)
        last = self.created[key] + timedelta(minutes=5)
        for (text, change), ago in zip(changes, days, strict=True):
            change()
            last = self.after(max(self.ago(ago), last + timedelta(minutes=4)), text)
            self.step(last, "page.revise", key, {"body": draft.body()}, agents=not private)
        if "see" in page:
            links = " · ".join(self.link(other) for other in page["see"])
            draft.foot = f"{self.content.workspace['see']}: {links}"
            last = self.after(last + timedelta(minutes=20), links)
            self.step(last, "page.revise", key, {"body": draft.body()}, TIDY_CLIENT)

    def _log(self, key: str, page: Item, draft: _Draft) -> None:
        for at, line, client in self._lines(page):
            if self.created[key] < at < self.now - timedelta(minutes=3):
                draft.lines.insert(0, f"- {self.day(at.astimezone(self.zone).date())} {line}")
                self.step(at, "page.revise", key, {"body": draft.body()}, client)

    def _lines(self, page: Item) -> list[tuple[datetime, str, str | None]]:
        if "entries" in page:
            every, last = page["entries_every"], len(page["entries"]) - 1
            days = [-1 - every * (last - n) for n in range(last + 1)]
            days = [d - (self._weekday(d) == page.get("closed")) for d in days]  # the day before
            return [(self.on(d, 19), x, None) for d, x in zip(days, page["entries"], strict=True)]
        log = page["log"]
        all_days = range(-1, -DAYS, -log["every"])
        open_days = [d for d in all_days if self._weekday(d) != log.get("closed")][: log["times"]]
        return [
            (self.on(d, log["hour"]), self._drawn(log, d), log.get("by"))
            for d in reversed(open_days)
        ]

    def _weekday(self, offset: int) -> int:
        return (self.today + timedelta(days=offset)).weekday()

    def _drawn(self, log: Item, offset: int) -> str:
        busy = log.get("weekend", 1) if self._weekday(offset) >= SATURDAY else 1
        digits = log.get("digits")
        n = round(self.rng.uniform(*log["n"]) * busy, digits)
        amount = round(n * self.rng.uniform(*log["per"]))
        pick = self.rng.choice(log["pick"])
        return str(log["line"].format(n=n, amount=f"{amount:,}", pick=pick))

    def contents(self, key: str) -> None:
        """A top page lists its pages twice: when half of them are there, and when all are."""
        children = [k for k, p in self.pages.items() if p["parent"] == key and "new" not in p]
        children.sort(key=lambda k: self.created[k])
        for count in (len(children) // 2, len(children)):
            listed = "\n".join(f"- {self.link(child)}" for child in children[:count])
            self.drafts[key].foot = f"## {self.content.workspace['contents']}\n\n{listed}"
            at = self.after(self.created[key], listed)
            self.step(at, "page.revise", key, {"body": self.drafts[key].body()}, TIDY_CLIENT)

    def recent(self, change: Item) -> None:
        draft, text = self.drafts[change["page"]], self.dated(change.get("add", ""))
        if text:
            draft.add(text)
        else:
            draft.tick()
        at = self.now - timedelta(minutes=change["minutes"])
        if self.after(at, text) != at:
            raise ValueError(f"recent change of {change['page']} links to something newer")
        self.step(at, "page.revise", change["page"], {"body": draft.body()}, change.get("by"))

    # -- tasks and people -------------------------------------------------------------------------

    def task(self, key: str, task: Item) -> None:
        for back in range(task.get("repeat", 0), 0, -1):
            due = task["due"] - task["every"] * back
            made = self.created[f"{key}~{back}"]
            self._new_task(f"{key}~{back}", task, made, due, "ready")
            at = max(self.on(due, 14), made + timedelta(hours=1))
            self._status(min(at, self.now - QUIET), f"{key}~{back}", "done")
        made, status = self.created[key], task["status"]
        first = "backlog" if status == "backlog" else "ready"
        due = task.get("due", task.get("done"))
        self._new_task(key, task, made, due, first)
        if task.get("sensitive"):
            self.step(made + timedelta(minutes=2), "task.set_sensitive", key, {"sensitive": True})
        if status == "in_progress":
            at = made + (self.now - made) * self.rng.uniform(0.2, 0.6)
            self._status(at, key, status)
        if status == "done":
            self._status(max(self.on(task["done"], 15), made + timedelta(hours=2)), key, status)
        notes = task.get("notes", ())
        for n, note in enumerate(notes, 1):
            at = made + (self.now - QUIET - made) * n / (len(notes) + 1)
            self.step(at, "task.add_note", key, {"body": note}, agents=True)

    def _new_task(self, key: str, task: Item, made: datetime, due: int | None, status: str) -> None:
        args: Item = {"title": task["title"], "description": task.get("text", "")}
        args |= {"status": status, "priority": task.get("priority", "p2"), "assignee": "owner"}
        if due is not None:
            args["due"] = (self.today + timedelta(days=due)).isoformat()
        if "owed" in task:
            args["owed_to"] = task["owed"]
        self.step(made, "task.create", key, args, task.get("ai"))

    def _status(self, at: datetime, key: str, status: str) -> None:
        self.step(at, "task.set_status", key, {"status": status}, agents=True)

    def person(self, key: str) -> None:
        name, title, memo = self.content.people[key]
        args = {"name": name, "kind": "contact", "title": title, "memo": memo}
        local = name.split()[0].lower() if name.isascii() else key
        args["email"] = f"{local}@example.com"
        self.step(self.created[key], "person.create", key, args)

    # -- the whole --------------------------------------------------------------------------------

    def assign_agents(self) -> None:
        """Draw AI clients for enough of the open writes to make `AGENT_COMMITS` in all."""
        wanted = AGENT_COMMITS - sum(s.client is not None for s in self.steps)
        for step in self.rng.sample([s for s in self.steps if s.open_to_agents], wanted):
            step.client = self.rng.choices(list(CLIENTS), list(CLIENTS.values()))[0]

    def run(self) -> list[Step]:
        self.date_items()
        for key in self.content.people:
            self.person(key)
        for key, page in self.pages.items():
            self.page(key, page)
        for key, page in self.pages.items():
            if page["parent"] is None:
                self.contents(key)
        for key, task in self.content.tasks.items():
            self.task(key, task)
        for change in sorted(self.content.recent, key=lambda c: -int(c["minutes"])):
            self.recent(change)
        self.assign_agents()
        self.steps.sort(key=lambda s: s.at)  # stable: equal times keep the order made
        return self.steps


def numbered(steps: list[Step]) -> dict[str, str]:
    """The id every created item gets in an empty workspace whose only person is P-1."""
    counts = {"person": 1, "page": 0, "task": 0}
    letters = {"person": "P", "page": "W", "task": "T"}
    ids = {"owner": "P-1"}
    for step in steps:
        kind, _, verb = step.action.partition(".")
        if verb == "create":
            counts[kind] += 1
            ids[step.key] = f"{letters[kind]}-{counts[kind]}"
    return ids


def with_ids(text: str, ids: dict[str, str]) -> str:
    """`{w:<key>}` · `{t:<key>}` as the item's console path — a link the server counts."""
    return _REFERENCE.sub(lambda m: f"/{_ROUTES[m[1]]}/{ids[m[2]]}", text)
