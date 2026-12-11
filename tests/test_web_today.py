"""Today at `/` (SCR-001 · issue 158): handed to me, today's tasks, agent changes since yesterday,
recent pages, the quick note and the Review count — all from existing reads, as the viewer.
Every name here is synthetic (REQ-001).
"""

import re
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from service_samples import ADMIN, ALL_TYPES, MEMBER, command, make_service
from starlette.testclient import TestClient
from test_capture_screen import _built, _form_csrf, _sign_in
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.entity_display import parse_utc
from atrium.app.web.today_pages import AGENT_LIMIT, group_commits, since_yesterday
from atrium.app.web.viewer import Viewer
from atrium.app.wiring import build_console
from atrium.core.contracts.records import Via
from atrium.core.i18n import Catalog
from atrium.core.service import Service

Client = Callable[[Viewer], TestClient]
BASE_URL = "https://atrium.example.com"
WEB = Path(__file__).resolve().parent.parent / "atrium" / "app" / "web"
BUDGET_RUNS = 20
BUDGET_P95_SECONDS = 0.3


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


def _today(service: Service) -> date:
    now = parse_utc(service.now())
    assert now is not None
    return now.date()


def _task(service: Service, title: str, via: Via = Via.WEB, **fields: object) -> str:
    made = service.apply(
        command("task.create", actor=ADMIN, via=via, client="Claude", title=title, **fields)  # type: ignore[arg-type]
    )
    return str(made.target)


def _section(html: str, heading_id: str) -> str:
    found = re.search(rf'aria-labelledby="{heading_id}">(.*?)</section>', html, re.S)
    assert found is not None, heading_id
    return found.group(1)


# -- pure parts ------------------------------------------------------------------------------------


def test_since_yesterday_starts_at_midnight_in_the_company_time_zone() -> None:
    now = datetime(2026, 11, 18, 3, 0, tzinfo=UTC)  # 2026-11-17 19:00 in Los Angeles
    assert since_yesterday(now, ZoneInfo("UTC")) == "2026-11-17T00:00:00Z"
    assert since_yesterday(now, ZoneInfo("America/Los_Angeles")) == "2026-11-16T08:00:00Z"


def test_commits_group_by_client_falling_back_to_the_actor() -> None:
    def commit(client: str | None, actor: str, minute: int, *targets: str) -> dict[str, Any]:
        events = [{"target": t} for t in targets]
        return {
            "client": client,
            "actor": actor,
            "ts": f"2026-11-18T09:0{minute}:00Z",
            "events": events,
        }

    commits = [
        commit("Claude", "P-1", 3, "T-1", "T-2"),
        commit(None, "S-1", 2, "W-1"),
        commit("Claude", "P-2", 1, "T-1"),
    ]
    groups = group_commits(commits)
    assert [(g["kind"], g["name"], g["commits"], len(g["targets"])) for g in groups] == [
        ("client", "Claude", 2, 2),
        ("actor", "S-1", 1, 1),
    ]
    assert groups[0]["last"] == "2026-11-18T09:03:00Z"


# -- the blocks ------------------------------------------------------------------------------------


@pytest.mark.integration
def test_after_login_today_draws_every_block_and_the_review_count(
    client: Client, service: Service
) -> None:
    _task(service, "Follow up on the draft", via=Via.MCP, assignee=DANA.id)
    _task(service, "Plan the offsite", assignee=DANA.id)
    service.apply(
        command("page.create", actor=MEMBER, title="Meeting notes", body="x", summary="Notes")
    )
    response = client(DANA).get("/")
    html = response.text
    assert response.status_code == 200
    for block in ("today-review", "today-handed", "today-tasks", "today-agents", "today-pages"):
        assert f'aria-labelledby="{block}"' in html, block
    assert "Follow up on the draft" in _section(html, "today-handed")
    assert "Plan the offsite" in _section(html, "today-tasks")
    assert "Meeting notes" in _section(html, "today-pages") and "Notes" in html
    review = _section(html, "today-review")
    assert 'class="today-count">1<' in review and 'href="/review">Open Review</a>' in review
    assert 'aria-labelledby="today-note"' not in html  # no `[capture] inbox` here
    assert "<h1>Today</h1>" in html


@pytest.mark.integration
def test_nothing_to_review_keeps_the_review_block(client: Client, service: Service) -> None:
    _task(service, "Plan the offsite", assignee=DANA.id)
    review = _section(client(DANA).get("/").text, "today-review")
    assert "Nothing to review" in review and 'href="/review"' in review


@pytest.mark.integration
def test_review_still_works_from_the_sidebar_and_the_count_link(client: Client) -> None:
    browser = client(DANA)
    html = browser.get("/").text
    assert re.search(r'<a [^>]*href="/review"', html.split('class="content"')[0])  # sidebar
    assert 'href="/review">Open Review</a>' in html
    assert browser.get("/review").status_code == 200


@pytest.mark.integration
def test_handed_to_me_lists_only_my_open_tasks_an_ai_made(client: Client, service: Service) -> None:
    _task(service, "Mine from AI", via=Via.MCP, assignee=DANA.id)
    _task(service, "Mine by hand", assignee=DANA.id)
    _task(service, "Theirs from AI", via=Via.MCP, assignee=SAM.id)
    _task(service, "Done from AI", via=Via.MCP, assignee=DANA.id, status="done")
    handed = _section(client(DANA).get("/").text, "today-handed")
    assert "Mine from AI" in handed
    for other in ("Mine by hand", "Theirs from AI", "Done from AI"):
        assert other not in handed, other
    assert 'href="/tasks?assignee=me&amp;source=ai"' in handed


@pytest.mark.integration
def test_todays_tasks_put_overdue_then_due_today_then_priority(
    client: Client, service: Service
) -> None:
    today = _today(service)
    yesterday = (today - timedelta(days=1)).isoformat()
    _task(service, "Low later", assignee=DANA.id, priority="p3")
    _task(service, "High later", assignee=DANA.id, priority="p1")
    _task(service, "Due today", assignee=DANA.id, priority="p3", due=today.isoformat())
    _task(service, "Overdue", assignee=DANA.id, priority="p3", due=yesterday)
    _task(service, "Not mine", assignee=SAM.id, due=yesterday)
    _task(service, "Finished", assignee=DANA.id, status="done", due=yesterday)
    tasks = _section(client(DANA).get("/").text, "today-tasks")
    order = [tasks.index(t) for t in ("Overdue", "Due today", "High later", "Low later")]
    assert order == sorted(order)
    assert "Not mine" not in tasks and "Finished" not in tasks
    overdue_row = tasks[tasks.index("Overdue") : tasks.index("Due today")]
    assert 'class="badge badge-warn">Overdue<' in overdue_row  # a word, not colour alone
    assert 'href="/tasks?assignee=me"' in tasks


@pytest.mark.integration
def test_agent_changes_group_by_client(client: Client, service: Service) -> None:
    for name in ("North Works", "South Works"):
        service.apply(command("organization.create", via=Via.MCP, client="Claude", name=name))
    service.apply(command("organization.create", via=Via.MCP, client="Codex", name="East Works"))
    service.apply(command("organization.create", name="Typed By Hand"))
    agents = _section(client(DANA).get("/").text, "today-agents")
    assert "<td>Claude</td><td>2</td><td>2</td>" in agents
    assert "<td>Codex</td><td>1</td><td>1</td>" in agents
    assert "Typed By Hand" not in agents and "changes in all" not in agents


@pytest.mark.integration
def test_the_agent_table_fills_its_panel_and_scrolls_in_a_wrapper(
    client: Client, service: Service
) -> None:
    # Issue 162: `display: block` on the table left its rows at content width inside a full-width
    # border. The table stays a real table; a wrapper scrolls on a narrow screen instead.
    service.apply(command("organization.create", via=Via.MCP, client="Claude", name="North Works"))
    agents = _section(client(DANA).get("/").text, "today-agents")
    assert re.search(r'<div class="today-table">\s*<table class="table">', agents)
    css = (WEB / "static" / "app.css").read_text(encoding="utf-8")
    rules = re.findall(r"([^{}]*)\{([^{}]*)\}", css)
    for selector, body in rules:
        if "today" in selector and "table" in selector:
            assert "display" not in body, selector.strip()
    assert any(
        ".today-table" in selector and "overflow-x: auto" in body for selector, body in rules
    )


@pytest.mark.integration
def test_more_agent_changes_than_one_read_show_the_total_and_an_activity_link(
    client: Client, service: Service
) -> None:
    for n in range(AGENT_LIMIT + 1):
        service.apply(command("organization.create", via=Via.MCP, client="Claude", name=f"Org {n}"))
    agents = _section(client(DANA).get("/").text, "today-agents")
    assert f"<td>Claude</td><td>{AGENT_LIMIT}</td>" in agents
    total = AGENT_LIMIT + 1
    assert (
        f'<a href="/activity">{total} changes in all — this shows the latest {AGENT_LIMIT}'
        in agents
    )


@pytest.mark.integration
def test_an_empty_workspace_shows_the_welcome_checklist(client: Client) -> None:
    html = client(DANA).get("/").text
    welcome = _section(html, "today-welcome")
    assert "Welcome to Atrium" in welcome
    assert 'href="/tasks/new">Create a task</a>' in welcome
    assert 'href="/pages/new">Write a page</a>' in welcome
    assert 'aria-labelledby="today-tasks"' not in html


@pytest.mark.integration
def test_today_speaks_korean_for_a_korean_member(client: Client, service: Service) -> None:
    _task(service, "Plan the offsite", assignee=SAM.id)
    html = client(SAM).get("/").text
    assert "<h1>오늘</h1>" in html and "오늘 할 일" in html and "나에게 넘어온 일" in html


@pytest.mark.integration
def test_today_draws_within_its_budget_on_a_synthetic_workspace(
    client: Client, service: Service
) -> None:
    today = _today(service)
    for n in range(200):
        due = (today + timedelta(days=n % 7 - 3)).isoformat()
        via = Via.MCP if n % 3 == 0 else Via.WEB
        _task(service, f"Task {n}", via=via, assignee=(DANA.id, SAM.id)[n % 2], due=due)
    for n in range(60):
        service.apply(command("page.create", actor=MEMBER, title=f"Page {n}", body="Body"))
    browser = client(DANA)
    browser.get("/")  # warm the templates
    seconds = []
    for _ in range(BUDGET_RUNS):
        started = time.perf_counter()
        assert browser.get("/").status_code == 200
        seconds.append(time.perf_counter() - started)
    p95 = sorted(seconds)[int(BUDGET_RUNS * 0.95) - 1]
    assert p95 <= BUDGET_P95_SECONDS, f"p95 {p95:.3f}s"


# -- the quick note (`[capture] inbox`) ------------------------------------------------------------


@pytest.mark.integration
def test_without_an_inbox_there_is_no_quick_note_and_capture_stays_404(tmp_path: Path) -> None:
    built = _built(tmp_path, None)
    try:
        with TestClient(built.console.app(), base_url=BASE_URL) as browser:
            _sign_in(browser, "/")
            html = browser.get("/").text
            assert 'aria-labelledby="today-note"' not in html and "capture.js" not in html
            csrf = _form_csrf(html)
            sent = browser.post("/capture", data={"text": "x", "csrf_token": csrf, "next": "/"})
            assert sent.status_code == 404
    finally:
        built.service.conn.close()


@pytest.mark.integration
def test_a_quick_note_without_js_saves_and_comes_back_to_today(tmp_path: Path) -> None:
    built = _built(tmp_path, "W-1")
    try:
        with TestClient(built.console.app(), base_url=BASE_URL) as browser:
            _sign_in(browser, "/")
            html = browser.get("/").text
            note = _section(html, "today-note")
            assert 'method="post" action="/capture"' in note and 'name="next" value="/"' in note
            assert "capture.js" in html and "data-capture-quiet" in note
            key = re.search(r'name="key" value="([0-9a-f]+)"', note)
            assert key is not None
            form = {"text": "Call the printer shop", "source": "web", "next": "/",
                    "key": key.group(1), "csrf_token": _form_csrf(html)}  # fmt: skip
            sent = browser.post("/capture", data=form, follow_redirects=False)
            assert (sent.status_code, sent.headers["location"]) == (303, "/")
            again = browser.post("/capture", data=form, follow_redirects=False)
            assert (again.status_code, again.headers["location"]) == (303, "/")
            notes = built.service.read(
                "P-1", Via.WEB, "page.list", {"filters": {"parent": "W-1"}, "limit": 10}
            )
            assert isinstance(notes, dict) and notes["total"] == 1  # the same key saves one note
            assert "Call the printer shop" in _section(browser.get("/").text, "today-pages")
            empty = browser.post(
                "/capture", data={**form, "text": " ", "key": "k2"}, follow_redirects=False
            )
            assert (empty.status_code, empty.headers["location"]) == (303, "/?note=invalid")
            assert "write a note first" in browser.get("/?note=invalid").text
    finally:
        built.service.conn.close()
