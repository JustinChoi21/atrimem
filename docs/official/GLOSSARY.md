# GLOSSARY — 용어 · 약어 레지스트리

> **유형**: 정본-스펙 · **정본여부**: 정본 · **갱신**: 2026-12-12

## 약어 레지스트리

| 약어 | 뜻 | 정본 위치 |
|---|---|---|
| ADR | Architecture Decision Record | `docs/decisions/` |
| REQ | 요구·불변식 ID | `official/REQUIREMENTS.md` |
| TC | 수동 테스트 케이스 ID | `official/TEST-PLAN.md` |
| SCR | 화면 ID | `official/SCREENS.md` |
| MCP | Model Context Protocol — AI 앱이 외부 도구 서버를 부르는 공개 규약 | ADR-010 |
| OIDC | OpenID Connect — OAuth 위의 신원 계층 | ADR-006 |
| PKCE | Proof Key for Code Exchange — 인가 코드 가로채기 방지 | ADR-006 |
| DCR | Dynamic Client Registration(RFC 7591) — MCP 클라이언트의 자동 등록(OAuth 단계) | ADR-006 |
| PAT | Personal Access Token — 사용자가 발급하는 MCP용 Bearer 토큰 | ADR-006 |
| CAS | compare-and-set — 대상 `ver`가 요청 때와 같을 때만 쓴다(버전 검사) | ARCHITECTURE §5 |
| SSR | Server-Side Rendering — 서버가 HTML을 그려 보낸다 | ADR-007 |
| FTS5 | SQLite 전문 검색 확장 — Atrium의 유일한 검색 수단(의미 검색 없음) | ADR-012 ⑥ · ADR-014 |
| trigram | FTS5 내장 토크나이저 — 글자 3개 단위로 색인해 언어와 관계없이 부분 일치를 찾는다. 1~2글자 검색어는 LIKE로 보완 | ADR-014 |
| NFC | 유니코드 정규화 형식 — 한글 음절을 완성형으로 맞춘다(자모 분리형 NFD 입력 대비) | ADR-014 ② |

## 용어

| 용어 | 뜻 | 정본 위치 |
|---|---|---|
| 브레인 | 타입이 정해진 회사 데이터 + 변경 기록 + 쓰기 함수 + MCP + 읽기 계약 — Atrium 제품의 중심 | ADR-012 ① |
| 기본 콘솔 | 모든 설치에 있는 웹 화면 — 쓰기 · 승인(Review) · 설정 · human 등급 동작 | ADR-012 ② · SCREENS |
| 스킨 | 읽기 계약 위에서 도는 읽기 전용 보기 묶음(매니페스트 · 템플릿 · 테마 토큰). 기본 스킨 = Overview | ADR-012 ③ |
| 읽기 계약 | 스킨과 바깥 도구가 쓰는 버전 붙은 읽기 표면(`v1`) — MCP 읽기 도구와 같은 질의 | ADR-012 ④ |
| Review | 사람이 확인할 것(확정 대기 결정 · AI·시스템이 바꾼 항목)을 모은 콘솔 화면 | SCREENS SCR-005 |
| 타입 레지스트리 | 타입마다 하나인 선언형 정의 파일(`atrium/core/registry/types/*.toml`) — 검증 · MCP 도구 스키마 · 콘솔 화면 · 색인의 원천 | ADR-013 ① |
| 타입 | 레지스트리가 정의한 객체 종류. 코어가 이름 · 접두어를 예약한 12개 — Person · Organization · BusinessLine · Engagement · Project · Task · Meeting · Decision · Fact · FinanceEntry · System · Page(회사용 타입의 정의는 확장이 낸다) | ADR-013 ③ · ADR-017 ⑥ |
| 관계(link) | `links` 테이블의 (from, 관계 종류, to) 한 행 — 레지스트리가 허용한 조합만 | ADR-013 ② |
| 외부 참조 | 객체가 바깥 시스템의 무엇에 해당하는지 가리키는 링크(`external_refs`) — 원문·비밀값은 넣지 않는다 | ADR-013 ② |
| 공통 도구 · 이름 붙은 도구 | MCP의 타입 공용 도구(`search` · `get` · `create` …) · 업무 흐름 도구(`record_meeting_outcome` …) | ADR-013 ⑤ · SCREENS §11 |
| 가져오기 묶음 | 마크다운 위키를 Atrium으로 들이는 형식 `atrium.import/1` — `manifest.json` + `pages/<key>.md`. 원본별 변환기가 만든다 | ADR-019 ① |
| 채울 목록 (import todo) | 종류나 요약이 빈 가져올 페이지와 본문 앞 600자의 JSON `atrium.import-todo/1` — 사용자의 AI가 이것으로 구성 추천 문서를 쓴다(`atrimem import todo`) | ADR-019 Amendment (#83) |
| 구성 추천 문서 | 사용자의 AI가 묶음을 훑고 쓰는 `atrium.structure-recommendation/1` — 부모 · 종류 · 요약 · 건너뛰기. 서버는 검증만 한다 | ADR-019 ④ |
| 사실 메모(Fact) | 사람·시스템 등에 대한 한 문장 사실 — 대체로 이력이 남는다 | ADR-013 ③ |
| 연결(connection) | AI 클라이언트 하나가 붙는 단위 — 개인 토큰 하나(`pat-<n>`) 또는 OAuth 연결 하나(`oauth-<n>`). 민감 읽기 스위치가 연결마다 있다 | ADR-021 ⑤ |
| 민감 표시 · 민감 읽기 스위치 | 민감 표시 = 페이지 · 작업의 `sensitive`(페이지는 조상의 표시를 물려받음 — 관리자만 바꿈). 민감 읽기 스위치 = 연결마다 끔 · 1시간 켬 · 켬(기본 끔 — 관리자가 콘솔에서만). 꺼진 연결에 민감 항목은 없는 것과 같다 | ADR-021 · REQ-018 |
| 수집함 · 수집 토큰 | 수집함 = 설정 `[capture] inbox`가 가리키는 페이지 — `POST /capture`가 받은 메모를 그 하위 페이지(`note`)로 저장한다. 수집 토큰 = 범위 `capture`의 개인 토큰 — 메모 보내기만 하고 읽기 · MCP는 못 한다 | ADR-022 |
| 작업 피드 · 피드 토큰 | 작업 피드 = 달력 앱이 구독하는 읽기 전용 iCalendar 주소 `/feeds/<토큰>/tasks.ics` — 마감일이 있는 미완료 작업을 종일 일정으로 낸다(민감 작업은 늘 뺀다). 피드 토큰 = 범위 `feed`의 개인 토큰 — 그 주소 하나만 열고, 거름(담당 · 우선순위 · 에이전트 우편 · 제목 가리기)을 토큰에 저장한다 | ADR-023 |
| 서비스 토큰 | 다른 시스템이 MCP로 쓰도록 System 객체에 발급하는 토큰 — 등급 상한 `write` · 타입 목록 범위 | ADR-012 ⑤ · ARCHITECTURE §7 |
| 개인 브레인 · 회사 브레인 | 서로 다른 설치 — 동기화 없음, 사용자의 AI가 두 MCP 서버를 함께 연결해 잇는다 | ADR-017 ⑤ |
| 확장 · 에디션 | 확장 = 코어를 고치지 않고 entry point `atrium.extensions`로 붙는 별도 패키지. 에디션 = 설정 값 + 확장 설치 여부의 조합(Personal = 코어 그대로) | ADR-017 ③ · ⑥ |
| 정본 DB | 데이터 폴더의 `atrium.sqlite` 하나 — 회사 데이터 · 관계 · 변경 기록 · 검색 색인 · 자격증명(해시) | ADR-002 |
| 변경 기록 | 엔티티 행과 같은 트랜잭션에 쓰는 추가 전용 `commits`·`commit_events` 테이블 — Activity·Undo의 원천 | ADR-002 · ARCHITECTURE §4.2 |
| 커밋(commit) | 명령 하나의 결과로 남은 변경 기록 한 행(`seq` · 행위자 · 경로 · 이벤트들) | ARCHITECTURE §4.2 |
| 이벤트(event) | 커밋 안의 엔티티 변경 단위(`task.status_changed` 등 — 전/후 값) | ARCHITECTURE §4.3 |
| 명령(command) | 웹·MCP·CLI가 쓰기 함수에 내는 쓰기 요청 | ADR-003 |
| 쓰기 함수 | `atrium/core/service.apply` — 명령을 SQLite 트랜잭션 하나로 검증·기록·적용하는 유일한 쓰기 경로 | ADR-003 |
| 마이그레이션 | `atrium/core/store/migrations/`의 번호 붙은 SQL — 적용 전 자동 백업 | ADR-002 |
| 동작 카탈로그 | 레지스트리의 공통 동작 + `actions.py`의 이름 붙은 동작 — 동작마다 id·등급·역할·MCP 도구·콘솔 라우트 | ADR-003 · ARCHITECTURE §6 |
| 동작 등급 | `read` · `write` · `human` — MCP 경로의 처리를 정한다(`human`은 MCP 도구 없음) | ADR-003 |
| 철회(retract) | 화면·AI의 "지우기" — 기본 목록에서 빠지고 복원할 수 있다 | REQ-004 |
| 영구 삭제(purge) | 관리자만, 철회된 항목을 사유와 함께 지우고 변경 기록 속 내용도 가린다 — 삭제 사실은 남는다 | REQ-004 · ADR-004 |
| via | 커밋의 경로(`web`·`mcp`·`cli`·`system`)와 MCP 클라이언트 또는 System 이름 표지 | REQ-006 |
| 설정 패키지 | `config/atrium.toml`(+ 로고) — 회사별 차이의 유일한 자리 | ARCHITECTURE §8 |
| 데이터 폴더 | 정본 DB·설정·비밀값·백업을 담는 폴더 하나(컨테이너 볼륨 `/data`) | ARCHITECTURE §3 |
| 봉인본 · 사이드카 | 봉인본 = `[backup] recipients`(age 공개키)로 암호화한 백업 아카이브 `atrium-<요일>.tar.gz.age` — 서버 밖의 비밀키로만 연다. 사이드카 = 그 옆의 평문 `atrium-<요일>.json`(시각 · 해시 · 키 지문 — 비밀 없음) | ADR-020 |
| 프런트 도어 | TLS를 끝내고 공개 주소를 여는 앞단(터널 · Caddy · 호스트 프록시) | ADR-005 |

## 정본값 ↔ 구값 레지스트리

| 정본값 | 구값 | 바뀐 날 |
|---|---|---|
| 기본 콘솔 · 스킨 | 대시보드 | 2026-11-17 |
| Person(`P-<n>`) | User(`U-<n>`) | 2026-11-17 |
| MCP 도구 = 타입 레지스트리의 투영 | MCP 도구 = 메뉴의 투영 | 2026-11-17 |
| Home(기본 스킨 Overview) · Review | Overview 메뉴 | 2026-11-17 |
