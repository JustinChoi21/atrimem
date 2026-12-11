"""The memory map's layout (SCR-003 · issues 163, 169), computed on the server: a brain of two
hemispheres with a gap, four lobes each, a cerebellum under a cleft and a stem; the same data gives
the same coordinates; areas take their rendezvous-ranked region, so a change in one area moves no
other area's region unless a region overflows; a new or removed node moves only the few neighbours
its probe ran through; recency has a 24-hour tier and a log scale; satellites and lines follow
their caps. Pure — no store, no browser. Synthetic ids only."""

import math
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from atrium.app.web import map_layout
from atrium.app.web.map_layout import (
    HALF_GAP,
    HUBS,
    LOBES,
    MANY_LINKS,
    MAX_SATELLITES,
    REGIONS,
    SHELL_DOTS,
    SURFACE_INNER,
    TOTAL_SLOTS,
    capacities,
    fresh,
    glow,
    layout,
    node_regions,
    place_areas,
    ranking,
    region_slots,
    shell,
)
from atrium.core.domain.graph import MAX_NODES

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _stamp(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _node(node_id: str, area: str, revs: int | None = None, days_ago: float = 1) -> dict[str, Any]:
    return {"id": node_id, "area": area, "updated_at": _stamp(days_ago), "revs": revs}


Rows = list[dict[str, Any]]


def _overview(nodes: Rows, links: Rows | None = None) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for node in nodes:
        counts[node["area"]] = counts.get(node["area"], 0) + 1
    areas = [{"key": k, "title": k, "count": c} for k, c in counts.items()]
    return {"nodes": nodes, "links": links or [], "areas": areas}


def _sample(size: int) -> list[dict[str, Any]]:
    areas = ("W-1", "W-2", "W-3", "Tasks", "People")
    return [_node(f"W-{n}", areas[n % len(areas)], revs=n % 7) for n in range(10, 10 + size)]


def _by_id(found: dict[str, Any], nodes: list[dict[str, Any]]) -> dict[str, list[float]]:
    return {n["id"]: found["points"][i] for i, n in enumerate(nodes)}


# -- the model -----------------------------------------------------------------------------------


def test_ten_regions_two_hemispheres_of_four_lobes_a_cerebellum_and_a_stem() -> None:
    names = [r.name for r in REGIONS]
    assert names == [
        "frontal_left", "frontal_right", "parietal_left", "parietal_right",
        "temporal_left", "temporal_right", "occipital_left", "occipital_right",
        "cerebellum", "brain_stem",
    ]  # fmt: skip
    caps = capacities()
    assert sum(caps) == TOTAL_SLOTS and min(caps) == caps[_region("brain_stem")]
    assert caps[_region("frontal_left")] == max(caps[:8:2])  # the largest lobe is the frontal


def _region(name: str) -> int:
    return [r.name for r in REGIONS].index(name)


def _mean(points: tuple[tuple[float, ...], ...] | list[Any], axis: int) -> float:
    return sum(p[axis] for p in points) / len(points)


def test_the_hemispheres_keep_a_gap_and_their_lobes_sit_where_lobes_sit() -> None:
    for side, sign in (("left", -1), ("right", 1)):
        lobes = {lobe: region_slots(_region(f"{lobe}_{side}")) for lobe in LOBES}
        for points in lobes.values():
            assert all(sign * z >= HALF_GAP for _, _, z in points)  # the gap stays open
        x = {lobe: _mean(points, 0) for lobe, points in lobes.items()}
        assert x["frontal"] < x["parietal"] < x["occipital"]  # front to back
        assert _mean(lobes["temporal"], 1) > _mean(lobes["parietal"], 1)  # low at the side
    cerebellum = region_slots(_region("cerebellum"))
    assert _mean(cerebellum, 0) > 0.4 and _mean(cerebellum, 1) > 0.35  # below the back
    stem = region_slots(_region("brain_stem"))
    assert max(p[1] for p in stem) > max(p[1] for p in cerebellum)  # the lowest part


CLEFT = ((0.5, 0.75), (0.26, 0.30))  # x and y between the occipital lobes and the cerebellum


def test_the_shell_traces_the_gap_and_the_cleft_above_the_cerebellum() -> None:
    dots = shell()
    everything = [*dots, *(p for i in range(len(REGIONS)) for p in region_slots(i))]
    (x0, x1), (y0, y1) = CLEFT
    assert not [p for p in everything if x0 < p[0] < x1 and y0 < p[1] < y1]
    above = [d for d in dots if d[1] < 0.1]  # the cerebrum's upper half
    assert not [d for d in above if abs(d[2]) < HALF_GAP - 0.001]
    near_gap = [d for d in above if abs(d[2]) < HALF_GAP + 0.03]
    assert near_gap  # the flat inner walls are drawn, so the gap shows as a cleft


def _radial(region: str, point: tuple[float, ...]) -> float | None:
    """How far out a slot was drawn, as a share of its part's radius — undone from the model's
    shapes; `None` for a hemisphere point folded onto the flat inner wall (not recoverable)."""
    x, y, z = point
    if region == "cerebellum":
        (cx, cy, cz), (rx, ry, rz) = map_layout.CEREBELLUM_CENTRE, map_layout.CEREBELLUM_RADII
        squash = 0.8 if y < cy else 1.0
        return math.sqrt(
            ((x - cx) / rx) ** 2 + ((y - cy) / (ry * squash)) ** 2 + ((z - cz) / rz) ** 2
        )
    if region == "brain_stem":
        (tx, ty), (bx, by) = map_layout.STEM_TOP, map_layout.STEM_BOTTOM
        t = (y - ty) / (by - ty)
        taper = 1.0 - 0.25 * t
        rx, rz = map_layout.STEM_RADII
        return math.sqrt(((x - tx - (bx - tx) * t) / (rx * taper)) ** 2 + (z / rz) ** 2)
    across = abs(z) - HALF_GAP
    if across < FOLDED:
        return None
    (cx, cy), (rx, ry, rz) = map_layout.CEREBRUM_CENTRE, map_layout.CEREBRUM_RADII
    dx = (x - cx) / rx
    dy = (y - cy) / (ry * (map_layout._underside(x) if y > cy else 1.0))
    dz = (across - map_layout.HEMISPHERE_OFFSET) / (rz * map_layout._breadth(x))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


FOLDED = 0.03  # a hemisphere point this near the gap may have been folded onto the inner wall
OUTER = 0.9  # "near the surface": beyond this share of the radius
OUTER_SHARE = 0.5  # an even fill of the volume would put 27% there (1 - 0.9**3)
OUTER_REGION = 0.4


def test_real_slots_lean_to_the_surface() -> None:
    """The generated slots themselves: measured 57% of them in the outer tenth of the radius
    (48-63% per region), where an even fill would put 27%."""
    outer = counted = 0
    for index, region in enumerate(REGIONS):
        depths = [d for p in region_slots(index) if (d := _radial(region.name, p)) is not None]
        assert len(depths) > 0.5 * len(region_slots(index))  # the rest lie on the inner wall
        assert all(SURFACE_INNER - 1e-9 <= d <= 1 + 1e-9 for d in depths), region.name
        share = sum(1 for d in depths if d >= OUTER) / len(depths)
        assert share > OUTER_REGION, f"{region.name}: {share:.2f}"
        outer += round(share * len(depths))
        counted += len(depths)
    assert outer / counted > OUTER_SHARE


def test_the_rendezvous_unit_never_reaches_zero_or_one() -> None:
    assert 0 < map_layout.open_unit(0) < map_layout.open_unit(2**64 - 1) < 1
    assert map_layout.open_unit(2**64 - 1) != 1.0  # (n + 0.5) / 2**64 would round to 1.0 here
    assert (2**64 - 1 + 0.5) / 2**64 == 1.0 and (((2**64 - 1) >> 11) + 0.5) / 2**53 == 1.0


def test_the_shell_is_fixed_and_drawn_whatever_the_data() -> None:
    dots = shell()
    assert len(dots) == SHELL_DOTS
    assert all(-1.1 <= v <= 1.1 for dot in dots for v in dot)
    shell.cache_clear()
    assert shell() == dots  # from the seed, not from the first call
    empty = layout(_overview([]), NOW)
    assert len(empty["shell"]) == SHELL_DOTS and empty["points"] == []


# -- areas → regions (weighted rendezvous) ---------------------------------------------------------


def _regions_of(counts: dict[str, int]) -> dict[str, list[tuple[int, int]]]:
    return place_areas(counts)


def test_an_area_takes_its_first_ranked_region_whatever_the_others() -> None:
    parts = place_areas({"W-9": 3, "Tasks": 8, "People": 2})
    for key, pieces in parts.items():
        assert pieces == [(ranking(key)[0], {"W-9": 3, "Tasks": 8, "People": 2}[key])]
    assert sorted(ranking("W-9")) == list(range(len(REGIONS)))
    assert place_areas({"W-9": 3}) == {"W-9": parts["W-9"]}  # alone or not, the same region


def _small_areas() -> dict[str, int]:
    """A store shaped like a real workspace: ~150 areas, one with ~40% of the nodes, most 1-7."""
    rng = random.Random(150)
    counts = {"W-1": 140}
    counts |= {f"W-{n}": rng.choice([1] * 10 + [2, 2, 3, 4, 5, 7]) for n in range(2, 151)}
    return counts


def _nodes_of(counts: dict[str, int]) -> Rows:
    """`counts` as nodes with ids unique across areas: area n's nodes are W-n000, W-n001, …"""
    return [
        _node(f"W-{int(key.split('-')[1]) * 1000 + n}", key)
        for key, size in counts.items()
        for n in range(size)
    ]


def _area_moves(counts: dict[str, int], grown: dict[str, int], changed: str) -> tuple[int, int]:
    """Nodes of the other areas that changed region, and that moved at all."""
    before_nodes, after_nodes = _nodes_of(counts), _nodes_of(grown)
    before, after = node_regions(before_nodes), node_regions(after_nodes)
    others = [n["id"] for n in before_nodes if n["area"] != changed and n["id"] in after]
    regions = sum(1 for k in others if before[k] != after[k])
    points_before = _by_id(layout(_overview(before_nodes), NOW), before_nodes)
    points_after = _by_id(layout(_overview(after_nodes), NOW), after_nodes)
    return regions, sum(1 for k in others if points_before[k] != points_after[k])


# A node added to or removed from a region can still nudge the later nodes of that region whose
# probe ran through its slot (linear probing), whatever their area. This is a measurement on these
# two stores, not a bound: their fullest region (the large area's) is about a fifth full, the rest
# far less, and the measured worst is 1 node of another area; 3 leaves room without hiding a real
# regression. A fuller region has longer probe runs (see MOVED_BOUND below).
PROBE_NEIGHBOURS = 3


@pytest.mark.parametrize("store", ("small_areas", "equal_areas"))
def test_adding_or_removing_a_node_changes_no_other_areas_region(store: str) -> None:
    counts = _small_areas() if store == "small_areas" else {f"W-{n}": 40 for n in range(1, 9)}
    worst = 0
    for key in list(counts)[:: max(1, len(counts) // 12)]:
        for delta in (1, -1):
            grown = {**counts, key: counts[key] + delta}
            regions, moved = _area_moves(counts, grown, key)
            assert regions == 0, (key, delta)
            worst = max(worst, moved)
    assert worst <= PROBE_NEIGHBOURS


def test_equal_areas_do_not_reshuffle_when_one_grows() -> None:
    counts = {f"W-{n}": 40 for n in range(1, 9)}
    before = place_areas(counts)
    after = place_areas({**counts, "W-3": 41})
    assert {k: v for k, v in after.items() if k != "W-3"} == {
        k: v for k, v in before.items() if k != "W-3"
    }


def test_an_area_larger_than_its_region_spills_into_its_next_ranked() -> None:
    caps = capacities()
    first, second = ranking("W-1")[:2]
    parts = place_areas({"W-1": caps[first] + 10})
    assert parts["W-1"] == [(first, caps[first]), (second, 10)]
    # Only an overflow moves another area: the full region sends the next area on.
    others = {key: 1 for key in (f"W-{n}" for n in range(2, 400)) if ranking(key)[0] == first}
    assert others  # some later areas rank the same region first
    spilled = place_areas({"W-1": caps[first], **others})
    assert all(pieces[0][0] != first for key, pieces in spilled.items() if key != "W-1")


def test_the_share_of_nodes_per_region_tracks_its_capacity() -> None:
    """Measured share ÷ capacity share per region: 0.82-1.18 on 1,000 areas of 3 nodes."""
    caps = capacities()
    per_region = [0] * len(REGIONS)
    for pieces in place_areas({f"W-{n}": 3 for n in range(1, 1001)}).values():
        for region, size in pieces:
            per_region[region] += size
    assert sum(per_region) == 3000
    ratios = [
        (placed / 3000) / (cap / TOTAL_SLOTS) for placed, cap in zip(per_region, caps, strict=True)
    ]
    assert min(ratios) > 0.75 and max(ratios) < 1.25, [round(r, 2) for r in ratios]


def test_a_full_region_seats_every_slot_once() -> None:
    caps = capacities()
    first = ranking("Tasks")[0]
    nodes = [_node(f"T-{n}", "Tasks") for n in range(1, caps[first] + 1)]
    regions = node_regions(nodes)
    assert set(regions.values()) == {first}
    points = map_layout.seat(regions)
    assert len(set(points.values())) == caps[first]


# -- determinism -----------------------------------------------------------------------------------


def test_the_same_data_gives_the_same_coordinates_in_any_order() -> None:
    nodes = _sample(300)
    first = layout(_overview(nodes), NOW)
    shuffled = nodes[:]
    random.Random(3).shuffle(shuffled)
    map_layout._slots.cache_clear()
    again = layout(_overview(shuffled), NOW)
    assert _by_id(first, nodes) == _by_id(again, shuffled)
    assert layout(_overview(nodes), NOW) == first


def test_adding_a_last_node_leaves_the_others_where_they_were() -> None:
    nodes = _sample(400)
    before = _by_id(layout(_overview(nodes), NOW), nodes)
    grown = [*nodes, _node("W-9999", "People")]
    after = _by_id(layout(_overview(grown), NOW), grown)
    assert {k: after[k] for k in before} == before


def _crowd() -> Rows:
    """One area filling two-thirds of its first-ranked region: long probe runs."""
    size = capacities()[ranking("W-1")[0]] * 2 // 3
    return [_node(f"W-{n}", "W-1") for n in range(100, 100 + size)]


# Linear probing: a new or removed node moves only the later nodes whose probe ran through its
# slot — the run of taken slots after it. At two-thirds fill the measured worst over the ids below
# is 9 (insert) and 4 (remove); 20 leaves room without hiding a real regression.
MOVED_BOUND = 20


def _moved(before: dict[str, list[float]], after: dict[str, list[float]]) -> int:
    return sum(1 for k, point in before.items() if k in after and after[k] != point)


def test_an_early_id_in_a_crowded_region_moves_only_a_few_neighbours() -> None:
    nodes = _crowd()
    before = _by_id(layout(_overview(nodes), NOW), nodes)
    worst = 0
    for early in range(1, 60):  # sorts before every other node
        grown = [_node(f"W-{early}", "W-1"), *nodes]
        worst = max(worst, _moved(before, _by_id(layout(_overview(grown), NOW), grown)))
    assert 0 < worst <= MOVED_BOUND


def test_removing_a_node_moves_only_a_few_neighbours() -> None:
    nodes = _crowd()
    before = _by_id(layout(_overview(nodes), NOW), nodes)
    worst = 0
    for gone in range(0, len(nodes), 40):
        kept = nodes[:gone] + nodes[gone + 1 :]
        worst = max(worst, _moved(before, _by_id(layout(_overview(kept), NOW), kept)))
    assert worst <= MOVED_BOUND


def test_golden_coordinates_catch_a_platform_change() -> None:
    """`random.Random(int)`, `zlib.crc32`, `hashlib.blake2b` and rounding must keep giving these
    exact numbers (issue 169 moved them: the 3-D model and the rendezvous placement)."""
    nodes = [
        _node("W-1", "W-1"),
        _node("W-2", "W-1"),
        _node("T-7", "Tasks"),
        _node("P-2", "People"),
    ]
    found = layout(_overview(nodes), NOW)
    assert _by_id(found, nodes) == GOLDEN
    assert list(shell()[:2]) == GOLDEN_SHELL
    assert [ranking(key)[:3] for key in ("W-1", "Tasks", "People")] == GOLDEN_RANKS


GOLDEN: dict[str, list[float]] = {
    "W-1": [-0.225, 0.246, -0.266],
    "W-2": [-0.193, 0.31, -0.529],
    "T-7": [0.501, 0.452, 0.562],
    "P-2": [0.732, 0.352, 0.183],
}
GOLDEN_SHELL = [(-0.135, -0.125, 0.762), (-0.678, -0.115, 0.051)]
GOLDEN_RANKS = [[4, 2, 8], [8, 5, 3], [8, 0, 4]]


def test_no_two_nodes_share_a_point() -> None:
    nodes = [_node(f"T-{n}", "Tasks") for n in range(1, 2001)]
    points = layout(_overview(nodes), NOW)["points"]
    assert len({tuple(p) for p in points}) == len(points)


def test_a_full_answer_in_one_area_is_seated() -> None:
    nodes = [_node(f"W-{n}", "W-1") for n in range(1, MAX_NODES + 1)]
    assert len(layout(_overview(nodes), NOW)["points"]) == MAX_NODES


# -- glow · satellites · lines ---------------------------------------------------------------------


def test_glow_spreads_a_young_workspace_on_a_log_scale() -> None:
    assert glow(_stamp(0), NOW) == 1.0
    assert glow(_stamp(90), NOW) == 0.0 and glow(_stamp(400), NOW) == 0.0
    one, week, fortnight = glow(_stamp(1), NOW), glow(_stamp(7), NOW), glow(_stamp(14), NOW)
    assert one > week > fortnight
    assert one - fortnight > 0.4  # items 1-14 days old still differ visibly
    assert glow("not a time", NOW) == 0.0


def test_fresh_marks_the_last_24_hours_the_summary_counts() -> None:
    assert fresh(_stamp(0), NOW) == 1 and fresh(_stamp(0.99), NOW) == 1
    assert fresh(_stamp(1.01), NOW) == 0 and fresh("not a time", NOW) == 0
    nodes = [_node("W-1", "W-1", days_ago=0.5), _node("W-2", "W-1", days_ago=3)]
    assert layout(_overview(nodes), NOW)["fresh"] == [1, 0]


def test_a_page_gets_one_satellite_per_extra_revision_up_to_five() -> None:
    nodes = [_node("W-1", "W-1", revs=1), _node("W-2", "W-1", revs=3), _node("W-3", "W-1", revs=40)]
    nodes.append({**_node("T-1", "Tasks"), "revs": None})
    found = layout(_overview(nodes), NOW)["satellites"]
    assert [s[0] for s in found] == [1, 1, 2, 2, 2, 2, 2]


def test_satellites_stop_at_two_thousand() -> None:
    nodes = [_node(f"W-{n}", "W-1", revs=9) for n in range(1, 501)]
    assert len(layout(_overview(nodes), NOW)["satellites"]) == MAX_SATELLITES


def test_only_links_between_regions_are_drawn_and_degree_counts_all() -> None:
    nodes = [_node("W-1", "W-1"), _node("W-2", "W-1"), _node("T-1", "Tasks"), _node("T-2", "Tasks")]
    links = [
        {"from": "W-1", "rel": "about", "to": "W-2"},
        {"from": "W-1", "rel": "mentions", "to": "T-1"},
        {"from": "W-9", "rel": "about", "to": "W-1"},  # an end not on the map
    ]
    found = layout(_overview(nodes, links), NOW)
    assert found["links"] == [[0, 2]]
    assert found["degree"] == [2, 1, 1, 0]


def test_many_links_keep_only_those_touching_the_hubs() -> None:
    hubs = [_node(f"W-{n}", "W-1") for n in range(1, HUBS + 2)]
    leaves = [_node(f"T-{n}", "Tasks") for n in range(1, MANY_LINKS + 2)]
    links = [{"from": "W-1", "rel": "mentions", "to": f"T-{n}"} for n in range(1, MANY_LINKS + 2)]
    for n in range(2, HUBS + 1):  # 199 pages with 2 links each, inside W-1's region
        links += [{"from": f"W-{n}", "rel": r, "to": "W-1"} for r in ("about", "mentions")]
    links.append({"from": f"W-{HUBS + 1}", "rel": "mentions", "to": "T-2"})  # 1 link, no hub
    found = layout(_overview([*hubs, *leaves], links), NOW)
    drawn = {tuple(pair) for pair in found["links"]}
    assert drawn == {(0, HUBS + 1 + n) for n in range(MANY_LINKS + 1)}  # W-1's lines only


def test_rank_puts_the_most_linked_first_then_the_most_recent() -> None:
    """Titles go to the dots with the most links; recency breaks a tie, and dots equal on both
    share a rank so the nearer one can win on screen (issue 173)."""
    nodes = [
        _node("W-1", "W-1", days_ago=30),  # 1 link, old
        _node("W-2", "W-1", days_ago=1),  # 1 link, recent
        _node("W-3", "W-1", days_ago=60),  # 3 links
        _node("T-1", "Tasks", days_ago=2),  # 1 link, same moment as T-2
        _node("T-2", "Tasks", days_ago=2),
        {**_node("T-3", "Tasks"), "updated_at": "not a time"},  # no links, unparsable stamp
        _node("T-4", "Tasks", days_ago=80),  # no links
    ]
    links = [
        {"from": "W-3", "rel": "about", "to": "W-1"},
        {"from": "W-3", "rel": "about", "to": "W-2"},
        {"from": "W-3", "rel": "mentions", "to": "T-9"},  # an end not on the map is not counted
        {"from": "T-1", "rel": "about", "to": "T-2"},
    ]
    found = layout(_overview(nodes, links), NOW)
    assert found["degree"] == [1, 1, 2, 1, 1, 0, 0]
    assert found["rank"] == [3, 1, 0, 2, 2, 5, 4]


def test_the_layout_style_keeps_links_and_labels_within_their_caps() -> None:
    style = map_layout.STYLE
    assert style["link_alpha"] * style["link_zoom_cap"] <= style["link_pick_alpha"] <= 1
    assert style["link_width"] <= style["link_width_max"] <= style["link_pick_width"] + 0.5
    assert style["link_hover_alpha"] < style["link_pick_alpha"]
    assert 26 <= style["label_chars"] <= 30 and style["label_count"] >= 10
    assert 6 <= style["label_tail"] <= 8  # "… Manager (3)" and "… Manager (11)" stay apart


# -- timeline (issue 189) --------------------------------------------------------------------------


def _at(days_ago: float) -> int:
    return int((NOW - timedelta(days=days_ago)).timestamp())


def _timeline(*nodes: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = layout(_overview(list(nodes)), NOW)["timeline"]
    return found


def test_a_node_appears_when_it_was_created_between_the_first_record_and_now() -> None:
    first = {**_node("W-1", "W-1"), "created_at": _stamp(30)}
    later = {**_node("W-2", "W-2"), "created_at": _stamp(2)}
    found = _timeline(later, first)
    assert found["nodes"] == [_at(2), _at(30)]
    assert (found["start"], found["end"]) == (_at(30), _at(0))


def test_satellites_appear_with_their_revisions() -> None:
    """Four revisions: the first is the page itself, the other three one satellite each."""
    page = {**_node("W-1", "W-1"), "created_at": _stamp(9), "revs": 4}
    page["rev_times"] = [_stamp(1), _stamp(3), _stamp(6), _stamp(9)]
    assert _timeline(page)["satellites"] == [_at(6), _at(3), _at(1)]


def test_revisions_older_than_the_known_five_appear_with_the_page() -> None:
    """Nine revisions, eight after the first: three are unknown, so three satellites come with the
    page and the last two with the oldest known times — five by then, the cap."""
    page = {**_node("W-1", "W-1"), "created_at": _stamp(20), "revs": 9}
    page["rev_times"] = [_stamp(d) for d in (1, 2, 3, 4, 5)]
    assert _timeline(page)["satellites"] == [_at(20)] * 3 + [_at(5), _at(4)]


def test_odd_stamps_stay_within_the_timeline() -> None:
    """An unreadable stamp counts as the start, one after now as now, a revision never before
    its page."""
    page = {**_node("W-1", "W-1"), "created_at": _stamp(5), "revs": 3}
    page["rev_times"] = ["?", _stamp(8), _stamp(9)]
    found = _timeline(
        page,
        {**_node("W-2", "W-2"), "created_at": "not a time"},
        {**_node("W-3", "W-3"), "created_at": _stamp(-3)},
    )
    assert found["nodes"] == [_at(5), _at(5), _at(0)]
    assert found["satellites"] == [_at(5), _at(5)]


def test_an_empty_store_one_node_and_equal_stamps_have_a_timeline() -> None:
    empty = _timeline()
    assert empty == {"start": _at(0), "end": _at(0), "nodes": [], "satellites": []}
    one = _timeline({**_node("W-1", "W-1"), "created_at": _stamp(0)})
    assert one["start"] == one["end"] == one["nodes"][0]
    same = [{**_node(f"W-{n}", "W-1"), "created_at": _stamp(4)} for n in range(1, 6)]
    found = _timeline(*same)
    assert found["nodes"] == [found["start"]] * 5 and found["start"] < found["end"]


def test_a_full_store_has_one_time_per_satellite() -> None:
    nodes = [{**_node(f"W-{n}", "W-1"), "revs": 4, "rev_times": []} for n in range(1, 800)]
    found = layout(_overview(nodes), NOW)
    assert len(found["timeline"]["satellites"]) == len(found["satellites"]) == MAX_SATELLITES
