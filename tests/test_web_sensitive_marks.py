"""Sensitive marks in the console (ADR-021 · #124) — page and task detail.

Every member sees a "Sensitive" badge on a sensitive page or task, saying whether the mark is the
item's own or which page above it carries it. Only an admin gets "Mark sensitive" / "Remove the
mark", each a `<type>.set_sensitive` commit that Activity reads in English and Korean. The task
detail no longer shows the raw `sensitive` field. Moving a page into or out of a marked subtree asks
the admin to confirm first. Every name and text here is synthetic (REQ-001).
"""

import pytest
from service_samples import ADMIN, command
from test_web_pages import Client, client, fields, service
from test_web_tasks import post
from web_samples import DANA, SAM

from atrium.core.contracts.records import JsonValue
from atrium.core.service import Service

pytestmark = pytest.mark.integration
__all__ = ["client", "service"]  # the fixtures, shared with test_web_pages


def page(service: Service, title: str, parent: str | None = None) -> str:
    args: dict[str, JsonValue] = {"title": title, "body": f"{title} body"}
    if parent is not None:
        args["parent"] = parent
    return service.apply(command("page.create", actor=SAM.id, args=args)).target


def task(service: Service, title: str) -> str:
    return service.apply(command("task.create", args={"title": title})).target


def mark(service: Service, target: str, sensitive: bool = True) -> None:
    action = f"{'page' if target.startswith('W-') else 'task'}.set_sensitive"
    service.apply(command(action, actor=ADMIN, target=target, sensitive=sensitive))


def commits(service: Service) -> int:
    return int(service.conn.execute("SELECT count(*) FROM commits").fetchone()[0])


def head(html: str) -> str:
    """The detail head's meta line, where the badge sits."""
    return html.split('<div class="entity-meta">', 1)[1].split("</div>", 1)[0]


# -- badges ---------------------------------------------------------------------------------------


def test_an_unmarked_page_has_no_badge_and_an_admin_can_mark_it(
    client: Client, service: Service
) -> None:
    area = page(service, "Family area")
    html = client(DANA).get(f"/pages/{area}").text
    assert "Sensitive" not in head(html)
    assert f'action="/pages/{area}/sensitive"' in html and "Mark sensitive" in html
    response = post(client(DANA), f"/pages/{area}/sensitive", {"sensitive": "true", "cmd": "m1"})
    assert response.status_code == 303
    assert response.headers["location"] == f"/pages/{area}?notice=marked"
    assert fields(service, area)["sensitive"] is True
    marked = client(DANA).get(response.headers["location"]).text
    assert "Marked sensitive." in marked
    assert "Sensitive" in head(marked) and "marked here" in head(marked)
    assert "Remove the mark" in marked
    assert "Alex Admin marked Family area sensitive" in client(DANA).get("/activity").text
    assert "Family area 민감 표시" in client(SAM).get("/activity").text


def test_a_page_under_a_marked_page_says_where_its_mark_comes_from(
    client: Client, service: Service
) -> None:
    area = page(service, "Family area")
    middle = page(service, "Health", area)
    note = page(service, "Checkup notes", middle)
    mark(service, area)
    html = head(client(DANA).get(f"/pages/{note}").text)
    assert "Sensitive" in html and "inherited from" in html
    assert f'href="/pages/{area}"' in html and "Family area" in html
    assert "marked here" not in html
    korean = head(client(SAM).get(f"/pages/{note}").text)
    assert "민감" in korean and "물려받음:" in korean and f'href="/pages/{area}"' in korean


def test_the_nearest_marked_page_above_is_named(client: Client, service: Service) -> None:
    area = page(service, "Family area")
    middle = page(service, "Health", area)
    note = page(service, "Checkup notes", middle)
    mark(service, area)
    mark(service, middle)
    html = head(client(DANA).get(f"/pages/{note}").text)
    assert f'href="/pages/{middle}"' in html and f'href="/pages/{area}"' not in html


def test_a_member_sees_the_badge_but_no_mark_control_and_cannot_post(
    client: Client, service: Service
) -> None:
    area = page(service, "Family area")
    mark(service, area)
    html = client(SAM).get(f"/pages/{area}").text
    assert "민감" in head(html) and "직접 표시" in head(html)
    assert f"/pages/{area}/sensitive" not in html
    before = commits(service)
    refused = post(client(SAM), f"/pages/{area}/sensitive", {"sensitive": "false", "cmd": "m2"})
    assert refused.status_code == 403
    assert fields(service, area)["sensitive"] is True and commits(service) == before


def test_an_admin_unmarks_a_page(client: Client, service: Service) -> None:
    area = page(service, "Family area")
    child = page(service, "Health", area)
    mark(service, area)
    response = post(client(DANA), f"/pages/{area}/sensitive", {"sensitive": "false", "cmd": "u"})
    assert response.status_code == 303 and response.headers["location"].endswith("notice=unmarked")
    assert fields(service, area)["sensitive"] is False
    assert "Sensitive" not in head(client(DANA).get(f"/pages/{child}").text)
    activity = client(DANA).get("/activity").text
    assert "Alex Admin removed the sensitive mark from Family area" in activity


def test_a_task_shows_its_own_mark_and_not_the_raw_field(client: Client, service: Service) -> None:
    target = task(service, "Renew the insurance")
    before = client(DANA).get(f"/tasks/{target}").text
    assert "<dt>Sensitive</dt>" not in before  # the managed field's generic row is gone
    response = post(client(DANA), f"/tasks/{target}/sensitive", {"sensitive": "true", "cmd": "t"})
    assert response.status_code == 303
    after = client(DANA).get(response.headers["location"]).text
    assert "Marked sensitive." in after
    assert "Sensitive" in head(after) and "marked here" in head(after)
    assert "This task is marked sensitive." in after and "<dt>Sensitive</dt>" not in after
    member = client(SAM).get(f"/tasks/{target}").text
    assert "민감" in head(member) and f"/tasks/{target}/sensitive" not in member
    refused = post(client(SAM), f"/tasks/{target}/sensitive", {"sensitive": "false", "cmd": "t2"})
    assert refused.status_code == 403
    assert "Renew the insurance 민감 표시" in client(SAM).get("/activity").text


def test_marking_without_the_csrf_token_is_refused(client: Client, service: Service) -> None:
    area = page(service, "Family area")
    admin = client(DANA)
    admin.get("/healthz")
    response = admin.post(
        f"/pages/{area}/sensitive", data={"sensitive": "true"}, follow_redirects=False
    )
    assert response.status_code == 403
    assert fields(service, area)["sensitive"] is False


# -- moves across the boundary ---------------------------------------------------------------------


def _move(client: Client, note: str, parent: str, ver: int, **extra: str) -> tuple[int, str]:
    form = {"title": "Checkup notes", "body": "Checkup notes body", "parent": parent}
    form |= {"base_ver": str(ver), "cmd": f"move-{parent}-{ver}-{len(extra)}", **extra}
    response = post(client(DANA), f"/pages/{note}/edit", form)
    return response.status_code, response.text


def test_moving_a_page_under_a_marked_page_asks_first(client: Client, service: Service) -> None:
    area = page(service, "Family area")
    note = page(service, "Checkup notes")
    mark(service, area)
    before = commits(service)
    status, html = _move(client, note, area, 1)
    assert status == 200 and commits(service) == before
    assert "become sensitive" in html and "Move anyway" in html
    assert 'name="confirm_sensitive" value="yes"' in html
    assert fields(service, note)["parent"] is None
    status, _ = _move(client, note, area, 1, confirm_sensitive="yes")
    assert status == 303 and fields(service, note)["parent"] == area


def test_moving_a_page_out_of_a_marked_subtree_asks_first(client: Client, service: Service) -> None:
    area = page(service, "Family area")
    note = page(service, "Checkup notes", area)
    mark(service, area)
    status, html = _move(client, note, "", 1)
    assert status == 200 and "stop being sensitive" in html
    assert fields(service, note)["parent"] == area
    status, _ = _move(client, note, "", 1, confirm_sensitive="yes")
    assert status == 303 and fields(service, note)["parent"] is None


def test_a_move_that_keeps_the_sensitivity_does_not_ask(client: Client, service: Service) -> None:
    area, other = page(service, "Family area"), page(service, "Work area")
    note = page(service, "Checkup notes")
    status, _ = _move(client, note, other, 1)
    assert status == 303 and fields(service, note)["parent"] == other
    mark(service, area)
    marked_child = page(service, "Health", area)
    status, _ = _move(client, note, marked_child, 2)  # into a marked subtree: asks
    assert status == 200
    assert fields(service, note)["parent"] == other
