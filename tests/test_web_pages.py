"""Pages' console screens (SCR-077 · REQ-106 · REQ-028·029) over a synthetic workspace.

The list (kind badge · title with its summary · about · updated, filtered by kind) with Korean
search over the summary and the latest body, the detail with the kind badge, the summary, the
rendered markdown and "Revision n · … by …", Edit as a new revision (stale forms refused), History
with a picked revision, and the screens answering 404 while Pages are switched off. Every name and
text here is synthetic (REQ-001).
"""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from page_samples import (
    NEW_WORD,
    OLD_WORD,
    ONE_LETTER_WORD,
    PARTICLE_WORD,
    TWO_LETTER_WORD,
    WIKI_BODY_V1,
    WIKI_BODY_V2,
    WIKI_TITLE,
)
from service_samples import ALL_TYPES, as_object, command, make_service
from starlette.testclient import TestClient
from test_web_tasks import commit_count, post
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.viewer import Viewer
from atrium.app.wiring import build_console
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.i18n import Catalog
from atrium.core.service import Service

pytestmark = pytest.mark.integration
Client = Callable[[Viewer], TestClient]
OTHER_TITLE = "회의 진행 방법"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    found = make_service(tmp_path, enabled=(*ALL_TYPES, "page"), any_thread=True)
    yield found
    found.conn.close()


def _client(service: Service, catalog: Catalog, made: list[TestClient]) -> Client:
    def make(viewer: Viewer) -> TestClient:
        routes = {t.name: f"/{t.route}" for t in service.active.types}
        auth = cookie_auth({v.id: v for v in (DANA, SAM)})
        console = build_console(
            synthetic_settings(type_routes=routes), catalog, auth, service=service
        )
        made.append(TestClient(console.app(), base_url="https://atrium.example.com"))
        made[-1].cookies.set(SESSION_COOKIE, viewer.id)
        return made[-1]

    return make


@pytest.fixture
def client(service: Service, catalog: Catalog) -> Iterator[Client]:
    made: list[TestClient] = []
    yield _client(service, catalog, made)
    for each in made:
        each.close()


def page(service: Service, title: str = WIKI_TITLE, body: str = WIKI_BODY_V1) -> str:
    return service.apply(command("page.create", actor=SAM.id, title=title, body=body)).target


def fields(service: Service, page_id: str) -> dict[str, JsonValue]:
    found = as_object(service.read(SAM.id, Via.WEB, "page.get", {"id": page_id}))
    return as_object(found["fields"])


# -- list ------------------------------------------------------------------------------------------


def test_the_list_shows_title_about_and_updated(client: Client, service: Service) -> None:
    page_id = page(service)
    task_id = service.apply(command("task.create", title="Prepare the kickoff")).target
    service.apply(command("link.add", args={"from": page_id, "rel": "about", "to": task_id}))
    html = client(DANA).get("/pages").text
    assert f'href="/pages/{page_id}"' in html and WIKI_TITLE in html
    assert f'href="/tasks/{task_id}"' in html and "Prepare the kickoff" in html
    assert ">About<" in html and ">Updated ↓<" in html and 'href="/pages/new"' in html
    assert ">Kind<" in html


def test_the_empty_list_invites_a_first_page(client: Client) -> None:
    html = client(DANA).get("/pages").text
    assert "No pages yet" in html and '<details class="help">' in html


@pytest.mark.parametrize("query", [PARTICLE_WORD, TWO_LETTER_WORD, ONE_LETTER_WORD, OLD_WORD])
def test_list_search_finds_korean_words_in_the_long_body(
    client: Client, service: Service, query: str
) -> None:
    page(service)
    page(service, OTHER_TITLE, "안건은 미리 공유한다.")
    html = client(SAM).get("/pages", params={"q": query}).text
    assert WIKI_TITLE in html and OTHER_TITLE not in html
    assert "페이지" in html  # the Korean member sees Korean labels


def test_list_search_stops_finding_a_word_once_a_revision_removes_it(
    client: Client, service: Service
) -> None:
    page_id = page(service)
    service.apply(command("page.revise", target=page_id, body=WIKI_BODY_V2))
    assert WIKI_TITLE not in client(DANA).get("/pages", params={"q": OLD_WORD}).text
    assert WIKI_TITLE in client(DANA).get("/pages", params={"q": NEW_WORD}).text


def test_list_search_puts_the_title_match_first_even_when_its_title_sorts_last(
    client: Client, service: Service
) -> None:
    page(service, "Archive", "The expense report lists each expense. " * 10)
    page(service, "Zulu expense policy", "Who approves what.")
    ranked = client(DANA).get("/pages", params={"q": "expense"}).text
    assert ranked.index("Zulu expense policy") < ranked.index(">Archive<")
    by_title = client(DANA).get("/pages", params={"q": "expense", "sort": "title"}).text
    assert by_title.index(">Archive<") < by_title.index("Zulu expense policy")


def test_the_list_opens_newest_first_and_the_updated_header_flips_it(
    client: Client, service: Service
) -> None:
    alpha = page(service, "Alpha", "First written.")
    page(service, "Bravo", "Second written.")
    page(service, "Charlie", "Third written.")
    service.apply(command("page.revise", target=alpha, body="Changed last."))
    html = client(DANA).get("/pages").text
    assert html.index(">Alpha<") < html.index(">Charlie<") < html.index(">Bravo<")
    assert '<a href="/pages?sort=updated_at" aria-sort="descending">Updated ↓</a>' in html
    assert '<a href="/pages?sort=title">Title</a>' in html
    assert 'name="sort"' not in html  # the search form leaves the order to the rank (#111)
    rising = client(DANA).get("/pages", params={"sort": "updated_at"}).text
    assert rising.index(">Bravo<") < rising.index(">Charlie<") < rising.index(">Alpha<")
    assert 'href="/pages?sort=updated_at&amp;desc=1" aria-sort="ascending">Updated ↑' in rising
    by_title = client(DANA).get("/pages", params={"sort": "title"}).text
    assert by_title.index(">Alpha<") < by_title.index(">Bravo<") < by_title.index(">Charlie<")
    assert 'aria-sort="ascending">Title ↑' in by_title and "Updated ↓" not in by_title


def test_list_search_ranks_an_older_title_match_above_a_newer_body_match(
    client: Client, service: Service
) -> None:
    page(service, "Zulu expense policy", "Who approves what.")
    page(service, "Archive", "The expense report lists each expense. " * 10)
    html = client(DANA).get("/pages", params={"q": "expense"}).text
    assert html.index("Zulu expense policy") < html.index(">Archive<")
    assert 'aria-sort="descending"' not in html


@pytest.mark.parametrize("spelling", ["{id}", "{lower}", "  {id} "])
def test_list_search_for_a_page_id_shows_that_page_first_then_its_mentions(
    client: Client, service: Service, spelling: str
) -> None:
    named = page(service, "Kickoff plan", "Agenda and owners.")
    page(service, "Weekly notes", f"We agreed on {named} today.")
    page(service, "Unrelated", "Nothing here.")
    query = spelling.format(id=named, lower=named.lower())
    html = client(DANA).get("/pages", params={"q": query}).text
    assert html.index(f'href="/pages/{named}"') < html.index("Weekly notes")
    assert "Unrelated" not in html


# -- detail ----------------------------------------------------------------------------------------


def test_the_detail_renders_the_markdown_body_and_the_revision_line(
    client: Client, service: Service
) -> None:
    page_id = page(service, "Release checklist", "## Steps\n\n- **Tag** the build\n- Run `make`")
    html = client(DANA).get(f"/pages/{page_id}").text
    assert "<h3>Steps</h3>" in html and "<li><strong>Tag</strong> the build</li>" in html
    assert "<code>make</code>" in html
    assert "Revision 1 · " in html and " by Bo Member</a>" in html  # SAM is P-2 (Bo) in the data
    assert f'href="/pages/{page_id}/history"' in html and f'href="/pages/{page_id}/edit"' in html


def test_the_body_cannot_inject_markup(client: Client, service: Service) -> None:
    body = '<script>alert(1)</script> [x](javascript:alert(1)) <img src=x onerror="alert(1)">'
    html = client(DANA).get(f"/pages/{page(service, 'Unsafe sample', body)}").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert 'href="javascript:' not in html and "<img" not in html


def test_a_revision_made_by_the_ai_says_so(client: Client, service: Service) -> None:
    page_id = page(service)
    service.apply(
        command(
            "page.revise",
            actor=SAM.id,
            via=Via.MCP,
            client="Claude",
            target=page_id,
            body="새 본문",
        )
    )
    html = client(DANA).get(f"/pages/{page_id}").text
    assert "Revision 2" in html and "via Claude" in html


# -- edit = a new revision -------------------------------------------------------------------------


def test_edit_shows_the_form_with_the_current_body(client: Client, service: Service) -> None:
    page_id = page(service, "Short page", "첫 본문")
    html = client(DANA).get(f"/pages/{page_id}/edit").text
    assert f'action="/pages/{page_id}/edit"' in html and 'name="base_ver" value="1"' in html
    assert 'id="f-body"' in html and "첫 본문" in html


def test_saving_the_edit_form_makes_the_next_revision(client: Client, service: Service) -> None:
    page_id = page(service, "Short page", "첫 본문")
    before = commit_count(service)
    form = {"title": "Short page", "body": "둘째 본문", "base_ver": "1", "cmd": "e1"}
    response = post(client(DANA), f"/pages/{page_id}/edit", form)
    assert response.status_code == 303
    assert response.headers["location"] == f"/pages/{page_id}?notice=revised"
    assert commit_count(service) == before + 1
    assert fields(service, page_id)["body"] == "둘째 본문"
    html = client(DANA).get(f"/pages/{page_id}?notice=revised").text
    assert "Saved as a new revision." in html and "Revision 2" in html


def test_a_stale_edit_form_is_refused_and_keeps_what_was_typed(
    client: Client, service: Service
) -> None:
    page_id = page(service, "Short page", "첫 본문")
    service.apply(command("page.revise", target=page_id, body="다른 사람이 고친 본문"))
    form = {"title": "Short page", "body": "내가 고친 본문", "base_ver": "1", "cmd": "e2"}
    response = post(client(DANA), f"/pages/{page_id}/edit", form)
    assert response.status_code == 409
    assert "내가 고친 본문" in response.text and "Reload" in response.text
    assert fields(service, page_id)["body"] == "다른 사람이 고친 본문"


def test_a_double_submit_saves_one_revision(client: Client, service: Service) -> None:
    page_id = page(service, "Short page", "첫 본문")
    form = {"title": "Short page", "body": "둘째 본문", "base_ver": "1", "cmd": "same"}
    browser = client(DANA)
    post(browser, f"/pages/{page_id}/edit", form)
    post(browser, f"/pages/{page_id}/edit", form)
    history = as_object(service.read(DANA.id, Via.WEB, "page.history", {"id": page_id}))
    assert len(history["items"]) == 2


# -- history ---------------------------------------------------------------------------------------


def test_history_lists_revisions_and_shows_the_picked_one(client: Client, service: Service) -> None:
    page_id = page(service)
    service.apply(command("page.revise", target=page_id, body=WIKI_BODY_V2))
    listed = client(DANA).get(f"/pages/{page_id}/history").text
    assert "2 revisions" in listed and "Latest" in listed and "Pick a revision" in listed
    assert f'href="/pages/{page_id}/history?rev=1"' in listed
    old = client(DANA).get(f"/pages/{page_id}/history?rev=1").text
    assert f"{page_id}.r1" in old and OLD_WORD in old and NEW_WORD not in old


def test_history_of_a_missing_revision_or_page_is_404(client: Client, service: Service) -> None:
    page_id = page(service)
    assert client(DANA).get(f"/pages/{page_id}/history?rev=7").status_code == 404
    assert client(DANA).get("/pages/W-99/history").status_code == 404
    assert client(DANA).get("/pages/T-1/history").status_code == 404


# -- kind and summary (#43) ------------------------------------------------------------------------

GUIDE_SUMMARY = "새 고객을 받을 때 따라 하는 순서"


def described(service: Service, title: str, kind: str | None, summary: str | None) -> str:
    page_id = page(service, title, "본문")
    service.apply(command("page.revise", target=page_id, kind=kind, summary=summary))
    return page_id


def test_the_list_shows_the_kind_badge_and_the_summary_under_the_title(
    client: Client, service: Service
) -> None:
    described(service, WIKI_TITLE, "guide", GUIDE_SUMMARY)
    page(service, OTHER_TITLE, "본문")
    html = client(DANA).get("/pages").text
    assert '<span class="badge badge-accent page-kind">Guide</span>' in html
    assert f'<p class="page-summary">{GUIDE_SUMMARY}</p>' in html
    assert '<p class="page-summary muted">No summary</p>' in html


def test_the_list_filters_by_kind(client: Client, service: Service) -> None:
    described(service, WIKI_TITLE, "guide", None)
    described(service, OTHER_TITLE, "policy", None)
    html = client(DANA).get("/pages", params={"kind": "policy"}).text
    assert OTHER_TITLE in html and WIKI_TITLE not in html
    assert '<select name="kind">' in html and '<option value="policy" selected>' in html
    assert "Kind: Policy" in html  # the active-filter chip
    assert WIKI_TITLE in client(DANA).get("/pages", params={"kind": "nonsense"}).text


def test_the_list_search_finds_a_word_only_in_the_summary(client: Client, service: Service) -> None:
    described(service, WIKI_TITLE, None, GUIDE_SUMMARY)
    page(service, OTHER_TITLE, "안건은 미리 공유한다.")
    html = client(SAM).get("/pages", params={"q": "따라 하는"}).text
    assert WIKI_TITLE in html and OTHER_TITLE not in html


def test_the_detail_shows_the_kind_badge_and_the_summary(client: Client, service: Service) -> None:
    page_id = described(service, WIKI_TITLE, "reference", GUIDE_SUMMARY)
    html = client(DANA).get(f"/pages/{page_id}").text
    assert '<span class="badge badge-accent">Reference</span>' in html
    assert f'<p class="page-summary page-summary-lead">{GUIDE_SUMMARY}</p>' in html
    bare = client(DANA).get(f"/pages/{page(service, OTHER_TITLE, '본문')}").text
    assert "No summary" in bare and "badge-accent" not in bare


def test_korean_labels_for_kind_and_summary(client: Client, service: Service) -> None:
    page_id = described(service, WIKI_TITLE, "status", None)
    listed = client(SAM).get("/pages").text
    assert "상태 문서" in listed and "요약 없음" in listed and ">종류<" in listed
    form = client(SAM).get(f"/pages/{page_id}/edit").text
    assert "절차·안내" in form and ">요약" in form


def test_the_edit_form_offers_kind_and_summary(client: Client, service: Service) -> None:
    page_id = described(service, WIKI_TITLE, "goal", GUIDE_SUMMARY)
    html = client(DANA).get(f"/pages/{page_id}/edit").text
    assert '<select id="f-kind" name="kind">' in html and '<option value="goal" selected>' in html
    assert 'id="f-summary"' in html and 'maxlength="200"' in html and GUIDE_SUMMARY in html


def test_saving_kind_and_summary_in_the_edit_form_keeps_the_body_and_its_revision(
    client: Client, service: Service
) -> None:
    page_id = page(service, "Short page", "첫 본문")
    form = {
        "title": "Short page",
        "body": "첫 본문",
        "kind": "guide",
        "summary": GUIDE_SUMMARY,
        "base_ver": "1",
        "cmd": "k1",
    }
    response = post(client(DANA), f"/pages/{page_id}/edit", form)
    assert response.status_code == 303
    assert response.headers["location"] == f"/pages/{page_id}?notice=saved"
    assert "Saved." in client(DANA).get(response.headers["location"]).text
    saved = fields(service, page_id)
    assert (saved["kind"], saved["summary"], saved["body"]) == ("guide", GUIDE_SUMMARY, "첫 본문")
    history = as_object(service.read(DANA.id, Via.WEB, "page.history", {"id": page_id}))
    assert len(history["items"]) == 1
    activity = client(DANA).get("/activity").text
    assert "changed the kind or summary of" in activity


def test_clearing_the_kind_in_the_edit_form_leaves_the_page_unclassified(
    client: Client, service: Service
) -> None:
    page_id = described(service, "Short page", "log", GUIDE_SUMMARY)
    form = {"title": "Short page", "body": "본문", "kind": "", "summary": "", "cmd": "k2"}
    assert post(client(DANA), f"/pages/{page_id}/edit", form).status_code == 303
    saved = fields(service, page_id)
    assert (saved["kind"], saved["summary"]) == (None, None)


def test_a_long_summary_in_the_edit_form_is_refused_and_kept(
    client: Client, service: Service
) -> None:
    page_id = page(service, "Short page", "첫 본문")
    long_summary = "가" * 201
    form = {"title": "Short page", "body": "첫 본문", "summary": long_summary, "cmd": "k3"}
    response = post(client(DANA), f"/pages/{page_id}/edit", form)
    assert response.status_code == 400
    assert long_summary in response.text and "field-error" in response.text
    assert fields(service, page_id)["summary"] is None


def test_a_new_page_can_be_made_with_kind_and_summary(client: Client, service: Service) -> None:
    form = {
        "title": "New guide",
        "body": "",
        "kind": "guide",
        "summary": GUIDE_SUMMARY,
        "cmd": "n1",
    }
    response = post(client(DANA), "/pages/new", form)
    assert response.status_code == 303
    page_id = response.headers["location"].split("?")[0].rsplit("/", 1)[1]
    saved = fields(service, page_id)
    assert (saved["kind"], saved["summary"]) == ("guide", GUIDE_SUMMARY)


# -- switched off ----------------------------------------------------------------------------------


def test_page_screens_answer_404_while_pages_are_switched_off(
    tmp_path: Path, catalog: Catalog
) -> None:
    service = make_service(tmp_path, any_thread=True)
    made: list[TestClient] = []
    try:
        browser = _client(service, catalog, made)(DANA)
        assert browser.get("/pages").status_code == 404
        assert browser.get("/pages/W-1/history").status_code == 404
        assert post(browser, "/pages/W-1/edit", {"body": "x"}).status_code == 404
    finally:
        for each in made:
            each.close()
        service.conn.close()
