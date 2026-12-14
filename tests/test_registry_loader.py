"""Type definition files load into one registry, and every mistake in them is reported at once."""

from pathlib import Path

import pytest
from registry_samples import ORGANIZATION_TOML, registry_with_organization, types_dir_with

from atrium.core.config.types import RESERVED_TYPES
from atrium.core.contracts import Prefix
from atrium.core.registry import (
    COMMON_ACTIONS,
    TYPE_PREFIXES,
    FieldKind,
    Grade,
    RegistryError,
    Role,
    load_registry,
)


def test_person_is_defined_with_prefix_table_and_route() -> None:
    person = load_registry().get("person")
    assert (person.prefix, person.table, person.route) == (Prefix.PERSON, "persons", "people")
    assert person.always_on
    assert person.title_field == "name"
    assert person.field("kind").values == ("member", "contact")
    assert person.field("name").required and person.field("name").max_length == 120
    assert person.field("email").kind is FieldKind.EMAIL
    assert person.field("memo").default == ""


def test_member_only_fields_apply_only_to_members() -> None:
    person = load_registry().get("person")
    member_only = {f.name for f in person.fields if f.when is not None}
    assert member_only == {"role", "active", "locale", "timezone"}
    assert all(person.field(n).when.values == ("member",) for n in member_only)  # type: ignore[union-attr]


def test_person_relations_and_search_fields() -> None:
    person = load_registry().get("person")
    assert {(r.rel, r.to) for r in person.relations} == {
        ("works_at", ("organization",)),
        ("attended", ("meeting",)),
    }
    assert person.search.title == "name"
    assert set(person.search.body) == {"title", "email", "memo"}


def test_person_grades_contacts_write_members_human_admin() -> None:
    person = load_registry().get("person")
    assert set(person.actions) == set(COMMON_ACTIONS)
    for action in ("create", "update"):
        rule = person.actions[action]
        assert rule.resolve({"kind": "contact"}) == (Grade.WRITE, Role.MEMBER)
        assert rule.resolve({"kind": "member"}) == (Grade.HUMAN, Role.ADMIN)
    assert person.actions["retract"].resolve({}) == (Grade.HUMAN, Role.MEMBER)
    assert person.actions["purge"].resolve({}) == (Grade.HUMAN, Role.ADMIN)


def test_registry_type_names_are_the_reserved_thirteen() -> None:
    assert set(TYPE_PREFIXES) == RESERVED_TYPES
    registry = load_registry()
    assert {t.name for t in registry.types if t.always_on} == {"person", "task"}


def test_relations_to_undefined_or_switched_off_types_are_not_offered(tmp_path: Path) -> None:
    assert load_registry().relations("person") == ()
    registry = registry_with_organization(tmp_path)
    assert registry.allows_link("person", "works_at", "organization")
    assert not registry.allows_link("person", "works_at", "person")
    assert not registry.allows_link("person", "attended", "meeting")
    assert registry.active([]).relations("person") == ()
    assert registry.active(["organization"]).allows_link("person", "works_at", "organization")


BROKEN_TOML = """
[type]
name = "organization"
prefix = "X"
table = "organizations"
route = "orgs"
title_field = "nickname"

[[fields]]
name = "name"
kind = "string"

[[fields]]
name = "tier"
kind = "enum"

[search]
title = "name"
body = []

[list]
columns = ["name"]
filters = []
sort = "name"

[actions.list]
grade = "read"
[actions.retract]
grade = "write"
[actions.archive]
grade = "read"

[colours]
x = 1
"""


def test_every_problem_in_a_definition_is_reported_together(tmp_path: Path) -> None:
    with pytest.raises(RegistryError) as caught:
        load_registry(types_dir_with(tmp_path, organization=BROKEN_TOML))
    problems = "\n".join(caught.value.problems)
    for expected in (
        "organization.toml: colours: unknown section",
        "organization.toml: type.prefix: organization uses prefix 'O'",
        "organization.toml: fields[0].kind: must be one of",
        "organization.toml: fields[1].values: enum fields need values",
        "organization.toml: type.title_field: no field named 'nickname'",
        "organization.toml: actions.archive: not a common action",
        "organization.toml: actions.get: missing",
        "organization.toml: actions.retract.grade: must be human for every type",
    ):
        assert expected in problems, expected


def test_unreadable_toml_and_misnamed_file_are_reported(tmp_path: Path) -> None:
    directory = types_dir_with(tmp_path, broken="[type\nname=")
    (directory / "org.toml").write_text(ORGANIZATION_TOML, encoding="utf-8")
    with pytest.raises(RegistryError) as caught:
        load_registry(directory)
    problems = caught.value.problems
    assert any(p.startswith("broken.toml: cannot read") for p in problems)
    assert "org.toml: type.name: file must be named organization.toml" in problems


def test_unknown_type_name_and_relation_target_are_refused(tmp_path: Path) -> None:
    bad = ORGANIZATION_TOML.replace('name = "organization"', 'name = "client"', 1)
    bad += '\n[[relations]]\nrel = "works_at"\nto = ["galaxy"]\n'
    with pytest.raises(RegistryError) as caught:
        load_registry(types_dir_with(tmp_path, client=bad))
    problems = "\n".join(caught.value.problems)
    assert "type.name: 'client' is not one of the thirteen types" in problems
    assert "relations[0].to: unknown type 'galaxy'" in problems


def test_conditions_must_test_enum_values_that_exist(tmp_path: Path) -> None:
    bad = ORGANIZATION_TOML.replace(
        '[actions.create]\ngrade = "write"',
        '[actions.create]\ngrade = "write"\n'
        'escalate = [{ when = { field = "relationship", in = ["former"] }, grade = "human" }]',
    )
    with pytest.raises(RegistryError) as caught:
        load_registry(types_dir_with(tmp_path, organization=bad))
    assert any(
        "must test values of the enum field 'relationship'" in p for p in caught.value.problems
    )


def test_two_types_cannot_share_a_table(tmp_path: Path) -> None:
    bad = ORGANIZATION_TOML.replace('table = "organizations"', 'table = "persons"')
    with pytest.raises(RegistryError) as caught:
        load_registry(types_dir_with(tmp_path, organization=bad))
    expected = "registry: table 'persons' is used by more than one type (organization, person)"
    assert expected in caught.value.problems


def test_page_mentions_are_drawn_from_the_body_and_owned_by_the_write_function() -> None:
    registry = load_registry()
    mentions = next(r for r in registry.get("page").relations if r.rel == "mentions")
    assert (mentions.to, mentions.from_text) == (("page", "task", "event"), "body")
    assert registry.owned("page", "mentions") and registry.owned("page", "child_of")
    assert not registry.owned("page", "about")


def test_a_relation_drawn_from_text_needs_a_markdown_field(tmp_path: Path) -> None:
    bad = (
        ORGANIZATION_TOML + '\n[[relations]]\nrel = "names"\nto = ["person"]\nfrom_text = "name"\n'
    )
    with pytest.raises(RegistryError) as caught:
        load_registry(types_dir_with(tmp_path, organization=bad))
    assert any("from_text: no markdown field named 'name'" in p for p in caught.value.problems)


def test_a_page_summary_has_its_own_search_column() -> None:
    page = load_registry().get("page")
    assert (page.search.title, page.search.summary, page.search.body) == (
        "title",
        "summary",
        ("body",),
    )
    assert load_registry().get("person").search.summary is None


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        (
            '[search]\ntitle = "name"\nsummary = "nickname"\nbody = []',
            "organization.toml: search.summary: no field named 'nickname'",
        ),
        (
            '[search]\ntitle = "name"\nsummary = ""\nbody = []',
            "organization.toml: search.summary: must be a non-empty string",
        ),
        (
            '[search]\ntitle = "name"\nheadline = "name"\nbody = []',
            "organization.toml: search: must be { title = <field>, body = [<fields>], summary = "
            "<field> }",
        ),
    ],
)
def test_a_bad_search_summary_is_reported(tmp_path: Path, search: str, expected: str) -> None:
    text = ORGANIZATION_TOML.replace('[search]\ntitle = "name"\nbody = []', search)
    assert text != ORGANIZATION_TOML
    with pytest.raises(RegistryError) as caught:
        load_registry(types_dir_with(tmp_path, organization=text))
    assert expected in caught.value.problems
