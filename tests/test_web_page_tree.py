"""The page tree in the console (#65 · SCR-077) — the crumb, the child pages, the "top level only"
filter and the parent picker in the edit form. Every name and text here is synthetic (REQ-001).
"""

import pytest
from service_samples import command
from test_web_pages import Client, client, fields, service
from test_web_tasks import post
from web_samples import DANA, SAM

from atrium.core.contracts.records import JsonValue
from atrium.core.service import Service

pytestmark = pytest.mark.integration
__all__ = ["client", "service"]  # the fixtures, shared with test_web_pages


def page(service: Service, title: str, parent: str | None = None) -> str:
    args: dict[str, JsonValue] = {"title": title, "body": f"{title} 본문"}
    if parent is not None:
        args["parent"] = parent
    return service.apply(command("page.create", actor=SAM.id, args=args)).target


def test_the_detail_shows_the_crumb_from_the_top(client: Client, service: Service) -> None:
    area = page(service, "영역")
    business = page(service, "사업체", area)
    note = page(service, "메모", business)
    html = client(DANA).get(f"/pages/{note}").text
    crumb = html.split('<nav class="crumb"', 1)[1].split("</nav>", 1)[0]
    assert crumb.index(f'href="/pages/{area}"') < crumb.index(f'href="/pages/{business}"')
    assert "영역" in crumb and "사업체" in crumb and "메모" not in crumb


def test_the_detail_lists_child_pages_by_title(client: Client, service: Service) -> None:
    area = page(service, "영역")
    page(service, "하나", area)
    page(service, "가나", area)
    html = client(DANA).get(f"/pages/{area}").text
    assert "Child pages" in html
    assert html.index("가나") < html.index("하나")


def test_the_list_can_show_top_level_pages_only(client: Client, service: Service) -> None:
    area = page(service, "영역")
    page(service, "하위 메모", area)
    html = client(DANA).get("/pages", params={"parent": "top"}).text
    assert "영역" in html and "하위 메모" not in html
    assert "Parent page: Top level only" in html  # the active-filter chip
    assert "하위 메모" in client(DANA).get("/pages").text


def test_the_edit_form_picks_and_clears_the_parent(client: Client, service: Service) -> None:
    area, note = page(service, "영역"), page(service, "메모")
    html = client(DANA).get(f"/pages/{note}/edit").text
    assert 'name="parent"' in html and f'value="{area}"' in html
    form = {"title": "메모", "body": "메모 본문", "parent": area, "base_ver": "1", "cmd": "p1"}
    assert post(client(DANA), f"/pages/{note}/edit", form).status_code == 303
    assert fields(service, note)["parent"] == area
    assert "moved" in client(DANA).get("/activity").text
    cleared = {**form, "parent": "", "base_ver": "2", "cmd": "p2"}
    assert post(client(DANA), f"/pages/{note}/edit", cleared).status_code == 303
    assert fields(service, note)["parent"] is None


def test_the_edit_form_refuses_a_loop_and_says_why(client: Client, service: Service) -> None:
    area = page(service, "영역")
    note = page(service, "메모", area)
    form = {"title": "영역", "body": "영역 본문", "parent": note, "base_ver": "1", "cmd": "p3"}
    response = post(client(DANA), f"/pages/{area}/edit", form)
    assert response.status_code == 400
    assert "cannot sit under itself" in response.text
    assert fields(service, area)["parent"] is None
