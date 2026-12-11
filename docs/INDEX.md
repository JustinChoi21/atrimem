# INDEX — 문서 맵 · ID 체계

> **유형**: 작업-관리 · **정본여부**: 정본 · **갱신**: 2026-12-11

> 이 repo 문서의 **단일 진입점**. 정본 = 아래 §1이 등재한 `docs/official/` 세트 + `docs/decisions/`(ADR).
> **새 `.md`를 만들기 전 이 맵을 확인한다** — 기존 문서의 절로 들어갈 수 있으면 절 추가, 아니면 여기 등재 후 생성.

## §1 문서 맵

| 파일 | 무엇 | ID prefix |
|---|---|---|
| `OVERVIEW.md` | 영어 독자용 한 쪽 개요 — 무엇인지 · 구조 · 한국어 문서 위치(참고 · 정본은 아래 문서) | — |
| `images/` | README 화면 캡처 — 데모 데이터(`ops/demo/seed`)만 | — |
| `official/PRD.md` | 제품 개요 — 문제·목표·시나리오·비목표·성공지표 | — |
| `official/REQUIREMENTS.md` | §1 신뢰·안전 불변식(REQ-001~ · 문서가 규범) · §2 기능 요구 · 요구↔이슈 매핑 | REQ |
| `official/ARCHITECTURE.md` | 시스템 경계 · 모듈 레이어 · 데이터 폴더 · 데이터 모델(타입 레지스트리·엔티티·관계·변경 기록·ID 규칙) · 쓰기 경로 · 동작 카탈로그·등급 · 인증(서비스 토큰 포함) · 설정 패키지 · 외부 의존 | — |
| `official/SCREENS.md` | 콘솔 사이드바·셸 · Home(기본 스킨)·Review · 공통 화면 · 타입별 화면 구성·동작·빈 상태 · MCP 도구 목록(레지스트리의 투영) | SCR |
| `official/INFRA.md` | 환경 3분리(LOCAL/TEST/PROD) · 배포 채널 · 자원 인벤토리 · 비용 기준선 | — |
| `official/TEST-PLAN.md` | 검증 게이트 · 마커 · CI·공급망 규범 · 수동 런시트(TC-###) | TC |
| `official/CODING-GUIDELINES.md` | 모듈 경계·의존 규칙 · 레포 레이아웃 · 코딩 원칙 | — |
| `official/DEV-WORKFLOW.md` | 개발 환경·명령 · Git/이슈·PR · 기여 흐름 · 머지 게이트 · AI 코딩 세션 · 클라우드 세션 · 개발 팁 | — |
| `official/RUNBOOK.md` | 운영·배포·복구 절차 · 릴리스 실적 원장 | — |
| `official/GLOSSARY.md` | 용어 · 약어 레지스트리 · 정본값↔구값 레지스트리 | — |
| `decisions/` | 아키텍처 결정 — ADR당 1파일, 인덱스 = `decisions/README.md`(생성물 — 손으로 고치지 않는다) | ADR |
| `derived/` | 문서 대시보드 — 정본 문서와 as-built의 시각 투영(참고 문서 · 결정의 정본은 ADR · REQ). 허브 = `derived/index.html` · 페이지 목록 = `derived/assets/nav.js` · 규칙 = `derived/README.md` · `drafts/`는 커밋 금지 | — |

## §2 ID 체계

| prefix | 대상 | 발급 문서 |
|---|---|---|
| REQ-### | 요구·불변식 | `official/REQUIREMENTS.md` |
| TC-### | 수동 테스트 케이스 | `official/TEST-PLAN.md` |
| SCR-### | 화면 | `official/SCREENS.md` |
| ADR-### | 아키텍처 결정 | `docs/decisions/` |

- **3자리 0패딩** · **발급 = 문서에 추가하는 순간**(중앙 등록소 없음) · **재사용 금지** — 폐기는 `[폐기 YYYY-MM-DD]` 마킹.
- ADR 번호 선점은 PR CI가 잡는다(`ops/check_adr_numbers.py`). REQ·TC는 grep + append 직전 `origin/dev` 재확인.
- 빈 번호: ADR-009 · 011 · 015와 REQ-060~063 · 091~094는 공개 코어의 범위가 아니라 이 레포에 없다(2026-11-23 #79). 다시 쓰지 않는다 —
  ADR은 기술 부분만 ADR-016 · 017 · 018로 다시 썼다.

## §3 문서 ↔ 감시 코드경로 (staleness 검사용)

| 문서 | 감시 코드경로 |
|---|---|
| REQUIREMENTS | `tests/test_policy_scan.py` · `tests/test_no_internal_markers.py` |
| ARCHITECTURE | `atrium/core/**` · `atrium/app/wiring.py` |
| SCREENS | `atrium/app/web/**` · `atrium/app/mcp/**` · `atrium/core/domain/actions.py` · `atrium/core/registry/types/**` |
| INFRA | `ops/deploy/**` |
| TEST-PLAN | `tests/**` · `.github/workflows/**` |
| CODING-GUIDELINES | `pyproject.toml` · `tests/test_import_rules.py` |
| DEV-WORKFLOW | `.claude/**` · `.github/**` |
| RUNBOOK | `atrium/cli/**` · `ops/**` |

## §4 갱신 규칙

- 새 `.md` 생성 전 이 맵 확인 · 코드 변경 PR의 문서 동기(`Docs:` 1줄) · 약어·ID는 문서당 첫 등장에 `약어(뜻)` 병기.
- 유형 헤더의 `갱신`은 날짜만(강제 = `tests/test_doc_headers.py`). §1에 날짜 열을 두지 않는다 — 각 문서 헤더가 단일 원천이다.
- 언어 규약: 한국어 산문 + 영어 식별자. 톤 규약: 공유·이관 가능 대상 — 실명·협상·요율을 쓰지 않는다.
