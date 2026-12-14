"""Links at `/links` (SCR-078 · issue 221) — every external reference, grouped by host.

One `external_ref.list` read as the signed-in member (`via=web`), so permissions and the sensitive
marks apply as on every other screen; the server never opens a link. Query: `host` · `label` (a part
of a label) · `prefix` (how the id in that system starts — `gdrive:`) combine; `ext_id` · `url`
(exactly — the "see all" link of a detail screen's "also on" line) narrow to one reference; `page`
pages by `PAGE_SIZE`. Each row: the label linked to the reference (new tab), its id there, and the
objects that carry it — linked, with their type, a "Sensitive" badge where marked and "and N more"
past the answer's cap.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from atrium.app.web.entity_display import Shown
from atrium.app.web.entity_pages import EntityPages, Render, Request
from atrium.app.web.routes import LINKS_PATH
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.registry.keys import type_label
from atrium.core.registry.screens import PAGE_SIZE
from atrium.core.service import Service

ACTION = "external_ref.list"
# Query name → the read's argument. The first three are the filter form; the rest come from links.
FILTERS = {"host": "host", "label": "label", "prefix": "ext_id_prefix"}
EXACT = {"ext_id": "ext_id", "url": "url"}
PAGE_FIELD = "page"


@dataclass(frozen=True, slots=True)
class Holder:
    shown: Shown
    type_key: str
    sensitive: bool


@dataclass(frozen=True, slots=True)
class LinkRow:
    name: str  # the label, else the link, else the id there
    url: str | None
    ext_id: str | None
    holders: tuple[Holder, ...]
    more: int  # objects past the answer's cap


@dataclass(frozen=True, slots=True)
class HostGroup:
    host: str  # "" for references without a link
    rows: tuple[LinkRow, ...]


@dataclass(frozen=True, slots=True)
class Chip:
    label_key: str
    value: str
    remove_url: str


def links_url(query: Mapping[str, str]) -> str:
    kept = {name: value for name, value in query.items() if value}
    return f"{LINKS_PATH}?{urlencode(kept)}" if kept else LINKS_PATH


class LinkPages:
    def __init__(self, service: Service, entities: EntityPages) -> None:
        self.service = service
        self.entities = entities

    def _holder(self, found: Mapping[str, Any]) -> Holder:
        object_id = str(found["id"])
        shown = Shown(
            text=str(found["title"] or object_id),
            href=self.entities.detail_path(object_id),
            title=object_id,
        )
        return Holder(shown, type_label(str(found["type"])), bool(found["sensitive"]))

    def _row(self, item: Mapping[str, Any]) -> LinkRow:
        holders = tuple(self._holder(o) for o in item["objects"])
        name = item["label"] or item["url"] or item["ext_id"] or ""
        more = int(item["object_count"]) - len(holders)
        return LinkRow(str(name), item["url"], item["ext_id"], holders, more)

    def _groups(self, items: list[Mapping[str, Any]]) -> list[HostGroup]:
        """The answer's items (already in host order) as one group per host."""
        found: dict[str, list[LinkRow]] = {}
        for item in items:
            found.setdefault(str(item["host"]), []).append(self._row(item))
        return [HostGroup(host, tuple(rows)) for host, rows in found.items()]

    def _chips(self, query: Mapping[str, str]) -> list[Chip]:
        chips = []
        for name in (*FILTERS, *EXACT):
            if query.get(name):
                rest = {k: v for k, v in query.items() if k != name}
                chips.append(Chip(f"links.filter.{name}", query[name], links_url(rest)))
        return chips

    def page(self, request: Request) -> Render:
        names = (*FILTERS, *EXACT)
        query = {name: request.query.get(name, "").strip() for name in names}
        query = {name: value for name, value in query.items() if value}
        raw_page = request.query.get(PAGE_FIELD, "1")
        number = int(raw_page) if raw_page.isdigit() and int(raw_page) > 0 else 1
        args: dict[str, JsonValue] = {
            (FILTERS | EXACT)[name]: value for name, value in query.items()
        }
        args |= {"limit": PAGE_SIZE, "cursor": str((number - 1) * PAGE_SIZE)}
        found: Any = self.service.read(request.viewer.id, Via.WEB, ACTION, args)
        if not isinstance(found, dict):
            raise TypeError(f"{ACTION} answers an object")
        total = int(found["total"])
        pages = max(1, -(-total // PAGE_SIZE))
        context = {
            "groups": self._groups(list(found["items"])),
            "hosts": list(found["hosts"]),
            "query": query,
            "chips": self._chips(query),
            "total": total,
            "page": number,
            "pages": pages,
            "previous_url": links_url({**query, PAGE_FIELD: str(number - 1)})
            if number > 1
            else None,
            "next_url": links_url({**query, PAGE_FIELD: str(number + 1)})
            if number < pages
            else None,
            "clear_url": LINKS_PATH,
            "filtered": bool(query),
            "links_path": LINKS_PATH,
        }
        return Render("links.html", context)
