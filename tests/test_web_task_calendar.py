"""Tasks' due-date calendar in the console (SCR-013 · issue 220) over a synthetic workspace.

The sample clock says today is Wednesday 2026-11-18 and the company week starts on Monday. Only
open tasks with a due date appear; overdue ones are grouped above the grid; the task list's
filters (assignee · status · priority) apply and survive every link. Every name is synthetic.
"""

import re
from collections.abc import Callable, Iterator
from html import unescape
from pathlib import Path

import pytest
from service_samples import ADMIN, MEMBER, command, make_service
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.viewer import Viewer
from atrium.app.wiring import build_console
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.i18n import Catalog
from atrium.core.service import Service

pytestmark = pytest.mark.integration
Client = Callable[[Viewer], TestClient]
CALENDAR = "/tasks/calendar"
AI_LABEL = "AI"
EN_DASH = "\u2013"  # the week title's separator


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


def task(service: Service, title: str, **fields: JsonValue) -> str:
    return service.apply(command("task.create", args={"title": title, **fields})).target


def page(client: TestClient, url: str) -> str:
    response = client.get(url)
    assert response.status_code == 200, response.text[-400:]
    return response.text


def cell(html: str, day: str) -> str:
    """The markup of one day's cell."""
    start = html.index(f'<time datetime="{day}">')
    end = html.find('<li class="cal-day', start)
    return html[start : end if end != -1 else html.index("</ol>", start)]


def cell_tag(html: str, day: str) -> str:
    """The opening `<li>` of one day's cell (its classes and `aria-current`)."""
    return html.split(f'<time datetime="{day}">')[0].rsplit("<li", 1)[1]


def overdue_block(html: str) -> str:
    start = html.find('class="cal-overdue"')
    return "" if start == -1 else html[start : html.index("</section>", start)]


def hrefs(html: str) -> dict[str, str]:
    """The calendar's navigation links by their text."""
    found = re.findall(r'<a class="btn btn-sm" href="([^"]+)"[^>]*>([^<]+)</a>', html)
    return {text: unescape(href) for href, text in found}


def test_the_month_view_lists_open_tasks_on_their_due_day(client: Client, service: Service) -> None:
    task(service, "Ship the sample", due="2026-11-20", priority="p1", assignee=MEMBER)
    task(service, "Finished sample", due="2026-11-20", status="done")
    task(service, "No date sample")
    task(service, "Next month sample", due="2026-12-15")
    html = page(client(DANA), CALENDAR)
    assert "November 2026" in html
    assert "Ship the sample" in cell(html, "2026-11-20")
    assert "Finished sample" not in html
    assert "No date sample" not in html
    assert "Next month sample" not in html
    assert 'aria-current="date"' in cell_tag(html, "2026-11-18")
    assert "aria-current" not in cell_tag(html, "2026-11-20")


def test_a_day_shows_priority_assignee_and_source(client: Client, service: Service) -> None:
    target = task(service, "Prepared sample", due="2026-11-24", priority="p1", assignee=ADMIN)
    made_by_ai = {"title": "AI sample", "due": "2026-11-24"}
    service.apply(command("task.create", via=Via.MCP, client="sample-ai", args=made_by_ai))
    html = cell(page(client(DANA), CALENDAR), "2026-11-24")
    assert f'href="/tasks/{target}"' in html
    assert '<span class="badge badge-accent">P1</span>' in html
    assert "Alex Admin" in html  # the first task's assignee
    assert "Unassigned" in html  # the second task has none
    assert f'<span class="badge">{AI_LABEL}</span>' in html  # and came from an AI


def test_month_boundaries_pad_the_grid_and_next_moves_to_the_first(
    client: Client, service: Service
) -> None:
    task(service, "Last of October", due="2026-10-31")
    task(service, "First of December", due="2026-12-01")
    task(service, "Last of November", due="2026-11-30")
    html = page(client(DANA), CALENDAR)
    assert "cal-out" in cell_tag(html, "2026-10-31")
    assert "cal-out" not in cell_tag(html, "2026-11-30")
    assert "Last of October" in cell(html, "2026-10-31")  # Monday-first grid starts Oct 26
    assert "First of December" in cell(html, "2026-12-01")
    assert "Last of November" in cell(html, "2026-11-30")
    links = hrefs(html)
    assert links["Next"] == f"{CALENDAR}?date=2026-12-01"
    assert links["Previous"] == f"{CALENDAR}?date=2026-10-01"
    december = page(client(DANA), links["Next"])
    assert "December 2026" in december
    assert 'datetime="2026-10-31"' not in december  # the grid starts Monday 2026-11-30
    assert "First of December" in cell(december, "2026-12-01")


def test_the_week_view_shows_seven_days_from_monday(client: Client, service: Service) -> None:
    task(service, "Sunday sample", due="2026-11-22")
    task(service, "Next Monday sample", due="2026-11-23")
    task(service, "Last Sunday sample", due="2026-11-15", status="ready")
    html = page(client(DANA), f"{CALENDAR}?view=week")
    assert f"2026-11-16 {EN_DASH} 2026-11-22" in unescape(html)
    days = re.findall(r'<time datetime="([0-9-]+)">', html)
    assert days == [f"2026-11-{d}" for d in range(16, 23)]
    assert "Sunday sample" in cell(html, "2026-11-22")
    assert "Next Monday sample" not in html
    links = hrefs(html)
    assert links["Previous"] == f"{CALENDAR}?view=week&date=2026-11-11"
    assert links["Today"] == f"{CALENDAR}?view=week"
    following = page(client(DANA), links["Next"])
    assert "Next Monday sample" in cell(following, "2026-11-23")


def test_an_empty_month_says_so(client: Client, service: Service) -> None:
    task(service, "Later sample", due="2027-04-02")
    html = page(client(DANA), f"{CALENDAR}?date=2027-03-10")
    assert "March 2027" in html
    assert "No open tasks are due this month." in html
    assert "Later sample" in html  # 2 April pads the last week of March
    assert 'class="cal-overdue"' not in html


def test_overdue_open_tasks_are_grouped_above_the_grid(client: Client, service: Service) -> None:
    task(service, "Late sample", due="2026-11-10", priority="p3")
    task(service, "Older sample", due="2026-09-01")
    task(service, "Done late sample", due="2026-11-02", status="done")
    task(service, "Due today sample", due="2026-11-18")
    html = page(client(DANA), f"{CALENDAR}?date=2027-01-05")  # a month with nothing due
    block = overdue_block(html)
    assert "2 overdue tasks" in block
    assert block.index("Older sample") < block.index("Late sample")  # oldest due first
    assert "Done late sample" not in html
    assert "Due today sample" not in block
    current = page(client(DANA), CALENDAR)
    assert "Late sample" in cell(current, "2026-11-10")  # still on its own day, marked
    assert "Overdue" in cell(current, "2026-11-10")
    assert "Due today sample" in cell(current, "2026-11-18")


def test_filters_narrow_the_calendar_like_the_task_list(client: Client, service: Service) -> None:
    task(service, "Mine sample", due="2026-11-19", assignee=MEMBER, status="ready")
    task(service, "Theirs sample", due="2026-11-19", assignee=ADMIN, priority="p1")
    task(service, "Nobody sample", due="2026-11-19", status="in_progress")
    sam = client(SAM)
    assert "Mine sample" in page(sam, f"{CALENDAR}?assignee=me")
    assert "Theirs sample" not in page(sam, f"{CALENDAR}?assignee=me")
    unassigned = page(sam, f"{CALENDAR}?assignee=none")
    assert "Nobody sample" in unassigned and "Mine sample" not in unassigned
    urgent = page(sam, f"{CALENDAR}?priority=p1")
    assert "Theirs sample" in urgent and "Mine sample" not in urgent
    ready = page(sam, f"{CALENDAR}?status=ready")
    assert "Mine sample" in ready and "Nobody sample" not in ready
    done = page(sam, f"{CALENDAR}?status=done")  # not an open status: ignored
    assert all(t in done for t in ("Mine sample", "Theirs sample", "Nobody sample"))


def test_filters_survive_every_link(client: Client, service: Service) -> None:
    html = page(client(DANA), f"{CALENDAR}?assignee=me&priority=p2&view=week&date=2026-11-18")
    links = hrefs(html)
    for name in ("Previous", "Next", "Today"):
        assert "assignee=me" in links[name] and "priority=p2" in links[name], name
        assert "view=week" in links[name], name
    spans = dict(re.findall(r'<a href="([^"]+)"[^>]*>(Month|Week|List|Board)</a>', html))
    by_text = {text: unescape(href) for href, text in spans.items()}
    assert by_text["Month"] == f"{CALENDAR}?date=2026-11-18&assignee=me&priority=p2"
    assert by_text["List"] == "/tasks?assignee=me&priority=p2"
    assert by_text["Board"] == "/tasks?assignee=me&priority=p2&view=board"
    assert 'name="date" value="2026-11-18"' in html and 'name="view" value="week"' in html
    assert '<option value="me" selected' in html
    assert '<option value="done"' not in html  # the status filter offers open statuses only


def test_the_task_list_links_to_the_calendar_with_its_filters(client: Client) -> None:
    html = page(client(DANA), "/tasks?assignee=me&priority=p1&source=ai&status=done")
    found = re.search(r'<a href="([^"]+)">Calendar</a>', html)
    assert found is not None
    assert unescape(found[1]) == f"{CALENDAR}?assignee=me&priority=p1"


def test_the_sidebar_marks_calendar_not_tasks(client: Client) -> None:
    html = page(client(DANA), CALENDAR)
    current = re.findall(r'<a class="nav-link" href="([^"]+)" aria-current="page"', html)
    assert current == [CALENDAR]
    on_list = page(client(DANA), "/tasks")
    assert re.findall(r'<a class="nav-link" href="([^"]+)" aria-current="page"', on_list) == [
        "/tasks"
    ]


def test_a_korean_member_sees_the_calendar_in_korean(client: Client, service: Service) -> None:
    task(service, "Korean sample", due="2026-11-20")
    html = page(client(SAM), CALENDAR)
    assert "2026년 11월" in html and "달력" in html and "Korean sample" in html


def test_a_signed_out_visitor_gets_no_calendar(client: Client) -> None:
    stranger = client(DANA)
    stranger.cookies.clear()
    assert stranger.get(CALENDAR, follow_redirects=False).status_code in (303, 401)
