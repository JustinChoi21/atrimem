"""Pages in the write function (REQ-106 · REQ-028·029 · ARCHITECTURE §4.3) — synthetic data only.

A page's body is the latest of its revisions: create writes r1, `page.revise` (and the common
`update`) the next one whenever the body changes; revisions are only added, Undo included. The
latest body is searchable in Korean; an earlier revision's words are not. The boundary check reads
the body.
"""

import unicodedata
from pathlib import Path

import pytest
from page_samples import (
    NEW_WORD,
    OLD_WORD,
    ONE_LETTER_WORD,
    PARTICLE_WORD,
    TWO_LETTER_WORD,
    WIKI_BODY_V1,
    WIKI_BODY_V2,
    WIKI_TITLE,
)
from service_samples import ADMIN, ALL_TYPES, MEMBER, as_object, command, items, make_service

from atrium.core.contracts.records import JsonValue, Via
from atrium.core.service import RejectCode, Rejected, Service

pytestmark = pytest.mark.integration
SECRET_LINE = (
    "배포 키: sk_live_" + "a1B2c3D4e5F6g7H8i9J0k1L2"
)  # synthetic, built so no scanner sees it


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path, enabled=(*ALL_TYPES, "page"))


def page(service: Service, title: str = WIKI_TITLE, body: str = WIKI_BODY_V1) -> str:
    return service.apply(command("page.create", title=title, body=body)).target


def found(service: Service, page_id: str) -> dict[str, JsonValue]:
    return as_object(service.read(MEMBER, Via.WEB, "page.get", {"id": page_id}))


def history(service: Service, page_id: str, n: int | None = None) -> dict[str, JsonValue]:
    args: dict[str, JsonValue] = {"id": page_id} if n is None else {"id": page_id, "n": n}
    return as_object(service.read(MEMBER, Via.WEB, "page.history", args))


def revision_ids(service: Service, page_id: str) -> list[str]:
    return [str(r["revision"]) for r in items(history(service, page_id))]


def refusal(service: Service, action: str, **kwargs: JsonValue) -> Rejected:
    with pytest.raises(Rejected) as caught:
        service.apply(command(action, **kwargs))  # type: ignore[arg-type]
    return caught.value


def hits(service: Service, query: str) -> set[str]:
    return {str(h["id"]) for h in items(service.search(MEMBER, Via.MCP, query, ["page"]))}


# -- revisions -------------------------------------------------------------------------------------


def test_a_new_page_is_its_first_revision(service: Service) -> None:
    page_id = page(service)
    shown = found(service, page_id)
    revision = as_object(shown["revision"])
    assert (revision["revision"], revision["n"], revision["author"]) == (f"{page_id}.r1", 1, MEMBER)
    assert shown["revision_count"] == 1
    assert as_object(history(service, page_id, 1)["selected"])["body"] == WIKI_BODY_V1


def test_revising_the_body_adds_the_next_revision_and_keeps_the_earlier_one(
    service: Service,
) -> None:
    page_id = page(service)
    revised = service.apply(command("page.revise", target=page_id, base_ver=1, body=WIKI_BODY_V2))
    assert (revised.ver, found(service, page_id)["fields"]) == (
        2,
        {
            "title": WIKI_TITLE,
            "body": WIKI_BODY_V2,
            "kind": None,
            "summary": None,
            "parent": None,
            "sensitive": False,
        },
    )
    assert revision_ids(service, page_id) == [f"{page_id}.r2", f"{page_id}.r1"]
    assert as_object(history(service, page_id, 1)["selected"])["body"] == WIKI_BODY_V1
    event = service.conn.execute(
        "SELECT type FROM commit_events WHERE seq = ?", (revised.seq,)
    ).fetchone()
    assert event == ("page.revised",)


def test_a_title_only_change_is_a_rename_without_a_new_revision(service: Service) -> None:
    page_id = page(service)
    renamed = service.apply(command("page.revise", target=page_id, title="온보딩 체크리스트"))
    kinds = service.conn.execute("SELECT type FROM commit_events WHERE seq = ?", (renamed.seq,))
    assert [k for (k,) in kinds] == ["page.renamed"]
    assert revision_ids(service, page_id) == [f"{page_id}.r1"]


def test_the_common_update_also_leaves_a_revision(service: Service) -> None:
    page_id = page(service)
    service.apply(command("page.update", target=page_id, body=WIKI_BODY_V2))
    assert revision_ids(service, page_id) == [f"{page_id}.r2", f"{page_id}.r1"]


def test_a_stale_edit_is_refused_and_writes_nothing(service: Service) -> None:
    page_id = page(service)
    service.apply(command("page.revise", target=page_id, body=WIKI_BODY_V2))
    refused = refusal(service, "page.revise", target=page_id, base_ver=1, body="옛 화면의 본문")
    assert refused.code is RejectCode.CONFLICT
    assert revision_ids(service, page_id) == [f"{page_id}.r2", f"{page_id}.r1"]


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ({}, RejectCode.INVALID),
        ({"body": WIKI_BODY_V1}, RejectCode.NO_CHANGE),
        ({"body": "가" * 50_001}, RejectCode.INVALID),
        ({"title": ""}, RejectCode.INVALID),
        ({"status": "done"}, RejectCode.INVALID),
    ],
)
def test_revise_refuses_bad_or_empty_changes(
    service: Service, args: dict[str, JsonValue], code: RejectCode
) -> None:
    page_id = page(service)
    assert refusal(service, "page.revise", target=page_id, args=args).code is code
    assert revision_ids(service, page_id) == [f"{page_id}.r1"]


def test_the_boundary_check_reads_the_body(service: Service) -> None:
    page_id = page(service)
    refused = refusal(service, "page.revise", target=page_id, body=f"{WIKI_BODY_V1}\n{SECRET_LINE}")
    assert refused.code is RejectCode.INVALID
    assert [(e.field, e.code) for e in refused.errors] == [("body", "sensitive")]
    created = refusal(service, "page.create", title="배포 메모", body=SECRET_LINE)
    assert [e.field for e in created.errors] == ["body"]


def test_a_retracted_page_cannot_be_revised(service: Service) -> None:
    page_id = page(service)
    service.apply(command("page.retract", target=page_id, reason="중복"))
    assert refusal(service, "page.revise", target=page_id, body="새 본문").code is (
        RejectCode.RETRACTED
    )


def test_revise_names_a_page(service: Service) -> None:
    task_id = service.apply(command("task.create", title="Sample")).target
    assert refusal(service, "page.revise", target=task_id, body="x").code is RejectCode.INVALID


def test_history_refuses_a_revision_that_does_not_exist(service: Service) -> None:
    page_id = page(service)
    with pytest.raises(Rejected) as caught:
        history(service, page_id, 9)
    assert caught.value.code is RejectCode.NOT_FOUND


def test_a_revision_over_mcp_records_the_ai_client(service: Service) -> None:
    page_id = page(service)
    service.apply(
        command("page.revise", via=Via.MCP, client="Claude", target=page_id, body=WIKI_BODY_V2)
    )
    latest = as_object(found(service, page_id)["revision"])
    assert (latest["via"], latest["client"]) == ("mcp", "Claude")


# -- undo ------------------------------------------------------------------------------------------


def test_undoing_a_revision_brings_the_body_back_as_one_more_revision(service: Service) -> None:
    page_id = page(service)
    revised = service.apply(command("page.revise", target=page_id, body=WIKI_BODY_V2))
    service.apply(command("commit.undo", seq=revised.seq))
    assert found(service, page_id)["fields"] == {
        "title": WIKI_TITLE,
        "body": WIKI_BODY_V1,
        "kind": None,
        "summary": None,
        "parent": None,
        "sensitive": False,
    }
    assert revision_ids(service, page_id) == [f"{page_id}.r3", f"{page_id}.r2", f"{page_id}.r1"]
    assert hits(service, OLD_WORD) == {page_id}
    assert hits(service, NEW_WORD) == set()


def test_undoing_a_rename_restores_the_title(service: Service) -> None:
    page_id = page(service)
    renamed = service.apply(command("page.revise", target=page_id, title="임시 제목"))
    service.apply(command("commit.undo", seq=renamed.seq))
    assert as_object(found(service, page_id)["fields"])["title"] == WIKI_TITLE
    assert revision_ids(service, page_id) == [f"{page_id}.r1"]


def test_undo_is_refused_once_the_page_was_revised_again(service: Service) -> None:
    page_id = page(service)
    first = service.apply(command("page.revise", target=page_id, body=WIKI_BODY_V2))
    service.apply(command("page.revise", target=page_id, body="세 번째 본문"))
    assert refusal(service, "commit.undo", seq=first.seq).code is RejectCode.CHANGED_AFTER


def test_retracting_a_page_is_human_and_admin_restores_it(service: Service) -> None:
    page_id = page(service)
    refused = refusal(service, "page.retract", via=Via.MCP, target=page_id, reason="중복")
    assert refused.code is RejectCode.HUMAN_ONLY
    service.apply(command("page.retract", target=page_id, reason="중복"))
    assert hits(service, PARTICLE_WORD) == set()
    service.apply(command("page.restore", actor=ADMIN, target=page_id))
    assert hits(service, PARTICLE_WORD) == {page_id}


# -- Korean search over the latest body (ADR-014) --------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        PARTICLE_WORD,  # the body says 회의록을
        TWO_LETTER_WORD,  # inside 계약서를
        ONE_LETTER_WORD,
        f"{PARTICLE_WORD} {TWO_LETTER_WORD}",  # two words, AND
        "온보딩",  # the title
        unicodedata.normalize("NFD", PARTICLE_WORD),  # decomposed Hangul
    ],
)
def test_korean_words_in_a_long_body_are_found(service: Service, query: str) -> None:
    page_id = page(service)
    page(service, "회의 진행 방법", "안건은 미리 공유한다.")  # a second page the words miss
    assert hits(service, query) == {page_id}


def test_after_a_revision_only_the_latest_body_is_found(service: Service) -> None:
    page_id = page(service)
    assert hits(service, OLD_WORD) == {page_id}
    service.apply(command("page.revise", target=page_id, body=WIKI_BODY_V2))
    assert hits(service, OLD_WORD) == set()
    assert hits(service, NEW_WORD) == {page_id}


def test_the_page_list_search_finds_the_latest_body(service: Service) -> None:
    page_id = page(service)
    service.apply(command("page.revise", target=page_id, body=WIKI_BODY_V2))
    listed = service.read(MEMBER, Via.WEB, "page.list", {"query": NEW_WORD})
    assert [i["id"] for i in items(listed)] == [page_id]
    stale = service.read(MEMBER, Via.WEB, "page.list", {"query": OLD_WORD})
    assert items(stale) == []


# -- kind and summary (#43) ------------------------------------------------------------------------

GUIDE_SUMMARY = "새 고객을 받을 때 따라 하는 순서와 담당자"


def page_fields(service: Service, page_id: str) -> dict[str, JsonValue]:
    return as_object(found(service, page_id)["fields"])


def events_of(service: Service, seq: int) -> list[str]:
    rows = service.conn.execute("SELECT type FROM commit_events WHERE seq = ?", (seq,))
    return [kind for (kind,) in rows]


def test_a_page_is_created_with_its_kind_and_summary(service: Service) -> None:
    made = service.apply(
        command("page.create", title=WIKI_TITLE, body="본문", kind="guide", summary=GUIDE_SUMMARY)
    )
    fields = page_fields(service, made.target)
    assert (fields["kind"], fields["summary"]) == ("guide", GUIDE_SUMMARY)


def test_a_page_without_kind_or_summary_stays_unclassified(service: Service) -> None:
    fields = page_fields(service, page(service))
    assert (fields["kind"], fields["summary"]) == (None, None)


@pytest.mark.parametrize(
    ("args", "field", "code"),
    [
        ({"kind": "memo"}, "kind", "not_in_values"),
        ({"kind": "Guide"}, "kind", "not_in_values"),
        ({"summary": "가" * 201}, "summary", "too_long"),
        ({"summary": "첫 줄\n둘째 줄"}, "summary", "one_line"),
    ],
)
def test_a_kind_outside_the_seven_or_a_long_summary_is_refused(
    service: Service, args: dict[str, JsonValue], field: str, code: str
) -> None:
    page_id = page(service)
    revised = refusal(service, "page.revise", target=page_id, args=args)
    created = refusal(service, "page.create", args={"title": "다른 페이지", **args})
    for refused in (revised, created):
        assert refused.code is RejectCode.INVALID
        assert [(e.field, e.code) for e in refused.errors] == [(field, code)]
    assert found(service, page_id)["ver"] == 1


def test_a_summary_of_exactly_two_hundred_characters_is_kept(service: Service) -> None:
    page_id = page(service)
    service.apply(command("page.revise", target=page_id, summary="가" * 200))
    assert page_fields(service, page_id)["summary"] == "가" * 200


def test_changing_only_kind_and_summary_is_a_described_event_without_a_revision(
    service: Service,
) -> None:
    page_id = page(service)
    changed = service.apply(
        command("page.revise", target=page_id, base_ver=1, kind="guide", summary=GUIDE_SUMMARY)
    )
    assert changed.ver == 2
    assert events_of(service, changed.seq) == ["page.described"]
    assert revision_ids(service, page_id) == [f"{page_id}.r1"]
    commit = as_object(service.read(MEMBER, Via.WEB, "activity.get", {"seq": changed.seq}))
    event = as_object(commit["events"][0])
    assert event["before"] == {"kind": None, "summary": None}
    assert event["after"] == {"kind": "guide", "summary": GUIDE_SUMMARY}


def test_undoing_a_kind_and_summary_change_brings_the_earlier_ones_back(service: Service) -> None:
    page_id = page(service)
    service.apply(command("page.revise", target=page_id, kind="note", summary="처음 요약"))
    changed = service.apply(
        command("page.revise", target=page_id, kind="policy", summary=GUIDE_SUMMARY)
    )
    service.apply(command("commit.undo", seq=changed.seq))
    fields = page_fields(service, page_id)
    assert (fields["kind"], fields["summary"]) == ("note", "처음 요약")
    assert revision_ids(service, page_id) == [f"{page_id}.r1"]


def test_clearing_kind_and_summary_leaves_the_page_unclassified(service: Service) -> None:
    page_id = page(service)
    service.apply(command("page.revise", target=page_id, kind="log", summary=GUIDE_SUMMARY))
    service.apply(command("page.revise", target=page_id, kind=None, summary=""))
    fields = page_fields(service, page_id)
    assert (fields["kind"], fields["summary"]) == (None, None)


def test_a_body_change_with_a_new_kind_is_still_a_revision(service: Service) -> None:
    page_id = page(service)
    changed = service.apply(
        command("page.revise", target=page_id, body=WIKI_BODY_V2, kind="reference")
    )
    assert events_of(service, changed.seq) == ["page.revised"]
    assert revision_ids(service, page_id) == [f"{page_id}.r2", f"{page_id}.r1"]


def test_the_boundary_check_reads_the_summary(service: Service) -> None:
    page_id = page(service)
    refused = refusal(service, "page.revise", target=page_id, summary=SECRET_LINE)
    assert [(e.field, e.code) for e in refused.errors] == [("summary", "sensitive")]
    created = refusal(service, "page.create", title="배포 메모", summary=SECRET_LINE)
    assert [(e.field, e.code) for e in created.errors] == [("summary", "sensitive")]
    assert page_fields(service, page_id)["summary"] is None


@pytest.mark.parametrize("query", ["담당자", "따라 하는", "고객"])
def test_korean_words_in_the_summary_are_found(service: Service, query: str) -> None:
    page_id = page(service, "체크리스트", "본문에는 없는 낱말")
    other = page(service, "다른 페이지", "안건은 미리 공유한다.")
    service.apply(command("page.revise", target=page_id, summary=GUIDE_SUMMARY))
    assert query in GUIDE_SUMMARY
    assert page_id in hits(service, query) and other not in hits(service, query)


def test_search_hits_carry_the_page_kind_and_summary(service: Service) -> None:
    page_id = page(service, "체크리스트", "본문")
    service.apply(command("page.revise", target=page_id, kind="guide", summary=GUIDE_SUMMARY))
    hit = items(service.search(MEMBER, Via.MCP, "체크리스트", ["page"]))[0]
    assert (hit["id"], hit["kind"], hit["summary"]) == (page_id, "guide", GUIDE_SUMMARY)


def test_the_page_list_filters_by_kind_and_by_no_kind(service: Service) -> None:
    guide = page(service, "가이드 페이지", "본문")
    policy = page(service, "정책 페이지", "본문")
    plain = page(service, "미분류 페이지", "본문")
    service.apply(command("page.revise", target=guide, kind="guide"))
    service.apply(command("page.revise", target=policy, kind="policy"))

    def listed(filters: dict[str, JsonValue]) -> list[str]:
        result = service.read(MEMBER, Via.WEB, "page.list", {"filters": filters})
        return [str(i["id"]) for i in items(result)]

    assert listed({"kind": "guide"}) == [guide]
    assert sorted(listed({"kind": ["guide", "policy"]})) == sorted([guide, policy])
    assert listed({"kind": None}) == [plain]
