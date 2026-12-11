"""gen_adr_index — docs/decisions/ ADR 파일 스캔 → README.md 인덱스 재생성.

docs/decisions/ADR-NNN-<slug>.md 를 파싱해 고정 한국어 프리앰블 +
`| ADR | 제목 | 요약 | Status | Date |` 표(id 오름차순, ADR 셀 = 파일 상대 링크)를
결정론으로 재생성한다. 파싱 대상: 헤딩(`## ADR-NNN: 제목`) · `> 요약:` 메타 ·
Status 논리 줄(물리 여러 줄 허용 — Decision:/Supersedes: 전까지 이어 읽음) ·
Affects 첫 줄(60자 초과 시 절단). 필드 누락은 조용히 비우지 않고 즉시 실패한다.

모드: 인자 없음 = README.md 재작성 · `--check` = 메모리 재생성과 파일을 비교해
동일하면 exit 0, 다르면 diff 요약 출력 후 exit 1 (CI 게이트).

실행: python ops/gen_adr_index.py [--check]
"""

import argparse
import difflib
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

REPO_ROOT = Path(__file__).resolve().parent.parent
DECISIONS_DIR = REPO_ROOT / "docs" / "decisions"
README_PATH = DECISIONS_DIR / "README.md"

_FILENAME_RE = re.compile(r"^ADR-(\d{3})-[a-z0-9][a-z0-9-]*\.md$")
_HEADING_RE = re.compile(r"^## ADR-(\d{3}): (.+)$")
_SUMMARY_RE = re.compile(r"^> 요약: (.+)$")
# Status 표기는 강조(**...**)·부연 괄호가 섞일 수 있어 줄 전체에서 최좌측 토큰을 취한다.
_STATUS_TOKEN_RE = re.compile(r"Accepted|Proposed|Superseded by ADR-\d+")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Status 논리 줄의 종료 — 다음 필드 키·주석·헤딩·빈 줄이 나오면 멈춘다.
# 헤딩은 `#... ` 꼴만 — `#240` 같은 이슈 번호로 시작하는 연속 줄을 삼키지 않는다.
_STATUS_STOP_RE = re.compile(r"^(?:Decision|Supersedes|Rationale|Affects):|^<!--|^#{1,6} ")
_AFFECTS_MAX = 60

_PREAMBLE = """\
# Architecture Decision Record — atrium

이 디렉토리는 이 시스템의 **아키텍처 결정**을 ADR당 1파일(`ADR-NNN-<slug>.md`)로 기록한다.
개발 세션은 코드 작업 전 이 로그를 읽어 어떤 LLM·파이프라인·데이터 경계·배포 모델을 쓰는지
파악한다. 기술 결정만 담는다. 로그는 append-only다 — 기존 엔트리의 본문은 소급 수정하지 않으며,
Status 전환(Accepted → Superseded by ADR-MMM 등)과 Amendment 추가만 허용한다.

각 엔트리: Status(Accepted | Proposed | Superseded by ADR-MMM) · Date · Decision · Rationale ·
Affects. 파일 첫 줄의 `> 요약:` 은 인덱스 표에 실리는 **비규범 메타**다 — 규범은 본문이다.

이 README는 `python ops/gen_adr_index.py` 로 재생성한다 — **손으로 고치지 않는다**
(CI가 `--check` 로 동기화를 강제한다).

| ADR | 제목 | 요약 | Status | Date |
|---|---|---|---|---|
"""


@dataclass(frozen=True)
class AdrRow:
    adr_id: int
    filename: str
    title: str
    summary: str
    status: str
    date: str
    affects: str


def _fail(msg: str) -> NoReturn:
    raise SystemExit(f"gen_adr_index: {msg}")


def _status_logical_line(lines: list[str], path: Path) -> str:
    """첫 `Status:` 물리 줄부터 다음 필드 키 전까지를 한 줄로 잇는다."""
    start = next((i for i, ln in enumerate(lines) if ln.startswith("Status:")), None)
    if start is None:
        _fail(f"{path.name}: 'Status:' 줄이 없다")
    block = [lines[start]]
    for ln in lines[start + 1 :]:
        if not ln.strip() or _STATUS_STOP_RE.match(ln):
            break
        block.append(ln)
    return " ".join(block)


def adr_id_from_filename(name: str) -> int | None:
    """`ADR-NNN-<slug>.md` 이면 번호, 규칙에 맞지 않으면 None (README.md 등)."""
    match = _FILENAME_RE.match(name)
    return int(match.group(1)) if match else None


def assert_unique_ids(rows: Iterable[AdrRow]) -> None:
    """같은 번호를 두 파일이 잡으면 실패한다 — 번호는 영구 불변이다 (INDEX 2 ID 체계).

    판정 범위는 한 디렉토리 안이다. 병행 브랜치가 각자 잡은 번호는 머지되기 전에는
    여기 함께 오지 않으므로 이 검사에 걸리지 않는다 — 그쪽은 PR CI가 base 대비로
    잡는다 (`ops/check_adr_numbers.py`).
    """
    seen: dict[int, str] = {}
    for row in rows:
        if row.adr_id in seen:
            _fail(f"ADR-{row.adr_id:03d} id 중복: {seen[row.adr_id]} vs {row.filename}")
        seen[row.adr_id] = row.filename


def parse_adr(path: Path) -> AdrRow:
    name_match = _FILENAME_RE.match(path.name)
    if name_match is None:
        _fail(f"{path.name}: 파일명이 ADR-NNN-<slug>.md 규칙에 맞지 않는다")
    file_id = int(name_match.group(1))

    lines = path.read_text(encoding="utf-8").splitlines()

    heading = next((m for ln in lines if (m := _HEADING_RE.match(ln))), None)
    if heading is None:
        _fail(f"{path.name}: '## ADR-NNN:' 헤딩이 없다")
    if int(heading.group(1)) != file_id:
        _fail(f"{path.name}: 파일명 id와 헤딩 id({heading.group(1)})가 다르다")

    summary = next((m.group(1) for ln in lines if (m := _SUMMARY_RE.match(ln))), None)
    if summary is None:
        _fail(f"{path.name}: '> 요약:' 메타가 없다")

    status_line = _status_logical_line(lines, path)
    status_token = _STATUS_TOKEN_RE.search(status_line)
    if status_token is None:
        _fail(f"{path.name}: Status 토큰(Accepted|Proposed|Superseded by ADR-N)이 없다")
    _, _, after_date_key = status_line.partition("Date:")
    date_match = _DATE_RE.search(after_date_key)
    if date_match is None:
        _fail(f"{path.name}: Status 줄에서 'Date:' 뒤 날짜를 찾지 못했다")

    affects = next(
        (ln.removeprefix("Affects:").strip() for ln in lines if ln.startswith("Affects:")),
        None,
    )
    if affects is None:
        _fail(f"{path.name}: 'Affects:' 줄이 없다")
    if len(affects) > _AFFECTS_MAX:
        affects = affects[:_AFFECTS_MAX] + "…"

    return AdrRow(
        adr_id=file_id,
        filename=path.name,
        title=heading.group(2).strip(),
        summary=summary.strip(),
        status=status_token.group(0),
        date=date_match.group(0),
        affects=affects,
    )


def collect_rows() -> list[AdrRow]:
    if not DECISIONS_DIR.is_dir():
        _fail(f"{DECISIONS_DIR}: 디렉토리가 없다")
    rows = sorted(
        (parse_adr(p) for p in sorted(DECISIONS_DIR.glob("ADR-*.md"))),
        key=lambda r: r.adr_id,
    )
    if not rows:
        _fail("ADR 파일이 하나도 없다")
    assert_unique_ids(rows)
    return rows


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def render_readme(rows: list[AdrRow]) -> str:
    table = [
        f"| [ADR-{r.adr_id:03d}]({r.filename}) | {_cell(r.title)} | {_cell(r.summary)} "
        f"| {_cell(r.status)} | {r.date} |"
        for r in rows
    ]
    return _PREAMBLE + "\n".join(table) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="docs/decisions/ ADR 파일 스캔 → README.md 인덱스 재생성"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="README.md를 다시 쓰지 않고 최신 상태인지 검사한다 (다르면 exit 1)",
    )
    args = parser.parse_args(argv)

    rows = collect_rows()

    generated = render_readme(rows)

    if args.check:
        if not README_PATH.exists():
            print(f"gen_adr_index: {README_PATH.as_posix()} 가 없다 — 먼저 생성하라")
            return 1
        current = README_PATH.read_text(encoding="utf-8")
        if current == generated:
            print("gen_adr_index: README.md 동기화 OK")
            return 0
        diff = list(
            difflib.unified_diff(
                current.splitlines(),
                generated.splitlines(),
                fromfile="docs/decisions/README.md (on disk)",
                tofile="generated",
                lineterm="",
            )
        )
        print("gen_adr_index: README.md가 소스와 다르다 — `python ops/gen_adr_index.py` 실행 필요")
        for line in diff[:20]:
            print(line)
        if len(diff) > 20:
            print(f"... (+{len(diff) - 20} more diff lines)")
        return 1

    with README_PATH.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(generated)
    rel = README_PATH.relative_to(REPO_ROOT).as_posix()
    print(f"gen_adr_index: {len(rows)} entries -> {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
