"""정본 문서 헤더의 `**갱신**:` 필드는 날짜 하나다 — 변경 이력을 헤더에 누적하지 않는다.

한 줄에 요약을 쌓으면 같은 문서를 고친 병행 PR 쌍이 매번 그 줄(과 그 렌더본)에서
충돌한다 — 다른 데서는 겹치지 않는 두 PR도 헤더 한 줄 때문에 충돌한다.
이력의 정본은 `git log -- <file>`·PR 본문 `Docs:` 줄·ADR이다(CLAUDE.md 문서 거버넌스 ·
DEV-WORKFLOW §코드→문서 동기). `docs/_archive/`는 기록물이라 검사하지 않는다.
"""

import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
# git pathspec의 `*`는 `/`를 넘으므로 repo 전체 .md — 유형 헤더가 있는 파일만 판정한다
# (CLAUDE.md 문서 거버넌스 「유형 태깅」 대상 = docs/·ops/·dashboard/docs/·루트 .md)
GOVERNED_GLOBS = ("*.md",)
ARCHIVE_PREFIX = "docs/_archive/"
HEADER_PREFIX = "> **유형**:"
# 갱신 값 = 다음 굵은 필드(` · **`) 또는 줄 끝까지
UPDATED_FIELD = re.compile(r"\*\*갱신\*\*: (?P<value>.*?)(?: · \*\*|$)")
BARE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def governed_docs() -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "--", *GOVERNED_GLOBS],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [rel for rel in listed.split() if not rel.startswith(ARCHIVE_PREFIX)]


def header_line(text: str) -> str | None:
    return next((line for line in text.splitlines() if line.startswith(HEADER_PREFIX)), None)


def update_field_violation(header: str) -> str | None:
    """헤더 줄의 갱신 값이 날짜 하나가 아니면 그 값을 돌려준다 (없으면 None = 적합)."""
    match = UPDATED_FIELD.search(header)
    if match is None:
        return "(갱신 필드 없음)"
    value = match.group("value").strip()
    return None if BARE_DATE.match(value) else value


def test_governed_doc_headers_carry_a_bare_update_date() -> None:
    violations: list[str] = []
    for rel in governed_docs():
        header = header_line((REPO_ROOT / rel).read_text(encoding="utf-8"))
        if header is None:
            continue  # 헤더 유무는 여기서 다루지 않는다 — 있는 헤더의 갱신 값만 본다
        bad = update_field_violation(header)
        if bad is not None:
            violations.append(f"{rel}: {bad[:60]}")
    assert not violations, (
        "헤더 `갱신`은 날짜만 — 변경 요약은 PR 본문 `Docs:` 줄·커밋에 적는다:\n"
        + "\n".join(violations)
    )


def test_accumulated_history_in_the_update_field_is_rejected() -> None:
    header = (
        "> **유형**: 정본-스펙 · **정본여부**: 정본 · **갱신**: 2026-09-11 (§3 as-built — #1)"
        " · 2026-09-10 (§4 표 1행)"
    )
    assert update_field_violation(header) is not None


def test_bare_date_followed_by_another_field_is_accepted() -> None:
    header = "> **유형**: 작업-관리 · **정본여부**: 정본 · **갱신**: 2026-09-12 · **상태**: 활성"
    assert update_field_violation(header) is None


def test_archive_records_are_not_scanned() -> None:
    assert not [rel for rel in governed_docs() if rel.startswith(ARCHIVE_PREFIX)]
