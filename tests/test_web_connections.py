"""Settings > Connections and the sensitive read switch in the console (SCR-061 · ADR-021 ⑥ · #124).

A member sees their own AI connections, read only; an admin sees everyone's and turns each switch
off · on for one hour · on. A change is the human, admin action `connection.set_sensitive_read`: a
commit in Activity that reads well in English and Korean, refused for a member and without the
CSRF token. The next MCP request of the connection follows the new value, and an hour ends by
itself. Every name, token and page here is synthetic (REQ-001).
"""

import json
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from auth_samples import Clock, synthetic_password
from service_samples import ADMIN, ALL_TYPES, MEMBER, command, make_service
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

import atrium.cli.main as cli
from atrium.app.connections import Connections
from atrium.app.web.security import CSRF_COOKIE, CSRF_FIELD
from atrium.app.web.viewer import Viewer
from atrium.app.wiring import assemble, build_console, build_oauth, build_tokens
from atrium.core.auth.oauth import AuthRequest
from atrium.core.auth.personal import PersonalTokens
from atrium.core.auth.sensitive_read import SensitiveRead
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import (
    Command,
    FeedAgentMail,
    FeedAssignee,
    FeedFilter,
    TokenScope,
    Via,
)
from atrium.core.i18n import Catalog
from atrium.core.service import Service

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"
Client = Callable[[Viewer], TestClient]


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    found = make_service(tmp_path, enabled=(*ALL_TYPES, "page"), any_thread=True)
    yield found
    found.conn.close()


@pytest.fixture
def clock() -> Clock:
    return Clock(datetime(2026, 11, 25, 12, 0, tzinfo=UTC))


@pytest.fixture
def connections(service: Service, clock: Clock) -> Connections:
    joined = Connections(build_tokens(service, clock), build_oauth(service, clock), clock)
    service.connections = joined  # as `assemble` joins them
    return joined


@pytest.fixture
def client(service: Service, catalog: Catalog, connections: Connections) -> Iterator[Client]:
    made: list[TestClient] = []

    def make(viewer: Viewer) -> TestClient:
        routes = {t.name: f"/{t.route}" for t in service.active.types}
        auth = cookie_auth({v.id: v for v in (DANA, SAM)})
        settings = synthetic_settings(type_routes=routes)
        console = build_console(settings, catalog, auth, service=service, connections=connections)
        made.append(TestClient(console.app(), base_url=BASE_URL))
        made[-1].cookies.set(SESSION_COOKIE, viewer.id)
        return made[-1]

    yield make
    for each in made:
        each.close()


def post(client: TestClient, path: str, data: dict[str, str], csrf: bool = True) -> httpx2.Response:
    if CSRF_COOKIE not in client.cookies:
        client.get("/healthz")
    body = dict(data)
    if csrf:
        body[CSRF_FIELD] = client.cookies[CSRF_COOKIE]
    return client.post(path, data=body, follow_redirects=False)


def token_of(connections: Connections, person: str, name: str) -> str:
    """A new personal token's connection key."""
    return connections.tokens.create(person, name, TokenScope.READ).record.key


def switch(connections: Connections, key: str) -> SensitiveRead:
    found = connections.row(key)
    assert found is not None
    return found.switch


def commits(service: Service) -> int:
    return int(service.conn.execute("SELECT count(*) FROM commits").fetchone()[0])


def turn(client: TestClient, key: str, value: str, csrf: bool = True) -> httpx2.Response:
    return post(client, f"/settings/connections/{key}/sensitive-read", {"value": value}, csrf)


# -- the list --------------------------------------------------------------------------------------


def test_an_admin_sees_every_connection_with_the_three_way_switch(
    client: Client, connections: Connections
) -> None:
    mine = token_of(connections, ADMIN, "Admin laptop")
    theirs = token_of(connections, MEMBER, "Member laptop")
    html = client(DANA).get("/settings/connections").text
    assert 'href="/settings/connections" aria-current="page"' in html  # Settings > Connections
    for key in (mine, theirs):
        assert f'action="/settings/connections/{key}/sensitive-read"' in html
    assert "Admin laptop" in html and "Member laptop" in html and "Bo Member" in html
    for value in ("off", "hour", "on"):
        assert f'name="value" value="{value}"' in html
    assert 'value="off" aria-pressed="true"' in html  # new connections are off


def test_a_member_sees_only_their_own_connections_without_the_switch(
    client: Client, connections: Connections
) -> None:
    token_of(connections, ADMIN, "Admin laptop")
    token_of(connections, MEMBER, "Member laptop")
    html = client(SAM).get("/settings/connections").text
    assert "Member laptop" in html and "Admin laptop" not in html
    assert "switch-form" not in html and "sensitive-read" not in html
    assert "꺼짐" in html  # the state, in the member's language


def test_a_feed_token_is_listed_with_its_filters_and_has_no_switch(
    client: Client, connections: Connections, service: Service
) -> None:
    feed = FeedFilter(FeedAssignee.ME, ("p1", "p2"), FeedAgentMail.ONLY, mask_titles=True)
    key = connections.tokens.create(ADMIN, "Phone calendar", TokenScope.FEED, feed=feed).record.key
    html = client(DANA).get("/settings/connections").text
    assert "Phone calendar" in html and "Task feed only" in html
    for words in (
        "Assigned to the owner",
        "Priorities: p1, p2",
        "Agent mail only",
        "Titles masked",
    ):
        assert words in html
    assert f'action="/settings/connections/{key}/sensitive-read"' not in html
    assert "Never — feeds leave sensitive tasks out" in html
    before = commits(service)
    assert turn(client(DANA), key, "on").status_code == 404
    assert commits(service) == before


def test_oauth_connections_are_listed_and_revoked_ones_are_not(
    client: Client, connections: Connections
) -> None:
    grants = connections.grants
    grants.register_client("client-synthetic", "Synthetic Connector", "{}")
    request = grants.open_request(
        AuthRequest("client-synthetic", "http://127.0.0.1:4/cb", True, "challenge", "s", None)
    )
    assert request is not None
    allowed = grants.allow(request, MEMBER, TokenScope.WRITE)
    assert allowed is not None and grants.exchange_code(allowed[1], "client-synthetic")
    gone = token_of(connections, MEMBER, "Old laptop")
    connections.tokens.revoke(int(gone.removeprefix("pat-")))
    html = client(DANA).get("/settings/connections").text
    assert "Synthetic Connector" in html and "oauth-1" in html
    assert "Old laptop" not in html


# -- turning the switch ----------------------------------------------------------------------------


def test_an_admin_turns_a_switch_and_activity_says_so(
    client: Client, service: Service, connections: Connections
) -> None:
    key = token_of(connections, MEMBER, "Member laptop")
    admin = client(DANA)
    response = turn(admin, key, "hour")
    assert response.status_code == 303
    assert response.headers["location"] == f"/settings/connections?notice=switched#{key}"
    assert switch(connections, key) is SensitiveRead.HOUR
    page = admin.get(response.headers["location"]).text
    assert "Sensitive reads changed." in page and "until 2026-11-25 13:00 UTC" in page
    activity = admin.get("/activity").text
    expected = f"let Member laptop ({key}) read sensitive items until 2026-11-25 13:00 UTC"
    assert expected in activity
    assert f'href="/settings/connections">{key}</a>' in activity
    korean = client(SAM).get("/activity").text
    assert f"Member laptop ({key}) 민감 읽기 2026-11-25 13:00 UTC까지 켬" in korean
    seq = service.conn.execute("SELECT max(seq) FROM commits").fetchone()[0]
    detail = admin.get(f"/activity/{seq}").text
    assert "Sensitive reads" in detail and "On for 1 hour" in detail and "Off" in detail
    assert f"/activity/{seq}/undo" not in detail  # human-grade: set the other value instead
    assert turn(admin, key, "off").status_code == 303
    assert switch(connections, key) is SensitiveRead.OFF
    assert f"turned off sensitive reads for Member laptop ({key})" in admin.get("/activity").text


def test_a_member_cannot_turn_a_switch_even_their_own(
    client: Client, service: Service, connections: Connections
) -> None:
    key = token_of(connections, MEMBER, "Member laptop")
    before = commits(service)
    response = turn(client(SAM), key, "on")
    assert response.status_code == 403
    assert switch(connections, key) is SensitiveRead.OFF and commits(service) == before


def test_a_switch_post_without_the_csrf_token_is_refused(
    client: Client, service: Service, connections: Connections
) -> None:
    key = token_of(connections, MEMBER, "Member laptop")
    before = commits(service)
    assert turn(client(DANA), key, "on", csrf=False).status_code == 403
    assert switch(connections, key) is SensitiveRead.OFF and commits(service) == before


def test_an_unknown_connection_or_value_is_refused_without_a_commit(
    client: Client, service: Service, connections: Connections
) -> None:
    key = token_of(connections, MEMBER, "Member laptop")
    before = commits(service)
    assert turn(client(DANA), "pat-99", "on").status_code == 404
    assert turn(client(DANA), key, "always").status_code == 400
    assert turn(client(DANA), key, "off").status_code == 400  # already off — no change
    assert commits(service) == before


def test_one_hour_ends_by_itself_and_can_start_again(
    client: Client, service: Service, connections: Connections, clock: Clock
) -> None:
    key = token_of(connections, MEMBER, "Member laptop")
    admin = client(DANA)
    assert turn(admin, key, "hour").status_code == 303
    clock.advance(timedelta(minutes=61))
    assert switch(connections, key) is SensitiveRead.OFF
    assert 'value="off" aria-pressed="true"' in admin.get("/settings/connections").text
    assert turn(admin, key, "hour").status_code == 303  # a new hour from now
    found = connections.row(key)
    assert found is not None and found.until == "2026-11-25T14:01:00Z"


def test_the_action_has_no_mcp_tool_and_is_refused_over_mcp(
    service: Service, connections: Connections
) -> None:
    key = token_of(connections, ADMIN, "Admin laptop")
    entry = service.catalog["connection.set_sensitive_read"]
    assert entry.mcp_tool is None
    refused = command(
        "connection.set_sensitive_read", actor=ADMIN, via=Via.MCP, target=key, value="on"
    )
    with pytest.raises(Exception, match="human_only"):
        service.apply(refused)
    assert switch(connections, key) is SensitiveRead.OFF


# -- the next MCP request follows ------------------------------------------------------------------

JSON_RPC = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
EMAIL = "alex@example.com"  # the example config's bootstrap admin (P-1)


def _mcp_get(client: TestClient, token: str, object_id: str) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    body["params"] = {"name": "get", "arguments": {"type": "page", "id": object_id}}
    headers = JSON_RPC | {"Authorization": f"Bearer {token}"}
    response = client.post("/mcp", json=body, headers=headers)
    assert response.status_code == 200
    text = response.text
    payload = text.split("data: ", 1)[1] if text.startswith("event:") else text
    result: dict[str, Any] = json.loads(payload)["result"]
    return result


def _sees(client: TestClient, token: str, page: str) -> bool:
    """Whether the connection reads the page; when it does not, the page is simply not there."""
    result = _mcp_get(client, token, page)
    if result.get("isError"):
        assert result["structuredContent"]["error"] == "not_found"
        return False
    assert "Synthetic health notes" in json.dumps(result)
    return True


def _signed_in_turn(client: TestClient, key: str, value: str) -> int:
    """The switch as a signed-in admin turns it: the form carries the session's CSRF token."""
    html = client.get("/settings/connections").text
    found = re.search(rf'name="{CSRF_FIELD}" value="([^"]+)"', html)
    assert found is not None
    data = {"value": value, CSRF_FIELD: found[1]}
    path = f"/settings/connections/{key}/sensitive-read"
    return client.post(path, data=data, follow_redirects=False).status_code


def test_the_next_mcp_request_follows_the_console_switch(tmp_path: Path) -> None:
    assert cli.main(["--data", str(tmp_path), "init"]) == 0
    clock = Clock(datetime.now(UTC).replace(microsecond=0))
    built = assemble(DataFolder(tmp_path), clock)
    service = built.service
    try:
        link = built.accounts.issue_link(ADMIN, by=ADMIN)
        assert built.accounts.redeem_link(link.token, synthetic_password()) is not None
        page = service.apply(
            Command("c-1", "page.create", ADMIN, Via.WEB, args={"title": "Synthetic health notes"})
        ).target
        service.apply(
            Command(
                "c-2", "page.set_sensitive", ADMIN, Via.WEB, target=page, args={"sensitive": True}
            )
        )
        tokens: PersonalTokens = built.tokens
        issued = tokens.create(ADMIN, "Synthetic client", TokenScope.READ)
        key = issued.record.key
        with TestClient(built.console.app(), base_url=BASE_URL) as client:
            assert not _sees(client, issued.token, page)  # off: the page is not there
            client.get("/login")
            form = {"email": EMAIL, "password": synthetic_password()}
            assert post(client, "/login", form).status_code == 303
            assert _signed_in_turn(client, key, "hour") == 303
            assert _sees(client, issued.token, page)  # the very next request reads it
            clock.advance(timedelta(minutes=61))
            assert not _sees(client, issued.token, page)  # the hour is over
            assert _signed_in_turn(client, key, "on") == 303
            assert _sees(client, issued.token, page)
            assert _signed_in_turn(client, key, "off") == 303
            assert not _sees(client, issued.token, page)
    finally:
        service.conn.close()
