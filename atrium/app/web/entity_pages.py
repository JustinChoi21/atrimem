"""The common screens of every switched-on type (SCREENS §4 · REQ-027) — SCR-100 list ·
SCR-101 detail (relations · external refs · retract/restore) · SCR-102 new and edit.

Everything is drawn from the registry's screen specs (`atrium/core/registry/screens.py`), so
defining one more type gives it these screens with no code here. Reads and writes go through
`atrium/core/service` as the signed-in member with `via=web`: every read checks permission again,
and every POST runs exactly the catalog action its route declares (`atrium/app/web/routes.py`
`RouteSpec.action` — ADR-003 ⑥).

No Starlette here: `server.py` hands in the path, query and form as plain mappings and turns the
`Outcome` (a page to draw or a 303 target) into a response.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode
from uuid import uuid4

from atrium.app.web.entity_display import Shown, field_value, relative_time
from atrium.app.web.entity_forms import Choice, form_inputs, parse_submission, submitted_text
from atrium.app.web.listing import Column, Filter, FilterOption, ListQuery, ListView
from atrium.app.web.routes import LINKS_PATH
from atrium.app.web.viewer import Viewer
from atrium.core.contracts.ids import InvalidIdError, Prefix, parse_entity_id
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.domain.external_refs import RefKey, ref_key
from atrium.core.domain.page import PAGE, SENSITIVE, ancestors
from atrium.core.registry import Registry
from atrium.core.registry.keys import type_label
from atrium.core.registry.model import FieldKind, Role, TypeDef
from atrium.core.registry.registry import UnknownTypeError
from atrium.core.registry.screens import (
    PAGE_SIZE,
    FieldView,
    RelationPanel,
    TypeScreens,
    screens_for,
)
from atrium.core.service import RejectCode, Rejected, Service

REF_CHOICES = 100  # reference selects and filters offer this many objects per type
CANDIDATES = 10  # "Add relation" shows this many matches
ALSO_SHOWN = 5  # other objects named on an external ref's "also on" line (issue 221)
REF_LIST = "external_ref.list"
REF_LIST_LIMIT = 100  # the references of one object the reverse lookup reads at once
MAX_CMD_LENGTH = 200
NOTICES = (
    "created",
    "saved",
    "retracted",
    "restored",
    "linked",
    "unlinked",
    "ref_added",
    "ref_removed",
    "marked",
    "unmarked",
)
OUT, IN = "out", "in"
_STATUS_OF: dict[RejectCode, int] = {
    RejectCode.INVALID: 400,
    RejectCode.FORBIDDEN: 403,
    RejectCode.UNKNOWN_ACTOR: 403,
    RejectCode.HUMAN_ONLY: 403,
    RejectCode.OUT_OF_SCOPE: 403,
    RejectCode.NOT_FOUND: 404,
    RejectCode.CONFLICT: 409,
    RejectCode.CHANGED_AFTER: 409,
    RejectCode.ALREADY_UNDONE: 409,
}
FALLBACK_STATUS = 400


class FlowPages(Protocol):
    """A type with a work flow replaces some common screens (SCREENS §5~§10 — Tasks first)."""

    routes: frozenset[str]  # route names it draws instead of the common screen

    def handle(self, typedef: TypeDef, request: "Request") -> "Outcome": ...

    def detail(
        self, typedef: TypeDef, request: "Request", problem: "Problem | None", status: int
    ) -> "Outcome": ...


@dataclass(frozen=True, slots=True)
class Render:
    template: str
    context: dict[str, Any]
    status: int = 200


@dataclass(frozen=True, slots=True)
class Redirect:
    url: str


Outcome = Render | Redirect | None  # None = 404


@dataclass(frozen=True, slots=True)
class Request:
    """One console request, already taken apart by `server.py`."""

    route: str  # the route name in the ledger
    method: str
    path: Mapping[str, str]
    query: Mapping[str, str]
    form: Mapping[str, str]
    viewer: Viewer
    action: str | None = None  # the catalog action template the route declares
    # Every value of a field sent more than once (the Tasks list's row checkboxes `tasks`).
    lists: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Change:
    """The last commit that touched an object — "Updated 3h ago by Dana (via Claude)"."""

    when: Shown
    actor: str
    via: str | None  # the AI client or System name when the change did not come from a person
    href: str | None = None  # the commit in Activity (SCR-051)


@dataclass(frozen=True, slots=True)
class LinkRow:
    other: Shown
    from_id: str
    rel: str
    to_id: str
    removable: bool


@dataclass(frozen=True, slots=True)
class RelationBlock:
    panel: RelationPanel
    rows: tuple[LinkRow, ...]
    addable: bool
    open: bool
    query: str = ""
    candidates: tuple[tuple[str, Shown], ...] = ()  # (object id, title)


@dataclass(frozen=True, slots=True)
class RefRow:
    ref: int
    label: str | None
    url: str | None
    ext_id: str | None
    system: Shown | None
    # The reverse lookup (issue 221): the other objects that carry the same reference — the first
    # `ALSO_SHOWN`, how many in all, and the Links screen narrowed to it when not all are shown.
    others: tuple[Shown, ...] = ()
    other_count: int = 0
    all_url: str | None = None


@dataclass(frozen=True, slots=True)
class Problem:
    """A refused POST shown on the page: which form it came from and what was typed."""

    form: str  # "retract" · "link" · "ref" · "page"
    refused: Rejected
    kept: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Sensitivity:
    """The detail screen's "sensitive" badge and mark control (ADR-021 · issue 124). A page is
    sensitive by its own mark or by a page above it (`inherited` — the nearest marked one); a task
    by its own mark only. Every member sees the badge; only an admin gets `can_mark`."""

    own: bool
    inherited: Shown | None
    can_mark: bool

    @property
    def sensitive(self) -> bool:
        return self.own or self.inherited is not None


class ReadTree:
    """`atrium.core.domain.page`'s lookup over the viewer's own reads — a member's console path
    reads every page (ADR-021 ⑦), so the tree it shows is the stored one."""

    def __init__(self, pages: "EntityPages", viewer: Viewer) -> None:
        self.pages = pages
        self.viewer = viewer
        self._rows: dict[str, Mapping[str, object] | None] = {}

    def fetch(self, type_name: str, entity_id: str) -> Mapping[str, object] | None:
        if entity_id not in self._rows:
            found = self.pages.get(self.viewer, entity_id)
            ok = found is not None and found["type"] == type_name
            self._rows[entity_id] = dict(found["fields"]) if ok and found else None
        return self._rows[entity_id]

    def ids_where(self, type_name: str, equals: Mapping[str, JsonValue]) -> list[str]:
        """Not needed: the sensitivity rules walk up the tree and never list."""
        raise NotImplementedError

    def marked_above(self, page_id: str) -> str | None:
        """The nearest page above `page_id` that carries the mark itself, or None."""
        for above in ancestors(page_id, self):
            row = self.fetch(PAGE, above)
            if row is not None and bool(row.get(SENSITIVE)):
                return above
        return None


def status_of(refused: Rejected) -> int:
    return _STATUS_OF.get(refused.code, FALLBACK_STATUS)


def form_cmd(form: Mapping[str, str]) -> str:
    """The form's idempotency key (one per drawn form, so a double submit replays — ADR-003 ①)."""
    sent = form.get("cmd", "")
    return f"web:{sent}" if sent and len(sent) <= MAX_CMD_LENGTH else f"web:{uuid4().hex}"


class EntityPages:
    def __init__(self, service: Service) -> None:
        self.service = service
        self.registry: Registry = service.active
        self.by_route = {t.route: t for t in self.registry.types}
        self.specs: dict[str, TypeScreens] = {
            t.name: screens_for(self.registry, t.name) for t in self.registry.types
        }
        self._handlers = {
            "entity_list": self._list,
            "entity_new": self._new,
            "entity_detail": self._detail,
            "entity_edit": self._edit,
            "entity_retract": self._retract,
            "entity_restore": self._restore,
            "entity_link_add": self._link,
            "entity_link_remove": self._link,
            "entity_ref_add": self._ref_add,
            "entity_ref_remove": self._ref_remove,
        }
        self.flows: dict[str, FlowPages] = {}

    def add_flow(self, type_name: str, pages: FlowPages) -> None:
        """Let `pages` draw `pages.routes` for one type (its list and detail screens)."""
        self.flows[type_name] = pages

    @property
    def paths(self) -> frozenset[str]:
        """The list paths these screens serve — the sidebar shows exactly these types."""
        return frozenset(f"/{t.route}" for t in self.registry.types)

    def handle(self, request: Request) -> Outcome:
        typedef = self.by_route.get(request.path.get("type_route", ""))
        handler = self._handlers.get(request.route)
        if typedef is None or handler is None:
            return None
        flow = self.flows.get(typedef.name)
        if flow is not None and request.route in flow.routes:
            return flow.handle(typedef, request)
        return handler(typedef, request)

    # -- reading as the viewer --------------------------------------------------------------------

    def _read(self, viewer: Viewer, action: str, args: Mapping[str, JsonValue]) -> Any:
        return self.service.read(viewer.id, Via.WEB, action, args)

    def read(self, viewer: Viewer, action: str, args: Mapping[str, JsonValue]) -> Any:
        """A read as the viewer (`via=web`) — the flow screens use it too."""
        return self._read(viewer, action, args)

    def type_of(self, object_id: str) -> TypeDef | None:
        try:
            return self.registry.type_of(parse_entity_id(object_id))
        except (InvalidIdError, UnknownTypeError):
            return None

    def _get(self, viewer: Viewer, object_id: str) -> dict[str, Any] | None:
        typedef = self.type_of(object_id)
        if typedef is None:
            return None
        try:
            found = self._read(viewer, f"{typedef.name}.get", {"id": object_id})
        except Rejected as refused:
            if refused.code in (RejectCode.NOT_FOUND, RejectCode.INVALID):
                return None
            raise
        return dict(found)

    def get(self, viewer: Viewer, object_id: str) -> dict[str, Any] | None:
        """The object as the viewer reads it, or None when it is not there."""
        return self._get(viewer, object_id)

    def detail_path(self, object_id: str) -> str | None:
        typedef = self.type_of(object_id)
        return None if typedef is None else f"/{typedef.route}/{object_id}"

    def title(self, viewer: Viewer, object_id: str) -> Shown:
        """An object's title linked to its detail screen; the id on hover (SCREENS §1 객체 링크)."""
        return self.titles(viewer, [object_id])[object_id]

    def titles(self, viewer: Viewer, ids: Iterable[str]) -> dict[str, Shown]:
        """`title` for many objects — one query per type, reading only the title (issue 218). An
        object the viewer cannot get (missing, of a type that is off) is its id, unlinked."""
        wanted = list(dict.fromkeys(ids))
        found = self.service.titles(viewer.id, Via.WEB, wanted)
        shown: dict[str, Shown] = {}
        for object_id in wanted:
            if object_id not in found:
                shown[object_id] = Shown(text=object_id)
                continue
            text = str(found[object_id] or object_id)
            shown[object_id] = Shown(text=text, href=self.detail_path(object_id), title=object_id)
        return shown

    def last_change(self, viewer: Viewer, object_id: str) -> Change | None:
        return self._last_change(viewer, object_id)

    def _last_change(self, viewer: Viewer, object_id: str) -> Change | None:
        return self.last_changes(viewer, [object_id]).get(object_id)

    def last_changes(self, viewer: Viewer, ids: Iterable[str]) -> dict[str, Change]:
        """The last commit that touched each object (none: not in the answer) — for a whole list
        in a few queries, whatever its length (issue 218)."""
        commits: dict[str, Any] = self.service.last_changes(viewer.id, Via.WEB, ids)
        names = self.titles(viewer, (str(c["actor"]) for c in commits.values()))
        return {
            object_id: self._change(commit, names[str(commit["actor"])])
            for object_id, commit in commits.items()
        }

    def _change(self, commit: Mapping[str, Any], shown: Shown) -> Change:
        actor = str(commit["actor"])
        name = shown.text or actor
        is_system = actor.startswith(f"{Prefix.SYSTEM.value}-")
        via = name if is_system else (commit["client"] if commit["via"] == Via.MCP.value else None)
        if commit["via"] == Via.MCP.value and via is None:
            via = ""  # an AI client without a name — the chip says "via AI"
        when = relative_time(str(commit["ts"]), self.service.now())
        return Change(when, name, via, f"/activity/{commit['seq']}")

    # -- SCR-100 list -----------------------------------------------------------------------------

    def _filter_value(self, view: FieldView, raw: str) -> JsonValue:
        if view.kind is FieldKind.BOOL:
            return {"true": True, "false": False}.get(raw)
        if view.kind is FieldKind.ENUM:
            return raw if raw in {o.value for o in view.options} else None
        return raw

    def _filter_options(self, viewer: Viewer, view: FieldView) -> tuple[FilterOption, ...]:
        if view.kind is FieldKind.BOOL:
            return (FilterOption("true", "common.yes"), FilterOption("false", "common.no"))
        if view.kind is FieldKind.REF:
            return tuple(
                FilterOption(c.value, "", text=c.text) for c in self._ref_choices(viewer, view)
            )
        return tuple(FilterOption(o.value, o.label_key) for o in view.options)

    def _list_args(self, typedef: TypeDef, query: ListQuery) -> dict[str, JsonValue]:
        views = {v.name: v for v in self.specs[typedef.name].list.filters}
        filters: dict[str, JsonValue] = {}
        for name, raw in query.filters.items():
            value = self._filter_value(views[name], raw)
            if value is not None:
                filters[name] = value
        args: dict[str, JsonValue] = {"limit": PAGE_SIZE, "filters": filters}
        if query.page > 1:
            args["cursor"] = str((query.page - 1) * PAGE_SIZE)
        if query.include_retracted:
            args["include_retracted"] = True
        if query.search:
            args["query"] = query.search
        if query.sort:
            args |= {"sort": query.sort, "descending": query.descending}
        return args

    def rows(
        self, viewer: Viewer, typedef: TypeDef, items: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """List rows: id · detail link · display cells of the list columns · last change. The
        titles the cells name and the last changes are read once for all the rows (issue 218)."""
        spec = self.specs[typedef.name].list
        refs = self._ref_titles(viewer, typedef, [item["fields"] for item in items])
        changes = self.last_changes(viewer, [str(item["id"]) for item in items])
        now = self.service.now()
        return [
            {
                "id": item["id"],
                "href": f"{spec.path}/{item['id']}",
                "cells": {
                    c.name: field_value(
                        typedef, typedef.field(c.name), item["fields"].get(c.name), refs, now
                    )
                    for c in spec.columns
                },
                "retracted": item["retracted"],
                "change": changes.get(str(item["id"])),
            }
            for item in items
        ]

    def _list(self, typedef: TypeDef, request: Request) -> Outcome:
        spec, viewer = self.specs[typedef.name].list, request.viewer
        query = ListQuery.parse(request.query, [f.name for f in spec.filters])
        if query.sort not in {c.name for c in spec.columns}:
            query = ListQuery(
                query.search, None, False, query.page, query.include_retracted, query.filters
            )
        found = self._read(viewer, f"{typedef.name}.list", self._list_args(typedef, query))
        view = ListView(
            path=spec.path,
            query=query,
            columns=tuple(Column(c.name, c.label_key) for c in spec.columns),
            filters=tuple(
                Filter(f.name, f.label_key, self._filter_options(viewer, f)) for f in spec.filters
            ),
            total=int(found["total"]),
        )
        rows = self.rows(viewer, typedef, found["items"])
        return Render(
            "entity_list.html",
            {
                "typedef": typedef,
                "spec": self.specs[typedef.name],
                "view": view,
                "rows": rows,
                "title_column": typedef.title_field
                if typedef.title_field in {c.name for c in spec.columns}
                else spec.columns[0].name,
                "type_key": type_label(typedef.name),
            },
        )

    # -- references -------------------------------------------------------------------------------

    def _choices_of(self, viewer: Viewer, type_name: str, limit: int) -> list[Choice]:
        typedef = self.registry.get(type_name)
        page = self._read(viewer, f"{type_name}.list", {"limit": limit})
        return [
            Choice(str(i["id"]), text=str(i["fields"].get(typedef.title_field) or i["id"]))
            for i in page["items"]
        ]

    def _ref_choices(
        self, viewer: Viewer, view: FieldView, current: JsonValue = None
    ) -> tuple[Choice, ...]:
        """Objects of the switched-on types a reference may point at (SCR-102 검색 셀렉트)."""
        choices = [c for t in view.ref_types for c in self._choices_of(viewer, t, REF_CHOICES)]
        if isinstance(current, str) and current not in {c.value for c in choices}:
            choices.append(Choice(current, text=self.title(viewer, current).text))
        return tuple(choices)

    def _ref_titles(
        self, viewer: Viewer, typedef: TypeDef, records: list[Mapping[str, Any]]
    ) -> dict[str, tuple[str, str | None]]:
        wanted = [
            value
            for spec in typedef.fields
            if spec.kind is FieldKind.REF
            for record in records
            if isinstance(value := record.get(spec.name), str)
        ]
        return {
            value: (shown.text or value, shown.href)
            for value, shown in self.titles(viewer, wanted).items()
        }

    # -- SCR-101 detail ---------------------------------------------------------------------------

    def _allowed(self, viewer: Viewer, typedef: TypeDef, verb: str, record: Any) -> bool:
        _, role = typedef.actions[verb].resolve(record)
        return role is not Role.ADMIN or viewer.is_admin

    def _owned(self, from_type: str, rel: str) -> bool:
        """A relation that mirrors a field or a text changes through it (FIELD_OWNED)."""
        return self.registry.owned(from_type, rel)

    def _link_rows(
        self, viewer: Viewer, object_id: str, panel: RelationPanel, links: list[Any]
    ) -> tuple[LinkRow, ...]:
        rows: list[LinkRow] = []
        for link in links:
            mine, other = (
                (link["from"], link["to"]) if panel.direction == OUT else (link["to"], link["from"])
            )
            other_type = self.type_of(other)
            if link["rel"] != panel.rel or mine != object_id or other_type is None:
                continue
            if other_type.name not in panel.types:
                continue
            from_type = self.type_of(link["from"])
            owned = from_type is None or self._owned(from_type.name, panel.rel)
            title = self.title(viewer, other)
            rows.append(LinkRow(title, link["from"], panel.rel, link["to"], not owned))
        return tuple(rows)

    def _candidates(
        self, viewer: Viewer, object_id: str, panel: RelationPanel, query: str, taken: set[str]
    ) -> tuple[tuple[str, Shown], ...]:
        """Objects the viewer may link in this panel: allowed types only, not linked yet."""
        types = list(panel.types)
        if panel.direction == IN:
            types = [t for t in types if not self._owned(t, panel.rel)]
        found: list[tuple[str, str]] = []
        if query.strip():
            page: Any = self.service.search(viewer.id, Via.WEB, query, types, limit=CANDIDATES * 2)
            found = [(str(h["id"]), str(h["title"])) for h in page["items"]]
        else:
            for type_name in types:
                found += [
                    (c.value, c.text or c.value)
                    for c in self._choices_of(viewer, type_name, CANDIDATES)
                ]
        picked = [(i, t) for i, t in found if i != object_id and i not in taken]
        return tuple(
            (i, Shown(text=t, href=self.detail_path(i), title=i)) for i, t in picked[:CANDIDATES]
        )

    def _relation_blocks(
        self, viewer: Viewer, typedef: TypeDef, found: Mapping[str, Any], query: Mapping[str, str]
    ) -> tuple[RelationBlock, ...]:
        object_id, live = str(found["id"]), not found["retracted"]
        blocks: list[RelationBlock] = []
        for panel in self.specs[typedef.name].detail.relations:
            rows = self._link_rows(viewer, object_id, panel, found["links"])
            if panel.direction == OUT:
                addable = live and not self._owned(typedef.name, panel.rel)
            else:
                addable = live and any(not self._owned(t, panel.rel) for t in panel.types)
            is_open = addable and query.get("add") == f"{panel.rel}.{panel.direction}"
            text = query.get("q", "") if is_open else ""
            taken = {r.to_id if panel.direction == OUT else r.from_id for r in rows}
            candidates = self._candidates(viewer, object_id, panel, text, taken) if is_open else ()
            blocks.append(RelationBlock(panel, rows, addable, is_open, text, candidates))
        return tuple(blocks)

    def _shared(self, viewer: Viewer, object_id: str) -> dict[RefKey, Mapping[str, Any]]:
        """The references `object_id` carries, each with the objects that carry it — one
        `external_ref.list` read (issue 221)."""
        if REF_LIST not in self.service.catalog:
            return {}
        args: dict[str, JsonValue] = {"object": object_id, "limit": REF_LIST_LIMIT}
        found = self._read(viewer, REF_LIST, args)
        return {ref_key(i["system_id"], i["ext_id"], i["url"]): i for i in found["items"]}

    def _also(self, object_id: str, item: Mapping[str, Any] | None) -> dict[str, Any]:
        """The "also on" part of one ref row: the other objects that carry it."""
        if item is None:
            return {}
        others = [o for o in item["objects"] if o["id"] != object_id]
        count = int(item["object_count"]) - 1
        shown = tuple(
            Shown(text=str(o["title"] or o["id"]), href=self.detail_path(o["id"]), title=o["id"])
            for o in others[:ALSO_SHOWN]
        )
        exact = {"ext_id": item["ext_id"]} if item["ext_id"] else {"url": item["url"]}
        cut = count > len(shown)
        return {
            "others": shown,
            "other_count": count,
            "all_url": f"{LINKS_PATH}?{urlencode(exact)}" if cut else None,
        }

    def _ref_rows(self, viewer: Viewer, refs: list[Any], object_id: str) -> tuple[RefRow, ...]:
        shared = self._shared(viewer, object_id) if refs else {}
        return tuple(
            RefRow(
                ref=int(r["ref"]),
                label=r["label"],
                url=r["url"],
                ext_id=r["ext_id"],
                system=None if r["system_id"] is None else self.title(viewer, r["system_id"]),
                **self._also(object_id, shared.get(ref_key(r["system_id"], r["ext_id"], r["url"]))),
            )
            for r in refs
        )

    def _fields(
        self, viewer: Viewer, typedef: TypeDef, values: Mapping[str, Any]
    ) -> list[tuple[FieldView, Shown]]:
        refs = self._ref_titles(viewer, typedef, [values])
        now = self.service.now()
        shown: list[tuple[FieldView, Shown]] = []
        for view in self.specs[typedef.name].detail.fields:
            if view.when is not None and not view.when.holds(values):
                continue
            if view.name == SENSITIVE:
                continue  # the head's badge says it, with where a page's mark comes from
            spec = typedef.field(view.name)
            shown.append((view, field_value(typedef, spec, values.get(view.name), refs, now)))
        return shown

    def sensitivity(
        self, viewer: Viewer, typedef: TypeDef, found: Mapping[str, Any]
    ) -> Sensitivity | None:
        """None for a type that cannot be marked."""
        if f"{typedef.name}.set_sensitive" not in self.service.catalog:
            return None
        inherited = None
        if typedef.name == PAGE:
            above = ReadTree(self, viewer).marked_above(str(found["id"]))
            inherited = None if above is None else self.title(viewer, above)
        own = bool(found["fields"].get(SENSITIVE))
        return Sensitivity(own, inherited, viewer.is_admin)

    def _systems(self, viewer: Viewer) -> tuple[Choice, ...]:
        if "system" not in self.registry.names():
            return ()
        return tuple(self._choices_of(viewer, "system", REF_CHOICES))

    def detail(
        self, typedef: TypeDef, request: Request, problem: Problem | None = None, status: int = 200
    ) -> Outcome:
        viewer = request.viewer
        found = self._get(viewer, request.path.get("entity_id", ""))
        if found is None or found["type"] != typedef.name:
            return None
        values, spec = found["fields"], self.specs[typedef.name]
        badge = spec.detail.badge_field
        notice = request.query.get("notice")
        context = {
            "typedef": typedef,
            "spec": spec,
            "type_key": type_label(typedef.name),
            "plural_key": type_label(typedef.name, plural=True),
            "found": found,
            "title": values.get(typedef.title_field) or found["id"],
            "badge": None
            if badge is None or values.get(badge) is None
            else field_value(typedef, typedef.field(badge), values[badge], {}, ""),
            "change": self._last_change(viewer, str(found["id"])),
            "fields": self._fields(viewer, typedef, values),
            "relations": self._relation_blocks(viewer, typedef, found, request.query),
            "refs": self._ref_rows(viewer, found["external_refs"], str(found["id"])),
            "systems": self._systems(viewer),
            "sensitivity": self.sensitivity(viewer, typedef, found),
            "can_edit": not found["retracted"] and self._allowed(viewer, typedef, "update", values),
            "can_retract": not found["retracted"]
            and self._allowed(viewer, typedef, "retract", values),
            "can_restore": found["retracted"] and self._allowed(viewer, typedef, "restore", values),
            "notice": notice if notice in NOTICES else None,
            "notice_prefix": "entity.notice.",
            "problem": problem,
            "new_cmd": uuid4().hex,
        }
        return Render("entity_detail.html", context, status)

    def _detail(self, typedef: TypeDef, request: Request) -> Outcome:
        return self.detail(typedef, request)

    # -- SCR-102 new · edit -----------------------------------------------------------------------

    def _defaults(self, typedef: TypeDef) -> dict[str, JsonValue]:
        """A new form starts with the registry defaults; required checkboxes start ticked."""
        values: dict[str, JsonValue] = {}
        for spec in typedef.fields:
            if spec.default is not None:
                values[spec.name] = spec.default
            elif spec.kind is FieldKind.BOOL and spec.required:
                values[spec.name] = True
        return values

    def form(
        self,
        typedef: TypeDef,
        request: Request,
        values: Mapping[str, JsonValue],
        found: Mapping[str, Any] | None = None,
        refused: Rejected | None = None,
        status: int = 200,
    ) -> Render:
        viewer, spec = request.viewer, self.specs[typedef.name]
        refs = {
            v.name: self._ref_choices(viewer, v, values.get(v.name))
            for v in spec.form.fields
            if v.kind is FieldKind.REF
        }
        errors = refused.errors if refused is not None else ()
        conflict = refused is not None and refused.code is RejectCode.CONFLICT
        context = {
            "typedef": typedef,
            "spec": spec,
            "type_key": type_label(typedef.name),
            "found": found,
            "inputs": form_inputs(spec.form.fields, values, errors, refs),
            "refused": refused,
            "conflict": self._last_change(viewer, str(found["id"])) if conflict and found else None,
            "base_ver": request.form.get("base_ver") or (found["ver"] if found else None),
            "cmd": uuid4().hex,
            "action": spec.form.new_path
            if found is None
            else spec.form.edit_path.format(id=found["id"]),
            "cancel": spec.list.path if found is None else f"{spec.list.path}/{found['id']}",
            "sensitive_move": None,  # Pages: `into` · `out_of` while a move waits for "Move anyway"
        }
        return Render("entity_form.html", context, status)

    def _apply(self, request: Request, action: str, **command: Any) -> Any:
        return self.service.apply(
            Command(
                cmd=form_cmd(request.form),
                action=action,
                actor=request.viewer.id,
                via=Via.WEB,
                **command,
            )
        )

    def _action(self, request: Request, typedef: TypeDef) -> str:
        if request.action is None:
            raise RuntimeError(f"route {request.route} declares no catalog action")
        return request.action.format(type=typedef.name)

    def _new(self, typedef: TypeDef, request: Request) -> Outcome:
        if request.method != "POST":
            return self.form(typedef, request, self._defaults(typedef))
        args = parse_submission(typedef, request.form, self.specs[typedef.name].form.fields)
        try:
            applied = self._apply(request, self._action(request, typedef), args=args)
        except Rejected as refused:
            kept = submitted_text(typedef, request.form)
            return self.form(typedef, request, kept, refused=refused, status=status_of(refused))
        return Redirect(f"/{typedef.route}/{applied.target}?notice=created")

    def _edit(self, typedef: TypeDef, request: Request) -> Outcome:
        found = self._get(request.viewer, request.path.get("entity_id", ""))
        if found is None or found["type"] != typedef.name:
            return None
        detail = f"/{typedef.route}/{found['id']}"
        if found["retracted"]:
            return Redirect(detail)
        if request.method != "POST":
            return self.form(typedef, request, found["fields"], found)
        args = parse_submission(typedef, request.form, self.specs[typedef.name].form.fields)
        base = request.form.get("base_ver", "")
        try:
            self._apply(
                request,
                self._action(request, typedef),
                target=str(found["id"]),
                base_ver=int(base) if base.isdigit() else None,
                args=args,
            )
        except Rejected as refused:
            kept = submitted_text(typedef, request.form)
            return self.form(typedef, request, kept, found, refused, status_of(refused))
        return Redirect(f"{detail}?notice=saved")

    # -- retract · restore · relations · external refs (POST from SCR-101) ------------------------

    def _write_from_detail(
        self, typedef: TypeDef, request: Request, notice: str, problem_form: str, **command: Any
    ) -> Outcome:
        object_id = request.path.get("entity_id", "")
        found = self._get(request.viewer, object_id)
        if found is None or found["type"] != typedef.name:
            return None
        try:
            self._apply(request, self._action(request, typedef), **command)
        except Rejected as refused:
            problem = Problem(problem_form, refused, dict(request.form))
            flow = self.flows.get(typedef.name)
            redraw = self.detail if flow is None else flow.detail
            return redraw(typedef, request, problem, status_of(refused))
        return Redirect(f"/{typedef.route}/{object_id}?{urlencode({'notice': notice})}")

    def _retract(self, typedef: TypeDef, request: Request) -> Outcome:
        object_id = request.path.get("entity_id", "")
        reason = request.form.get("reason", "")
        return self._write_from_detail(
            typedef, request, "retracted", "retract", target=object_id, args={"reason": reason}
        )

    def mark(self, typedef: TypeDef, request: Request) -> Outcome:
        """Mark or unmark the object sensitive (`<type>.set_sensitive` — the service lets only an
        admin do it)."""
        wanted = request.form.get("sensitive") == "true"
        return self._write_from_detail(
            typedef,
            request,
            "marked" if wanted else "unmarked",
            "sensitive",
            target=request.path.get("entity_id", ""),
            args={"sensitive": wanted},
        )

    def _restore(self, typedef: TypeDef, request: Request) -> Outcome:
        object_id = request.path.get("entity_id", "")
        return self._write_from_detail(typedef, request, "restored", "page", target=object_id)

    def _link(self, typedef: TypeDef, request: Request) -> Outcome:
        object_id, form = request.path.get("entity_id", ""), request.form
        other, direction = form.get("other", ""), form.get("dir", OUT)
        ends = (object_id, other) if direction != IN else (other, object_id)
        args: dict[str, JsonValue] = {"from": ends[0], "rel": form.get("rel", ""), "to": ends[1]}
        added = request.route == "entity_link_add"
        notice = "linked" if added else "unlinked"
        return self._write_from_detail(typedef, request, notice, "link", args=args)

    def _ref_add(self, typedef: TypeDef, request: Request) -> Outcome:
        form = request.form
        args: dict[str, JsonValue] = {
            "object": request.path.get("entity_id", ""),
            **{k: form.get(k) or None for k in ("ext_id", "url", "label")},
        }
        if form.get("system"):
            args["system"] = form["system"]
        return self._write_from_detail(typedef, request, "ref_added", "ref", args=args)

    def _ref_remove(self, typedef: TypeDef, request: Request) -> Outcome:
        raw = request.form.get("ref", "")
        args: dict[str, JsonValue] = {
            "object": request.path.get("entity_id", ""),
            "ref": int(raw) if raw.isdigit() else raw,
        }
        return self._write_from_detail(typedef, request, "ref_removed", "page", args=args)
