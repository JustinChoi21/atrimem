"""Activity (SCR-050) · commit detail (SCR-051) · Review's "Changes by AI and systems" (SCR-005).

All three draw the change log (`activity.list` · `activity.get` — REQ-070) as the signed-in member
with `via=web`. A row is a commit: when · who · path chip · summary sentence · target · [Undo].
The summary is the commit's stored message key with its arguments (ARCHITECTURE §4.2); a key the
catalog lacks falls back to the generic one for its verb (`activity.organization.created` →
`activity.created`). Undo runs `commit.undo` (ARCHITECTURE §5.3); the service says per commit
whether it would run, so a blocked button is greyed out with the reason (REQ-071).

Review lists commits made through MCP — members' AI clients and Systems with service tokens —
after the viewer's own mark, kept in `user_prefs` (REQ-074): marking them seen is not a commit.
With `[review] skip_page_kinds` set, a commit made only of updates to pages of those kinds (agents'
status and log pages, say) is left out of the list and the badge alike, in the query (issue 155);
Activity still shows it.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from atrium.app.connections import parse_key
from atrium.app.web.entity_display import Phrase, Shown, parse_utc, relative_time, utc_minute
from atrium.app.web.entity_pages import (
    EntityPages,
    Outcome,
    Redirect,
    Render,
    Request,
    form_cmd,
    status_of,
)
from atrium.app.web.listing import Column, Filter, FilterOption, ListQuery, ListView
from atrium.app.web.viewer import Viewer
from atrium.core.contracts.ids import Prefix
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.registry.keys import type_label, value_label
from atrium.core.registry.screens import PAGE_SIZE
from atrium.core.service import RejectCode, Rejected, Service

UNDO_ACTION = "commit.undo"
SEEN_PREF = "review.seen_seq"  # the newest commit the member marked as seen in Review
REVIEW_LIMIT = 50
REVIEW_COUNT = "review_count"  # a screen context's Review count, which the sidebar badge reuses
REVIEW_VIA = Via.MCP  # AI clients and Systems both arrive through MCP
SUMMARY_PREFIX = "activity."
GENERIC_VERBS = ("created", "updated", "retracted", "restored", "purged")
NOTICES = ("undone", "seen")
# Path filter (SCREENS SCR-050): value → (via, actor kind). AI and Service are both MCP — a member's
# AI client acts as the member (P-n), a service token as its System (S-n).
PATHS: dict[str, tuple[Via, str | None]] = {
    "web": (Via.WEB, None),
    "ai": (Via.MCP, "person"),
    "service": (Via.MCP, "system"),
    "cli": (Via.CLI, None),
    "system": (Via.SYSTEM, None),
}
PERIODS: dict[str, timedelta] = {
    "day": timedelta(days=1),
    "week": timedelta(days=7),
    "month": timedelta(days=30),
}
# Summary keys the change log stores today (ARCHITECTURE §4.2) beyond `activity.<verb>`; issues that
# add named events add their keys to the catalog — `activity.fallback` covers one that is missing.
SUMMARY_KEYS = (
    "activity.link.added",
    "activity.link.removed",
    "activity.external_ref.added",
    "activity.external_ref.removed",
    "activity.commit.undone",
    "activity.task.status_changed",
    "activity.task.assigned",
    "activity.task.unassigned",
    "activity.task.note_added",
    "activity.task.note_retracted",
    "activity.task.bulk_status",
    "activity.task.bulk_assigned",
    "activity.task.bulk_unassigned",
    "activity.task.marked_sensitive",
    "activity.task.unmarked_sensitive",
    "activity.page.revised",
    "activity.page.renamed",
    "activity.page.described",
    "activity.page.moved",
    "activity.page.marked_sensitive",
    "activity.page.unmarked_sensitive",
    "activity.page.mentions_filled",
    "activity.page.imported",
    "activity.connection.sensitive_read_off",
    "activity.connection.sensitive_read_hour",
    "activity.connection.sensitive_read_on",
    "activity.fallback",
    *(f"activity.{verb}" for verb in GENERIC_VERBS),
)
FILTERS = ("actor", "path", "type", "period")
WHO_CHOICES = 100  # members and Systems offered in the "Who" filter
COLUMNS = ("when", "who", "path", "summary", "target", "undo")
EVENTS_SHOWN = 200  # events drawn on one commit's page — an import commit can hold a thousand (#82)
PURGED = {"purged": True}  # what atrium/core/store/purge.py leaves of an event's values (ADR-004)
CONNECTIONS_PATH = "/settings/connections"  # a connection's commits link to its screen (issue 124)
SWITCH_FIELD = "sensitive_read"  # `connection.sensitive_read_changed` — the switch value
UNTIL_FIELD = "until"  # … and the end of an hour that is on


@dataclass(frozen=True, slots=True)
class PathChip:
    kind: str  # web · ai · service · cli · system
    client: str | None = None  # the AI client or System name — data, not translated


@dataclass(frozen=True, slots=True)
class UndoState:
    allowed: bool
    reason: Phrase | None = None  # why it is greyed out; None with `allowed` or when hidden
    shown: bool = True  # False for commits that never have an Undo (human-grade, undos)


@dataclass(frozen=True, slots=True)
class CommitRow:
    seq: int
    href: str
    when: Shown
    who: Shown
    path: PathChip
    summary: Phrase
    target: Shown | None
    undo: UndoState
    undo_of: int | None
    undone_by: int | None


@dataclass(frozen=True, slots=True)
class ValueChange:
    field: Shown
    before: Shown
    after: Shown


@dataclass(frozen=True, slots=True)
class EventRow:
    n: int
    kind: str
    target: Shown
    ver: int
    changes: tuple[ValueChange, ...]
    removed: bool  # the object was permanently deleted — values are masked


def _local(target: str | None, fallback: str) -> str:
    """A same-site path (no query) to go back to, or `fallback`."""
    if not target:
        return fallback
    parts = urlsplit(target)
    if not target.startswith("/") or target.startswith("//") or parts.netloc:
        return fallback
    return parts.path


def _shown_value(value: JsonValue) -> Shown:
    if value is None or value == "":
        return Shown(text="—")
    if isinstance(value, bool):
        return Shown(key="common.yes" if value else "common.no")
    if isinstance(value, str):
        return Shown(text=value, multiline="\n" in value)
    return Shown(text=json.dumps(value, ensure_ascii=False))


def _event_value(target: str, name: str, value: JsonValue) -> Shown:
    """A value as the commit page shows it — a connection's switch in words (issue 124)."""
    if parse_key(target) is not None and isinstance(value, str):
        if name == SWITCH_FIELD:
            return Shown(key=f"connections.state.{value}")
        if name == UNTIL_FIELD:
            return Shown(text=utc_minute(value) or value)
    return _shown_value(value)


def review_badge(activity: "ActivityPages", viewer: Viewer, drawn: Mapping[str, Any]) -> int:
    """The sidebar's Review badge — the count the screen already drew when it put one in its
    context (`REVIEW_COUNT`: Today, Review), so one request counts at most once (issue 195)."""
    count = drawn.get(REVIEW_COUNT)
    if isinstance(count, int) and not isinstance(count, bool):
        return count
    return activity.review_count(viewer)


def _refusal(refused: Rejected) -> Phrase:
    return Phrase((refused.message_key,), dict(refused.params))


class ActivityPages:
    def __init__(
        self, service: Service, entities: EntityPages, skip_page_kinds: Sequence[str] = ()
    ) -> None:
        self.service = service
        self.entities = entities
        self.skip_page_kinds = tuple(skip_page_kinds)  # `[review]` (issue 155) — Review only
        self.registry = service.active
        self._handlers = {
            "activity": self._activity,
            "activity_commit": self._commit,
            "activity_undo": self._undo,
            "review": lambda request: self.review(request),
            "review_seen": self._seen,
        }

    def handle(self, request: Request) -> Outcome:
        handler = self._handlers.get(request.route)
        return None if handler is None else handler(request)

    # -- reading ----------------------------------------------------------------------------------

    def _read(self, viewer: Viewer, action: str, args: Mapping[str, JsonValue]) -> Any:
        return self.service.read(viewer.id, Via.WEB, action, args)

    def _name(self, viewer: Viewer, object_id: str, cache: dict[str, Shown]) -> Shown:
        if object_id not in cache:
            connection = parse_key(object_id) is not None
            cache[object_id] = (
                Shown(text=object_id, href=CONNECTIONS_PATH)
                if connection
                else self.entities.title(viewer, object_id)
            )
        return cache[object_id]

    def _chip(self, commit: Mapping[str, Any], who: Shown) -> PathChip:
        via, actor = str(commit["via"]), str(commit["actor"])
        if via != Via.MCP.value:
            return PathChip(via)
        if actor.startswith(f"{Prefix.SYSTEM.value}-"):
            return PathChip("service", who.text or actor)
        return PathChip("ai", commit["client"])

    def _summary(
        self, viewer: Viewer, commit: Mapping[str, Any], who: Shown, cache: dict[str, Shown]
    ) -> Phrase:
        stored = commit["summary"]
        key, args = str(stored.get("key", "")), dict(stored.get("args") or {})
        keys: list[str] = [key]
        keyed: dict[str, tuple[str, ...]] = {}
        middle = key.removeprefix(SUMMARY_PREFIX)
        type_name, _, verb = middle.rpartition(".")
        if type_name in self.registry.names() and verb in GENERIC_VERBS:
            keys.append(f"{SUMMARY_PREFIX}{verb}")
            keyed["type"] = (type_label(type_name),)
            fields = args.get("fields") or []
            keyed["fields"] = tuple(f"types.{type_name}.fields.{f}" for f in fields)
        if isinstance(args.get("rel"), str):
            keyed["rel"] = (f"relations.{args['rel']}",)
        enum = args.get("enum")  # an enum field's values, shown with their labels (task status)
        if isinstance(enum, str) and type_name in self.registry.names():
            for name in ("before", "after"):
                if isinstance(args.get(name), str):
                    keyed[name] = (value_label(type_name, enum, str(args[name])),)
        target = args.get("target")
        params: dict[str, object] = {**args, "actor": who.text or commit["actor"]}
        if isinstance(args.get(UNTIL_FIELD), str):
            params[UNTIL_FIELD] = utc_minute(str(args[UNTIL_FIELD]))
        if isinstance(target, str):
            params["object"] = args.get("title") or self._name(viewer, target, cache).text
        if isinstance(args.get("to"), str):
            params["to"] = self._name(viewer, str(args["to"]), cache).text
        keys.append(f"{SUMMARY_PREFIX}fallback")
        return Phrase(tuple(keys), params, keyed)

    def _undo_state(self, commit: Mapping[str, Any], blocked: Rejected | None) -> UndoState:
        if blocked is None:
            return UndoState(True)
        if blocked.code in (RejectCode.NOT_UNDOABLE, RejectCode.NOT_FOUND):
            return UndoState(False, shown=False)
        return UndoState(False, _refusal(blocked))

    def rows(self, viewer: Viewer, commits: Sequence[Mapping[str, Any]]) -> list[CommitRow]:
        """Activity rows for commits as `activity.list` returns them (Review uses them too)."""
        cache: dict[str, Shown] = {}
        blockers = self.service.undo_blockers(viewer.id, [int(c["seq"]) for c in commits])
        now = self.service.now()
        rows: list[CommitRow] = []
        for commit in commits:
            seq = int(commit["seq"])
            who = self._name(viewer, str(commit["actor"]), cache)
            events = commit["events"]
            target = self._name(viewer, str(events[0]["target"]), cache) if events else None
            rows.append(
                CommitRow(
                    seq=seq,
                    href=f"/activity/{seq}",
                    when=relative_time(str(commit["ts"]), now),
                    who=who,
                    path=self._chip(commit, who),
                    summary=self._summary(viewer, commit, who, cache),
                    target=target,
                    undo=self._undo_state(commit, blockers.get(seq)),
                    undo_of=commit["undo_of"],
                    undone_by=commit["undone_by"],
                )
            )
        return rows

    # -- SCR-050 Activity -------------------------------------------------------------------------

    def _options(
        self, viewer: Viewer, type_name: str, filters: Mapping[str, JsonValue]
    ) -> list[FilterOption]:
        title = self.registry.get(type_name).title_field
        args: dict[str, JsonValue] = {"limit": WHO_CHOICES, "filters": dict(filters)}
        found = self._read(viewer, f"{type_name}.list", args)["items"]
        return [
            FilterOption(str(i["id"]), "", text=str(i["fields"].get(title) or i["id"]))
            for i in found
        ]

    def _who_options(self, viewer: Viewer) -> tuple[FilterOption, ...]:
        """Team members, then Systems when that type is on — both act as `actor`."""
        options = self._options(viewer, "person", {"kind": "member"})
        if "system" in self.registry.names():
            options += self._options(viewer, "system", {})
        return tuple(options)

    def _filters(self, viewer: Viewer) -> tuple[Filter, ...]:
        return (
            Filter("actor", "activity.filter.actor", self._who_options(viewer)),
            Filter(
                "path",
                "activity.filter.path",
                tuple(FilterOption(p, f"activity.path.{p}") for p in PATHS),
            ),
            Filter(
                "type",
                "activity.filter.type",
                tuple(FilterOption(t.name, type_label(t.name)) for t in self.registry.types),
            ),
            Filter(
                "period",
                "activity.filter.period",
                tuple(FilterOption(p, f"activity.period.{p}") for p in PERIODS),
            ),
        )

    def _since(self, period: str) -> str | None:
        now = parse_utc(self.service.now())
        if now is None or period not in PERIODS:
            return None
        start = now - PERIODS[period]
        return start.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"

    def _list_args(self, query: ListQuery, filters: Sequence[Filter]) -> dict[str, JsonValue]:
        offered = {f.name: {o.value for o in f.options} for f in filters}
        chosen = {k: v for k, v in query.filters.items() if v in offered.get(k, set())}
        args: dict[str, JsonValue] = {"limit": PAGE_SIZE}
        if query.page > 1:
            args["cursor"] = str((query.page - 1) * PAGE_SIZE)
        if query.search:
            args["query"] = query.search
        if "actor" in chosen:
            args["actor"] = chosen["actor"]
        if "path" in chosen:
            via, kind = PATHS[chosen["path"]]
            args["via"] = via.value
            if kind is not None:
                args["actor_kind"] = kind
        if "type" in chosen:
            args["type"] = chosen["type"]
        if "period" in chosen:
            args["since"] = self._since(chosen["period"])
        return args

    def _activity(self, request: Request) -> Outcome:
        viewer = request.viewer
        filters = self._filters(viewer)
        query = ListQuery.parse(request.query, FILTERS)
        query = ListQuery(query.search, None, False, query.page, False, query.filters)
        found = self._read(viewer, "activity.list", self._list_args(query, filters))
        view = ListView(
            path="/activity",
            query=query,
            columns=tuple(Column(c, f"activity.col.{c}", sortable=False) for c in COLUMNS),
            filters=filters,
            total=int(found["total"]),
        )
        notice = request.query.get("notice")
        context = {
            "view": view,
            "rows": self.rows(viewer, found["items"]),
            "notice": notice if notice in NOTICES else None,
            "back": "/activity",
            "undo_cmd": uuid4().hex,
        }
        return Render("activity.html", context)

    # -- SCR-051 commit detail · Undo -------------------------------------------------------------

    def _field_label(self, target: str, name: str) -> Shown:
        if parse_key(target) is not None and name in (SWITCH_FIELD, UNTIL_FIELD):
            return Shown(key=f"connections.event.{name}")
        typedef = self.entities.type_of(target)
        if typedef is not None and name in {f.name for f in typedef.fields}:
            return Shown(key=f"types.{typedef.name}.fields.{name}")
        return Shown(text=name)

    def _events(
        self, viewer: Viewer, events: Sequence[Mapping[str, Any]], cache: dict[str, Shown]
    ) -> tuple[EventRow, ...]:
        rows: list[EventRow] = []
        for event in events:
            target = str(event["target"])
            before, after = event["before"] or {}, event["after"] or {}
            removed = PURGED in (before, after)
            names = [] if removed else sorted({*before, *after})
            changes = tuple(
                ValueChange(
                    self._field_label(target, name),
                    _event_value(target, name, before.get(name)),
                    _event_value(target, name, after.get(name)),
                )
                for name in names
            )
            shown = self._name(viewer, target, cache)
            rows.append(
                EventRow(
                    int(event["n"]), str(event["type"]), shown, int(event["ver"]), changes, removed
                )
            )
        return tuple(rows)

    def commit_page(
        self, request: Request, seq: int, refused: Rejected | None = None, status: int = 200
    ) -> Outcome:
        viewer = request.viewer
        try:
            found = self._read(viewer, "activity.get", {"seq": seq})
        except Rejected as missing:
            if missing.code is RejectCode.NOT_FOUND:
                return None
            raise
        row = self.rows(viewer, [found])[0]
        notice = request.query.get("notice")
        context = {
            "row": row,
            "commit": found,
            "events": self._events(viewer, found["events"][:EVENTS_SHOWN], {}),
            "events_total": len(found["events"]),
            "refused": None if refused is None else _refusal(refused),
            "notice": notice if notice in NOTICES else None,
            "back": row.href,
            "undo_cmd": uuid4().hex,
        }
        return Render("activity_commit.html", context, status)

    def _commit(self, request: Request) -> Outcome:
        return self.commit_page(request, int(request.path.get("seq", "0")))

    def _undo(self, request: Request) -> Outcome:
        seq = int(request.path.get("seq", "0"))
        back = _local(request.form.get("next"), f"/activity/{seq}")
        command = Command(
            cmd=form_cmd(request.form),
            action=request.action or UNDO_ACTION,
            actor=request.viewer.id,
            via=Via.WEB,
            args={"seq": seq},
        )
        try:
            self.service.apply(command)
        except Rejected as refused:
            return self.commit_page(request, seq, refused, status_of(refused))
        return Redirect(f"{back}?notice=undone")

    # -- SCR-005 Review ---------------------------------------------------------------------------

    def _seen_seq(self, viewer: Viewer) -> int:
        raw = self.service.user_pref(viewer.id, SEEN_PREF)
        return int(raw) if raw is not None and raw.isdigit() else 0

    def _review_args(self, viewer: Viewer, limit: int) -> dict[str, JsonValue]:
        """The list and the badge read with the same arguments, so they agree (issue 155)."""
        args: dict[str, JsonValue] = {
            "via": REVIEW_VIA.value,
            "after": self._seen_seq(viewer),
            "limit": limit,
        }
        if self.skip_page_kinds:
            args["skip_page_kinds"] = list(self.skip_page_kinds)
        return args

    def review_count(self, viewer: Viewer) -> int:
        """How many changes wait in the viewer's Review — the sidebar badge."""
        return int(self._read(viewer, "activity.list", self._review_args(viewer, 1))["total"])

    def review(self, request: Request, back: str = "/review") -> Outcome:
        """SCR-005 — drawn at `/review`, and at Home (`/`) until the skins arrive (SCR-001)."""
        viewer = request.viewer
        found = self._read(viewer, "activity.list", self._review_args(viewer, REVIEW_LIMIT))
        items = found["items"]
        notice = request.query.get("notice")
        context = {
            "rows": self.rows(viewer, items),
            "total": int(found["total"]),
            REVIEW_COUNT: int(found["total"]),
            "upto": int(items[0]["seq"]) if items else 0,
            "notice": notice if notice in NOTICES else None,
            "back": back,
            "undo_cmd": uuid4().hex,
        }
        return Render("review.html", context)

    def _seen(self, request: Request) -> Outcome:
        """Mark everything up to `upto` as seen — `user_prefs` only, never a commit (REQ-074)."""
        raw = request.form.get("upto", "")
        back = _local(request.form.get("next"), "/review")
        if raw.isdigit():
            upto = max(int(raw), self._seen_seq(request.viewer))
            self.service.set_user_pref(request.viewer.id, SEEN_PREF, str(upto))
        return Redirect(f"{back}?notice=seen")
