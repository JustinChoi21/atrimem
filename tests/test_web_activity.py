"""Activity (SCR-050) · commit detail (SCR-051) · Review (SCR-005) in the console (REQ-070 ·
REQ-071 · REQ-074). Commits "by AI" are written through the service with `via=mcp` the way the MCP
endpoint writes them. Every name here is synthetic (REQ-001).
"""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from import_samples import import_command
from service_samples import ADMIN, MEMBER, command, counts, make_service
from starlette.testclient import TestClient
from test_web_entity_screens import post
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.viewer import Viewer
from atrium.app.wiring import build_console
from atrium.core.contracts.records import Via
from atrium.core.i18n import Catalog
from atrium.core.service import Service

pytestmark = pytest.mark.integration
Client = Callable[[Viewer], TestClient]
UNDO_FORM = 'action="/activity/{seq}/undo"'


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


def _by_ai(service: Service, name: str, actor: str = MEMBER) -> int:
    created = service.apply(
        command("organization.create", actor=actor, via=Via.MCP, client="Claude", name=name)
    )
    return created.seq


# -- SCR-050 Activity ------------------------------------------------------------------------------


def test_activity_shows_each_commit_with_who_path_summary_and_target(
    client: Client, service: Service
) -> None:
    web = service.apply(command("person.create", actor=ADMIN, name="Uma Contact", kind="contact"))
    ai = _by_ai(service, "Robot Works")
    html = client(DANA).get("/activity").text
    assert "Alex Admin created Person Uma Contact" in html  # the generic `activity.created`
    assert "Robot Works" in html
    assert "via Claude" in html  # the AI client's name on the path chip
    assert '<span class="via">Web</span>' in html
    assert f'href="/people/{web.target}"' in html
    assert f'href="/activity/{ai}"' in html
    assert 'href="/activity" aria-current="page"' in html  # Activity is in the sidebar
    assert "Include retracted" not in html


def test_activity_filters_by_path_and_type(client: Client, service: Service) -> None:
    service.apply(command("organization.create", actor=ADMIN, name="Web Works"))
    _by_ai(service, "Robot Works")
    service.apply(command("person.create", name="Uma Contact", kind="contact"))
    ai_only = client(DANA).get("/activity?path=ai").text
    assert "Robot Works" in ai_only and "Web Works" not in ai_only
    assert "Path: AI" in ai_only  # the active filter chip
    people = client(DANA).get("/activity?type=person").text
    assert "Uma Contact" in people and "Robot Works" not in people
    empty = client(DANA).get("/activity?q=nothing-matches").text
    assert "No matches" in empty


def test_activity_speaks_korean_for_a_korean_member(client: Client, service: Service) -> None:
    service.apply(command("person.create", actor=MEMBER, name="Uma Contact", kind="contact"))
    html = client(SAM).get("/activity").text
    assert "Bo Member — 사람 Uma Contact 만듦" in html
    assert "되돌리기" in html


# -- Undo ------------------------------------------------------------------------------------------


def test_undo_from_activity_writes_a_new_commit_and_returns_with_a_notice(
    client: Client, service: Service
) -> None:
    created = service.apply(command("organization.create", actor=ADMIN, name="Undo Works"))
    browser = client(DANA)
    assert UNDO_FORM.format(seq=created.seq) in browser.get("/activity").text
    done = post(browser, f"/activity/{created.seq}/undo", {"cmd": "u1", "next": "/activity"})
    assert done.status_code == 303 and done.headers["location"] == "/activity?notice=undone"
    undo_of = service.conn.execute("SELECT undo_of FROM commits ORDER BY seq DESC").fetchone()
    assert undo_of == (created.seq,)
    page = browser.get("/activity?notice=undone").text
    assert "Undone. The old values are back" in page
    assert f"Alex Admin undid #{created.seq} (Undo Works)" in page


def test_a_blocked_undo_is_greyed_out_with_its_reason(client: Client, service: Service) -> None:
    org = service.apply(command("organization.create", actor=MEMBER, name="First Name"))
    first = service.apply(command("organization.update", target=org.target, name="Second"))
    service.apply(command("organization.update", target=org.target, name="Third"))
    html = client(SAM).get("/activity").text
    assert UNDO_FORM.format(seq=first.seq) not in html
    assert f'title="그 뒤에 {org.target}이(가) 바뀌어 되돌릴 수 없습니다."' in html
    refused = post(client(SAM), f"/activity/{first.seq}/undo", {"cmd": "u2"})
    assert refused.status_code == 409
    assert "되돌릴 수 없습니다" in refused.text


def test_a_member_cannot_undo_someone_elses_change(client: Client, service: Service) -> None:
    admins = service.apply(command("organization.create", actor=ADMIN, name="Admin Works"))
    html = client(SAM).get("/activity").text
    assert UNDO_FORM.format(seq=admins.seq) not in html
    before = counts(service)
    refused = post(client(SAM), f"/activity/{admins.seq}/undo", {"cmd": "u3"})
    assert refused.status_code == 403 and counts(service) == before


# -- SCR-051 commit detail -------------------------------------------------------------------------


def test_commit_detail_shows_values_before_and_after_and_the_command_id(
    client: Client, service: Service
) -> None:
    uma = service.apply(command("person.create", actor=ADMIN, name="Old Name", kind="contact"))
    renamed = service.apply(
        command("person.update", actor=ADMIN, target=uma.target, name="New Name", cmd="c-9")
    )
    html = client(DANA).get(f"/activity/{renamed.seq}").text
    assert "Change #" in html and "<code>c-9</code>" in html
    assert "<code>person.updated</code>" in html
    assert "Alex Admin changed Name of New Name" in html
    assert ">Name<" in html and "Old Name" in html and "New Name" in html
    post(client(DANA), f"/activity/{renamed.seq}/undo", {"cmd": "u4"})
    after = client(DANA).get(f"/activity/{renamed.seq}").text
    assert "Undone by" in after
    assert client(DANA).get("/activity/999").status_code == 404


# -- SCR-005 Review --------------------------------------------------------------------------------


def test_review_lists_ai_changes_since_the_viewers_mark_and_badges_the_sidebar(
    client: Client, service: Service
) -> None:
    service.apply(command("organization.create", actor=ADMIN, name="Typed By Hand"))
    ai = _by_ai(service, "Robot Works")
    browser = client(DANA)
    html = browser.get("/review").text
    assert "Robot Works" in html and "Typed By Hand" not in html
    assert '<span class="nav-badge">1</span>' in html
    assert UNDO_FORM.format(seq=ai) in html  # Undo right from Review
    home = browser.get("/").text  # Today (#158): Review is one count and a link away
    assert "Robot Works" not in home and 'href="/review">Open Review</a>' in home


def test_mark_all_as_seen_clears_review_for_that_viewer_only_without_a_commit(
    client: Client, service: Service
) -> None:
    ai = _by_ai(service, "Robot Works")
    before = counts(service)
    seen = post(client(DANA), "/review/seen", {"upto": str(ai), "next": "/review"})
    assert seen.status_code == 303 and seen.headers["location"] == "/review?notice=seen"
    assert counts(service) == before  # user_prefs only — nothing in the change log
    assert "Nothing to review" in client(DANA).get("/review").text
    assert "Robot Works" in client(SAM).get("/review").text  # Sam has not looked yet
    _by_ai(service, "Later Works")
    later = client(DANA).get("/review").text
    assert "Later Works" in later and "Robot Works" not in later


def test_an_objects_updated_line_links_to_its_last_commit(client: Client, service: Service) -> None:
    uma = service.apply(command("person.create", actor=ADMIN, name="Uma Contact", kind="contact"))
    html = client(DANA).get(f"/people/{uma.target}").text
    assert f'class="entity-updated" href="/activity/{uma.seq}"' in html


# -- an import commit (#82) ------------------------------------------------------------------------


def test_the_detail_of_an_import_commit_with_hundreds_of_events_opens(
    tmp_path: Path, catalog: Catalog
) -> None:
    service = make_service(
        tmp_path / "import", enabled=("organization", "system", "page"), any_thread=True
    )
    pages = {f"Page {n:03d}": f"Synthetic page {n}.\n" for n in range(150)}
    applied = service.apply(import_command(service, pages, {}))
    routes = {t.name: f"/{t.route}" for t in service.active.types}
    console = build_console(
        synthetic_settings(type_routes=routes),
        catalog,
        cookie_auth({DANA.id: DANA}),
        service=service,
    )
    with TestClient(console.app(), base_url="https://atrium.example.com") as browser:
        browser.cookies.set(SESSION_COOKIE, DANA.id)
        detail = browser.get(f"/activity/{applied.seq}")
        listing = browser.get("/activity")
    service.conn.close()
    assert detail.status_code == 200 and listing.status_code == 200
    assert "Showing the first 200 of 300 events of this change." in detail.text
    assert detail.text.count('class="panel"') == 200
    assert "Alex Admin imported 150 pages from sample-wiki (150 new, 0 updated)" in listing.text
    assert UNDO_FORM.format(seq=applied.seq) in detail.text
