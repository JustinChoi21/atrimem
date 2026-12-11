"""Where every dot of the memory map sits (SCR-003 · issues 163, 169) — computed here, on the
server, so "the same data gives the same picture" is a Python test and `map.js` only draws and
turns the camera (no JS toolchain).

The picture is a brain in a fixed box: x from the front (-1) to the back (+1), y from the top (-1)
down (+1), z across, left (-) to right (+). Every number comes from `SEED`; nothing depends on the
time of day or on Python's `hash` (salted per process), so two servers draw the same brain.

- **Model** (issue 169): two hemispheres with flat inner walls and a shallow gap between them
  (`HALF_GAP`), lower at the front and the back than in the middle, where the temporal lobe hangs;
  each split into its four lobes (`_lobe`). Below the back, a cerebellum with a cleft above it, and
  a brain stem running down from under the middle. `REGIONS` are those ten parts.
- **Slots**: `TOTAL_SLOTS` candidate points, shared out by part (`_PART_SHARES`), drawn biased
  towards the surface (the cortex — `_depth`), so a turning cloud shows form; a region's capacity
  is how many of its part's points fall in it, so capacities always sum to `TOTAL_SLOTS`.
- **Shell**: `SHELL_DOTS` faint dots on the surface itself, the same for every answer, so a new
  workspace still shows a brain — they trace the gap between the hemispheres, the cleft above the
  cerebellum and the lateral fissure.
- **Areas → regions** (weighted rendezvous hashing, issue 169): each area ranks the regions by
  `capacity / -ln(u)`, `u` a hash of (area key, region name), and takes its first; when that region
  has no free slot, the rest of its nodes (in id order) spill to its next-ranked region. Areas are
  seated in key order, never by size, so adding or removing a node in one area changes no other
  area's region unless a region overflows, and equal areas do not reshuffle.
- **Nodes**: within its region a node is seated, in id order, at the slot `crc32(id)` points to,
  probing forward to the next free one — a new or removed node moves at most the few later
  neighbours whose probe ran through its slot.
- **Recency**: `fresh` marks a node changed in the last `FRESH_HOURS` (the summary line's number);
  `glow` spreads the rest by age on a log scale over `AGE_SPAN_DAYS` (1 = now), so items 1-14
  days old still differ.
- **Satellites**: a page with `revs` revisions gets `min(revs - 1, SATELLITES_PER_PAGE)` small dots
  around it, newest pages first, at most `MAX_SATELLITES` in all.
- **Lines**: only links whose two ends sit in different regions. Past `MANY_LINKS` of them, only
  those touching one of the `HUBS` nodes with the most links stay.
- **Rank** (issue 173): which dots the map titles first — by link count, then the most recently
  changed; equal on both shares a rank (dense, 0 = first), and `map.js` lets the nearer dot win.
- **Timeline** (issue 189): when each node and each satellite appears in a replay, in whole seconds
  since 1970 (`timeline`). It moves nothing: the replay only leaves out what was not there yet.

The answer is `layout(overview, now)` — lists parallel to the overview's `nodes`, by index.
"""

import hashlib
import math
import random
import zlib
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache
from typing import Any

from atrium.app.web.entity_display import parse_utc
from atrium.core.domain.graph import MAX_NODES, id_order

SEED = 20261130
SHELL_DOTS = 2600
TOTAL_SLOTS = 8192  # 2.7 times MAX_NODES: regions stay well under full at the cap
MAX_SATELLITES = 2000
SATELLITES_PER_PAGE = 5
SATELLITE_RADIUS = 0.02
HUBS = 200
MANY_LINKS = 400
FRESH_HOURS = 24  # "changed in the last 24 hours" — the summary line's number, a tier of its own
FRESH = timedelta(hours=FRESH_HOURS)
AGE_SPAN_DAYS = 90.0  # glow falls on a log scale from 1 (now) to 0 at this age
SECONDS_PER_DAY = 86400.0
DIGITS = 3  # coordinates are rounded to a thousandth of the box — a fraction of a pixel
_SEED_STEP = 7919  # a prime: each part and the shell draw from their own stream

# The model, in box units. A hemisphere is an ellipsoid whose inner side is pressed flat against
# the middle plane, `HALF_GAP` away from it.
HALF_GAP = 0.05
CEREBRUM_CENTRE = (0.0, -0.08)  # x, y; z is ± per hemisphere
CEREBRUM_RADII = (0.98, 0.56, 0.47)
HEMISPHERE_OFFSET = 0.27  # the ellipsoid's centre sits this far out from the gap
MEDIAL_SQUEEZE = 0.12  # what crosses the middle plane is folded back into this thin a layer
CEREBELLUM_CENTRE = (0.60, 0.47, 0.0)
CEREBELLUM_RADII = (0.33, 0.17, 0.64)
STEM_TOP = (0.15, 0.18)
STEM_BOTTOM = (0.29, 0.92)
STEM_RADII = (0.085, 0.10)  # front-back and across
SURFACE_INNER = 0.7  # real slots lie between 70% and 100% of the radius, most near the surface
SHELL_INNER = 0.96  # shell dots lie on the outer 4%
FISSURE_WIDTH = 0.022  # half-width of the lateral fissure the shell leaves open
MEDIAL_SHELL_KEEP = 0.5  # share of the shell dots kept on the flat inner walls

# How `map.js` draws (sent as `layout.style`, so tests/test_web_design.py checks the colours as
# composited): a real dot is drawn additively ("lighter") at alpha `node_alpha` + (1 - node_alpha)
# * glow * depth * twinkle — never under `node_alpha` — and radius `node_radius` +
# `node_radius_glow` * glow, scaled by perspective; a fresh dot takes `--map-recent` at
# `fresh_alpha` with a halo of fixed size. A shell dot is a square of at most `shell_size` at at
# most `shell_alpha` (on the outline, near — less facing the eye or far), drawn over, never
# twinkling — dimmer and smaller than the dimmest real dot. `depth_far` is the factor at the far
# side of the brain; `twinkle` the share of a real dot's light above the floor that slowly comes
# and goes.
#
# Links (issue 173) are drawn over at `link_alpha` * (`link_far` far … 1 near) * zoom ** `link_zoom`
# (at most `link_zoom_cap`), `link_width` wide growing with the square root of the zoom up to
# `link_width_max`. The picked dot's own links take `--map-ring` at `link_pick_alpha`, the hovered
# dot's at `link_hover_alpha`, and the dots at the picked links' far ends get a ring at
# `link_end_alpha`. Labels: about `label_count` titles at zoom 1 (fewer on a phone-wide canvas),
# the budget growing with zoom ** `label_zoom`; a longer title is cut to `label_chars` characters
# keeping its last `label_tail` (start … end); `label_size` pixels, over a `label_outline`-pixel
# outline of `--map-bg`.
#
# Agent rings (issue 189): a node with `agent_at` gets a ring of `agent_arcs` separate arcs in
# `--map-agent`, `agent_width` wide at `agent_alpha` drawn over — broken and wider, where the picked
# dot's ring is one thin whole circle. It sits `agent_gap` pixels off the dot's edge and breathes
# outwards by up to `agent_pulse` pixels; its light never changes.
STYLE: dict[str, float] = {
    "node_alpha": 0.55,
    "node_radius": 1.6,
    "node_radius_glow": 1.4,
    "fresh_alpha": 1.0,
    "fresh_radius": 3.2,
    "halo_alpha": 0.22,
    "shell_alpha": 0.48,
    "shell_size": 1.7,
    "satellite_alpha": 0.3,
    "satellite_size": 1.2,
    "link_alpha": 0.3,
    "link_far": 0.35,
    "link_zoom": 0.5,
    "link_zoom_cap": 2.0,
    "link_width": 0.8,
    "link_width_max": 1.6,
    "link_pick_alpha": 0.9,
    "link_pick_width": 1.4,
    "link_hover_alpha": 0.5,
    "link_end_alpha": 0.7,
    "label_count": 12,
    "label_zoom": 1.25,
    "label_chars": 28,
    "label_tail": 7,
    "label_size": 12,
    "label_outline": 3,
    "agent_alpha": 0.9,
    "agent_width": 2,
    "agent_arcs": 3,
    "agent_gap": 3.5,
    "agent_pulse": 2.5,
    "depth_far": 0.2,
    "twinkle": 0.25,
    "dim": 0.18,  # alpha factor for dots outside the area in focus — dimmed, not hidden
}

Point = tuple[float, float, float]
LEFT, RIGHT = -1, 1


@dataclass(frozen=True, slots=True)
class Region:
    name: str
    part: str  # "cerebrum", "cerebellum" or "stem" — which part's points it takes


LOBES = ("frontal", "parietal", "temporal", "occipital")
REGIONS: tuple[Region, ...] = (
    *(Region(f"{lobe}_{side}", "cerebrum") for lobe in LOBES for side in ("left", "right")),
    Region("cerebellum", "cerebellum"),
    Region("brain_stem", "stem"),
)
_INDEX = {r.name: i for i, r in enumerate(REGIONS)}
_PART_SHARES = {"cerebrum": 0.84, "cerebellum": 0.12, "stem": 0.04}  # of TOTAL_SLOTS


# -- the model -------------------------------------------------------------------------------------


def _direction(rng: random.Random) -> Point:
    while True:
        x, y, z = rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1)
        norm = math.sqrt(x * x + y * y + z * z)
        if norm > 1e-9:
            return (x / norm, y / norm, z / norm)


def _depth(rng: random.Random, inner: float) -> float:
    """A fraction of the radius between `inner` and 1, most of them near 1 — the cortex."""
    return 1.0 - (1.0 - inner) * rng.random() ** 2


def _underside(x: float) -> float:
    """How far down the cerebrum reaches at `x`, as a share of its radius: flat under the front
    and the back (room for the cerebellum), lowest in the middle, where the temporal lobe hangs."""
    return 0.5 + 0.45 * math.exp(-(((x + 0.05) / 0.42) ** 2))


def _breadth(x: float) -> float:
    """Narrower at the front than across the back."""
    return 0.86 + 0.14 * math.exp(-(((x - 0.25) / 0.6) ** 2))


def _cerebrum(rng: random.Random, side: int, inner: float) -> Point:
    """A point of one hemisphere."""
    dx, dy, dz = _direction(rng)
    s = _depth(rng, inner)
    (cx, cy), (rx, ry, rz) = CEREBRUM_CENTRE, CEREBRUM_RADII
    x = cx + dx * s * rx
    y = cy + dy * s * ry * (_underside(x) if dy > 0 else 1.0)
    across = HEMISPHERE_OFFSET + dz * s * rz * _breadth(x)  # from the gap, outwards
    if across < 0:  # folded back: the inner wall is flat
        across = -across * MEDIAL_SQUEEZE
    return (x, y, side * (HALF_GAP + across))


def _cerebellum(rng: random.Random, inner: float) -> Point:
    dx, dy, dz = _direction(rng)
    s = _depth(rng, inner)
    (cx, cy, cz), (rx, ry, rz) = CEREBELLUM_CENTRE, CEREBELLUM_RADII
    return (cx + dx * s * rx, cy + dy * s * ry * (0.8 if dy < 0 else 1.0), cz + dz * s * rz)


def _stem(rng: random.Random, inner: float) -> Point:
    t = rng.random()
    angle = rng.uniform(0, math.tau)
    s = _depth(rng, inner)
    x = STEM_TOP[0] + (STEM_BOTTOM[0] - STEM_TOP[0]) * t
    y = STEM_TOP[1] + (STEM_BOTTOM[1] - STEM_TOP[1]) * t
    taper = 1.0 - 0.25 * t
    return (x + math.cos(angle) * s * STEM_RADII[0] * taper, y, math.sin(angle) * s * STEM_RADII[1])


def _lobe(point: Point) -> str:
    """Which lobe a cerebrum point lies in, from the side: the lateral fissure rises towards the
    back, the central sulcus leans forward as it goes down, and the occipital pole is the back."""
    x, y, _ = point
    if x > 0.5 + 0.12 * y:
        return "occipital"
    if y > _fissure(x) and x > -0.72:
        return "temporal"
    if x < -0.02 - 0.32 * (y + 0.64):
        return "frontal"
    return "parietal"


def _fissure(x: float) -> float:
    """The lateral fissure's height at `x` (y grows downwards)."""
    return 0.12 - 0.26 * (x + 0.45)


def _region_of(part: str, point: Point) -> int:
    if part != "cerebrum":
        return _INDEX["cerebellum" if part == "cerebellum" else "brain_stem"]
    return _INDEX[f"{_lobe(point)}_{'left' if point[2] < 0 else 'right'}"]


def _part_points(part: str, rng: random.Random, inner: float) -> Callable[[], Point]:
    if part == "cerebrum":
        return lambda: _cerebrum(rng, LEFT if rng.random() < 0.5 else RIGHT, inner)
    if part == "cerebellum":
        return lambda: _cerebellum(rng, inner)
    return lambda: _stem(rng, inner)


def _part_counts(total: int) -> dict[str, int]:
    counts = {part: int(total * share) for part, share in _PART_SHARES.items()}
    counts["cerebrum"] += total - sum(counts.values())
    return counts


@cache
def _slots() -> tuple[tuple[Point, ...], ...]:
    """Every region's candidate slots, from the seed — the same on every call."""
    found: list[list[Point]] = [[] for _ in REGIONS]
    for step, (part, count) in enumerate(_part_counts(TOTAL_SLOTS).items(), 1):
        draw = _part_points(part, random.Random(SEED + _SEED_STEP * step), SURFACE_INNER)
        for _ in range(count):
            point = draw()
            found[_region_of(part, point)].append(point)
    return tuple(tuple(points) for points in found)


def capacities() -> tuple[int, ...]:
    """Slots per region — how many of its part's points fell in it; they sum to `TOTAL_SLOTS`."""
    return tuple(len(points) for points in _slots())


def region_slots(index: int) -> tuple[Point, ...]:
    return _slots()[index]


def _round(point: Point) -> list[float]:
    return [round(v, DIGITS) for v in point]


def _shell_keeps(part: str, point: Point, rng: random.Random) -> bool:
    """Leave the lateral fissure open and thin out the flat inner walls, so both read as clefts."""
    if part != "cerebrum":
        return True
    x, y, z = point
    if abs(z) < HALF_GAP + 0.03:
        return rng.random() < MEDIAL_SHELL_KEEP
    lateral = abs(z) > HALF_GAP + HEMISPHERE_OFFSET
    return not (lateral and -0.62 < x < 0.42 and abs(y - _fissure(x)) < FISSURE_WIDTH)


@cache
def shell() -> tuple[tuple[float, ...], ...]:
    """`SHELL_DOTS` decorative dots on the surface, shared out by part, rounded."""
    rng = random.Random(SEED)
    dots: list[tuple[float, ...]] = []
    for part, count in _part_counts(SHELL_DOTS).items():
        draw = _part_points(part, rng, SHELL_INNER)
        kept = 0
        while kept < count:
            point = draw()
            if _shell_keeps(part, point, rng):
                dots.append(tuple(_round(point)))
                kept += 1
    return tuple(dots)


# -- areas → regions → slots -----------------------------------------------------------------------


def _unit(key: str, region: str) -> float:
    """A uniform number strictly between 0 and 1 from (area key, region name) — stable across
    processes."""
    digest = hashlib.blake2b(f"{key}\x00{region}".encode(), digest_size=8).digest()
    return open_unit(int.from_bytes(digest, "big"))


def open_unit(n: int) -> float:
    """A 64-bit integer as a float strictly inside (0, 1): its top 52 bits, centred in their step.
    A float carries 53 bits, so `(n + 0.5) / 2**64` — and even `((n >> 11) + 0.5) / 2**53` —
    round the largest integers to 1.0, where `-ln(u)` is 0."""
    return ((n >> 12) + 0.5) / 2**52


def ranking(key: str) -> list[int]:
    """The regions in the order area `key` prefers them: weighted rendezvous hashing, each region
    weighted by its capacity (highest `capacity / -ln(u)` first)."""
    caps = capacities()
    score = [caps[i] / -math.log(_unit(key, r.name)) for i, r in enumerate(REGIONS)]
    return sorted(range(len(REGIONS)), key=lambda i: -score[i])


def place_areas(counts: Mapping[str, int]) -> dict[str, list[tuple[int, int]]]:
    """Area key → `(region, nodes)` parts: in key order, each area into its first-ranked region,
    spilling what does not fit into its next-ranked ones."""
    free = list(capacities())
    parts: dict[str, list[tuple[int, int]]] = {}
    for key in sorted(counts):
        left = counts[key]
        for region in ranking(key):
            if left == 0:
                break
            taken = min(left, free[region])
            if taken:
                parts.setdefault(key, []).append((region, taken))
                free[region] -= taken
                left -= taken
    return parts


def node_regions(nodes: Sequence[Mapping[str, object]]) -> dict[str, int]:
    """Node id → region: each area's nodes in id order fill its parts in turn."""
    by_area: dict[str, list[str]] = {}
    for node in nodes:
        by_area.setdefault(str(node["area"]), []).append(str(node["id"]))
    parts = place_areas({key: len(ids) for key, ids in by_area.items()})
    regions: dict[str, int] = {}
    for key, ids in by_area.items():
        ordered = iter(sorted(ids, key=id_order))
        for region, size in parts.get(key, []):
            for _ in range(size):
                regions[next(ordered)] = region
    return regions


def _slot_of(node_id: str, capacity: int) -> int:
    return zlib.crc32(node_id.encode("utf-8")) % capacity


def seat(regions_of: Mapping[str, int]) -> dict[str, Point]:
    """Node id → its point: in id order, the slot its hash names or the next free one."""
    taken: list[set[int]] = [set() for _ in REGIONS]
    caps = capacities()
    seated: dict[str, Point] = {}
    for node_id in sorted(regions_of, key=id_order):
        region = regions_of[node_id]
        if len(taken[region]) >= caps[region]:
            raise ValueError(f"region {region} is full")  # place_areas never overfills one
        slot = _slot_of(node_id, caps[region])
        while slot in taken[region]:
            slot = (slot + 1) % caps[region]
        taken[region].add(slot)
        seated[node_id] = region_slots(region)[slot]
    return seated


# -- recency · satellites · lines ------------------------------------------------------------------


def _age_days(updated_at: str, now: datetime) -> float | None:
    moment = parse_utc(updated_at)
    if moment is None:
        return None
    return max(0.0, (now - moment).total_seconds() / SECONDS_PER_DAY)


def glow(updated_at: str, now: datetime) -> float:
    """1 when changed now, falling on a log scale to 0 at `AGE_SPAN_DAYS`; 0 when it does not
    parse. On a log scale a day and two weeks are far apart, so a young workspace still varies."""
    days = _age_days(updated_at, now)
    if days is None:
        return 0.0
    share = math.log1p(days) / math.log1p(AGE_SPAN_DAYS)
    return round(max(0.0, 1.0 - share), DIGITS)


def fresh(updated_at: str, now: datetime) -> int:
    """1 when changed within `FRESH_HOURS` — the tier the summary line counts."""
    days = _age_days(updated_at, now)
    return int(days is not None and days * SECONDS_PER_DAY <= FRESH.total_seconds())


def satellites(nodes: Sequence[Mapping[str, object]], points: Sequence[Point]) -> list[list[float]]:
    """`[node index, x, y, z]` — `min(revs - 1, 5)` around each page in answer order (newest
    first), at most `MAX_SATELLITES` in all."""
    found: list[list[float]] = []
    for index, node in enumerate(nodes):
        revs = node.get("revs")
        if not isinstance(revs, int) or revs < 2:
            continue
        count = min(revs - 1, SATELLITES_PER_PAGE)
        phase = math.tau * zlib.crc32(str(node["id"]).encode("utf-8")) / 2**32
        x, y, z = points[index]
        for n in range(count):
            if len(found) == MAX_SATELLITES:
                return found
            angle = phase + math.tau * n / count
            dx, dy = math.cos(angle) * SATELLITE_RADIUS, math.sin(angle) * SATELLITE_RADIUS
            found.append([index, *_round((x + dx, y + dy, z))])
    return found


def _seconds(stamp: object) -> int | None:
    moment = parse_utc(str(stamp))
    return None if moment is None else math.floor(moment.timestamp())


def _moon_times(node: Mapping[str, object], count: int, born: int, end: int) -> list[int]:
    """When each of a page's `count` satellites appears: one per revision after the first, oldest
    first. `rev_times` holds only the newest few — the older ones appear with the page."""
    revs, stamps = node.get("revs"), node.get("rev_times")
    extra = revs - 1 if isinstance(revs, int) else 0
    known = [_seconds(s) for s in stamps[:extra]] if isinstance(stamps, list) else []
    later = sorted(min(end, max(born, born if s is None else s)) for s in known)
    return ([born] * (extra - len(later)) + later)[:count]


def timeline(
    nodes: Sequence[Mapping[str, object]], moons: Sequence[Sequence[float]], now: datetime
) -> dict[str, Any]:
    """The replay's clock: `start` (the first record) and `end` (now), and when each node
    (`created_at`) and each of `moons` appears — always within the two. A stamp that does not parse
    counts as the start, one after now as now; an empty store starts and ends now."""
    end = math.floor(now.timestamp())
    made = [_seconds(n.get("created_at", "")) for n in nodes]
    start = min((min(s, end) for s in made if s is not None), default=end)
    born = [start if s is None else min(s, end) for s in made]
    counts = Counter(int(moon[0]) for moon in moons)  # `moons` is grouped by node, in node order
    times = [t for i, count in counts.items() for t in _moon_times(nodes[i], count, born[i], end)]
    return {"start": start, "end": end, "nodes": born, "satellites": times}


def lines(
    links: Sequence[Mapping[str, object]], index_of: Mapping[str, int], region_of: Sequence[int]
) -> tuple[list[list[int]], list[int]]:
    """The links to draw as `[from index, to index]` and every node's link count."""
    degree: Counter[int] = Counter()
    across: list[tuple[int, int]] = []
    for link in links:
        start, end = index_of.get(str(link["from"])), index_of.get(str(link["to"]))
        if start is None or end is None:
            continue
        degree[start] += 1
        degree[end] += 1
        if region_of[start] != region_of[end]:
            across.append((start, end))
    if len(across) > MANY_LINKS:
        hubs = set(sorted(degree, key=lambda i: (-degree[i], i))[:HUBS])
        across = [(a, b) for a, b in across if a in hubs or b in hubs]
    return [[a, b] for a, b in across], [degree[i] for i in range(len(region_of))]


def ranks(nodes: Sequence[Mapping[str, object]], degree: Sequence[int]) -> list[int]:
    """Each node's place in title order — most links first, then the most recently changed (a
    stamp that does not parse counts as oldest). Nodes equal on both share a place (dense rank)."""
    keys = []
    for node, count in zip(nodes, degree, strict=True):
        moment = parse_utc(str(node.get("updated_at", "")))
        keys.append((-count, -(moment.timestamp() if moment else -math.inf)))
    places = {key: place for place, key in enumerate(sorted(set(keys)))}
    return [places[key] for key in keys]


def layout(overview: Mapping[str, object], now: datetime) -> dict[str, Any]:
    """The coordinates beside a `graph.overview` answer — see the module docstring."""
    nodes = [n for n in _rows(overview.get("nodes")) if "id" in n][:MAX_NODES]
    regions = node_regions(nodes)
    region_of = [regions[str(n["id"])] for n in nodes]
    seated = seat(regions)
    points = [seated[str(n["id"])] for n in nodes]
    moons = satellites(nodes, points)
    index_of = {str(n["id"]): i for i, n in enumerate(nodes)}
    drawn, degree = lines(_rows(overview.get("links")), index_of, region_of)
    members: list[list[str]] = [[] for _ in REGIONS]
    for node, region in zip(nodes, region_of, strict=True):
        if str(node["area"]) not in members[region]:
            members[region].append(str(node["area"]))
    return {
        "seed": SEED,
        "style": STYLE,
        "regions": [{"name": r.name, "areas": members[i]} for i, r in enumerate(REGIONS)],
        "shell": [list(dot) for dot in shell()],
        "points": [_round(p) for p in points],
        "region": region_of,
        "glow": [glow(str(n["updated_at"]), now) for n in nodes],
        "fresh": [fresh(str(n["updated_at"]), now) for n in nodes],
        "degree": degree,
        "rank": ranks(nodes, degree),
        "satellites": moons,
        "links": drawn,
        "timeline": timeline(nodes, moons, now),
    }


def _rows(value: object) -> list[Mapping[str, object]]:
    return [row for row in value if isinstance(row, Mapping)] if isinstance(value, list) else []
