"""Part of a page body — `page.edit` and `page.append` in the write function (#54). Synthetic data.

`page.edit` replaces one section (the #53 section definition) or one string that appears exactly
once, and needs `base_ver`; `page.append` adds text after one blank line, `base_ver` optional. Both
save through `page.revise`'s path: the same checks, the next revision, a `page.revised` event and
the same Undo. Everything outside the changed part stays character for character.
"""

from pathlib import Path

import pytest
from service_samples import ALL_TYPES, MEMBER, as_object, command, items, make_service

from atrium.core.contracts.records import JsonValue, Via
from atrium.core.service import RejectCode, Rejected, Service
from atrium.core.service.page_writes import appended, occurrences
from atrium.core.store import changelog

pytestmark = pytest.mark.integration
MAX_BODY = 50_000
SECRET_LINE = "배포 키: sk_live_" + "a1B2c3D4e5F6g7H8i9J0k1L2"  # synthetic, split for scanners
BODY = (
    "# 운영 안내\n머리말\n"
    "## 준비\n설치한다\n### 세부\n```\n## 코드 속 줄\n```\n끝\n"
    "## 사용\n실행한다\n"
)
NEW_SETUP = "## 준비\n새로 설치한다\n"


@pytest.fixture
def service(tmp_path: Path) -> Service:
    return make_service(tmp_path, enabled=(*ALL_TYPES, "page"))


def page(service: Service, body: str = BODY) -> str:
    return service.apply(command("page.create", title="합성 안내", body=body)).target


def shown(service: Service, page_id: str) -> dict[str, JsonValue]:
    return as_object(service.read(MEMBER, Via.WEB, "page.get", {"id": page_id}))


def body_of(service: Service, page_id: str) -> str:
    return str(as_object(shown(service, page_id)["fields"])["body"])


def revision_count(service: Service, page_id: str) -> int:
    return int(str(shown(service, page_id)["revision_count"]))


def refusal(service: Service, action: str, **kwargs: JsonValue) -> Rejected:
    with pytest.raises(Rejected) as caught:
        service.apply(command(action, **kwargs))  # type: ignore[arg-type]
    return caught.value


def unchanged(service: Service, page_id: str, body: str = BODY, revisions: int = 1) -> bool:
    return body_of(service, page_id) == body and revision_count(service, page_id) == revisions


# -- edit by section -------------------------------------------------------------------------------


def test_editing_a_section_changes_only_that_section(service: Service) -> None:
    page_id = page(service)
    done = service.apply(
        command("page.edit", target=page_id, base_ver=1, section="준비", content=NEW_SETUP)
    )
    head, tail = BODY.split("## 준비")[0], BODY[BODY.index("## 사용") :]
    assert body_of(service, page_id) == head + NEW_SETUP + tail
    assert (done.ver, revision_count(service, page_id)) == (2, 2)
    commit = changelog.get_commit(service.conn, done.seq)
    assert commit is not None and [e.type for e in commit.events] == ["page.revised"]


def test_a_section_without_a_final_newline_keeps_the_next_heading_on_its_line(
    service: Service,
) -> None:
    page_id = page(service)
    service.apply(
        command("page.edit", target=page_id, base_ver=1, section="준비", content="## 준비\n짧게")
    )
    assert "짧게\n## 사용\n" in body_of(service, page_id)


def test_an_empty_content_removes_the_section_and_the_last_section_runs_to_the_end(
    service: Service,
) -> None:
    page_id = page(service)
    service.apply(command("page.edit", target=page_id, base_ver=1, section="준비", content=""))
    assert body_of(service, page_id) == "# 운영 안내\n머리말\n## 사용\n실행한다\n"
    service.apply(
        command("page.edit", target=page_id, base_ver=2, section="사용", content="## 사용\n끝")
    )
    assert body_of(service, page_id).endswith("## 사용\n끝")


def test_a_missing_section_or_one_inside_code_is_refused(service: Service) -> None:
    page_id = page(service)
    for title in ("없는 절", "코드 속 줄"):
        refused = refusal(
            service, "page.edit", target=page_id, base_ver=1, section=title, content="x"
        )
        assert refused.code is RejectCode.NOT_FOUND
    assert unchanged(service, page_id)


# -- edit by string --------------------------------------------------------------------------------


def test_a_string_that_appears_once_is_replaced(service: Service) -> None:
    page_id = page(service)
    service.apply(command("page.edit", target=page_id, base_ver=1, old="실행한다", new="돌린다"))
    assert body_of(service, page_id) == BODY.replace("실행한다", "돌린다")
    assert revision_count(service, page_id) == 2


@pytest.mark.parametrize(("old", "count"), [("없는 글", 0), ("한다", 2)])
def test_a_string_must_appear_exactly_once(service: Service, old: str, count: int) -> None:
    page_id = page(service)
    refused = refusal(service, "page.edit", target=page_id, base_ver=1, old=old, new="x")
    assert refused.code is RejectCode.INVALID
    error = refused.errors[0]
    assert (error.field, error.code, dict(error.params)) == ("old", "match_count", {"count": count})
    assert unchanged(service, page_id)


# -- what edit refuses -----------------------------------------------------------------------------


def test_edit_needs_a_current_base_ver(service: Service) -> None:
    page_id = page(service)
    missing = refusal(service, "page.edit", target=page_id, old="실행한다", new="돌린다")
    assert (missing.code, missing.errors[0].field) == (RejectCode.INVALID, "base_ver")
    service.apply(command("page.append", target=page_id, content="덧붙임"))
    stale = refusal(service, "page.edit", target=page_id, base_ver=1, old="실행한다", new="x")
    assert stale.code is RejectCode.CONFLICT
    assert revision_count(service, page_id) == 2


@pytest.mark.parametrize(
    ("args", "field", "code"),
    [
        ({}, "section", "required"),
        ({"section": "준비"}, "content", "required"),
        ({"old": "실행한다"}, "new", "required"),
        ({"section": "준비", "content": "x", "old": "a", "new": "b"}, "old", "not_applicable"),
        ({"old": "", "new": "x"}, "old", "not_text"),
        ({"old": 3, "new": "x"}, "old", "not_text"),
        ({"section": "준비", "content": "x", "body": "y"}, "body", "unknown_field"),
    ],
)
def test_edit_takes_exactly_one_pair_of_text_arguments(
    service: Service, args: dict[str, JsonValue], field: str, code: str
) -> None:
    page_id = page(service)
    refused = refusal(service, "page.edit", target=page_id, base_ver=1, args=args)
    assert refused.code is RejectCode.INVALID
    assert (refused.errors[0].field, refused.errors[0].code) == (field, code)
    assert unchanged(service, page_id)


def test_too_long_or_sensitive_results_are_refused_like_revise(service: Service) -> None:
    page_id = page(service)
    long = refusal(service, "page.append", target=page_id, content="가" * MAX_BODY)
    assert (long.code, long.errors[0].code) == (RejectCode.INVALID, "too_long")
    secret = refusal(service, "page.edit", target=page_id, base_ver=1, old="끝", new=SECRET_LINE)
    assert (secret.code, secret.errors[0].code) == (RejectCode.INVALID, "sensitive")
    assert unchanged(service, page_id)


def test_a_task_or_a_retracted_page_is_refused(service: Service) -> None:
    task = service.apply(command("task.create", title="합성 작업")).target
    assert refusal(service, "page.append", target=task, content="x").code is RejectCode.INVALID
    page_id = page(service)
    service.apply(command("page.retract", target=page_id, reason="중복"))
    assert refusal(service, "page.append", target=page_id, content="x").code is (
        RejectCode.RETRACTED
    )


# -- append ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("", "새 줄"),
        ("앞", "앞\n\n새 줄"),
        ("앞\n", "앞\n\n새 줄"),
        ("앞\n\n", "앞\n\n새 줄"),
        ("앞\n\n\n", "앞\n\n\n새 줄"),
    ],
)
def test_appended_text_follows_one_blank_line_and_the_body_stays_a_prefix(
    body: str, expected: str
) -> None:
    assert appended(body, "새 줄") == expected
    assert expected.startswith(body)


def test_append_adds_at_the_end_without_base_ver_and_with_a_current_one(service: Service) -> None:
    page_id = page(service)
    first = service.apply(command("page.append", target=page_id, content="- 11-23 첫 기록"))
    assert body_of(service, page_id) == BODY + "\n- 11-23 첫 기록"
    service.apply(command("page.append", target=page_id, base_ver=first.ver, content="- 둘째"))
    assert body_of(service, page_id) == BODY + "\n- 11-23 첫 기록\n\n- 둘째"
    assert revision_count(service, page_id) == 3
    stale = refusal(service, "page.append", target=page_id, base_ver=1, content="- 셋째")
    assert stale.code is RejectCode.CONFLICT


def test_an_empty_append_is_refused(service: Service) -> None:
    page_id = page(service)
    for content in ("", "  \n"):
        refused = refusal(service, "page.append", target=page_id, content=content)
        assert (refused.code, refused.errors[0].field) == (RejectCode.INVALID, "content")
    assert unchanged(service, page_id)


# -- undo ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["page.edit", "page.append"])
def test_undo_puts_the_earlier_body_back_as_one_more_revision(
    service: Service, action: str
) -> None:
    page_id = page(service)
    args: dict[str, JsonValue] = (
        {"section": "준비", "content": NEW_SETUP} if action == "page.edit" else {"content": "더함"}
    )
    done = service.apply(command(action, target=page_id, base_ver=1, args=args))
    assert body_of(service, page_id) != BODY
    service.apply(command("commit.undo", seq=done.seq))
    assert body_of(service, page_id) == BODY
    history = as_object(service.read(MEMBER, Via.WEB, "page.history", {"id": page_id}))
    assert [r["n"] for r in items(history)] == [3, 2, 1]


# -- review fixes: overlaps, stale reads first, one section per heading ---------------------------


@pytest.mark.parametrize(("text", "part", "count"), [("x === y", "==", 2), ("aaaa", "aa", 3)])
def test_occurrences_count_overlapping_matches(text: str, part: str, count: int) -> None:
    assert occurrences(text, part) == count


def test_an_overlapping_repeat_is_refused_with_its_count(service: Service) -> None:
    page_id = page(service, "비교: x === y\n")
    refused = refusal(service, "page.edit", target=page_id, base_ver=1, old="==", new="!=")
    assert (refused.errors[0].code, dict(refused.errors[0].params)) == ("match_count", {"count": 2})
    assert unchanged(service, page_id, "비교: x === y\n")
    service.apply(command("page.edit", target=page_id, base_ver=1, old="===", new="!=="))
    assert body_of(service, page_id) == "비교: x !== y\n"


@pytest.mark.parametrize(
    "args",
    [
        {"section": "없는 절", "content": "x"},
        {"section": "준비", "content": NEW_SETUP},
        {"old": "한다", "new": "x"},  # appears twice
        {"old": "없는 글", "new": "x"},
        {"section": "준비", "content": "x", "old": "a", "new": "b"},
    ],
)
def test_a_stale_base_ver_is_always_a_conflict(
    service: Service, args: dict[str, JsonValue]
) -> None:
    page_id = page(service)
    service.apply(command("page.append", target=page_id, content="덧붙임"))
    refused = refusal(service, "page.edit", target=page_id, base_ver=1, args=args)
    assert refused.code is RejectCode.CONFLICT
    assert revision_count(service, page_id) == 2


def test_a_heading_that_names_several_sections_is_refused_with_their_count(
    service: Service,
) -> None:
    body = "# 기록\n## 준비\n첫째\n## 준비\n둘째\n## 사용\n셋째\n"
    page_id = page(service, body)
    refused = refusal(
        service, "page.edit", target=page_id, base_ver=1, section=" 준비 ", content=NEW_SETUP
    )
    error = refused.errors[0]
    assert refused.code is RejectCode.INVALID
    assert (error.field, error.code, dict(error.params)) == (
        "section",
        "heading_count",
        {"count": 2},
    )
    assert unchanged(service, page_id, body)
    read = as_object(service.read(MEMBER, Via.WEB, "page.get", {"id": page_id}))
    assert "첫째" in str(as_object(read["fields"])["body"])  # reading is unchanged


# -- a section's heading line (#67) ----------------------------------------------------------------


@pytest.mark.parametrize("content", ["새로 설치한다\n", "\n본문\n## 준비\n", "  ", "\t## 준비\n"])
def test_section_content_without_a_heading_line_is_refused_and_nothing_changes(
    service: Service, content: str
) -> None:
    page_id = page(service)
    refused = refusal(
        service, "page.edit", target=page_id, base_ver=1, section="준비", content=content
    )
    assert refused.code is RejectCode.INVALID
    assert [(e.field, e.code) for e in refused.errors] == [("content", "heading_required")]
    assert unchanged(service, page_id)


def test_section_content_with_a_heading_line_or_empty_is_saved(service: Service) -> None:
    page_id = page(service)
    renamed = "## 설치\n새로 설치한다\n"
    service.apply(command("page.edit", target=page_id, base_ver=1, section="준비", content=renamed))
    assert body_of(service, page_id) == "# 운영 안내\n머리말\n" + renamed + "## 사용\n실행한다\n"
    service.apply(command("page.edit", target=page_id, base_ver=2, section="사용", content=""))
    assert body_of(service, page_id) == "# 운영 안내\n머리말\n" + renamed
    assert revision_count(service, page_id) == 3


def test_blank_lines_before_the_heading_line_are_allowed(service: Service) -> None:
    page_id = page(service)
    content = "\n  \n## 준비\n새로 설치한다\n"
    service.apply(command("page.edit", target=page_id, base_ver=1, section="준비", content=content))
    assert "머리말\n" + content + "## 사용" in body_of(service, page_id)
