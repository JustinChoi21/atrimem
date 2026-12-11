"""Undo (`commit.undo` — ADR-003 ④ · ARCHITECTURE §5.3 · REQ-071) and the Activity read's filters
(REQ-070) over the synthetic workspace. Every name here is synthetic (REQ-001).
"""

from pathlib import Path
from typing import Any

import pytest
from service_samples import (
    ADMIN,
    MEMBER,
    as_object,
    command,
    counts,
    items,
    make_service,
)

from atrium.core.contracts.records import Via
from atrium.core.service import RejectCode, Rejected, Service

pytestmark = pytest.mark.integration


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path)


def _org(service: Service, name: str = "Example Works", **kw: Any) -> str:
    return service.apply(command("organization.create", name=name, **kw)).target


def _get(service: Service, object_id: str) -> dict[str, Any]:
    return as_object(service.read(ADMIN, Via.WEB, "organization.get", {"id": object_id}))


def _undo(service: Service, seq: int, actor: str = MEMBER, via: Via = Via.WEB) -> Any:
    return service.apply(command("commit.undo", actor=actor, via=via, seq=seq))


def _refused(service: Service, seq: int, actor: str = MEMBER, via: Via = Via.WEB) -> Rejected:
    before = counts(service)
    with pytest.raises(Rejected) as caught:
        _undo(service, seq, actor, via)
    assert counts(service) == before  # a refusal leaves nothing behind
    return caught.value


def test_undo_writes_the_old_values_back_as_a_new_commit(service: Service) -> None:
    org = _org(service, memo="First memo")
    changed = service.apply(
        command("organization.update", target=org, name="Renamed Works", memo="Second")
    )
    undone = _undo(service, changed.seq)
    found = _get(service, org)
    assert found["fields"]["name"] == "Example Works" and found["fields"]["memo"] == "First memo"
    assert found["ver"] == 3  # the undo is a change of its own
    row = service.conn.execute(
        "SELECT action, undo_of FROM commits WHERE seq = ?", (undone.seq,)
    ).fetchone()
    assert row == ("commit.undo", changed.seq)
    event = service.conn.execute(
        "SELECT type, before, after FROM commit_events WHERE seq = ?", (undone.seq,)
    ).fetchone()
    assert event[0] == "organization.updated"
    assert '"Renamed Works"' in event[1] and '"Example Works"' in event[2]
    hits = service.search(MEMBER, Via.WEB, "Example Works")
    assert [h["id"] for h in items(hits)] == [org]  # the search index follows


def test_undoing_a_creation_retracts_it_with_the_reason_undone(service: Service) -> None:
    created = service.apply(command("organization.create", name="Mistake Co"))
    _undo(service, created.seq)
    found = _get(service, created.target)
    assert found["retracted"] is True and found["retracted_reason"] == "Undone"
    assert items(service.search(MEMBER, Via.WEB, "Mistake")) == []


def test_undo_is_refused_when_the_object_changed_after(service: Service) -> None:
    org = _org(service)
    first = service.apply(command("organization.update", target=org, name="Second Name"))
    service.apply(command("organization.update", target=org, name="Third Name"))
    refused = _refused(service, first.seq)
    assert refused.code is RejectCode.CHANGED_AFTER and refused.params == {"target": org}


def test_a_commit_is_undone_once_and_an_undo_is_not_undone(service: Service) -> None:
    created = service.apply(command("organization.create", name="Once Co"))
    undone = _undo(service, created.seq)
    again = _refused(service, created.seq)
    assert again.code is RejectCode.ALREADY_UNDONE and again.params == {"seq": undone.seq}
    assert _refused(service, undone.seq).code is RejectCode.NOT_UNDOABLE


def test_human_grade_commits_have_no_undo(service: Service) -> None:
    org = _org(service)
    retracted = service.apply(
        command("organization.retract", actor=ADMIN, target=org, reason="Duplicate")
    )
    assert _refused(service, retracted.seq, ADMIN).code is RejectCode.NOT_UNDOABLE
    bootstrap = 1  # the first member made itself through `atrium init` — a human-grade create
    assert _refused(service, bootstrap, ADMIN).code is RejectCode.NOT_UNDOABLE


def test_members_undo_their_own_commits_and_admins_anyones(service: Service) -> None:
    mine = service.apply(command("organization.create", actor=ADMIN, name="Admin Co"))
    refused = _refused(service, mine.seq, MEMBER)
    assert refused.code is RejectCode.FORBIDDEN
    theirs = service.apply(command("organization.create", actor=MEMBER, name="Member Co"))
    assert _undo(service, theirs.seq, ADMIN).seq > theirs.seq


def test_a_members_ai_commit_is_theirs_to_undo_in_the_console_only(service: Service) -> None:
    by_ai = service.apply(
        command("organization.create", via=Via.MCP, client="Claude", name="AI Co")
    )
    assert _refused(service, by_ai.seq, MEMBER, Via.MCP).code is RejectCode.HUMAN_ONLY
    _undo(service, by_ai.seq, MEMBER, Via.WEB)
    assert _get(service, by_ai.target)["retracted"] is True


def test_undo_reverses_links_and_refuses_when_the_link_moved_on(service: Service) -> None:
    contact = service.apply(command("person.create", name="Uma Contact", kind="contact")).target
    org = _org(service)
    ends = {"from": contact, "rel": "works_at", "to": org}
    added = service.apply(command("link.add", args=ends))
    _undo(service, added.seq)
    live = service.conn.execute(
        "SELECT count(*) FROM links WHERE removed_seq IS NULL AND rel = 'works_at'"
    ).fetchone()[0]
    assert live == 0
    again = service.apply(command("link.add", args=ends))
    service.apply(command("link.remove", args=ends))
    assert _refused(service, again.seq).code is RejectCode.CHANGED_AFTER


def test_undo_reverses_a_reference_field_and_its_mirrored_link(service: Service) -> None:
    org = _org(service, owner=ADMIN)
    moved = service.apply(command("organization.update", target=org, owner=MEMBER))
    _undo(service, moved.seq)
    assert _get(service, org)["fields"]["owner"] == ADMIN
    owners = service.conn.execute(
        "SELECT to_id FROM links WHERE from_id = ? AND rel = 'owned_by' AND removed_seq IS NULL",
        (org,),
    ).fetchall()
    assert owners == [(ADMIN,)]


def test_undo_removes_and_brings_back_external_refs(service: Service) -> None:
    org = _org(service)
    added = service.apply(command("external_ref.add", object=org, ext_id="EX-1", label="Sheet"))
    _undo(service, added.seq)
    assert _get(service, org)["external_refs"] == []
    again = service.apply(command("external_ref.add", object=org, ext_id="EX-2"))
    ref = _get(service, org)["external_refs"][0]["ref"]
    removed = service.apply(command("external_ref.remove", object=org, ref=ref))
    _undo(service, removed.seq)
    assert [r["ext_id"] for r in _get(service, org)["external_refs"]] == ["EX-2"]
    assert _refused(service, again.seq).code is RejectCode.CHANGED_AFTER  # a new ref row now


def test_undo_blockers_answer_what_apply_would_do(service: Service) -> None:
    org = _org(service)
    first = service.apply(command("organization.update", target=org, name="Two"))
    second = service.apply(command("organization.update", target=org, name="Three"))
    admins = service.apply(command("organization.create", actor=ADMIN, name="Admin Co"))
    found = service.undo_blockers(MEMBER, [first.seq, second.seq, admins.seq, 999])
    assert found[second.seq] is None
    codes = {seq: r.code for seq, r in found.items() if r is not None}
    assert codes == {
        first.seq: RejectCode.CHANGED_AFTER,
        admins.seq: RejectCode.FORBIDDEN,
        999: RejectCode.NOT_FOUND,
    }
    assert service.undo_blockers(ADMIN, [admins.seq])[admins.seq] is None


# -- the Activity read (REQ-070) -------------------------------------------------------------------


def _activity(service: Service, **args: Any) -> dict[str, Any]:
    return as_object(service.read(MEMBER, Via.WEB, "activity.list", {"limit": 50, **args}))


def _seqs(page: dict[str, Any]) -> list[int]:
    return [item["seq"] for item in page["items"]]


def test_activity_filters_by_path_actor_kind_type_period_and_text(service: Service) -> None:
    web = service.apply(command("organization.create", name="Web Co"))
    ai = service.apply(command("organization.create", via=Via.MCP, client="Claude", name="AI Co"))
    contact = service.apply(command("person.create", name="Vic Contact", kind="contact"))
    assert _seqs(_activity(service, via="mcp", actor_kind="person")) == [ai.seq]
    assert _seqs(_activity(service, via="mcp", actor_kind="system")) == []
    assert _seqs(_activity(service, type="organization")) == [ai.seq, web.seq]
    assert _seqs(_activity(service, query="Vic")) == [contact.seq]
    assert _seqs(_activity(service, after=ai.seq)) == [contact.seq]
    assert _activity(service, since="2999-01-01T00:00:00Z")["items"] == []
    page = _activity(service, limit=1, actor=MEMBER)
    assert page["total"] == 3 and page["next_cursor"] == "1"
    assert _seqs(_activity(service, limit=1, cursor="1", actor=MEMBER)) == [ai.seq]


def test_activity_refuses_an_unknown_type_or_actor_kind(service: Service) -> None:
    for args in ({"type": "spaceship"}, {"actor_kind": "robot"}, {"after": "x"}):
        with pytest.raises(Rejected) as caught:
            _activity(service, **args)
        assert caught.value.code is RejectCode.INVALID


def test_one_commit_shows_its_events_and_undo_relation(service: Service) -> None:
    created = service.apply(command("organization.create", name="Detail Co"))
    undone = _undo(service, created.seq)
    found = as_object(service.read(MEMBER, Via.WEB, "activity.get", {"seq": created.seq}))
    assert found["undone_by"] == undone.seq and found["cmd"].startswith("test-")
    assert found["events"][0]["after"]["name"] == "Detail Co"
    with pytest.raises(Rejected) as caught:
        service.read(MEMBER, Via.WEB, "activity.get", {"seq": 999})
    assert caught.value.code is RejectCode.NOT_FOUND


def test_user_prefs_are_not_company_data_and_leave_no_commit(service: Service) -> None:
    before = counts(service)
    service.set_user_pref(MEMBER, "review.seen_seq", "7")
    assert service.user_pref(MEMBER, "review.seen_seq") == "7"
    assert service.user_pref(ADMIN, "review.seen_seq") is None
    assert counts(service) == before
