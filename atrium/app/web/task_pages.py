"""Tasks' work-flow screens (SCREENS §5) — SCR-010 list and board · SCR-011 detail with progress
notes · quick add · bulk Set status / Assign / Claim.

Tasks keep the common screens' routes and new/edit form (SCR-012 is SCR-102 with the registry's
defaults — backlog, p2) and draw their own list and detail over them (`EntityPages.add_flow`). The
work-flow posts (`atrium/app/web/routes.py` `TASK_ROUTES`) each run the one catalog action their
route declares: a bulk change is one command and one commit, so one Undo reverses it (REQ-032).
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from atrium.app.web.entity_display import Shown, field_value, parse_utc, relative_time
from atrium.app.web.entity_pages import (
    EntityPages,
    Outcome,
    Problem,
    Redirect,
    Render,
    Request,
    form_cmd,
    status_of,
)
from atrium.app.web.listing import Column, Filter, FilterOption, ListQuery, ListView
from atrium.app.web.viewer import Viewer
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.domain.task import DONE, STATUSES
from atrium.core.registry.keys import type_label, value_label
from atrium.core.registry.model import FieldKind, TypeDef
from atrium.core.registry.screens import PAGE_SIZE
from atrium.core.service import Rejected, Service
from atrium.core.service.search import MAX_LIMIT

TASKS = "/tasks"
VIEW, BOARD = "view", "board"
OPEN_STATUSES = tuple(s for s in STATUSES if s != DONE)
BOARD_DONE_DAYS = 14  # the board's Done column shows tasks finished in the last 14 days
BOARD_LIMIT = MAX_LIMIT  # cards per board column
MEMBER_CHOICES = 100
ALL, ME, NOBODY, ANY = "all", "me", "none", "any"
OVERDUE, THIS_WEEK = "overdue", "this_week"
WEEKDAYS = {"monday": 0, "sunday": 6}
FILTERS = ("status", "assignee", "priority", "source", "due", "project", "owed_to")
NOTICES = (
    "created",
    "saved",
    "retracted",
    "restored",
    "linked",
    "unlinked",
    "ref_added",
    "ref_removed",
    "status_changed",
    "assigned",
    "claimed",
    "note_added",
    "note_retracted",
    "bulk_status",
    "bulk_assigned",
    "marked",
    "unmarked",
)
_ROUTE_NOTICES = {
    "task_quick": "created",
    "task_status": "status_changed",
    "task_assign": "assigned",
    "task_claim": "claimed",
    "task_note_add": "note_added",
    "task_note_retract": "note_retracted",
    "task_bulk_status": "bulk_status",
    "task_bulk_assign": "bulk_assigned",
    "task_bulk_claim": "bulk_assigned",
}


@dataclass(frozen=True, slots=True)
class NoteView:
    id: str
    author: Shown
    via: str | None  # the AI client name when it came over MCP ("" = an unnamed client)
    when: Shown
    body: str
    retracted: bool
    reason: str | None
    can_retract: bool


@dataclass(frozen=True, slots=True)
class BoardColumn:
    status: str
    label_key: str
    cards: tuple[dict[str, Any], ...]
    total: int


def with_notice(url: str, notice: str) -> str:
    joiner = "&" if "?" in url else "?"
    return f"{url}{joiner}{urlencode({'notice': notice})}"


def back_to(target: str | None, fallback: str) -> str:
    """A same-site path with its query (a list keeps its filters), or `fallback`."""
    if not target or not target.startswith("/") or target.startswith("//"):
        return fallback
    return fallback if urlsplit(target).netloc else target


class TaskPages:
    """SCR-010 · 011 over the common screens, and the work-flow posts."""

    routes = frozenset({"entity_list", "entity_detail"})

    def __init__(
        self, service: Service, entities: EntityPages, week_starts_on: str = "monday"
    ) -> None:
        self.service = service
        self.entities = entities
        self.typedef: TypeDef = service.active.get("task")
        self.spec = entities.specs["task"]
        self.week_start = WEEKDAYS.get(week_starts_on, 0)
        entities.add_flow("task", self)
        self._posts = {
            "task_quick": self._quick,
            "task_status": self._status,
            "task_assign": self._assign,
            "task_claim": self._assign,
            "task_note_add": self._note_add,
            "task_note_retract": self._note_retract,
            "task_bulk_status": self._bulk,
            "task_bulk_assign": self._bulk,
            "task_bulk_claim": self._bulk,
            "task_sensitive": self._mark,
        }

    # -- the flow protocol (EntityPages) ----------------------------------------------------------

    def handle(self, typedef: TypeDef, request: Request) -> Outcome:
        if request.route == "entity_list":
            return self.list_page(request)
        return self.detail(typedef, request)

    def handle_route(self, request: Request) -> Outcome:
        """A work-flow POST (`TASK_ROUTES`)."""
        handler = self._posts.get(request.route)
        return None if handler is None else handler(request)

    # -- dates ------------------------------------------------------------------------------------

    def today(self) -> date:
        now = parse_utc(self.service.now())
        return date.today() if now is None else now.date()

    def _week(self) -> tuple[str, str]:
        today = self.today()
        start = today - timedelta(days=(today.weekday() - self.week_start) % 7)
        return start.isoformat(), (start + timedelta(days=6)).isoformat()

    def overdue(self, values: Mapping[str, Any]) -> bool:
        due = values.get("due")
        return isinstance(due, str) and values.get("status") != DONE and due < str(self.today())

    # -- SCR-010 filters --------------------------------------------------------------------------

    def _members(self, viewer: Viewer) -> list[tuple[str, str]]:
        page = self.entities.read(
            viewer, "person.list", {"limit": MEMBER_CHOICES, "filters": {"kind": "member"}}
        )
        return [(str(i["id"]), str(i["fields"]["name"])) for i in page["items"]]

    def _people(self, viewer: Viewer) -> list[tuple[str, str]]:
        page = self.entities.read(viewer, "person.list", {"limit": MEMBER_CHOICES})
        return [(str(i["id"]), str(i["fields"]["name"])) for i in page["items"]]

    def _ref_options(self, viewer: Viewer, name: str) -> list[FilterOption]:
        view = next(f for f in self.spec.list.filters if f.name == name)
        found: list[FilterOption] = []
        for type_name in view.ref_types:
            typedef = self.service.active.get(type_name)
            page = self.entities.read(viewer, f"{type_name}.list", {"limit": MEMBER_CHOICES})
            found += [
                FilterOption(str(i["id"]), "", text=str(i["fields"][typedef.title_field]))
                for i in page["items"]
            ]
        return found

    def _enum_filter(self, name: str, extra: tuple[FilterOption, ...] = ()) -> Filter:
        options = tuple(
            FilterOption(v, value_label("task", name, v)) for v in self.typedef.field(name).values
        )
        return Filter(name, f"types.task.fields.{name}", options + extra)

    def filters(self, viewer: Viewer) -> tuple[Filter, ...]:
        """SCR-010 filters. Reference filters appear once their target types are switched on."""
        people = [FilterOption(i, "", text=n) for i, n in self._members(viewer)]
        who = (FilterOption(ME, "tasks.filter.me"), FilterOption(NOBODY, "tasks.filter.nobody"))
        when = (
            FilterOption(OVERDUE, "tasks.filter.overdue"),
            FilterOption(THIS_WEEK, "tasks.filter.this_week"),
        )
        found = [
            self._enum_filter("status", (FilterOption(ALL, "tasks.filter.all_statuses"),)),
            Filter("assignee", "types.task.fields.assignee", (*who, *people)),
            self._enum_filter("priority"),
            self._enum_filter("source"),
            Filter("due", "types.task.fields.due", when),
        ]
        if self._has_targets("project"):
            projects = tuple(self._ref_options(viewer, "project"))
            found.append(Filter("project", "types.task.fields.project", projects))
        promised = FilterOption(ANY, "tasks.filter.any_promise")
        owed = (promised, *self._ref_options(viewer, "owed_to"))
        found.append(Filter("owed_to", "types.task.fields.owed_to", owed))
        return tuple(found)

    def _has_targets(self, name: str) -> bool:
        return bool(next(f for f in self.spec.list.filters if f.name == name).ref_types)

    def _filter_args(self, viewer: Viewer, query: ListQuery) -> dict[str, JsonValue]:
        chosen = query.filters
        found: dict[str, JsonValue] = {}
        status = chosen.get("status")
        if status in STATUSES:
            found["status"] = status
        elif status != ALL:
            found["status"] = list(OPEN_STATUSES)  # SCR-010: Done is left out by default
        assignee = chosen.get("assignee")
        if assignee is not None:
            found["assignee"] = {ME: viewer.id, NOBODY: None}.get(assignee, assignee)
        for name in ("priority", "source"):
            if chosen.get(name) in self.typedef.field(name).values:
                found[name] = chosen[name]
        due = chosen.get("due")
        if due == OVERDUE:
            found["due"] = {"lt": self.today().isoformat()}
            if status in (None, ALL):
                found["status"] = list(OPEN_STATUSES)
        elif due == THIS_WEEK:
            start, end = self._week()
            found["due"] = {"gte": start, "lte": end}
        if chosen.get("project") and self._has_targets("project"):
            found["project"] = chosen["project"]
        owed = chosen.get("owed_to")
        if owed is not None:
            found["owed_to"] = {"present": True} if owed == ANY else owed
        return found

    # -- SCR-010 list · board ---------------------------------------------------------------------

    def _query(self, request: Request) -> ListQuery:
        query = ListQuery.parse(request.query, (*FILTERS, VIEW))
        if request.query.get(VIEW) != BOARD:
            query = replace(query, filters={k: v for k, v in query.filters.items() if k != VIEW})
        sortable = {c.name for c in self.columns() if c.sortable}
        if query.sort not in sortable:
            query = replace(query, sort=None, descending=False)
        return query

    def columns(self) -> tuple[Column, ...]:
        fields = [
            Column(c.name, c.label_key)
            for c in self.spec.list.columns
            if c.name != "project" or self._has_targets("project")
        ]
        return (
            Column("pick", "tasks.col.pick", sortable=False),
            Column("id", "tasks.col.id", sortable=False),
            *fields,
            Column("updated_at", "tasks.col.updated"),
        )

    def _list_args(self, viewer: Viewer, query: ListQuery) -> dict[str, JsonValue]:
        args: dict[str, JsonValue] = {
            "limit": PAGE_SIZE,
            "filters": self._filter_args(viewer, query),
        }
        if query.page > 1:
            args["cursor"] = str((query.page - 1) * PAGE_SIZE)
        if query.include_retracted:
            args["include_retracted"] = True
        if query.search:
            args["query"] = query.search
        if query.sort:
            args |= {"sort": query.sort, "descending": query.descending}
        return args

    def _card(self, viewer: Viewer, item: Mapping[str, Any]) -> dict[str, Any]:
        row = self.entities.row(viewer, self.typedef, item)
        values = item["fields"]
        row["status"] = values.get("status")
        row["priority"] = values.get("priority")
        row["overdue"] = self.overdue(values)
        row["notes"] = int(item.get("note_count", 0))
        row["updated"] = relative_time(str(item["updated_at"]), self.service.now())
        return row

    def _board(self, viewer: Viewer, query: ListQuery) -> tuple[BoardColumn, ...]:
        base = self._filter_args(viewer, replace(query, filters={**query.filters, "status": ALL}))
        since = parse_utc(self.service.now())
        columns: list[BoardColumn] = []
        for status in STATUSES:
            filters: dict[str, JsonValue] = {**base, "status": status}
            if status == DONE and since is not None:
                start = since - timedelta(days=BOARD_DONE_DAYS)
                filters["updated_at"] = {"gte": start.replace(tzinfo=None).isoformat() + "Z"}
            args: dict[str, JsonValue] = {"limit": BOARD_LIMIT, "filters": filters}
            if query.search:
                args["query"] = query.search
            found = self.entities.read(viewer, "task.list", args)
            cards = tuple(self._card(viewer, item) for item in found["items"])
            label = value_label("task", "status", status)
            columns.append(BoardColumn(status, label, cards, int(found["total"])))
        return tuple(columns)

    def list_page(
        self, request: Request, problem: Problem | None = None, status: int = 200
    ) -> Render:
        viewer = request.viewer
        query = self._query(request)
        board = query.filters.get(VIEW) == BOARD
        filters = tuple(f for f in self.filters(viewer) if not (board and f.name == "status"))
        if board:
            columns = self._board(viewer, query)
            rows: list[Any] = [c for c in columns if c.cards] or []
            total = sum(c.total for c in columns)
        else:
            found = self.entities.read(viewer, "task.list", self._list_args(viewer, query))
            columns, total = (), int(found["total"])
            rows = [self._card(viewer, item) for item in found["items"]]
        view = ListView(TASKS, query, self.columns(), filters, total, sticky=(VIEW,))
        notice = request.query.get("notice")
        context = {
            "typedef": self.typedef,
            "spec": self.spec,
            "type_key": type_label("task"),
            "view": view,
            "rows": rows,
            "board": board,
            "board_columns": columns,
            "statuses": STATUSES,
            "members": self._members(viewer),
            "here": query.url(TASKS),
            "list_url": ListQuery().url(
                TASKS, filters={k: v for k, v in query.filters.items() if k != VIEW}
            ),
            "board_url": query.url(TASKS, filters={**query.filters, VIEW: BOARD}, page=1),
            "notice": notice if notice in NOTICES else None,
            "problem": problem,
            "cmd": uuid4().hex,
        }
        return Render("task_list.html", context, status)

    # -- SCR-011 detail ---------------------------------------------------------------------------

    def _notes(self, viewer: Viewer, found: Mapping[str, Any]) -> tuple[NoteView, ...]:
        now = self.service.now()
        notes: list[NoteView] = []
        for note in found.get("notes", []):
            via = note["client"] or "" if note["via"] == Via.MCP.value else None
            mine = note["author"] == viewer.id or viewer.is_admin
            notes.append(
                NoteView(
                    id=str(note["note"]),
                    author=self.entities.title(viewer, str(note["author"])),
                    via=via,
                    when=relative_time(str(note["at"]), now),
                    body=str(note["body"]),
                    retracted=bool(note["retracted"]),
                    reason=note["retracted_reason"],
                    can_retract=mine and not note["retracted"] and not found["retracted"],
                )
            )
        return tuple(notes)

    def _source(self, viewer: Viewer, values: Mapping[str, Any]) -> Shown:
        ref = values.get("source_ref")
        if isinstance(ref, str):
            return replace(self.entities.title(viewer, ref), key="tasks.from", params={"id": ref})
        return field_value(self.typedef, self.typedef.field("source"), values.get("source"), {}, "")

    def detail(
        self,
        typedef: TypeDef,
        request: Request,
        problem: Problem | None = None,
        status: int = 200,
    ) -> Outcome:
        drawn = self.entities.detail(typedef, request, problem, status)
        if not isinstance(drawn, Render):
            return drawn
        context = dict(drawn.context)
        found, viewer = context["found"], request.viewer
        values = found["fields"]
        head = ("title", "description", "status", "source", "source_ref")
        context |= {
            "fields": [
                (v, s)
                for v, s in context["fields"]
                if v.name not in head and (v.kind is not FieldKind.REF or v.ref_types)
            ],
            "description": values.get("description") or "",
            "status_value": values.get("status"),
            "statuses": STATUSES,
            "assignee": values.get("assignee"),
            "members": self._members(viewer),
            "can_claim": values.get("assignee") != viewer.id and not found["retracted"],
            "overdue": self.overdue(values),
            "source": self._source(viewer, values),
            "notes": self._notes(viewer, found),
            "notice": request.query.get("notice")
            if request.query.get("notice") in NOTICES
            else None,
            "notice_prefix": "tasks.notice.",
        }
        return Render("task_detail.html", context, drawn.status)

    def _mark(self, request: Request) -> Outcome:
        """Mark or unmark sensitive (ADR-021 · issue 124) — the common detail's own POST."""
        return self.entities.mark(self.typedef, request)

    # -- posts ------------------------------------------------------------------------------------

    def _apply(self, request: Request, **command: Any) -> Any:
        if request.action is None:
            raise RuntimeError(f"route {request.route} declares no catalog action")
        return self.service.apply(
            Command(
                cmd=form_cmd(request.form),
                action=request.action,
                actor=request.viewer.id,
                via=Via.WEB,
                **command,
            )
        )

    def _from_detail(self, request: Request, form_name: str, **command: Any) -> Outcome:
        task_id = request.path.get("entity_id", "")
        detail = f"{TASKS}/{task_id}"
        if self.entities.type_of(task_id) is not self.typedef:
            return None
        try:
            self._apply(request, target=task_id, **command)
        except Rejected as refused:
            problem = Problem(form_name, refused, dict(request.form))
            return self.detail(self.typedef, request, problem, status_of(refused))
        target = back_to(request.form.get("next"), detail)
        return Redirect(with_notice(target, _ROUTE_NOTICES[request.route]))

    def _status(self, request: Request) -> Outcome:
        return self._from_detail(request, "status", args={"status": request.form.get("status", "")})

    def _assign(self, request: Request) -> Outcome:
        if request.route == "task_claim":
            assignee: str | None = request.viewer.id
        else:
            assignee = request.form.get("assignee") or None
        return self._from_detail(request, "assign", args={"assignee": assignee})

    def _note_add(self, request: Request) -> Outcome:
        return self._from_detail(request, "note", args={"body": request.form.get("body", "")})

    def _note_retract(self, request: Request) -> Outcome:
        args = {"note": request.form.get("note", ""), "reason": request.form.get("reason", "")}
        return self._from_detail(request, "note_retract", args=args)

    def _quick(self, request: Request) -> Outcome:
        title = request.form.get("title", "")
        try:
            applied = self._apply(request, args={"title": title})
        except Rejected as refused:
            problem = Problem("quick", refused, {"title": title})
            return self.list_page(request, problem, status_of(refused))
        back = back_to(request.form.get("next"), TASKS)
        return Redirect(with_notice(back, "created") + f"&created={applied.target}")

    def _bulk(self, request: Request) -> Outcome:
        tasks: list[JsonValue] = list(request.lists.get("tasks", ()))
        args: dict[str, JsonValue] = {"tasks": tasks}
        if request.route == "task_bulk_status":
            args["status"] = request.form.get("status", "")
        elif request.route == "task_bulk_claim":
            args["assignee"] = request.viewer.id
        else:
            args["assignee"] = request.form.get("assignee") or None
        try:
            self._apply(request, args=args)
        except Rejected as refused:
            return self.list_page(request, Problem("bulk", refused), status_of(refused))
        back = back_to(request.form.get("next"), TASKS)
        return Redirect(with_notice(back, _ROUTE_NOTICES[request.route]))
