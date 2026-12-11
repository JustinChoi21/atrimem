"""The common type screens (SCR-100 · 101 · 102 · REQ-027) over a synthetic workspace.

Person is the real type; `organization` and `system` are the synthetic stand-ins from
`service_samples` (organization's `owner` field mirrors the `owned_by` relation). Every name,
address and link here is synthetic (REQ-001).
"""

from collections.abc import Callable, Iterator
from pathlib import Path

import httpx2
import pytest
from service_samples import ADMIN, MEMBER, as_object, command, make_service
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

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
        settings = synthetic_settings(type_routes=routes)
        auth = cookie_auth({v.id: v for v in (DANA, SAM)})
        console = build_console(settings, catalog, auth, service=service)
        made.append(TestClient(console.app(), base_url="https://atrium.example.com"))
        made[-1].cookies.set(SESSION_COOKIE, viewer.id)
        return made[-1]

    yield make
    for each in made:
        each.close()


def post(client: TestClient, path: str, data: dict[str, str]) -> httpx2.Response:
    if CSRF_COOKIE not in client.cookies:
        client.get("/healthz")
    form = {**data, CSRF_FIELD: client.cookies[CSRF_COOKIE]}
    return client.post(path, data=form, follow_redirects=False)


def contact(service: Service, name: str = "Uma Contact", **fields: JsonValue) -> str:
    args: dict[str, JsonValue] = {"name": name, "kind": "contact", **fields}
    return service.apply(command("person.create", args=args)).target


def org(service: Service, name: str = "Example Co") -> str:
    return service.apply(command("organization.create", name=name)).target


def commits(service: Service) -> list[tuple[str, str, str]]:
    rows = service.conn.execute("SELECT action, actor, via FROM commits ORDER BY seq")
    return [tuple(r) for r in rows]


# -- SCR-100 list ----------------------------------------------------------------------------------


def test_people_list_draws_the_registry_columns_with_new_button_and_help(
    client: Client, service: Service
) -> None:
    contact(service, title="Buyer", email="uma@example.com")
    html = client(DANA).get("/people").text
    assert 'href="/people" aria-current="page"' in html  # the sidebar shows People now
    for label in ("Name", "Kind", "Title", "Email"):
        assert f">{label}" in html
    assert 'href="/people/new"' in html and "New Person" in html
    assert '<details class="help">' in html
    assert "Uma Contact" in html and "Alex Admin" in html and "3 results" in html


def test_the_list_searches_korean_substrings_filters_and_sorts(
    client: Client, service: Service
) -> None:
    contact(service, name="김하늘 담당자")
    contact(service, name="Zed Contact")
    browser = client(DANA)
    found = browser.get("/people", params={"q": "하늘"}).text
    assert "김하늘 담당자" in found and "Zed Contact" not in found and "1 result" in found
    members = browser.get("/people", params={"kind": "member"}).text
    assert "Alex Admin" in members and "Zed Contact" not in members
    assert "Kind: Team member" in members  # the active filter chip
    ordered = browser.get("/people", params={"sort": "name", "desc": "1"}).text
    assert ordered.index("Zed Contact") < ordered.index("Alex Admin")


def test_an_unknown_type_route_is_not_found_and_strangers_are_refused(
    client: Client, catalog: Catalog
) -> None:
    assert client(DANA).get("/gadgets").status_code == 404
    assert client(DANA).get("/people/P-999").status_code == 404
    assert client(DANA).get("/people/O-1").status_code == 404
    stranger = client(DANA)
    stranger.cookies.clear()
    assert stranger.get("/people").status_code == 401


# -- SCR-102 new · edit ----------------------------------------------------------------------------


def test_creating_a_contact_runs_person_create_and_lands_on_its_detail(
    client: Client, service: Service
) -> None:
    browser = client(SAM)
    form = browser.get("/people/new").text
    assert 'name="kind"' in form and 'data-when-field="kind"' in form
    response = post(
        browser, "/people/new", {"name": "Vic Contact", "kind": "contact", "role": "admin"}
    )
    assert response.status_code == 303
    target = response.headers["location"]
    assert target.startswith("/people/P-") and target.endswith("?notice=created")
    page = browser.get(target).text
    assert "Vic Contact" in page and "만들었습니다." in page  # Sam reads Korean
    assert commits(service)[-1] == ("person.create", MEMBER, "web")
    created = as_object(
        service.read(ADMIN, Via.WEB, "person.get", {"id": target[8:].split("?")[0]})
    )
    assert created["fields"]["role"] is None  # member-only field


def test_a_refused_save_redraws_the_form_with_the_input_and_field_errors(
    client: Client, service: Service
) -> None:
    before = len(commits(service))
    response = post(
        client(DANA), "/people/new", {"name": "", "kind": "contact", "phone": "555-0100"}
    )
    assert response.status_code == 400
    assert "Some fields need attention." in response.text
    assert "This field is required." in response.text
    assert 'value="555-0100"' in response.text
    assert len(commits(service)) == before


def test_editing_saves_and_a_stale_base_ver_shows_the_conflict_and_keeps_the_input(
    client: Client, service: Service
) -> None:
    target = contact(service)
    browser = client(DANA)
    form = browser.get(f"/people/{target}/edit").text
    assert 'name="base_ver" value="1"' in form
    saved = post(
        browser,
        f"/people/{target}/edit",
        {"name": "Uma Renamed", "kind": "contact", "base_ver": "1"},
    )
    assert saved.status_code == 303 and saved.headers["location"].endswith("?notice=saved")
    service.apply(command("person.update", actor=ADMIN, target=target, name="Uma Elsewhere"))
    stale = post(
        browser, f"/people/{target}/edit", {"name": "Uma Mine", "kind": "contact", "base_ver": "2"}
    )
    assert stale.status_code == 409
    assert "Changed by Alex Admin" in stale.text and "reload to see the latest" in stale.text
    assert 'value="Uma Mine"' in stale.text


def test_a_member_cannot_edit_a_member_person_and_sees_no_edit_button(
    client: Client, service: Service
) -> None:
    browser = client(SAM)
    assert f'href="/people/{ADMIN}/edit"' not in browser.get(f"/people/{ADMIN}").text
    refused = post(
        browser,
        f"/people/{ADMIN}/edit",
        {"name": "Taken Over", "kind": "member", "role": "member", "active": "1"},
    )
    assert refused.status_code == 403


# -- SCR-101 detail: head, via, retract · restore --------------------------------------------------


def test_an_item_changed_by_ai_carries_the_via_chip_in_list_and_detail(
    client: Client, service: Service
) -> None:
    made = service.apply(
        command("person.create", via=Via.MCP, client="Claude", name="Ari Contact", kind="contact")
    ).target
    browser = client(DANA)
    assert "via Claude" in browser.get("/people").text
    detail = browser.get(f"/people/{made}").text
    assert "via Claude" in detail and "Updated" in detail and "by Bo Member" in detail
    assert made in detail


def test_retract_hides_the_item_and_only_an_admin_restores_it(
    client: Client, service: Service
) -> None:
    target = contact(service)
    member = client(SAM)
    missing_reason = post(member, f"/people/{target}/retract", {"reason": ""})
    assert missing_reason.status_code == 400 and "data-confirm" in missing_reason.text
    retracted = post(member, f"/people/{target}/retract", {"reason": "Duplicate entry"})
    assert retracted.status_code == 303
    assert "Uma Contact" not in member.get("/people").text
    assert "Uma Contact" in member.get("/people", params={"retracted": "1"}).text
    page = member.get(f"/people/{target}").text
    assert "Duplicate entry" in page and "/restore" not in page
    assert post(member, f"/people/{target}/restore", {}).status_code == 403
    admin = client(DANA)
    assert f'action="/people/{target}/restore"' in admin.get(f"/people/{target}").text
    assert post(admin, f"/people/{target}/restore", {}).status_code == 303
    assert "Uma Contact" in admin.get("/people").text
    assert [c[0] for c in commits(service)[-2:]] == ["person.retract", "person.restore"]


# -- relations panel -------------------------------------------------------------------------------


def test_relations_offer_only_allowed_types_and_add_then_remove(
    client: Client, service: Service
) -> None:
    person, company = contact(service), org(service, "Example Labs")
    service.apply(command("system.create", name="Example Tracker"))
    browser = client(DANA)
    page = browser.get(f"/people/{person}").text
    assert "Works at" in page and "Attended" not in page  # meeting is not a type here
    opened = browser.get(f"/people/{person}", params={"add": "works_at.out"}).text
    start = opened.index('class="rel-list candidates"')
    candidates = opened[start : opened.index("</ul>", start)]
    assert "Example Labs" in candidates and "Example Tracker" not in candidates
    assert "Bo Member" not in candidates  # people are not organizations
    added = post(
        browser, f"/people/{person}/links/add", {"rel": "works_at", "dir": "out", "other": company}
    )
    assert added.status_code == 303 and added.headers["location"].endswith("notice=linked")
    linked = browser.get(f"/people/{person}").text
    assert f'href="/orgs/{company}"' in linked
    assert "People who work here" in browser.get(f"/orgs/{company}").text
    removed = post(
        browser,
        f"/people/{person}/links/remove",
        {"rel": "works_at", "dir": "out", "other": company},
    )
    assert removed.status_code == 303
    assert f'href="/orgs/{company}"' not in browser.get(f"/people/{person}").text
    assert [c[0] for c in commits(service)[-2:]] == ["link.add", "link.remove"]


def test_a_relation_the_registry_does_not_allow_is_refused_on_the_page(
    client: Client, service: Service
) -> None:
    person, other = contact(service), contact(service, "Wen Contact")
    refused = post(
        client(DANA),
        f"/people/{person}/links/add",
        {"rel": "works_at", "dir": "out", "other": other},
    )
    assert refused.status_code == 400
    assert "These two items cannot be linked this way." in refused.text


def test_a_relation_mirrored_by_a_field_is_shown_but_changed_through_the_field(
    client: Client, service: Service
) -> None:
    company = service.apply(command("organization.create", name="Example Co", owner=MEMBER)).target
    page = client(DANA).get(f"/orgs/{company}").text
    assert f'href="/people/{MEMBER}"' in page
    assert "/links/remove" not in page and "add=owned_by.out" not in page


# -- external refs panel ---------------------------------------------------------------------------


def test_external_refs_are_added_shown_as_links_and_removed(
    client: Client, service: Service
) -> None:
    person = contact(service)
    browser = client(DANA)
    page = browser.get(f"/people/{person}").text
    assert "Do not copy client deliverables or raw numbers here." in page
    added = post(
        browser,
        f"/people/{person}/refs/add",
        {"label": "CRM record", "url": "https://crm.example.com/c/42", "ext_id": "C-42"},
    )
    assert added.status_code == 303
    page = browser.get(f"/people/{person}").text
    assert 'href="https://crm.example.com/c/42" rel="noopener noreferrer"' in page
    assert "<code>C-42</code>" in page
    ref = service.conn.execute("SELECT id FROM external_refs").fetchone()[0]
    assert post(browser, f"/people/{person}/refs/remove", {"ref": str(ref)}).status_code == 303
    assert "crm.example.com" not in browser.get(f"/people/{person}").text


def test_a_refused_ref_keeps_the_typed_values(client: Client, service: Service) -> None:
    person = contact(service)
    refused = post(
        client(DANA),
        f"/people/{person}/refs/add",
        {"label": "Old notes", "url": "ftp://files.example.com/x"},
    )
    assert refused.status_code == 400
    assert '<details class="ref-add" open>' in refused.text
    assert 'value="Old notes"' in refused.text


# -- responsive and the conditional field script ---------------------------------------------------


def test_screens_carry_the_mobile_top_bar_action_and_no_inline_script(
    client: Client, service: Service
) -> None:
    person = contact(service)
    browser = client(DANA)
    for path in ("/people", f"/people/{person}", "/people/new", f"/people/{person}/edit"):
        html = browser.get(path).text
        assert "<script>" not in html and "style=" not in html, path
    assert 'class="btn btn-primary btn-sm" href="/people/new"' in browser.get("/people").text
