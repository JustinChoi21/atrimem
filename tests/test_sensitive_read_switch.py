"""The per-connection sensitive read switch and its way to the service (ADR-021 · #121).

A connection is one personal token (`pat-<n>`) or one OAuth grant (`oauth-<n>`). Its switch is off ·
on for one hour · on, off by default for new connections and for those made before migration 0014.
The token check reads it on every request, so a passed hour is off from the next request on. Every
MCP read, search and write carries the connection key and the switch down to the service; console
and CLI calls carry none and always read. What a switched-off connection sees is
tests/test_sensitive_hiding.py (#122). Synthetic data only.
"""

import asyncio
import shutil
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from auth_samples import DANA_EMAIL, SAM_EMAIL, AuthWorkspace, Clock, auth_workspace
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from service_samples import ADMIN, ALL_TYPES, BOOTSTRAP, MEMBER, StepClock, open_workspace
from service_samples import sample_registry as service_registry
from starlette.testclient import TestClient

from atrium.app.mcp.server import TokenCheck, caller_of, connection_of
from atrium.app.mcp.tools import Caller, McpTools
from atrium.app.wiring import assemble, build_oauth, build_tokens
from atrium.cli.main import main as cli_main
from atrium.core.auth.oauth import AuthRequest, OAuthGrants
from atrium.core.auth.personal import PersonalTokens
from atrium.core.auth.sensitive_read import SensitiveRead
from atrium.core.auth.store import stamp
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import AiConnection, Command, JsonValue, TokenScope, Via
from atrium.core.registry import load_registry
from atrium.core.registry.schema_check import schema_mismatches
from atrium.core.service import BootstrapMember, Service, bootstrap_members
from atrium.core.service.catalog import CatalogEntry
from atrium.core.service.context import WriteContext
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import MIGRATIONS_DIR, migrate, schema_version

pytestmark = pytest.mark.integration
BEFORE_SENSITIVE = 13  # the schema before 0014
OLD = "2026-11-01T00:00:00Z"  # when the rows made before 0014 were made
CLIENT_ID = "client-synthetic-1"
LOOPBACK = "http://127.0.0.1:43123/callback"


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[AuthWorkspace]:
    yield from auth_workspace(tmp_path)


def grant_for(ws: AuthWorkspace) -> tuple[OAuthGrants, str]:
    """A live OAuth grant for Sam and its access token, through consent and the code exchange."""
    grants = build_oauth(ws.service, ws.clock)
    grants.register_client(CLIENT_ID, "Synthetic Connector", "{}")
    request = grants.open_request(
        AuthRequest(CLIENT_ID, LOOPBACK, True, "synthetic-challenge", "state-1", None)
    )
    assert request is not None
    allowed = grants.allow(request, ws.sam, TokenScope.WRITE)
    assert allowed is not None
    issued = grants.exchange_code(allowed[1], CLIENT_ID)
    assert issued is not None
    return grants, issued.access


# -- migration 0014 --------------------------------------------------------------------------------


def test_migration_0014_leaves_existing_connections_off_and_objects_unmarked(
    tmp_path: Path,
) -> None:
    older = tmp_path / "migrations-13"
    older.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql"))[:BEFORE_SENSITIVE]:
        shutil.copy(path, older)
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    try:
        migrate(conn, tmp_path / "backups", older)
        assert schema_version(conn) == BEFORE_SENSITIVE
        service = Service(conn, load_registry(), ["person"])
        _, sam = bootstrap_members(
            service,
            [
                BootstrapMember("Dana Example", DANA_EMAIL, "admin"),
                BootstrapMember("Sam Example", SAM_EMAIL, "member"),
            ],
        )
        clock = Clock()
        token = build_tokens(service, clock).create(sam.target, "Old", TokenScope.WRITE)
        conn.executescript(
            f"INSERT INTO oauth_clients VALUES ('c-1', 'Old connector', '{{}}', '{OLD}');"
            f"INSERT INTO oauth_grants (client_id, person_id, scope, created_at) VALUES "
            f"('c-1', '{sam.target}', 'write', '{OLD}');"
            "INSERT INTO pages (id, ver, created_at, created_by, created_via, updated_at, title) "
            f"VALUES ('W-1', 1, '{OLD}', 'P-1', 'web', '{OLD}', 'Old');"
            "INSERT INTO tasks (id, ver, created_at, created_by, created_via, updated_at, title) "
            f"VALUES ('T-1', 1, '{OLD}', 'P-1', 'web', '{OLD}', 'Old');"
        )

        result = migrate(conn, tmp_path / "backups")

        assert result.from_version == BEFORE_SENSITIVE and result.snapshot is not None
        assert schema_mismatches(conn, load_registry()) == []
        listed = build_tokens(service, clock).listed()
        assert [(t.id, t.key, t.sensitive_read) for t in listed] == [
            (token.record.id, f"pat-{token.record.id}", SensitiveRead.OFF)
        ]
        grant = build_oauth(service, clock).connections()[0]
        assert (grant.key, grant.sensitive_read) == (f"oauth-{grant.id}", SensitiveRead.OFF)
        marks = conn.execute(
            "SELECT (SELECT sensitive FROM pages), (SELECT sensitive FROM tasks)"
        ).fetchone()
        assert tuple(marks) == (0, 0)
    finally:
        conn.close()


# -- the switch ------------------------------------------------------------------------------------


def test_a_new_token_is_off_and_the_switch_takes_three_values(ws: AuthWorkspace) -> None:
    tokens: PersonalTokens = build_tokens(ws.service, ws.clock)
    issued = tokens.create(ws.sam, "Reader", TokenScope.READ)
    assert issued.record.sensitive_read is SensitiveRead.OFF
    for value in (SensitiveRead.ON, SensitiveRead.HOUR, SensitiveRead.OFF):
        assert tokens.set_sensitive_read(issued.record.id, value)
        found = tokens.verify(issued.token)
        assert found is not None and found.sensitive_read is value


def test_one_hour_expires_on_the_next_request(ws: AuthWorkspace) -> None:
    tokens = build_tokens(ws.service, ws.clock)
    issued = tokens.create(ws.sam, "Reader", TokenScope.READ)
    tokens.set_sensitive_read(issued.record.id, SensitiveRead.HOUR)
    ws.clock.advance(timedelta(minutes=59))
    still = tokens.verify(issued.token)
    assert still is not None and still.sensitive_read is SensitiveRead.HOUR
    ws.clock.advance(timedelta(minutes=1))
    passed = tokens.verify(issued.token)
    assert passed is not None and passed.sensitive_read is SensitiveRead.OFF


def test_a_revoked_token_s_switch_cannot_be_set(ws: AuthWorkspace) -> None:
    tokens = build_tokens(ws.service, ws.clock)
    issued = tokens.create(ws.sam, "Gone", TokenScope.READ)
    tokens.revoke(issued.record.id)
    assert not tokens.set_sensitive_read(issued.record.id, SensitiveRead.ON)


def test_an_oauth_grant_has_its_own_switch_off_by_default(ws: AuthWorkspace) -> None:
    grants, access = grant_for(ws)
    live = grants.verify_access(access)
    assert live is not None
    assert (live.grant.key, live.grant.sensitive_read) == (
        f"oauth-{live.grant.id}",
        SensitiveRead.OFF,
    )
    assert grants.set_sensitive_read(live.grant.id, SensitiveRead.HOUR)
    turned = grants.verify_access(access)
    assert turned is not None and turned.grant.sensitive_read is SensitiveRead.HOUR
    ws.clock.advance(timedelta(minutes=59, seconds=59))
    assert grants.connections()[0].sensitive_read is SensitiveRead.HOUR
    ws.clock.advance(timedelta(seconds=1))
    assert grants.connections()[0].sensitive_read is SensitiveRead.OFF
    assert grants.set_sensitive_read(live.grant.id, SensitiveRead.ON)
    ws.clock.advance(timedelta(days=1))
    assert grants.connections()[0].sensitive_read is SensitiveRead.ON


# -- from the token to the caller ------------------------------------------------------------------


def test_the_token_check_names_the_connection_and_its_switch(ws: AuthWorkspace) -> None:
    tokens = build_tokens(ws.service, ws.clock)
    issued = tokens.create(ws.sam, "Claude Code test", TokenScope.WRITE)
    grants, access = grant_for(ws)
    check = TokenCheck(tokens, grants)

    def caller(bearer: str) -> Caller | None:
        found = asyncio.run(check.verify_token(bearer))
        assert found is not None
        return caller_of(AuthenticatedUser(found))

    pat = f"pat-{issued.record.id}"
    assert caller(issued.token) == Caller(
        ws.sam, "Claude Code test", TokenScope.WRITE, AiConnection(pat, False)
    )
    tokens.set_sensitive_read(issued.record.id, SensitiveRead.ON)
    on = caller(issued.token)
    assert on is not None and on.connection == AiConnection(pat, True)
    oauth = caller(access)
    assert oauth is not None and oauth.connection.key.startswith("oauth-")
    assert oauth.connection.sensitive_read is False


def test_a_token_without_a_connection_claim_never_becomes_a_caller() -> None:
    bare = AccessToken(token="h", client_id="x", scopes=["read"], subject="P-1", claims={})
    assert caller_of(AuthenticatedUser(bare)) is None
    assert connection_of({"connection": "pat-1"}) is None  # the switch must be there too
    assert connection_of({"connection": "pat-1", "sensitive_read": True}) == AiConnection(
        "pat-1", True
    )


# -- from the caller to the service ----------------------------------------------------------------


Seen = list[tuple[str, AiConnection | None]]


def spied_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[McpTools, Seen]:
    """MCP tools over a page workspace whose service notes every call's action and connection."""
    conn = open_workspace(tmp_path / "ws")
    service = Service(conn, service_registry(tmp_path), (*ALL_TYPES, "page"), clock=StepClock())
    bootstrap_members(service, BOOTSTRAP)
    seen: Seen = []
    original: Callable[[Command, CatalogEntry], WriteContext] = service._context

    def noting(command: Command, entry: CatalogEntry) -> WriteContext:
        seen.append((command.action, command.connection))
        return original(command, entry)

    monkeypatch.setattr(service, "_context", noting)
    return McpTools(service, "https://atrium.example.com", lambda k, p: k), seen


def _apply(service: Service, action: str, **args: JsonValue) -> str:
    command = Command(f"setup-{action}-{len(args)}-{args}", action, ADMIN, Via.WEB, args=args)
    return service.apply(command).target


def _calls(service: Service) -> list[tuple[str, Mapping[str, Any]]]:
    """One valid call of every MCP tool, in an order where each finds what it needs."""
    page = _apply(service, "page.create", title="Synthetic page", body="One line.")
    task = _apply(service, "task.create", title="Synthetic task")
    return [
        ("describe_schema", {}),
        ("search", {"query": "Synthetic"}),
        ("get", {"type": "page", "id": page}),
        ("list", {"type": "task"}),
        ("list_activity", {}),
        ("create", {"type": "page", "fields": {"title": "Made over MCP"}}),
        ("update", {"type": "task", "id": task, "fields": {"title": "Renamed task"}}),
        ("link", {"from": page, "rel": "about", "to": task}),
        ("unlink", {"from": page, "rel": "about", "to": task}),
        ("add_external_ref", {"object": page, "ext_id": "X-1"}),
        ("remove_external_ref", {"object": page, "ref": 1}),
        ("list_external_refs", {"ext_id_prefix": "X-"}),
        ("set_task_status", {"id": task, "status": "ready"}),
        ("assign_task", {"id": task, "assignee": MEMBER}),
        ("add_task_note", {"id": task, "body": "Progress."}),
        ("revise_page", {"id": page, "body": "Two lines."}),
        ("edit_page", {"id": page, "base_ver": 2, "old": "Two", "new": "Three"}),
        ("append_page", {"id": page, "content": "More."}),
    ]


@pytest.mark.parametrize("switch", [False, True])
def test_every_mcp_call_reaches_the_service_with_its_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, switch: bool
) -> None:
    tools, seen = spied_tools(tmp_path, monkeypatch)
    connection = AiConnection("oauth-7", switch)
    caller = Caller(MEMBER, "Synthetic AI", TokenScope.WRITE, connection)
    calls = _calls(tools.service)
    assert {name for name, _ in calls} == set(tools.tools)  # every tool, none left out
    for name, args in calls:
        seen.clear()
        result = tools.call(name, dict(args), caller)
        assert not result.error, (name, result.data)
        assert seen and all(found == connection for _, found in seen), (name, seen)


def test_console_and_cli_calls_carry_no_connection_and_always_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools, seen = spied_tools(tmp_path, monkeypatch)
    service = tools.service
    page = _apply(service, "page.create", title="Console page")
    service.read(ADMIN, Via.WEB, "page.get", {"id": page})
    service.search(ADMIN, Via.CLI, "Console")
    assert [found for _, found in seen] == [None, None, None]


def test_the_write_context_says_whether_the_call_may_read_sensitive_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools, _ = spied_tools(tmp_path, monkeypatch)
    entry = tools.service.catalog["page.get"]

    def context(connection: AiConnection | None) -> WriteContext:
        command = Command("", "page.get", ADMIN, Via.MCP, connection=connection)
        return WriteContext(tools.service.conn, tools.service.active, command, entry, "now")

    assert context(None).reads_sensitive is True  # a person's path
    assert context(AiConnection("pat-1", True)).reads_sensitive is True
    assert context(AiConnection("pat-1", False)).reads_sensitive is False


# -- over HTTP, as `atrium serve` runs it ----------------------------------------------------------

BASE_URL = "https://atrium.example.com"  # the example config's server.base_url
JSON_RPC = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def test_over_http_the_switch_is_read_on_every_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert cli_main(["--data", str(tmp_path), "init"]) == 0
    assembled = assemble(DataFolder(tmp_path))
    service = assembled.service
    seen: Seen = []
    original = service._context

    def noting(command: Command, entry: CatalogEntry) -> WriteContext:
        seen.append((command.action, command.connection))
        return original(command, entry)

    monkeypatch.setattr(service, "_context", noting)
    issued = assembled.tokens.create("P-1", "Claude Code test", TokenScope.READ)
    key = f"pat-{issued.record.id}"
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    body["params"] = {"name": "describe_schema", "arguments": {}}
    headers = JSON_RPC | {"Authorization": f"Bearer {issued.token}"}

    def connection(client: TestClient) -> AiConnection | None:
        seen.clear()
        assert client.post("/mcp", json=body, headers=headers).status_code == 200
        return seen[-1][1]

    try:
        with TestClient(assembled.console.app(), base_url=BASE_URL) as client:
            assert connection(client) == AiConnection(key, False)
            assembled.tokens.set_sensitive_read(issued.record.id, SensitiveRead.HOUR)
            assert connection(client) == AiConnection(key, True)
            service.conn.execute(  # the hour ran out a second ago
                "UPDATE personal_tokens SET sensitive_read_until = ? WHERE id = ?",
                (stamp(datetime.now(UTC) - timedelta(seconds=1)), issued.record.id),
            )
            assert connection(client) == AiConnection(key, False)
    finally:
        service.conn.close()
