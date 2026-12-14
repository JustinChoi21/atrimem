# DEV-WORKFLOW — 개발 환경 · Git · 기여 흐름

> **유형**: 운영-런북 · **정본여부**: 정본 · **갱신**: 2026-12-13

이 문서는 `AGENTS.md`의 「Environment and commands」「Git, issues and PRs」 절이 가리키는 정본이다. 사람 기여자와 AI 코딩 세션이
같은 절차를 따른다(영어 요약은 `CONTRIBUTING.md`).

## 개발 환경·명령

- 도구: Python 3.11 · [uv](https://docs.astral.sh/uv/) · `gh` CLI(이슈·PR).
- 의존성: 워크트리를 만든 직후 `uv sync --frozen` 1회. 의존성을 바꾸면 `uv lock` 후 lock 파일을 같은 PR에 넣는다.
  런타임 의존성 추가 규범은 TEST-PLAN §3을 따른다.
- 검증 4종(전부 green이어야 커밋):

  ```bash
  uv run pytest -m "not llm and not real_data" -n auto
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy
  ```

- 문서 전용 변경(`docs/**` · 루트 `.md`)은 축소 게이트 2종:
  `uv run pytest tests/test_no_internal_markers.py tests/test_doc_headers.py`.
- 생성물 동기화: ADR을 더하거나 고치면 `uv run python ops/gen_adr_index.py`. CI가 `--check`로 검사한다.

## Git / 이슈·PR

- **브랜치**: `dev`가 기본 브랜치다. 작업은 `feature/<이슈#>-<슬러그>`를 **최신 `origin/dev`에서** 분기한다.
  설계·문서처럼 이슈가 없는 작업은 `feature/<슬러그>`.
- **워크트리**: 세션마다 별도 워크트리·브랜치를 쓴다(`git worktree add ../atrium-<N> -b feature/<N>-<slug> origin/dev`).
  메인 체크아웃은 `dev`에 둔 채 checkout하지 않는다. 같은 이슈를 두 세션이 동시에 구현하지 않는다.
- **커밋**: conventional commits(영어 제목 · `feat|fix|docs|test|chore|refactor`). 파일을 지정해 add한다(`git add -A` 금지).
- **dev 전진 반영**: `git merge origin/dev`(rebase·force push 금지) 후 영향 범위를 다시 검증한다.
- **PR**: base는 항상 `dev`. 검증 4종이 green이면 초안이 아닌 PR로 연다(머지 게이트는 draft를 거부한다 — §머지 게이트).
  검토와 머지는 메인테이너가 한다(§기여 흐름). 본문에 두 줄이 필수다.
  - `Closes #N`(이슈의 마지막 PR) 또는 `Refs #N`(중간 PR)
  - `Docs: 갱신 | 해당 없음 | 미결 #M`
- **이슈**: 제목 `type(scope): 요약` · 본문 = 배경 / 수용조건(검증 수단이 있는 체크박스) / 범위 밖 / 우선순위.
  선행 이슈는 본문 첫 줄 `Blocked-by: #N`.
- **승격·태그**: `dev → main` PR 머지와 `v*` 태그는 메인테이너(사람)만 한다(RUNBOOK §2).

## 기여 흐름 (이슈 → 머지)

정본 결정은 ADR-018이다.

| 단계 | 누가 | 무엇 |
|---|---|---|
| 1. 이슈 | 기여자 · 메인테이너 | 컨벤션대로 만든다(§Git / 이슈·PR) |
| 2. 구현 | 기여자 | 워크트리 · 구현 · 합성 테스트 · 로컬 실행 확인 · 검증 4종 |
| 3. PR | 기여자 | dev 대상 · 초안 아님 · `Closes #N`/`Refs #N` + `Docs:` 줄 · AC 체크 |
| 4. CI | CI | 시크릿 스캔(gitleaks) · 검증 4종 · 생성물 동기화 · ADR 번호 검사. red면 고쳐 같은 PR에 푸시 |
| 5. 검토 · 머지 | 메인테이너 | diff · AC · CI를 보고 `merge_gate.py`로 머지한다(§머지 게이트). 고칠 것은 PR로 되돌린다 |

- **AI 코딩 세션**도 같은 흐름을 따른다 — 이슈 1건을 PR까지 처리하고, 머지 · 배포 · 운영 데이터 변경은
  하지 않는다. 이슈 범위 밖 판단이 들어갔으면 PR 본문에 `AC 밖 판단`을 적는다(머지 게이트가 exit 4로 멈춘다).
- `dev → main` 승격과 `v*` 태그는 메인테이너(사람)만 한다(RUNBOOK §2).
- 특정 설치의 운영 절차(세션 운영 · 운영 반영 · 운영 확인)는 이 레포에 두지 않는다 — 각 운영자가 따로 관리한다. 일반 운영 절차는 RUNBOOK이다.

## 머지 게이트

dev 머지는 메인테이너가 `python .github/scripts/merge_gate.py <PR#>`로 한다(§기여 흐름 5단계). 게이트는 아래 조건을 기계로 확인한다.

| exit | 의미 | 처리 |
|---|---|---|
| 0 | 통과 — 머지됨 | 이슈 AC·착지 절 확인 |
| 2~5 | 사람 판단 필요 — main 대상 · 결정·불변식 경로 변경 · `AC 밖 판단` 표기 · AC 미완료 | 우회하지 않고 보고 |
| 10~16 | 기계 조건 미달 — base · draft · mergeable · checks · 리뷰 · 이슈 참조 · `Docs:` 줄 | 고친 뒤 다시 호출 |

결정·불변식 경로(`docs/decisions/` · REQUIREMENTS · import 규칙·정책 스캔 테스트 · `ops/` · `.github/`)를 바꾸는 PR은 사람이 머지한다.
참조 이슈에 `decision-preapproved` 라벨이 있으면 예외다 — 메인테이너가 그 변경을 미리 승인했다는 표시다(ADR-018 ④).
게이트는 판정한 head 커밋만 머지한다(`gh pr merge --match-head-commit`) — 판정 뒤에 푸시가 있으면 GitHub가 머지를 거절하니 다시 부른다(ADR-018 Amendment 2026-12-13).

## 코드→문서 동기

- 신뢰·안전 불변식(REQUIREMENTS §1)은 문서가 규범이다. 코드가 다르면 코드 결함이다.
- 그 밖의 기술 상세는 as-built 코드가 정본이다. 코드 변경 PR은 `docs/INDEX.md` §3의 감시 경로로 영향 문서를 찾아
  같은 PR에서 고치거나, 문서에 `[미결]`을 달고 이슈를 남긴다.
- 문서 헤더의 `갱신`은 날짜만 쓴다. 변경 이력은 `git log`·PR 본문 `Docs:` 줄·ADR이 정본이다.

## AI 코딩 세션

- 이슈 1건 = 세션 1개 = PR 1개. 맥락이 길어져 같은 파일을 다시 읽기 시작하면 PR을 열고 인계를 이슈 · PR 코멘트에 남긴 뒤 멈춘다.
- 세션은 푸시와 PR까지만 한다. 이슈 범위 밖에서 결정이 필요한 일은 보고 끝의 질문으로 남긴다.
- 개인 설정 · 메모리는 다른 기기 · 도구로 전달되지 않는다. 세션 간 인계는 이슈 · PR로 한다.

## 클라우드 세션

- 기본은 로컬 세션이다. 클라우드 세션(claude.ai/code · `CLAUDE_CODE_REMOTE=true`)은 사용자가 요청할 때만 연다.
- 환경 설정: claude.ai 환경의 setup script에서 `gh`를 설치하고 자가검증한다. 의존성은 세션을 시작할 때마다 `uv sync --frozen`으로
  맞춘다.
- 제약: 클라우드 세션은 메인 체크아웃에서 바로 분기하고, 배포·운영 호스트 접근은 하지 않는다.

## 개발 팁

- 테스트는 합성 데이터만 쓴다(`tests/`). 실데이터가 필요한 검증은 `real_data` 마커로 분리하고 CI에서 돌리지 않는다.
- 이슈·PR 본문의 꺾쇠 플레이스홀더(`<X>`)는 GitHub가 지울 수 있으니 `{X}`로 쓴다.
