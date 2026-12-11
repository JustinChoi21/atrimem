"""affected_tests — 바뀐 파일이 영향을 주는 테스트 파일만 고른다 (변경 영향 기반 선택 실행).

PR에서는 이 출력만 돌리고 dev push에서는 전량을 돈다. 판정은 stdlib `ast` import 그래프다:
바뀐 소스 모듈을 (전이적으로) import하는 테스트 파일이 대상이다. 안전 쪽으로 떨어진다 —
공용 파일(GLOBAL_PATHS) 변경 · 변경 목록 없음 · 선택 결과 0건이면 `ALL`을 출력해 호출자가
전량을 돌리게 한다. 동적 import·템플릿·픽스처 데이터는 그래프에 안 잡히므로 그런 디렉토리는
GLOBAL_PATHS 또는 PATH_RULES에 등재한다.

실행: python ops/affected_tests.py --base origin/dev [--head HEAD]
      python ops/affected_tests.py --changed-file <목록 파일>
출력: 공백으로 구분한 테스트 파일 경로, 또는 `ALL`.
"""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOTS = ("atrium", "ops")
TESTS_ROOT = "tests"
# 이 경로가 바뀌면 영향 범위를 특정할 수 없다 — 전량.
GLOBAL_PATHS = (
    "tests/conftest.py",
    "tests/fixtures/",
    "pyproject.toml",
    "uv.lock",
    ".github/workflows/",
    "atrium/core/contracts/",
)
# import 그래프 밖의 의존: 접두 일치하는 변경은 오른쪽 테스트 디렉토리 전부를 고른다.
PATH_RULES: dict[str, str] = {
    # "atrium/app/web/templates/": "tests/",
}


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(REPO_ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return set()
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return {name for name in found if name.split(".")[0] in SOURCE_ROOTS}


def _py_files(roots: Iterable[str]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        files.extend(sorted((REPO_ROOT / root).rglob("*.py")))
    return files


def build_reverse_graph() -> dict[str, set[str]]:
    """모듈 → 그 모듈을 직접 import하는 모듈 집합 (테스트 포함)."""
    reverse: dict[str, set[str]] = defaultdict(set)
    for path in _py_files((*SOURCE_ROOTS, TESTS_ROOT)):
        importer = _module_name(path)
        for name in _imports(path):
            reverse[name].add(importer)
    return reverse


def affected_modules(changed: set[str], reverse: dict[str, set[str]]) -> set[str]:
    """바뀐 모듈에서 역방향으로 닿는 모든 모듈 (전이 폐쇄). 상위 패키지 import도 따라간다."""
    seen: set[str] = set()
    stack = list(changed)
    while stack:
        module = stack.pop()
        if module in seen:
            continue
        seen.add(module)
        # `import atrium.core.store`로 가져온 쪽은 atrium.core.store.backup 변경에도 영향받는다
        for key, importers in reverse.items():
            if module == key or module.startswith(key + "."):
                stack.extend(importers)
    return seen


def select(changed_files: list[str]) -> list[str] | None:
    """영향 받는 테스트 파일 목록, 전량이면 None."""
    if not changed_files:
        return None
    if any(f.startswith(GLOBAL_PATHS) for f in changed_files):
        return None
    reverse = build_reverse_graph()
    changed_modules = {
        _module_name(REPO_ROOT / f)
        for f in changed_files
        if f.endswith(".py") and f.split("/")[0] in (*SOURCE_ROOTS, TESTS_ROOT)
    }
    affected = affected_modules(changed_modules, reverse)
    tests = {
        m.replace(".", "/") + ".py"
        for m in affected
        if m.startswith(TESTS_ROOT + ".") and Path(m.split(".")[-1]).name.startswith("test_")
    }
    for prefix, test_dir in PATH_RULES.items():
        if any(f.startswith(prefix) for f in changed_files):
            rule_tests = (REPO_ROOT / test_dir).rglob("test_*.py")
            tests.update(p.relative_to(REPO_ROOT).as_posix() for p in rule_tests)
    # 바뀐 파일 중 그래프로 설명되지 않는 것(.py가 아니거나 규칙 밖)이 있으면 전량
    explained = {f for f in changed_files if f.endswith(".py")} | {
        f for f in changed_files for prefix in PATH_RULES if f.startswith(prefix)
    }
    if explained != set(changed_files):
        return None
    return sorted(tests) or None


def _changed_from_git(base: str, head: str) -> list[str]:
    done = subprocess.run(
        ["git", "diff", "--name-only", base, head], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        return []
    return [line.strip() for line in done.stdout.splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="바뀐 파일이 영향을 주는 테스트 파일만 고른다")
    parser.add_argument("--base", default="origin/dev")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--changed-file", help="변경 파일 목록(줄 단위) — git 대신 읽는다")
    args = parser.parse_args(argv)
    if args.changed_file:
        lines = Path(args.changed_file).read_text().splitlines()
        changed = [ln.strip() for ln in lines if ln.strip()]
    else:
        changed = _changed_from_git(args.base, args.head)
    selected = select(changed)
    print("ALL" if selected is None else " ".join(selected))
    return 0


if __name__ == "__main__":
    sys.exit(main())
