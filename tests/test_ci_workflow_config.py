"""CI 워크플로우의 과금·게이트 불변식을 고정한다.

① 검증 전체는 `verify` 한 잡이다 — 잡 과금은 잡별 분 단위 올림이라 잡 수가 곧 최소 청구분이다.
② `timeout-minutes`가 있다 — 기본 360분은 행 걸린 실행 1건이 무료 한도의 12%를 태운다.
③ concurrency 그룹 키는 PR 번호 또는 커밋 SHA다 — PR 연속 푸시는 취소, 보호 브랜치 push는 취소 불가.
④ 루트 `.python-version`과 CI의 `python-version`이 같다 — 로컬과 CI가 같은 인터프리터에서 돈다.
⑤ 워크플로의 `uses:`는 모두 커밋 SHA로 고정한다 — 옮겨진 태그가 도는 코드를 못 바꾼다(#200).
⑥ 시크릿 스캔(gitleaks)은 고정 버전을 체크섬으로 확인해 깔고, 문서 전용 실행에서도 돈다(#200).
PyYAML 없이 리터럴 텍스트 검사로 충분하다(의존성을 늘리지 않는다).
"""

import re
import subprocess
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
CI = (WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8")
PYTHON_PIN = (REPO_ROOT / ".python-version").read_text(encoding="utf-8").strip()


def test_verification_is_a_single_job() -> None:
    jobs_block = CI.split("\njobs:\n", 1)[1]
    jobs = re.findall(r"^  ([a-z][a-z0-9-]*):\n", jobs_block, flags=re.M)
    assert jobs == ["verify"], jobs


def test_job_has_an_explicit_timeout() -> None:
    assert re.search(r"^    timeout-minutes: \d+", CI, flags=re.M)


def test_concurrency_group_cancels_only_pull_requests() -> None:
    assert "group: ci-${{ github.event.pull_request.number || github.sha }}" in CI
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in CI


def test_ci_python_matches_the_local_pin() -> None:
    versions = set(re.findall(r'python-version: "([^"]+)"', CI))
    assert versions == {PYTHON_PIN}, (versions, PYTHON_PIN)


USES_LINE = re.compile(r"^\s*(?:-\s+)?uses:\s*(\S+)", flags=re.M)
PINNED_ACTION = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def test_every_action_is_pinned_to_a_commit_sha() -> None:
    unpinned = []
    for workflow in sorted(WORKFLOWS_DIR.glob("*.y*ml")):
        for ref in USES_LINE.findall(workflow.read_text(encoding="utf-8")):
            if not ref.startswith("./") and not PINNED_ACTION.match(ref):
                unpinned.append(f"{workflow.name}: {ref}")
    assert not unpinned, unpinned


def test_the_pin_rule_rejects_a_tag_and_accepts_a_sha() -> None:
    assert not PINNED_ACTION.match("actions/checkout@v4")
    assert PINNED_ACTION.match("actions/checkout@" + "0" * 40)


def test_secret_scan_runs_a_checksummed_gitleaks_on_every_run() -> None:
    install = CI.split("- name: Install gitleaks", 1)[1].split("- name:", 1)[0]
    assert re.search(r'GITLEAKS_VERSION: "\d+\.\d+\.\d+"', install)
    assert re.search(r'GITLEAKS_SHA256: "[0-9a-f]{64}"', install)
    assert "sha256sum -c -" in install
    scan = CI.split("- name: Scan for secrets", 1)[1].split("\n      - ", 1)[0]
    assert "if:" not in scan.split("run:", 1)[0]  # no condition — docs-only runs scan too
    assert "--redact" in scan and "--exit-code 1" in scan
    assert "fetch-depth: 0" in CI  # the commit range needs the history


def test_the_secret_scan_allowlist_holds_only_synthetic_values_from_tests() -> None:
    config = tomllib.loads((REPO_ROOT / ".gitleaks.toml").read_text(encoding="utf-8"))
    assert config["extend"] == {"useDefault": True}
    (allowlist,) = config["allowlists"]
    assert set(allowlist) == {"description", "regexes"}  # no path or rule exemptions
    for value in allowlist["regexes"]:
        hits = subprocess.run(
            ["git", "grep", "-l", "-F", value],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.split()
        hits = [path for path in hits if path != ".gitleaks.toml"]
        assert hits and all(path.startswith("tests/") for path in hits), (value, hits)
