"""The memory map at `/map` and `/map/data` (SCR-003 · issue 163): the area list works without JS,
`?area=` narrows it, sensitive titles never show, the data is `graph.overview` as the viewer with
the layout beside it, and a 3,000-node store answers within the time budget. Synthetic names only.
"""

import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, ALL_TYPES, MEMBER, command, make_service
from starlette.testclient import TestClient
from test_capture_screen import _built, _sign_in
from test_graph_overview import _fill
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web import map_pages
from atrium.app.web.map_layout import SHELL_DOTS
from atrium.app.web.viewer import Viewer
from atrium.app.wiring import build_console
from atrium.core.contracts.records import Via
from atrium.core.domain.graph import MAX_LINKS, MAX_NODES
from atrium.core.i18n import Catalog
from atrium.core.service import Service, graph_reads

pytestmark = pytest.mark.integration
Client = Callable[[Viewer], TestClient]
BASE_URL = "https://atrium.example.com"
TIME_BUDGET_SECONDS = 0.5  # `/map/data` on 3,000 nodes (issue 163)
PAGE_BUDGET_SECONDS = 1.0  # `/map` drawn from the same answer, capped per area
PAGE_BYTES = 300_000  # `/map` on 3,000 nodes in ~1,000 areas (issue 163 review)
STATEMENT_BUDGET = 40  # SQL statements per request — the same for a small and a full store
# The shell's Review badge reads the newest agent commit's events once agent commits exist (the
# full store has them): one statement that is not the map's.
SHELL_SLACK = 1


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    found = make_service(tmp_path, enabled=(*ALL_TYPES, "page"), any_thread=True)
    yield found
    found.conn.close()


@pytest.fixture
def client(service: Service, catalog: Catalog) -> Iterator[Client]:
    made: list[TestClient] = []

    def make(viewer: Viewer) -> TestClient:
        routes = {t.name: f"/{t.route}" for t in service.active.types}
        auth = cookie_auth({v.id: v for v in (DANA, SAM)})
        console = build_console(
            synthetic_settings(type_routes=routes), catalog, auth, service=service
        )
        made.append(TestClient(console.app(), base_url=BASE_URL))
        made[-1].cookies.set(SESSION_COOKIE, viewer.id)
        return made[-1]

    yield make
    for each in made:
        each.close()


def _page(service: Service, title: str, parent: str | None = None, **fields: Any) -> str:
    args = {"title": title, "body": "Body", **fields}
    if parent is not None:
        args["parent"] = parent
    return str(service.apply(command("page.create", actor=MEMBER, args=args)).target)


def _task(service: Service, title: str) -> str:
    return str(service.apply(command("task.create", actor=MEMBER, title=title)).target)


def _area(html: str, title: str) -> str:
    """The list section whose heading starts with `title`."""
    found = re.search(rf"<h2 id=\"map-area-\d+\">{re.escape(title)}.*?</section>", html, re.S)
    assert found is not None, title
    return found.group(0)


@pytest.fixture
def garden(service: Service) -> dict[str, str]:
    """Two page trees and a loose task — three areas, with People (the two members) four."""
    ids = {"plans": _page(service, "Garden plans", summary="Beds and paths")}
    ids["roses"] = _page(service, "Rose bed", ids["plans"])
    ids["kitchen"] = _page(service, "Kitchen notes")
    ids["errand"] = _task(service, "Buy seed trays")
    return ids


# -- without JS ------------------------------------------------------------------------------------


def test_without_js_the_map_lists_every_area_with_links(
    client: Client, garden: dict[str, str]
) -> None:
    response = client(DANA).get("/map")
    html = response.text
    assert response.status_code == 200
    assert "<h1>Memory map</h1>" in html
    plans = _area(html, "Garden plans")
    assert f'href="/pages/{garden["roses"]}"' in plans and "Rose bed" in plans
    assert f'href="/pages/{garden["plans"]}"' in plans
    assert f'href="/tasks/{garden["errand"]}"' in _area(html, "Tasks")
    assert "Kitchen notes" in _area(html, "Kitchen notes")
    assert 'href="/map?area=' in html  # area buttons are plain links
    assert "6 memories · 4 areas · 6 changed in the last 24 hours" in html
    assert re.search(r'<script src="/static/map\.js\?v=\w+" defer></script>', html)
    assert 'role="img" aria-label="6 memories · 4 areas' in html
    assert '<div class="map-stage" hidden>' in html  # map.js shows it; no JS, no empty box


def test_an_area_button_narrows_the_list(client: Client, garden: dict[str, str]) -> None:
    html = client(DANA).get(f"/map?area={garden['plans']}").text
    assert "Rose bed" in html and "Kitchen notes" not in _list(html)
    assert f'data-area="{garden["plans"]}" aria-current="page"' in html


def test_an_unknown_area_shows_the_empty_state_not_an_error(
    client: Client, garden: dict[str, str]
) -> None:
    response = client(DANA).get("/map?area=W-999")
    assert response.status_code == 200
    assert "No such area" in response.text and 'data-node="' not in response.text


def test_sensitive_titles_are_never_shown(client: Client, service: Service) -> None:
    vault = _page(service, "Vault plans", summary="Hidden summary")
    _page(service, "Ledger notes", vault)
    service.apply(command("page.set_sensitive", actor=ADMIN, target=vault, sensitive=True))
    browser = client(DANA)
    for path in ("/map", f"/map?area={vault}", "/map/data"):
        text = browser.get(path).text
        assert "Vault" not in text and "Ledger" not in text and "Hidden summary" not in text
    html = browser.get("/map").text
    assert "Sensitive area" in html and "Sensitive item" in html


def test_a_long_area_is_capped_with_a_see_all_link(
    client: Client, service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(map_pages, "ITEMS_PER_AREA", 3)
    for n in range(5):
        _task(service, f"Errand {n}")
    root = _page(service, "Big tree")
    for n in range(4):
        _page(service, f"Leaf {n}", root)
    html = client(DANA).get("/map").text
    tasks, tree = _area(html, "Tasks"), _area(html, "Big tree")
    assert tasks.count('data-node="') == 3 and 'href="/tasks">See all</a>' in tasks
    assert tree.count('data-node="') == 3 and f'href="/map?area={root}">See all</a>' in tree
    assert "Errand 4" in tasks  # newest first
    whole = client(DANA).get(f"/map?area={root}").text
    assert _area(whole, "Big tree").count('data-node="') == 5
    monkeypatch.setattr(map_pages, "AREA_VIEW_CAP", 2)
    cut = client(DANA).get(f"/map?area={root}").text
    assert _area(cut, "Big tree").count('data-node="') == 2
    assert "This lists the newest 2; 3 more items of this area are on the map." in cut


def test_areas_past_the_buttons_sit_in_one_closed_list(
    client: Client, service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(map_pages, "TOP_AREAS", 2)
    monkeypatch.setattr(map_pages, "MORE_AREAS", 2)
    roots = [_page(service, f"Shelf {n}") for n in range(6)]
    html = client(DANA).get("/map").text
    buttons = html[html.index('class="map-chips"') : html.index("</ul>", html.index("map-chips"))]
    assert buttons.count("data-area=") == 2  # People (2) and one shelf
    start = html.index('<details class="map-more">')
    more = html[start : html.index("</details>", start)]
    assert "<summary>5 more areas</summary>" in more and more.count("data-area=") == 2
    assert "and 3 more" in more
    assert html.count('class="panel map-area"') == 2
    chosen = client(DANA).get(f"/map?area={roots[-1]}").text  # outside the buttons: still shown
    assert f'data-area="{roots[-1]}" aria-current="page"' in chosen
    assert f'data-map-area="{roots[-1]}"' in chosen  # the canvas dims the rest


def test_a_cut_answer_says_how_many_items_there_are(
    client: Client, garden: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(graph_reads, "MAX_NODES", 2)
    assert "6 items in all — the map shows the newest 2." in client(DANA).get("/map").text


def test_the_sidebar_has_map_in_every_locale(client: Client, garden: dict[str, str]) -> None:
    assert re.search(r'href="/map"[^>]*>.*?Map<', client(DANA).get("/").text, re.S)
    korean = client(SAM).get("/map").text
    assert "기억 지도" in korean and "지도" in korean


CONTROLS = {
    "en": (
        "Zoom in",
        "Zoom out",
        "Reset view",
        "Pause motion",
        "Labels",
        "Drag to turn",
        "arrows turn",
        "3-D map",
    ),
    "ko": (
        "확대",
        "축소",
        "처음 보기로",
        "움직임 멈춤",
        "제목 표시",
        "끌어서 돌리기",
        "화살표 돌리기",
        "3차원 지도",
    ),
}


@pytest.mark.parametrize(("viewer", "locale"), ((DANA, "en"), (SAM, "ko")))
def test_the_camera_controls_are_named_buttons_in_every_locale(
    client: Client, garden: dict[str, str], viewer: Viewer, locale: str
) -> None:
    """Issue 169 (review): one fixed name for the pause button with `aria-pressed`; the keys are
    on screen and read with the view; the canvas stays a plain image inside a focusable view.
    Issue 173: a "Labels" toggle, on by default, named the same way."""
    html = client(viewer).get("/map").text
    zoom_in, zoom_out, reset, pause, labels, hint, keys, role = CONTROLS[locale]
    assert f'data-map-zoom-in aria-label="{zoom_in}"' in html
    assert f'data-map-zoom-out aria-label="{zoom_out}"' in html
    assert f"data-map-reset>{reset}</button>" in html
    motion = re.search(r"<button [^>]*data-map-motion[^>]*>(.*?)</button>", html)
    assert motion is not None and 'aria-pressed="false"' in motion.group(0)
    assert re.sub(r'<span aria-hidden="true"[^>]*>.*?</span>', "", motion.group(1)).strip() == pause
    toggle = re.search(r"<button [^>]*data-map-labels[^>]*>(.*?)</button>", html)
    assert toggle is not None and 'aria-pressed="true"' in toggle.group(0)
    assert toggle.group(1).strip() == labels
    assert re.search(rf'id="map-controls-hint">{re.escape(hint)}', html)
    assert re.search(rf'id="map-controls-keys">[^<]*{re.escape(keys)}', html)
    view = re.search(r'<div class="map-view" [^>]*>', html)
    assert view is not None and 'tabindex="0"' in view.group(0) and 'role="group"' in view.group(0)
    assert f'aria-roledescription="{role}"' in view.group(0)
    assert 'aria-describedby="map-controls-hint map-controls-keys"' in view.group(0)
    canvas = re.search(r"<canvas [^>]*>", html)
    assert canvas is not None and 'role="img"' in canvas.group(0)
    assert "tabindex" not in canvas.group(0)
    start = html.index('<div class="map-stage" hidden>')
    stage = html[start : html.index("<nav", start)]
    assert stage.count("<button") == 6 and 'type="button"' in stage  # no form, nothing written


TIMELINE = {
    "en": ("Timeline", "Replay", "Show the map as of", "now", "Changed by an agent"),
    "ko": ("시간 흐름", "다시 보기", "지도를 볼 시점", "지금", "에이전트가 바꿈"),
}


@pytest.mark.parametrize(("viewer", "locale"), ((DANA, "en"), (SAM, "ko")))
def test_the_replay_controls_are_native_named_and_hidden_without_js(
    client: Client, garden: dict[str, str], viewer: Viewer, locale: str
) -> None:
    """Issue 189: a `<button>` and an `<input type="range">` inside the stage only `map.js` shows;
    the side panel has a row for an agent's change, hidden until a dot has one."""
    html = client(viewer).get("/map").text
    group, replay, playhead, now, agent = TIMELINE[locale]
    start = html.index('<div class="map-stage" hidden>')
    stage = html[start : html.index("<nav", start)]
    assert html.count("data-map-replay ") == stage.count("data-map-replay ") == 1
    assert html.count('type="range"') == stage.count('type="range"') == 1
    assert re.search(rf'aria-label="{group}" data-map-timeline data-now="{now}"', stage)
    button = re.search(r"<button [^>]*data-map-replay [^>]*>(.*?)</button>", stage)
    assert button is not None and 'aria-pressed="false"' in button.group(0)
    name = re.sub(r'<span aria-hidden="true"[^>]*>.*?</span>', "", button.group(1)).strip()
    assert name == replay
    slider = re.search(r'<input type="range"[^>]*>', stage)
    assert slider is not None and f'aria-label="{playhead}"' in slider.group(0)
    ends = re.search(r'min="0" max="(\d+)" step="1" value="(\d+)"', slider.group(0))
    assert ends is not None and ends.group(1) == ends.group(2)  # it starts at the present
    assert f"<dt data-agent-row hidden>{agent}</dt>" in html


def test_map_data_carries_a_timeline_for_every_store(client: Client, service: Service) -> None:
    root = _page(service, "Growing page")
    layout = client(DANA).get("/map/data").json()["layout"]
    line = layout["timeline"]
    assert len(line["nodes"]) == len(layout["points"])
    assert len(line["satellites"]) == len(layout["satellites"])
    assert line["start"] == min(line["nodes"]) and max(line["nodes"]) <= line["end"], root


def test_the_fresh_tier_is_the_summary_lines_24_hours(
    client: Client, garden: dict[str, str]
) -> None:
    browser = client(DANA)
    layout = browser.get("/map/data").json()["layout"]
    assert len(layout["fresh"]) == len(layout["points"]) and set(layout["fresh"]) <= {0, 1}
    recent = sum(layout["fresh"])
    assert f"{recent} changed in the last 24 hours" in browser.get("/map").text


def test_a_small_map_invites_a_note_only_with_an_inbox(tmp_path: Path) -> None:
    for inbox in (None, "W-1"):
        built = _built(tmp_path / str(inbox), inbox)
        try:
            with TestClient(built.console.app(), base_url=BASE_URL) as browser:
                _sign_in(browser, "/map")
                html = browser.get("/map").text
                assert ("Leave a note and it lights up here." in html) is (inbox is not None)
                assert ('<a href="/capture">Quick note</a>' in html) is (inbox is not None)
        finally:
            built.service.conn.close()


def _list(html: str) -> str:
    start = html.find("data-map-list")
    return html[start:] if start >= 0 else ""


# -- /map/data -------------------------------------------------------------------------------------


def test_map_data_is_the_viewers_overview_with_the_layout_beside_it(
    client: Client, service: Service, garden: dict[str, str]
) -> None:
    response = client(DANA).get("/map/data")
    answer = response.json()
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    layout = answer.pop("layout")
    assert answer == service.read(DANA.id, Via.WEB, "graph.overview", {})
    assert len(layout["points"]) == len(answer["nodes"]) == len(layout["glow"])
    assert len(layout["shell"]) == SHELL_DOTS
    assert client(DANA).get("/map/data").json()["layout"]["points"] == layout["points"]


def test_map_data_needs_a_session_like_every_other_screen(client: Client) -> None:
    stranger = client(DANA)
    stranger.cookies.clear()
    response = stranger.get("/map/data")
    assert response.status_code == 401 and "Sign in required" in response.text


def test_without_the_service_the_map_routes_answer_404_and_no_menu(catalog: Catalog) -> None:
    auth = cookie_auth({DANA.id: DANA})
    with TestClient(build_console(synthetic_settings(), catalog, auth).app()) as browser:
        browser.cookies.set(SESSION_COOKIE, DANA.id)
        assert browser.get("/map").status_code == 404
        assert browser.get("/map/data").status_code == 404
        assert 'href="/map"' not in browser.get("/").text


def test_the_canvas_script_makes_one_request() -> None:
    script = (Path(__file__).resolve().parent.parent / "atrium/app/web/static/map.js").read_text()
    assert script.count("fetch(") == 1 and "XMLHttpRequest" not in script
    assert "requestAnimationFrame" in script and "setInterval" not in script


def _function(script: str, name: str) -> str:
    start = script.index(f"function {name}(")
    return script[start : script.index("\n  }\n", start)]


def test_the_canvas_script_honours_the_motion_rules() -> None:
    """Issue 169: idle motion stops under reduced motion, in a hidden tab, off-screen and when
    paused; a plain wheel scrolls the page; one finger is the page's (checked by hand in a browser
    as well — there is no JS test tooling)."""
    script = (Path(__file__).resolve().parent.parent / "atrium/app/web/static/map.js").read_text()
    assert "prefers-reduced-motion: reduce" in script and "visibilitychange" in script
    assert "IntersectionObserver" in script and "document.hidden" in script
    assert "!(event.ctrlKey || event.metaKey)) { return; }" in script  # the wheel zooms only so
    assert "event.touches.length !== 2" in script
    assert "localStorage" not in script and "method:" not in script  # reads only, nothing kept
    assert "DRIFT_YAW / camera.zoom" in script  # the same few pixels on screen at any zoom
    # Issue 173: a picked dot drifts with the rest (its ring and title follow it); the titles are
    # chosen again only when the camera, the pick, the focus or the toggle changes — not the drift.
    assert "clock += step * pace;" in script and "if (picked < 0) { clock" not in script
    # After five minutes without input anywhere on the page the idle motion comes to rest.
    assert "REST_AFTER_MS = 300000" in script and "!resting(now)" in script
    assert "placement() !== placedFor" in script and "drift()" not in _function(script, "placement")
    assert '"lostpointercapture", release' in script and "event.buttons === 0" in script
    css = (Path(__file__).resolve().parent.parent / "atrium/app/web/static/map.css").read_text()
    assert "touch-action: pan-x pan-y" in css


def test_the_canvas_script_replays_by_leaving_out_what_was_not_there_yet() -> None:
    """Issue 189: at the present nothing is left out; a replay holds the idle motion, waits
    off-screen, stops with the pause button and jumps to the end under reduced motion; rings show
    only at the present and breathe on the twinkle's clock."""
    script = (Path(__file__).resolve().parent.parent / "atrium/app/web/static/map.js").read_text()
    assert "moment === null || data.layout.timeline.nodes[index] <= moment" in script
    assert "moment = progress === 1 ? null" in script
    drawn = ("drawLinks", "drawTies", "drawEnds", "drawNodes", "drawPick", "drawLabels", "nearest")
    for name in drawn:
        assert "born(" in _function(script, name), name
    assert "moonBorn(" in _function(script, "drawMoons")
    assert "!playing" in _function(script, "idling")
    assert "playing && onScreen" in _function(script, "schedule")
    assert "if (still()) { seek(1); return; }" in _function(script, "replay")
    assert "paused = playing || !paused;\n    if (playing) { play(false); }" in script
    # A picked dot that had not appeared yet: its pulse ends (else frames never stop), and the
    # camera does not go to the empty spot.
    assert "if (!born(picked)) { pulse = null; return; }" in _function(script, "drawPick")
    assert "if (!born(index)) { touched(); wake(); return; }" in _function(script, "towards")
    rings = _function(script, "drawAgents")
    assert "if (moment !== null) { return; }" in rings
    assert "still() ? 0" in rings and "shimmer" in rings
    assert "moment" not in _function(script, "placement")  # a replay never re-chooses the titles


# -- time budget -----------------------------------------------------------------------------------


def _statements(service: Service, browser: TestClient, path: str) -> tuple[int, Any]:
    """SQL statements one request runs, and its response."""
    seen: list[str] = []
    service.conn.set_trace_callback(seen.append)
    try:
        response = browser.get(path)
    finally:
        service.conn.set_trace_callback(None)
    return len(seen), response


def test_three_thousand_nodes_answer_within_the_time_budget(
    client: Client, service: Service
) -> None:
    _fill(service, pages=MAX_NODES - 2, links=MAX_LINKS)
    browser = client(DANA)
    browser.get("/map/data")  # warm the page cache once
    started = time.perf_counter()
    data = browser.get("/map/data")
    elapsed = time.perf_counter() - started
    assert len(data.json()["layout"]["points"]) == MAX_NODES
    assert elapsed <= TIME_BUDGET_SECONDS, f"/map/data {elapsed:.3f}s"
    started = time.perf_counter()
    page = browser.get("/map")
    elapsed = time.perf_counter() - started
    assert page.status_code == 200
    assert elapsed <= PAGE_BUDGET_SECONDS, f"/map {elapsed:.3f}s"


def test_the_map_reads_a_fixed_number_of_statements_whatever_the_store(
    client: Client, service: Service
) -> None:
    browser = client(DANA)
    _page(service, "Seed")
    small = {path: _statements(service, browser, path)[0] for path in ("/map", "/map/data")}
    _fill(service, pages=MAX_NODES - 2, links=MAX_LINKS)
    for path, before in small.items():
        count, response = _statements(service, browser, path)
        assert response.status_code == 200
        assert before <= count <= before + SHELL_SLACK, f"{path}: {before} → {count}"
        assert count <= STATEMENT_BUDGET


def test_the_page_stays_small_on_a_store_of_a_thousand_areas(
    client: Client, service: Service
) -> None:
    _fill(service, pages=MAX_NODES - 2, links=MAX_LINKS)
    browser = client(DANA)
    areas = len(browser.get("/map/data").json()["areas"])
    html = browser.get("/map").text
    assert areas > 900  # the synthetic tree makes about a thousand top pages
    assert len(html.encode("utf-8")) <= PAGE_BYTES, f"{len(html.encode('utf-8'))} bytes"
    buttons = html[html.index('class="map-chips"') : html.index("</ul>", html.index("map-chips"))]
    assert buttons.count("data-area=") == map_pages.TOP_AREAS
    assert html.count('class="panel map-area"') == map_pages.TOP_AREAS
