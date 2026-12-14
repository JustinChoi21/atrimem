"""Tasks' console screens (SCR-010 · 011 · 012 · REQ-030~033) over a synthetic workspace.

The list with its default filter (Done left out), the board (4 columns · Move to…), quick add,
bulk Set status / Assign / Claim as one commit each, the detail's status · assignee · Claim and the
progress-note timeline. Every name here is synthetic (REQ-001).
"""

from collections.abc import Callable, Iterator
from pathlib import Path

import httpx2
import pytest
from service_samples import ADMIN, MEMBER, as_object, command, make_service
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.routes import TASK_ROUTES
from atrium.app.web.security import CSRF_COOKIE, CSRF_FIELD
from atrium.app.web.viewer import Viewer
from atrium.app.wiring import build_console
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.i18n import Catalog
from atrium.core.service import Service

pytestmark = pytest.mark.integration
Client = Callable[[Viewer], TestClient]


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    found = make_service(tmp_path, any_thread=True)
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
        made.append(TestClient(console.app(), base_url="https://atrium.example.com"))
        made[-1].cookies.set(SESSION_COOKIE, viewer.id)
        return made[-1]

    yield make
    for each in made:
        each.close()


def post(
    client: TestClient, path: str, data: dict[str, str] | list[tuple[str, str]]
) -> httpx2.Response:
    if CSRF_COOKIE not in client.cookies:
        client.get("/healthz")
    pairs = list(data.items()) if isinstance(data, dict) else list(data)
    pairs.append((CSRF_FIELD, client.cookies[CSRF_COOKIE]))
    body = "&".join(f"{httpx2.QueryParams({k: v})}" for k, v in pairs)
    headers = {"content-type": "application/x-www-form-urlencoded"}
    return client.post(path, content=body, headers=headers, follow_redirects=False)


def task(service: Service, title: str, **fields: JsonValue) -> str:
    return service.apply(command("task.create", args={"title": title, **fields})).target


def fields(service: Service, task_id: str) -> dict[str, JsonValue]:
    found: dict[str, JsonValue] = as_object(
        service.read(MEMBER, Via.WEB, "task.get", {"id": task_id})
    )["fields"]
    return found


def commit_count(service: Service) -> int:
    return int(service.conn.execute("SELECT count(*) FROM commits").fetchone()[0])


# -- SCR-010 list ----------------------------------------------------------------------------------


def test_the_list_leaves_done_out_by_default_and_shows_it_on_request(
    client: Client, service: Service
) -> None:
    task(service, "Write the brief")
    finished = task(service, "Old work")
    service.apply(command("task.set_status", target=finished, status="done"))
    html = client(DANA).get("/tasks").text
    assert "Write the brief" in html and "Old work" not in html
    assert "1 result" in html and 'href="/tasks" aria-current="page"' in html
    assert "Old work" in client(DANA).get("/tasks?status=all").text
    assert "Old work" in client(DANA).get("/tasks?status=done").text


def test_the_list_has_quick_add_bulk_bar_new_button_and_help(client: Client) -> None:
    html = client(DANA).get("/tasks").text
    assert 'action="/tasks/quick"' in html and 'formaction="/tasks/bulk/claim"' in html
    assert 'href="/tasks/new"' in html and "No tasks yet" in html
    assert '<details class="help">' in html


def test_assignee_filter_me_and_unassigned(client: Client, service: Service) -> None:
    task(service, "Mine", assignee=SAM.id)
    task(service, "Nobody's")
    mine = client(SAM).get("/tasks?assignee=me").text
    assert "Mine" in mine and "Nobody&#39;s" not in mine
    free = client(SAM).get("/tasks?assignee=none").text
    assert "Nobody&#39;s" in free and ">Mine<" not in free


def test_overdue_tasks_carry_the_overdue_badge_and_filter(client: Client, service: Service) -> None:
    task(service, "Late one", due="2026-01-05")
    task(service, "Future one", due="2027-01-05")
    html = client(DANA).get("/tasks?due=overdue").text
    assert "Late one" in html and "Future one" not in html and "Overdue" in html


def test_korean_title_search_finds_the_task(client: Client, service: Service) -> None:
    task(service, "거래처 견적서 보내기")
    task(service, "Weekly report")
    html = client(SAM).get("/tasks", params={"q": "견적"}).text
    assert "거래처 견적서 보내기" in html and "Weekly report" not in html
    assert "작업" in html  # the Korean member sees Korean labels


def test_searching_a_task_id_shows_that_task_first(client: Client, service: Service) -> None:
    named = task(service, "Send the quote")
    task(service, f"Follow up on {named}")
    task(service, "Weekly report")
    html = client(DANA).get("/tasks", params={"q": f" {named.lower()} "}).text
    assert html.index("Send the quote") < html.index(f"Follow up on {named}")
    assert "Weekly report" not in html


def test_quick_add_creates_a_backlog_task_in_one_commit(client: Client, service: Service) -> None:
    before = commit_count(service)
    response = post(client(DANA), "/tasks/quick", {"title": "Call the printer", "cmd": "q1"})
    assert response.status_code == 303 and "notice=created" in response.headers["location"]
    assert commit_count(service) == before + 1
    found = service.read(MEMBER, Via.WEB, "task.list", {})
    created = as_object(found)["items"][0]["fields"]
    assert (created["title"], created["status"], created["source"]) == (
        "Call the printer",
        "backlog",
        "direct",
    )


def test_quick_add_without_a_title_redraws_the_list_with_the_refusal(client: Client) -> None:
    response = post(client(DANA), "/tasks/quick", {"title": "  ", "cmd": "q2"})
    assert response.status_code == 400 and "notice-err" in response.text


# -- bulk ------------------------------------------------------------------------------------------


def test_bulk_set_status_is_one_commit_and_returns_to_the_list(
    client: Client, service: Service
) -> None:
    one, two = task(service, "One"), task(service, "Two")
    before = commit_count(service)
    data = [("tasks", one), ("tasks", two), ("status", "ready"), ("next", "/tasks?priority=p2")]
    response = post(client(DANA), "/tasks/bulk/status", [*data, ("cmd", "b1")])
    assert response.status_code == 303
    assert response.headers["location"] == "/tasks?priority=p2&notice=bulk_status"
    assert commit_count(service) == before + 1
    assert fields(service, one)["status"] == fields(service, two)["status"] == "ready"


def test_bulk_claim_assigns_the_selected_tasks_to_the_viewer(
    client: Client, service: Service
) -> None:
    one, two = task(service, "One"), task(service, "Two")
    post(client(SAM), "/tasks/bulk/claim", [("tasks", one), ("tasks", two), ("cmd", "c1")])
    assert fields(service, one)["assignee"] == fields(service, two)["assignee"] == SAM.id


def test_bulk_assign_and_nothing_selected(client: Client, service: Service) -> None:
    one = task(service, "One")
    post(client(DANA), "/tasks/bulk/assign", [("tasks", one), ("assignee", ADMIN), ("cmd", "a1")])
    assert fields(service, one)["assignee"] == ADMIN
    refused = post(client(DANA), "/tasks/bulk/assign", [("assignee", ADMIN), ("cmd", "a2")])
    assert refused.status_code == 400 and "notice-err" in refused.text


# -- board -----------------------------------------------------------------------------------------


def test_the_board_has_four_columns_and_a_move_to_menu(client: Client, service: Service) -> None:
    one = task(service, "On the board")
    finished = task(service, "Finished today")
    service.apply(command("task.set_status", target=finished, status="done"))
    html = client(DANA).get("/tasks?view=board").text
    for label in ("Backlog", "Ready", "In progress", "Done"):
        assert f'">{label} <span' in html
    assert "On the board" in html and "Finished today" in html
    assert f'action="/tasks/{one}/status"' in html and "Move to…" in html
    assert 'name="next" value="/tasks?view=board"' in html


def test_moving_a_card_changes_the_status_and_returns_to_the_board(
    client: Client, service: Service
) -> None:
    one = task(service, "Card")
    data = {"status": "in_progress", "next": "/tasks?view=board", "cmd": "m1"}
    response = post(client(DANA), f"/tasks/{one}/status", data)
    assert response.headers["location"] == "/tasks?view=board&notice=status_changed"
    assert fields(service, one)["status"] == "in_progress"


def test_the_board_hides_done_tasks_older_than_fourteen_days(
    client: Client, service: Service
) -> None:
    old = task(service, "Long ago")
    service.apply(command("task.set_status", target=old, status="done"))
    service.conn.execute(
        "UPDATE tasks SET updated_at = '2026-10-01T00:00:00Z' WHERE id = ?", (old,)
    )
    assert "Long ago" not in client(DANA).get("/tasks?view=board").text


# -- SCR-011 detail · notes ------------------------------------------------------------------------


def test_the_detail_has_status_assignee_claim_and_the_note_timeline(
    client: Client, service: Service
) -> None:
    target = task(service, "Prepare the deck", description="Three slides")
    service.apply(command("task.add_note", target=target, body="Outline done"))
    service.apply(
        command("task.add_note", via=Via.MCP, client="Claude", target=target, body="Slides drafted")
    )
    html = client(DANA).get(f"/tasks/{target}").text
    assert f'action="/tasks/{target}/status"' in html and f'action="/tasks/{target}/claim"' in html
    assert "Three slides" in html and "Progress notes" in html
    assert html.index("Outline done") < html.index("Slides drafted")  # oldest first
    assert "via Claude" in html and f"{target}.2" in html


def test_claim_from_the_detail_assigns_the_viewer(client: Client, service: Service) -> None:
    target = task(service, "Unclaimed")
    response = post(client(SAM), f"/tasks/{target}/claim", {"cmd": "cl1"})
    assert response.headers["location"] == f"/tasks/{target}?notice=claimed"
    assert fields(service, target)["assignee"] == SAM.id
    assert f'action="/tasks/{target}/claim"' not in client(SAM).get(f"/tasks/{target}").text


def test_adding_and_retracting_a_note_from_the_detail(client: Client, service: Service) -> None:
    target = task(service, "Notes")
    response = post(client(SAM), f"/tasks/{target}/notes", {"body": "첫 진행 메모", "cmd": "n1"})
    assert response.headers["location"] == f"/tasks/{target}?notice=note_added"
    data = {"note": f"{target}.1", "reason": "중복", "cmd": "n2"}
    post(client(SAM), f"/tasks/{target}/notes/retract", data)
    html = client(SAM).get(f"/tasks/{target}").text
    assert "첫 진행 메모" in html and "note-retracted" in html and "중복" in html


def test_an_empty_note_is_refused_on_the_detail(client: Client, service: Service) -> None:
    target = task(service, "Notes")
    response = post(client(DANA), f"/tasks/{target}/notes", {"body": " ", "cmd": "n3"})
    assert response.status_code == 400 and "notice-err" in response.text


def test_a_member_cannot_retract_someone_elses_note(client: Client, service: Service) -> None:
    target = task(service, "Notes")
    service.apply(command("task.add_note", actor=ADMIN, target=target, body="Admin wrote this"))
    html = client(SAM).get(f"/tasks/{target}").text
    assert f'name="note" value="{target}.1"' not in html
    response = post(
        client(SAM), f"/tasks/{target}/notes/retract", {"note": f"{target}.1", "reason": "x"}
    )
    assert response.status_code == 403


def test_the_new_task_form_starts_in_backlog_at_p2_without_source(client: Client) -> None:
    html = client(DANA).get("/tasks/new").text
    assert 'name="title"' in html and 'name="source"' not in html
    assert '<option value="backlog" selected' in html and '<option value="p2" selected' in html


def test_activity_speaks_task_status_moves_with_labels(client: Client, service: Service) -> None:
    target = task(service, "Labelled")
    service.apply(command("task.set_status", target=target, status="in_progress"))
    html = client(DANA).get("/activity").text
    assert "moved Labelled Backlog → In progress" in html


def test_each_task_post_runs_the_action_its_route_declares(
    client: Client, service: Service
) -> None:
    one, two = task(service, "One"), task(service, "Two")
    service.apply(command("task.add_note", target=one, body="Mine"))
    posts = {
        "task_quick": ("/tasks/quick", [("title", "Quick")]),
        "task_bulk_status": ("/tasks/bulk/status", [("tasks", one), ("status", "ready")]),
        "task_bulk_assign": ("/tasks/bulk/assign", [("tasks", one), ("assignee", ADMIN)]),
        "task_bulk_claim": ("/tasks/bulk/claim", [("tasks", two)]),
        "task_status": (f"/tasks/{two}/status", [("status", "done")]),
        "task_assign": (f"/tasks/{two}/assign", [("assignee", "")]),
        "task_claim": (f"/tasks/{one}/claim", []),
        "task_note_add": (f"/tasks/{one}/notes", [("body", "More")]),
        "task_note_retract": (
            f"/tasks/{one}/notes/retract",
            [("note", f"{one}.1"), ("reason", "Old")],
        ),
        "task_sensitive": (f"/tasks/{two}/sensitive", [("sensitive", "true")]),
    }
    task_posts = [s for s in TASK_ROUTES if "POST" in s.methods]  # the calendar is a GET screen
    assert set(posts) == {s.name for s in task_posts}
    for n, spec in enumerate(task_posts):
        path, data = posts[spec.name]
        viewer = DANA if spec.name == "task_sensitive" else SAM  # marking is an admin's call
        response = post(client(viewer), path, [*data, ("cmd", f"route-{n}")])
        assert response.status_code == 303, (spec.name, response.text[-400:])
        last = service.conn.execute("SELECT action FROM commits ORDER BY seq DESC LIMIT 1")
        assert last.fetchone()[0] == spec.action, spec.name


def test_the_sidebar_speaks_the_viewers_language(client: Client) -> None:
    html = client(SAM).get("/tasks").text
    assert '<span class="nav-label">작업</span>' in html
    assert '<span class="nav-label">활동</span>' in html


# -- the outside to-do list (ADR-025 ④) -----------------------------------------------------------


def test_the_list_filter_offers_the_lists_in_use_and_keeps_only_that_lists_tasks(
    client: Client, service: Service
) -> None:
    task(service, "Draft the memo", list="Work")
    task(service, "Buy stamps", list="Errands")
    task(service, "Unfiled")
    browser = client(DANA)
    html = browser.get("/tasks").text
    assert '<select name="list">' in html
    assert '<option value="Errands">Errands</option>' in html
    assert '<option value="Work">Work</option>' in html
    work = browser.get("/tasks", params={"list": "Work"}).text
    assert "Draft the memo" in work and "Buy stamps" not in work and "Unfiled" not in work
    assert "To-do list: Work" in work  # the active-filter chip


def test_the_task_form_sets_and_clears_the_list_and_the_detail_shows_it(
    client: Client, service: Service
) -> None:
    browser = client(DANA)
    assert 'name="list"' in browser.get("/tasks/new").text
    made = post(
        browser,
        "/tasks/new",
        {"title": "Plan the week", "status": "ready", "priority": "p2", "list": "Work"},
    )
    assert made.status_code == 303
    target = made.headers["location"].split("?")[0].rsplit("/", 1)[-1]
    assert fields(service, target)["list"] == "Work"
    detail = browser.get(f"/tasks/{target}").text
    assert "<dt>To-do list</dt><dd>Work</dd>" in detail
    edited = {"title": "Plan the week", "status": "ready", "priority": "p2", "base_ver": "1"}
    saved = post(browser, f"/tasks/{target}/edit", {**edited, "list": "Personal"})
    assert saved.status_code == 303
    assert fields(service, target)["list"] == "Personal"
    post(browser, f"/tasks/{target}/edit", {**edited, "base_ver": "2", "list": ""})
    assert fields(service, target)["list"] is None
