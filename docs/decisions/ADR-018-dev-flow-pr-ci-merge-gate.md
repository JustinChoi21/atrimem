> 요약: 기여는 이슈 → 최신 dev에서 브랜치 → 검증 4종 → dev 대상 PR(초안 아님) → CI 순서로 가고, dev 머지는 메인테이너가 `merge_gate.py`로만 한다. 결정 · 불변식 경로를 바꾸는 PR은 사람이 보거나 이슈에 `decision-preapproved` 라벨이 있어야 하고, dev→main 승격과 태그는 메인테이너만 한다.

## ADR-018: 개발 흐름 — 브랜치 → PR → CI → 메인테이너가 머지 게이트로 머지

> **유형**: 결정-로그 · **정본여부**: 정본 · **갱신**: 2026-12-13

Status: Accepted · Date: 2026-11-23

### Context

사람과 AI 코딩 세션이 같은 레포에 기여한다. 머지 조건을 사람의 기억에 맡기면 빠지는 것이 생기므로 기계가 집행할 조건과 사람이 볼
조건을 나눈다(ADR-001 ⑤ · ⑥). 이 ADR은 옛 ADR-015의 기술 부분(브랜치 · PR · CI · 머지 게이트)을 공개용으로 다시 쓴 것이다(#79).
메인테이너의 내부 운영 절차(세션 운영 · 운영 반영)는 이 레포 밖에 둔다.

### Decision

① **브랜치**: 작업은 `feature/<이슈#>-<슬러그>`를 최신 `origin/dev`에서 분기한다. 세션마다 별도 워크트리 · 브랜치를 쓰고, 같은 이슈를 두
   세션이 동시에 구현하지 않는다.
② **PR**: base는 항상 `dev`. 검증 4종(DEV-WORKFLOW)이 green이면 초안이 아닌 PR로 연다. 본문에 `Closes #N` 또는 `Refs #N`과 `Docs:` 1줄이
   필수다. 이슈의 범위 밖 판단이 들어갔으면 본문에 `AC 밖 판단`을 적는다.
③ **머지 게이트**: dev 머지는 메인테이너가 `python .github/scripts/merge_gate.py <PR#>`로만 한다. 기계 조건(base · draft · mergeable ·
   checks · 리뷰 · 이슈 참조 · `Docs:` 줄)이 미달이면 고친 뒤 다시 부르고, 사람 판단 조건(main 대상 · 결정 · 불변식 경로 변경 ·
   `AC 밖 판단` · AC 미완료)이면 우회하지 않는다.
④ **결정 · 불변식 경로**(`docs/decisions/` · REQUIREMENTS · import 규칙 · 정책 스캔 테스트 · CI 설정)를 바꾸는 PR은 사람이 머지한다. 참조
   이슈에 `decision-preapproved` 라벨이 있으면 예외다 — 메인테이너가 그 변경을 미리 승인했다는 표시다.
⑤ **AI 코딩 세션**도 같은 흐름을 따른다. 이슈 1건을 PR까지 처리하고(`dev-session` 스킬), 머지 · 배포 · 운영 데이터 변경은 하지 않는다.
⑥ **바뀌지 않는 것**: `dev → main` 승격과 `v*` 태그는 메인테이너(사람)만 한다(RUNBOOK §2). 각 설치에 반영하는 일은 그
   설치의 운영자가 RUNBOOK대로 한다.

### Rationale

머지의 안전은 클릭이 아니라 기계 조건(검증 4종 · CI · `merge_gate.py` · ADR 번호 검사)과 메인테이너의 검토가 맡는다. 결정 문서와 불변식은
되돌리기 어려운 변경이라 사람의 판단 또는 사전 승인 표시가 있어야 지나간다.

### Amendment 2026-12-13 — 판정한 head만 머지 · `ops/`와 `.github/`도 결정 경로 (#265)

2026-12-12 내부 보안 점검 C11.

- 게이트는 판정할 때 읽은 PR head 커밋(`headRefOid`)으로 `gh pr merge --match-head-commit <sha>`를 부른다. 판정과 머지 사이에 누가 푸시하면
  GitHub가 머지를 거절하므로, 게이트가 보지 않은 커밋이 들어가지 않는다. head를 모르면 머지하지 않는다.
- ④의 결정 · 불변식 경로에 `ops/`(배포 파일 · 공개 내보내기 · root로 도는 스크립트 · 생성기)와 `.github/` 전체(CI 설정 · 다른 워크플로 ·
  이 게이트 스크립트 자신)를 더한다. 이런 변경은 사람이 보거나 이슈가 `decision-preapproved`여야 한다.
- 이 레포 안의 코드로 할 수 없는 것 — 에이전트 권한 설정(`.claude/settings.json`)과 `dev`의 GitHub 브랜치 보호 · 규칙 — 은 메인테이너가
  따로 정한다.

Affects: docs/official/DEV-WORKFLOW.md · AGENTS.md · .claude/skills/(issue-create · issue-work · dev-session) · .github/scripts/merge_gate.py
