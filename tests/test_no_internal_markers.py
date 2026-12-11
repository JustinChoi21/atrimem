"""공유 가능한 문서 표면에 내부 전용 마커·민감 패턴이 없음을 강제한다.

이 repo의 문서는 공개된다. 내부 메모 마커(`[내부]` · `_INTERNAL_`)와
개인 식별번호 모양 패턴은 어떤 문서 표면(docs/**·루트 .md)에도 있으면 안 된다. 마커 리터럴은
조각 결합으로 구성해 이 파일이 grep 류 검사의 오탐 시드가 되지 않게 한다.
"""

import re
import subprocess
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent
INTERNAL_TAG = "[" + "내부" + "]"
INTERNAL_PREFIX = "_INTERNAL" + "_"
# 프로젝트의 민감 식별자 모양을 여기 더한다 (예: SSN 모양 \d{3}-\d{2}-\d{4}).
SENSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),)
ALLOWLIST: dict[str, frozenset[str]] = {}  # path(POSIX) -> 합성임을 확인한 매치 문자열
_DOC_SUFFIXES = frozenset({".md", ".html"})


def _tracked_docs() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, check=True, capture_output=True, text=True
    ).stdout
    docs = []
    for rel in out.split():
        suffix = PurePosixPath(rel).suffix.lower()
        in_docs = rel.startswith("docs/") and suffix in _DOC_SUFFIXES
        at_root = "/" not in rel and suffix == ".md"
        if in_docs or at_root:
            docs.append(rel)
    return docs


def test_shared_doc_surfaces_carry_no_internal_markers() -> None:
    findings: list[str] = []
    for rel in _tracked_docs():
        text = (REPO_ROOT / rel).read_text(encoding="utf-8", errors="replace")
        for marker in (INTERNAL_TAG, INTERNAL_PREFIX):
            if marker in text:
                findings.append(f"{rel}: marker {marker!r}")
        for pattern in SENSITIVE_PATTERNS:
            for m in pattern.findall(text):
                if m not in ALLOWLIST.get(rel, frozenset()):
                    findings.append(f"{rel}: pattern {m!r}")
    assert not findings, "공유 문서 표면의 내부 마커·민감 패턴:\n" + "\n".join(findings)
