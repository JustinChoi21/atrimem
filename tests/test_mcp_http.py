"""`/mcp` over HTTP — Streamable HTTP (stateless · JSON), bearer tokens, 401 (ADR-010 · REQ-082).

The app is assembled the way `atrium serve` does (`atrium.app.wiring.assemble`) on a synthetic data
folder.
"""

import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from page_samples import (
    NEW_WORD,
    OLD_WORD,
    PARTICLE_WORD,
    TWO_LETTER_WORD,
    WIKI_BODY_V1,
    WIKI_BODY_V2,
    WIKI_TITLE,
)
from starlette.testclient import TestClient

from atrium.app.web.server import MCP_MAX_BODY_BYTES
from atrium.app.wiring import Assembled, app_distribution, app_version, assemble
from atrium.cli.main import main
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, TokenScope, Via

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"  # the example config's server.base_url
INSTRUCTIONS = (
    "This is the memory of Alex Admin: wiki pages and tasks. Write in the language the page is in."
)
# The one generic sentence every connection gets after the workspace's own (ADR-021 ⑧ · #122).
SENSITIVE_NOTE = (
    "Some items may not be visible on this connection; if the user needs them, they can view them"
    " in the Atrium console or ask an admin to change this connection."
)
JSON_RPC = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def assembled(tmp_path: Path) -> Iterator[Assembled]:
    assert main(["--data", str(tmp_path), "init"]) == 0
    built = assemble(DataFolder(tmp_path))
    yield built
    built.service.conn.close()


@pytest.fixture
def client(assembled: Assembled) -> Iterator[TestClient]:
    with TestClient(assembled.console.app(), base_url=BASE_URL) as test_client:
        yield test_client


def token(assembled: Assembled, scope: TokenScope = TokenScope.WRITE) -> str:
    return assembled.tokens.create("P-1", "Claude Code test", scope, timedelta(days=1)).token


def rpc(client: TestClient, bearer: str | None, method: str, params: Any = None) -> Any:
    headers = dict(JSON_RPC)
    if bearer is not None:
        headers["Authorization"] = f"Bearer {bearer}"
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", json=body, headers=headers)


def call(client: TestClient, bearer: str, name: str, **arguments: JsonValue) -> dict[str, Any]:
    response = rpc(client, bearer, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()["result"]
    return result


def test_initialize_answers_json_with_the_workspace_instructions(
    client: TestClient, assembled: Assembled
) -> None:
    params = {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "synthetic-client", "version": "0"},
    }
    response = rpc(client, token(assembled), "initialize", params)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert "mcp-session-id" not in response.headers  # stateless
    result = response.json()["result"]
    assert result["instructions"] == f"{INSTRUCTIONS}\n\n{SENSITIVE_NOTE}"
    assert result["serverInfo"]["name"] == app_distribution()  # `atrimem` or `atrium`
    assert result["serverInfo"]["version"] == app_version()  # pyproject's — #145


def test_tools_list_is_the_catalog_projection(client: TestClient, assembled: Assembled) -> None:
    tools = rpc(client, token(assembled), "tools/list").json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"describe_schema", "search", "create", "list_activity"} <= names
    assert not names & {"retract", "restore", "purge", "delete", "undo"}
    create = next(t for t in tools if t["name"] == "create")
    assert create["annotations"]["readOnlyHint"] is False
    assert create["inputSchema"]["required"] == ["type", "fields"]


@pytest.mark.parametrize("bearer", [None, "atr_pat_not-a-real-token"])
def test_a_missing_or_unknown_token_gets_401_with_www_authenticate(
    client: TestClient, bearer: str | None
) -> None:
    response = rpc(client, bearer, "tools/list")
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer ")
    assert "set-cookie" not in response.headers  # no console cookies on the MCP path


def test_a_revoked_or_expired_token_stops_working(client: TestClient, assembled: Assembled) -> None:
    revoked = assembled.tokens.create("P-1", "Revoked", TokenScope.READ, timedelta(days=1))
    expired = assembled.tokens.create("P-1", "Expired", TokenScope.READ, timedelta(days=1))
    assert rpc(client, revoked.token, "tools/list").status_code == 200
    assembled.tokens.revoke(revoked.record.id)
    assembled.service.conn.execute(
        "UPDATE personal_tokens SET expires_at = '2000-01-01T00:00:00Z' WHERE id = ?",
        (expired.record.id,),
    )
    assert rpc(client, revoked.token, "tools/list").status_code == 401
    assert rpc(client, expired.token, "tools/list").status_code == 401


def test_a_deactivated_member_s_token_is_refused_at_once(
    client: TestClient, assembled: Assembled
) -> None:
    service = assembled.service
    applied = service.apply(
        Command(
            uuid4().hex,
            "person.create",
            "P-1",
            Via.CLI,
            args={"name": "Bo Member", "kind": "member", "role": "member", "active": True},
        )
    )
    bearer = assembled.tokens.create(applied.target, "Bo laptop", TokenScope.WRITE).token
    assert rpc(client, bearer, "tools/list").status_code == 200
    service.apply(
        Command(
            uuid4().hex,
            "person.update",
            "P-1",
            Via.WEB,
            target=applied.target,
            args={"active": False},
        )
    )
    assert rpc(client, bearer, "tools/list").status_code == 401


def test_a_write_through_http_is_recorded_as_mcp_with_the_token_name(
    client: TestClient, assembled: Assembled
) -> None:
    bearer = token(assembled)
    fields: JsonValue = {"name": "Uma Contact", "kind": "contact", "memo": "부산 출장 담당"}
    written = call(client, bearer, "create", type="person", fields=fields)
    assert written["isError"] is False
    created = written["structuredContent"]
    assert created["url"] == f"{BASE_URL}/people/{created['id']}"
    found = call(client, bearer, "search", query="부산")["structuredContent"]["items"]
    assert [item["id"] for item in found] == [created["id"]]
    activity = call(client, bearer, "list_activity", target=created["id"])["structuredContent"]
    commit = activity["items"][0]
    assert (commit["via"], commit["client"], commit["actor"]) == ("mcp", "Claude Code test", "P-1")


def test_a_page_revised_over_http_is_found_by_its_latest_korean_body(
    client: TestClient, assembled: Assembled
) -> None:
    bearer = token(assembled)
    fields: JsonValue = {"title": WIKI_TITLE, "body": WIKI_BODY_V1}
    page_id = call(client, bearer, "create", type="page", fields=fields)["structuredContent"]["id"]

    def found(query: str) -> list[str]:
        result = call(client, bearer, "search", query=query)["structuredContent"]
        return [item["id"] for item in result["items"]]

    assert found(PARTICLE_WORD) == found(TWO_LETTER_WORD) == found(OLD_WORD) == [page_id]
    revised = call(client, bearer, "revise_page", id=page_id, body=WIKI_BODY_V2, base_ver=1)
    assert revised["isError"] is False and revised["structuredContent"]["ver"] == 2
    assert (found(OLD_WORD), found(NEW_WORD)) == ([], [page_id])


def test_a_refusal_is_a_tool_error_with_a_sentence(
    client: TestClient, assembled: Assembled
) -> None:
    bearer = token(assembled, TokenScope.READ)
    fields: JsonValue = {"name": "Uma Contact", "kind": "contact"}
    result = call(client, bearer, "create", type="person", fields=fields)
    assert result["isError"] is True
    assert result["structuredContent"]["error"] == "out_of_scope"
    assert result["structuredContent"]["message"].startswith("This token is read-only")


def test_a_foreign_host_header_is_refused(client: TestClient, assembled: Assembled) -> None:
    headers = {**JSON_RPC, "Authorization": f"Bearer {token(assembled)}", "Host": "evil.test"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert client.post("/mcp", json=body, headers=headers).status_code == 421


# -- body ceiling (2026-12-12 internal security audit C7) ---------------------------------------


def _create_page_body(body: str) -> bytes:
    params = {
        "name": "create",
        "arguments": {"type": "page", "fields": {"title": "Big", "body": body}},
    }
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    return json.dumps(call, ensure_ascii=True).encode()  # every Hangul syllable is `\\uXXXX`


def test_a_full_page_body_fits_under_the_mcp_ceiling(
    client: TestClient, assembled: Assembled
) -> None:
    sent = _create_page_body("가" * 50_000)  # the page body's max_length, 6 bytes each escaped
    assert len(sent) < MCP_MAX_BODY_BYTES
    headers = {**JSON_RPC, "Authorization": f"Bearer {token(assembled)}"}
    response = client.post("/mcp", content=sent, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["result"]["isError"] is False


def test_an_mcp_body_over_the_ceiling_gets_413_and_writes_nothing(
    client: TestClient, assembled: Assembled
) -> None:
    sent = _create_page_body("x" * (MCP_MAX_BODY_BYTES + 1))
    headers = {**JSON_RPC, "Authorization": f"Bearer {token(assembled)}"}
    before = assembled.service.conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
    assert client.post("/mcp", content=sent, headers=headers).status_code == 413
    after = assembled.service.conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
    assert after == before


def test_a_streamed_mcp_body_stops_at_the_ceiling(client: TestClient, assembled: Assembled) -> None:
    """No `Content-Length`: counted as it arrives and cut at the ceiling (a stranger's body is
    never read — the bearer check answers 401 first)."""
    chunk = b"x" * (64 * 1024)
    sent = 0

    def endless() -> Iterator[bytes]:
        nonlocal sent
        while sent <= MCP_MAX_BODY_BYTES + 8 * len(chunk):  # under the SDK's own 4 MiB
            sent += len(chunk)
            yield chunk

    headers = {**JSON_RPC, "Authorization": f"Bearer {token(assembled)}"}
    response = client.post("/mcp", content=endless(), headers=headers)
    assert response.status_code == 413
