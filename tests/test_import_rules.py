"""모듈 의존 방향을 AST로 강제한다 (ADR-001 — 이 키트의 레이어 규칙).

레이어(하향 의존만) — 제품 코드는 모두 `atrium` 패키지 아래다(ADR-017 ⑦ · #144):
  L0 atrium/core/contracts  (stdlib만 — 데이터 계약·Protocol·dataclass)
  L1 atrium/core/*          (→ atrium.core.contracts + 자기 패키지)
     atrium/core/domain     (→ + atrium.core.registry)  — ADR-001 Amendment 2026-11-18
     atrium/core/service    (→ + atrium.core.registry · atrium.core.domain · atrium.core.store)
                            — 쓰기 함수가 엔진을 조립한다
  L2 atrium/app/            (→ atrium.core.* + atrium.app.*)  — 조립은 atrium/app/wiring.py 한 곳
  L3 atrium/cli/            (→ atrium.core.* + atrium.app.*)  — 운영 CLI
  L3 ops/                   (→ atrium.*)  — 개발 스크립트 · `python -m ops.atrium` shim
  tests/ 는 검사 대상이 아니다.

제3자 라이브러리는 명시 허용 지점(THIRD_PARTY_ALLOWED)에만 import한다 — 어댑터 경계를
한 파일로 모아 교체·스텁이 쉽게 한다. import-linter 대신 stdlib ast를 쓰는 이유는
의존성 최소화다. 레이어를 늘릴 때는 INTERNAL_ALLOWED 표를 고치고 그 PR에 ADR을 단다.
"""

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOTS = ["atrium", "ops"]

# 패키지 프리픽스 → 허용되는 프로젝트 내부 import 프리픽스 (가장 긴 프리픽스 일치가 규범)
INTERNAL_ALLOWED: dict[str, tuple[str, ...]] = {
    "atrium.core": ("atrium.core.contracts",),
    "atrium.core.contracts": ("atrium.core.contracts",),
    "atrium.core.domain": ("atrium.core.contracts", "atrium.core.registry"),
    "atrium.core.service": (
        "atrium.core.contracts",
        "atrium.core.registry",
        "atrium.core.domain",
        "atrium.core.store",
    ),
    "atrium.app": ("atrium.core.", "atrium.app."),
    "atrium.cli": ("atrium.core.", "atrium.app.", "atrium.cli."),
    "ops": ("atrium.",),
}

# 제3자 top-level 모듈 → 그 모듈을 import해도 되는 파일(상대 경로) 집합.
# 비어 있는 프로젝트 초기에는 표가 작다 — 라이브러리를 들일 때 여기 한 줄을 더한다.
THIRD_PARTY_ALLOWED: dict[str, tuple[str, ...]] = {
    # 콘솔 웹(ADR-007 · ARCHITECTURE §9). python-multipart는 starlette가 쓴다(직접 import 없음).
    "starlette": ("atrium/app/web/server.py", "atrium/app/mcp/server.py"),
    "uvicorn": ("atrium/app/web/server.py",),
    "jinja2": ("atrium/app/web/templates.py",),
    # MCP 서버(ADR-010 ① · ARCHITECTURE §9) — SDK · 그 타입 패키지 · SDK 인증 미들웨어용 starlette.
    "mcp": ("atrium/app/mcp/server.py",),
    "mcp_types": ("atrium/app/mcp/server.py",),
}
# stdlib 외 모듈을 찾기 위한 간이 판정 — 표준 모듈명은 sys.stdlib_module_names.
import sys  # noqa: E402

STDLIB = set(sys.stdlib_module_names)


def _module_name(path: Path) -> str:
    rel = path.relative_to(REPO_ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports(path: Path) -> list[tuple[str, int]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.module, node.lineno))
    return found


def _rule_for(module: str) -> tuple[str, ...] | None:
    best = None
    for prefix, allowed in INTERNAL_ALLOWED.items():
        matches = module == prefix or module.startswith(prefix + ".")
        if matches and (best is None or len(prefix) > len(best[0])):
            best = (prefix, allowed)
    return best[1] if best else None


def _package(module: str) -> str:
    """자기 패키지의 단위 — core는 `atrium.core.<패키지>`, app·cli는 `atrium.<패키지>`,
    ops는 최상위."""
    parts = module.split(".")
    if parts[0] != "atrium":
        return parts[0]
    return ".".join(parts[:3]) if parts[1:2] == ["core"] else ".".join(parts[:2])


def _is_allowed(module: str, name: str) -> bool:
    """`module`이 프로젝트 내부 모듈 `name`을 import해도 되는가."""
    allowed = _rule_for(module)
    if allowed is None or module.startswith(name):
        return True
    return name.startswith(tuple(allowed)) or _package(module) == _package(name)


def _source_files() -> list[Path]:
    files: list[Path] = []
    for root in SOURCE_ROOTS:
        files.extend(sorted((REPO_ROOT / root).rglob("*.py")))
    return files


def test_internal_imports_follow_the_layer_table() -> None:
    violations: list[str] = []
    for path in _source_files():
        module = _module_name(path)
        for name, lineno in _imports(path):
            if name.split(".")[0] in SOURCE_ROOTS and not _is_allowed(module, name):
                violations.append(f"{path.relative_to(REPO_ROOT)}:{lineno} imports {name}")
    assert not violations, "의존 방향 위반 — INTERNAL_ALLOWED 표를 보라:\n" + "\n".join(violations)


def test_third_party_imports_only_at_adapter_files() -> None:
    violations: list[str] = []
    for path in _source_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        for name, lineno in _imports(path):
            top = name.split(".")[0]
            if top in STDLIB or top in SOURCE_ROOTS:
                continue
            allowed_files = THIRD_PARTY_ALLOWED.get(top)
            if allowed_files is None or rel not in allowed_files:
                violations.append(f"{rel}:{lineno} imports third-party '{top}'")
    assert not violations, (
        "제3자 import는 THIRD_PARTY_ALLOWED에 등재한 어댑터 파일에서만:\n" + "\n".join(violations)
    )


def test_core_packages_import_only_contracts_their_own_package_and_listed_layers() -> None:
    assert _is_allowed("atrium.core.store.backup", "atrium.core.store.snapshot")
    assert _is_allowed("atrium.core.registry.loader", "atrium.core.contracts.ids")
    assert not _is_allowed("atrium.core.store.backup", "atrium.core.config.datafolder")
    assert not _is_allowed("atrium.core.registry.loader", "atrium.core.store.connection")
    assert _is_allowed("atrium.core.service.apply", "atrium.core.registry")
    assert _is_allowed("atrium.core.service.apply", "atrium.core.store.connection")
    assert _is_allowed("atrium.core.domain.actions", "atrium.core.registry.model")
    assert not _is_allowed("atrium.core.domain.actions", "atrium.core.store.connection")
    assert not _is_allowed("atrium.core.registry.model", "atrium.core.service")
    assert _is_allowed("atrium.app.wiring", "atrium.core.registry")
    assert not _is_allowed("atrium.core.registry.model", "atrium.app.wiring")


def test_the_cli_sits_above_app_and_core_and_nothing_below_imports_it() -> None:
    assert _is_allowed("atrium.cli.main", "atrium.app.wiring")
    assert _is_allowed("atrium.cli.lint", "atrium.core.store.page_audit")
    assert _is_allowed("atrium.cli.imports", "atrium.cli.users")
    assert not _is_allowed("atrium.app.wiring", "atrium.cli.main")
    assert not _is_allowed("atrium.core.service.service", "atrium.cli.users")
    assert _is_allowed("ops.atrium", "atrium.cli.main")  # the old entry point's shim (#144)


# 확장 발견(#146 · ADR-017 보완): entry point를 읽는 곳은 조립점 하나다.
# 그룹 이름 문자열은 계약 파일에만 둔다.
ENTRY_POINT_READER = "atrium/app/wiring.py"
EXTENSION_CONTRACT = "atrium/core/contracts/extension.py"


def _names_entry_points(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        return any(alias.name == "entry_points" for alias in node.names)
    return (isinstance(node, ast.Name) and node.id == "entry_points") or (
        isinstance(node, ast.Attribute) and node.attr == "entry_points"
    )


def _entry_point_uses(path: Path) -> list[tuple[str, int]]:
    """`entry_points`(이름 · 속성 · import)와 그룹 문자열 `atrium.extensions`가 나오는 곳."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if _names_entry_points(node):
            found.append(("entry_points", getattr(node, "lineno", 0)))
        elif isinstance(node, ast.Constant) and node.value == "atrium.extensions":
            found.append(("'atrium.extensions'", node.lineno))
    return found


def test_only_the_wiring_reads_extension_entry_points() -> None:
    violations: list[str] = []
    for path in _source_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        for what, lineno in _entry_point_uses(path):
            allowed = ENTRY_POINT_READER if what == "entry_points" else EXTENSION_CONTRACT
            if rel != allowed:
                violations.append(f"{rel}:{lineno} uses {what}")
    assert not violations, f"entry point은 {ENTRY_POINT_READER}에서만 읽는다:\n" + "\n".join(
        violations
    )
    assert _entry_point_uses(REPO_ROOT / ENTRY_POINT_READER)  # the rule still finds the reader
