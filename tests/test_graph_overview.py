"""`graph.overview` — the console memory map's one read (#159). Synthetic data only.

Every live page, task and person is a node with its area; the links are the live ones between two
nodes. Retracted items, switched-off types and items hidden from the call are left out; sensitive
nodes stay with an empty title and summary. At most 3,000 nodes and 6,000 links, newest kept. The
answer is the same for the same data, it is not an MCP tool, and 3,000 nodes answer in 500 ms.
"""

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from service_samples import (
    ADMIN,
    ALL_TYPES,
    BOOTSTRAP,
    MEMBER,
    as_object,
    command,
    open_workspace,
    sample_registry,
)
from test_mcp_tools import BASE_URL, _text

from atrium.app.mcp.tools import McpTools
from atrium.core.contracts.records import AiConnection, JsonValue, Via
from atrium.core.domain.graph import MAX_LINKS, MAX_NODES, PEOPLE, TASKS
from atrium.core.service import Service, bootstrap_members, graph_reads

pytestmark = pytest.mark.integration
WITH_PAGES = (*ALL_TYPES, "page")
NODE_FIELDS = {
    "id", "type", "title", "area", "created_at", "updated_at",
    "revs", "rev_times", "agent_at", "summary",
}  # fmt: skip
START = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
TIME_BUDGET_SECONDS = 0.5


class SetClock:
    """A clock that moves one minute per reading unless set — `set` jumps to a given time."""

    def __init__(self) -> None:
        self.now = START

    def set(self, moment: datetime) -> None:
        self.now = moment

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


@dataclass
class Workspace:
    service: Service
    clock: SetClock

    def page(self, title: str, parent: str | None = None, **fields: JsonValue) -> str:
        args: dict[str, JsonValue] = {"title": title, **fields}
        if parent is not None:
            args["parent"] = parent
        return self.service.apply(command("page.create", args=args)).target

    def task(self, title: str) -> str:
        return self.service.apply(command("task.create", title=title)).target

    def overview(self, **kwargs: Any) -> dict[str, Any]:
        via = kwargs.pop("via", Via.WEB)
        return as_object(self.service.read(MEMBER, via, "graph.overview", {}, **kwargs))


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[Workspace]:
    clock = SetClock()
    conn = open_workspace(tmp_path / "ws")
    service = Service(conn, sample_registry(tmp_path), WITH_PAGES, clock=clock)
    bootstrap_members(service, BOOTSTRAP)
    yield Workspace(service, clock)
    conn.close()


def _nodes(found: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {n["id"]: n for n in found["nodes"]}


def _areas(found: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {a["key"]: a for a in found["areas"]}


def _links(found: dict[str, Any]) -> set[tuple[str, str, str]]:
    return {(k["from"], k["rel"], k["to"]) for k in found["links"]}


# -- shape -----------------------------------------------------------------------------------------


def test_nodes_carry_the_fields_and_a_page_its_revisions_and_summary(ws: Workspace) -> None:
    page = ws.page("Sample guide", body="first", summary="Short line")
    for n in range(2, 9):
        ws.service.apply(command("page.revise", target=page, body=f"body {n}"))
    task = ws.task("Sample errand")
    found = ws.overview()
    assert set(found) == {"nodes", "links", "areas", "truncated", "total_nodes", "total_links"}
    nodes = _nodes(found)
    assert all(set(n) == NODE_FIELDS for n in nodes.values())
    times = [
        r[0]
        for r in ws.service.conn.execute(
            "SELECT at FROM page_revisions WHERE page_id = ? ORDER BY n DESC", (page,)
        )
    ]
    shown = nodes[page]
    assert (shown["type"], shown["title"], shown["summary"]) == (
        "page",
        "Sample guide",
        "Short line",
    )
    assert shown["revs"] == len(times) == 8
    assert shown["rev_times"] == times[:5]
    assert (nodes[task]["revs"], nodes[task]["rev_times"], nodes[task]["summary"]) == (
        None,
        None,
        None,
    )
    assert nodes[MEMBER]["type"] == "person" and nodes[MEMBER]["title"] == "Bo Member"


def test_a_summary_is_cut_at_200_characters(ws: Workspace) -> None:
    page = ws.page("Long summary")
    ws.service.conn.execute("UPDATE pages SET summary = ? WHERE id = ?", ("x" * 250, page))
    assert _nodes(ws.overview())[page]["summary"] == "x" * 200


# -- cap -------------------------------------------------------------------------------------------


def test_under_the_cap_nothing_is_cut(ws: Workspace) -> None:
    parent = ws.page("Top")
    ws.page("Below", parent)
    found = ws.overview()
    assert found["truncated"] is False
    assert found["total_nodes"] == len(found["nodes"]) == 4  # two members, two pages
    assert found["total_links"] == len(found["links"]) == 1


def test_over_the_cap_the_newest_are_kept_and_the_full_counts_reported(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    pages = [ws.page(f"Page {n}") for n in range(4)]
    for page in pages[:3]:
        ws.page(f"Child of {page}", page)  # three child_of links, the newest last
    monkeypatch.setattr(graph_reads, "MAX_NODES", 6)
    monkeypatch.setattr(graph_reads, "MAX_LINKS", 1)
    found = ws.overview()
    assert found["truncated"] is True
    assert (found["total_nodes"], found["total_links"]) == (2 + 7, 3)
    rows = ws.service.conn.execute("SELECT id FROM pages ORDER BY updated_at DESC, id LIMIT 6")
    newest = [r[0] for r in rows]
    assert [n["id"] for n in found["nodes"]] == newest
    assert found["links"] == [{"from": newest[0], "rel": "child_of", "to": pages[2]}]


def test_the_real_caps_hold_on_a_large_synthetic_store(ws: Workspace) -> None:
    _fill(ws.service, pages=MAX_NODES + 40, links=MAX_LINKS + 400)
    found = ws.overview()
    assert found["truncated"] is True
    assert len(found["nodes"]) == MAX_NODES
    assert len(found["links"]) <= MAX_LINKS
    assert found["total_nodes"] == MAX_NODES + 40 + 2
    assert found["total_links"] == MAX_LINKS + 400
    kept = {n["id"] for n in found["nodes"]}
    assert all(k["from"] in kept and k["to"] in kept for k in found["links"])


# -- exclusions and privacy ------------------------------------------------------------------------


def test_retracted_items_and_their_links_are_left_out(ws: Workspace) -> None:
    gone_page, kept_page = ws.page("Gone page"), ws.page("Kept page")
    gone_task = ws.task("Gone errand")
    for target in (kept_page, gone_task):
        ws.service.apply(
            command("link.add", args={"from": gone_page, "rel": "about", "to": target})
        )
    ws.service.apply(command("link.add", args={"from": kept_page, "rel": "about", "to": gone_task}))
    ws.service.apply(command("page.retract", target=gone_page, reason="Duplicate"))
    ws.service.apply(command("task.retract", target=gone_task, reason="Duplicate"))
    found = ws.overview()
    assert gone_page not in _nodes(found) and gone_task not in _nodes(found)
    assert kept_page in _nodes(found)
    assert found["links"] == [] and found["total_links"] == 0


def test_a_switched_off_type_is_left_out(ws: Workspace, tmp_path: Path) -> None:
    task = ws.task("Errand")
    ws.page("Mentions", body=f"See {task}")
    off = Service(ws.service.conn, sample_registry(tmp_path / "off"), ALL_TYPES, clock=ws.clock)
    found = as_object(off.read(MEMBER, Via.WEB, "graph.overview", {}))
    assert {n["type"] for n in found["nodes"]} == {"task", "person"}
    assert _nodes(found)[task]["area"] == TASKS
    assert found["links"] == []


def test_sensitive_nodes_stay_with_no_title_or_summary(ws: Workspace) -> None:
    root = ws.page("Vault", summary="Vault summary")
    child = ws.page("Ledger", root, summary="Ledger summary")
    task = ws.task("Quiet errand")
    ws.service.apply(command("page.set_sensitive", actor=ADMIN, target=root, sensitive=True))
    ws.service.apply(command("task.set_sensitive", actor=ADMIN, target=task, sensitive=True))
    found = ws.overview()
    nodes = _nodes(found)
    for node_id in (root, child):
        assert (nodes[node_id]["title"], nodes[node_id]["summary"]) == ("", "")
        assert nodes[node_id]["area"] == root
    assert nodes[task]["title"] == ""
    assert _areas(found)[root] == {"key": root, "title": "", "count": 2}
    assert (child, "child_of", root) in _links(found)
    assert "Vault" not in json.dumps(found) and "Ledger" not in json.dumps(found)


def test_items_hidden_from_the_call_and_their_links_are_left_out(ws: Workspace) -> None:
    secret, normal = ws.page("Vault"), ws.page("Plan")
    ws.service.apply(command("link.add", args={"from": normal, "rel": "about", "to": secret}))
    ws.service.apply(command("page.set_sensitive", actor=ADMIN, target=secret, sensitive=True))
    found = ws.overview(via=Via.MCP, connection=AiConnection("pat-1", False))
    assert secret not in _nodes(found) and normal in _nodes(found)
    assert found["links"] == [] and found["total_links"] == 0
    assert secret in _nodes(ws.overview(via=Via.MCP, connection=AiConnection("pat-2", True)))


# -- areas -----------------------------------------------------------------------------------------


def test_areas_follow_the_page_tree_the_oldest_mention_tasks_and_people(ws: Workspace) -> None:
    alpha, beta = ws.page("Alpha"), ws.page("Beta")
    deep = ws.page("Deep", ws.page("Middle", alpha))
    task, lone = ws.task("Mentioned errand"), ws.task("Lone errand")
    ws.page("Later mention", beta, body=f"About {task}")
    ws.service.apply(command("page.revise", target=deep, body=f"Also {task}"))
    nodes = _nodes(ws.overview())
    assert nodes[deep]["area"] == nodes[alpha]["area"] == alpha
    assert nodes[beta]["area"] == beta
    assert nodes[task]["area"] == beta  # the Beta page's mention is older
    assert nodes[lone]["area"] == TASKS
    assert nodes[MEMBER]["area"] == nodes[ADMIN]["area"] == PEOPLE


def test_a_retracted_parent_names_no_area(ws: Workspace) -> None:
    top = ws.page("Withdrawn top")
    middle = ws.page("Middle", top)
    leaf = ws.page("Leaf", middle)
    ws.service.conn.execute("UPDATE pages SET retracted = 1 WHERE id = ?", (top,))
    nodes = _nodes(ws.overview())
    assert nodes[leaf]["area"] == nodes[middle]["area"] == middle


def test_a_parent_loop_still_ends(ws: Workspace) -> None:
    first = ws.page("First")
    second = ws.page("Second", first)
    ws.service.conn.execute("UPDATE pages SET parent = ? WHERE id = ?", (second, first))
    nodes = _nodes(ws.overview())
    assert nodes[first]["area"] == second and nodes[second]["area"] == first


def test_two_top_pages_with_one_title_are_two_areas(ws: Workspace) -> None:
    one, other = ws.page("Projects"), ws.page("Projects")
    below = ws.page("Below", other)
    found = ws.overview()
    nodes = _nodes(found)
    assert nodes[one]["area"] == one and nodes[below]["area"] == other
    areas = _areas(found)
    assert areas[one] == {"key": one, "title": "Projects", "count": 1}
    assert areas[other] == {"key": other, "title": "Projects", "count": 2}


def test_the_area_list_counts_every_node_and_sorts_by_count_then_key(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    small, big = ws.page("Small"), ws.page("Big")
    for n in range(3):
        ws.page(f"Under big {n}", big)
    ws.task("Lone errand")
    ws.page("Tie", None)
    monkeypatch.setattr(graph_reads, "MAX_NODES", 2)
    found = ws.overview()
    assert found["truncated"] is True
    listed = [(a["key"], a["title"], a["count"]) for a in found["areas"]]
    tie = next(a["key"] for a in found["areas"] if a["title"] == "Tie")
    ones = sorted([small, tie, TASKS])
    assert listed[:2] == [(big, "Big", 4), (PEOPLE, PEOPLE, 2)]
    assert [key for key, _, _ in listed[2:]] == ones
    assert sum(count for _, _, count in listed) == found["total_nodes"]
    assert (TASKS, TASKS, 1) in listed


# -- agent_at --------------------------------------------------------------------------------------


def test_agent_at_counts_only_mcp_commits_of_the_last_24_hours(ws: Workspace) -> None:
    old = ws.service.apply(command("task.create", via=Via.MCP, title="Old AI errand")).target
    by_hand = ws.task("Hand errand")
    ws.clock.set(START + timedelta(days=2))
    recent = ws.service.apply(command("task.create", via=Via.MCP, title="New AI errand")).target
    touched_at = ws.service.conn.execute(
        "SELECT max(ts) FROM commits WHERE via = 'mcp'"
    ).fetchone()[0]
    ws.clock.set(START + timedelta(days=2, hours=23))
    nodes = _nodes(ws.overview())
    assert nodes[recent]["agent_at"] == touched_at
    assert nodes[old]["agent_at"] is None  # two days ago
    assert nodes[by_hand]["agent_at"] is None  # not via mcp
    ws.clock.set(START + timedelta(days=3, hours=1))
    assert _nodes(ws.overview())[recent]["agent_at"] is None


# -- determinism, MCP, time ------------------------------------------------------------------------


def test_the_same_data_gives_the_same_answer_in_the_same_order(ws: Workspace) -> None:
    _fill(ws.service, pages=60, links=150, same_time=True)
    first = ws.overview()
    second = ws.overview()
    assert json.dumps(first) == json.dumps(second)
    ids = [n["id"] for n in first["nodes"]]
    stamps = [n["updated_at"] for n in first["nodes"]]
    assert stamps == sorted(stamps, reverse=True)
    pages = [i for i in ids if i.startswith("W-")]
    assert pages == sorted(pages, key=lambda i: int(i[2:]))  # equal times: by id number


def test_graph_overview_is_no_mcp_tool_and_the_tool_list_is_unchanged(ws: Workspace) -> None:
    entry = ws.service.catalog["graph.overview"]
    assert (entry.mcp_tool, entry.writes) == (None, False)
    tools = McpTools(ws.service, BASE_URL, _text)
    assert set(tools.tools) == {
        "describe_schema", "search", "get", "list", "list_activity", "create", "update",
        "link", "unlink", "add_external_ref", "remove_external_ref", "list_external_refs",
        "set_task_status", "assign_task", "add_task_note",
        "revise_page", "edit_page", "append_page",
    }  # fmt: skip
    assert all("graph.overview" not in t.actions for t in tools.tools.values())


def test_three_thousand_nodes_answer_within_the_time_budget(ws: Workspace) -> None:
    _fill(ws.service, pages=MAX_NODES - 2, links=MAX_LINKS)
    ws.overview()  # warm the page cache once
    started = time.perf_counter()
    found = ws.overview()
    elapsed = time.perf_counter() - started
    assert len(found["nodes"]) == MAX_NODES and found["truncated"] is False
    assert elapsed <= TIME_BUDGET_SECONDS, f"{elapsed:.3f}s"


# -- synthetic bulk data ---------------------------------------------------------------------------

REVISIONS_PER_PAGE = 3
TASK_SHARE = 4  # every fourth bulk node is a task
AGENT_COMMITS = 200


def _fill(service: Service, pages: int, links: int, same_time: bool = False) -> None:
    """`pages` synthetic pages and tasks in a tree, with revisions, `links` live links among them
    and a few recent `via=mcp` commits — written straight to the tables, like a restored store."""
    conn = service.conn
    seq = conn.execute("SELECT max(seq) FROM commits").fetchone()[0]
    ids: list[str] = []
    for n in range(1, pages + 1):
        at = (
            "2026-11-18T09:00:00Z" if same_time else f"2026-11-{1 + n % 28:02d}T{n % 24:02d}:00:00Z"
        )
        if n % TASK_SHARE == 0:
            ids.append(f"T-{1000 + n}")
            conn.execute(
                "INSERT INTO tasks (id, ver, created_at, created_by, created_via, updated_at, "
                "title) VALUES (?, 1, ?, ?, 'web', ?, ?)",
                (ids[-1], at, MEMBER, at, f"Bulk errand {n}"),
            )
            continue
        ids.append(f"W-{1000 + n}")
        parent = f"W-{1000 + n - 1}" if n % 5 and n > 1 and ids[-2].startswith("W-") else None
        conn.execute(
            "INSERT INTO pages (id, ver, created_at, created_by, created_via, updated_at, title, "
            "summary, parent) VALUES (?, 1, ?, ?, 'web', ?, ?, ?, ?)",
            (ids[-1], at, MEMBER, at, f"Bulk page {n}", f"Bulk summary {n}", parent),
        )
        for r in range(1, REVISIONS_PER_PAGE + 1):
            conn.execute(
                "INSERT INTO page_revisions (id, page_id, n, title, body, author, via, at, "
                "created_seq) VALUES (?, ?, ?, ?, '', ?, 'web', ?, ?)",
                (f"{ids[-1]}.r{r}", ids[-1], r, f"Bulk page {n}", MEMBER, at, seq),
            )
    _agent_commits(service, AGENT_COMMITS, ids)
    made = 0
    for step in range(1, len(ids)):
        for source in range(len(ids)):
            if made == links:
                return
            target = (source + step) % len(ids)
            rel = "mentions" if ids[target].startswith("T-") else "about"
            if not ids[source].startswith("W-"):
                continue
            conn.execute(
                "INSERT INTO links (from_id, rel, to_id, created_seq) VALUES (?, ?, ?, ?)",
                (ids[source], rel, ids[target], seq),
            )
            made += 1


def _agent_commits(service: Service, count: int, ids: list[str]) -> None:
    """`count` recent `via=mcp` commits, each touching one of `ids`."""
    conn = service.conn
    for n in range(count):
        seq = conn.execute(
            "INSERT INTO commits (ts, cmd, action, actor, via, summary) "
            "VALUES (?, ?, 'page.update', ?, 'mcp', '{}') RETURNING seq",
            ("2026-11-18T09:00:00Z", f"bulk-agent-{n}", MEMBER),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO commit_events (seq, n, type, target, ver) "
            "VALUES (?, 1, 'page.updated', ?, 1)",
            (seq, ids[n % len(ids)]),
        )
