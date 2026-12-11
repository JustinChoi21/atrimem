"""`link.add/remove` · `external_ref.add/remove` through the write function (REQ-017 · §6)."""

import json
from pathlib import Path

import pytest
from service_samples import ADMIN, MEMBER, as_object, command, counts, make_service

from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.service import RejectCode, Rejected, Service

pytestmark = pytest.mark.integration


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path)


def _refused(service: Service, cmd: Command) -> Rejected:
    before = counts(service)
    with pytest.raises(Rejected) as caught:
        service.apply(cmd)
    assert counts(service) == before
    return caught.value


def _make(service: Service, action: str, **fields: JsonValue) -> str:
    return service.apply(command(action, args=fields)).target


def _event(service: Service, seq: int) -> tuple[str, str, int, object, object]:
    kind, target, ver, before, after = service.conn.execute(
        "SELECT type, target, ver, before, after FROM commit_events WHERE seq = ?", (seq,)
    ).fetchone()
    return kind, target, ver, json.loads(before or "null"), json.loads(after or "null")


def test_allowed_link_is_added_recorded_and_removed(service: Service) -> None:
    contact = _make(service, "person.create", name="Nia Contact", kind="contact")
    org = _make(service, "organization.create", name="Example Co")
    added = service.apply(
        command("link.add", via=Via.MCP, args={"from": contact, "rel": "works_at", "to": org})
    )
    assert added.target == contact
    assert _event(service, added.seq) == (
        "link.added",
        contact,
        1,
        None,
        {"rel": "works_at", "to": org},
    )
    got = service.read(MEMBER, Via.WEB, "organization.get", {"id": org})
    shown = {"from": contact, "rel": "works_at", "to": org, "title": "Nia Contact"}
    assert shown in as_object(got)["links"]
    removed = service.apply(
        command("link.remove", args={"from": contact, "rel": "works_at", "to": org})
    )
    assert _event(service, removed.seq)[0] == "link.removed"
    assert as_object(service.read(MEMBER, Via.WEB, "organization.get", {"id": org}))["links"] == []


def test_removed_link_can_be_added_again(service: Service) -> None:
    contact = _make(service, "person.create", name="Oli Contact", kind="contact")
    org = _make(service, "organization.create", name="Example Co")
    ends = {"from": contact, "rel": "works_at", "to": org}
    service.apply(command("link.add", args=ends))
    service.apply(command("link.remove", args=ends))
    again = service.apply(command("link.add", args=ends))
    row = service.conn.execute(
        "SELECT created_seq, removed_seq FROM links WHERE from_id = ?", (contact,)
    ).fetchone()
    assert row == (again.seq, None)


def test_relations_the_registry_does_not_allow_are_refused(service: Service) -> None:
    contact = _make(service, "person.create", name="Pat Contact", kind="contact")
    org = _make(service, "organization.create", name="Example Co")
    refused = _refused(
        service, command("link.add", args={"from": org, "rel": "works_at", "to": contact})
    )
    assert refused.code is RejectCode.LINK_NOT_ALLOWED
    refused = _refused(
        service, command("link.add", args={"from": contact, "rel": "attended", "to": org})
    )
    assert refused.code is RejectCode.LINK_NOT_ALLOWED


def test_relation_mirrored_by_a_field_is_changed_through_the_field(service: Service) -> None:
    org = _make(service, "organization.create", name="Example Co")
    contact = _make(service, "person.create", name="Sol Contact", kind="contact")
    refused = _refused(
        service, command("link.add", args={"from": org, "rel": "owned_by", "to": contact})
    )
    assert refused.code is RejectCode.FIELD_OWNED


def test_duplicate_link_and_missing_link_are_refused(service: Service) -> None:
    contact = _make(service, "person.create", name="Quinn Contact", kind="contact")
    org = _make(service, "organization.create", name="Example Co")
    ends = {"from": contact, "rel": "works_at", "to": org}
    assert _refused(service, command("link.remove", args=ends)).code is RejectCode.NOT_FOUND
    service.apply(command("link.add", args=ends))
    assert _refused(service, command("link.add", args=ends)).code is RejectCode.NO_CHANGE


def test_link_grade_is_the_higher_end_member_person_makes_it_human(service: Service) -> None:
    org = _make(service, "organization.create", name="Example Co")
    ends = {"from": MEMBER, "rel": "works_at", "to": org}
    refused = _refused(service, command("link.add", via=Via.MCP, args=ends))
    assert refused.code is RejectCode.HUMAN_ONLY
    refused = _refused(service, command("link.add", actor=MEMBER, args=ends))
    assert refused.code is RejectCode.FORBIDDEN
    assert service.apply(command("link.add", actor=ADMIN, args=ends)).target == MEMBER


def test_link_to_a_retracted_or_switched_off_end_is_refused(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=("organization",))
    contact = _make(service, "person.create", name="Ray Contact", kind="contact")
    org = _make(service, "organization.create", name="Example Co")
    service.apply(command("organization.retract", target=org, reason="Closed"))
    refused = _refused(
        service, command("link.add", args={"from": contact, "rel": "works_at", "to": org})
    )
    assert refused.code is RejectCode.RETRACTED
    refused = _refused(
        service, command("link.add", args={"from": contact, "rel": "works_at", "to": "S-1"})
    )
    assert refused.code is RejectCode.INVALID


# -- external references ---------------------------------------------------------------------------


def test_external_ref_is_added_listed_and_removed(service: Service) -> None:
    org = _make(service, "organization.create", name="Example Co")
    system = _make(service, "system.create", name="Sample CRM")
    added = service.apply(
        command(
            "external_ref.add",
            via=Via.MCP,
            object=org,
            system=system,
            ext_id="ACME-42",
            url="https://crm.example.com/a/42",
            label="CRM record",
        )
    )
    kind, target, _, before, after = _event(service, added.seq)
    assert (kind, target, before) == ("external_ref.added", org, None)
    assert after == {
        "ref": 1,
        "system_id": system,
        "ext_id": "ACME-42",
        "url": "https://crm.example.com/a/42",
        "label": "CRM record",
    }
    got = service.read(MEMBER, Via.MCP, "organization.get", {"id": org})
    assert as_object(got)["external_refs"][0]["ext_id"] == "ACME-42"
    removed = service.apply(command("external_ref.remove", object=org, ref=1))
    assert _event(service, removed.seq)[0] == "external_ref.removed"
    assert (
        as_object(service.read(MEMBER, Via.MCP, "organization.get", {"id": org}))["external_refs"]
        == []
    )


def test_external_ref_without_a_registered_system_is_allowed(service: Service) -> None:
    org = _make(service, "organization.create", name="Example Co")
    applied = service.apply(
        command("external_ref.add", object=org, url="https://brain.example.com/o/1")
    )
    assert applied.target == org


def test_external_ref_needs_an_id_or_url_and_a_safe_url(service: Service) -> None:
    org = _make(service, "organization.create", name="Example Co")
    refused = _refused(service, command("external_ref.add", object=org, label="Only a label"))
    assert [(e.field, e.code) for e in refused.errors] == [("ext_id", "required")]
    refused = _refused(service, command("external_ref.add", object=org, url="javascript:x"))
    assert [(e.field, e.code) for e in refused.errors] == [("url", "not_url")]


def test_external_ref_refuses_secrets(service: Service) -> None:
    org = _make(service, "organization.create", name="Example Co")
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    refused = _refused(
        service,
        command("external_ref.add", object=org, url=f"https://api.example.com/?token={token}"),
    )
    assert refused.errors[0].params == {"kind": "secret_token"}


def test_external_ref_grade_is_the_higher_end(service: Service) -> None:
    system = _make(service, "system.create", name="Sample CRM")
    refused = _refused(
        service,
        command("external_ref.add", via=Via.MCP, object=MEMBER, system=system, ext_id="U-1"),
    )
    assert refused.code is RejectCode.HUMAN_ONLY


def test_duplicate_external_ref_and_wrong_object_are_refused(service: Service) -> None:
    org = _make(service, "organization.create", name="Example Co")
    other = _make(service, "organization.create", name="Sample LLC")
    service.apply(command("external_ref.add", object=org, ext_id="X-1"))
    assert _refused(service, command("external_ref.add", object=org, ext_id="X-1")).code is (
        RejectCode.NO_CHANGE
    )
    assert _refused(service, command("external_ref.remove", object=other, ref=1)).code is (
        RejectCode.NOT_FOUND
    )


def test_system_end_must_be_a_system(service: Service) -> None:
    org = _make(service, "organization.create", name="Example Co")
    refused = _refused(service, command("external_ref.add", object=org, system=org, ext_id="X-2"))
    assert [(e.field, e.code) for e in refused.errors] == [("system", "not_ref")]
