# Architecture Decision Record — atrium

이 디렉토리는 이 시스템의 **아키텍처 결정**을 ADR당 1파일(`ADR-NNN-<slug>.md`)로 기록한다.
개발 세션은 코드 작업 전 이 로그를 읽어 어떤 LLM·파이프라인·데이터 경계·배포 모델을 쓰는지
파악한다. 기술 결정만 담는다. 로그는 append-only다 — 기존 엔트리의 본문은 소급 수정하지 않으며,
Status 전환(Accepted → Superseded by ADR-MMM 등)과 Amendment 추가만 허용한다.

각 엔트리: Status(Accepted | Proposed | Superseded by ADR-MMM) · Date · Decision · Rationale ·
Affects. 파일 첫 줄의 `> 요약:` 은 인덱스 표에 실리는 **비규범 메타**다 — 규범은 본문이다.

이 README는 `python ops/gen_adr_index.py` 로 재생성한다 — **손으로 고치지 않는다**
(CI가 `--check` 로 동기화를 강제한다).

| ADR | 제목 | 요약 | Status | Date |
|---|---|---|---|---|
| [ADR-001](ADR-001-adopt-project-kit.md) | 프로젝트 킷 채택 — 레이어 규칙 · 문서 거버넌스 · CI 게이트 | 이 저장소는 프로젝트 킷(레이어 규칙·문서 거버넌스·CI 게이트·세션 워크플로)을 채택하며, 레이어 표와 정책 스캔은 ADR로만 바꾼다. | Accepted | 2026-11-16 |
| [ADR-002](ADR-002-sqlite-canonical-with-change-log.md) | SQLite 단일 정본 + 같은 트랜잭션의 변경 기록 | 회사 데이터·변경 기록·자격증명의 정본은 데이터 폴더의 SQLite 파일 하나(`atrium.sqlite`, WAL)이고, 모든 변경은 엔티티 행과 같은 트랜잭션에서 추가 전용 변경 기록(`commits`·`commit_events`)에 남으며, 스키마는 번호 붙은 마이그레이션으로 올리되 올리기 전에 자동 백업한다. | Accepted | 2026-11-16 |
| [ADR-003](ADR-003-single-write-function-action-catalog.md) | 단일 쓰기 함수 · 동작 카탈로그 · AI 허용 등급 | 대시보드·MCP·CLI의 모든 쓰기는 코어의 쓰기 함수 하나(`core/service.apply`)를 SQLite 트랜잭션 하나로 거치고, 동작마다 등급(read · write · human)을 코드의 카탈로그에 한 번 선언해 AI(MCP)가 할 수 있는 일을 정하며, 되돌리기는 이전 값을 다시 쓰는 새 커밋이고 승인 요청 큐는 1차에 두지 않는다. | Accepted | 2026-11-16 |
| [ADR-004](ADR-004-structural-absence-llm-and-deletion-scope.md) | 구조적 부재 정책 — 서버 LLM 호출 부재 · 삭제 코드의 위치 제한 | 서버의 LLM 호출은 코드에 없게 하고, 삭제 코드는 영구 삭제·정리 모듈 두 파일에만 두도록 REQUIREMENTS §1.1 표와 1:1인 `tests/test_policy_scan.py`(금지 토큰 · AST 이름 · 허용 파일)로 CI에서 강제하며, 영구 삭제는 관리자만 사유를 남겨 하고 변경 기록 속 그 대상의 내용도 함께 가린다. | Accepted | 2026-11-16 |
| [ADR-005](ADR-005-deploy-single-container-image.md) | 배포 형태 — 컨테이너 이미지 1개 + 데이터 볼륨 1개 (systemd 대비) | 배포 형태는 systemd 서비스가 아니라 OCI 컨테이너 이미지 1개(멀티 아키텍처 · 데이터 볼륨 `/data` 하나)이고, 호스트에는 compose 파일과 `atrium-ctl` 스크립트만 두어 설치·업데이트·롤백을 버전 태그 한 줄로 하며, TLS는 프런트 도어(Caddy 사이드카 · 터널 · 호스트 프록시 중 하나)가 맡는다. | Accepted | 2026-11-16 |
| [ADR-006](ADR-006-auth-local-google-mcp-tokens.md) | 인증 — 자체 로그인 + Google 로그인 + MCP 개인 액세스 토큰 → SDK 기반 OAuth | 사람은 자체 로그인(scrypt)과 Google OIDC(stdlib 인가 코드 흐름 · 등록된 이메일만)로 들어오고, MCP는 1차에 개인 액세스 토큰(Bearer)으로 시작하며, Claude 앱·ChatGPT 웹 커넥터용 OAuth 2.1은 직접 구현하지 않고 MCP 공식 SDK의 인가 서버 구성 요소로 붙인다. 모든 자격증명은 해시로만 저장한다. | Accepted | 2026-11-16 |
| [ADR-007](ADR-007-web-stack-ssr-token-css.md) | 웹 스택과 UI 시스템 — Starlette + Jinja2 SSR · 토큰 CSS | 웹은 Starlette + Jinja2 서버 렌더링(uvicorn 1 worker)과 최소 바닐라 JS, 폼 POST → 303 → GET이며, UI는 `tokens.css` 한 곳의 색 토큰(중립색 + 강조 1 + 상태 3, 라이트 기본·다크 지원)과 공용 셸·목록 매크로로 만들고 규칙은 테스트로 강제한다. | Accepted | 2026-11-16 |
| [ADR-008](ADR-008-i18n-english-first-korean.md) | i18n — 영어 우선 + 한국어, 키 카탈로그(TOML) | UI 문자열은 처음부터 메시지 키로 쓰고 stdlib `tomllib`로 읽는 `en.toml`(정본)·`ko.toml` 카탈로그에서 고르며, 언어는 사용자 설정 > 회사 기본 > 영어 순이고 한국어 누락 키는 영어로 대체하되 테스트가 키 정합을 강제한다. | Accepted | 2026-11-16 |
| [ADR-010](ADR-010-mcp-server-official-sdk.md) | MCP 서버 — 메뉴 투영 · 공식 SDK | MCP 서버는 같은 프로세스의 `/mcp`에 공식 Python SDK의 Streamable HTTP(상태 없음 · JSON 응답)로 마운트하고, 도구는 동작 카탈로그에서 생성한 메뉴의 투영이며 human 등급(확정 · 철회 · 삭제 · 관리) 도구는 없다. | Accepted | 2026-11-16 |
| [ADR-012](ADR-012-brain-first-console-and-skins.md) | 브레인 중심 — 기본 콘솔 + 추가 스킨 · 바깥 데이터는 받기만 | Atrium의 중심은 대시보드가 아니라 브레인(타입이 정해진 회사 데이터 + 변경 기록 + MCP)이고, 웹은 쓰기·승인·설정을 맡는 기본 콘솔 하나와 버전 붙은 읽기 계약 위에서 도는 추가 스킨(읽기 전용 대시보드)으로 나누며, 바깥 데이터는 Atrium이 가져오지 않고 사용자의 AI나 다른 시스템이 자기 토큰으로 MCP를 통해 정리된 사실만 써 넣는다. | Accepted | 2026-11-17 |
| [ADR-013](ADR-013-type-registry-entity-model-business-structure.md) | 타입 레지스트리 · 엔티티 모델 | 엔티티는 선언형 타입 레지스트리로 정의해 검증·MCP 도구·콘솔 화면·검색을 거기서 만들고, 저장은 SQLite의 타입별 테이블 + 관계 테이블 하나 + 외부 참조 테이블 하나로 하며, 타입 이름과 ID 접두어 12개를 예약한다(코어는 Person · Task · Page를 정의하고 나머지는 확장이 정의한다). 바깥 도구의 실제 작업물은 그 도구가 정본이고 Atrium에는 요약과 링크만 둔다. | Accepted | 2026-11-17 |
| [ADR-014](ADR-014-search-fts5-trigram-korean.md) | 검색 — FTS5 trigram · 짧은 검색어는 LIKE · NFC 정규화 (한국어 필수) | 전체 검색은 SQLite FTS5의 trigram 토크나이저로 색인해 한국어 부분 일치(조사가 붙은 낱말 포함)를 지원하고, 3글자 미만 검색어는 같은 색인 테이블에 대한 LIKE 부분 일치로 처리하며, 색인과 검색어를 모두 NFC로 정규화한다. 형태소 분석기·ICU·자체 bigram 토크나이저는 쓰지 않는다. | Accepted | 2026-11-18 |
| [ADR-016](ADR-016-hosting-options-macos-host-or-linux-vm.md) | 호스팅 선택지 — macOS 호스트(소스 실행) 또는 리눅스 VM(이미지) | Atrium은 macOS 호스트에서 소스로(launchd) 또는 리눅스 VM에서 컨테이너 이미지로 돈다. 공개 HTTPS는 터널(Tailscale Funnel · Cloudflare Tunnel)이나 자기 도메인 + Caddy로 열고, 호스트를 옮기는 절차는 설치 절차와 같다(백업 → 새 호스트에서 복원). | Accepted | 2026-11-23 |
| [ADR-017](ADR-017-workspace-data-folder-and-extension-points.md) | 워크스페이스 = 데이터 폴더 하나 · 확장 지점(entry point · 계약 · 이름공간 마이그레이션 · 복원) | 워크스페이스 하나 = 설치 하나 = 데이터 폴더 하나이고, 설치 사이 이동은 백업 → 복원 한 번이다. 설치의 차이는 설정 값과 확장 설치 여부뿐이며, 확장은 entry point `atrium.extensions`와 코어 계약(`EXTENSION_API`)으로만 붙고 자기 이름공간으로 마이그레이션한다. | Accepted | 2026-11-23 |
| [ADR-018](ADR-018-dev-flow-pr-ci-merge-gate.md) | 개발 흐름 — 브랜치 → PR → CI → 메인테이너가 머지 게이트로 머지 | 기여는 이슈 → 최신 dev에서 브랜치 → 검증 4종 → dev 대상 PR(초안 아님) → CI 순서로 가고, dev 머지는 메인테이너가 `merge_gate.py`로만 한다. 결정 · 불변식 경로를 바꾸는 PR은 사람이 보거나 이슈에 `decision-preapproved` 라벨이 있어야 하고, dev→main 승격과 태그는 메인테이너만 한다. | Accepted | 2026-11-23 |
| [ADR-019](ADR-019-wiki-import-bundle-and-structure-recommendation.md) | 위키 가져오기 — 가져오기 묶음 · 구성 추천 문서 · 미리 보기 | 마크다운 위키는 변환기가 만든 가져오기 묶음(`atrium.import/1` — `manifest.json` + `pages/<key>.md`)으로만 들어온다. 구성은 사용자의 AI가 추천 문서(`atrium.structure-recommendation/1`)로 내고, 서버는 형식 검증과 결정론적 미리 보기(`atrium import plan` — DB 쓰기 없음)만 한다. 서버에 LLM을 두지 않는 원칙(REQ-002)은 그대로다. | Accepted | 2026-11-23 |
| [ADR-020](ADR-020-backup-encryption-age.md) | 백업 암호화 — age 공개키 봉인 · 평문 사이드카 · 표준입력 복원 | `[backup] recipients`(age 공개키)가 있는 설치는 백업 아카이브를 age로 봉인한다(`atrium-<요일>.tar.gz.age` + 평문 사이드카 `atrium-<요일>.json`). 서버는 공개키만 갖고, 비밀키는 운영자가 서버 밖에 두었다가 복원 때 표준입력으로만 준다. age가 없거나 실패하면 백업이 실패하고 평문으로 돌아가지 않는다 — 서버는 큰 경고와 함께 계속 뜬다. | Accepted | 2026-11-23 |
| [ADR-021](ADR-021-sensitive-marking-per-connection-read.md) | 민감 표시와 연결별 민감 읽기 스위치 | 페이지 · 작업에 `sensitive` 표시를 두고(페이지는 조상의 표시를 물려받는다), AI 연결(개인 토큰 `pat-<n>` · OAuth 연결 `oauth-<n>`)마다 "민감 읽기" 스위치(끔 · 1시간 켬 · 켬, 기본 끔)를 둔다. 표시 · 해제 · 민감 여부를 바꾸는 이동과 스위치는 사람(관리자)만 바꾸고, 스위치가 꺼진 연결에는 민감 항목이 없는 것과 같다. 저장 암호화나 사람별 권한이 아니다. | Accepted | 2026-11-25 |
| [ADR-022](ADR-022-quick-capture-endpoint-and-capture-scope.md) | 빠른 메모 수집 — `POST /capture` · 토큰 범위 `capture` · MCP `list` 정렬 | 휴대폰 단축어 · 웹 화면이 AI를 거치지 않고 메모 · 링크를 받은 그대로 설정 `[capture] inbox` 페이지의 하위 페이지로 저장하는 `POST /capture`를 공개 코어에 둔다. 기기는 새 개인 토큰 범위 `capture`(메모 보내기만 — 읽기 · MCP 없음)로, 브라우저는 로그인 세션 + CSRF로 들어오고, 저장은 쓰기 함수 `page.create`를 거친다(경계 검사 · 변경 기록 · 중복 방지 키 `capture:<사람>:<키>` · 분당 30건). MCP `list`는 `sort` · `descending`을 넘긴다. | Accepted | 2026-11-25 |
