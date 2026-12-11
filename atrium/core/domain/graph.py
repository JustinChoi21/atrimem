"""The memory map's areas and caps (`graph.overview` · #159) — pure rules over rows already read.

Every node on the map belongs to one area, computed once on the server:

- a page: the top of its `parent` chain. The chain is walked through pages on the map only — it
  stops at a parent that is retracted, hidden or missing, so the highest page still on the map is
  the area (a retracted page's title never names an area). A chain that loops stops at the page
  seen twice; no chain is walked past `MAX_PAGE_DEPTH` levels.
- a task: the area of the page on the map whose `mentions` link to it is the oldest; `TASKS` when
  no such page mentions it.
- a person: `PEOPLE`.

An area is keyed by its top page's id, so two top pages with the same title are two areas
(maintainer decision 2026-11-30). `TASKS` and `PEOPLE` are keys of their own. The answer names each
area once in its `areas` list (atrium/core/service/graph_reads.py).

The caps keep one answer bounded: at most `MAX_NODES` nodes and `MAX_LINKS` links, the newest kept.
"""

from collections.abc import Iterable, Mapping, Sequence

from atrium.core.domain.page import MAX_PAGE_DEPTH

TASKS = "Tasks"
PEOPLE = "People"
MAX_NODES = 3000
MAX_LINKS = 6000


def top_page(page_id: str, parents: Mapping[str, str | None]) -> str:
    """The highest page above `page_id` reachable through `parents` (pages on the map only)."""
    seen = [page_id]
    current = page_id
    while len(seen) <= MAX_PAGE_DEPTH:
        parent = parents.get(current)
        if parent is None or parent not in parents or parent in seen:
            break
        seen.append(parent)
        current = parent
    return current


def page_areas(parents: Mapping[str, str | None]) -> dict[str, str]:
    """The area key of every page in `parents` (page id → parent id, pages on the map only): the
    id of its top page."""
    return {page_id: top_page(page_id, parents) for page_id in parents}


def task_areas(
    tasks: Iterable[str],
    mentions: Sequence[tuple[str, str]],
    page_area: Mapping[str, str],
) -> dict[str, str]:
    """The area of every task: the area of the first page in `mentions` (page id, task id — oldest
    first, pages on the map only) that names it, else `TASKS`."""
    first: dict[str, str] = {}
    for page_id, task_id in mentions:
        if page_id in page_area and task_id not in first:
            first[task_id] = page_area[page_id]
    return {task_id: first.get(task_id, TASKS) for task_id in tasks}


def id_order(object_id: str) -> tuple[str, int, str]:
    """A sort key that puts `W-2` before `W-10`."""
    prefix, _, number = object_id.partition("-")
    return (prefix, int(number), "") if number.isdigit() else (prefix, -1, number)
