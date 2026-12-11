"""MCP input schemas and `describe_schema` come from the registry and follow the grades."""

import json
from pathlib import Path

from registry_samples import registry_with_organization

from atrium.core.registry import load_registry
from atrium.core.registry.mcp import (
    create_input_schema,
    describe_schema,
    mcp_types,
    typed_tool_schemas,
    update_input_schema,
)


def test_create_schema_offers_contacts_only_and_hides_member_fields() -> None:
    schema = create_input_schema(load_registry().get("person"))
    properties = schema["properties"]
    assert properties["kind"]["enum"] == ["contact"]
    assert not {"role", "active", "locale", "timezone"} & set(properties)
    assert schema["required"] == ["name", "kind"]
    assert properties["name"]["maxLength"] == 120
    assert properties["email"]["anyOf"][0]["format"] == "email"
    assert schema["additionalProperties"] is False


def test_update_schema_has_no_required_fields() -> None:
    schema = update_input_schema(load_registry().get("person"))
    assert "required" not in schema
    assert schema["minProperties"] == 1


def test_ref_field_schema_names_the_target_prefixes(tmp_path: Path) -> None:
    org = registry_with_organization(tmp_path).get("organization")
    owner = create_input_schema(org)["properties"]["owner"]["anyOf"][0]
    assert owner["pattern"] == "^(P)-[1-9][0-9]*$"


def test_describe_schema_lists_switched_on_types_and_what_ai_may_do(tmp_path: Path) -> None:
    registry = registry_with_organization(tmp_path)
    person_only = describe_schema(registry.active([]))
    assert [t["type"] for t in person_only["types"]] == ["person", "task"]
    person = person_only["types"][0]
    assert person["relations"] == []
    assert person["incoming"] == [{"from": "task", "rel": "owed_to"}]
    assert person["actions"]["create"] == {
        "grade": "write",
        "human_when": [{"field": "kind", "in": ["member"]}],
    }
    assert person["actions"]["retract"] == {"grade": "human"}
    assert person["ai_actions"] == ["list", "get", "search", "create", "update"]
    both = describe_schema(registry.active(["organization"]))
    person = next(t for t in both["types"] if t["type"] == "person")
    assert person["relations"] == [{"rel": "works_at", "to": ["organization"]}]
    organization = next(t for t in both["types"] if t["type"] == "organization")
    assert organization["incoming"] == [
        {"from": "person", "rel": "works_at"},
        {"from": "task", "rel": "owed_to"},
    ]
    json.dumps(both)  # the result is plain JSON


def test_typed_tools_take_only_types_whose_action_is_not_human(tmp_path: Path) -> None:
    registry = registry_with_organization(tmp_path).active(["organization"])
    schemas = typed_tool_schemas(registry)
    assert set(schemas) == {"search", "get", "list", "create", "update"}
    assert schemas["create"]["properties"]["type"]["enum"] == ["organization", "person", "task"]
    assert schemas["update"]["required"] == ["type", "id", "fields"]
    assert schemas["get"]["required"] == ["type", "id"]
    assert schemas["search"]["required"] == ["query"]  # no type = every searchable type
    assert mcp_types(registry, "retract") == ()
