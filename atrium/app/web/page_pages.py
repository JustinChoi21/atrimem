"""Pages' screens (SCR-077 — I-21) — list · detail with the rendered body · edit · history.

Pages keep the common routes for new, retract, restore and relations, and draw their own list
(kind badge · title with its one-line summary · what it is about · updated, filtered by kind,
newest first) and
detail (kind badge · summary · markdown body · "Revision 4 · 1d ago by Dana") over them
(`EntityPages.add_flow`). Edit is the common form posting to `page_edit`, which runs
`page.revise`: Save is the page's next revision, and `base_ver` stops a stale form from overwriting
a newer one. History lists every revision and shows the one picked (`?rev=n`).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from atrium.app.web.entity_display import Shown, relative_time
from atrium.app.web.entity_forms import parse_submission, submitted_text
from atrium.app.web.entity_pages import (
    EntityPages,
    Outcome,
    Problem,
    ReadTree,
    Redirect,
    RelationBlock,
    Render,
    Request,
    form_cmd,
    status_of,
)
from atrium.app.web.listing import Column, Filter, FilterOption, ListQuery, ListView
from atrium.app.web.viewer import Viewer
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.domain.page import is_sensitive, move_changes_sensitivity
from atrium.core.registry.keys import type_label, value_label
from atrium.core.registry.model import TypeDef
from atrium.core.registry.screens import PAGE_SIZE
from atrium.core.service import RejectCode, Rejected, Service

PAGES = "/pages"
ABOUT = "about"
KIND = "kind"
SUMMARY = "summary"
PARENT = "parent"
CHILD_OF = "child_of"
TOP = "top"  # the list's "top level only" filter value: `parent` empty
SORTABLE = ("title", "updated_at")
# The list opens newest first (issue 154). Only this screen: `page.toml` `[list] sort = "title"`
# still orders siblings and the `list` tool, and a search without a sort reads by rank (issue 111).
DEFAULT_SORT = ("updated_at", True)
NOTICES = ("revised", "saved")  # a new revision · only title, kind or summary changed
CONFIRM_MOVE = "confirm_sensitive"  # the edit form's answer to "this move changes sensitivity"


@dataclass(frozen=True, slots=True)
class RevisionView:
    """One revision as the screens show it: "Revision 4 · 1d ago by Dana (via Claude)"."""

    n: int
    id: str
    author: Shown
    via: str | None  # the AI client name when it came over MCP ("" = an unnamed client)
    when: Shown
    title: str
    href: str


class PagePages:
    """SCR-077 over the common screens, and the edit and history routes (`PAGE_ROUTES`)."""

    routes = frozenset({"entity_list", "entity_detail"})

    def __init__(self, service: Service, entities: EntityPages) -> None:
        self.service = service
        self.entities = entities
        self.typedef: TypeDef = service.active.get("page")
        self.spec = entities.specs["page"]
        entities.add_flow("page", self)
        self._routes = {
            "page_edit": self._edit,
            "page_history": self._history,
            "page_sensitive": self._mark,
        }

    # -- the flow protocol (EntityPages) ----------------------------------------------------------

    def handle(self, typedef: TypeDef, request: Request) -> Outcome:
        if request.route == "entity_list":
            return self.list_page(request)
        return self.detail(typedef, request)

    def handle_route(self, request: Request) -> Outcome:
        handler = self._routes.get(request.route)
        return None if handler is None else handler(request)

    # -- shared pieces ----------------------------------------------------------------------------

    def _get(self, viewer: Viewer, page_id: str) -> dict[str, Any] | None:
        if self.entities.type_of(page_id) is not self.typedef:
            return None
        try:
            found = self.entities.read(viewer, "page.get", {"id": page_id})
        except Rejected as refused:
            if refused.code in (RejectCode.NOT_FOUND, RejectCode.INVALID):
                return None
            raise
        return dict(found)

    def _about(self, viewer: Viewer, found: Mapping[str, Any]) -> tuple[Shown, ...]:
        """What the page is about — the targets of its `about` links."""
        return tuple(
            self.entities.title(viewer, str(link["to"]))
            for link in found["links"]
            if link["rel"] == ABOUT and link["from"] == found["id"]
        )

    def _revision(self, viewer: Viewer, page_id: str, entry: Mapping[str, Any]) -> RevisionView:
        via = entry["client"] or "" if entry["via"] == Via.MCP.value else None
        return RevisionView(
            n=int(entry["n"]),
            id=str(entry["revision"]),
            author=self.entities.title(viewer, str(entry["author"])),
            via=via,
            when=relative_time(str(entry["at"]), self.service.now()),
            title=str(entry["title"]),
            href=f"{PAGES}/{page_id}/history?rev={entry['n']}",
        )

    # -- list -------------------------------------------------------------------------------------

    def columns(self) -> tuple[Column, ...]:
        return (
            Column(KIND, "pages.col.kind", sortable=False),
            Column("title", "types.page.fields.title"),
            Column(ABOUT, "pages.col.about", sortable=False),
            Column("updated_at", "pages.col.updated"),
        )

    def kinds(self) -> tuple[str, ...]:
        return self.typedef.field(KIND).values

    def filters(self) -> tuple[Filter, ...]:
        """The kind filter (one option per kind, in the registry's order) and "top level only"."""
        options = tuple(FilterOption(v, value_label("page", KIND, v)) for v in self.kinds())
        top = (FilterOption(TOP, "pages.top_only"),)
        return (
            Filter(KIND, "types.page.fields.kind", options),
            Filter(PARENT, "types.page.fields.parent", top),
        )

    def _list_args(self, query: ListQuery) -> dict[str, JsonValue]:
        args: dict[str, JsonValue] = {"limit": PAGE_SIZE}
        filters: dict[str, JsonValue] = {}
        kind = query.filters.get(KIND)
        if kind in self.kinds():
            filters[KIND] = kind
        if query.filters.get(PARENT) == TOP:
            filters[PARENT] = None
        if filters:
            args["filters"] = filters
        if query.page > 1:
            args["cursor"] = str((query.page - 1) * PAGE_SIZE)
        if query.include_retracted:
            args["include_retracted"] = True
        if query.search:
            args["query"] = query.search
        sort, descending = query.ordered(DEFAULT_SORT)
        if sort:
            args |= {"sort": sort, "descending": descending}
        return args

    def _rows(self, viewer: Viewer, items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """The list's rows, with what each page is about (`_about`) — read for all the rows at
        once, not one `page.get` per row with its links, revisions and path (issue 218)."""
        rows = self.entities.rows(viewer, self.typedef, items)
        ids = [str(item["id"]) for item in items]
        about = self.service.outgoing(viewer.id, Via.WEB, ids, ABOUT)
        titles = self.entities.titles(viewer, (to for ends in about.values() for to in ends))
        now = self.service.now()
        for row, item in zip(rows, items, strict=True):
            row["about"] = tuple(titles[to] for to in about.get(str(item["id"]), ()))
            row["updated"] = relative_time(str(item["updated_at"]), now)
        return rows

    def list_page(self, request: Request) -> Render:
        viewer = request.viewer
        query = ListQuery.parse(request.query, (KIND, PARENT))
        if query.sort not in SORTABLE:
            query = replace(query, sort=None, descending=False)
        found = self.entities.read(viewer, "page.list", self._list_args(query))
        total = int(found["total"])
        view = ListView(
            PAGES, query, self.columns(), self.filters(), total, default_sort=DEFAULT_SORT
        )
        context = {
            "typedef": self.typedef,
            "spec": self.spec,
            "type_key": type_label("page"),
            "view": view,
            "rows": self._rows(viewer, found["items"]),
        }
        return Render("page_list.html", context)

    # -- detail -----------------------------------------------------------------------------------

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
        found = context["found"]
        latest = found.get("revision")
        notice = request.query.get("notice")
        kind = found["fields"].get(KIND)
        context |= {
            "badge": None if kind is None else Shown(key=value_label("page", KIND, str(kind))),
            "summary": found["fields"].get(SUMMARY) or "",
            "body": found["fields"].get("body") or "",
            "revision": None
            if latest is None
            else self._revision(request.viewer, str(found["id"]), latest),
            "revision_count": int(found.get("revision_count", 0)),
            "history": f"{PAGES}/{found['id']}/history",
            "crumbs": tuple(
                Shown(text=str(step["title"]), href=f"{PAGES}/{step['id']}", title=str(step["id"]))
                for step in found.get("path", ())
            ),
            "relations": self._children_by_title(context["relations"]),
        }
        if notice in NOTICES:
            context |= {"notice": notice, "notice_prefix": "pages.notice."}
        return Render("page_detail.html", context, drawn.status)

    @staticmethod
    def _children_by_title(blocks: tuple[RelationBlock, ...]) -> tuple[RelationBlock, ...]:
        """Child pages read by title, as siblings do everywhere (#65)."""
        return tuple(
            replace(b, rows=tuple(sorted(b.rows, key=lambda r: (r.other.text or "").casefold())))
            if b.panel.rel == CHILD_OF and b.panel.direction == "in"
            else b
            for b in blocks
        )

    def _mark(self, request: Request) -> Outcome:
        """Mark or unmark sensitive (ADR-021 · issue 124) — the common detail's own POST."""
        return self.entities.mark(self.typedef, request)

    # -- edit = a new revision --------------------------------------------------------------------

    def _edit(self, request: Request) -> Outcome:
        viewer, page_id = request.viewer, request.path.get("entity_id", "")
        found = self._get(viewer, page_id)
        if found is None:
            return None
        detail = f"{PAGES}/{page_id}"
        if found["retracted"]:
            return Redirect(detail)
        if request.method != "POST":
            return self.entities.form(self.typedef, request, found["fields"], found)
        args = parse_submission(self.typedef, request.form, self.spec.form.fields)
        crossing = self._crossing(request, found, args)
        if crossing is not None:
            kept = submitted_text(self.typedef, request.form)
            asked = self.entities.form(self.typedef, request, kept, found)
            return Render(asked.template, asked.context | {"sensitive_move": crossing})
        base = request.form.get("base_ver", "")
        try:
            self.service.apply(
                Command(
                    cmd=form_cmd(request.form),
                    action=request.action or "page.revise",
                    actor=viewer.id,
                    via=Via.WEB,
                    target=page_id,
                    base_ver=int(base) if base.isdigit() else None,
                    args=args,
                )
            )
        except Rejected as refused:
            kept = submitted_text(self.typedef, request.form)
            return self.entities.form(
                self.typedef, request, kept, found, refused, status_of(refused)
            )
        after = self._get(viewer, page_id)
        count = int(found.get("revision_count", 0))
        revised = after is not None and int(after.get("revision_count", 0)) > count
        return Redirect(f"{detail}?notice={'revised' if revised else 'saved'}")

    def _crossing(
        self, request: Request, found: Mapping[str, Any], args: Mapping[str, JsonValue]
    ) -> str | None:
        """`into` or `out_of` when the new parent moves the page into or out of a marked subtree
        and the admin has not confirmed it yet (ADR-021 ③ · issue 124); None otherwise. A member's
        move of that kind is refused by the service, so only an admin is asked."""
        parent = args.get(PARENT)
        unchanged = parent == found["fields"].get(PARENT)
        if not request.viewer.is_admin or PARENT not in args or unchanged:
            return None
        if request.form.get(CONFIRM_MOVE) == "yes":
            return None
        tree = ReadTree(self.entities, request.viewer)
        page_id = str(found["id"])
        if not move_changes_sensitivity(page_id, parent, tree):
            return None
        return "out_of" if is_sensitive(page_id, tree) else "into"

    # -- history ----------------------------------------------------------------------------------

    def _picked(self, request: Request) -> int | None:
        raw = request.query.get("rev", "")
        return int(raw) if raw.isdigit() and int(raw) > 0 else None

    def _history(self, request: Request) -> Outcome:
        viewer, page_id = request.viewer, request.path.get("entity_id", "")
        found = self._get(viewer, page_id)
        if found is None:
            return None
        args: dict[str, JsonValue] = {"id": page_id}
        picked = self._picked(request)
        if picked is not None:
            args["n"] = picked
        try:
            history = self.entities.read(viewer, "page.history", args)
        except Rejected as refused:
            if refused.code is RejectCode.NOT_FOUND:
                return None
            raise
        selected = history["selected"]
        context = {
            "typedef": self.typedef,
            "spec": self.spec,
            "type_key": type_label("page"),
            "found": found,
            "title": found["fields"].get("title") or page_id,
            "revisions": [self._revision(viewer, page_id, r) for r in history["items"]],
            "selected": None if selected is None else self._revision(viewer, page_id, selected),
            "selected_body": None if selected is None else str(selected["body"]),
            "latest_n": int(history["items"][0]["n"]) if history["items"] else None,
            "detail": f"{PAGES}/{page_id}",
        }
        return Render("page_history.html", context)
