"""merge_gate의 판정은 순수 함수다 — 조건 표와 우선순위를 고정한다."""

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_PATH = Path(__file__).resolve().parent.parent / ".github" / "scripts" / "merge_gate.py"
_SPEC = importlib.util.spec_from_file_location("merge_gate", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
merge_gate = importlib.util.module_from_spec(_SPEC)
sys.modules["merge_gate"] = merge_gate
_SPEC.loader.exec_module(merge_gate)


def _facts(**over: object) -> Any:
    base = dict(
        number=1,
        base="dev",
        head_sha="a" * 40,
        draft=False,
        mergeable="MERGEABLE",
        checks=["SUCCESS"],
        unresolved_threads=0,
        body="Closes #7\n\nDocs: 해당 없음\n",
        files=["atrium/core/x.py"],
        issue_numbers=[7],
        issue_labels={7: []},
        issue_bodies={7: "- [x] done"},
    )
    base.update(over)
    return merge_gate.PrFacts(**base)


def test_clean_pr_passes() -> None:
    assert merge_gate.judge(_facts()) is None


def test_main_base_is_rejected_before_anything_else() -> None:
    assert merge_gate.judge(_facts(base="main", draft=True)) == "base-is-main"


def test_decision_paths_need_preapproval() -> None:
    assert merge_gate.judge(_facts(files=["docs/decisions/ADR-002-x.md"])) == "decision-area"
    ok = _facts(files=["docs/decisions/ADR-002-x.md"], issue_labels={7: ["decision-preapproved"]})
    assert merge_gate.judge(ok) is None


def test_zero_checks_is_not_green() -> None:
    assert merge_gate.judge(_facts(checks=[])) == "checks-red"


def test_unchecked_ac_blocks_merge() -> None:
    assert merge_gate.judge(_facts(issue_bodies={7: "- [ ] todo"})) == "ac-unchecked"


def test_gate_codes_are_unique_and_ordered() -> None:
    codes = [c for c, _, _ in merge_gate.GATE_CODES]
    exits = [e for _, e, _ in merge_gate.GATE_CODES]
    assert len(set(codes)) == len(codes) and exits == sorted(exits)


# `gh pr view --json` / `gh issue view --json`이 받는 필드 (gh 2.102.0 `--json` 무인자 출력 스냅샷).
_GH_PR_VIEW_FIELDS = frozenset(
    [
        "additions",
        "assignees",
        "author",
        "autoMergeRequest",
        "baseRefName",
        "baseRefOid",
        "body",
        "changedFiles",
        "closed",
        "closedAt",
        "closingIssuesReferences",
        "comments",
        "commits",
        "createdAt",
        "deletions",
        "files",
        "fullDatabaseId",
        "headRefName",
        "headRefOid",
        "headRepository",
        "headRepositoryOwner",
        "id",
        "isCrossRepository",
        "isDraft",
        "labels",
        "latestReviews",
        "maintainerCanModify",
        "mergeCommit",
        "mergeStateStatus",
        "mergeable",
        "mergedAt",
        "mergedBy",
        "milestone",
        "number",
        "potentialMergeCommit",
        "projectCards",
        "projectItems",
        "reactionGroups",
        "reviewDecision",
        "reviewRequests",
        "reviews",
        "state",
        "statusCheckRollup",
        "title",
        "updatedAt",
        "url",
    ]
)
_GH_ISSUE_VIEW_FIELDS = frozenset(
    [
        "assignees",
        "author",
        "blockedBy",
        "blocking",
        "body",
        "closed",
        "closedAt",
        "closedByPullRequestsReferences",
        "comments",
        "createdAt",
        "id",
        "isPinned",
        "issueType",
        "labels",
        "milestone",
        "number",
        "parent",
        "projectCards",
        "projectItems",
        "reactionGroups",
        "state",
        "stateReason",
        "subIssues",
        "subIssuesSummary",
        "title",
        "updatedAt",
        "url",
    ]
)


def _thread_page(resolved: list[bool], cursor: str | None) -> str:
    threads = {
        "nodes": [{"isResolved": r} for r in resolved],
        "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
    }
    return json.dumps({"data": {"repository": {"pullRequest": {"reviewThreads": threads}}}})


class _FakeGh:
    """gh 호출을 기록하고 합성 응답을 돌려준다 — 네트워크·실데이터 없음."""

    def __init__(
        self,
        thread_pages: list[list[bool]],
        files: list[str] | None = None,
        changed_files: int | None = None,
    ) -> None:
        self.calls: list[list[str]] = []
        self._pages = thread_pages
        self._files = ["atrium/core/x.py"] if files is None else files
        self._changed = len(self._files) if changed_files is None else changed_files

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if args[:2] == ["pr", "view"]:
            pr = {"number": 9, "baseRefName": "dev", "isDraft": False, "mergeable": "MERGEABLE"}
            pr["headRefOid"] = HEAD_SHA
            pr.update(statusCheckRollup=[{"conclusion": "SUCCESS"}], changedFiles=self._changed)
            return json.dumps({**pr, "body": "Closes #7\n\nDocs: 해당 없음\n"})
        if args[:2] == ["api", "--paginate"]:
            return "".join(f"{path}\n" for path in self._files)
        if args[:2] == ["issue", "view"]:
            return json.dumps({"labels": [], "body": "- [x] done"})
        if args[:2] == ["pr", "merge"]:
            return ""
        if args[:2] == ["api", "graphql"]:
            page = sum(1 for a in args if a.startswith("cursor="))
            cursor = f"c{page + 1}" if page + 1 < len(self._pages) else None
            return _thread_page(self._pages[page], cursor)
        raise AssertionError(f"unexpected gh call: {args}")


HEAD_SHA = "b" * 40


def test_the_merge_pins_the_head_the_gate_judged(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-12 internal security audit C11: a push between the check and the merge must not
    land a head the gate never saw."""
    fake = _FakeGh([[]])
    monkeypatch.setattr(merge_gate, "_gh", fake)
    assert merge_gate.main(["9"]) == 0
    merges = [c for c in fake.calls if c[:2] == ["pr", "merge"]]
    assert merges == [["pr", "merge", "9", "--merge", "--match-head-commit", HEAD_SHA]]


def test_a_dry_run_never_merges(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeGh([[]])
    monkeypatch.setattr(merge_gate, "_gh", fake)
    assert merge_gate.main(["9", "--dry-run"]) == 0
    assert not [c for c in fake.calls if c[:2] == ["pr", "merge"]]


@pytest.mark.parametrize(
    "path",
    [
        "ops/deploy/linux/atrium-backup-copy.service.template",
        "ops/release/export-public.sh",
        ".github/scripts/merge_gate.py",
        ".github/workflows/ci.yml",
    ],
)
def test_ops_and_github_changes_need_preapproval(path: str) -> None:
    assert merge_gate.judge(_facts(files=[path])) == "decision-area"
    preapproved = _facts(files=[path], issue_labels={7: ["decision-preapproved"]})
    assert merge_gate.judge(preapproved) is None


def _json_fields(call: list[str]) -> set[str]:
    return set(call[call.index("--json") + 1].split(","))


def test_gh_view_calls_request_only_supported_json_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeGh([[]])
    monkeypatch.setattr(merge_gate, "_gh", fake)
    merge_gate.collect(9)
    views = {tuple(c[:2]): _json_fields(c) for c in fake.calls if "--json" in c}
    assert views[("pr", "view")] <= _GH_PR_VIEW_FIELDS
    assert views[("issue", "view")] <= _GH_ISSUE_VIEW_FIELDS
    assert "reviewThreads" not in views[("pr", "view")]


def test_unresolved_threads_are_counted_across_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeGh([[True, False], [False, True, True]])
    monkeypatch.setattr(merge_gate, "_gh", fake)
    assert merge_gate.count_unresolved_threads(9) == 2
    assert [c[:2] for c in fake.calls] == [["api", "graphql"]] * 2


def test_unresolved_review_thread_blocks_merge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(merge_gate, "_gh", _FakeGh([[True, False]]))
    facts = merge_gate.collect(9)
    assert facts.unresolved_threads == 1
    assert merge_gate.judge(facts) == "reviews-open"


def test_all_threads_resolved_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(merge_gate, "_gh", _FakeGh([[True, True]]))
    assert merge_gate.judge(merge_gate.collect(9)) is None


_REST_PAGE_SIZE = 100


def _many_files(count: int) -> list[str]:
    return [f"atrium/core/f{i:03d}.py" for i in range(count)]


def test_changed_files_come_from_paginated_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeGh([[]], files=_many_files(3))
    monkeypatch.setattr(merge_gate, "_gh", fake)
    merge_gate.collect(9)
    rest = [c for c in fake.calls if c[:2] == ["api", "--paginate"]]
    assert rest and rest[0][2] == "repos/{owner}/{repo}/pulls/9/files"
    assert "files" not in _json_fields(next(c for c in fake.calls if c[:2] == ["pr", "view"]))


def test_decision_file_past_first_hundred_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    files = [*_many_files(_REST_PAGE_SIZE), "docs/decisions/ADR-099-x.md"]
    monkeypatch.setattr(merge_gate, "_gh", _FakeGh([[]], files=files))
    facts = merge_gate.collect(9)
    assert len(facts.files) == _REST_PAGE_SIZE + 1
    assert merge_gate.judge(facts) == "decision-area"


def test_incomplete_file_list_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    files = _many_files(_REST_PAGE_SIZE)
    monkeypatch.setattr(merge_gate, "_gh", _FakeGh([[]], files=files, changed_files=101))
    with pytest.raises(SystemExit, match="불완전"):
        merge_gate.collect(9)
