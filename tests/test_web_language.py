"""The sidebar's language switch (issue 170): the locale code next to the member's name posts
`POST /nav/language`, which runs `person.set_locale` as the member — their own person `locale` is
the one store of their language — and answers 303 back to a same-site path (works without JS).
Every name here is synthetic (REQ-001).
"""

import re
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx2
import pytest
from auth_samples import DANA_EMAIL, SAM_EMAIL, AuthWorkspace, auth_workspace, synthetic_password
from starlette.testclient import TestClient
from web_samples import synthetic_settings

from atrium.app.web.routes import NOT_DATA_POSTS, ROUTES
from atrium.app.web.security import CSRF_COOKIE, CSRF_FIELD, SESSION_COOKIE
from atrium.app.web.sessions import SessionAuth
from atrium.app.wiring import build_console
from atrium.core.contracts.records import Command, Via
from atrium.core.i18n import Catalog
from atrium.core.service import RejectCode, Rejected

pytestmark = pytest.mark.integration
KEY = bytes(range(32))  # synthetic session key
MakeClient = Callable[[], TestClient]
_LANG = re.compile(r'<html lang="([a-z]+)"')


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[AuthWorkspace]:
    found = auth_workspace(tmp_path)
    workspace = next(found)
    workspace.set_password(workspace.dana, synthetic_password("d"))
    workspace.set_password(workspace.sam, synthetic_password("s"))
    yield workspace
    next(found, None)


@pytest.fixture
def make_client(ws: AuthWorkspace, catalog: Catalog) -> Iterator[MakeClient]:
    made: list[TestClient] = []

    def make() -> TestClient:
        auth = SessionAuth(ws.accounts, KEY)
        console = build_console(
            synthetic_settings(), catalog, auth, ws.accounts, service=ws.service
        )
        made.append(TestClient(console.app(), base_url="https://atrium.example.com"))
        return made[-1]

    yield make
    for each in made:
        each.close()


def _lang(html: str) -> str:
    found = _LANG.search(html)
    assert found is not None
    return found.group(1)


def _sign_in(client: TestClient, email: str, tag: str) -> None:
    client.get("/login")
    data = {"email": email, "password": synthetic_password(tag), CSRF_FIELD: _token(client)}
    assert client.post("/login", data=data, follow_redirects=False).status_code == 303


def _token(client: TestClient) -> str:
    html = client.get("/").text if SESSION_COOKIE in client.cookies else ""
    found = re.search(rf'name="{CSRF_FIELD}" value="([^"]+)"', html)
    return found.group(1) if found else client.cookies[CSRF_COOKIE]


def _switch(
    client: TestClient,
    locale: str,
    back: str | None = "/",
    csrf: bool = True,
    **extra: str,
) -> httpx2.Response:
    data = {"locale": locale, **extra}
    if back is not None:
        data["next"] = back
    if csrf:
        data[CSRF_FIELD] = _token(client)
    return client.post("/nav/language", data=data, follow_redirects=False)


def _locale(ws: AuthWorkspace, person_id: str) -> str | None:
    row = ws.conn.execute("SELECT locale FROM persons WHERE id = ?", (person_id,)).fetchone()
    return None if row[0] is None else str(row[0])


def _commits(ws: AuthWorkspace) -> int:
    return ws.count("SELECT count(*) FROM commits")


def _review_badge(client: TestClient) -> int:
    """The Review count the member sees: the sidebar badge on the Review item (none = 0)."""
    html = client.get("/people").text
    item = re.search(r'href="/review"[^>]*>(.*?)</a>', html, re.S)
    assert item is not None
    badge = re.search(r'<span class="nav-badge">(\d+)</span>', item.group(1))
    return int(badge.group(1)) if badge else 0


# -- switching -----------------------------------------------------------------------------------


def test_the_switch_changes_the_language_and_the_members_locale_field(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    assert _lang(client.get("/people").text) == "en"  # empty locale → the install default
    response = _switch(client, "ko", "/people")
    assert response.status_code == 303 and response.headers["location"] == "/people"
    assert _locale(ws, ws.sam) == "ko"
    assert _lang(client.get("/people").text) == "ko"
    assert _switch(client, "en").status_code == 303
    assert _locale(ws, ws.sam) == "en" and _lang(client.get("/").text) == "en"


def test_the_language_outlives_the_session(make_client: MakeClient, ws: AuthWorkspace) -> None:
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    _switch(client, "ko")
    client.post("/logout", data={CSRF_FIELD: _token(client)})
    again = make_client()  # a new browser, a new session
    _sign_in(again, SAM_EMAIL, "s")
    assert _lang(again.get("/").text) == "ko"
    other = make_client()
    _sign_in(other, DANA_EMAIL, "d")
    assert _lang(other.get("/").text) == "en"  # one member's language is theirs alone


def test_the_switch_is_one_person_update_by_the_member_through_the_web(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    before = _commits(ws)
    _switch(client, "ko")
    assert _commits(ws) == before + 1
    action, actor, via = ws.conn.execute(
        "SELECT action, actor, via FROM commits ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert (action, actor, via) == ("person.set_locale", ws.sam, "web")
    activity = client.get("/activity").text
    # the common "updated" line, by the member, in the language they just chose
    assert '<td data-label="변경">Sam Example — Sam Example의 언어 바꿈</td>' in activity


def test_the_switch_does_not_raise_the_review_count(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    ws.service.apply(
        Command(
            cmd="test-ai-contact",
            action="person.create",
            actor=ws.dana,
            via=Via.MCP,
            client="Synthetic client",
            args={"name": "Vic Contact", "kind": "contact"},
        )
    )
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    admin = make_client()
    _sign_in(admin, DANA_EMAIL, "d")
    assert _review_badge(client) == 1 and _review_badge(admin) == 1  # one AI change waits
    _switch(client, "ko")
    assert _review_badge(client) == 1
    _switch(client, "en")
    assert _review_badge(client) == 1 and _review_badge(admin) == 1


def test_a_plain_member_switches_though_person_update_would_refuse_them(
    ws: AuthWorkspace,
) -> None:
    def own(action: str) -> Command:
        return Command(
            f"test-{action}", action, ws.sam, Via.WEB, target=ws.sam, args={"locale": "ko"}
        )

    with pytest.raises(Rejected) as refused:
        ws.service.apply(own("person.update"))
    assert refused.value.code is RejectCode.FORBIDDEN
    ws.service.apply(own("person.set_locale"))
    assert _locale(ws, ws.sam) == "ko"


# -- only the member's own language, and nothing else ---------------------------------------------


def test_the_route_ignores_any_other_field_and_any_other_person(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    _switch(client, "ko", target=ws.dana, name="Renamed", role="admin")
    assert _locale(ws, ws.sam) == "ko"
    assert _locale(ws, ws.dana) is None
    name, role = ws.conn.execute(
        "SELECT name, role FROM persons WHERE id = ?", (ws.sam,)
    ).fetchone()
    assert (name, role) == ("Sam Example", "member")


@pytest.mark.parametrize(
    ("args", "target_is_other", "code"),
    [
        ({"locale": "ko"}, True, RejectCode.FORBIDDEN),  # someone else's record — even an admin
        ({"locale": "ko", "name": "Renamed"}, False, RejectCode.INVALID),
        ({"locale": "x" * 40}, False, RejectCode.INVALID),  # longer than the field allows
        ({"locale": ""}, False, RejectCode.INVALID),
        ({}, False, RejectCode.INVALID),
    ],
)
def test_set_locale_takes_only_the_callers_own_locale(
    ws: AuthWorkspace, args: dict[str, str], target_is_other: bool, code: RejectCode
) -> None:
    target = ws.sam if target_is_other else ws.dana
    before = _commits(ws)
    with pytest.raises(Rejected) as refused:
        ws.service.apply(
            Command("test-refused", "person.set_locale", ws.dana, Via.WEB, target=target, args=args)
        )
    assert refused.value.code is code
    assert _commits(ws) == before


def test_set_locale_refuses_a_sensitive_value_as_person_update_does(ws: AuthWorkspace) -> None:
    secret = "123-45-6789"  # a synthetic SSN-shaped value (REQ-008)

    def attempt(action: str, actor: str) -> Rejected:
        with pytest.raises(Rejected) as refused:
            ws.service.apply(
                Command(
                    f"test-{action}", action, actor, Via.WEB, target=actor, args={"locale": secret}
                )
            )
        return refused.value

    by_update = attempt("person.update", ws.dana)  # an admin's own record — the common update
    by_switch = attempt("person.set_locale", ws.sam)
    for refused in (by_update, by_switch):
        assert refused.code is RejectCode.INVALID
        assert [(e.field, e.code) for e in refused.errors] == [("locale", "sensitive")]
    assert by_switch.errors[0].params == by_update.errors[0].params
    assert _locale(ws, ws.sam) is None and _locale(ws, ws.dana) is None


def test_set_locale_is_never_run_by_an_ai(ws: AuthWorkspace) -> None:
    entry = ws.service.catalog["person.set_locale"]
    assert entry.mcp_tool is None
    with pytest.raises(Rejected) as refused:
        ws.service.apply(
            Command(
                "test-mcp",
                "person.set_locale",
                ws.sam,
                Via.MCP,
                target=ws.sam,
                args={"locale": "ko"},
            )
        )
    assert refused.value.code is RejectCode.HUMAN_ONLY


def test_an_unknown_or_unchanged_locale_writes_nothing(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    before = _commits(ws)
    for wanted in ("fr", "", "ko-KR", "x" * 40):
        response = _switch(client, wanted, "/people")
        assert response.status_code == 303 and response.headers["location"] == "/people"
    assert _commits(ws) == before and _locale(ws, ws.sam) is None
    _switch(client, "ko")
    after = _commits(ws)
    assert _switch(client, "ko").status_code == 303  # the same language again: no commit
    assert _commits(ws) == after


# -- without JS ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "back",
    ["//evil.example/", "https://evil.example/", "javascript:alert(1)", "evil.example", "", None],
)
def test_a_foreign_or_missing_return_target_goes_home(
    make_client: MakeClient, back: str | None
) -> None:
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    assert _switch(client, "ko", back).headers["location"] == "/"


def test_the_switch_refuses_a_post_without_csrf_or_without_a_session(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    assert _switch(client, "ko", csrf=False).status_code == 403
    assert make_client().post("/nav/language", data={"locale": "ko"}).status_code == 401
    assert _locale(ws, ws.sam) is None


def test_the_route_is_in_the_ledger_as_a_session_data_post() -> None:
    spec = next(r for r in ROUTES if r.path == "/nav/language")
    assert spec.access.value == "session" and spec.methods == frozenset({"POST"})
    assert spec.action == "person.set_locale" and spec.needs_csrf
    assert spec.name not in NOT_DATA_POSTS  # it writes company data — a commit


# -- the control in the sidebar ------------------------------------------------------------------


def test_the_code_next_to_the_name_is_the_switch_with_a_full_name(
    make_client: MakeClient,
) -> None:
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    html = client.get("/people").text
    assert 'action="/nav/language"' in html
    assert 'name="next" value="/people"' in html
    assert 'name="locale" value="ko"' in html  # asks for the other one
    assert (
        '>EN<span class="visually-hidden"> Language: English. Switch to '
        '<span lang="ko">한국어</span></span></button>'
    ) in html


def test_the_switch_is_labelled_in_korean_too(make_client: MakeClient, ws: AuthWorkspace) -> None:
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    _switch(client, "ko")
    html = client.get("/").text
    assert 'name="locale" value="en"' in html
    assert (
        '>KO<span class="visually-hidden"> 언어: 한국어. 다음 언어로 바꾸기: '
        '<span lang="en">English</span></span></button>'
    ) in html
