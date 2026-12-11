"""`POST /capture` over HTTP (ADR-022 · REQ-113 · #133) — the capture token, retries, the limit,
the boundary refusal, a sensitive inbox and the switch that turns it off. Synthetic data only.

The app is assembled the way `atrium serve` does (`atrium.app.wiring.assemble`) on a synthetic data
folder whose config names the inbox page.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from auth_samples import Clock
from starlette.testclient import TestClient
from web_samples import DANA, cookie_auth

from atrium.app.web.capture import CAPTURES_PER_MINUTE
from atrium.app.web.security import CSRF_COOKIE
from atrium.app.wiring import LOCALES_DIR, Assembled, assemble, build_capture, build_console
from atrium.cli.main import main
from atrium.core.config.loader import load_config
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, TokenScope, Via
from atrium.core.i18n import load_catalog

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"  # the example config's server.base_url
ADMIN = "P-1"  # the example config's bootstrap admin
INBOX = "W-1"
NOTE = "Call the plumber about the kitchen tap\nThe one that drips at night."
JSON_RPC = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
SECRET_NOTE = "Wi-Fi for the guests — password: Hunter2-Sample!"


def _folder(tmp_path: Path, inbox: str | None) -> DataFolder:
    assert main(["--data", str(tmp_path), "init"]) == 0
    folder = DataFolder(tmp_path)
    if inbox is not None:
        config = folder.config_file.read_text(encoding="utf-8")
        assert "\n[capture]\n" in config  # the example's section, its inbox commented out
        config = config.replace("\n[capture]\n", f'\n[capture]\ninbox = "{inbox}"\n')
        folder.config_file.write_text(config, encoding="utf-8")
    return folder


def _apply(assembled: Assembled, action: str, **args: JsonValue) -> str:
    target = args.pop("target", None)
    command = Command(
        cmd=f"test-{action}-{target}-{len(args)}",
        action=action,
        actor=ADMIN,
        via=Via.CLI,
        target=target if isinstance(target, str) else None,
        args=args,
    )
    return assembled.service.apply(command).target


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def folder(tmp_path: Path) -> DataFolder:
    return _folder(tmp_path, INBOX)


@pytest.fixture
def assembled(folder: DataFolder, clock: Clock) -> Iterator[Assembled]:
    built = assemble(folder, clock)
    assert _apply(built, "page.create", title="Inbox", body="") == INBOX
    yield built
    built.service.conn.close()


@pytest.fixture
def client(assembled: Assembled) -> Iterator[TestClient]:
    with TestClient(assembled.console.app(), base_url=BASE_URL) as test_client:
        yield test_client


def token(assembled: Assembled, scope: TokenScope = TokenScope.CAPTURE) -> str:
    return assembled.tokens.create(ADMIN, "Phone", scope, timedelta(days=1)).token


def post(
    client: TestClient, bearer: str | None, key: str | None = None, **fields: Any
) -> httpx2.Response:
    headers = {} if bearer is None else {"Authorization": f"Bearer {bearer}"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/capture", json=fields, headers=headers)


def page(assembled: Assembled, page_id: str) -> dict[str, Any]:
    found = assembled.service.read(ADMIN, Via.CLI, "page.get", {"id": page_id})
    assert isinstance(found, dict)
    return found


def pages(assembled: Assembled) -> int:
    return int(assembled.service.conn.execute("SELECT count(*) FROM pages").fetchone()[0])


def test_a_capture_token_saves_a_note_under_the_inbox_and_gets_its_id_and_url(
    client: TestClient, assembled: Assembled
) -> None:
    response = post(
        client, token(assembled), text=NOTE, url="https://example.com/tap", source="shortcut"
    )
    assert response.status_code == 201
    made = response.json()
    assert made == {"id": "W-2", "url": f"{BASE_URL}/pages/W-2"}
    fields = page(assembled, "W-2")["fields"]
    assert fields["parent"] == INBOX and fields["kind"] == "note"
    assert fields["title"] == "[Note] Call the plumber about the kitchen tap"
    assert fields["summary"] == "Call the plumber about the kitchen tap"
    body = str(fields["body"])
    assert body.startswith(NOTE + "\n\nhttps://example.com/tap\n\nCaptured: shortcut · 2026-")
    assert body.endswith("-06:00")  # the company time zone (America/Chicago) and its offset
    commit = assembled.service.conn.execute(
        "SELECT via, client, actor FROM commits ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert tuple(commit) == ("web", "Phone", ADMIN)


def test_a_capture_token_cannot_use_mcp_or_any_console_page(
    client: TestClient, assembled: Assembled
) -> None:
    bearer = token(assembled)
    headers = {**JSON_RPC, "Authorization": f"Bearer {bearer}"}
    listed = client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers
    )
    assert listed.status_code == 401
    for path in ("/", "/pages", f"/pages/{INBOX}", "/activity", "/settings/connections"):
        response = client.get(path, headers={"Authorization": f"Bearer {bearer}"})
        assert response.status_code == 401, path


def test_only_capture_tokens_open_the_capture_door(
    client: TestClient, assembled: Assembled
) -> None:
    for scope in (TokenScope.READ, TokenScope.WRITE):
        refused = post(client, token(assembled, scope), text=NOTE)
        assert (refused.status_code, refused.json()) == (403, {"error": "insufficient_scope"})
    for bearer in (None, "atr_pat_not-a-real-token"):
        stranger = post(client, bearer, text=NOTE)
        assert stranger.status_code == 401
        assert stranger.headers["www-authenticate"].startswith("Bearer ")
    revoked = assembled.tokens.create(ADMIN, "Lost phone", TokenScope.CAPTURE)
    assembled.tokens.revoke(revoked.record.id)
    assert post(client, revoked.token, text=NOTE).status_code == 401
    assert pages(assembled) == 1


def test_the_same_idempotency_key_makes_one_page_and_a_new_key_another(
    client: TestClient, assembled: Assembled
) -> None:
    bearer = token(assembled)
    first = post(client, bearer, key="note-0001", text=NOTE)
    again = post(client, bearer, key="note-0001", text="Typed again, a little differently")
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    other = post(client, bearer, key="note-0002", text=NOTE)
    assert other.status_code == 201 and other.json()["id"] != first.json()["id"]
    form = client.post(
        "/capture",
        data={"text": NOTE, "key": "note-0002"},
        headers={"Authorization": f"Bearer {bearer}"},
    )
    assert (form.status_code, form.json()) == (200, other.json())  # the form field `key` too
    assert pages(assembled) == 3


def test_the_capture_after_the_limit_in_a_minute_gets_429(
    client: TestClient, assembled: Assembled, clock: Clock
) -> None:
    bearer = token(assembled)
    for n in range(CAPTURES_PER_MINUTE):
        assert post(client, bearer, text=f"Note {n}").status_code == 201
    limited = post(client, bearer, text="One too many")
    assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
    assert post(client, token(assembled), text="Another device").status_code == 201
    clock.advance(timedelta(minutes=1))
    assert post(client, bearer, text="A minute later").status_code == 201
    assert pages(assembled) == 1 + CAPTURES_PER_MINUTE + 2


def test_a_secret_is_refused_with_its_kind_and_nothing_is_stored(
    client: TestClient, assembled: Assembled
) -> None:
    commits = assembled.service.conn.execute("SELECT count(*) FROM commits").fetchone()[0]
    response = post(client, token(assembled), text=SECRET_NOTE)
    assert response.status_code == 422
    assert response.json() == {"error": "secret_found", "kinds": ["password"]}
    assert "Hunter2" not in response.text
    assert pages(assembled) == 1
    after = assembled.service.conn.execute("SELECT count(*) FROM commits").fetchone()[0]
    assert after == commits


def test_an_account_with_its_password_is_refused_with_its_kind(
    client: TestClient, assembled: Assembled
) -> None:
    response = post(client, token(assembled), text="Example Portal ID: jdoe / Fake!pass9")
    assert response.status_code == 422
    assert response.json() == {"error": "secret_found", "kinds": ["credential_pair"]}
    assert "Fake!pass9" not in response.text
    assert pages(assembled) == 1


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        ({}, "text"),
        ({"text": "  \n "}, "text"),
        ({"text": NOTE, "url": "not a link"}, "url"),
        ({"text": NOTE, "source": "my phone!"}, "source"),
        ({"text": 42}, "text"),
    ],
)
def test_a_note_without_text_or_with_a_bad_link_or_source_is_a_400(
    client: TestClient, assembled: Assembled, fields: dict[str, Any], field: str
) -> None:
    response = post(client, token(assembled), **fields)
    assert (response.status_code, response.json()) == (400, {"error": "invalid", "field": field})


def test_a_body_that_is_neither_json_nor_a_form_is_a_400(
    client: TestClient, assembled: Assembled
) -> None:
    headers = {"Authorization": f"Bearer {token(assembled)}", "Content-Type": "text/plain"}
    assert client.post("/capture", content=NOTE, headers=headers).status_code == 400
    headers["Content-Type"] = "application/json"
    assert client.post("/capture", content="{not json", headers=headers).status_code == 400


def test_a_sensitive_inbox_still_takes_notes_and_answers_only_id_and_url(
    client: TestClient, assembled: Assembled
) -> None:
    _apply(assembled, "page.set_sensitive", target=INBOX, sensitive=True)
    bearer = token(assembled)
    made = post(client, bearer, key="private-1", text=NOTE)
    assert made.status_code == 201 and set(made.json()) == {"id", "url"}
    assert page(assembled, made.json()["id"])["fields"]["parent"] == INBOX
    again = post(client, bearer, key="private-1", text=NOTE)
    assert again.status_code == 200 and again.json() == made.json()


def test_capture_is_404_when_no_inbox_is_set(tmp_path: Path) -> None:
    built = assemble(_folder(tmp_path, None))
    try:
        with TestClient(built.console.app(), base_url=BASE_URL) as test_client:
            bearer = built.tokens.create(ADMIN, "Phone", TokenScope.CAPTURE).token
            response = post(test_client, bearer, text=NOTE)
            assert (response.status_code, response.json()) == (404, {"error": "capture_disabled"})
    finally:
        built.service.conn.close()


def test_a_signed_in_member_captures_with_the_csrf_token(
    folder: DataFolder, assembled: Assembled
) -> None:
    catalog = load_catalog(LOCALES_DIR)
    config = load_config(folder.config_file)
    desk = build_capture(assembled.service, assembled.tokens, catalog, config)
    console = build_console(
        assembled.console.settings,
        catalog,
        cookie_auth({DANA.id: DANA}),
        service=assembled.service,
        capture=desk,
    )
    with TestClient(console.app(), base_url=BASE_URL) as browser:
        browser.cookies.set("test_session", DANA.id)
        browser.get("/healthz")
        assert browser.post("/capture", json={"text": NOTE}).status_code == 403  # no CSRF token
        sent = browser.post(
            "/capture", json={"text": NOTE}, headers={"X-CSRF-Token": browser.cookies[CSRF_COOKIE]}
        )
        assert sent.status_code == 201
        body = str(page(assembled, sent.json()["id"])["fields"]["body"])
        assert "\n\nCaptured: web · " in body
        browser.cookies.clear()
        assert browser.post("/capture", json={"text": NOTE}).status_code == 401


def test_a_missing_inbox_page_is_refused_without_storing_anything(
    tmp_path: Path, clock: Clock
) -> None:
    built = assemble(_folder(tmp_path, "W-9"), clock)
    try:
        with TestClient(built.console.app(), base_url=BASE_URL) as test_client:
            response = post(test_client, token(built), text=NOTE)
        assert response.status_code == 422
        assert response.json() == {
            "error": "invalid",
            "fields": [{"field": "parent", "code": "not_found"}],
        }
        assert pages(built) == 0
    finally:
        built.service.conn.close()


def test_json_nested_too_deep_to_parse_is_a_400_not_a_500(
    client: TestClient, assembled: Assembled
) -> None:
    headers = {"Authorization": f"Bearer {token(assembled)}", "Content-Type": "application/json"}
    deep = "[" * 200_000 + "]" * 200_000  # under the 1 MiB ceiling, past the parser's recursion
    response = client.post("/capture", content=deep, headers=headers)
    assert (response.status_code, response.json()) == (400, {"error": "invalid", "field": "body"})


def test_device_answers_carry_no_csrf_cookie_but_the_browser_path_does(
    client: TestClient, assembled: Assembled
) -> None:
    for bearer in (token(assembled), "atr_pat_not-a-real-token"):
        response = post(client, bearer, text=NOTE)
        assert "set-cookie" not in response.headers
    browser = post(client, None, text=NOTE)  # no Authorization: the session path
    assert browser.status_code == 401
    assert browser.headers["set-cookie"].startswith(f"{CSRF_COOKIE}=")
