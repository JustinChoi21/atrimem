"""Console theme (issue 165): the install default `[console] theme`, each member's own choice in
`user_prefs`, and the sidebar toggle `POST /nav/theme` (works without JS — 303 back to a same-site
path). Every name here is synthetic (REQ-001).
"""

import re
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx2
import pytest
from auth_samples import DANA_EMAIL, SAM_EMAIL, AuthWorkspace, auth_workspace, synthetic_password
from starlette.testclient import TestClient
from web_samples import synthetic_settings

from atrium.app.web.security import CSRF_COOKIE, CSRF_FIELD, SESSION_COOKIE
from atrium.app.web.sessions import SessionAuth
from atrium.app.web.viewer import THEME_PREF, choose_theme
from atrium.app.wiring import build_console
from atrium.core.config.loader import ConfigError, parse_config
from atrium.core.i18n import Catalog

pytestmark = pytest.mark.integration
KEY = bytes(range(32))  # synthetic session key
MakeClient = Callable[..., TestClient]
_THEME = re.compile(r'<html lang="[a-z]+" data-theme="([a-z]+)">')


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

    def make(install: str = "light") -> TestClient:
        auth = SessionAuth(ws.accounts, KEY, install, ws.service.user_pref)
        console = build_console(
            synthetic_settings(theme=install), catalog, auth, ws.accounts, service=ws.service
        )
        made.append(TestClient(console.app(), base_url="https://atrium.example.com"))
        return made[-1]

    yield make
    for each in made:
        each.close()


def _theme(html: str) -> str:
    found = _THEME.search(html)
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


def _toggle(
    client: TestClient, theme: str, back: str | None = "/", csrf: bool = True
) -> httpx2.Response:
    data = {"theme": theme}
    if back is not None:
        data["next"] = back
    if csrf:
        data[CSRF_FIELD] = _token(client)
    return client.post("/nav/theme", data=data, follow_redirects=False)


def _commits(ws: AuthWorkspace) -> int:
    return ws.count("SELECT count(*) FROM commits") + ws.count("SELECT count(*) FROM commit_events")


# -- who sees which theme ------------------------------------------------------------------------


def test_the_console_is_light_with_no_config_and_no_choice(make_client: MakeClient) -> None:
    client = make_client()
    assert _theme(client.get("/login").text) == "light"
    _sign_in(client, DANA_EMAIL, "d")
    assert _theme(client.get("/").text) == "light"


def test_an_install_set_to_dark_draws_dark_for_a_member_who_has_not_chosen(
    make_client: MakeClient,
) -> None:
    client = make_client("dark")
    assert _theme(client.get("/login").text) == "dark"  # public screens use the install default
    assert _theme(client.get("/no/such/page").text) == "dark"  # the 401 screen too
    _sign_in(client, DANA_EMAIL, "d")
    assert _theme(client.get("/").text) == "dark"
    assert _theme(client.get("/people").text) == "dark"


def test_a_members_404_and_405_screens_use_their_own_theme_and_language(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    ws.update_person(ws.sam, locale="ko")
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    assert _toggle(client, "dark").status_code == 303
    missing = client.get("/no/such/page")
    assert missing.status_code == 404 and _theme(missing.text) == "dark"
    assert '<html lang="ko"' in missing.text
    wrong = client.post("/", data={CSRF_FIELD: _token(client)})
    assert wrong.status_code == 405 and _theme(wrong.text) == "dark"
    stranger = make_client("dark").get("/no/such/page")
    assert stranger.status_code == 401 and _theme(stranger.text) == "dark"


def test_a_members_choice_wins_over_the_install_default_and_outlives_the_session(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    client = make_client("dark")
    _sign_in(client, SAM_EMAIL, "s")
    assert _toggle(client, "light").status_code == 303
    assert ws.service.user_pref(ws.sam, THEME_PREF) == "light"
    assert _theme(client.get("/").text) == "light"
    client.post("/logout", data={CSRF_FIELD: _token(client)})
    again = make_client("dark")  # a new browser, a new session
    _sign_in(again, SAM_EMAIL, "s")
    assert _theme(again.get("/").text) == "light"
    other = make_client("dark")
    _sign_in(other, DANA_EMAIL, "d")
    assert _theme(other.get("/").text) == "dark"  # one member's choice is theirs alone


def test_the_toggle_writes_no_commit_and_no_activity(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    client = make_client()
    _sign_in(client, DANA_EMAIL, "d")
    before = _commits(ws)
    assert _toggle(client, "dark").status_code == 303
    assert _toggle(client, "light").status_code == 303
    assert _commits(ws) == before


def test_a_stored_value_that_is_not_a_theme_counts_as_no_choice() -> None:
    assert choose_theme("sepia", "dark") == "dark"
    assert choose_theme(None, "light") == "light"
    assert choose_theme("dark", "light") == "dark"
    assert choose_theme(None, "neon") == "light"


def test_an_unknown_theme_in_the_form_changes_nothing(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    client = make_client()
    _sign_in(client, DANA_EMAIL, "d")
    assert _toggle(client, "sepia").status_code == 303
    assert ws.service.user_pref(ws.dana, THEME_PREF) is None


# -- the toggle without JS -----------------------------------------------------------------------


def test_the_toggle_answers_303_to_the_page_it_came_from(make_client: MakeClient) -> None:
    client = make_client()
    _sign_in(client, DANA_EMAIL, "d")
    response = _toggle(client, "dark", "/people")
    assert response.status_code == 303 and response.headers["location"] == "/people"
    assert _theme(client.get("/people").text) == "dark"


@pytest.mark.parametrize(
    "back",
    [
        "//evil.example/",
        "https://evil.example/",
        "javascript:alert(1)",
        "evil.example",
        "",
        None,
    ],
)
def test_a_foreign_or_missing_return_target_goes_home(
    make_client: MakeClient, back: str | None
) -> None:
    client = make_client()
    _sign_in(client, DANA_EMAIL, "d")
    assert _toggle(client, "dark", back).headers["location"] == "/"


def test_a_backslash_return_target_stays_on_the_site(make_client: MakeClient) -> None:
    client = make_client()
    _sign_in(client, DANA_EMAIL, "d")
    location = _toggle(client, "dark", "/\\evil.example").headers["location"]
    assert location.startswith("/") and not location.startswith(("//", "/\\"))


def test_the_toggle_refuses_a_post_without_the_csrf_token(
    make_client: MakeClient, ws: AuthWorkspace
) -> None:
    client = make_client()
    _sign_in(client, DANA_EMAIL, "d")
    assert _toggle(client, "dark", csrf=False).status_code == 403
    assert ws.service.user_pref(ws.dana, THEME_PREF) is None
    assert make_client().post("/nav/theme", data={"theme": "dark"}).status_code == 401


# -- the control in the sidebar ------------------------------------------------------------------


def test_the_sidebar_toggle_names_itself_and_says_which_theme_is_on(
    make_client: MakeClient,
) -> None:
    client = make_client()
    _sign_in(client, DANA_EMAIL, "d")
    html = client.get("/").text
    assert 'action="/nav/theme" data-theme-toggle' in html
    assert 'name="next" value="/"' in html
    assert 'name="theme" value="dark"' in html  # asks for the other one
    assert 'aria-label="Dark theme" aria-pressed="false"' in html
    assert ">On<" in html and ">Off<" in html  # the word, not only a colour, shows the state
    _toggle(client, "dark")
    dark = client.get("/").text
    assert 'name="theme" value="light"' in dark and 'aria-pressed="true"' in dark


def test_the_toggle_is_labelled_in_korean_too(make_client: MakeClient, ws: AuthWorkspace) -> None:
    ws.update_person(ws.sam, locale="ko")
    client = make_client()
    _sign_in(client, SAM_EMAIL, "s")
    html = client.get("/").text
    assert 'aria-label="다크 테마"' in html and ">켬<" in html and ">끔<" in html


# -- `[console] theme` ---------------------------------------------------------------------------


def _config(**console: object) -> dict[str, object]:
    return {
        "company": {"name": "Example Co"},
        "server": {"base_url": "https://atrium.example.com"},
        "console": console,
    }


def test_the_install_default_is_light_and_may_be_dark() -> None:
    assert parse_config(_config()).console.theme == "light"
    assert parse_config(_config(theme="dark")).console.theme == "dark"


def test_an_unknown_install_theme_is_refused_at_start() -> None:
    with pytest.raises(ConfigError) as refused:
        parse_config(_config(theme="sepia"))
    assert any(p.startswith("console.theme:") for p in refused.value.problems)
    with pytest.raises(ConfigError):
        parse_config(_config(colour="dark"))
