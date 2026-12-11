"""`page.import` — an import bundle applied as one undoable commit (#82 · ADR-019 · REQ-109).

Every page here is synthetic (REQ-001); no real wiki is read. The commands are built the way
`atrium import apply --yes` builds them (tests/import_samples.py).
"""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from import_samples import PAGES, PARENTS, ROOT, import_command, import_ops, skipping
from service_samples import ADMIN, ALL_TYPES, MEMBER, command, counts, make_service

from atrium.core.contracts.records import JsonValue, Via
from atrium.core.domain.import_bundle import IMPORT_CLIENT, import_ref_id
from atrium.core.domain.import_plan import CREATE, UPDATE
from atrium.core.service import RejectCode, Rejected, Service
from atrium.core.store import changelog

pytestmark = pytest.mark.integration
SECRET = "s" + "k-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    found = make_service(tmp_path, enabled=(*ALL_TYPES, "page"))
    yield found
    found.conn.close()


def _page(service: Service, page_id: str) -> dict[str, object]:
    row = service.conn.execute(
        "SELECT title, body, parent, retracted, ver FROM pages WHERE id = ?", (page_id,)
    ).fetchone()
    assert row is not None, page_id
    return dict(zip(("title", "body", "parent", "retracted", "ver"), row, strict=True))


def _live(service: Service, sql: str, *params: object) -> set[tuple[str, ...]]:
    return {tuple(str(v) for v in row) for row in service.conn.execute(sql, params)}


def _mentions(service: Service) -> set[tuple[str, ...]]:
    return _live(
        service,
        "SELECT from_id, to_id FROM links WHERE rel = 'mentions' AND removed_seq IS NULL",
    )


def _refs(service: Service) -> set[tuple[str, ...]]:
    return _live(service, "SELECT object_id, ext_id FROM external_refs WHERE removed_seq IS NULL")


def test_one_commit_writes_every_page_with_the_ids_it_planned(service: Service) -> None:
    ops = import_ops(service)
    planned = {w.key: w.id for w in ops.writes}
    assert planned == {"Home": "W-1", "Notes": "W-2", "Clients": "W-3", "Clients/Example Co": "W-4"}
    before = changelog.commit_count(service.conn)
    applied = service.apply(import_command(service))
    assert changelog.commit_count(service.conn) == before + 1
    commit = changelog.get_commit(service.conn, applied.seq)
    assert commit is not None and commit.action == "page.import"
    assert commit.client == IMPORT_CLIENT and commit.via is Via.CLI
    kinds = [event.type for event in commit.events]
    assert kinds == ["page.created", "external_ref.added"] * 4
    assert _page(service, "W-1")["body"] == (
        "Start here. See [Clients](/pages/W-3) and [notes](/pages/W-2).\n"
    )
    assert _page(service, "W-4")["parent"] == "W-3" and _page(service, "W-3")["parent"] == "W-1"
    # W-4 names W-1, written before it; W-1 names W-3 and W-2 — W-3 written after it.
    assert _mentions(service) == {("W-1", "W-2"), ("W-1", "W-3"), ("W-3", "W-4"), ("W-4", "W-1")}
    refs = {(planned[key], import_ref_id(ROOT, f"{key}.md")) for key in PAGES}
    assert _refs(service) == refs


def test_the_same_command_again_is_a_replay(service: Service) -> None:
    sent = import_command(service)
    first = service.apply(sent)
    before = counts(service)
    again = service.apply(sent)
    assert again.replayed and again.seq == first.seq
    assert counts(service) == before


def test_importing_again_updates_only_and_keeps_atrium_edits(service: Service) -> None:
    service.apply(import_command(service))
    edited = service.apply(command("page.revise", target="W-2", body="Edited in Atrium.\n"))
    changed = {**PAGES, "Home": "Start here, again.\n", "Notes": "Loose notes, newer.\n"}
    ops = import_ops(service, changed)
    assert [(w.key, w.id, w.action) for w in ops.writes] == [("Home", "W-1", UPDATE)]
    assert ops.changed_in_atrium == ("Notes",)
    assert set(ops.unchanged) == {"Clients", "Clients/Example Co"}
    pages = service.conn.execute("SELECT count(*) FROM pages").fetchone()[0]
    applied = service.apply(import_command(service, changed))
    assert service.conn.execute("SELECT count(*) FROM pages").fetchone()[0] == pages
    assert _page(service, "W-1")["body"] == "Start here, again.\n"
    assert _page(service, "W-2")["body"] == "Edited in Atrium.\n"
    commit = changelog.get_commit(service.conn, applied.seq)
    assert commit is not None and [e.type for e in commit.events] == ["page.revised"]
    assert ("W-1", "W-3") not in _mentions(service)  # the new body no longer names it
    assert edited.seq < applied.seq
    with pytest.raises(Rejected) as nothing:
        service.apply(import_command(service, changed))
    assert nothing.value.code is RejectCode.NO_CHANGE


def test_one_undo_takes_the_whole_import_back(service: Service) -> None:
    applied = service.apply(import_command(service))
    assert service.undo_blockers(ADMIN, [applied.seq])[applied.seq] is None
    service.apply(command("commit.undo", actor=ADMIN, args={"seq": applied.seq}))
    assert all(_page(service, f"W-{n}")["retracted"] for n in range(1, 5))
    assert _refs(service) == set()
    assert import_ops(service).count(CREATE) == 4  # a later import starts afresh


def test_undoing_an_update_import_writes_the_old_bodies_back(service: Service) -> None:
    service.apply(import_command(service))
    changed = {**PAGES, "Notes": "Loose notes, newer.\n"}
    applied = service.apply(import_command(service, changed))
    service.apply(command("commit.undo", actor=ADMIN, args={"seq": applied.seq}))
    assert _page(service, "W-2")["body"] == "Loose notes.\n"


def test_undo_is_refused_once_an_imported_page_changed_after(service: Service) -> None:
    applied = service.apply(import_command(service))
    service.apply(command("page.revise", target="W-4", body="Edited after the import.\n"))
    refused = service.undo_blockers(ADMIN, [applied.seq])[applied.seq]
    assert refused is not None and refused.code is RejectCode.CHANGED_AFTER
    with pytest.raises(Rejected) as undo:
        service.apply(command("commit.undo", actor=ADMIN, args={"seq": applied.seq}))
    assert undo.value.code is RejectCode.CHANGED_AFTER
    assert undo.value.params == {"target": "W-4"}


def test_a_sensitive_value_anywhere_refuses_the_whole_import(service: Service) -> None:
    pages = {**PAGES, "Notes": f"Old key {SECRET}\n"}
    before = counts(service)
    with pytest.raises(Rejected) as refused:
        service.apply(import_command(service, pages))
    assert refused.value.code is RejectCode.INVALID
    assert {(e.field, e.code) for e in refused.value.errors} == {("pages", "sensitive")}
    assert SECRET not in str(refused.value)
    assert counts(service) == before


def test_a_plan_that_no_longer_matches_is_a_conflict(service: Service) -> None:
    stale = import_command(service)
    service.apply(command("page.create", title="Written in between", body="—"))
    with pytest.raises(Rejected) as refused:
        service.apply(stale)
    assert refused.value.code is RejectCode.CONFLICT


def test_only_an_admin_imports(service: Service) -> None:
    with pytest.raises(Rejected) as refused:
        service.apply(import_command(service, actor=MEMBER))
    assert refused.value.code is RejectCode.FORBIDDEN


def test_skipped_pages_are_left_out_and_their_links_become_text(service: Service) -> None:
    applied = service.apply(import_command(service, recommendation=skipping("Notes")))
    commit = changelog.get_commit(service.conn, applied.seq)
    assert commit is not None and len(commit.events) == 6
    home = _page(service, "W-1")["body"]
    assert home == "Start here. See [Clients](/pages/W-2) and notes.\n"


def test_a_body_over_the_page_limit_becomes_a_page_with_child_parts(service: Service) -> None:
    section = "word " * 4_000 + "\n"
    long = "Intro line.\n\n" + "".join(f"## Part {n}\n\n{section}\n" for n in range(1, 4))
    pages = {"Big": long, "Small": "See [Big](atrium-import:Big).\n"}
    ops = import_ops(service, pages, {})
    assert ops.split == (("Big", 2),)
    service.apply(import_command(service, pages, {}))
    big = _page(service, "W-1")
    assert str(big["body"]).startswith("Intro line.\n\n- [Part 1](/pages/W-3)\n")
    assert _page(service, "W-3")["parent"] == "W-1" and _page(service, "W-3")["title"] == "Part 1"
    assert str(_page(service, "W-4")["body"]).startswith("## Part 3")
    assert _page(service, "W-2")["body"] == "See [Big](/pages/W-1).\n"
    refs = {ext for _, ext in _refs(service)}
    assert import_ref_id(ROOT, "Big.md#part-2") in refs
    again = import_ops(service, pages, {})
    assert again.writes == ()  # found again, nothing to change
    assert again.not_in_bundle == () and again.plan.not_in_bundle == []  # parts are the bundle's
    assert again.plan.count(UPDATE) == 0  # the preview judges the page with its parts
    assert set(again.plan.actions["unchanged"]) == {"Big", "Small"}
    shorter = {**pages, "Big": "Short now.\n"}
    assert import_ops(service, shorter, {}).not_in_bundle == ("W-3", "W-4")  # parts not made now


def test_parents_are_written_before_children_whatever_the_manifest_order(
    service: Service,
) -> None:
    pages = {"Clients/Example Co": "Leaf.\n", "Clients": "Index.\n", "Home": "Root.\n"}
    service.apply(import_command(service, pages, PARENTS))
    assert _page(service, "W-1")["title"] == "Home"
    assert _page(service, "W-3")["parent"] == "W-2"


def test_a_reference_already_on_another_object_refuses_the_import(service: Service) -> None:
    org = service.apply(command("organization.create", name="Example Co")).target
    taken = import_ref_id(ROOT, "Notes.md")
    service.apply(command("external_ref.add", object=org, ext_id=taken))
    with pytest.raises(Rejected) as refused:
        service.apply(import_command(service))
    assert refused.value.code is RejectCode.CONFLICT


def test_an_import_must_carry_the_importers_client(service: Service) -> None:
    sent = import_command(service)
    with pytest.raises(Rejected) as refused:
        service.apply(replace(sent, client="Claude"))
    assert refused.value.code is RejectCode.INVALID
    assert [(e.field, e.code) for e in refused.value.errors] == [("client", "not_applicable")]


# -- review of #86: one synthetic reproduction per finding ----------------------------------------


def test_the_parts_of_a_split_page_edited_in_atrium_are_held_back(service: Service) -> None:
    service.apply(import_command(service, {"P": "word " * 8_000}, {}))
    service.apply(command("page.revise", target="W-1", body="Edited by a person.\n"))
    longer = {"P": "## One\n\n" + "word " * 6_000 + "\n## Two\n\n" + "word " * 6_000}
    ops = import_ops(service, longer, {})
    assert ops.writes == () and ops.changed_in_atrium == ("P",)
    assert ops.held == ("P#part-1", "P#part-2")
    with pytest.raises(Rejected) as nothing:
        service.apply(import_command(service, longer, {}))
    assert nothing.value.code is RejectCode.NO_CHANGE
    assert service.conn.execute("SELECT count(*) FROM pages").fetchone()[0] == 1
    assert _page(service, "W-1")["body"] == "Edited by a person.\n"


def test_an_import_that_swapped_two_parents_undoes(service: Service) -> None:
    service.apply(import_command(service, {"A": "a\n", "B": "b\n"}, {"B": "A"}))
    swapped = service.apply(import_command(service, {"A": "a\n", "B": "b\n"}, {"A": "B"}))
    assert _page(service, "W-1")["parent"] == "W-2" and _page(service, "W-2")["parent"] is None
    assert service.undo_blockers(ADMIN, [swapped.seq])[swapped.seq] is None
    service.apply(command("commit.undo", actor=ADMIN, args={"seq": swapped.seq}))
    assert _page(service, "W-1")["parent"] is None and _page(service, "W-2")["parent"] == "W-1"


def test_a_page_undone_back_to_an_earlier_import_is_imported_again(service: Service) -> None:
    service.apply(import_command(service, {"A": "v1\n"}, {}))
    second = service.apply(import_command(service, {"A": "v2\n"}, {}))
    service.apply(command("commit.undo", actor=ADMIN, args={"seq": second.seq}))
    assert _page(service, "W-1")["body"] == "v1\n"
    ops = import_ops(service, {"A": "v3\n"}, {})
    assert [(w.key, w.action) for w in ops.writes] == [("A", UPDATE)]
    assert ops.plan.count("changed_in_atrium") == 0
    service.apply(import_command(service, {"A": "v3\n"}, {}))
    assert _page(service, "W-1")["body"] == "v3\n"


def test_a_secret_in_a_recommended_summary_is_refused_in_the_dry_run(service: Service) -> None:
    rec: dict[str, JsonValue] = {
        "format": "atrium.structure-recommendation/1",
        "pages": {"map": [{"key": "Notes", "summary": f"key {SECRET}"}]},
    }
    ops = import_ops(service, recommendation=rec)
    assert ops.plan.sensitive == [("Notes", ("secret_token",))]
    assert "sensitive" in ops.refusals()
    with pytest.raises(Rejected) as refused:
        service.apply(import_command(service, recommendation=rec))
    assert {(e.field, e.code) for e in refused.value.errors} == {("pages", "sensitive")}
