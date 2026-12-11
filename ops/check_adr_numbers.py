"""check_adr_numbers — PR이 base가 이미 쓴 ADR 번호를 새로 잡는 것을 막는다.

ADR 번호는 영구 불변·재사용 금지(`docs/INDEX.md` §2)인데 발급 행위가 "파일을 그 이름으로
만드는 것"이라, 병행 워크트리 세션(한 디렉토리 = 한 세션)이 같은 번호를 잡는 것을 아무도
막지 않는다. 두 브랜치가 각자 같은 번호를 잡으면 충돌은 **두 번째 머지 시점에야** 드러나고,
그때는 번호가 코드 주석·문서·테스트에 퍼진 뒤다.

설계 두 가지가 거기서 나온다:

① **base를 검사 시점에 새로 읽는다.** PR 체크아웃이 만드는 merge commit은 마지막 CI 실행
   시점만큼만 신선하다. 두 번째 PR이 첫 PR이 머지되기 *전*에 CI를 돌리고 다시 돌리지
   않으면 merge commit만 믿는 검사는 충돌을 놓친다. base fetch는 CI 스텝이 한다.
② **merge-base가 아니라 파일 집합을 비교한다.** `git ls-tree` 두 번이면 되고, checkout 기본
   depth=1(shallow)에서도 동작한다. 세 점 diff(`origin/dev...HEAD`)는 merge-base를 요구해
   shallow에서 깨진다.

한 트리 안의 같은 번호 두 파일(= 이미 머지된 충돌)은 이 검사기의 몫이 아니다 —
`gen_adr_index.py --check`가 같은 CI 실행에서 잡는다.

실행: python -m ops.check_adr_numbers [--base origin/dev] [--head HEAD]
"""

import argparse
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from ops.gen_adr_index import adr_id_from_filename

DECISIONS_PATH = "docs/decisions"
GitRunner = Callable[[list[str]], str]


@dataclass(frozen=True)
class Collision:
    """base가 이미 쓴 번호를 head의 다른 파일이 잡았다."""

    adr_id: int
    new_filename: str
    base_filename: str


def _git(args: list[str]) -> str:
    completed = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise SystemExit(
            f"check_adr_numbers: `git {' '.join(args)}` 실패 — {completed.stderr.strip()}"
        )
    return completed.stdout


def decisions_filenames(ref: str, run: GitRunner = _git) -> list[str]:
    """`<ref>:docs/decisions` 의 파일명 목록. ADR은 평면 배치라 재귀하지 않는다."""
    return [
        line.strip()
        for line in run(["ls-tree", "--name-only", f"{ref}:{DECISIONS_PATH}"]).splitlines()
        if line.strip()
    ]


def adr_ids(filenames: Iterable[str]) -> dict[int, str]:
    """파일명 목록 → `{번호: 파일명}`. 규칙 밖 파일(README.md 등)은 버린다."""
    numbered: dict[int, str] = {}
    for name in filenames:
        adr_id = adr_id_from_filename(name)
        if adr_id is not None:
            numbered[adr_id] = name
    return numbered


def find_collisions(base: Mapping[int, str], head: Mapping[int, str]) -> list[Collision]:
    """head가 새로 잡은 번호 중 base가 이미 **다른 파일로** 쓰고 있는 것."""
    return [
        Collision(adr_id=adr_id, new_filename=name, base_filename=base[adr_id])
        for adr_id, name in sorted(head.items())
        if adr_id in base and base[adr_id] != name
    ]


def next_free_id(base: Mapping[int, str], head: Mapping[int, str]) -> int:
    """가장 큰 번호 + 1 — 빈 구멍은 메우지 않는다 (INDEX §2 재사용 금지)."""
    return max([*base, *head], default=0) + 1


def format_failure(collisions: list[Collision], next_free: int, base_label: str) -> str:
    """재발급이 기계적으로 끝나도록 선점자 파일명과 쓸 번호를 함께 준다.

    충돌이 여럿이면 서로 다른 번호를 배정한다 — 같은 번호를 두 번 안내하면 재발급이
    또 충돌한다.
    """
    lines = [f"check_adr_numbers: ADR number already taken on {base_label}."]
    lines += [
        f"  {collision.new_filename}: ADR-{collision.adr_id:03d} is already taken on "
        f"{base_label} ({collision.base_filename}). Next free: ADR-{next_free + offset:03d}."
        for offset, collision in enumerate(collisions)
    ]
    lines.append("  ADR numbers are permanent and never reused (docs/INDEX.md §2).")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PR이 base가 이미 쓴 ADR 번호를 잡았는지 검사한다")
    parser.add_argument(
        "--base", default="origin/dev", help="비교 대상 base ref (기본: origin/dev)"
    )
    parser.add_argument("--head", default="HEAD", help="검사 대상 ref (기본: HEAD)")
    args = parser.parse_args(argv)

    base = adr_ids(decisions_filenames(args.base))
    head = adr_ids(decisions_filenames(args.head))
    collisions = find_collisions(base, head)
    base_label = args.base.removeprefix("origin/")

    if not collisions:
        print(f"check_adr_numbers: no ADR number collision against {base_label} ({len(head)} ADRs)")
        return 0

    print(format_failure(collisions, next_free_id(base, head), base_label))
    return 1


if __name__ == "__main__":
    sys.exit(main())
