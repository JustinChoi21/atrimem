"""구조적 부재(structural absence) 정책을 CI 정적 스캔으로 강제한다 (ADR-004).

원형은 이전 프로젝트의 never-send 스캔이다 — "하지 않기로 한 능력은 코드에 존재하지 않는다"를
① 금지 토큰 substring 매칭 ② AST 속성/함수명 스캔의 2레이어로 잡는다. 정책에 따라 허용 파일을 두면
그 파일에서는 그 정책의 토큰·이름만 면제한다(다른 정책은 그대로 검사).

정책 목록의 정본은 `docs/official/REQUIREMENTS.md` §1.1 표다. 아래 표는 REQ id별로 그 표와
1:1이며, `test_policy_table_matches_requirements`가 두 곳의 어긋남을 잡는다.

주석·독스트링도 매칭된다 — 정책을 언급할 때는 토큰이 아니라 "ADR-004"로 인용한다.
"""

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCANNED_DIRS = ["atrium", "ops"]
REQUIREMENTS_PATH = REPO_ROOT / "docs" / "official" / "REQUIREMENTS.md"

# REQ id → 금지 토큰. REQ-002 = 서버의 LLM 호출 부재 · REQ-004 = 삭제 코드의 위치 제한.
POLICY_TOKENS: dict[str, list[str]] = {
    "REQ-002": [
        "anthropic",
        "openai",
        "generativelanguage",
        "aiplatform",
        "google.genai",
        "litellm",
        "bedrock-runtime",
    ],
    "REQ-004": [
        "os.remove",
        "DELETE FROM",
        "DROP TABLE",
        "UPDATE commit",
        "def delete_",
        '"delete_',
        "'delete_",
    ],
}
# REQ id → 금지 이름(AST 속성 접근 · 함수 정의).
POLICY_CALL_NAMES: dict[str, set[str]] = {
    "REQ-004": {"unlink", "rmtree", "rmdir", "truncate"},
}
# REQ id → 그 정책의 토큰·이름을 면제하는 파일(repo 상대 경로).
POLICY_ALLOWED_FILES: dict[str, set[str]] = {
    "REQ-004": {"atrium/core/store/purge.py", "atrium/core/store/housekeeping.py"},
}

_DOT_JUNCTION = re.compile(r"\s*\.\s*")
_POLICY_SECTION = re.compile(r"^### §1\.1 .*?(?=^## |\Z)", re.MULTILINE | re.DOTALL)
_POLICY_ROW = re.compile(r"^\| (REQ-\d{3}) \| (.*?) \| (.*?) \| (.*?) \|$", re.MULTILINE)
_BACKTICKED = re.compile(r"`([^`]+)`")

Policy = tuple[list[str], set[str], set[str]]


def _token_hits(text: str, exempt: frozenset[str] = frozenset()) -> list[str]:
    normalized = _DOT_JUNCTION.sub(".", text)
    return [
        token
        for req, tokens in POLICY_TOKENS.items()
        if req not in exempt
        for token in tokens
        if token in normalized
    ]


def _ast_hits(text: str, exempt: frozenset[str] = frozenset()) -> list[str]:
    names: set[str] = set()
    for req, req_names in POLICY_CALL_NAMES.items():
        if req not in exempt:
            names |= req_names
    hits: list[str] = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Attribute) and node.attr in names:
            hits.append(f"attribute '.{node.attr}' (line {node.lineno})")
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name in names:
            hits.append(f"function def '{node.name}' (line {node.lineno})")
    return hits


def _exempt_policies(relative_path: str) -> frozenset[str]:
    return frozenset(req for req, files in POLICY_ALLOWED_FILES.items() if relative_path in files)


def _sources() -> list[Path]:
    files: list[Path] = []
    for d in SCANNED_DIRS:
        files.extend(sorted((REPO_ROOT / d).rglob("*.py")))
    return files


def _documented_policy() -> dict[str, Policy]:
    text = REQUIREMENTS_PATH.read_text(encoding="utf-8")
    section = _POLICY_SECTION.search(text)
    assert section is not None, "REQUIREMENTS §1.1 구조적 부재 정책 표가 없다"
    table: dict[str, Policy] = {}
    for req_id, tokens, names, allowed in _POLICY_ROW.findall(section.group(0)):
        table[req_id] = (
            _BACKTICKED.findall(tokens),
            set(_BACKTICKED.findall(names)),
            set(_BACKTICKED.findall(allowed)),
        )
    return table


def test_forbidden_capabilities_are_structurally_absent() -> None:
    findings: list[str] = []
    for path in _sources():
        relative = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        exempt = _exempt_policies(relative)
        for hit in _token_hits(text, exempt) + _ast_hits(text, exempt):
            findings.append(f"{relative}: {hit}")
    assert not findings, "정책 위반(구조적 부재 깨짐):\n" + "\n".join(findings)


def test_policy_table_matches_requirements() -> None:
    requirement_ids = POLICY_TOKENS.keys() | POLICY_CALL_NAMES.keys() | POLICY_ALLOWED_FILES.keys()
    in_code = {
        req: (
            POLICY_TOKENS.get(req, []),
            POLICY_CALL_NAMES.get(req, set()),
            POLICY_ALLOWED_FILES.get(req, set()),
        )
        for req in requirement_ids
    }
    assert _documented_policy() == in_code, (
        "REQUIREMENTS §1.1 표와 POLICY_TOKENS · POLICY_CALL_NAMES · POLICY_ALLOWED_FILES가 다르다"
        " — 둘을 함께 고친다"
    )


def test_dot_spacing_does_not_hide_a_forbidden_token() -> None:
    assert _token_hits("import os\nos . remove(path)\n") == ["os.remove"]


def test_attribute_access_to_a_forbidden_name_is_caught() -> None:
    assert _ast_hits("path.unlink()\n") == ["attribute '.unlink' (line 1)"]


def test_allowed_file_is_exempt_only_from_its_own_policy() -> None:
    exempt = _exempt_policies("atrium/core/store/purge.py")
    assert _token_hits("sql = 'DELETE FROM tasks'\n", exempt) == []
    assert _ast_hits("path.unlink()\n", exempt) == []
    assert _token_hits("import openai\n", exempt) == ["openai"]


def test_other_files_are_not_exempt() -> None:
    assert _exempt_policies("atrium/core/service/apply.py") == frozenset()
