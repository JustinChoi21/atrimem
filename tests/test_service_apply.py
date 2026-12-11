"""The write function `atrium/core/service.apply` — one transaction per command (ADR-003 ·
REQ-005~008)."""

import json
import sqlite3
from pathlib import Path

import pytest
from service_samples import ADMIN, MEMBER, command, counts, items, make_service

from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.service import RejectCode, Rejected, Service
from atrium.core.store import search_index

pytestmark = pytest.mark.integration


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path)


def _refused(service: Service, cmd: Command) -> Rejected:
    before = counts(service)
    with pytest.raises(Rejected) as caught:
        service.apply(cmd)
    assert counts(service) == before, "a refused command must leave nothing behind"
    assert not service.conn.in_transaction
    return caught.value


def _contact(service: Service, name: str = "Casey Contact", **extra: JsonValue) -> str:
    fields: dict[str, JsonValue] = {"name": name, "kind": "contact", **extra}
    return service.apply(command("person.create", args=fields)).target


def _event_rows(service: Service, seq: int) -> list[tuple[str, str, int, str | None, str | None]]:
    return service.conn.execute(
        "SELECT type, target, ver, before, after FROM commit_events WHERE seq = ? ORDER BY n",
        (seq,),
    ).fetchall()


# -- create · update · commits ---------------------------------------------------------------------


def test_create_writes_row_commit_event_and_index_in_one_go(service: Service) -> None:
    applied = service.apply(
        command(
            "person.create",
            via=Via.MCP,
            client="Sample Client",
            name="Casey Contact",
            kind="contact",
            memo="Prefers  email.",
        )
    )
    assert (applied.target, applied.ver, applied.replayed) == ("P-3", 1, False)
    row = service.conn.execute(
        "SELECT ts, cmd, action, actor, via, client, summary FROM commits WHERE seq = ?",
        (applied.seq,),
    ).fetchone()
    assert row[2:6] == ("person.create", MEMBER, "mcp", "Sample Client")
    assert json.loads(row[6])["key"] == "activity.person.created"
    [(kind, target, ver, before, after)] = _event_rows(service, applied.seq)
    assert (kind, target, ver, before) == ("person.created", "P-3", 1, None)
    assert json.loads(after or "{}") == {
        "name": "Casey Contact",
        "kind": "contact",
        "memo": "Prefers  email.",
    }
    stored = service.conn.execute(
        "SELECT created_by, created_via, ver FROM persons WHERE id = 'P-3'"
    ).fetchone()
    assert stored == (MEMBER, "mcp", 1)
    assert service.conn.execute("SELECT title FROM search WHERE id = 'P-3'").fetchone() == (
        "Casey Contact",
    )


def test_update_records_only_changed_fields_with_before_and_after(service: Service) -> None:
    target = _contact(service, title="Analyst")
    applied = service.apply(
        command("person.update", target=target, base_ver=1, title="Lead", name="Casey Contact")
    )
    assert applied.ver == 2
    [(kind, _, ver, before, after)] = _event_rows(service, applied.seq)
    assert (kind, ver) == ("person.updated", 2)
    assert json.loads(before or "") == {"title": "Analyst"}
    assert json.loads(after or "") == {"title": "Lead"}


def test_update_that_changes_nothing_is_refused(service: Service) -> None:
    target = _contact(service, title="Analyst")
    refused = _refused(service, command("person.update", target=target, title="Analyst"))
    assert refused.code is RejectCode.NO_CHANGE


def test_stale_base_ver_is_a_conflict(service: Service) -> None:
    target = _contact(service)
    service.apply(command("person.update", target=target, title="Lead"))
    refused = _refused(service, command("person.update", target=target, base_ver=1, title="VP"))
    assert refused.code is RejectCode.CONFLICT
    assert refused.params == {"base_ver": 1, "ver": 2}


def test_commit_seq_has_no_gaps_after_refusals(service: Service) -> None:
    _refused(service, command("person.create", name="", kind="contact"))
    applied = service.apply(command("person.create", name="Dee Contact", kind="contact"))
    seqs = [r[0] for r in service.conn.execute("SELECT seq FROM commits ORDER BY seq")]
    assert seqs == list(range(1, applied.seq + 1))


def test_failure_after_writing_rows_rolls_everything_back(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_index(*_: object) -> None:
        raise sqlite3.OperationalError("index write failed")

    monkeypatch.setattr(search_index, "put", broken_index)
    before = counts(service)
    with pytest.raises(sqlite3.OperationalError):
        service.apply(command("person.create", name="Eve Contact", kind="contact"))
    assert counts(service) == before
    assert not service.conn.in_transaction


# -- idempotency -----------------------------------------------------------------------------------


def test_same_cmd_returns_the_first_result_without_a_second_commit(service: Service) -> None:
    first = service.apply(command("person.create", cmd="k-1", name="Fay Contact", kind="contact"))
    again = service.apply(command("person.create", cmd="k-1", name="Fay Contact", kind="contact"))
    assert (again.seq, again.target, again.ver, again.replayed) == (
        first.seq,
        first.target,
        first.ver,
        True,
    )
    assert (
        service.conn.execute("SELECT count(*) FROM persons WHERE name = 'Fay Contact'").fetchone()[
            0
        ]
        == 1
    )


def test_cmd_reused_for_another_action_is_refused(service: Service) -> None:
    created = service.apply(command("person.create", cmd="k-2", name="Gus Contact", kind="contact"))
    refused = _refused(
        service, command("person.update", cmd="k-2", target=created.target, title="Lead")
    )
    assert refused.code is RejectCode.CMD_REUSED


# -- catalog: unknown actions and switched-off types -----------------------------------------------


def test_unknown_action_and_switched_off_type_are_told_apart(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=())
    assert _refused(service, command("nothing.here")).code is RejectCode.UNKNOWN_ACTION
    refused = _refused(service, command("organization.create", name="Example Co"))
    assert refused.code is RejectCode.TYPE_OFF


def test_read_action_sent_to_apply_is_refused(service: Service) -> None:
    assert _refused(service, command("person.list")).code is RejectCode.NOT_A_WRITE


# -- grades and permission -------------------------------------------------------------------------


def test_human_grade_is_refused_on_the_mcp_path(service: Service) -> None:
    target = _contact(service)
    refused = _refused(
        service, command("person.retract", via=Via.MCP, target=target, reason="Duplicate")
    )
    assert refused.code is RejectCode.HUMAN_ONLY


def test_member_person_escalates_create_and_update_to_human_admin(service: Service) -> None:
    member: dict[str, JsonValue] = {
        "name": "Hal Member",
        "kind": "member",
        "email": "hal@example.com",
        "role": "member",
        "active": True,
    }
    assert (
        _refused(
            service,
            command("person.create", via=Via.MCP, args=member),
        ).code
        is RejectCode.HUMAN_ONLY
    )
    assert (
        _refused(
            service,
            command("person.create", actor=MEMBER, args=member),
        ).code
        is RejectCode.FORBIDDEN
    )
    created = service.apply(command("person.create", actor=ADMIN, args=member))
    refused = _refused(
        service, command("person.update", via=Via.MCP, target=created.target, title="Ops")
    )
    assert refused.code is RejectCode.HUMAN_ONLY


def test_contact_can_be_written_over_mcp(service: Service) -> None:
    applied = service.apply(
        command("person.create", via=Via.MCP, name="Ivy Contact", kind="contact")
    )
    assert applied.target == "P-3"


@pytest.mark.parametrize("actor", ["P-99", "S-1", "not-an-id", "P-3"])
def test_unknown_inactive_or_non_member_actors_are_refused(service: Service, actor: str) -> None:
    _contact(service)  # P-3 is a contact, not a member
    refused = _refused(service, command("person.create", actor=actor, name="Jo", kind="contact"))
    assert refused.code is RejectCode.UNKNOWN_ACTOR


def test_deactivated_member_loses_write_access_on_the_next_command(service: Service) -> None:
    service.apply(command("person.update", actor=ADMIN, target=MEMBER, active=False))
    refused = _refused(service, command("person.create", actor=MEMBER, name="Kim", kind="contact"))
    assert refused.code is RejectCode.UNKNOWN_ACTOR


def test_restore_needs_an_admin(service: Service) -> None:
    target = _contact(service)
    service.apply(command("person.retract", target=target, reason="Duplicate"))
    assert _refused(service, command("person.restore", target=target)).code is RejectCode.FORBIDDEN
    assert service.apply(command("person.restore", actor=ADMIN, target=target)).ver == 3


# -- validation and type rules ---------------------------------------------------------------------


def test_registry_validation_errors_come_back_as_field_codes(service: Service) -> None:
    refused = _refused(service, command("person.create", actor=ADMIN, kind="member", email="nope"))
    assert refused.code is RejectCode.INVALID
    assert {(e.field, e.code) for e in refused.errors} >= {
        ("name", "required"),
        ("email", "not_email"),
    }


def test_member_email_must_be_unique_among_members(service: Service) -> None:
    refused = _refused(
        service,
        command(
            "person.create",
            actor=ADMIN,
            name="Al Again",
            kind="member",
            email="ALEX@example.com",
            role="member",
            active=True,
        ),
    )
    assert [(e.field, e.code) for e in refused.errors] == [("email", "duplicate")]


def test_contact_may_share_an_email_with_a_member(service: Service) -> None:
    assert _contact(service, email="alex@example.com") == "P-3"


def test_kind_cannot_change_through_update(service: Service) -> None:
    target = _contact(service)
    refused = _refused(
        service,
        command(
            "person.update", actor=ADMIN, target=target, kind="member", role="member", active=True
        ),
    )
    assert ("kind", "locked") in {(e.field, e.code) for e in refused.errors}


def test_reference_field_must_name_an_existing_object(service: Service) -> None:
    refused = _refused(service, command("organization.create", name="Example Co", owner="P-77"))
    assert [(e.field, e.code) for e in refused.errors] == [("owner", "not_found")]


# -- boundary check (REQ-008) ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "memo",
    [
        "card 4111 1111 1111 1111 on file",
        "SSN 123-45-6789",
        "routing number 021000021",
        "password: Hunter2-Sample!",
        "-----BEGIN OPENSSH PRIVATE KEY-----",
        "주민등록번호: 211231-4000000",
        "passport no. M00000000",
    ],
)
def test_sensitive_text_is_refused_and_not_echoed(service: Service, memo: str) -> None:
    refused = _refused(
        service, command("person.create", name="Lee Contact", kind="contact", memo=memo)
    )
    assert refused.code is RejectCode.INVALID
    assert [e.code for e in refused.errors] == ["sensitive"]
    assert memo not in str(refused) and memo not in json.dumps(dict(refused.params))


def test_boundary_applies_to_updates_and_retract_reasons(service: Service) -> None:
    target = _contact(service)
    refused = _refused(service, command("person.update", target=target, memo="SSN 123-45-6789"))
    assert refused.errors[0].params == {"kind": "ssn"}
    refused = _refused(
        service, command("person.retract", target=target, reason="card 4111111111111111")
    )
    assert refused.errors[0].field == "reason"


# -- retract · restore -----------------------------------------------------------------------------


def test_retract_hides_from_search_and_restore_brings_it_back(service: Service) -> None:
    target = _contact(service, name="Mina Searchable")
    retracted = service.apply(command("person.retract", target=target, reason="Duplicate"))
    assert retracted.ver == 2
    assert service.search(MEMBER, Via.WEB, "Searchable") == {"items": [], "next_cursor": None}
    assert _refused(service, command("person.update", target=target, title="X")).code is (
        RejectCode.RETRACTED
    )
    service.apply(command("person.restore", actor=ADMIN, target=target))
    hits = service.search(MEMBER, Via.WEB, "Searchable")
    assert [h["id"] for h in items(hits)] == [target]


def test_retract_needs_a_reason(service: Service) -> None:
    target = _contact(service)
    refused = _refused(service, command("person.retract", target=target, reason="  "))
    assert [(e.field, e.code) for e in refused.errors] == [("reason", "required")]


def test_purge_is_declared_but_not_available_yet(service: Service) -> None:
    target = _contact(service)
    refused = _refused(service, command("person.purge", actor=ADMIN, target=target))
    assert refused.code is RejectCode.NOT_AVAILABLE


# -- reference fields mirror links (REQ-017) -------------------------------------------------------


def _live_links(service: Service, from_id: str) -> list[tuple[str, str]]:
    return service.conn.execute(
        "SELECT rel, to_id FROM links WHERE from_id = ? AND removed_seq IS NULL", (from_id,)
    ).fetchall()


def test_reference_field_and_links_stay_equal_in_the_same_commit(service: Service) -> None:
    org = service.apply(command("organization.create", name="Example Co", owner=MEMBER)).target
    assert _live_links(service, org) == [("owned_by", MEMBER)]
    service.apply(command("organization.update", target=org, owner=ADMIN))
    assert _live_links(service, org) == [("owned_by", ADMIN)]
    service.apply(command("organization.update", target=org, owner=None))
    assert _live_links(service, org) == []
