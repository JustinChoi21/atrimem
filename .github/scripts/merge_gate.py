#!/usr/bin/env python3
"""dev 머지 게이트 — 위임 세션의 머지 조건을 기계가 집행한다.

통과 조건(전부): base=dev · draft 아님 · mergeable · checks 1건 이상 전건 success ·
미해결 리뷰 thread 0 · 본문 `Closes #N`/`Refs #N` · 본문 `Docs:` 줄.
거부 조건(하나라도): base=main(승격은 사람 전용) · 결정·불변식 경로 변경(참조 이슈에
`decision-preapproved` 라벨이 있으면 면제) · 본문에 `AC 밖 판단` 표기 · 참조 이슈 AC 미완료.

사유는 사람이 읽는 한 줄(stdout)과 기계가 읽는 exit code 두 벌. 권한 규칙은 `gh pr merge`가 아니라
**이 스크립트 호출만** 허용한다. `--admin`·`--auto`는 쓰지 않는다. stdlib + `gh` CLI만.

실행: python .github/scripts/merge_gate.py <PR#> [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass

DEV_BRANCH = "dev"
PROMOTION_BASE = "main"
MERGE_METHOD = "--merge"
# 사람이 봐야 하는 경로 — 바꾸면 ADR이 따라와야 한다 (ADR-001 ⑥ · ADR-018 Amendment 2026-12-13).
# `ops/`는 배포 · 내보내기 · root로 도는 스크립트, `.github/`는 CI와 이 게이트 자신이다.
DECISION_PATHS = (
    "docs/decisions/",
    "docs/official/REQUIREMENTS.md",
    "tests/test_import_rules.py",
    "tests/test_policy_scan.py",
    "ops/",
    ".github/",
)
PREAPPROVED_LABEL = "decision-preapproved"
GREEN_STATES = frozenset({"SUCCESS", "SKIPPED", "NEUTRAL"})

GATE_CODES: tuple[tuple[str, int, str], ...] = (
    ("base-is-main", 2, "base가 main — 승격·태그는 사람 전용 경로다"),
    ("decision-area", 3, "결정·불변식 영역을 건드린다"),
    ("human-judgment", 4, "AC 밖 판단이 표기돼 있다"),
    ("ac-unchecked", 5, "이슈 AC 체크박스가 남아 있다"),
    ("base-not-dev", 10, f"base가 {DEV_BRANCH}가 아니다"),
    ("draft", 11, "draft PR이다"),
    ("not-mergeable", 12, "mergeable 상태가 아니다"),
    ("checks-red", 13, "checks가 전건 green이 아니다(0건도 거부)"),
    ("reviews-open", 14, "미해결 리뷰 지적이 있다"),
    ("no-issue-ref", 15, "본문에 Closes/Refs 이슈 참조가 없다"),
    ("no-docs-line", 16, "본문에 `Docs:` 줄이 없다"),
)
_ISSUE_REF = re.compile(r"\b(?:Closes|Refs)\s+#(\d+)", re.I)
_DOCS_LINE = re.compile(r"^Docs:\s*\S", re.M)
_JUDGMENT = re.compile(r"AC 밖 판단|deviations:\s*(?!0\b)\S", re.I)
_UNCHECKED = re.compile(r"^\s*- \[ \]", re.M)
# `gh pr view --json`이 아는 필드만 — reviewThreads는 없으므로 GraphQL로 따로 센다.
# files는 앞 100개만 오므로 쓰지 않는다 — 전체 목록은 REST를 페이지 단위로 받는다(#23).
PR_VIEW_FIELDS = (
    "number",
    "baseRefName",
    "headRefOid",
    "isDraft",
    "mergeable",
    "statusCheckRollup",
    "body",
    "changedFiles",
)
ISSUE_VIEW_FIELDS = ("labels", "body")
THREADS_PAGE_SIZE = 100
_THREADS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $first: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: $first, after: $cursor) {
        nodes { isResolved }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
"""


@dataclass(frozen=True)
class PrFacts:
    number: int
    base: str
    head_sha: str
    draft: bool
    mergeable: str
    checks: list[str]
    unresolved_threads: int
    body: str
    files: list[str]
    issue_numbers: list[int]
    issue_labels: dict[int, list[str]]
    issue_bodies: dict[int, str]


def _gh(args: list[str]) -> str:
    done = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"merge_gate: gh {' '.join(args[:3])} failed — {done.stderr.strip()}")
    return done.stdout


def count_unresolved_threads(pr: int) -> int:
    """미해결 리뷰 thread 수 — 현재 repo(`{owner}`/`{repo}`)의 GraphQL을 페이지 단위로 센다."""
    unresolved = 0
    cursor: str | None = None
    while True:
        args = ["api", "graphql", "-F", "owner={owner}", "-F", "name={repo}"]
        args += ["-F", f"number={pr}", "-F", f"first={THREADS_PAGE_SIZE}"]
        args += ["-f", f"query={_THREADS_QUERY}"]
        if cursor is not None:
            args += ["-f", f"cursor={cursor}"]
        data = json.loads(_gh(args))
        threads = data["data"]["repository"]["pullRequest"]["reviewThreads"]
        unresolved += sum(1 for t in threads.get("nodes") or [] if not t.get("isResolved"))
        page = threads["pageInfo"]
        if not page.get("hasNextPage"):
            return unresolved
        cursor = page["endCursor"]


def list_changed_files(pr: int, expected: int) -> list[str]:
    """변경 파일 전체(REST 페이지 순회). 개수가 `changedFiles`와 다르면 거부한다(fail-closed)."""
    endpoint = f"repos/{{owner}}/{{repo}}/pulls/{pr}/files"
    out = _gh(["api", "--paginate", endpoint, "--jq", ".[].filename"])
    files = out.splitlines()
    if len(files) != expected:
        raise SystemExit(
            f"merge_gate: #{pr} 변경 파일 목록이 불완전하다 — {len(files)}/{expected}건, 거부"
        )
    return files


def collect(pr: int) -> PrFacts:
    raw = json.loads(_gh(["pr", "view", str(pr), "--json", ",".join(PR_VIEW_FIELDS)]))
    rollup = raw.get("statusCheckRollup") or []
    checks = [str(c.get("conclusion") or c.get("state") or "").upper() for c in rollup]
    body = raw.get("body") or ""
    issues = sorted({int(n) for n in _ISSUE_REF.findall(body)})
    labels: dict[int, list[str]] = {}
    bodies: dict[int, str] = {}
    for n in issues:
        issue = json.loads(_gh(["issue", "view", str(n), "--json", ",".join(ISSUE_VIEW_FIELDS)]))
        labels[n] = [lb["name"] for lb in issue.get("labels") or []]
        bodies[n] = issue.get("body") or ""
    return PrFacts(
        number=raw["number"],
        base=raw["baseRefName"],
        head_sha=str(raw.get("headRefOid") or ""),
        draft=bool(raw["isDraft"]),
        mergeable=str(raw.get("mergeable") or ""),
        checks=checks,
        unresolved_threads=count_unresolved_threads(pr),
        body=body,
        files=list_changed_files(pr, int(raw["changedFiles"])),
        issue_numbers=issues,
        issue_labels=labels,
        issue_bodies=bodies,
    )


def judge(f: PrFacts) -> str | None:
    """첫 위반 코드를 돌려준다 — GATE_CODES 순서가 우선순위다."""
    preapproved = any(PREAPPROVED_LABEL in f.issue_labels.get(n, []) for n in f.issue_numbers)
    touches_decision = any(p.startswith(DECISION_PATHS) for p in f.files)
    conditions = {
        "base-is-main": f.base == PROMOTION_BASE,
        "decision-area": touches_decision and not preapproved,
        "human-judgment": bool(_JUDGMENT.search(f.body)),
        "ac-unchecked": any(_UNCHECKED.search(f.issue_bodies.get(n, "")) for n in f.issue_numbers),
        "base-not-dev": f.base != DEV_BRANCH,
        "draft": f.draft,
        "not-mergeable": f.mergeable.upper() != "MERGEABLE",
        "checks-red": not f.checks or any(c not in GREEN_STATES for c in f.checks),
        "reviews-open": f.unresolved_threads > 0,
        "no-issue-ref": not f.issue_numbers,
        "no-docs-line": not _DOCS_LINE.search(f.body),
    }
    for code, _, _ in GATE_CODES:
        if conditions[code]:
            return code
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="dev 머지 게이트")
    parser.add_argument("pr", type=int)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    facts = collect(args.pr)
    code = judge(facts)
    if code is not None:
        exit_code, line = next((e, ln) for c, e, ln in GATE_CODES if c == code)
        print(f"merge_gate: #{facts.number} 거부 [{code}] — {line}")
        return exit_code
    if args.dry_run:
        print(f"merge_gate: #{facts.number} 통과 (dry-run — 머지하지 않음)")
        return 0
    if not facts.head_sha:
        raise SystemExit(f"merge_gate: #{facts.number} head 커밋을 모른다 — 거부")
    # 판정한 head만 머지한다 — 그 사이에 푸시가 있으면 GitHub가 머지를 거절한다
    _gh(["pr", "merge", str(facts.number), MERGE_METHOD, "--match-head-commit", facts.head_sha])
    print(f"merge_gate: #{facts.number} 머지 완료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
