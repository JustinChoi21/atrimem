"""MCP tools — the catalog projection and the grades over MCP (REQ-007 · ADR-010 · SCREENS §11).

- every MCP path maps to a catalog action, every catalog action with an MCP tool has that tool
- no human action runs through any tool — by base grade or by escalation on the record
- a `read` token writes nothing; writes record `via=mcp` and the token name as `client` (REQ-024)
- list tools page at 20 by default and 100 at most; Korean search works through the tool
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from registry_samples import types_dir_with
from service_samples import (
    ADMIN,
    BOOTSTRAP,
    MEMBER,
    ORGANIZATION_TOML,
    SYSTEM_TOML,
    StepClock,
    counts,
    open_workspace,
)

from atrium.app.mcp.tools import DEFAULT_PAGE, MAX_PAGE, Caller, McpTools
from atrium.core.contracts.records import AiConnection, TokenScope, Via
from atrium.core.registry import Grade, load_registry
from atrium.core.registry.mcp import TYPED_TOOLS
from atrium.core.service import Service, bootstrap_members
from atrium.core.store import changelog

BASE_URL = "https://atrium.example.com"
WRITER = Caller(MEMBER, "Claude Code test", TokenScope.WRITE, AiConnection("pat-1", False))
READER = Caller(MEMBER, "Read-only test", TokenScope.READ, AiConnection("pat-2", False))
# A synthetic type every action of which is human — like BusinessLine (ARCHITECTURE §6).
BUSINESS_LINE_TOML = (
    ORGANIZATION_TOML.replace('name = "organization"', 'name = "business_line"')
    .replace('prefix = "O"', 'prefix = "B"')
    .replace('table = "organizations"', 'table = "business_lines"')
    .replace('route = "orgs"', 'route = "business"')
    .replace(
        '[actions.create]\ngrade = "write"', '[actions.create]\ngrade = "human"\nrole = "admin"'
    )
    .replace(
        '[actions.update]\ngrade = "write"', '[actions.update]\ngrade = "human"\nrole = "admin"'
    )
)


def _text(key: str, params: Mapping[str, object] | None) -> str:
    return key if not params else f"{key} {dict(params)}"


def make_tools(tmp_path: Path) -> McpTools:
    registry = load_registry(
        types_dir_with(
            tmp_path,
            organization=ORGANIZATION_TOML,
            system=SYSTEM_TOML,
            business_line=BUSINESS_LINE_TOML,
        )
    )
    conn = open_workspace(tmp_path / "ws")
    service = Service(
        conn, registry, ("organization", "system", "business_line"), clock=StepClock()
    )
    bootstrap_members(service, BOOTSTRAP)
    return McpTools(service, BASE_URL, _text)


def ok(tools: McpTools, name: str, caller: Caller = WRITER, **args: Any) -> dict[str, Any]:
    result = tools.call(name, args, caller)
    assert not result.error, result.data
    return result.data


def refused(tools: McpTools, name: str, caller: Caller = WRITER, **args: Any) -> str:
    result = tools.call(name, args, caller)
    assert result.error, result.data
    code = result.data["error"]
    assert isinstance(code, str)
    return code


# -- the projection --------------------------------------------------------------------------------


def test_every_mcp_path_maps_to_a_catalog_action_and_every_mcp_action_has_its_tool(
    tmp_path: Path,
) -> None:
    tools = make_tools(tmp_path)
    catalog = tools.service.catalog
    mapped = {action for tool in tools.tools.values() for action in tool.actions}
    assert mapped <= set(catalog)
    assert mapped == {a for a, e in catalog.items() if e.mcp_tool is not None}
    for tool in tools.tools.values():
        assert all(catalog[a].mcp_tool == tool.name for a in tool.actions)
    for name, tool in tools.tools.items():
        if name in TYPED_TOOLS:  # every `type` value the schema offers resolves to a mapped action
            for type_name in tool.input_schema["properties"]["type"]["enum"]:
                assert tools.action_for(name, {"type": type_name}) in tool.actions


def test_the_tool_list_is_the_common_set_and_the_task_tools(tmp_path: Path) -> None:
    assert set(make_tools(tmp_path).tools) == {
        "describe_schema", "search", "get", "list", "list_activity", "create", "update",
        "link", "unlink", "add_external_ref", "remove_external_ref", "list_external_refs",
        "set_task_status", "assign_task", "add_task_note",
    }  # fmt: skip


def test_no_tool_maps_to_a_human_action(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    human = {a for a, e in tools.service.catalog.items() if e.grade is Grade.HUMAN}
    assert human  # retract · restore · purge of every type, business_line create · update
    assert all(not human & set(tool.actions) for tool in tools.tools.values())
    assert "business_line" not in tools.tools["create"].input_schema["properties"]["type"]["enum"]


# -- human actions never run -----------------------------------------------------------------------


def test_a_human_grade_type_is_refused_through_create_and_update(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    before = counts(tools.service)
    assert refused(tools, "create", type="business_line", fields={"name": "Books"}) == "human_only"
    assert (
        refused(tools, "update", type="business_line", id="B-1", fields={"name": "X"})
        == "human_only"
    )
    assert counts(tools.service) == before


def test_a_record_that_escalates_to_human_is_refused(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    org = ok(tools, "create", type="organization", fields={"name": "Example Co"})["id"]
    before = counts(tools.service)
    member = {"name": "Eve Member", "kind": "member", "role": "admin", "active": True}
    assert refused(tools, "create", type="person", fields=member) == "human_only"
    assert refused(tools, "update", type="person", id=ADMIN, fields={"title": "X"}) == "human_only"
    assert refused(tools, "link", **{"from": ADMIN, "rel": "works_at", "to": org}) == "human_only"
    assert counts(tools.service) == before


@pytest.mark.parametrize("verb", ["retract", "restore", "purge"])
def test_human_verbs_have_no_tool_name_to_call(tmp_path: Path, verb: str) -> None:
    tools = make_tools(tmp_path)
    assert refused(tools, verb, type="organization", id="O-1") == "unknown_action"
    assert refused(tools, f"organization.{verb}", id="O-1") == "unknown_action"


def test_an_unknown_type_is_a_field_error(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    result = tools.call("list", {"type": "spaceship"}, WRITER)
    assert result.error
    assert result.data["fields"] == [
        {"field": "type", "code": "not_in_values", "message": "validation.not_in_values"}
    ]


# -- scope and the change log ----------------------------------------------------------------------


def test_a_read_token_reads_but_never_writes(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    org = ok(tools, "create", type="organization", fields={"name": "Example Co"})["id"]
    before = counts(tools.service)
    contact = {"name": "Uma Contact", "kind": "contact"}
    assert refused(tools, "create", READER, type="person", fields=contact) == "out_of_scope"
    assert refused(tools, "update", READER, type="organization", id=org, fields={"memo": "x"}) == (
        "out_of_scope"
    )
    assert refused(tools, "add_external_ref", READER, object=org, ext_id="X-1") == "out_of_scope"
    assert counts(tools.service) == before
    assert ok(tools, "get", READER, type="organization", id=org)["id"] == org
    assert ok(tools, "describe_schema", READER)["types"]


def test_writes_record_via_mcp_and_the_token_name(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    written = ok(tools, "create", type="organization", fields={"name": "Example Co"})
    assert written["url"] == f"{BASE_URL}/orgs/{written['id']}"
    assert written["undo"].startswith("mcp.undo_hint")
    commit = changelog.recent_commits(tools.service.conn, 1, None)[0]
    assert (commit.seq, commit.actor, commit.via, commit.client) == (
        written["commit"], MEMBER, Via.MCP, "Claude Code test"
    )  # fmt: skip


def test_the_idempotency_key_makes_a_retry_safe(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    args: dict[str, Any] = {"type": "organization", "fields": {"name": "Once"}}
    first = ok(tools, "create", idempotency_key="k-1", **args)
    again = ok(tools, "create", idempotency_key="k-1", **args)
    assert (again["id"], again["commit"], again["replayed"]) == (first["id"], first["commit"], True)


def test_update_with_a_stale_base_ver_is_a_conflict(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    org = ok(tools, "create", type="organization", fields={"name": "Example Co"})
    ok(tools, "update", type="organization", id=org["id"], fields={"memo": "a"}, base_ver=1)
    stale = {"type": "organization", "id": org["id"], "fields": {"memo": "b"}, "base_ver": 1}
    assert refused(tools, "update", **stale) == "conflict"


def test_relations_and_external_refs_round_trip(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    org = ok(tools, "create", type="organization", fields={"name": "Example Co"})["id"]
    person = ok(tools, "create", type="person", fields={"name": "Uma Contact", "kind": "contact"})
    ends: dict[str, Any] = {"from": person["id"], "rel": "works_at", "to": org}
    ok(tools, "link", **ends)
    ok(tools, "add_external_ref", object=org, url="https://crm.example.com/o/1", label="CRM")
    found = ok(tools, "get", type="organization", id=org, include_links=True)
    ref = found["external_refs"][0]["ref"]
    assert {**ends, "title": "Uma Contact"} in found["links"]
    assert found["links_total"] == 1 and found["links_truncated"] is False
    ok(tools, "remove_external_ref", object=org, ref=ref)
    ok(tools, "unlink", **ends)
    assert ok(tools, "get", type="organization", id=org)["external_refs"] == []


def test_a_secret_in_an_external_ref_is_refused(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    org = ok(tools, "create", type="organization", fields={"name": "Example Co"})["id"]
    secret = "sk_live_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    assert refused(tools, "add_external_ref", object=org, ext_id=secret) == "invalid"


# -- reads: paging, search, activity, long text ----------------------------------------------------


def test_list_pages_at_twenty_by_default_and_refuses_more_than_a_hundred(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    for n in range(DEFAULT_PAGE + 5):
        ok(tools, "create", type="organization", fields={"name": f"Org {n:02d}"})
    first = ok(tools, "list", type="organization")
    assert len(first["items"]) == DEFAULT_PAGE and first["next_cursor"] is not None
    assert first["items"][0]["url"].startswith(f"{BASE_URL}/orgs/O-")
    rest = ok(tools, "list", type="organization", cursor=first["next_cursor"])
    assert len(rest["items"]) == 5 and rest["next_cursor"] is None
    assert refused(tools, "list", type="organization", limit=MAX_PAGE + 1) == "invalid"


def test_search_finds_korean_text_across_types_or_in_one(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    ok(tools, "create", type="organization", fields={"name": "한빛 상사", "memo": "서울 지사"})
    contact = {"name": "Uma Contact", "kind": "contact", "memo": "서울 담당"}
    ok(tools, "create", type="person", fields=contact)
    everywhere = ok(tools, "search", query="서울")
    assert {item["type"] for item in everywhere["items"]} == {"organization", "person"}
    only_orgs = ok(tools, "search", query="한빛", type="organization")
    assert [item["title"] for item in only_orgs["items"]] == ["한빛 상사"]


def test_list_activity_filters_by_target_and_pages_with_a_cursor(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    org = ok(tools, "create", type="organization", fields={"name": "Example Co"})["id"]
    ok(tools, "update", type="organization", id=org, fields={"memo": "a"})
    ok(tools, "create", type="organization", fields={"name": "Other Co"})
    mine = ok(tools, "list_activity", target=org)
    assert [c["action"] for c in mine["items"]] == ["organization.update", "organization.create"]
    page = ok(tools, "list_activity", via="mcp", limit=2)
    assert len(page["items"]) == 2 and page["next_cursor"] is not None
    last = ok(tools, "list_activity", via="mcp", cursor=page["next_cursor"])
    assert [c["action"] for c in last["items"]] == ["organization.create"]
