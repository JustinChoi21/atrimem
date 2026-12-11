"""`graph.overview` — every live page, task and person with its area, and the links between them,
in one bounded answer: the data of the console's memory map (#159). Web only — no MCP tool.

Nodes are pages, tasks and persons of the switched-on types that are not retracted and that this
call may read (`ctx.hidden` — empty on a person's path). Each carries `id` · `type` · `title` ·
`area` · `created_at` · `updated_at` · `revs` · `rev_times` (a page's revision count and its newest
`REV_TIMES` revision times, newest first) · `agent_at` (the latest `via=mcp` commit in the last
`AGENT_WINDOW` that touched it, or null) · `summary` (a page's, at most `SUMMARY_LENGTH` chars).
`revs` · `rev_times` · `summary` are null for tasks and persons. A sensitive node stays, with an
empty `title` and `summary`, so the map can be shown on a shared screen.

Links are the live ones whose two ends are both nodes of the answer. At most `MAX_NODES` nodes and
`MAX_LINKS` links: the newest by `updated_at` (nodes) and by the commit that made them (links) are
kept, `truncated` says whether anything was cut, and `total_nodes` · `total_links` count everything
before the cut. `area` is an area key — a top page's id, `Tasks` or `People` (maintainer decision
2026-11-30) — and `areas` names every key once: `key` · `title` (the top page's, empty when it is
sensitive) · `count` (nodes before the cut), most nodes first, ties by key. Areas are computed
before the cut (atrium/core/domain/graph.py), so a cut never
moves a node to another area.

Order is fixed: nodes newest `updated_at` first, ties by id; links newest first, ties by relation
and ids — the same data gives the same answer.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from atrium.core.contracts.ids import Prefix
from atrium.core.contracts.records import JsonValue
from atrium.core.domain.graph import (
    MAX_LINKS,
    MAX_NODES,
    PEOPLE,
    id_order,
    page_areas,
    task_areas,
)
from atrium.core.service.context import WriteContext
from atrium.core.store import graph
from atrium.core.store.sensitive import sensitive_ids

REV_TIMES = 5
SUMMARY_LENGTH = 200
AGENT_WINDOW = timedelta(hours=24)
MENTIONS = "mentions"
_PAGE_EXTRA = ("parent", "summary")
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"  # the change log's `ts` (service.py `_timestamp`)
_KINDS = (Prefix.PAGE, Prefix.TASK, Prefix.PERSON)

Row = dict[str, object]
Node = dict[str, JsonValue]


@dataclass(frozen=True, slots=True)
class _Facts:
    """What the nodes need besides their own rows — each read once for the whole answer."""

    sensitive: frozenset[str]
    agent: dict[str, str]
    revs: dict[str, int]
    times: dict[str, list[str]]


def _live(ctx: WriteContext) -> dict[Prefix, tuple[str, list[Row]]]:
    """Per kind: the type name and its live rows this call may read — a switched-off type has
    no entry."""
    found: dict[Prefix, tuple[str, list[Row]]] = {}
    for typedef in ctx.active.types:
        if typedef.prefix not in _KINDS:
            continue
        extra = _PAGE_EXTRA if typedef.prefix is Prefix.PAGE else ()
        rows = graph.live_rows(ctx.conn, typedef.table, typedef.title_field, extra)
        kept = [row for row in rows if str(row["id"]) not in ctx.hidden]
        found[typedef.prefix] = (typedef.name, kept)
    return found


def _areas(
    live: dict[Prefix, tuple[str, list[Row]]], links: list[graph.LiveLink]
) -> dict[str, str]:
    pages = live.get(Prefix.PAGE, ("", []))[1]
    tasks = live.get(Prefix.TASK, ("", []))[1]
    parents = {str(r["id"]): None if r["parent"] is None else str(r["parent"]) for r in pages}
    by_page = page_areas(parents)
    mentions = [(k.from_id, k.to_id) for k in links if k.rel == MENTIONS]
    return by_page | task_areas([str(r["id"]) for r in tasks], mentions, by_page)


def _since(now: str) -> str:
    moment = datetime.strptime(now, _TIME_FORMAT) - AGENT_WINDOW
    return moment.strftime(_TIME_FORMAT)


def _node(type_name: str, is_page: bool, row: Row, area: str, facts: _Facts) -> Node:
    node_id = str(row["id"])
    blank = node_id in facts.sensitive
    node: dict[str, JsonValue] = {
        "id": node_id,
        "type": type_name,
        "title": "" if blank else str(row["title"]),
        "area": area,
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        "revs": None,
        "rev_times": None,
        "agent_at": facts.agent.get(node_id),
        "summary": None,
    }
    if is_page:
        summary = "" if blank or row["summary"] is None else str(row["summary"])
        node["revs"] = facts.revs.get(node_id, 0)
        node["rev_times"] = list(facts.times.get(node_id, []))
        node["summary"] = summary[:SUMMARY_LENGTH]
    return node


def _newest_nodes(nodes: list[Node]) -> list[Node]:
    """Newest `updated_at` first, ties by id ascending."""
    by_id = sorted(nodes, key=lambda n: id_order(str(n["id"])))
    return sorted(by_id, key=lambda n: str(n["updated_at"]), reverse=True)


def _newest_links(links: list[graph.LiveLink]) -> list[graph.LiveLink]:
    """Newest commit first, ties by relation and ids ascending."""
    by_name = sorted(links, key=lambda k: (k.rel, id_order(k.from_id), id_order(k.to_id)))
    return sorted(by_name, key=lambda k: k.created_seq, reverse=True)


def _area_list(nodes: list[Node]) -> list[JsonValue]:
    """Every area once — `key` · `title` (its top page's, empty when that page is sensitive; the
    key itself for `Tasks` and `People`) · `count` (nodes before the cut) — most nodes first, ties
    by key."""
    counts = Counter(str(n["area"]) for n in nodes)
    titles = {str(n["id"]): str(n["title"]) for n in nodes if n["id"] in counts}
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [{"key": key, "title": titles.get(key, key), "count": count} for key, count in ordered]


def _link_json(link: graph.LiveLink) -> JsonValue:
    return {"from": link.from_id, "rel": link.rel, "to": link.to_id}


def overview(ctx: WriteContext) -> JsonValue:
    """`graph.overview` — no arguments; see the module docstring for the answer."""
    live = _live(ctx)
    links = graph.live_links(ctx.conn)
    facts = _Facts(
        sensitive=sensitive_ids(ctx.conn),
        agent=graph.agent_touches(ctx.conn, _since(ctx.now)),
        revs=graph.revision_counts(ctx.conn),
        times=graph.recent_revision_times(ctx.conn, REV_TIMES),
    )
    areas = _areas(live, links)
    nodes: list[Node] = []
    for prefix, (type_name, rows) in live.items():
        for row in rows:
            area = PEOPLE if prefix is Prefix.PERSON else areas[str(row["id"])]
            nodes.append(_node(type_name, prefix is Prefix.PAGE, row, area, facts))
    every_node = _newest_nodes(nodes)
    kept_nodes = every_node[:MAX_NODES]
    all_ids = {str(n["id"]) for n in every_node}
    kept_ids = {str(n["id"]) for n in kept_nodes}
    every_link = [k for k in links if k.from_id in all_ids and k.to_id in all_ids]
    joined = [k for k in every_link if k.from_id in kept_ids and k.to_id in kept_ids]
    kept_links = _newest_links(joined)[:MAX_LINKS]
    truncated = len(kept_nodes) < len(every_node) or len(kept_links) < len(every_link)
    return {
        "nodes": [*kept_nodes],
        "links": [_link_json(k) for k in kept_links],
        "areas": _area_list(every_node),
        "truncated": truncated,
        "total_nodes": len(every_node),
        "total_links": len(every_link),
    }
