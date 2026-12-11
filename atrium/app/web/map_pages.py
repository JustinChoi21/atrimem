"""The memory map at `/map` (SCR-003 · issue 163) and its data at `/map/data`.

Both read `graph.overview` (issue 159) once, as the signed-in member (`via=web`), so the viewer's
permissions and the sensitive marks apply as on every other screen.

- `/map` is complete without JS and bounded as a whole, whatever the store: a summary line, area
  buttons (`?area=<key>` links — an unknown key shows the empty state) for the `TOP_AREAS` largest
  areas, and each of those areas' newest `ITEMS_PER_AREA` items as links, with a "See all" link — to
  the type's list for Tasks and People, to `?area=<key>` for a page's area. The other areas sit in
  one closed `<details>` as links with counts, at most `MORE_AREAS` of them and an "and N more"
  line. One area (`?area=`) lists its newest `AREA_VIEW_CAP` items and says when it cut. A sensitive
  item is listed as "Sensitive item", never by title.
- `/map/data` is the overview answer unchanged, with `layout` beside it (`map_layout.layout` — the
  coordinates `map.js` draws), so the canvas and its side panel need no other request.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from atrium.app.web.entity_display import Shown, parse_utc, relative_time
from atrium.app.web.entity_pages import EntityPages, Render, Request
from atrium.app.web.map_layout import FRESH, layout
from atrium.app.web.viewer import Viewer
from atrium.core.contracts.ids import Prefix
from atrium.core.contracts.records import Via
from atrium.core.domain.graph import PEOPLE, TASKS
from atrium.core.service import Service

# Caps that keep `/map` light and short to tab through at 3,000 nodes in 1,000 areas (tested: the
# page stays under 300 KB on that store).
TOP_AREAS = 12  # areas with a button and a list section on the all-areas view
ITEMS_PER_AREA = 10  # newest items listed per area on the all-areas view
MORE_AREAS = 100  # areas linked in the closed "More areas" list; past it, "and N more"
AREA_VIEW_CAP = 200  # newest items listed when one area is chosen
SPARSE = 20  # fewer real nodes than this: the map says how to light it up
RECENT = FRESH  # the same 24 hours the canvas marks as fresh
AREA_FIELD = "area"
MAP_PATH = "/map"
LIST_AREAS = {TASKS: "task", PEOPLE: "person"}  # areas that are a type's whole list
SENSITIVE_KEY = "map.sensitive_item"
MAP_KINDS = (Prefix.PAGE, Prefix.TASK, Prefix.PERSON)  # the types `graph.overview` reads


@dataclass(frozen=True, slots=True)
class AreaChip:
    key: str
    label: Shown
    count: int
    href: str
    active: bool


@dataclass(frozen=True, slots=True)
class Item:
    node_id: str
    title: Shown
    type_name: str
    when: Shown


@dataclass(frozen=True, slots=True)
class AreaBlock:
    chip: AreaChip
    items: list[Item]
    more: str | None  # the "See all" link when the area holds more than is listed
    cut: int  # items of the area in the answer that this view leaves out


class MapPages:
    def __init__(self, service: Service, entities: EntityPages) -> None:
        self.service = service
        self.entities = entities

    def overview(self, viewer: Viewer) -> dict[str, Any]:
        found = self.service.read(viewer.id, Via.WEB, "graph.overview", {})
        if not isinstance(found, dict):
            raise TypeError("graph.overview answers an object")
        return found

    def data(self, viewer: Viewer) -> dict[str, Any]:
        """`/map/data` — the overview, and the layout beside it."""
        found = self.overview(viewer)
        now = parse_utc(self.service.now()) or datetime.now(UTC)
        return {**found, "layout": layout(found, now)}

    # -- the screen -------------------------------------------------------------------------------

    def _type_routes(self) -> dict[str, str]:
        return {t.name: f"/{t.route}" for t in self.service.active.types}

    def _label(self, area: Mapping[str, Any]) -> Shown:
        key, title = str(area["key"]), str(area["title"])
        if key in LIST_AREAS:
            return Shown(key=f"nav.{key.lower()}")
        return Shown(text=title) if title else Shown(key="map.sensitive_area")

    def _item(self, node: Mapping[str, Any], now: str) -> Item:
        node_id, title = str(node["id"]), str(node["title"])
        shown = Shown(
            text=title or None,
            key=None if title else SENSITIVE_KEY,
            href=self.entities.detail_path(node_id),
            title=node_id,
        )
        return Item(node_id, shown, str(node["type"]), relative_time(str(node["updated_at"]), now))

    def _more(self, key: str, count: int, listed: int, single: bool) -> str | None:
        list_type = LIST_AREAS.get(key)
        routes = self._type_routes()
        if list_type is not None and list_type in routes and (count > listed or single):
            return routes[list_type]
        if count > listed and not single:
            return f"{MAP_PATH}?{urlencode({AREA_FIELD: key})}"
        return None

    def _chip(self, area: Mapping[str, Any], chosen: str | None) -> AreaChip:
        key = str(area["key"])
        return AreaChip(
            key=key,
            label=self._label(area),
            count=int(area["count"]),
            href=f"{MAP_PATH}?{urlencode({AREA_FIELD: key})}",
            active=key == chosen,
        )

    def chips(self, found: Mapping[str, Any], chosen: str | None) -> list[AreaChip]:
        """The `TOP_AREAS` largest areas — and the chosen one when it is not among them."""
        areas = list(found["areas"])
        shown = areas[:TOP_AREAS]
        shown += [a for a in areas[TOP_AREAS:] if str(a["key"]) == chosen]
        return [self._chip(area, chosen) for area in shown]

    def more_areas(
        self, found: Mapping[str, Any], chosen: str | None
    ) -> tuple[list[AreaChip], int]:
        """The areas past the buttons for the closed list (at most `MORE_AREAS`), and the rest."""
        rest = [a for a in list(found["areas"])[TOP_AREAS:] if str(a["key"]) != chosen]
        return [self._chip(a, chosen) for a in rest[:MORE_AREAS]], max(0, len(rest) - MORE_AREAS)

    def _blocks(self, found: Mapping[str, Any], chosen: str | None, now: str) -> list[AreaBlock]:
        by_area: dict[str, list[Mapping[str, Any]]] = {}
        for node in found["nodes"]:
            by_area.setdefault(str(node["area"]), []).append(node)
        cap = ITEMS_PER_AREA if chosen is None else AREA_VIEW_CAP
        counts = {str(a["key"]): int(a["count"]) for a in found["areas"]}
        blocks = []
        for chip in self.chips(found, chosen):
            if chosen is not None and chip.key != chosen:
                continue
            nodes = by_area.get(chip.key, [])
            items = [self._item(n, now) for n in nodes[:cap]]
            more = self._more(chip.key, counts[chip.key], len(items), chosen is not None)
            blocks.append(AreaBlock(chip, items, more, max(0, len(nodes) - cap)))
        return blocks

    def _recent(self, found: Mapping[str, Any], now: str) -> int:
        moment = parse_utc(now)
        if moment is None:
            return 0
        since = moment - RECENT
        stamps = (parse_utc(str(n["updated_at"])) for n in found["nodes"])
        return sum(1 for s in stamps if s is not None and s >= since)

    def page(self, request: Request) -> Render:
        viewer, now = request.viewer, self.service.now()
        found = self.overview(viewer)
        chosen = request.query.get(AREA_FIELD) or None
        known = {str(a["key"]) for a in found["areas"]}
        routes = self._type_routes()
        more, more_left = self.more_areas(found, chosen)
        context = {
            "summary": {
                "memories": int(found["total_nodes"]),
                "areas": len(found["areas"]),
                "recent": self._recent(found, now),
            },
            "chips": self.chips(found, chosen),
            "more_areas": more,
            "more_left": more_left,
            "chosen": chosen,
            "focus_area": chosen if chosen in known else "",
            "unknown_area": chosen is not None and chosen not in known,
            "blocks": self._blocks(found, chosen, now),
            "truncated": bool(found["truncated"]),
            "total_nodes": int(found["total_nodes"]),
            "shown_nodes": len(found["nodes"]),
            "sparse": int(found["total_nodes"]) < SPARSE,
            "kinds": [
                (t.name, routes[t.name]) for t in self.service.active.types if t.prefix in MAP_KINDS
            ],
            "data_path": f"{MAP_PATH}/data",
            "map_path": MAP_PATH,
        }
        return Render("map.html", context)
