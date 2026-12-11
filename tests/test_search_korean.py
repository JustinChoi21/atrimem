"""Korean search on a synthetic corpus (ADR-014 ⑤ · REQ-028 · REQ-029).

Each case says what the query must find and — by comparing the whole set — what it must not find.
The corpus is made up; organizations stand in for any type whose title and body are indexed.
"""

import unicodedata
from pathlib import Path

import pytest
from service_samples import ADMIN, MEMBER, as_object, command, items, make_service

from atrium.core.contracts.records import Via
from atrium.core.service import Service

pytestmark = pytest.mark.integration

# key → (name = indexed title, memo = indexed body)
CORPUS: dict[str, tuple[str, str]] = {
    "minutes": (
        "회의록 정리 가이드",
        "주간 회의록을 공유 폴더에 올린다. 매주 금요일까지 회의록을 정리한다.",
    ),
    "onboarding": ("신규고객 온보딩", "신규고객에게 계약서와 안내 메일을 보낸다."),
    "advanced": ("고급 설정", "고급 사용자를 위한 설정 메모."),
    "atrium": ("Atrium 도입 계획", "Atrium을 팀 브레인으로 쓴다. MCP 연결 후 검색을 확인했다."),
    "renewal": ("계약 갱신 일정", "고객사 계약은 매년 1월에 갱신한다."),
    "prep": ("회의 준비", "회의 전에 안건을 3개로 줄인다."),
    "build": ("C++ 빌드 노트", "컴파일 옵션은 -O2 를 쓴다. 100% 재현."),
    "operators": ("AND OR NOT 연산자", '검색어에 "따옴표"와 별표*를 넣어 본다.'),
    "tax": ("세금 신고", "세 가지 서류를 준비한다."),
    "email": ("Email Templates", "Welcome email for new CLIENTS."),
}


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> tuple[Service, dict[str, str]]:
    service = make_service(tmp_path_factory.mktemp("korean"))
    ids = {
        key: service.apply(command("organization.create", name=name, memo=memo)).target
        for key, (name, memo) in CORPUS.items()
    }
    return service, ids


def _found(corpus: tuple[Service, dict[str, str]], query: str) -> set[str]:
    service, ids = corpus
    keys = {object_id: key for key, object_id in ids.items()}
    result = service.search(MEMBER, Via.MCP, query, ["organization"])
    return {keys[hit["id"]] for hit in items(result)}


@pytest.mark.parametrize(
    ("case", "query", "expected"),
    [
        ("particle attached to the word", "회의록", {"minutes"}),
        ("ending attached to the stem", "갱신", {"renewal"}),
        ("ending attached, three letters", "확인했", {"atrium"}),
        ("middle of a compound word", "고객", {"onboarding", "renewal"}),
        ("middle of a compound, three letters", "규고객", {"onboarding"}),
        ("two letters", "계약", {"onboarding", "renewal"}),
        ("one letter", "세", {"tax"}),
        ("Korean and English mixed in one word", "Atrium을", {"atrium"}),
        ("English and Korean words together", "MCP 브레인", {"atrium"}),
        ("all words must match", "계약 갱신", {"renewal"}),
        ("short and long words together", "회의 안건", {"prep"}),
        ("no document has both words", "회의록 안건", set()),
        ("FTS5 operator word is literal", "AND", {"operators"}),
        ("plus signs are literal", "C++", {"build"}),
        ("quotes are literal", '"따옴표"', {"operators"}),
        ("asterisk is literal", "별표*", {"operators"}),
        ("leading minus is literal", "-O2", {"build"}),
        ("percent is literal, not a LIKE wildcard", "%", {"build"}),
        ("percent in a short word", "0%", {"build"}),
        ("underscore is literal, not a LIKE wildcard", "_", set()),
        ("lower case finds upper case", "clients", {"email"}),
        ("upper case finds mixed case", "EMAIL", {"email"}),
        ("lower case finds a capitalized word", "atrium", {"atrium"}),
    ],
)
def test_korean_search_finds_exactly_the_expected_objects(
    corpus: tuple[Service, dict[str, str]], case: str, query: str, expected: set[str]
) -> None:
    assert _found(corpus, query) == expected, case


def test_decomposed_hangul_query_finds_composed_text(
    corpus: tuple[Service, dict[str, str]],
) -> None:
    assert _found(corpus, unicodedata.normalize("NFD", "회의록")) == {"minutes"}
    assert _found(corpus, unicodedata.normalize("NFD", "계약")) == {"onboarding", "renewal"}


def test_decomposed_hangul_text_is_found_by_a_composed_query(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    name = unicodedata.normalize("NFD", "분기 보고서")
    created = service.apply(command("organization.create", name=name, memo=""))
    hits = service.search(MEMBER, Via.WEB, "보고서")
    assert [h["id"] for h in items(hits)] == [created.target]


def test_blank_query_finds_nothing(corpus: tuple[Service, dict[str, str]]) -> None:
    assert _found(corpus, "  ") == set()


def test_short_words_alone_rank_newest_first(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    older = service.apply(command("organization.create", name="계약 A", memo="")).target
    newer = service.apply(command("organization.create", name="계약 B", memo="")).target
    hits = service.search(MEMBER, Via.WEB, "계약")
    assert [h["id"] for h in items(hits)] == [newer, older]


def test_match_words_rank_by_relevance(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    passing = service.apply(
        command(
            "organization.create",
            name="분기 계획",
            memo="여러 주제 중 하나로 온보딩을 다룬다. " * 5,
        )
    ).target
    focused = service.apply(
        command("organization.create", name="온보딩 절차", memo="온보딩 순서와 온보딩 점검표.")
    ).target
    hits = service.search(MEMBER, Via.WEB, "온보딩")
    assert [h["id"] for h in items(hits)] == [focused, passing]


def test_updates_reindex_and_old_words_are_no_longer_found(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    org = service.apply(command("organization.create", name="임시 이름", memo="예전 메모")).target
    service.apply(command("organization.update", target=org, memo="새로운 설명"))
    assert items(service.search(MEMBER, Via.WEB, "예전")) == []
    assert len(items(service.search(MEMBER, Via.WEB, "새로운"))) == 1


def test_search_is_limited_to_the_requested_and_switched_on_types(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    service.apply(command("person.create", name="검색 대상 사람", kind="contact"))
    service.apply(command("organization.create", name="검색 대상 조직"))
    people = service.read(MEMBER, Via.MCP, "person.search", {"query": "검색 대상"})
    assert [h["type"] for h in items(people)] == ["person"]
    everything = service.search(ADMIN, Via.WEB, "검색 대상")
    assert {h["type"] for h in items(everything)} == {"person", "organization"}


def test_search_pages_with_a_cursor(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    for n in range(5):
        service.apply(command("organization.create", name=f"페이지 {n}"))
    first = service.read(MEMBER, Via.MCP, "organization.search", {"query": "페이지", "limit": 3})
    assert len(items(first)) == 3 and as_object(first)["next_cursor"] == "3"
    rest = service.read(
        MEMBER, Via.MCP, "organization.search", {"query": "페이지", "limit": 3, "cursor": "3"}
    )
    assert len(items(rest)) == 2 and as_object(rest)["next_cursor"] is None
