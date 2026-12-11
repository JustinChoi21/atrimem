"""Field validators generated from type definitions normalize good input and name what is wrong."""

import re
import unicodedata
from pathlib import Path

from registry_samples import registry_with_organization

import atrium.core.registry.validate as validate_module
from atrium.core.registry import build_validator, load_registry
from atrium.core.registry.keys import VALIDATION_CODES

PERSON = build_validator(load_registry().get("person"))


def _codes(result_errors: tuple[object, ...]) -> set[tuple[str, str]]:
    return {(e.field, e.code) for e in result_errors}  # type: ignore[attr-defined]


def test_contact_is_normalized_and_gets_defaults() -> None:
    decomposed = unicodedata.normalize("NFD", "한지우")
    result = PERSON.create(
        {"name": f"  {decomposed} ", "kind": "contact", "email": " Jiwoo@Example.COM "}
    )
    assert result.ok, result.errors
    assert result.values["name"] == unicodedata.normalize("NFC", "한지우")
    assert result.values["email"] == "jiwoo@example.com"
    assert result.values["memo"] == ""


def test_missing_required_fields_are_named() -> None:
    result = PERSON.create({"kind": "contact"})
    assert _codes(result.errors) == {("name", "required")}
    assert result.errors[0].message_key == "validation.required"


def test_member_needs_role_and_active_and_contact_must_not_have_them() -> None:
    member = PERSON.create({"name": "Alex Admin", "kind": "member"})
    assert _codes(member.errors) == {("role", "required"), ("active", "required")}
    ok = PERSON.create({"name": "Alex Admin", "kind": "member", "role": "admin", "active": True})
    assert ok.ok
    contact = PERSON.create({"name": "Sam Sample", "kind": "contact", "role": "admin"})
    assert _codes(contact.errors) == {("role", "not_applicable")}


def test_wrong_values_are_reported_per_field() -> None:
    result = PERSON.create(
        {
            "name": "x" * 121,
            "kind": "robot",
            "email": "not-an-email",
            "title": "line one\nline two",
            "nickname": "Sam",
        }
    )
    assert _codes(result.errors) == {
        ("name", "too_long"),
        ("kind", "not_in_values"),
        ("email", "not_email"),
        ("title", "one_line"),
        ("nickname", "unknown_field"),
    }
    too_long = next(e for e in result.errors if e.code == "too_long")
    assert too_long.params == {"max": 120}


def test_update_returns_only_changes_and_judges_the_whole_record() -> None:
    current = {"name": "Sam Sample", "kind": "contact", "memo": ""}
    result = PERSON.update(current, {"title": "Designer"})
    assert result.ok and result.values == {"title": "Designer"}
    promoted = PERSON.update(current, {"kind": "member"})
    assert _codes(promoted.errors) == {("role", "required"), ("active", "required")}
    cleared = PERSON.update(current, {"memo": None, "name": " "})
    assert cleared.values["memo"] == ""
    assert _codes(cleared.errors) == {("name", "required")}


def test_date_datetime_int_and_ref_fields(tmp_path: Path) -> None:
    org = build_validator(registry_with_organization(tmp_path).get("organization"))
    good = org.create(
        {
            "name": "Example Co",
            "founded_on": "2020-02-29",
            "next_call_at": "2026-11-18T09:30:00-06:00",
            "headcount": 12,
            "owner": "P-3",
        }
    )
    assert good.ok, good.errors
    assert good.values["next_call_at"] == "2026-11-18T15:30:00Z"
    assert good.values["relationship"] == "prospect"
    bad = org.create(
        {
            "name": "Example Co",
            "founded_on": "2021-02-29",
            "next_call_at": "2026-11-18T09:30:00",
            "headcount": True,
            "owner": "O-3",
        }
    )
    assert _codes(bad.errors) == {
        ("founded_on", "not_date"),
        ("next_call_at", "datetime_needs_offset"),
        ("headcount", "not_int"),
        ("owner", "not_ref"),
    }


def test_every_validation_code_has_a_message_key() -> None:
    source = Path(validate_module.__file__).read_text(encoding="utf-8")
    used = set(re.findall(r'_fail\("([a-z_]+)"', source))
    used |= set(re.findall(r'FieldError\([^,]+, "([a-z_]+)"', source))
    assert used == set(VALIDATION_CODES)
