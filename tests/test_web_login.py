"""Sign in (SCR-090), accept invite (SCR-091) and sign out through the console (ADR-006 ①③)."""

import re
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import httpx2
import pytest
from auth_samples import DANA_EMAIL, SAM_EMAIL, AuthWorkspace, auth_workspace, synthetic_password
from starlette.testclient import TestClient
from web_samples import synthetic_settings

from atrium.app.web.security import (
    CSRF_COOKIE,
    CSRF_FIELD,
    DEVICE_COOKIE,
    SESSION_COOKIE,
    DeviceMarks,
    session_csrf,
)
from atrium.app.web.sessions import SessionAuth
from atrium.app.wiring import build_console
from atrium.core.i18n import Catalog

pytestmark = pytest.mark.integration
KEY = bytes(range(32))  # synthetic session key
FOURTEEN_DAYS = 14 * 24 * 60 * 60


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[AuthWorkspace]:
    yield from auth_workspace(tmp_path)


@pytest.fixture
def client(ws: AuthWorkspace, catalog: Catalog) -> Iterator[TestClient]:
    console = build_console(
        synthetic_settings(), catalog, SessionAuth(ws.accounts, KEY), ws.accounts
    )
    with TestClient(console.app(), base_url="https://atrium.example.com") as made:
        yield made


def _csrf(client: TestClient) -> str:
    if CSRF_COOKIE not in client.cookies:
        client.get("/login")
    return client.cookies[CSRF_COOKIE]


def _sign_in(
    client: TestClient, email: str = SAM_EMAIL, tag: str = "a", **extra: str
) -> httpx2.Response:
    data = {"email": email, "password": synthetic_password(tag), CSRF_FIELD: _csrf(client), **extra}
    return client.post("/login", data=data, follow_redirects=False)


def _page_csrf(html: str) -> str:
    found = re.search(rf'name="{CSRF_FIELD}" value="([^"]+)"', html)
    assert found is not None
    return found.group(1)


# -- SCR-090 sign in -----------------------------------------------------------------------------


def test_the_sign_in_screen_shows_the_company_and_both_languages(client: TestClient) -> None:
    html = client.get("/login").text
    assert "Example Co" in html and 'name="email"' in html and 'name="password"' in html
    assert 'href="/login?lang=ko"' in html
    assert "로그인" in client.get("/login?lang=ko").text
    assert "로그인" in client.get("/login", headers={"accept-language": "ko-KR"}).text


def test_signing_in_sets_a_private_session_cookie_and_redirects(
    ws: AuthWorkspace, client: TestClient
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    response = _sign_in(client)
    assert response.status_code == 303 and response.headers["location"] == "/"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    lowered = cookie.lower()
    assert "httponly" in lowered and "secure" in lowered and "samesite=lax" in lowered
    assert f"max-age={FOURTEEN_DAYS}" in lowered
    home = client.get("/")
    assert home.status_code == 200 and "Sam Example" in home.text


def test_a_wrong_password_shows_one_generic_message(ws: AuthWorkspace, client: TestClient) -> None:
    ws.set_password(ws.sam, synthetic_password())
    response = _sign_in(client, tag="wrong")
    assert response.status_code == 401
    assert "Email or password is incorrect." in response.text
    assert SESSION_COOKIE not in client.cookies
    assert synthetic_password("wrong") not in response.text


def test_sign_in_without_the_csrf_token_is_refused(ws: AuthWorkspace, client: TestClient) -> None:
    ws.set_password(ws.sam, synthetic_password())
    data = {"email": SAM_EMAIL, "password": synthetic_password()}
    assert client.post("/login", data=data, follow_redirects=False).status_code == 403


def test_too_many_failures_answer_429(ws: AuthWorkspace, client: TestClient) -> None:
    ws.set_password(ws.sam, synthetic_password())
    for _ in range(5):
        _sign_in(client, tag="wrong")
    response = _sign_in(client)
    assert response.status_code == 429 and "Too many attempts" in response.text


def test_sign_in_returns_to_the_page_asked_for_but_never_off_site(
    ws: AuthWorkspace, client: TestClient
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    assert _sign_in(client, next="/people").headers["location"] == "/people"
    for target in ("//evil.example", "https://evil.example/", "/login"):
        assert _sign_in(client, next=target).headers["location"] == "/"


def test_a_signed_in_member_skips_the_sign_in_screen(ws: AuthWorkspace, client: TestClient) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _sign_in(client)
    response = client.get("/login", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"


# -- sessions in the console ---------------------------------------------------------------------


def test_forms_carry_the_session_bound_csrf_token(ws: AuthWorkspace, client: TestClient) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _sign_in(client)
    token = _page_csrf(client.get("/").text)
    assert token == session_csrf(KEY, client.cookies[SESSION_COOKIE])
    assert token != client.cookies[CSRF_COOKIE]
    forged = client.post("/logout", data={CSRF_FIELD: client.cookies[CSRF_COOKIE]})
    assert forged.status_code == 403  # the pre-sign-in cookie token is not enough any more


def test_signing_out_ends_the_session(ws: AuthWorkspace, client: TestClient) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _sign_in(client)
    session = client.cookies[SESSION_COOKIE]
    token = _page_csrf(client.get("/").text)
    response = client.post("/logout", data={CSRF_FIELD: token}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login?notice=signed_out"
    assert ws.accounts.session_member(session) is None
    assert client.get("/").status_code == 401
    assert "You signed out." in client.get("/login?notice=signed_out").text


def test_a_deactivated_members_session_stops_at_the_next_request(
    ws: AuthWorkspace, client: TestClient
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _sign_in(client)
    assert client.get("/").status_code == 200
    ws.update_person(ws.sam, active=False)
    assert client.get("/").status_code == 401


def test_an_idle_session_must_sign_in_again(ws: AuthWorkspace, client: TestClient) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _sign_in(client)
    ws.clock.advance(timedelta(days=14))
    assert client.get("/").status_code == 401


# -- device mark (issue 199) ---------------------------------------------------------------------

ACCOUNT_LIMIT = 10  # failures per account in an hour


@pytest.fixture
def marked(ws: AuthWorkspace, catalog: Catalog) -> Iterator[TestClient]:
    """A console that gives browsers the device mark, as `atrium serve` does."""
    console = build_console(
        synthetic_settings(),
        catalog,
        SessionAuth(ws.accounts, KEY),
        ws.accounts,
        devices=DeviceMarks(KEY),
    )
    with TestClient(console.app(), base_url="https://atrium.example.com") as made:
        yield made


def _lock_the_account(ws: AuthWorkspace, email: str = SAM_EMAIL) -> None:
    for n in range(ACCOUNT_LIMIT):
        ws.accounts.sign_in(email, synthetic_password("x"), f"203.0.113.{100 + n}")


def test_signing_in_gives_the_browser_a_private_device_mark(
    ws: AuthWorkspace, marked: TestClient
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    response = _sign_in(marked)
    cookies = [c for c in response.headers.get_list("set-cookie") if c.startswith(DEVICE_COOKIE)]
    assert len(cookies) == 1
    lowered = cookies[0].lower()
    assert "httponly" in lowered and "secure" in lowered and "samesite=lax" in lowered
    assert DeviceMarks(KEY).member(marked.cookies[DEVICE_COOKIE]) == ws.sam


def test_a_marked_browser_signs_in_while_the_account_is_locked(
    ws: AuthWorkspace, marked: TestClient
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    marked.cookies.set(DEVICE_COOKIE, DeviceMarks(KEY).mark(ws.sam))
    _lock_the_account(ws)
    assert _sign_in(marked).status_code == 303


def test_a_browser_without_the_owners_mark_is_held_by_the_account_lock(
    ws: AuthWorkspace, marked: TestClient
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    ws.set_password(ws.dana, synthetic_password("d"))
    marked.cookies.set(DEVICE_COOKIE, DeviceMarks(KEY).mark(ws.dana))  # someone else's browser
    _lock_the_account(ws)
    assert _sign_in(marked).status_code == 429
    assert _sign_in(marked, DANA_EMAIL, "d").status_code == 303  # Dana's account is not locked


def test_a_forged_mark_is_not_trusted(ws: AuthWorkspace, marked: TestClient) -> None:
    ws.set_password(ws.sam, synthetic_password())
    marked.cookies.set(DEVICE_COOKIE, DeviceMarks(bytes(32)).mark(ws.sam))  # another key
    _lock_the_account(ws)
    assert _sign_in(marked).status_code == 429


def test_a_browser_signed_in_before_the_mark_gets_it_on_its_next_visit(
    ws: AuthWorkspace, marked: TestClient
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _sign_in(marked)
    marked.cookies.delete(DEVICE_COOKIE)  # as if it signed in before the mark existed
    marked.get("/")
    assert DeviceMarks(KEY).member(marked.cookies.get(DEVICE_COOKIE)) == ws.sam


def test_a_reset_link_lets_its_browser_past_the_account_lock(
    ws: AuthWorkspace, marked: TestClient
) -> None:
    """The admin's way back in for an owner on a new browser while someone keeps guessing."""
    ws.set_password(ws.sam, synthetic_password())
    _lock_the_account(ws)
    assert _sign_in(marked).status_code == 429
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    assert _accept(marked, link.token, synthetic_password("new")).status_code == 303
    assert _sign_in(marked, tag="new").status_code == 303


def test_a_session_ends_thirty_days_after_sign_in(ws: AuthWorkspace, client: TestClient) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _sign_in(client)
    for _ in range(3):
        ws.clock.advance(timedelta(days=10))
        response = client.get("/")
    assert response.status_code == 401


# -- SCR-091 accept invite -----------------------------------------------------------------------


def _accept(
    client: TestClient, token: str, password: str, confirm: str | None = None
) -> httpx2.Response:
    page = client.get(f"/invite/{token}")
    data = {"password": password, "confirm": confirm or password, CSRF_FIELD: _page_csrf(page.text)}
    return client.post(f"/invite/{token}", data=data, follow_redirects=False)


def test_an_invite_sets_the_first_password_then_sign_in_works(
    ws: AuthWorkspace, client: TestClient
) -> None:
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    page = client.get(f"/invite/{link.token}")
    assert page.status_code == 200 and "Welcome, Sam Example." in page.text
    assert page.headers["cache-control"] == "no-store"
    response = _accept(client, link.token, synthetic_password())
    assert response.status_code == 303
    assert response.headers["location"] == "/login?notice=password_set"
    assert _sign_in(client).status_code == 303


def test_an_invite_link_works_once(ws: AuthWorkspace, client: TestClient) -> None:
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    _accept(client, link.token, synthetic_password())
    again = client.get(f"/invite/{link.token}")
    assert again.status_code == 410 and "Ask your admin for a new link" in again.text
    assert 'name="password"' not in again.text


def test_an_expired_invite_asks_for_a_new_link(ws: AuthWorkspace, client: TestClient) -> None:
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    ws.clock.advance(timedelta(hours=72))
    assert client.get(f"/invite/{link.token}").status_code == 410
    assert client.get("/invite/not-a-real-link").status_code == 410


@pytest.mark.parametrize(
    ("password", "confirm", "message"),
    [
        ("short", "short", "Use at least 12 characters."),
        (synthetic_password(), synthetic_password("b"), "The two passwords do not match."),
    ],
    ids=["too-short", "mismatch"],
)
def test_an_unacceptable_password_keeps_the_link(
    ws: AuthWorkspace, client: TestClient, password: str, confirm: str, message: str
) -> None:
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    response = _accept(client, link.token, password, confirm)
    assert response.status_code == 400 and message in response.text
    assert ws.accounts.open_link(link.token) is not None


def test_a_reset_link_signs_the_member_out_everywhere(
    ws: AuthWorkspace, client: TestClient
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _sign_in(client)
    reset = ws.accounts.issue_link(ws.sam, by=ws.dana)
    assert "Choose a new password" in client.get(f"/invite/{reset.token}").text
    _accept(client, reset.token, synthetic_password("b"))
    assert client.get("/").status_code == 401
    assert _sign_in(client, tag="b").status_code == 303
