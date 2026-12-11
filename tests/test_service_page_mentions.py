"""Body mentions — the relation `mentions` drawn from a page body (#66 · ADR-013 ③ Amendment).

Every body write (create · update · revise · edit · append) and an Undo that brings a body back keep
the page's live `mentions` rows equal to the `W-<n>` · `T-<n>` its body names outside code, in the
same commit: a name that goes away marks its row removed, a name that comes back revives it. Code,
the page itself and ids that name nothing make no row. `link`/`unlink` refuse the relation. `get`
leaves out mentions made by a retracted page. `page.fill_mentions` (the backfill) brings old pages
in step once and changes nothing the second time. Synthetic data only.
"""

from pathlib import Path

import pytest
from registry_samples import ORGANIZATION_TOML, types_dir_with
from service_samples import (
    ADMIN,
    ALL_TYPES,
    SYSTEM_TOML,
    StepClock,
    as_object,
    command,
    items,
    make_service,
)

from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.registry import TYPES_DIR, Registry, load_registry
from atrium.core.service import RejectCode, Rejected, Service
from atrium.core.store import relations

pytestmark = pytest.mark.integration


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path, enabled=(*ALL_TYPES, "page"))


def page(service: Service, title: str, body: str = "") -> str:
    return service.apply(command("page.create", title=title, body=body)).target


def task(service: Service, title: str) -> str:
    return service.apply(command("task.create", title=title)).target


def mentions(service: Service, page_id: str) -> set[str]:
    return relations.live_targets(service.conn, page_id, "mentions")


def revise(service: Service, page_id: str, body: str) -> int:
    return service.apply(command("page.revise", target=page_id, body=body)).seq


def ver(service: Service, page_id: str) -> int:
    found = as_object(service.read(ADMIN, Via.WEB, "page.get", {"id": page_id}))
    return int(found["ver"])


def refusal(service: Service, action: str, **kwargs: JsonValue) -> Rejected:
    with pytest.raises(Rejected) as caught:
        service.apply(command(action, **kwargs))  # type: ignore[arg-type]
    return caught.value


def commits(service: Service) -> int:
    return int(service.conn.execute("SELECT count(*) FROM commits").fetchone()[0])


# -- the five write paths and Undo ----------------------------------------------------------------


def test_create_draws_mentions_of_pages_and_tasks_from_the_body(service: Service) -> None:
    guide, chore = page(service, "안내"), task(service, "할 일")
    note = page(service, "메모", f"{guide} 참고, {chore}를 먼저 한다.")
    assert mentions(service, note) == {guide, chore}


def test_revise_removes_a_mention_that_goes_away_and_revives_one_that_comes_back(
    service: Service,
) -> None:
    guide, other = page(service, "안내"), page(service, "다른 것")
    note = page(service, "메모", f"See {guide}.")
    revise(service, note, f"See {other} instead.")
    assert mentions(service, note) == {other}
    seq = revise(service, note, f"See {guide} and {other}.")
    assert mentions(service, note) == {guide, other}
    revived = service.conn.execute(
        "SELECT created_seq FROM links WHERE from_id = ? AND to_id = ?", (note, guide)
    ).fetchone()[0]
    assert revived == seq  # the same row, live again with the reviving commit


def test_the_common_update_keeps_mentions_in_step(service: Service) -> None:
    guide = page(service, "안내")
    note = page(service, "메모")
    service.apply(command("page.update", target=note, body=f"{guide}"))
    assert mentions(service, note) == {guide}
    service.apply(command("page.update", target=note, body="nothing"))
    assert mentions(service, note) == set()


def test_edit_by_string_and_by_section_keeps_mentions_in_step(service: Service) -> None:
    guide, chore = page(service, "안내"), task(service, "할 일")
    note = page(service, "메모", f"# 할 일\n\n{chore}\n\n# 참고\n\n{guide}\n")
    service.apply(command("page.edit", target=note, base_ver=1, old=f"{chore}\n", new="끝났다\n"))
    assert mentions(service, note) == {guide}
    service.apply(
        command(
            "page.edit",
            target=note,
            base_ver=ver(service, note),
            section="참고",
            content=f"# 참고\n\n{chore} 다시\n",
        )
    )
    assert mentions(service, note) == {chore}


def test_append_adds_the_mentions_of_the_new_text(service: Service) -> None:
    guide = page(service, "안내")
    log = page(service, "기록", "첫 줄")
    service.apply(command("page.append", target=log, content=f"- {guide} 읽음"))
    assert mentions(service, log) == {guide}


def test_undo_of_a_body_change_brings_the_mentions_back_and_undo_of_create_keeps_rows(
    service: Service,
) -> None:
    guide, other = page(service, "안내"), page(service, "다른 것")
    note = page(service, "메모", f"{guide}")
    seq = revise(service, note, f"{other}")
    service.apply(command("commit.undo", seq=seq))
    assert mentions(service, note) == {guide}
    created = service.apply(command("page.create", title="새 메모", body=f"{guide}"))
    service.apply(command("commit.undo", seq=created.seq))
    assert mentions(service, created.target) == {guide}  # retracted, its rows wait for a restore


def test_a_mention_change_leaves_no_event_of_its_own(service: Service) -> None:
    guide = page(service, "안내")
    note = page(service, "메모")
    seq = revise(service, note, f"{guide}")
    kinds = [
        row[0]
        for row in service.conn.execute("SELECT type FROM commit_events WHERE seq = ?", (seq,))
    ]
    assert kinds == ["page.revised"]


# -- what makes no row ----------------------------------------------------------------------------


def test_code_the_page_itself_and_missing_ids_make_no_mention(service: Service) -> None:
    guide, chore = page(service, "안내"), task(service, "할 일")
    note = page(service, "메모")
    body = (
        f"`{guide}` 는 코드.\n\n```\n{chore}\n```\n\n~~~\n{guide}\n~~~\n\n"
        f"나 자신 {note} · 없는 W-999 · T-999 · AW-1 · {guide}0"
    )
    revise(service, note, body)
    assert mentions(service, note) == set()


def test_a_retracted_target_still_counts_as_existing(service: Service) -> None:
    guide = page(service, "안내")
    service.apply(command("page.retract", target=guide, reason="Old", actor=ADMIN))
    note = page(service, "메모", f"{guide}")
    assert mentions(service, note) == {guide}


@pytest.mark.parametrize("action", ["link.add", "link.remove"])
def test_mentions_cannot_be_linked_or_unlinked_by_hand(service: Service, action: str) -> None:
    guide = page(service, "안내")
    note = page(service, "메모", f"{guide}" if action == "link.remove" else "")
    rel: dict[str, JsonValue] = {"from": note, "rel": "mentions", "to": guide}
    assert refusal(service, action, args=rel).code is RejectCode.FIELD_OWNED


# -- reads ----------------------------------------------------------------------------------------


def test_get_shows_mentions_both_ways_and_hides_ones_from_a_retracted_page(
    service: Service,
) -> None:
    chore = task(service, "할 일")
    live, gone = page(service, "살아 있음", f"{chore}"), page(service, "철회됨", f"{chore}")
    service.apply(command("page.retract", target=gone, reason="Old", actor=ADMIN))

    def links(object_id: str, action: str) -> list[JsonValue]:
        found = as_object(service.read(ADMIN, Via.MCP, action, {"id": object_id}))
        shown: list[JsonValue] = found["links"]
        return shown

    assert links(chore, "task.get") == [
        {"from": live, "rel": "mentions", "to": chore, "title": "살아 있음"}
    ]
    assert links(gone, "page.get") == [
        {"from": gone, "rel": "mentions", "to": chore, "title": "할 일"}
    ]


# -- backfill -------------------------------------------------------------------------------------


def test_backfill_fills_old_pages_once_and_the_second_run_changes_nothing(
    service: Service,
) -> None:
    early = page(service, "먼저", "See W-2 and T-1.")
    later, chore = page(service, "나중"), task(service, "할 일")
    assert (later, chore) == ("W-2", "T-1")
    assert mentions(service, early) == set()
    before_ver = ver(service, early)
    fill = command("page.fill_mentions", actor=ADMIN, via=Via.SYSTEM)
    applied = service.apply(fill)
    assert mentions(service, early) == {later, chore}
    assert ver(service, early) == before_ver  # the page itself did not change
    commit = service.conn.execute(
        "SELECT via, action FROM commits WHERE seq = ?", (applied.seq,)
    ).fetchone()
    assert tuple(commit) == ("system", "page.fill_mentions")
    count = commits(service)
    again = command("page.fill_mentions", actor=ADMIN, via=Via.SYSTEM)
    assert refusal_of(service, again).code is RejectCode.NO_CHANGE
    assert commits(service) == count
    assert mentions(service, early) == {later, chore}


def test_backfill_cannot_be_undone_or_run_by_a_member_or_an_ai(service: Service) -> None:
    page(service, "먼저", "See W-2.")
    page(service, "나중")
    member = command("page.fill_mentions", via=Via.SYSTEM)
    assert refusal_of(service, member).code is RejectCode.FORBIDDEN
    ai = command("page.fill_mentions", actor=ADMIN, via=Via.MCP)
    assert refusal_of(service, ai).code is RejectCode.HUMAN_ONLY
    seq = service.apply(command("page.fill_mentions", actor=ADMIN, via=Via.SYSTEM)).seq
    undo = command("commit.undo", actor=ADMIN, seq=seq)
    assert refusal_of(service, undo).code is RejectCode.NOT_UNDOABLE


def refusal_of(service: Service, given: Command) -> Rejected:
    with pytest.raises(Rejected) as caught:
        service.apply(given)
    return caught.value


# -- get's link titles in a fixed number of queries · switched-off types (#67) ---------------------


def _get_queries(service: Service, page_id: str) -> int:
    statements: list[str] = []
    service.conn.set_trace_callback(statements.append)
    try:
        service.read(ADMIN, Via.MCP, "page.get", {"id": page_id})
    finally:
        service.conn.set_trace_callback(None)
    return len(statements)


def test_get_reads_link_titles_in_the_same_number_of_queries_however_many_mentions(
    service: Service,
) -> None:
    small, large = page(service, "작은 허브"), page(service, "큰 허브")
    for n in range(2):
        page(service, f"작은 쪽 {n}", small)
    for n in range(30):
        page(service, f"큰 쪽 {n}", large)
    assert _get_queries(service, small) == _get_queries(service, large)


def _switchable_tasks(tmp_path: Path) -> Registry:
    """The sample registry with `task` switchable — the real one keeps it always on, so this
    stands for any type a text relation may point at that can be switched off."""
    task_toml = (TYPES_DIR / "task.toml").read_text(encoding="utf-8")
    switchable = task_toml.replace("always_on = true", "always_on = false", 1)
    folder = tmp_path / "switchable"
    folder.mkdir()
    return load_registry(
        types_dir_with(folder, organization=ORGANIZATION_TOML, system=SYSTEM_TOML, task=switchable)
    )


def test_mentions_of_a_switched_off_type_are_neither_removed_nor_made(tmp_path: Path) -> None:
    full = make_service(tmp_path, enabled=(*ALL_TYPES, "page"))
    chore, other = task(full, "할 일"), task(full, "다른 일")
    note = page(full, "메모", f"{chore} 참고")
    assert mentions(full, note) == {chore}
    registry = _switchable_tasks(tmp_path)
    no_tasks = Service(full.conn, registry, (*ALL_TYPES, "page"), clock=StepClock())
    assert "task" not in no_tasks.active.names()
    revise(no_tasks, note, f"{other}만 남김")
    assert mentions(no_tasks, note) == {chore}
    fill = command("page.fill_mentions", actor=ADMIN, via=Via.SYSTEM)
    assert refusal_of(no_tasks, fill).code is RejectCode.NO_CHANGE
    assert mentions(no_tasks, note) == {chore}
    revise(full, note, "이제 없음")  # switched on again, the text decides once more
    assert mentions(full, note) == set()


# -- Atrium's own absolute URLs · a stable link order (#67) --------------------------------------

HOME_URL = "https://atrium.example.com"


def test_a_url_on_the_servers_own_origin_mentions_its_object(service: Service) -> None:
    own = Service(service.conn, service.registry, (*ALL_TYPES, "page"), base_url=HOME_URL)
    guide, other = page(own, "안내"), page(own, "다른 곳")
    body = (
        f"{HOME_URL}/pages/{guide} · [x]({HOME_URL}/pages/{other}) · https://jira.example.com/T-1"
    )
    note = page(own, "메모", body)
    assert mentions(own, note) == {guide, other}
    fill = command("page.fill_mentions", actor=ADMIN, via=Via.SYSTEM)
    assert refusal_of(own, fill).code is RejectCode.NO_CHANGE
    assert mentions(own, note) == {guide, other}


def test_links_added_in_one_commit_come_back_in_id_order(service: Service) -> None:
    targets = [page(service, f"대상 {n}") for n in range(4)]
    hub = page(service, "허브", " ".join(reversed(targets)))
    found = as_object(service.read(ADMIN, Via.MCP, "page.get", {"id": hub}))
    shown = [link["to"] for link in found["links"]]
    assert shown == sorted(targets)


# -- escaped references (#101) --------------------------------------------------------------------


def search_ids(service: Service, query: str) -> set[str]:
    return {hit["id"] for hit in items(service.search(ADMIN, Via.MCP, query, ["page"]))}


def test_an_escaped_reference_mentions_nothing_and_is_found_as_it_shows(service: Service) -> None:
    # W-1 … W-3 exist, so a mention could be drawn; searching one of those ids also finds the page
    # itself, ahead of the text matches (#115).
    first, second, _ = [page(service, f"대상 {n}") for n in range(3)]
    forms = page(service, "Tax forms", "Form W\\-2 and W\\-3 · `W\\-9` in code")
    assert mentions(service, forms) == set()
    assert search_ids(service, "W-2") == {second, forms}  # the page shows `Form W-2`
    assert search_ids(service, "Form W-3") == {forms}
    hit = items(service.search(ADMIN, Via.MCP, "W-2", ["page"]))[1]
    assert hit["id"] == forms and "Form W-2 and W-3" in hit["excerpt"]
    assert search_ids(service, "W\\-9") == {forms}  # code is shown, and indexed, as written
    revise(service, forms, "now W\\-1 only")
    assert search_ids(service, "W-2") == {second} and search_ids(service, "W-1") == {first, forms}
