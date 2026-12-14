# ARCHITECTURE

> **유형**: 정본-스펙 · **정본여부**: 정본 · **갱신**: 2026-12-13

이 문서는 설계 기준선이다. 코드가 생기면 as-built 코드가 정본이 되고, 둘이 다르면 이 문서를 코드에 맞추거나 `[미결]`을 단다.
단, §5의 쓰기 경로 규칙과 §6의 동작 등급 의미는 REQUIREMENTS §1(REQ-004~007 · REQ-014~015)이 규범이다. 결정의 근거는 ADR-002~013이다.

## 1. 시스템 경계

Atrium은 **회사 하나에 설치 하나**인 회사 브레인이다(ADR-017 · ADR-012). 앱 프로세스 1개가 기본 콘솔(HTML) · 스킨(읽기 전용 HTML) ·
MCP 엔드포인트를 같이 서빙하고, 모든 상태는 데이터 폴더 하나의 SQLite 파일에 있다. 별도 DB 서버·큐·캐시가 없다.

```
 브라우저(팀원)          Claude · ChatGPT (팀원의 MCP 클라이언트)      다른 시스템(서비스 토큰)
      │ HTTPS                     │ HTTPS + Bearer(PAT · OAuth)           │ HTTPS + Bearer(서비스 토큰)
      ▼                           ▼                                       ▼
 ┌──────────── 프런트 도어(TLS 종단 — 터널 · Caddy · 호스트 프록시 중 하나, ADR-005·009) ────────────┐
 └───────────────────────────────┬──────────────────────────────────────────────────────────────┘
                                 ▼ HTTP (localhost)
 ┌─────────────────────── atrium 프로세스 (uvicorn 1 worker, ADR-007) ───────────────────────┐
 │  app/web (기본 콘솔)      스킨 (계획 — 샌드박스 템플릿)           app/mcp (공식 SDK · 도구 생성)   │
 │        │ 쓰기·읽기               │ 읽기 계약 v1만                        │ 쓰기·읽기               │
 │        └───────────────┬────────┴──────────────────────────────────┘                     │
 │                        ▼                                                                 │
 │      core/service — 조회 · 읽기 계약 v1 · 쓰기 함수 apply() · 등급 판정                         │
 │      core/registry — 타입 레지스트리(검증 · 도구 스키마 · 화면 명세 · 색인 필드)                    │
 │                        │  트랜잭션 하나 = 엔티티 행 + 관계 + 변경 기록 + 검색 색인                  │
 │      core/store — SQLite 연결 · 마이그레이션 · 백업 · 영구 삭제 · 정리   ──▶  data/atrium.sqlite  │
 │      core/auth  — 비밀번호 · 세션 · 토큰(개인 · OAuth · 서비스) · Google OIDC 어댑터                │
 └──────────────────────────────────────────────────────────────────────────────────────────┘
                                 │ 바깥 호출은 이것 하나 (REQ-012)
                                 ▼
                      accounts.google.com · oauth2.googleapis.com (Google 로그인을 켰을 때만)
```

그림의 패키지 이름은 `atrium/` 아래 경로를 줄여 쓴 것이다(`core/service` = `atrium/core/service`, `app/web` = `atrium/app/web` — #144).

- **서버는 LLM을 부르지 않는다**(REQ-002). AI 기능은 전부 MCP 클라이언트 쪽에 있다.
- **서버는 바깥을 읽어 오지 않는다**(REQ-014). 바깥 정보는 사용자의 AI나 다른 시스템이 MCP로 써 넣는다.
- **콘솔 · 스킨 · MCP는 클라이언트일 뿐**이다. 모두 `atrium/core/service`의 같은 함수를 부르고, 각자 도메인 규칙을 갖지 않는다.
  스킨은 읽기 계약만 받고 쓰지 않는다(REQ-015).
- **운영 CLI**(`atrium/cli/main.py` — init · backup · restore · restore-check · serve · user invite · user reset · token create · token list · token revoke · lint · links backfill-mentions · import plan · import apply · import survey · import convert · import todo · index · purge)도 같은 `atrium/core/service`를 쓴다. `lint`(#55)는 페이지의 기록 규칙 점검 보고서를 내고(검사 `atrium/core/domain/lint.py` · 읽기 `atrium/core/store/page_audit.py` — 읽기 전용 연결 · 기록된 MCP 응답 크기가 최근 7일에 있으면 `큰 응답` 절 — #98 · `[lint.speaker]`가 있으면 리비전 기록으로 `since` 뒤 더해진 결정 줄의 말한 이 표시를 보는 절 — #104 · 민감이 아닌 본문이 민감 페이지(표시된 맨 위 페이지 제외)를 가리키는 `sensitive_ref`, 보고 페이지가 민감이 아니면 민감 페이지 줄은 id만 — `hide_sensitive` · #125), `--write W-n`일 때만 쓰기 함수로 그 페이지의 리비전을 남긴다(RUNBOOK §6.8). `links backfill-mentions`(#66)는 모든 페이지의 `mentions`를 본문에서 한 번 채운다(`page.fill_mentions` · `via=system` · 다시 돌려도 결과가 같다 — RUNBOOK §6.9). `import plan`(#81 · ADR-019)은 가져오기 묶음(과 구성 추천 문서)을 검증하고 무엇이 생기고 바뀌고 남는지 미리 보인다(검증 `atrium/core/domain/import_bundle.py` · 계산 `atrium/core/domain/import_plan.py` · 읽기 `atrium/core/store/page_audit.py` — 읽기 전용 연결 · 입출력과 보고서 `atrium/cli/imports.py` — RUNBOOK §6.10). 그 앞의 `import survey · convert · todo --from obsidian`(#83)은 옵시디언 볼트를 묶음으로 바꾸고 사용자의 AI가 채울 목록을 낸다 — DB에 닿지 않는 변환 도구다(규칙 `atrium/cli/obsidian_text.py` · 입출력 `atrium/cli/import_obsidian.py` — RUNBOOK §6.12). `index`(#94)는 설정 `[index] areas`의 영역마다 상위 페이지의 하위 페이지 목록(색인)을 만든다 — 줄마다 `[제목](/pages/W-n)` · 종류 · 요약, 하위의 하위는 한 단계 들여쓰기, 철회된 페이지 제외, 제목순, 색인 페이지가 민감이 아니면 민감 페이지는 줄과 개수에서 제외(#125)(본문 `atrium/core/domain/area_index.py` · 읽기와 쓰기 `atrium/cli/index_pages.py`). 기본은 읽기 전용 연결로 보고만 하고, `--write`면 내용이 바뀐 색인만 그 페이지의 다음 리비전으로 쓴다 — 대상 본문이 비었거나 색인 표지 줄이 있을 때만(사람이 쓴 페이지는 이름을 대고 전부 거절, 처음 한 번은 `--adopt W-n`)(`page.revise` · `via=system` · 페이지마다 커밋 하나 — Activity에서 Undo). 링크가 사이트 경로라 `mentions`가 그대로 잡는다(RUNBOOK §6.14).
  앱이 돌고 있어도 SQLite 잠금이 쓰기를 한 줄로 세운다.
  `eval recall <questions.toml>`(#105)은 검색이 기대한 페이지를 돌려주는지 잰다 — 질문마다 검색어를 순서대로 MCP `search` 도구(`McpTools.call` · 기본 타입 · 기본 20건 · 설정의 `base_url`) 그대로 보내고, 기대 id가 처음 나온 순위와 응답 크기(`measured` — `[metrics] mcp_response_sizes`와 같은 UTF-8 바이트)를 적어 hit@1 · hit@5 · MRR · 놓침 · 바이트를 낸다(형식과 채점 `atrium/core/domain/recall.py` · 실행과 보고 `atrium/cli/eval_recall.py` — 읽기 전용 연결 · 크기 기록기 없음 · RUNBOOK §6.15). 검색은 평가 전용 AI 연결(`Caller.connection`)로 돌고, `--sensitive deny`(기본)는 민감 읽기가 꺼진 연결 · `allow`는 켜진 연결이다(ADR-021 · #125).

## 2. 모듈 레이어 (as-built = `tests/test_import_rules.py` INTERNAL_ALLOWED)

| 레이어 | 패키지 | 허용 의존 |
|---|---|---|
| L0 | `atrium/core/contracts` | stdlib |
| L1 | `atrium/core/*` | contracts + 자기 패키지(`atrium.core.<패키지>` 단위) |
| L1 | `atrium/core/domain` | + `atrium.core.registry` |
| L1 | `atrium/core/service` | + `atrium.core.registry` · `atrium.core.domain` · `atrium.core.store` |
| L2 | `atrium/app/` | `atrium.core.*` (조립 = `atrium/app/wiring.py`) |
| L3 | `atrium/cli/` | `atrium.core.*` + `atrium.app.*` (운영 CLI) |
| L3 | `ops/` | `atrium.*` (개발 스크립트 · `python -m ops.atrium` 호환 shim) |

`atrium/core/service`가 `atrium/core/registry`·`atrium/core/domain`·`atrium/core/store`를 조립하는 의존은 ADR-001 Amendment 2026-11-18로 레이어 표에 넣었다.
`atrium/core/registry`는 `atrium.core.contracts`만 쓴다.

### 2.1 계획 패키지

| 패키지 | 책임 | 제3자 의존 |
|---|---|---|
| `atrium/core/contracts` | as-built: ID 파서·포매터(`ids.py`) · 엔티티·명령·커밋·이벤트·관계·외부 참조 dataclass(`records.py`) · 데이터 폴더 배치(`datafolder.py` — config가 만들고 store가 백업하므로 계약에 둔다) · 확장 계약(`extension.py` — `Extension` · `ConfigSection` · `Command` · `MenuItem` · `Route`, `EXTENSION_API` · `EXTENSION_API_MIN` · `requires_core` 범위 비교, ADR-017 Amendment 2026-11-27 · #146). 계획: 타입 정의 스키마 · Protocol(Store · Clock · AuthStore) | 없음 |
| `atrium/core/registry` | as-built: 타입 정의 파일(`types/*.toml`) 로드·정의 오류 보고(`loader.py` — 코어 폴더 뒤에 확장마다 자기 폴더, 코어나 다른 확장이 정의한 타입은 거절 · #146) · 정의 레코드(`model.py`) · 켜진 타입·허용 관계 질의(`registry.py`) · 필드 검증기(`validate.py`) · MCP 공통 도구 입력 스키마와 `describe_schema` 결과(`mcp.py`) · 콘솔 화면 명세(`screens.py`) · i18n 키(`keys.py`) · 레지스트리↔스키마 일치 검사(`schema_check.py`) | 없음(stdlib `tomllib`) |
| `atrium/core/store` | as-built: 시작 검사(`compat.py`) · SQLite 연결(`connection.py` — WAL · foreign_keys · busy_timeout 5초) · 마이그레이션 러너(`migrate.py` · `migrations/NNNN_*.sql`) · 스냅샷(`snapshot.py` — `VACUUM INTO`) · 백업 아카이브·복원·요일 슬롯·사이드카(`backup.py`) · age 봉인 어댑터(`seal.py` — `age` CLI 하위 프로세스, ADR-020) · 일일 백업의 시각 판정과 실행(`daily_backup.py` — I-11) · `atrimem lint`의 읽기 전용 연결과 질의(`page_audit.py` — #55 · 어느 시각 전 마지막 리비전 본문 `body_before` — #104 · `atrimem import plan`이 찾는 이전 가져오기 페이지 — #81, 접두 범위 질의) · `housekeeping.py`(pre-migration 스냅샷 보존 · 백업 슬롯 정리 · 봉인된 슬롯의 평문 아카이브 정리 · 만료 인증 행 정리) · 엔티티 행·id 카운터(`entities.py` — 레지스트리에서 온 테이블·열 이름은 식별자 검사 뒤 SQL에 넣는다) · 변경 기록 추가·조회(`changelog.py`) · 민감 id 집합(`sensitive.py` — 표시된 페이지와 그 아래 모든 페이지 · 표시된 작업을 재귀 질의 하나로, ADR-021) · 관계·외부 참조(`relations.py` — 외부 참조 역조회 `objects_with_ref`, 색인 `external_refs_ext` 0011 — #82 · 살아 있는 참조 전부 `live_external_refs`와 철회되지 않은 행의 제목 `live_titles` — #221) · 검색 색인 쓰기·질의 실행(`search_index.py`) · 사용자 상태(`prefs.py` — `user_prefs`, I-07). 계획: `purge.py`(I-23) | 없음(stdlib `sqlite3` · 외부 명령 `age` — `seal.py`만) |
| `atrium/core/domain` | as-built: 이름 붙은 동작 선언(`actions.py`) · 경계 검사기(`boundary.py` — REQ-008) · 타입 고유 규칙 진입점(`rules.py`)과 Person 규칙(`person.py`) · 페이지 기록 규칙 점검(`lint.py` — #55, 결정론 검사 · 쓰기 없음) · 본문의 `W-n` · `T-n` 참조 찾기(`references.py` — lint와 `mentions`가 함께 쓴다, #66) · 가져오기 묶음 · 구성 추천 문서의 형식 검증(`import_bundle.py` — #81, 파일을 읽지 않는다)과 미리 보기 계산(`import_plan.py` — 쓰기 없음) · 적용할 쓰기 목록(`import_apply.py` — 미리 정한 id · 부모 먼저 · 해시, #82)과 긴 본문 분할(`import_split.py` — #82) · 영역 색인 본문(`area_index.py` — #94, 쓰기 없음). 미리 보기와 적용이 같은 분류 규칙(`page_action`)을 쓴다. 계획: 상태 전이 · 안건 상한 · 미팅 결과 · Fact 대체(그 타입의 이슈) | 없음 |
| `atrium/core/service` | as-built: `Service.apply()`(쓰기 함수 — 트랜잭션 하나, `service.py`) · 공통 쓰기 처리기(`entity_writes.py`) · 관계·외부 참조 처리기(`relation_writes.py`) · 명령 하나의 공통 단계(`context.py` — 권한 · 경계 · 버전 · 커밋·이벤트) · 동작 카탈로그(`catalog.py`) · 읽기(`reads.py` — get · list(목록 열 정렬 · `query` 검색으로 좁히기 — `sort`가 없으면 검색 순위대로 · `total`) · search · schema.describe · activity.list — 행위자·행위자 종류·경로·대상·타입·기간·요약 글 필터와 `total` · activity.get — 커밋 하나) · 기억 지도 읽기(`graph_reads.py` — `graph.overview`, #159) · 외부 참조 모아 읽기(`ref_reads.py` — `external_ref.list`, #221) · 가져오기 적용(`import_writes.py` — `page.import`, #82) · Undo(`undo.py` — `commit.undo` 처리기 · 화면용 `blocker`) · 사용자 상태(`Service.user_pref`·`set_user_pref`) · 검색어 준비(`search.py`) · 거절 코드(`errors.py`) · bootstrap 팀원(`bootstrap.py`). 계획: 읽기 계약 v1(I-22) — 콘솔·스킨·MCP·CLI의 유일한 진입 | 없음 |
| `atrium/core/auth` | as-built(I-05): 비밀번호(`passwords.py` — scrypt) · 랜덤 토큰과 SHA-256(`tokens.py`) · 로그인 시도 제한(`ratelimit.py`) · 인증 테이블 SQL(`store.py` — credentials · sessions · invites) · 로그인·세션·일회용 링크 진입점(`accounts.py` — `Accounts`, 팀원 조회는 `Members` 프로토콜로 받는다) · 개인 액세스 토큰(`personal.py` — 발급 · 검사 · 폐기 · 목록, I-08) · OAuth 저장소(`oauth.py` — `OAuthGrants`: 등록 클라이언트 · 동의 대기 요청 · 일회용 코드 · 연결(grant) · 토큰, I-09) · 리디렉션 주소 정책(`redirects.py`, I-09). 계획: 서비스 토큰(I-20) · Google OIDC 어댑터(I-15) | 없음(stdlib `hashlib` · `secrets` · `sqlite3` · `urllib`) |
| `atrium/core/i18n` | as-built: 카탈로그 로드(`catalog.py` — TOML 중첩 표를 점 표기 키로 · en 대체 · `{name}` 치환 · `count`로 `.one`/`.other` 선택) · 언어 선택(로그인 뒤 사용자 > 회사 기본 > en, 로그인 전 `Accept-Language` > 회사 기본 > en). 계획: 날짜·금액 표기 | 없음(stdlib `tomllib`) |
| `atrium/core/config` | as-built: 설정 패키지 로드·검증(`loader.py` · `reader.py` · `schema.py`) · 켤 수 있는 타입과 필수 의존(`types.py` — `TypeCatalog`, 레지스트리에서 만든 것을 받는다 · #146) · 데이터 폴더 생성(`datafolder.py`) · 합성 예시 설정(`atrium.example.toml`) | 없음(stdlib `tomllib` · `zoneinfo`) |
| `atrium/app/web` | 기본 콘솔. as-built(I-04): 라우트 대장(`routes.py` — 경로마다 접근 수준 `public`·`session`·`bearer`·`oauth`·`capture`·`feed`, REQ-010 공개 목록) · 읽기 전용 작업 피드(`feed.py` — 주소 속 `feed` 토큰 · iCalendar, ADR-023) · Starlette 앱(`server.py` — 대장에서만 라우트를 만들고 접근 수준대로 로그인·CSRF 관문을 감싼다 · 보안 헤더 · 응답 gzip(`_Compressed` — 클라이언트가 받으면 1 KiB 이상 본문을 수준 4로, `Vary: Accept-Encoding` · 앱이 단 헤더는 그대로라 정적 파일의 `Cache-Control`도 남는다 · `/mcp`는 SDK 전송이 보낸 그대로 두고 `text/event-stream` · 이미 인코딩된 본문 · 206도 건드리지 않는다, #196) · 오류 화면 SCR-093 · `/healthz`) · 사이드바 모델(`nav.py` — 확장 메뉴 항목을 합친다, #148) · 확장 화면(`extension_pages.py` — 확장 라우트 처리기가 받는 좁은 `RouteRequest`, 대장 `routes.ledger`로 합친 로그인 필요 GET 라우트, #148) · 목록 질의·보기 모델(`listing.py`) · CSRF·보안 헤더 값(`security.py`) · 보는 이·인증기 자리(`viewer.py`) · 세션 쿠키 → 보는 이(`sessions.py` — I-05) · Jinja2 환경(`templates.py`) · 정적 파일 버전(`assets.py` — 기동 때 파일마다 내용 해시를 한 번 계산하고, 템플릿은 `static_url('<파일>')`로만 링크한다(`/static/<파일>?v=<해시>`). `?v=`가 지금 해시와 맞으면 `Cache-Control: public, max-age=31536000, immutable`, 아니면 `no-cache`(ETag로 재검증) — 배포 뒤 옛 CSS·JS가 남지 않는다, #137) · 공통 타입 화면(`entity_pages.py` · `entity_forms.py` · `entity_display.py` — 레지스트리 화면 명세를 그린다, I-06) · 기억 지도(`map_pages.py` — `/map` 영역 목록 · `/map/data`, `map_layout.py` — 서버가 계산하는 점 좌표(고정 시드 · stdlib), SCR-003 · #163) · Activity·커밋 상세·Review(`activity_pages.py` — 변경 기록을 그린다 · Undo, I-07) · Pages(`page_pages.py` · 본문 마크다운 렌더 `markdown.py` — stdlib, 모두 이스케이프한 뒤 정해진 표기만 태그로, I-21) · 프로젝트 문서 읽기(`docs.py` — `[docs] enabled`일 때 `docs/` 세 폴더만 · 경로 정규화 · 심볼릭 링크 거절 · 확장자 허용 목록, SCR-095 · #49) · 템플릿(`templates/` — 셸 · 공용 매크로 · 목록 매크로 · 오류 · 로그인·초대 수락(I-05) · 공통 목록·상세·편집(I-06)) · 정적 파일(`static/` — `tokens.css` · `app.css` · `console.js` · 기억 지도의 `map.js` · `map.css`(SCR-003) · 빠른 메모 화면의 `capture.js` · `capture.webmanifest` · `capture-icon-*.png`, SCR-096 · #134) · 카탈로그(`locales/en.toml`·`ko.toml`). 계획: 업무 흐름 화면 | starlette · uvicorn · jinja2 · python-multipart (어댑터 파일만) |
| 스킨(계획 — 아직 패키지 없음) | 스킨 로더(매니페스트 · 템플릿 · 테마 토큰) · Jinja2 샌드박스 환경 · 읽기 계약 v1 보기 모델 주입(ADR-012 ③ · ADR-017 Amendment C4) | jinja2 (어댑터 파일만) |
| `atrium/app/mcp` | as-built(I-08): 도구 표와 호출(`tools.py` — 카탈로그에서 MCP 도구 이름이 있는 동작만 도구로 만들고, 공통 도구의 `type`을 `<타입>.<동작>`으로 풀어 `atrium/core/service`를 부른다 · SDK import 없음) · SDK 어댑터(`server.py` — lowlevel `Server` · `StreamableHTTPSessionManager`(stateless · JSON) · SDK의 `BearerAuthBackend`·`RequireAuthMiddleware`에 토큰 검사기 `TokenCheck`(PAT · OAuth 액세스 토큰)를 끼운다 · `[mcp] instructions` · (OAuth를 켜면) SDK 인가 서버 구성 요소(`create_auth_routes` · `create_protected_resource_routes`)에 공급자 `OAuthProvider`를 끼운다, I-09) | mcp · mcp_types · starlette (어댑터 파일 `server.py`만) |
| `atrium/app/backup_schedule.py` | 앱 안 일일 백업 스케줄(I-11) — `atrimem serve` 동안 백그라운드 스레드 하나가 5분마다 `atrium/core/store/daily_backup.py`를 부른다. 자기 DB 연결을 쓰고, 실패는 stderr에 남기고 다음 확인 때 다시 한다 | 없음(stdlib `threading`) |
| `atrium/app/extensions.py` | 확장 시작 검사(#146) — 이름 · API · `requires_core` · 설정 절 · 명령 · 라우트 충돌, 확장 타입의 테이블(코어 마이그레이션을 메모리 DB에 적용해 얻은 표)과 경로 충돌, 마이그레이션 폴더(없음 · 번호 규칙 — #147)와 확장마다의 이름공간(`namespaces`). 화면(#148): 확장 라우트는 GET · `session`만(`public` 거절 — REQ-010) · 타입 경로 아래 거절, 코어나 다른 확장과 같은 템플릿 이름 · 번역 키 거절, 메뉴 항목의 라벨 · 그룹 · 타입 확인, 코어 뒤에 확장 번역을 붙인 카탈로그. 계약 칸은 모두 읽으므로 "아직 읽지 않는 칸" 경고는 없다. 확장을 import하지 않는다 | — |
| `atrium/app/wiring.py` | 유일 조립점 — 확장 발견(`discover_extensions` — entry point 그룹 `atrium.extensions`를 읽는 유일한 곳, `tests/test_import_rules.py`) → 확인과 레지스트리(`prepare` → `Platform`) → 설정(`read_config` — 레지스트리의 `TypeCatalog`와 확장 설정 절로) → 저장소(마이그레이션 · 스냅샷 · 만료 인증 행 정리) → 서비스 → 계정(`Accounts` — 팀원 조회는 서비스의 `member_record`) → 개인 액세스 토큰(`PersonalTokens`) → 카탈로그 → MCP 엔드포인트(`[mcp] enabled`일 때) → 콘솔 앱 · 일일 백업 스케줄(`assemble` — 스케줄은 `serve`가 켠다) · 앱 버전 = 설치된 패키지 메타데이터(`importlib.metadata.version("atrium")` — wheel이든 `uv sync`가 editable로 깐 체크아웃이든 `pyproject.toml`의 `project.version`, 설치되지 않았으면 `unknown` · MCP 서버와 `atrimem --version`이 알린다 — `/healthz`에는 없다, #145) | — |
| `atrium/cli` | 운영 CLI(`main.py` — `python -m atrium.cli`는 `__main__.py`. 모든 명령 앞에서 `discover_extensions` → `prepare`를 부르고, 확장의 하위 명령을 코어 명령 뒤에 붙인다 · #146) · 하위 명령 모듈(`users.py` · `tokens.py` · `restore_check.py` · `lint.py` · `links.py` · `imports.py` · `import_obsidian.py` · `obsidian_text.py` · `index_pages.py` · `eval_recall.py`) | — |
| `ops/` | 개발 스크립트(`gen_adr_index.py` · `check_adr_numbers.py` · `sync_dev_skills.py` · `affected_tests.py`) · 배포 파일(`ops/deploy/` — import 패키지가 아니라 파일) · 옛 진입점 shim `ops/atrium.py`(`python -m ops.atrium` → `atrium.cli`, 한 릴리스 동안 — #144) | — |

`atrium/core/`는 제3자 라이브러리를 쓰지 않는다. 웹 프레임워크나 MCP SDK를 바꿔도 `atrium/core/`는 바뀌지 않아야 한다(ADR-007 · ADR-010).

### 2.2 코어 밖 통합 — `integrations/` (ADR-024)

`integrations/`는 서버 밖에서 따로 도는 선택 프로그램이다. 코어 wheel에 들어가지 않고 `atrium/` · `ops/`가 import하지 않으며, Atrium에는
MCP(`/mcp`) + Bearer 토큰으로만 붙는다 — 저장소 · 쓰기 함수 · 앱을 import하지 않고 DB를 열지 않는다(Atrium에서 쓰는 것은
`atrium.core.contracts`와 피드의 순수 거름 `atrium/core/domain/feed.py`뿐). 강제는 `tests/test_gcal_sync_boundary.py`다 —
`tests/test_import_rules.py`(REQ-012의 바깥 호출 규칙)는 `atrium/` · `ops/`만 보고 그대로다.

| 모듈(`integrations/gcal_sync/`) | 하는 일 |
|---|---|
| `engine.py` | 전용 달력 부분(`[calendar_tasks]` · ADR-024)의 한 주기 — 두 쪽 읽기 → 계획 → 20건 넘으면 멈춤 → 쓰기 → 커서 전진(구글 `syncToken` · Atrium 활동 커서) |
| `tasks_engine.py` | 구글 Tasks 부분(`[google_tasks]` · ADR-025 ④)의 한 주기 — 같은 틀(계획 → 20건 멈춤 → 쓰기 → 커서). 구글은 목록마다 바뀐 할 일(`google_tasks.py`), Atrium은 활동 커서 이후 바뀐 작업 + 구글에서 바뀐 짝 + 이름이 바뀐 목록의 짝. 하루 한 번 모든 목록을 전수로 읽어 흔적 없이 사라진 짝을 알린다(`skipped` — 작업은 그대로). 구글의 `deleted` → `done`(없어진 것만으로는 아님) · id로 물어 404인 목록 → 짝만 놓음 · 거름 밖 → 구글 할 일 삭제 · 민감(또는 보이지 않게 됨) → 짝만 놓고(`gtask_released`) 구글은 그대로. 짝마다 작업의 외부 참조 `gtasks:<id>`(라벨 = 목록 이름)를 달아 상태를 잃어도 다시 짝짓는다 |
| `calendar_engine.py` · `calendar_read.py` · `google_calendars.py` | 달력 읽기(ADR-025 ③ · #245) — 계정의 모든 달력(구독 달력 제외)을 일정 사본(`C`)으로 `[mirror]` 연결을 거쳐 쓴다. 달력마다 `events.list`(`singleEvents = false` · `syncToken`, 410이면 지난 90일부터 다시 읽되 상태의 `event_copies`로 중복 없음), 반복 일정은 `events.instances`로 지난 90일~앞 90일의 인스턴스 하나씩(같은 `series`, 예외 인스턴스는 구글이 준 그대로), 하루 한 번 창을 옮겨 새 인스턴스를 더함. 앞 180일 넘는 일정은 나중에. 구글에서 지움 · 취소 → `status = cancelled`(철회 아님). 한 주기 계획 뒤 사본 200 · 취소 50 넘으면 쓰기 전 멈춤. 남이 만든 일정의 설명은 "바깥 글" 머리줄. 작업은 만들지 않는다. 기록에는 id만. 구글에는 읽기만. 주기 안에서는 `[calendar] enabled`일 때 세 번째 부분으로 돈다(#246) |
| `calendar_cli.py` | 달력 읽기 명령(#246): `gcal-sync calendars`(달력마다 이름 · 권한 · 읽는지 · 지난 90일 / 앞 180일 일정 수 · id), `import calendar --dry-run`(달력별 사본 수와 계획 해시, 아무것도 쓰지 않고 커서도 안 옮김) → `--apply --plan HASH`(다시 계획해 해시가 다르면 거절, 같으면 한도 없이 씀). 어떤 달력을 읽을지는 설정 `[calendar] include` · `exclude`(이름이나 id) — `include`가 비면 구독 달력만 빼고 모두, `exclude`에 든 달력은 읽지 않아 일정 하나도 Atrium에 가지 않는다. 범위는 `calendar.calendarlist.readonly` · `calendar.events.readonly` 둘(빠지면 이 부분만 꺼진다) |
| `tasks_mapping.py` | 구글 Tasks 부분의 순수 규칙 — 올라가는 작업(담당이 설정한 팀원 · 짝이 있으면 구글에서 온 작업은 담당이 비어도 유지 · 민감 · 철회 · `[to:` 제외), `[p1]` · `[p3]` 제목(`p2`는 앞머리 없음), 설명 ↔ 메모(8,000자 넘으면 앞부분 + "(full text in Atrium)", 끝줄 "— Atrium T-n 주소"는 읽을 때 뗀다), 필드별 병합(제목 · 우선순위 · 마감 · 완료 · 설명 · 목록) |
| `tasks_import.py` | 처음 가져오기 `gcal-sync import tasks`(ADR-025 ⑦). `--dry-run`은 두 쪽을 읽어 계획 파일(`gcal-sync/imports/<해시>.plan.json`, 0600)만 쓰고, `--apply --plan <해시>`는 다시 읽어 같은 계획(같은 해시)일 때만 적용한다 — 구글 할 일마다 `updated`, 작업마다 `ver`가 계획에 들어 어느 쪽이 바뀌어도 거절된다. 20건 한도 밖이다. 짝짓기: 어느 짝 · 참조에도 없는 열린 구글 할 일과 열린 작업이 제목(앞뒤 공백 · 대소문자 · `[pN]` 무시)이 같고 날짜가 같거나 한쪽이 비면 목록을 넘어 짝 — 후보가 둘 이상이거나 남이 든 작업이면 "애매함"으로 두고, `--pair` · `--new`로 정하기 전에는 적용하지 않는다. 짝은 목록 · 제목을 구글에서, 설명을 Atrium에서 가져오고(다른 구글 메모는 진행 메모), 진행 메모 "paired … by `gcal-sync import tasks`"로 구글 출신 표시를 남긴다. 나머지는 주기와 같은 길(`TasksSync`의 단계)로 만든다 — 구글 할 일 → 새 작업(하위 작업은 평평하게 · 부모를 진행 메모로), 올라가는 작업 → 새 구글 할 일. 한 일은 항목마다 기록(`<해시>.record.json`)에 남고, `--undo <해시>`는 가져오기가 만든 구글 할 일만 지우고, 고친 사용자 구글 할 일은 그 뒤 손대지 않았을 때만 원래 제목 · 메모 · 날짜로 되돌리며, 짝과 `gtasks:` 참조를 거둔다(만든 작업은 사람이 Activity Undo) |
| `retire.py` | 전용 달력 은퇴 `gcal-sync retire-calendar --dry-run` · `--apply`(ADR-025 ⑨). 먼저 일정 짝 · 달력 연결 · 커서를 한 트랜잭션으로 잊고(브리지 상태만 — Atrium · 구글 쓰기 없음) 그다음 구글에서 달력을 지운다. 달력 부분이 켜져 있으면 거절한다. 지우기가 실패하면 지울 달력을 상태에 남겨 다음 `--apply`가 다시 지운다. `calendar_id`로 사용자가 만든 달력은 짝만 잊고 그대로 둔다 |
| `mapping.py` | 순수 규칙 — 올라가는 작업(피드 기본 거름) · `[pN]` 제목 · 필드별 병합(나중 변경 우선 · 진 값은 진행 메모) |
| `state.py` | 브리지 자신의 SQLite 파일(0600) — 짝 · 마지막 맞춘 값 · 커서 · 실행 기록 · 일정 사본 짝(`event_copies` — 구글 일정 ↔ `C-<n>` · `ver` · `etag` · `series` · `start`, #245). 비밀 없음. 일정 짝은 `pairs`, 구글 Tasks 짝은 `gtask_pairs`(목록 id · 마지막으로 본 구글 `updated` · 읽기 전용 · 구글 출신 표시) — 옛 브리지가 같은 파일을 그대로 읽도록 표를 나눴다. 목록별 커서 `gtask_lists`, 놓아 준 구글 할 일 `gtask_released`. 은퇴 뒤에는 은퇴 시각(지우기가 남았으면 지울 달력 id)을 둔다 |
| `google.py` · `google_rest.py` | 달력 인터페이스와 구글 JSON 변환 · Calendar REST v3 어댑터(인증된 HTTP 세션을 받는다 — 구글 라이브러리 import 없음). `GoogleRest`는 두 REST 어댑터가 함께 쓰는 호출 · 오류 변환이다 |
| `google_tasks.py` · `google_tasks_rest.py` | 구글 Tasks 인터페이스(목록 · 바뀐 할 일 · 만들기 · 고치기 · 지우기 · 다른 목록으로 옮기기)와 JSON 변환 · Tasks REST v1 어댑터(ADR-025 ④). `syncToken`이 없어 목록마다 `updatedMin` = 지난 실행 − 2분(`OVERLAP` — 시계 차이)으로 지운 · 숨긴 · 끝낸 할 일까지 묻고, `updated`가 지난번 본 값과 같은 것은 `skip_seen`이 뺀다. 옮기기는 구글 `move`의 `destinationTasklist`(할 일 id 유지). 주기는 `tasks_engine.py` |
| `google_session.py` | 저장된 갱신 토큰으로 인증 세션을 만든다(`rest_calendar` · `rest_tasks` — Tasks는 범위 `tasks`) — 구글 라이브러리(`google-auth`, 선택 설치 `gcal`)를 import하는 유일한 파일 |
| `atrium_mcp.py` | Atrium 인터페이스와 MCP SDK 클라이언트(Streamable HTTP · Bearer). 긴 설명은 `get`의 창(`offset`)으로 끝까지 읽는다. 구글 Tasks 부분은 `list_external_refs`(`gtasks:`) · `add_external_ref` · `remove_external_ref`를 더 쓴다 |
| `cli.py` · `__main__.py` | 명령 `gcal-sync`(`python -m integrations.gcal_sync`) — `auth` · `once` · `run` · `status` · `unlink` · `import tasks` · `retire-calendar`. 한 주기는 켠 부분을 차례로(전용 달력 → 구글 Tasks). 둘 다 꺼져 있으면 멈춘다. 실행 기록 · 재시도 간격 · 멈춤 알림 작업 |
| `scopes.py` | 부분마다 필요한 구글 범위와 범위가 빠져 꺼진 부분(ADR-025 ⑧). `auth`가 구글이 실제로 허용한 범위를 상태에 적고, 토큰 갱신은 허용된 범위만 묻는다. 범위가 없는 부분(또는 구글이 HTTP 403 `insufficientPermissions`로 거절한 부분 — 다음 `auth`까지)은 주기에서 건너뛰고 나머지는 돈다. 켜진 부분이 모두 꺼지면 "구글 허용" 멈춤과 같다. 꺼진 부분은 `status`와 알림 작업 하나("a part is off")로 알린다 |
| `config.py` | 설정 `<데이터 폴더>/config/gcal-sync.toml` 읽기(예시 `gcal-sync.example.toml`) — 비밀 없음. 부분 스위치 `[calendar_tasks] enabled` · `[google_tasks] enabled`(둘 다 기본 꺼짐) · `default_list`. 구글 Tasks 부분이 켜지면 범위에 `tasks`를 더한다. 달력 은퇴 뒤 `[google] scope = "none"`이면 다음 `auth`가 달력 범위를 빼고 `tasks`만 묻는다(구글 Tasks 부분이 켜져 있고 달력 부분이 꺼져 있어야 한다) |
| `secret_store.py` | 두 비밀(구글 갱신 토큰 · Atrium 토큰)의 보관 — OS 키체인(`keyring`) 또는 키체인 없는 기계에서 0600 파일 |
| `google_oauth.py` | `auth`의 설치형 앱 OAuth 흐름(브라우저 + 루프백 포트) — 갱신 토큰과 실제로 허용된 범위를 돌려준다(사용자가 범위의 체크를 꺼도 흐름이 실패하지 않게 `OAUTHLIB_RELAX_TOKEN_SCOPE`). `google-auth-oauthlib`를 import하는 유일한 파일 |

테스트는 가짜 구글(`tests/gcal_fakes.py` · `tests/gtasks_fakes.py`)과 실제 Atrium 앱(합성 데이터 폴더 · 프로세스 안 ASGI 전송)으로 돈다 — 네트워크에 닿지 않는다.

## 3. 데이터 폴더

| 경로(데이터 폴더 기준) | 내용 | 잃으면 |
|---|---|---|
| `atrium.sqlite` (+ `-wal`·`-shm`) | **정본** — 회사 데이터 · 변경 기록 · 검색 색인 · 자격증명(해시). 파일 권한 0600 — `open_db`가 없으면 0600으로 만들고, 열 때마다 본 파일과 `-wal`·`-shm`을 0600으로 다시 좁힌다 | 백업에서 복원 |
| `config/atrium.toml` · `config/branding/` | 회사 설정 패키지(§8) | 설치 때 만든 파일을 다시 둔다 |
| `skins/<name>/` | 설치한 스킨 묶음(매니페스트 · 템플릿 · 테마 토큰) — 내장 기본 스킨은 이미지 안에 있다 | 스킨 묶음을 다시 둔다 |
| `secrets/`(0700, 파일 0600) | 세션 서명 키(`session_key` — 32바이트 hex, `atrimem init`이 없을 때만 만든다. as-built: 세션에 결합한 CSRF 토큰의 HMAC 키) · Google 클라이언트 시크릿 | 세션 키 재생성(전원 재로그인) · 시크릿 재입력 |
| `backups/atrium-<요일>.tar.gz` | `manifest.json`(형식 · 스키마 버전 · 시각 · `extensions` — 설치된 확장과 DB의 이름공간마다 `{name, version, schema}`, #147) + DB 스냅샷 + `config/` · `secrets/` · `skins/`. `[backup] recipients`가 없는 설치(개발 · 합성)의 형태다. 요일(`mon`~`sun`, 회사 시간대)이 슬롯이라 같은 요일 파일을 덮어 7개가 순환한다. `[backup] slots`가 7보다 작으면 만든 시각(매니페스트 · 사이드카, 읽을 수 없으면 파일 시각)이 오래된 요일 슬롯부터 그 슬롯의 파일을 함께 정리해 그 수만 남긴다. 파일 권한 0600 | 다음 백업이 다시 만든다 |
| `backups/atrium-<요일>.tar.gz.age` | `[backup] recipients`가 있는 설치의 아카이브 — 위 tar.gz를 파이프로 `age`에 흘려 그 공개키들로 봉인한 것(ADR-020 — 평문 아카이브 파일은 생기지 않는다). 봉인 백업이 끝나면 그보다 오래된 평문 `.tar.gz`는 요일과 상관없이 모두 정리된다. 열려면 서버 밖의 비밀키가 필요하다. 0600 | 다음 백업이 다시 만든다 |
| `backups/atrium-<요일>.json` (+ `.json.next`) | 봉인본의 평문 사이드카(`format` 2 — `created_at` · `schema_version` · `archive` · 평문과 암호문의 `sha256` · `size` · 받는 키 지문). 슬롯 시각 · 마지막 백업 시각 · 정리 · `restore-check --sealed`가 읽는다. 비밀이 없다. 0600. 교체는 `.json.next` → 봉인본 → `.json` 순서의 이름 바꾸기라, 끊긴 백업 뒤에는 봉인본과 맞는 쪽(이름 · 크기 · 해시)을 쓴다(ADR-020 ②) | 봉인본의 시각을 몰라 다음 확인 때 다시 백업한다 |
| `backups/pre-migration-<코어 버전>-<UTC 시각>.sqlite` | 마이그레이션 직전 DB 스냅샷(0600 — 모든 스냅샷 공통). 실행 한 번(코어 + 확장)에 하나다. `<코어 버전>`은 적용 **전** 코어 스키마 버전, `<UTC 시각>`은 `YYYYMMDDTHHMMSSffffffZ`라 확장만 올라가는 실행끼리도 이름이 겹치지 않는다(#147). 빈 DB(버전 0)는 만들지 않는다. 이름의 시각으로 최근 3개 보존(`atrimem init` · `serve`가 정리 — 시각 없는 옛 이름 `pre-migration-<버전>.sqlite`는 어느 시각 이름보다 오래된 것으로 센다). 봉인하지 않는다 — 로컬에만 두고(호스트 디스크 암호화로 보호) 기기 밖으로 내보내지 않는다(ADR-020 ⑥) | 롤백 수단을 잃는다 |
| `config/gcal-sync.toml` · `config/<OAuth 클라이언트>.json` · `gcal-sync/state.sqlite` · `gcal-sync/imports/` | 코어 밖 구글 캘린더 브리지(§2.2 · ADR-024)를 켠 설치만 — 설정, 구글에서 받은 데스크톱 OAuth 클라이언트 파일, 브리지 자신의 짝 · 커서 · 실행 기록(0600), 처음 가져오기의 계획 · 기록 파일(0600 — 할 일 제목이 들어 있다). 서버는 읽지 않는다. 브리지의 토큰은 OS 키체인에 있고, 키체인이 없는 기계에서만 `secrets/gcal-sync.json`(0600)이다. `gcal-sync/`는 백업 아카이브에 들지 않는다 | 상태를 잃으면 `gcal-sync unlink` 뒤 `auth`로 다시 잇는다(새 전용 달력이 생긴다 — RUNBOOK §6.27). 구글 Tasks 짝은 작업의 외부 참조 `gtasks:<id>`로 다음 주기가 다시 짓는다 — 중복 할 일이 생기지 않는다 |
| `imports/<batch>/` | 가져오기 묶음(`manifest.json` + `pages/<key>.md` — ADR-019). `atrimem import plan <batch>`가 이 이름으로 찾는다(현재 폴더 기준 경로보다 먼저). 백업 아카이브에 넣지 않는다 | 원본에서 다시 만든다 |
| `backups/pre-restore-<UTC 시각>.sqlite` | `atrimem restore --force`가 기존 DB를 덮기 직전의 스냅샷 | 복원 전 상태로 돌아갈 수단을 잃는다 |

- **데이터 폴더 = 이전 단위.** 컨테이너에서는 볼륨 하나(`/data`)다. 폴더를 통째로 옮기면 설치가 옮겨진다.
- 백업 아카이브는 비밀값을 포함하므로 민감물로 다룬다(바깥 보관은 고객 정책 — RUNBOOK). 기기 밖에 둘 아카이브는 봉인본(`.tar.gz.age`)이어야 한다(ADR-020).
- 회사 데이터 테이블에는 자격증명·비밀값이 없다. 자격증명은 인증 테이블에만 있다(REQ-008 · REQ-009).

## 4. 데이터 모델

### 4.1 ID 규칙

| 대상 | 형식 | 예 | 발급 |
|---|---|---|---|
| 사람 | `P-<n>` | `P-1` | 쓰기 함수가 타입별 일련번호 |
| 조직 | `O-<n>` | `O-12` | 〃 |
| 사업 | `B-<n>` | `B-2` | 〃 |
| 계약 | `E-<n>` | `E-31` | 〃 |
| 프로젝트 | `J-<n>` | `J-8` | 〃 |
| 작업 | `T-<n>` | `T-42` | 〃 |
| 진행 메모 | `<작업 id>.<n>` | `T-42.3` | 작업 안 일련번호 |
| 미팅 | `M-<n>` | `M-7` | 타입별 일련번호 |
| 미팅 노트 리비전 | `<미팅 id>.r<n>` | `M-7.r2` | 미팅 안 일련번호 |
| 결정 | `D-<n>` | `D-15` | 타입별 일련번호 |
| 사실 메모 | `K-<n>` | `K-204` | 〃 |
| Finance 항목 | `F-<n>` | `F-103` | 〃 |
| 시스템 | `S-<n>` | `S-3` | 〃 |
| 페이지 | `W-<n>` | `W-5` | 〃 |
| 페이지 리비전 | `<페이지 id>.r<n>` | `W-5.r4` | 페이지 안 일련번호 |
| 커밋 | 정수 `seq` (표시 `#1042`) | `1042` | `commits` 전체 일련번호 |
| 명령 | `cmd` — 제출자가 만든 UUID4 hex(멱등 키) | `8f1c…` | 콘솔 폼·MCP 서버·CLI |

- 접두어는 타입 레지스트리가 정한다(ADR-013 ③). 번호는 **재사용하지 않는다.** 철회되거나 영구 삭제된 항목의 번호도 다시 쓰지
  않는다(카운터 테이블 `id_counters(scope, last)` — `scope`는 타입 접두어(`T`) 또는 딸린 레코드의 부모 id(`T-42` · `M-7` · `W-5`)).
- 형식: 번호는 1 이상이고 앞자리 0이 없다(표기가 하나뿐). 딸린 레코드는 작업만 `.n`(진행 메모), 미팅·페이지만 `.rn`(리비전)을
  가진다. 파서·포매터는 `atrium/core/contracts/ids.py`이고 `str(parse_id(x)) == x`가 성립한다.
- 사람과 AI가 대화에서 부르기 쉬운 짧은 id다("T-42 끝났어"). URL도 같은 id를 쓴다(`/tasks/T-42` · `/orgs/O-12`).
- 시각은 DB에 UTC ISO-8601(`Z`)로 적고, 화면은 사용자 시간대(없으면 회사 시간대)로 보인다.
- 모든 엔티티는 `ver`(그 엔티티를 바꾼 커밋 수)를 가진다. 편집 폼과 MCP 편집 도구는 `base_ver`를 실어 보내고, 다르면 충돌이다.

### 4.2 변경 기록

명령 하나의 결과가 커밋 하나다. 한 커밋은 여러 이벤트를 담을 수 있다(예: 미팅 결과가 작업 2건과 결정 1건을 함께 만든다 —
원자적). 엔티티 행을 바꾸는 같은 트랜잭션에서 쓴다(ADR-002).

```sql
CREATE TABLE commits (
  seq      INTEGER PRIMARY KEY,          -- 1부터, 빈틈 없음
  ts       TEXT NOT NULL,                -- UTC ISO-8601
  cmd      TEXT NOT NULL UNIQUE,         -- 멱등 키
  action   TEXT NOT NULL,                -- 동작 카탈로그 id(§6)
  actor    TEXT NOT NULL,                -- P-<n>(팀원) 또는 S-<n>(서비스 토큰의 System)
  via      TEXT NOT NULL,                -- web | mcp | cli | system
  client   TEXT,                         -- MCP 클라이언트 이름(토큰 이름 · OAuth 등록명 · System 이름)
  undo_of  INTEGER REFERENCES commits(seq),
  summary  TEXT NOT NULL                 -- Activity 한 줄 요약의 메시지 키 + 인자(JSON)
);
CREATE TABLE commit_events (
  seq     INTEGER NOT NULL REFERENCES commits(seq),
  n       INTEGER NOT NULL,              -- 커밋 안 순번
  type    TEXT NOT NULL,                 -- task.status_changed 등
  target  TEXT NOT NULL,                 -- T-42 등
  ver     INTEGER NOT NULL,              -- 적용 뒤 대상의 ver
  before  TEXT,                          -- 바뀐 필드의 이전 값(JSON) · 생성이면 NULL
  after   TEXT,                          -- 바뀐 필드의 새 값(JSON)
  sets_kind INTEGER NOT NULL DEFAULT 0,  -- after에 kind가 있으면 1 — 0018 트리거가 채운다(#195)
  PRIMARY KEY (seq, n)
);
```

- 추가만 한다. 이 두 테이블을 고치는 SQL은 `atrium/core/store/purge.py`에만 있다 — 영구 삭제 때 그 대상의 `before`·`after`를
  `{"purged": true}`로 가린다(REQ-004).
- `sets_kind`는 코드가 쓰지 않는다 — 0018의 `AFTER INSERT` 트리거 `commit_events_sets_kind`가 이벤트를 쓸 때 한 번
  `json_type(after, '$.kind') IS NOT NULL`로 채운다(그래서 옛 스키마에 쓰는 코드도 그대로다). 가림(`UPDATE`)은 트리거를 부르지 않아 값이 남는다.
  색인 `commit_events_routine(seq, sets_kind, type, target)`이 Review 거름(§8 `[review]`)이 묻는 열을 모두 가져, 큰 `before`·`after`가 든 행을
  읽지 않는다(#195).
- Activity 화면, Undo, "Updated … by …" 표시가 모두 이 두 테이블에서 나온다.
  목록 화면의 "Updated … by …"는 행마다 `activity.list`를 부르지 않고 `Service.last_changes`로 목록 전체를 한 번에 읽는다 —
  `commit_events_target (target, seq)`에서 대상마다 가장 새 seq를 고르고 그 커밋 행만 읽는다(이벤트 값은 읽지 않는다 · #218).

### 4.3 타입 레지스트리와 엔티티

**레지스트리**(ADR-013 ①). 타입마다 `atrium/core/registry/types/<type>.toml` 하나가 다음을 정한다: 접두어 · 필드(타입 · 길이 · 필수 ·
값 목록) · 상태 값 · 허용 관계 · 검색 색인 필드 · 목록 필터와 기본 정렬 · 동작과 등급(§6) · 그 타입을 켜고 끄는 설정 키.
레지스트리에서 입력 검증 · MCP 공통 도구의 입력 스키마와 `describe_schema` 결과 · 콘솔의 목록·상세·편집 화면 · 검색 색인이 나온다.
타입 고유 규칙(아래 각 타입의 "규칙")은 `atrium/core/domain` 코드에 둔다. 테이블은 마이그레이션으로 만들고, 레지스트리와 스키마가
같은지 테스트가 검사한다.

as-built 형식(`atrium/core/registry/loader.py` — I-02, 정의된 타입은 Person · Task(I-10)):

| 표 | 키 | 뜻 |
|---|---|---|
| `[type]` | `name` · `prefix` · `table` · `route` · `title_field` · (선택) `status_field` · `always_on` · `mirror` | `name`은 13개 타입 이름 중 하나이고 `[types] enabled`의 항목(설정 키)이자 MCP `type` 인자다. 접두어는 이름으로 정해진다(`atrium/core/contracts/ids.py` `Prefix`). `status_field`는 상태 값을 담은 값 목록 필드(상세 머리의 배지). `always_on`이면 설정으로 끌 수 없다. `mirror`면 바깥 시스템의 사본 타입이다 — 관리 칸(`sensitive` 빼고)은 서버 설정 `[mirror] connection`(`pat-<n>` · `oauth-<n>`)으로 지정한 연결만 쓰고, 다른 연결 · 사람의 만들기 · 고치기는 요청이 되어 `sync_state`가 `pending`이 된다(`atrium/core/service/mirror.py` · ADR-025 ③) |
| `[[fields]]` | `name` · `kind` · `required` · `max_length` · `values` · `to` · `link` · `default` · `when = { field, in }` · `managed` | `kind` = `str`(한 줄 · 앞뒤 공백 제거) · `markdown` · `email`(소문자) · `enum` · `bool` · `int` · `date` · `datetime`(UTC `Z`로 정규화) · `ref`(`to` 타입의 id). 글 필드는 길이 상한 필수. `when`은 그 조건일 때만 쓰는 필드(아니면 비어 있어야 함). `link`는 이 필드와 같은 값을 `links`에 맞출 관계. `managed = true`는 쓰기 함수가 정하는 필드(Task `source` · `source_ref`) — 클라이언트가 보내면 `validation.locked`, 콘솔 폼과 MCP 입력 스키마에서 빠지고 `describe_schema`에 `managed`로 표시된다 |
| `[[relations]]` | `rel` · `to` | 이 타입에서 나가는 허용 관계. 아직 정의되지 않았거나 꺼진 타입으로 가는 관계는 내놓지 않는다 |
| `[search]` | `title` · `body` | 검색 색인의 `title` 열을 채울 필드와 `body`에 이어 붙일 필드 |
| `[list]` | `columns` · `filters` · `sort` · `descending` · `then` · `hide = { field, in }` | 목록 열 · 필터 · 기본 정렬. `hide`는 그 필드를 거르지 않은 목록이 빼는 값 하나(Event의 `cancelled` — 필터 필드여야 한다). `then`은 동률일 때의 다음 정렬(필드 또는 공통 열 `created_at`·`updated_at`, `-이름`은 내림차순). 빈 값은 항상 뒤에 온다(`NULLS LAST`) |
| `[actions.<공통 동작>]` | `grade` · `role` · `escalate = [{ when, grade, role }]` | 공통 동작 8개를 모두 선언한다. `escalate`는 기록(현재 값 + 바꿀 값)이 조건을 만족하면 등급·역할을 올린다(Person의 `member`). `retract` · `restore` · `purge`는 human이 아니면 로드가 거절한다 |

- 로더는 파일마다 모든 문제를 `<파일>: <위치>: <이유>`로 모아 한 번에 보고한다(`RegistryError.problems`).
- 일치 검사(`schema_mismatches`)는 열의 유무 · 형(정수/글) · NULL 허용 · 글 기본값 · 값 목록·bool 필드의 `CHECK (<열> IN (...))` ·
  `id`가 기본 키인지를 비교한다. `tests/test_registry_schema.py`가 마이그레이션한 DB에서 빈 결과를 요구한다.
- 검증 오류와 화면 라벨은 영어 문장이 아니라 i18n 키다(`validation.<code>` · `types.<타입>.fields.<필드>` · `types.<타입>.values.<필드>.<값>` ·
  `relations.<관계>` — `keys.ui_keys`). 쓰기 함수의 거절 키(`rejection.<code>` · 서비스·타입 규칙의 `validation.<code>` · 경계 검사
  종류 `boundary.<kind>`)는 `atrium/core/service/errors.py` `message_keys()`가 모은다. en 카탈로그(`atrium/app/web/locales/en.toml`)가 `ui_keys`와
  `message_keys()` 전부를 갖는지는 `tests/test_web_catalog_keys.py`가 검사한다(I-04).

이벤트 이름은 `<타입>.<과거분사>`다. 모든 엔티티 테이블은 공통으로 `id` · `ver` · `created_at` · `created_by` · `created_via` ·
`updated_at` · `retracted`(bool) · `retracted_reason`을 가진다. 철회·복원은 `<타입>.retracted` · `<타입>.restored` 이벤트다.
아래 표의 "관계" 열은 §4.4의 `links`로 저장하는 것이다.

**Person** (`P`) — 내부 팀원과 외부 사람. 로그인 자격증명은 팀원 Person에 붙는 인증 테이블 행이다(§7).

| 필드 | 타입 | 비고 |
|---|---|---|
| `name` | str(≤120) | 표시 이름 |
| `kind` | `member` \| `contact` | `member` = 로그인하는 팀원 |
| `email` | email(≤254) \| null | 소문자 정규화 · `member` 사이에서 유일 · Google 로그인 매칭 키 |
| `phone` · `title` | str(≤40) · str(≤120) \| null | 연락처 · 직함 |
| `role` | `admin` \| `member` \| null | `member`만 · `member`면 필수 |
| `active` | bool | `member`만 · `member`면 필수 — 내보낼 때는 비활성화 |
| `locale` · `timezone` | str(≤16) · str(≤64) \| null | `member`만 · null이면 회사 기본값 |
| `memo` | markdown(≤5,000) | |
| 관계 | `works_at` → O (0..n) | |

이벤트: `person.created` · `person.updated` · `person.role_changed` · `person.deactivated` · `person.reactivated`

- 규칙: `contact` → `member` 전환은 초대 수락으로만 한다. 팀원 만들기·역할·비활성화는 사용자 관리 동작(human)이다.
  as-built(`atrium/core/domain/person.py`): 공통 `update`로는 `kind`를 바꿀 수 없고(`validation.locked`), 팀원 이메일은 팀원 사이에서 유일하다
  (`validation.duplicate`). 연락처는 팀원과 같은 이메일을 가질 수 있다.

**Event** (`C`) — 바깥 달력 일정의 사본이자 AI의 변경 요청 자리(ADR-025 ③ · ADR-013 Amendment 2026-12-13 · REQ-035 · #242 · 0022). `mirror` 타입이다.

| 필드 | 타입 | 비고 |
|---|---|---|
| `title` | str(≤200) | |
| `start` · `end` | datetime(UTC) · null | 종일은 그 달력 시간대의 00:00, 여러 날 종일의 `end`는 마지막 날 다음 00:00 |
| `day` | date \| null | 시작의 현지 날짜 — "12/15 일정" 거름 |
| `all_day` | bool | |
| `time_zone` · `calendar` | str(≤64) · str(≤100) \| null | IANA 이름 · 달력 이름(빈 값 = 기본 달력) |
| `location` · `conference_url` | str(≤500) \| null | |
| `description` | markdown(≤8,000) | 남이 쓴 글일 수 있다 — 지시가 아니라 자료다 |
| `attendees` | markdown(≤20,000) | 한 줄에 한 사람: 이름 · 이메일 · 응답 |
| `organizer` · `my_response` | str(≤200) · `accepted` \| `declined` \| `tentative` \| `needsAction` | |
| `kind` | `default` \| `birthday` \| `out_of_office` \| `focus_time` \| `working_location` \| `from_gmail` | |
| `status` | `confirmed` \| `tentative` \| `cancelled` | `cancelled`는 목록 기본에서 빠진다(`[list] hide`) — 철회가 아니다 |
| `series` · `recurrence` | str \| null | 반복 묶음 id · 규칙 원문(참고용 — 코어는 펼치지 않는다) |
| `sync_state` · `sync_note` | `synced` \| `pending` \| `awaiting_approval` \| `conflict` \| `failed` · str(≤2,000) | 관리 칸 |
| `google_id` · `etag` · `calendar_key` · `html_link` | str | 관리 칸 |
| `sensitive` | bool | 관리 칸 — 사람만(동기화 연결도 못 쓴다) |
| 관계 | `with` → P | 참석자 중 이메일이 같은 기존 사람 |

- 검색은 제목 · 장소 · 설명 · 참석자. 목록 기본 정렬은 `start`. 페이지의 `about`과 본문 `C-<n>`(`mentions`)이 일정을 가리킬 수 있다.
- 콘솔은 레지스트리 공통 목록 · 상세 화면뿐이다(달력 화면 없음 — ADR-025 ⑨).
- **민감**(ADR-025 ⑥ · REQ-018 · #243 · 0023): 일정은 자기 표시(`event.set_sensitive`) 또는 그 `calendar`가 관리자 설정 "민감 달력"(표
  `sensitive_calendars`, 달력 이름 목록)에 있으면 민감하다 — 페이지가 조상의 표시를 물려받는 것과 같은 꼴로 `core/store/sensitive.py`의
  `sensitive_ids` 한 곳이 판정해 모든 읽기 경로(목록 · 검색 · get · 링크 · Activity · 개수)가 따른다. 목록은 `event.set_sensitive_calendars`
  (사람 · 관리자, MCP 도구 없음, 목록 전체를 바꾼다)로만 바뀌고, 콘솔 Settings › Connections 아래 "Sensitive calendars"에서 고친다.

**회사용 타입**(Organization `O` · BusinessLine `B` · Engagement `E` · Project `J` · FinanceEntry `F`) — 이름 · 접두어는 코어가 예약하고,
정의 · 테이블은 확장이 낸다(ADR-017 ⑥). 명세는 이 문서의 범위가 아니다. 아래 타입의 관계 ·
필드가 이 타입을 가리켜도, 그 타입이 정의되지 않았거나 꺼진 설치에서는 내놓지 않는다(위 `[[relations]]`).

**Task** (`T`)

| 필드 | 타입 | 비고 |
|---|---|---|
| `title` | str(≤200) | |
| `description` | markdown(≤20,000) | |
| `status` | `backlog` \| `ready` \| `in_progress` \| `done` | 모든 상태 간 전이 허용 — 기록이 남으므로 막지 않는다 |
| `priority` | `p1` \| `p2` \| `p3` | 기본 `p2` |
| `assignee` | P(`member`) \| null | |
| `due` | date \| null | |
| `project` | J \| null | |
| `owed_to` | P \| O \| null | 바깥에 한 약속이면 그 상대 |
| `list` | str(≤100) \| null | 바깥 할 일 목록 이름(ADR-025 ④) — 목록 거름 · 검색 대상 아님 |
| `source` | `direct` \| `meeting` \| `ai` | `ai` = MCP로 생성 |
| `source_ref` | M \| null | 출처 미팅(`derived_from`) |

ProgressNote(별도 테이블 `task_notes`): `id`(`T-42.3`) · `body`(markdown ≤5,000) · `author` · `via` · `client` · `at` · `retracted`

이벤트: `task.created` · `task.updated`(바뀐 필드) · `task.status_changed` · `task.assigned` · `task.note_added` ·
`task.note_retracted` · `task.retracted` · `task.restored`

as-built(I-10 — `atrium/core/registry/types/task.toml` · `atrium/core/domain/task.py` · `atrium/core/service/task_writes.py` · `atrium/core/store/task_notes.py`):

- `description` 기본값 `""` · `status` 기본 `backlog` · `priority` 기본 `p2`. `project`는 `part_of`, `owed_to`는 `owed_to`, `source_ref`는
  `derived_from` 관계를 거울로 가진다. 후보는 대상 타입이 켜질 때 생긴다 — 지금은 `owed_to`만 Person(팀원·연락처)을 고를 수 있다.
- `source` · `source_ref`는 `managed`다: 공통 `create`가 경로로 채운다(MCP = `ai`, 그 밖 = `direct`). `meeting`은 미팅 결과(I-13)가 정한다.
- `sensitive`(bool · 기본 거짓 · `managed`)는 민감 표시다. `task.set_sensitive`(human · admin · MCP 도구 없음 — 이벤트
  `task.sensitivity_changed`)만 바꾸고, 작업은 자기 표시만 센다(상속 없음 — ADR-021 · #121).
- 규칙: 담당자는 팀원 Person이어야 한다(`validation.not_member`). 공통 `update`도 같은 규칙을 탄다.
- `list`(#237 · 0021)는 어느 연동이든 쓰는 평범한 글자 칸이다 — 코어는 그 목록이 어디 있는지 모른다. 빈 값은 NULL이고 `filters={"list": null}`로
  목록 없는 작업을 거른다. 콘솔 필터의 선택지는 살아 있는 작업이 쓰는 이름(`Service.filter_values` — 한 질의 · 앞 100개)이다.
- 이름 붙은 동작 `task.set_status`(`status`) · `task.assign`(`assignee` — 팀원 id 또는 null. Claim = 행위자 자신)은 작업 하나(`target`) 또는
  목록(`tasks` — 최대 100, 중복 제거)을 받는다. 어느 쪽이든 명령 하나 = 커밋 하나이고, 바뀌는 작업마다 이벤트 하나
  (`task.status_changed` · `task.assigned` — 필드의 before/after)를 남긴다. 이미 그 상태인 작업은 건너뛰고, 하나도 안 바뀌면 `no_change`.
  하나일 때만 `base_ver`를 본다. 철회된 작업이 하나라도 있으면 전체를 거절한다. 요약 키는 `activity.task.status_changed` ·
  `assigned` · `unassigned`(하나) · `bulk_status` · `bulk_assigned` · `bulk_unassigned`(여럿 — `count`)이고, 상태 값은 `enum` · `before` ·
  `after` 인자로 실어 화면이 값 라벨로 바꾼다.
- 진행 메모: `task.add_note`(`body` — NFC · 앞뒤 공백 제거 · 비지 않음 · ≤5,000 · 경계 검사)가 `id_counters`의 범위 `T-42`에서 번호를
  받아 `task_notes` 행을 더한다. 이벤트 `task.note_added`는 작업을 대상으로 하되 작업의 `ver`를 올리지 않는다(관계 이벤트와 같다 — 열린
  편집 폼을 낡게 만들지 않는다). `task.retract_note`(human — 작성자 본인, 남의 메모는 admin · `note` · `reason`)는 행을 지우지 않고
  `retracted` · `retracted_reason` · `retracted_seq`를 채운다. 수정 동작은 없다(REQ-031).
- 읽기: `task.get`은 `notes`(오래된 것 먼저, 철회된 것은 표시와 사유와 함께)를 더하고, `task.list`는 항목마다 `note_count`(철회 안 된 메모 수)를
  더한다. 검색 색인은 제목·설명만 담는다(메모 본문은 색인하지 않는다).
- 목록 필터(모든 타입 공통 — `atrium/core/service/reads.py`): 값(=) · `null`(비어 있음) · 값 목록(그중 하나) · `{lt|lte|gt|gte|ne: 값, present: bool}`.
  목록 필터 필드 외에 공통 열 `created_at` · `updated_at`도 거를 수 있고 정렬할 수 있다.

**Meeting** (`M`)

| 필드 | 타입 | 비고 |
|---|---|---|
| `title` | str | |
| `starts_at` | datetime | 지난 시각도 받는다 — 이전 기록을 옮길 때 |
| `duration_min` | int \| null | |
| `status` | `planned` \| `held` \| `cancelled` | 만들 때 `planned`·`held` 중 고른다 |
| `agenda` | AgendaItem[] (≤ `meetings.agenda_limit`) | 연결 테이블 — {`task`, `order`, `discussed`} |
| `notes` | markdown — 최신 리비전 | 리비전 전문은 `meeting_note_revisions` 테이블 · 만들 때 첫 리비전을 함께 받는다 |
| `outcome` | str[] (≤3줄, 줄당 ≤200자) | 결과 3줄 |
| 관계 | `attended` ← P (내부·외부) · `about` → O · E · J · B | 참석자 · 무엇에 관한 미팅인가 |

이벤트: `meeting.created` · `meeting.updated` · `meeting.agenda_set` · `meeting.notes_revised` · `meeting.outcome_recorded` ·
`meeting.cancelled` · `meeting.retracted` · `meeting.restored`

- 안건 규칙: 안건에 넣을 수 있는 작업은 `backlog`·`ready` 상태이고 철회되지 않은 것이다.
- `meeting.agenda_set`은 목록 전체를 바꾼다(이전·새 목록을 이벤트에 싣는다).
- 미팅 결과가 만든 작업·결정·사실은 `source_ref`·`source_meeting`으로 그 미팅을 가리킨다.
- 노트는 고칠 수 있고, 고친 판이 모두 리비전으로 남는다.

**Decision** (`D`)

| 필드 | 타입 | 비고 |
|---|---|---|
| `title` | str | |
| `context` · `body` | markdown | 배경 · 결정 내용 |
| `status` | `proposed` \| `decided` \| `withdrawn` \| `superseded` | |
| `decided_at` · `decided_by` | datetime · P | `decided` 전이 때 |
| `superseded_by` | D \| null | |
| `executed` | bool | 결정됨과 독립 |
| `executed_at` · `executed_note` | datetime · str | |
| `source_meeting` | M \| null | |
| `owner` | P \| null | 실행 책임자 |
| 관계 | `about` → B · E · J (0..n) | 적용 범위 — 없으면 회사 전체 |

이벤트: `decision.proposed` · `decision.updated` · `decision.decided` · `decision.withdrawn` · `decision.superseded` ·
`decision.execution_marked` · `decision.execution_unmarked` · `decision.retracted` · `decision.restored`

**Fact** (`K`) — 사람·조직·계약 등에 대한 짧은 사실 메모. AI가 메일·대화에서 정리해 넣는 주 대상이다.

| 필드 | 타입 | 비고 |
|---|---|---|
| `subject` | P \| O \| E \| J \| B \| S | 필수 — 무엇에 대한 사실인가(`about` 관계 하나로 저장) |
| `statement` | str(≤500) | 한 문장 사실 |
| `kind` | `preference` \| `profile` \| `context` | 선호 · 신상(직함·역할 등) · 상황 |
| `source_url` | str \| null | 출처 링크(메일 스레드 등 — 원문은 넣지 않는다) |
| `source_meeting` | M \| null | |
| `valid_until` | date \| null | 지나면 기본 보기에서 "만료"로 표시 |
| `superseded_by` | K \| null | |

이벤트: `fact.recorded` · `fact.updated` · `fact.superseded` · `fact.retracted` · `fact.restored`

- 규칙: 대체(`fact.superseded`)는 새 Fact를 만들고 이전 Fact의 `superseded_by`를 채우는 한 커밋이다. 대체된 Fact는 기본 보기에서 빠진다.

**System** (`S`) — 회사가 쓰거나 고객에게 제공하는 시스템.

| 필드 | 타입 | 비고 |
|---|---|---|
| `name` | str(≤120) | |
| `kind` | `own_product` \| `client_delivery` \| `saas` | 우리 제품 · 고객 제공용 · 우리가 쓰는 SaaS |
| `url` | str \| null | |
| `owner` | P \| null | |
| `canonical_for` | str(≤500) | 이 시스템이 무엇의 정본인가 |
| `access_note` | str(≤1,000) | 접근 안내 — 비밀값 금지(REQ-008) |
| `status` | `active` \| `retired` | |
| 관계 | `for_business` → B (0..n) | |

이벤트: `system.created` · `system.updated` · `system.retired`

- 서비스 토큰(§7)은 System에 발급된다. 그 토큰으로 쓴 커밋의 행위자는 그 System이다.

**Page** (`W`) — 위키: 절차 · 용어 · 도구 안내.

| 필드 | 타입 | 비고 |
|---|---|---|
| `title` | str(≤200) | |
| `body` | markdown(≤50,000) — 최신 리비전 | 리비전 전문은 `page_revisions` 테이블 |
| `kind` | enum(`note`/`guide`/`policy`/`reference`/`goal`/`log`/`status`) · 선택 | 비어 있으면 미분류(#43 이전 페이지). 목록 필터 |
| `summary` | str(≤200 · 한 줄) · 선택 | 사람이나 AI가 적는다 — 서버가 만들지 않는다. 검색·경계 검사 대상 |
| `parent` | → W · 선택 | 상위 페이지 — 비어 있으면 최상위. `child_of` 관계로 보인다. 목록 필터(id · `null` = 최상위) (#65) |
| `sensitive` | bool · 기본 거짓 · managed | 민감 표시 — `page.set_sensitive`(human · admin)만 바꾼다. 표시된 페이지의 아래 페이지는 모두 민감이다(철회된 조상 포함 — ADR-021 · #121) |
| 관계 | `about` → 아무 타입 (0..n) · `child_of` → W (0..1, `parent`와 같은 값) · `mentions` → W · T (0..n, 본문에서 나온다 — #66) | |

이벤트: `page.created` · `page.revised` · `page.renamed` · `page.described` · `page.moved` · `page.sensitivity_changed` · `page.retracted` · `page.restored`
(연결의 스위치는 객체가 아니라 `connection.sensitive_read_changed` — 대상은 연결 키 `pat-<n>` · `oauth-<n>`, #124)

as-built(I-21 — `atrium/core/registry/types/page.toml` · `atrium/core/service/page_writes.py` · `atrium/core/store/page_revisions.py`):

- 리비전(`page_revisions` — `id` `W-5.r4` · `page_id` · 페이지 안 번호 `n` · 그때의 `title` · `body` · `author` · `via` · `client` · `at` ·
  `created_seq`)은 더하기만 한다. 번호는 `id_counters`의 범위 `W-5`에서 받는다. 공통 `create`가 r1을 같은 커밋에서 쓴다.
- `page.revise`(이름 붙은 동작 · `revise_page`)는 `title` · `body` · `kind` · `summary` · `parent` 중 하나 이상을 받아(다른 인자는
  `unknown_field`) 레지스트리 검증 → 타입 규칙(나무 규칙) → 경계 검사(바뀐 글) → `base_ver` 순으로 거르고 커밋 하나를 남긴다. 본문이
  바뀌면 다음 리비전을 더하고 이벤트는 `page.revised`, 본문은 그대로이고 부모가 바뀌면 `page.moved`(요약 인자 `parent` — 제목 ·
  종류 · 요약이 함께 바뀌어도 이동을 먼저 보인다, #67), 제목이 바뀌면 리비전 없이 `page.renamed`, 그 밖에(종류·요약) `page.described`다(바뀐
  필드의 before/after). `parent`가 바뀌면
  같은 트랜잭션에서 `child_of`를 맞추고, `body`가 바뀌면 `mentions`를 맞춘다(`mirror_links` — `atrium/core/service/context.py`, 공통
  create·update·Undo와 같은 함수). 공통 `page.update`와 콘솔 편집 폼도 같은 처리기를 탄다 — 어느 경로로도 리비전 없이 본문이 바뀌지 않는다
  (`atrium/core/service/page_writes.py` `VERB_HANDLERS`). 리비전은 제목·본문만 담고, 종류·요약의 이력은 변경 기록(Activity)과 Undo로 남는다.
- `page.edit`(`edit_page` · `base_ver` 필수)는 본문의 절 하나(`atrium/core/domain/sections.py`) 또는 정확히 한 번 나오는 글을, `page.append`
  (`append_page`)는 본문 끝(빈 줄 하나 뒤)을 바꾼다. 둘 다 새 본문 전체를 만들어 `page.revise`와 같은 검증 · 경계 검사 · `base_ver` 길로
  저장하므로 리비전 · `page.revised` 이벤트 · Undo가 같다(#54).
- 종류·요약은 `0009_page_kind_summary.sql`이 `pages`에 더한 열이다(빈 값 허용 — 기존 행은 NULL, #43). `parent`는
  `0010_page_parent.sql`이 더한 열과 색인 `pages_parent`다(기존 행은 NULL = 최상위, #65).
- 나무 규칙(`atrium/core/domain/page.py` — `TYPE_RULES["page"]`): 새로 고른 부모만 검사한다. 자기 자신·자기 자손이면 `cycle`, 없으면
  `not_found`, 철회됐으면 `parent_retracted`, 부모의 단수 + 옮기는 페이지 아래 나무의 높이가 `MAX_PAGE_DEPTH`(6, 최상위 = 1단)를 넘으면
  `too_deep`(필드 오류 `parent`). 공통 create의 참조 필드 검사와 같은 필드 오류가 겹치면 하나만 보인다(필드마다 먼저 찾은 것 — #67).
  이미 부모인 페이지가 나중에 철회되어도 자식은 그대로다 — `atrimem lint`가 `orphan`으로 보고한다(#67). 형제 순서는 제목순(목록 기본 정렬)이다.
- 검색 색인은 제목 · 요약 · 최신 본문만 담는다 — 이전 리비전의 낱말은 찾히지 않는다(REQ-106). `search` 결과의 페이지 항목은
  `kind` · `summary`를 싣는다(`atrium/core/service/reads.py` `HIT_FIELDS`).
- Undo: `page.revised` · `page.renamed` · `page.described` · `page.moved`는 필드처럼 `before` 값으로 되돌리고, 본문이 돌아가면 그 본문으로
  리비전 하나를 더 쌓는다. 되돌릴 `parent`가 지금의 나무에서 순환이나 깊이 초과를 만들면(`tree_errors`) `changed_after`로 거절한다 —
  화면의 `blocker`도 같은 답을 준다(`atrium/core/service/undo.py` `_tree_broken`).
- 읽기: `page.get`은 `revision`(최신 리비전 — 본문 없이 번호 · 작성자 · 경로 · 시각 · 커밋) · `revision_count` · `path`(조상들의 `id` ·
  `title`, 최상위부터 부모까지 — 최상위 페이지는 `[]`)를 더한다. `page.history`
  (read · MCP 도구 없음 — 콘솔 이력 화면)는 `id`의 리비전 목록(최신 먼저, 본문 없이)과, `n`을 주면 그 리비전의 본문(`selected`)을 돌려준다.

**관계와 외부 참조**(ADR-013 ②·④). 허용되는 (from 타입, 관계, to 타입)은 레지스트리가 정한다.

| 관계 | from → to | 뜻 |
|---|---|---|
| `works_at` | P → O | 소속 |
| `attended` | P → M | 참석 |
| `about` | M · D · K · W → (레지스트리가 정한 타입) | 무엇에 관한 것인가 |
| `part_of` | T → J · J → E | 묶음 — Task.`project` · Project.`engagement` 필드와 같은 값을 관계로도 보인다 |
| `for_business` | E · J · F · S → B | 사업 — E·J·F는 필드와 같은 값 |
| `delivered_via` | E → S | 제공 시스템 |
| `derived_from` | T · D · K → M | 출처 미팅 |
| `owed_to` | T → P · O | 바깥에 한 약속 |
| `child_of` | W → W | 상위 페이지 — Page.`parent` 필드와 같은 값(#65) |
| `mentions` | W → W · T · C | 본문이 가리키는 페이지 · 작업 · 일정 — Page.`body`에서 나온다(#66 · `C-<n>`은 #242) |
| `with` | C → P | 일정의 참석자 중 이메일이 같은 기존 사람(ADR-013 ④ Amendment 2026-12-13) — 새 사람은 만들지 않는다 |

- 필드로도 있는 관계(`part_of` · `for_business` · `derived_from` · `owed_to` · `child_of`)는 필드가 정본이고, 쓰기 함수가 같은 트랜잭션에서
  `links` 행을 맞춘다 — 관계 조회를 한 테이블로 하기 위해서다.
- **본문에서 나온 관계**(`mentions` — 레지스트리 `[[relations]]`의 `from_text = "body"`, #66)는 본문이 정본이다. 본문을 쓰는 모든 경로
  (공통 create · update, `page.revise` · `page.edit` · `page.append`, 본문을 되돌리는 Undo)가 `mirror_links` 안의 `mirror_text`로 같은
  트랜잭션에서 살아 있는 행을 본문이 가리키는 집합과 맞춘다 — 빠진 것은 `remove_link`(`removed_seq` 표시), 새로 가리키는 것은
  `add_link`(끊긴 행은 되살린다). 참조는 `atrium/core/domain/references.py`의 `references()`(lint `broken_ref`와 같은 함수 — 코드 스팬 ·
  펜스 안 · 다른 호스트의 절대 URL 안 제외 — `server.base_url`과 같은 스킴 · 호스트 · 포트의 URL은 사이트 경로처럼 그 경로로 읽고
  (`Service(base_url=…)` → `WriteContext.home`, lint · backfill · 렌더러도 같은 값), URL은 공백 · `<>` · 쉼표 · ASCII 밖 글자에서 끝나고
  끝의 구두점과 짝 없는 `)`는 뺀다. 링크 `[글](대상)`은 대상만 센다, 번호 뒤에 ASCII 글자가 붙으면 참조가 아니다 — #67)이고,
  자기 자신 · 없는 id · 켜지지 않은 타입은 빠진다(철회된 대상은 남는다). 꺼진 타입으로 가는 살아 있는 행은 끊지도 새로 만들지도 않고
  그대로 둔다(`text_decided` — 타입을 다시 켜면 다음 본문 쓰기에서 맞춘다, #67). 관계별 이벤트는 없다(`page.revised`의
  before/after가 기록). `link`/`unlink`는 필드 관계처럼 `field_owned`로 거절한다(`Registry.owned`). `get`은 철회된 객체에서 온 `mentions`를
  `links`에서 빼고, 항목마다 상대 쪽 `title`을 싣는다(타입마다 쿼리 하나 — #67). `links_of`는 `created_seq` · `rel` ·
  `from_id` · `to_id` 순이라 한 커밋에서 생긴 수백 개도 순서가 늘 같다. 나중에 생긴 대상 · 이전 페이지는 `page.fill_mentions`(사람 · 관리자 · MCP 도구 없음 — `atrimem links backfill-mentions`,
  §10)가 한 커밋으로 채운다: 바뀐 페이지마다 이벤트 `page.mentions_filled`(before/after = 언급 대상 목록, 페이지 `ver`는 그대로), 바꿀 것이
  없으면 `no_change`로 커밋을 남기지 않는다. Undo는 이 커밋을 거절한다(`not_undoable`).
- **가져오기 적용**(`page.import` — #82 · ADR-019 Amendment): 묶음 하나를 커밋 하나로 쓴다. 처리기는 트랜잭션 안에서 묶음을 다시 검사하고
  이전 가져오기 페이지(외부 참조 `import:<root_label>/<origin>`)를 읽어 쓰기 목록(`atrium/core/domain/import_apply.py`)을 다시 만든 뒤, dry run이 보인
  목록의 해시(`plan`)와 다르면 `conflict`로 거절한다 — 명령 id도 이 해시라 같은 목록은 replay다. 쓰기는 부모 먼저이고, 새 페이지는
  `peek_number`로 미리 정한 id를 그대로 받아(다르면 내부 오류) 본문의 링크가 쓰기 전에 `/pages/W-n`이 된다. 페이지마다 공통 만들기 ·
  `page.revise`와 같은 검사(`checked_create` · `checked_changes`)를 거치고, 이벤트는 `page.created` + `external_ref.added` 또는 갱신 이벤트다.
  마지막에 쓴 페이지 전부의 `mentions`를 본문에서 다시 맞춘다(먼저 쓴 페이지가 뒤의 페이지를 가리킬 수 있다). write 등급이라 Undo 한 번이
  가져오기 전체를 되돌리고, 그 뒤에 고쳐진 페이지가 있으면 `changed_after`다(나무 검사는 커밋의 모든 `parent`를 되돌린 최종 나무에서 —
  `atrium/core/service/undo.py`). "Atrium에서 고쳐짐"은 내용 기준이다: 지금 값이 가져오기 커밋이 남긴 어느 판(`page_audit.imported_pages`가 이벤트로
  다시 짠다)과도 다르면 고친 것이고, 고친 분할 페이지의 조각은 함께 건너뛴다. 콘솔 커밋 상세(SCR-051)는 이벤트를 200개까지 그린다.
- 관계 추가·제거 이벤트: `link.added` · `link.removed`(대상 = from 객체). 외부 참조: `external_ref.added` · `external_ref.removed`.
- 객체를 철회해도 관계는 남고 기본 보기에서만 숨긴다. 영구 삭제는 그 객체의 관계·외부 참조도 지운다(§5.2).

**Activity**는 별도 엔티티가 아니다. §4.2 변경 기록의 조회다.

### 4.4 테이블 개요

| 묶음 | 테이블 | 비고 |
|---|---|---|
| 회사 데이터 | `persons` · `organizations` · `business_lines` · `engagements` · `projects` · `tasks` · `task_notes` · `meetings` · `agenda_items` · `meeting_note_revisions` · `decisions` · `facts` · `finance_entries` · `systems` · `pages` · `page_revisions` · `id_counters` | 타입별 테이블 하나 + 딸린 테이블 |
| 관계 | `links(from_id, rel, to_id, created_seq, removed_seq)` · `external_refs(id, object_id, system_id, ext_id, url, label, created_seq, removed_seq)` | `links` PK = (from_id, rel, to_id) · 외부 참조의 `system_id`는 등록되지 않은 곳(예: 개인 브레인)을 가리킬 때 null · `ext_id`와 `url` 중 하나는 있어야 하고 살아 있는 행 사이에서 (object_id, system_id, ext_id, url) 조합은 유일하다 · `id`는 저장용 대리 키 · 제거는 행을 지우지 않고 `removed_seq`(제거한 커밋)를 채운다 — 삭제 SQL은 영구 삭제·정리 파일에만 둔다(REQ-004). 같은 관계를 다시 더하면 그 행을 되살린다 |
| 변경 기록 | `commits` · `commit_events` | §4.2 |
| 검색 | FTS5 가상 테이블 `search`(`type` · `id` · `updated_at` — 색인 안 함 · `title` · `body`) — `tokenize = 'trigram case_sensitive 0'` | 색인 필드는 레지스트리가 정하고, 쓰기 함수가 같은 트랜잭션에서 NFC로 정규화해 갱신. 질의 규칙은 아래 |
| 인증(§7) | `credentials` · `sessions` · `invites` · `personal_tokens` · `service_tokens` | |
| 인증 — OAuth 단계 | `oauth_clients` · `oauth_requests` · `oauth_grants` · `oauth_codes` · `oauth_tokens` | §7 as-built(I-09) |
| 측정 | `mcp_response_sizes(id, at, tool, target, client, size, truncated, outcome, args)` | `[metrics] mcp_response_sizes`가 켜졌을 때 MCP 도구 응답 하나에 한 줄(#98) — 응답 내용은 없고, 인자는 `args`(0017 · NULL 허용)에 이름과 짧은 값만 둔다(자유 글은 길이만 — #183). 데이터 변경이 아니므로 변경 기록 · Activity · 검색 밖이고 지우지 않는다(ADR-004). SQL은 `atrium/core/store/response_sizes.py` |
| 사용자 상태 | `user_prefs(person_id, key, value)` | Review 마지막 확인 등 — 회사 데이터가 아니므로 변경 기록에 남기지 않는다. as-built(I-07): SQL은 `atrium/core/store/prefs.py`, 키 `review.seen_seq` = 마지막으로 확인한 커밋 seq |

스키마 버전은 `PRAGMA user_version`이다. 테이블은 레지스트리에서 자동 생성하지 않고 마이그레이션으로 만든다.
as-built: `0001_initial.sql`이 `persons` · `commits` · `commit_events` · `id_counters` · `links` · `external_refs` · `search` ·
`user_prefs`를 만들고, `0002_relation_removal.sql`이 `links`·`external_refs`에 `removed_seq`를 더하며 외부 참조 유일 색인을 살아 있는 행으로 좁힌다. `0003_auth.sql`이 `credentials`(팀원당 scrypt 해시 하나) · `sessions`(쿠키의 SHA-256 · 마지막 사용 시각 · 폐기 시각) · `invites`(링크의 SHA-256 · `invite`|`reset` · 만든 관리자 · 만료 · 사용·폐기 시각)를 만든다 — 행은 폐기 시각을 채울 뿐 지우지 않고, 정리는 housekeeping이 한다. `0004_personal_tokens.sql`이 `personal_tokens`(토큰의 SHA-256 · 팀원 · 이름 · 범위 `read`|`write` · 만료(없으면 NULL) · 마지막 사용 · 폐기 시각)를 만든다(I-08). `0005_tasks.sql`이 `tasks`와 `task_notes`(`id` `T-42.3` · `task_id` · 작업 안 번호 `n` · `body` · `author` · `via` · `client` · `at` · `created_seq` · `retracted` · `retracted_reason` · `retracted_seq`)를 만든다(I-10). `0006_pages.sql`이 `pages`와 `page_revisions`를 만든다(I-21). `0007_oauth.sql`이 `oauth_clients`(동적 등록 — 비밀값 없는 공개 클라이언트의 메타데이터 · 이름) · `oauth_requests`(동의 화면을 기다리는 인가 요청의 SHA-256 · 10분 · 한 번 결정) · `oauth_grants`(연결 = 팀원 · 클라이언트 · 범위 · 마지막 사용 · 폐기 시각 — id는 재사용하지 않는다) · `oauth_codes`(코드의 SHA-256 · 5분 · 한 번 · 연 연결) · `oauth_tokens`(액세스·갱신 토큰의 SHA-256 · 범위 · 만료 · 회전 시각)를 만든다(I-09). `0008_personal_token_ids.sql`이 `personal_tokens`를 같은 열의 `AUTOINCREMENT` 테이블로 다시 만들어, 정리된 토큰의 id가 새 토큰에 다시 쓰이지 않게 한다 — 기존 행은 id·해시를 그대로 옮기므로 발급된 토큰이 계속 동작한다(#29). `0009_page_kind_summary.sql`이 `pages`에 `kind`(7종 CHECK · NULL 허용) · `summary`(NULL 허용) 열과 `kind` 색인을 더한다 — 기존 행은 값이 그대로이고 두 열은 NULL이다(#43). `0012_mcp_response_sizes.sql`이 `mcp_response_sizes`와 `at` 색인을 더한다 — 표와 색인만 더하고 기존 행은 그대로다(#98). `0017_mcp_response_args.sql`이 그 표에 NULL 허용 열 `args`(호출 인자 요약)를 더한다 — 열만 더하므로 기존 행은 NULL이다(#183). `0018_commit_event_sets_kind.sql`이 `commit_events`에 `sets_kind`(0/1 · 기본 0) 열 · 색인 `commit_events_routine` · 그 열을 채우는 트리거를 더하고, 기존 행의 값을 `after`에서 한 번 채운다 — 다른 열 · 행은 그대로다(#195). `0019_list_indexes.sql`이 색인 `pages_recent(retracted, updated_at)` · `commits_undone(undo_of)`(부분) · `commits_ts(ts)`만 더한다 — 목록 화면이 요청마다 페이지 본문 전부 · `commits` 전부를 읽던 정렬 · 셈 · 되돌림 찾기를 색인으로 답한다(#218). `0021_task_list.sql`이 `tasks`에 NULL 허용 열 `list`(바깥 할 일 목록 이름)를 더한다 — 열만 더하므로 기존 작업은 빈 값이다(#237 · ADR-025 ④). `0020_feed_scope.sql`이 `personal_tokens`를 다시 만들어 범위 CHECK에 `feed`를 더하고 피드 거름 열 `feed_assignee`(`me_or_none`|`me`|`anyone` CHECK · NULL 허용) · `feed_priority`(쉼표로 이은 우선순위 · NULL = 모두) · `feed_agent_mail`(`exclude`|`include`|`only` CHECK · NULL 허용) · `mask_titles`(0/1 · 기본 0)를 더한다 — 0015와 같은 방식으로 행 · id · 해시 · 민감 스위치와 id 카운터를 그대로 옮기고, 다른 범위의 토큰은 거름 열이 NULL · 0이다(ADR-023). `0015_capture_scope.sql`이 `personal_tokens`를 다시 만들어 범위 CHECK에 `capture`를 더한다 — 행 · id · 해시 · 민감 스위치와 id 카운터(`sqlite_sequence`)를 그대로 옮겨 기존 토큰이 계속 쓰이고 정리된 id도 다시 나오지 않는다(#133 · ADR-022). `0014_sensitive.sql`이 `pages` · `tasks`에 `sensitive`(0/1 · 기본 0)를, `personal_tokens` · `oauth_grants`에 연결별 민감 읽기 스위치 `sensitive_read`(0/1 · 기본 0) · `sensitive_read_until`(NULL = 계속)을 더한다 — 열만 더하므로 기존 페이지 · 작업은 표시가 없고 기존 연결은 모두 끔이다(#121 · ADR-021). `0013_search_summary.sql`이 `search`를 `summary` 열(`title`과 `body` 사이)을 가진 표로 다시 만든다 — FTS5는 열을 더할 수 없어 빈 표로 만들고, 색인은 변경 기록 밖의 파생 데이터이므로 `atrimem serve`(`atrium/app/wiring.py`)와 `atrimem init`이 마이그레이션 직후 저장된 행에서 다시 채운다(`atrium/core/service/search_rebuild.py` — 쓰기와 같은 `records.index_row` · 철회된 객체는 빈 행 · 트랜잭션 하나 · 색인이 비어 있을 때만 돌므로 중단되면 다음 시작이 다시 한다)(#108). 나머지 타입 테이블과 인증 테이블(서비스 토큰)은 그 타입·기능을 구현하는 이슈의 마이그레이션이 더한다. 마이그레이션 하나는
`user_version` 올림과 함께 트랜잭션 하나로 적용되어, 실패하면 이전 버전 그대로 남는다. 번호는 0001부터 빈틈없이 이어져야 한다.

**확장 마이그레이션**(ADR-017 ⑥ · #147). `0016_schema_versions.sql`이 `schema_versions(namespace, version)`을 만든다 — 코어는 계속
`user_version`으로 세고, 확장은 자기 이름(이름공간)으로 이 표에 센다(빈 표로 시작 · 확장 없는 설치는 쓰지 않는다). 확장의
`migrations_dir`는 코어와 같은 규칙(`NNNN_<slug>.sql` · 0001부터 빈틈없이)이고, 폴더가 없거나 번호가 어긋나면 시작 때 거절한다
(`atrium/app/extensions.py`). 실행 한 번은 코어를 먼저, 그다음 확장을 이름 순으로 적용하고, 파일마다 `schema_versions` 행 올림과 함께
트랜잭션 하나다 — 확장 파일은 트랜잭션을 스스로 열거나 닫지 않고 자기 테이블만 만진다. 적용 전에 코어 · 이름공간 버전을 모두 먼저
본다: DB의 이름공간이 설치된 확장의 마지막 번호보다 크면 아무것도 바꾸지 않고 시작을 거절하고(`SchemaTooNewError`), 설치된 확장이
없는 이름공간은 시작 경고(`WARNING: schema namespace … belongs to no installed extension`)만 남긴다 — 그 테이블 · 행은 그대로이고 타입이
레지스트리에 없으므로 검색 · 읽기 · Undo에서 빠진다. 확장을 다시 설치하면 남은 번호만 적용된다. SQL은 `atrium/core/store/migrate.py`.
`persons`는 팀원(`member`) 사이 이메일 유일 · 이메일 소문자 · `member` 전용 열(`role` · `active` · `locale` · `timezone`)을 CHECK로 강제한다.

**검색 질의**(ADR-014 — 한국어 필수). 검색어를 NFC로 정규화하고 공백으로 나눈다. 3글자 이상 낱말은 `MATCH`(따옴표 구 —
사용자 입력의 FTS5 연산자는 문자 그대로), 1~2글자 낱말은 같은 `search` 테이블의 `LIKE '%낱말%'`(ESCAPE)로 찾고, 낱말 사이는
AND다. 같은 낱말은 한 번만 센다. 500자를 넘거나 서로 다른 낱말이 16개를 넘는 질의는 `invalid`(`query` `too_long`)로 거절한다 —
낱말 하나가 색인 훑기 한 번이다(`MAX_QUERY_LENGTH` · `MAX_QUERY_WORDS`, 2026-12-12 내부 보안 점검 C6). 순위는 낱말이 든 필드 순이다 — 제목 > 요약 > 본문(#108 · 아래 as-built). 앱과 `atrimem init`은 시작 때 SQLite ≥ 3.34와 `trigram` 사용
가능 여부를 확인하고, 안 되면 시작하지 않는다.

as-built(`atrium/core/service/search.py` · `atrium/core/store/search_index.py`): 3글자 이상 낱말은 따옴표 구를 `AND`로 이은 `MATCH` 하나로,
1~2글자 낱말은 `title`·`summary`·`body` 각각의 `LIKE`(`%`·`_`·`\`를 `\`로 이스케이프)로 찾는다. 결과는 50건(최대 100) · 커서(다음 쪽 시작 위치).
순위(#108): 낱말마다 그 낱말이 든 열(`title` · `summary` · `body`)의 가중치(`[search]` · 기본 4 · 2 · 1)를 더한 점수가 큰 순이다 — 3글자 이상 낱말은
열 거름 `MATCH`(`title : "낱말"`)로, 짧은 낱말은 `LIKE`로 열마다 본다. 같은 점수는 `MATCH` 낱말이 있으면 같은 가중치의 `bm25(search, …)`, 그다음 갱신
역순 · id 순이다. 가중치가 두 배씩이라 한 낱말에 대해 제목 일치가 요약+본문 일치보다, 요약 일치가 본문을 아무리 되풀이한 쪽보다 앞선다 — FTS5의
`bm25`는 열 가중치를 곱해도 낱말 빈도가 포화되어(문서 길이 정규화도 열 합계 기준) 긴 본문의 반복을 이기지 못하므로 가중치만으로는 부족하다.
색인 글은 쓰기 함수가 레지스트리 `[search]`의 필드(`title` · 선택 `summary` · `body` 목록 — Page는 요약이 `summary` 열)를 NFC로 정규화해 만들고(`atrium/core/service/records.py` `index_row`), 철회된 객체는 빈 색인 행으로 두어 찾히지 않으며 복원하면
다시 채운다. 대소문자 무시는 trigram `case_sensitive 0`과 SQLite `LIKE`(ASCII) 기준이다.
검색어 전체가 객체 id 하나(앞뒤 공백 · 대소문자 무관 — `search.py` `named_id`)면 그 객체가 맨 앞이다(#115): `search`는 찾는 타입의 살아 있는
객체일 때 그 색인 행을 첫 결과로 두고 나머지 일치를 한 칸씩 민다(커서는 합친 순서 기준). `<타입>.list`의 `query`는 그 id를 검색 결과 id 앞에 더해
`list_entities(first=…)`로 정렬과 무관하게 첫 행에 둔다 — 필터 · 철회 숨김은 그대로 적용된다.

## 5. 쓰기 경로 — 쓰기 함수 하나

### 5.1 흐름

```
콘솔 폼 / MCP 도구 / CLI
   │  Command{cmd, action, actor, via, client, target?, base_ver?, args}
   ▼
atrium/core/service.apply()    ── BEGIN IMMEDIATE (SQLite가 쓰기를 한 줄로 세운다)
   1. 멱등: 같은 `cmd`가 이미 커밋됐으면 그 결과를 돌려준다
   2. 카탈로그: action 존재 · 타입이 켜져 있음 · 경로별 등급 판정(§6) — MCP에서 human이면 거절
   3. 권한: 행위자의 현재 역할(+ 토큰 범위 · 서비스 토큰의 타입 목록) — 매 명령마다 다시 본다
   4. 검증: 레지스트리(필드 · 길이 · 값 목록 · 허용 관계) + 타입 고유 규칙(atrium/core/domain — 상태 · 안건 상한 등)
   5. 경계 검사: 자유 텍스트의 비밀값·민감 식별자 → 거절(REQ-008)
   6. 버전 검사: base_ver가 있으면 대상 ver와 같아야 한다 → 다르면 conflict
   7. 엔티티 행 + links 맞추기 + commits/commit_events 추가 + 검색 색인 갱신
   8. COMMIT   ← 커밋 시점. 1~7 중 어디서 실패해도 ROLLBACK — 아무것도 남지 않는다
   9. 결과(커밋 seq · 대상 id · ver) 반환 → 콘솔은 303, MCP는 도구 결과
```

- 거절은 기록하지 않는다. 사유는 호출자에게 돌아가고 앱 로그(stdout)에만 남는다.
- 웹 요청은 커밋 뒤에 응답한다 — "저장됨" 표시는 반영 뒤에만 나온다(REQ-022).
- 스레드·큐·잠금 파일·파일 스풀이 없다. 이전 프로젝트의 스풀은 쓰는 프로세스와 적용하는 프로세스가 달라서 필요했다(ADR-003).
- 회사 데이터·관계·변경 기록·검색 색인·id 카운터에 쓰는 SQL은 `atrium/core/store`와 `atrium/core/service` 밖에 없다(위치 가드 —
  `tests/test_write_location_guard.py`. 레지스트리의 모든 테이블과 §4.4의 계획 테이블을 지키고, 실행 중에 정하는 테이블 이름도 잡는다).
- as-built 세부(`atrium/core/service`):
  - 거절은 `Rejected(code)`이고 메시지 키는 `rejection.<code>`, 필드 오류는 `validation.<code>`다. 거절 메시지는 거절된 값을 되풀이하지 않는다.
  - 행위자는 활성 팀원 Person(`member` · `active` · 철회 안 됨)이어야 한다. 서비스 토큰의 System 행위자는 I-20에서 연다.
  - 명령의 `scope`(토큰 범위 — `Command.scope`, MCP 경로가 싣는다)가 `read`면 read 등급 밖의 동작을 `out_of_scope`로 거절한다. 판정 순서는 MCP의 human 거절 → 토큰 범위 → 행위자·역할이다(REQ-007).
  - 등급은 레지스트리 규칙을 **현재 기록과 바뀐 뒤 기록** 양쪽에 적용해 높은 쪽을 쓴다(팀원을 연락처로 바꾸는 것도 human).
  - 참조 필드는 켜진 타입의 존재하는 객체를 가리켜야 한다(`validation.not_found`).
  - 바뀌는 것이 없는 명령은 `no_change`로 거절한다(커밋을 남기지 않는다).
  - 같은 `cmd`가 다른 동작·행위자로 다시 오면 `cmd_reused`로 거절한다.
  - 관계·외부 참조 이벤트는 대상 객체의 `ver`를 올리지 않는다 — 객체의 필드가 아니므로 열린 편집 폼을 낡게 만들지 않는다.

### 5.2 철회 · 영구 삭제 · 정리

- **철회**: 모든 엔티티에 `retract`(사유 필수)와 `restore`가 있다. 철회된 항목은 기본 목록에서 빠지고, 직접 링크나
  "철회 포함" 필터로 보인다.
- **영구 삭제(purge)**: 관리자만, 철회된 항목에서, 사유를 필수로 한다. MCP 도구는 없다. 트랜잭션 하나에서 다음을 한다.
  1. 대상 행과 딸린 행(메모·리비전·안건 연결)과 그 대상이 끼인 `links`·`external_refs` 행을 지운다.
  2. `commit_events`에서 그 대상의 `before`·`after`를 가린다.
  3. 검색 색인에서 뺀다.
  4. `<엔티티>.purged` 커밋을 남긴다(대상 id · 사유만).

  코드는 `atrium/core/store/purge.py`에만 있다(REQ-004).
- **정리(housekeeping)**: 만료된 세션·초대·토큰 행을 정리하고 백업 슬롯을 순환한다. 코드는 `atrium/core/store/housekeeping.py`에만 있다.
  as-built(I-05 · I-08 · #199): `prune_auth_rows`가 폐기됐거나 14일 넘게 쓰지 않았거나 로그인 뒤 `[auth] session_max_days`가 지난 세션, 사용·교체·만료된 링크, 폐기·만료된 개인 액세스 토큰을 지운다. 콘솔·CLI가 데이터 폴더를 열 때(`assemble`) 한 번 돈다.
  as-built(I-11): `prune_backup_archives`가 `[backup] slots`보다 오래된 요일 슬롯(평문 · 봉인본 · 사이드카)을 지운다. 일일 백업(앱 스케줄 · `atrimem backup`)이 아카이브를 쓴 직후에 돈다. 봉인해 썼으면 그 앞에 `prune_plaintext_archives`가 그보다 오래된 모든 평문 요일 아카이브를 지운다. 백업 전에는 `prune_stale_staging`이 6시간 넘게 남은 `backups/.backup-*` · 예전 `.restore-check-*` 임시 폴더를 지운다(ADR-020 ⑥).

### 5.3 Undo

- `write` 등급 동작의 이벤트는 바뀐 필드의 `before`·`after`를 싣는다.
- Undo는 새 명령 `commit.undo{seq}`다. 원 커밋 이벤트의 `before` 값을 다시 쓰는 새 커밋을 만든다(`undo_of = seq`).
- 원 커밋 뒤 대상의 `ver`가 바뀌었으면 거절한다("그 뒤에 바뀌었다" — 화면이 이유를 보인다).
- 생성 커밋의 Undo는 철회로 처리한다(사유 = "Undone").
- Undo는 콘솔에서만 한다. 자기 커밋과 자기 AI가 한 커밋은 본인이, 남의 커밋은 `admin`이 되돌린다.
- as-built(I-07 — `atrium/core/service/undo.py`): 처리 순서는 권한(MCP면 `human_only` · 남의 커밋이면 admin — System 행위자의 커밋도 admin) →
  되돌릴 수 있는지 → 쓰기다. 거절 코드는 `not_undoable`(Undo 커밋 자신 · 이벤트 없음 · 아는 역연산이 없는 이벤트 · 등급이 `write`가 아님 —
  동작의 기본 등급을 **지금** 기록에 대한 각 객체의 `update` 규칙으로 올린 값이라, 팀원 Person을 고친 커밋은 되돌릴 수 없다) ·
  `already_undone`(`undone_by` 있음 — 커밋은 한 번만 되돌린다) · `changed_after`(`target` — 필드 이벤트는 대상 `ver`가 그 커밋의 마지막 이벤트
  `ver`와 다름, 관계·외부 참조 이벤트는 그 관계가 커밋이 남긴 상태가 아님)다. 역연산은 이벤트를 거꾸로 적용한다: `updated`·`retracted`·
  `restored` → `after`의 각 열을 `before` 값으로(필드면 `links` 거울과 검색 색인도), `created` → 철회(사유 `Undone`), `link.added`↔`removed`,
  `external_ref.added` → 제거, `external_ref.removed` → 같은 값으로 새 행, `task.status_changed`·`task.assigned` → 필드처럼 `before` 값으로(같은 종류의 이벤트), `task.note_added` → 그 메모를 철회(사유 `Undone`, 이벤트 `task.note_retracted` — 메모가 이미 철회됐으면 `changed_after`). 새 커밋의 이벤트는 실제로 일어난 종류(`<타입>.updated` · `.retracted`
  · `.restored` · `link.*` · `external_ref.*`)이고 요약 키는 `activity.commit.undone`이다. `Commit.undone_by`(저장 열 아님 — `undo_of`의
  역참조)를 읽기가 채운다. `Service.undo_blockers`가 같은 판정을 쓰기 없이 돌려줘 화면이 버튼을 회색으로 만든다.

## 6. 동작 카탈로그와 등급

동작은 두 곳에서 온다. **공통 동작**(`<타입>.list` · `get` · `search` · `create` · `update` · `retract` · `restore` · `purge`)은 타입
레지스트리가 타입마다 등급과 함께 선언하고, **이름 붙은 동작**(작업 상태 변경 · 미팅 결과 등)은 `atrium/core/domain/actions.py`가
선언한다. 둘을 합친 것이 동작 카탈로그다: `id` · 등급 · 필요 역할 · MCP 도구 이름(없으면 None) · 콘솔 라우트.
등급은 **MCP 경로의 처리**를 정한다. 콘솔의 사람은 역할이 허락하면 모든 등급을 실행한다.

| 등급 | MCP 경로 | 콘솔·CLI 경로 |
|---|---|---|
| `read` | 바로 실행 | 바로 실행 |
| `write` | 바로 실행 · `via=mcp` 표지 · 콘솔에서 Undo | 바로 실행 · Undo |
| `human` | **도구 없음** | 역할이 허락하면 실행 |

타입별 등급(공통 동작):

| 타입 | 읽기 | create · update | 비고 |
|---|---|---|---|
| Person | read · member | `contact`: write · `member`: human(admin — 사용자 관리) | 역할 변경·비활성화는 human |
| Task · Meeting | read | write | |
| Decision | read | create = `proposed`만 write · update = `proposed`일 때만 write | `decide` · `withdraw` · `supersede`는 human |
| Fact · Page | read | write | |
| System | read | write | 서비스 토큰 발급·폐기는 human(admin) |
| (모든 타입) | — | — | `retract` · `restore` · `purge`는 human(`purge`·`restore`는 admin) |

이름 붙은 동작:

| 동작 | 등급 | 역할 | MCP 도구 |
|---|---|---|---|
| `overview.get` · `schema.describe` · `activity.list` | read | member | `get_overview` · `describe_schema` · `list_activity` |
| `activity.get` | read | member | — (콘솔 커밋 상세 SCR-051) |
| `graph.overview` | read | member | — (웹 전용 — 콘솔 기억 지도 데이터, #159) |
| `external_ref.list` | read | member | `list_external_refs`(#222 — 콘솔 Links SCR-078 · 상세의 역조회도 이 동작, #221) |
| `agenda.list` | read | member | `agenda`(#244 — 일정 타입이 켜졌을 때만. 며칠 치 일정 + 열린 마감 작업을 현지 시각 순 한 줄씩, `[company] timezone`의 날짜, 최대 31일 · 200항목, 5분 넘은 `pending`이면 `notice` — `core/service/agenda.py`) |
| `link.add` · `link.remove` · `external_ref.add` · `external_ref.remove` | write(양 끝 타입의 update 등급 중 높은 것) | member | `link` · `unlink` · `add_external_ref` · `remove_external_ref` |
| `task.set_status` · `task.assign` · `task.add_note` | write | member | `set_task_status` · `assign_task` · `add_task_note` |
| `meeting.set_agenda` · `meeting.revise_notes` · `meeting.record_outcome` · `meeting.cancel` | write | member | `set_meeting_agenda` · `revise_meeting_notes` · `record_meeting_outcome` · `cancel_meeting` |
| `decision.propose` · `decision.mark_executed` | write | member | `propose_decision` · `mark_decision_executed` |
| `decision.decide` · `decision.withdraw` · `decision.supersede` | human | member | — |
| `fact.record` · `fact.supersede` | write | member | `record_fact` · `supersede_fact` |
| `page.revise` | write | member | `revise_page` |
| `page.edit` · `page.append` | write | member | `edit_page` · `append_page` |
| `page.history` | read | member | — (콘솔 이력 화면 SCR-077) |
| `page.fill_mentions` | human | admin | — (`atrimem links backfill-mentions` — #66) |
| `page.import` | write | admin | — (`atrimem import apply` — #82) |
| `task.retract_note` | human | member | — |
| `page.set_sensitive` · `task.set_sensitive` | human | admin | — (콘솔 상세의 Mark sensitive · Remove the mark — #124 · ADR-021) |
| `connection.set_sensitive_read` | human | admin | — (콘솔 Settings › Connections만 — #124 · ADR-021 ⑥) |
| `person.set_locale` | human | member(본인 기록만) | — (콘솔 사이드바의 언어 전환 — #170) |
| `commit.undo` | human | 본인 · admin | — |
| `user.*` · `settings.*` · `token.*` · `service_token.*` · `session.*` · `skin.*` | human | admin(본인 프로필·토큰은 본인) | — |

- `[미결]` 본인 프로필 쓰기는 Profile(I-14)에서 `user.*` 프로필 동작 하나로 둔다. 그때 `person.set_locale`(#170 — 팀원 Person 쓰기의 유일한 본인 예외)을 그 동작에 합친다. 그 전까지 `person.set_<필드>` 같은 형제 동작을 더 만들지 않는다.
- 공통 동작의 MCP 도구는 타입마다 따로 만들지 않고 공통 도구 하나가 `type` 인자로 받는다(`search` · `get` · `list` · `create` ·
  `update` — SCREENS §11). 공통 도구는 호출된 타입·동작의 등급을 다시 판정한다 — `human`이면 거절한다.
- "—"는 MCP 도구가 없다는 뜻이다(콘솔·CLI 전용). MCP 도구의 정본 목록은 SCREENS §11이다.
- **`graph.overview`(#159 — 웹 전용)**: 켜진 타입의 철회되지 않은 page · task · person 전부를 노드로, 두 끝이 모두 노드인 살아 있는
  링크(`from` · `rel` · `to`)를 한 번에 돌려준다. 노드 필드는 `id` · `type` · `title` · `area` · `created_at` · `updated_at` · `revs` ·
  `rev_times`(최근 5개, 최신 먼저) · `agent_at`(지난 24시간 안의 `via=mcp` 커밋이 그 객체를 대상으로 한 마지막 시각, 없으면 null) ·
  `summary`(200자까지) — `revs` · `rev_times` · `summary`는 page에만 있고 나머지는 null이다. 상한은 노드 3,000 · 링크 6,000이고, 넘으면
  `updated_at`(링크는 만든 커밋)이 최신인 것을 남기고 `truncated: true`와 자르기 전 수 `total_nodes` · `total_links`를 준다. 순서는
  노드 `updated_at` 최신 먼저(같으면 id), 링크 최신 먼저(같으면 관계 · id)로 고정이다. `ctx.hidden`의 id는 빠지고(사람 경로에서는
  빈 집합), 민감 노드는 남되 `title` · `summary`가 빈 글자다. `area`는 영역 키다(`atrium/core/domain/graph.py`, 자르기 전에 계산 —
  메인테이너 결정 2026-11-30): page = 지도에 있는 조상만 따라 올라간 가장 위 page(철회 · 숨김 · 없는 부모에서 멈춤, 고리는 두 번째
  방문에서 멈춤)의 id · task = 그것을 `mentions`하는 지도 위 page 중 링크가 가장 오래된 page의 영역, 없으면 `"Tasks"` · person =
  `"People"`. 제목이 같은 최상위 page 둘은 다른 영역이다. 답 최상위의 `areas`가 영역마다 한 번 `key` · `title`(뿌리 page의 제목,
  민감이면 빈 글자 · `Tasks` · `People`은 키와 같은 글자) · `count`(자르기 전 노드 수)를 count 내림차순 · key 오름차순으로 준다. MCP 도구로
  열지 않는다 — 3,000 노드 답이 에이전트 호출 하나에 너무 크다.
- **`external_ref.list`(#221)**: 외부 참조를 참조 단위로 묶어 돌려준다 — 같은 System의 같은 `ext_id`인 살아 있는 행들, `ext_id`가 없으면
  같은 `url`(`atrium/core/domain/external_refs.py`). 철회되지 않은 · 켜진 타입의 항목에 단 행만 세고, `ctx.hidden`의 항목에 단 행은 질의에서
  뺀다. 인자(모두 선택, 함께 걸림): `host`(링크의 호스트, 대소문자 무시) · `label`(라벨 일부, 대소문자 무시) · `ext_id_prefix` · `ext_id` ·
  `url`(정확히) · `object`(그 참조를 단 항목) · `limit`(1~100, 기본 50) · `cursor`. 답: `items`(각 `host` · `url` · `ext_id` · `system_id` ·
  `label` · `objects` — 오래된 행 먼저 20개까지 `id` · `type` · `title` · `sensitive` · `object_count`) · `total` · `next_cursor` · `hosts`(나머지
  인자가 남기는 참조의 호스트와 수, 100개까지). 순서는 호스트 이름(링크 없는 참조는 맨 뒤) → 이름(라벨 · 링크 · 외부 id, 대소문자 무시) →
  키로 고정이다. 본문은 싣지 않는다. 서버는 링크를 열지 않는다. MCP 도구 `list_external_refs`(#222)는 같은 답에서 참조마다 객체를
  5개까지만 남긴다(`ext_id`나 `url`로 참조 하나를 고르면 그대로) — SCREENS §11.
- 카탈로그 테스트는 세 가지를 확인한다. 하나라도 어긋나면 실패한다(REQ-007).
  - 모든 콘솔 POST 라우트와 모든 MCP 도구(공통 도구는 타입×동작 조합마다)가 카탈로그 동작 하나에 매핑된다.
  - 모든 카탈로그 동작에 처리기가 있다.
  - `human` 동작은 어떤 MCP 경로로도 실행되지 않는다.
- as-built(`atrium/core/service/catalog.py`): 카탈로그는 켜진 타입의 공통 동작 8개와, 필요한 타입이 모두 켜진 이름 붙은 동작을 합친다.
  지금 `actions.py`에 선언된 이름 붙은 동작은 `schema.describe` · `activity.list` · `activity.get` · `graph.overview`(read · MCP 도구 없음 — #159) · `external_ref.list`(read — 콘솔 #221 · MCP `list_external_refs` #222) · `link.add` · `link.remove` · `external_ref.add` ·
  `external_ref.remove` · `commit.undo`(human — I-07) · `task.set_status` · `task.assign` · `task.add_note` · `task.retract_note`(human — I-10) ·
  `page.revise` · `page.history`(read · MCP 도구 없음 — I-21) · `page.edit` · `page.append`(#54) · `page.fill_mentions`(human · admin — #66) · `page.import`(write · admin · MCP 도구 없음 — #82) · `page.set_sensitive` · `task.set_sensitive`(human · admin · MCP 도구 없음 — #121 · ADR-021) · `connection.set_sensitive_read`(human · admin · MCP 도구 없음 — #124) · `person.set_locale`(human · member · MCP 도구 없음 — #170: 대상은 호출자 본인 사람 기록만, 인자는 `locale` 하나(타입 필드 규칙 · 빈 값 거절 — 콘솔이 내놓는 언어만 보내는 것은 라우트 `POST /nav/language`의 몫), 이벤트는 `person.updated` — 팀원 Person의 `person.update`는 human · admin이라 일반 팀원이 자기 언어를 바꿀 수 없어서 둔 좁은 동작)이고, 나머지는 그 타입을 정의하는 이슈가 더한다. `<타입>.purge`는 카탈로그에 있지만 `atrium/core/store/purge.py`(I-23)
  전까지 `not_available`로 거절한다 — 다만 표시된 페이지 아래에 살아 있는 페이지가 있으면 그 전에 `marked_parent`로 거절한다(ADR-021 ④). 콘솔 POST 라우트는 실행할 동작을 라우트 대장(`atrium/app/web/routes.py` `RouteSpec.action`)에 선언한다(I-06). `tests/test_action_catalog.py`가 모든 카탈로그 동작에
  처리기가 있음 · human 동작에 MCP 도구가 없음 · 모든 카탈로그 쓰기 동작이 커밋 하나를 남김(REQ-006)을 확인한다.
  MCP 경로는 `tests/test_mcp_tools.py`가 확인한다(I-08): 모든 MCP 도구(공통 도구는 스키마가 내놓는 `type` 값마다)가 카탈로그 동작에
  매핑되고 MCP 도구 이름이 있는 카탈로그 동작은 모두 도구가 있음 · human 동작(기본 등급 · 기록에 따른 승격 — 팀원 Person 만들기·고치기·
  관계)은 어떤 도구로도 실행되지 않고 아무것도 남기지 않음 · `read` 토큰은 쓰지 못함. 콘솔 POST 라우트는 `tests/test_web_entity_registry.py`가 확인한다(I-06): 모든 POST 라우트가 카탈로그 쓰기 동작을 선언하거나
  데이터를 바꾸지 않는 이유와 함께 `NOT_DATA_POSTS`에 있음 · 각 타입 화면 POST가 선언한 동작만 실행함.
- **민감 표시(ADR-021 · #121):** 페이지의 민감 여부(자기 표시 또는 조상 — 철회된 조상 포함)를 바꾸는 이동은 `page.revise` ·
  `page.update`라도 human · admin으로 올라간다(MCP는 `human_only`, `atrium/core/service/page_writes.py`). 그런 이동을 되돌리는 Undo는
  `not_undoable`이다. 표시 자체는 `managed` 필드라 `create` · `update` · `revise_page`가 거절한다.
- `human`을 `write`로 바꾸는 변경은 ADR이 필요하다. AI의 제안을 사람이 승인하는 `approval` 등급은 후속 범위다(ADR-003 ⑦).
- **서비스 토큰**(§7)의 등급 상한은 `write`이고, 토큰에 적힌 타입에만 쓸 수 있다.

## 7. 인증·세션 (요약 — 정본 ADR-006)

- **사람**
  - 로그인: 자체 로그인(이메일 + scrypt 비밀번호). 다른 로그인 방식(OIDC 등)은 확장이 더한다(ADR-017 ⑥).
  - 세션: 서버 측(쿠키에는 랜덤 id, 저장은 해시), 14일 유휴 만료 · 로그인 뒤 최대 30일(설정 — #199), CSRF 토큰.
  - 계정은 `kind=member`인 Person에 붙는다. 자격증명은 인증 테이블에만 있다.
- **AI(MCP) — 개인 액세스 토큰**: PAT, 범위 `read`|`write`, 만료 필수(기본 90일 — #199). Claude Code 등 헤더를 넣을 수 있는 클라이언트용이다.
- **메모 수집 기기 — 개인 액세스 토큰 `capture`**(ADR-022 · #133): 같은 PAT의 셋째 범위. `POST /capture`로 수집함에 메모를 더하는 일만
  하고(쓰기 함수도 `page.create`만 — `CAPTURE_ACTIONS`), `/mcp`(`TokenCheck`가 없는 토큰과 같은 401)와 콘솔 화면(세션만 받음 — 401)에
  들어가지 못한다. OAuth 연결은 이 범위를 갖지 않는다(`OAUTH_SCOPES` — 동의 화면도 거절).
  화면이 생기기 전에는 CLI(`atrimem token create`)로 발급한다.
- **달력 앱 — 개인 액세스 토큰 `feed`**(ADR-023): 같은 PAT의 넷째 범위. 읽기 전용 작업 피드 `GET /feeds/<토큰>/tasks.ics`의 주소 속
  토큰으로만 쓰이고, `/mcp`(`TokenCheck` — 없는 토큰과 같은 401) · `/capture`(없는 토큰과 같은 401) · 콘솔 화면(세션만 — 401)에 들어가지
  못한다. 쓰기 함수는 이 범위에 어떤 동작도 허락하지 않는다. 피드 거름(담당 · 우선순위 · 에이전트 우편 · 제목 가리기)은 발급 때 토큰 행에
  저장되고, 민감 읽기 스위치는 없다(피드는 늘 민감 작업을 뺀다). OAuth 연결은 이 범위를 갖지 않는다. 발급은 CLI(`atrimem token create
  --scope feed`)다.
- **AI(MCP) — OAuth**: Claude 앱·ChatGPT 웹 커넥터용. MCP 공식 SDK의 인가 서버 구성 요소에 Atrium 로그인과 동의 화면을
  연결한다. 액세스 토큰 1시간, 갱신 토큰 30일 회전.
- **다른 시스템 — 서비스 토큰**(ADR-012 ⑤): 관리자가 System 객체에 발급한다. 범위 = 쓸 수 있는 타입 목록 + `read`|`write`,
  만료 필수(최대 1년). 행위자는 그 System(`S-<n>`), 경로는 `mcp`, 클라이언트 이름은 System 이름이다. System이 `retired`가 되면
  토큰은 즉시 무효다. `[미결]` 범위 표기와 발급 화면의 세부는 4단계 이슈에서 as-built로 정한다.
- PAT·OAuth 토큰의 행위자는 발급받은 팀원이다. 비활성 팀원의 토큰은 즉시 무효다. 비활성화 · 철회는 같은 커밋에서
  그 팀원의 세션 · 링크 · 개인 토큰 · OAuth 연결을 폐기하고, 재설정 링크 사용은 개인 토큰 · OAuth 연결도 폐기한다 — 다시 활성화해도 되살아나지 않는다(ADR-006 Amendment 2026-12-13).
- **연결과 민감 읽기 스위치(ADR-021 · #121)**: PAT 하나(`pat-<n>`) · OAuth 연결 하나(`oauth-<n>`)가 연결 하나다. 연결마다 민감 읽기
  스위치(끔 · 1시간 켬 · 켬 — `sensitive_read` · `sensitive_read_until`, 기본 끔)가 있고, 관리자가 콘솔에서만 바꾼다(#124 — CLI ·
  MCP 도구 없음). `TokenCheck`가 요청마다 토큰을 확인하면서 연결 키와 그 순간의 스위치 값(지난 1시간은 끔)을 클레임
  `connection` · `sensitive_read`에 싣고, `caller_of`가 `Caller.connection`(`AiConnection`)으로 만들어 모든 읽기 · 검색 · 쓰기에
  넘긴다(`Service.read` · `Service.search` · `Command.connection`). 연결 클레임이 없으면 호출하지 않는다. 콘솔 세션 · CLI는 연결이 없고
  늘 읽는다(`WriteContext.reads_sensitive`).
- **스위치 바꾸기(ADR-021 ⑥ · #124)**: 콘솔 Settings › Connections(SCR-061)의 버튼이 `connection.set_sensitive_read`(human · admin ·
  MCP 도구 없음, `target` = 연결 키, `{"value": "off" | "hour" | "on"}`)를 보낸다. 스위치 열은 여전히 두 저장소(`atrium/core/auth/personal.py` ·
  `oauth.py`)만 쓴다 — `atrium/app/connections.py` `Connections`가 `atrium.core.contracts` `ConnectionSwitches`로 그 둘을 잇고, `assemble`이 그것을
  `Service.connections`에 붙여 핸들러(`atrium/core/service/connection_writes.py`)가 커밋과 같은 트랜잭션에서 바꾼다. 이벤트는
  `connection.sensitive_read_changed`(전후 `sensitive_read` · `until`, `ver` 0), Activity 문장은
  `activity.connection.sensitive_read_<off|hour|on>`이다. `hour`를 다시 누르면 지금부터 새 1시간이고, 그 밖의 같은 값은 `no_change`다.
  human 등급이라 Undo가 없다. 폐기 · 만료된 연결은 `not_found`다. 다음 MCP 요청이 새 값을 읽는다(`TokenCheck`가 요청마다 읽는다).
- **읽기가 꺼진 연결의 읽기(ADR-021 ⑧ · #122)**: `WriteContext.hidden`이 호출마다 민감 id 집합을 한 번 읽는다(읽기가 켜진 연결 ·
  콘솔 · CLI는 빈 집합). `get` · `page.history`는 그 id에 없는 id와 똑같은 `not_found`를 주고(MCP `section` · `offset` · `tail` · `include_links`도 같다),
  `list`(`total` 포함) · `search`(순위 · 커서) · 링크(`links` · `links_total` — MCP `get`의 기본 응답은 `links_total`만, #184)는 저장소 질의 안에서 `id NOT IN …`으로 뺀다
  (`atrium/core/store/sensitive.py` `leave_out` — `entities` · `search_index` · `relations.links_of`). `describe_schema`는 그대로라
  `sensitive` 필드가 보이고, 꺼진 연결이 보는 항목의 값은 늘 거짓이다. MCP 안내문(`[mcp] instructions`) 뒤에는 모든 연결에 같은
  일반 문장 하나(`mcp.sensitive_note`)가 붙는다 — 항목 이름은 없다. 민감이 아닌 본문 글자가 민감 항목을
  적은 것은 거르지 않는다 — `atrimem lint`의 `sensitive_ref`가 그런 본문을 id로 알린다(#125). 모든 연결이 읽는 ops 산출물(영역 색인 ·
  lint 보고)은 그 페이지가 민감이 아니면 민감 제목 · 글을 싣지 않는다(#125 · RUNBOOK §6.8 · §6.14).
- **읽기가 꺼진 연결의 Activity와 쓰기(ADR-021 ⑧ · #123)**: 민감 항목에 닿은 커밋은 통째로 빠진다. `atrium/core/store/sensitive.py`
  `touching_commits`가 호출마다 한 번 그 seq 집합을 구하고(이벤트 `target`이 숨긴 id이거나, `summary` · `before` · `after`의 JSON
  글자 값이 숨긴 id 또는 그 일부 `W-7.r3` · `T-4.2`인 커밋. 글자 값은 `json_tree`로 보되 `"W-` 같은 접두가 없는 값은 `instr`로
  건너뛴다), `activity.list`는 그 집합을 `CommitFilter.left_out`(`seq NOT IN json_each(?)`)으로 목록과 `total` 질의 둘 다에 쓴다.
  `activity.get`(`changelog.get_commit(…, hidden)`)은 그 커밋 하나만 본다.
  쓰기는 `WriteContext.resolve`가 숨긴 id를 없는 id와 같은 `not_found`로 거절해 모든 처리기가 같은 답을 준다(관계 양 끝 · 작업 ·
  페이지 · 참조 필드). 예외는 판단 2 = C의 둘뿐이고 페이지에만 해당한다(`hidden_page_ok`) — 페이지 `create`의
  `parent`(`HIDDEN_OK_ON_CREATE`)와 `page.append`의 대상(`base_ver`는 보지 않음). 페이지를 숨긴 부모 아래로 옮기려는 `revise_page` · `update`는 없는 부모와 같은
  `fields.parent not_found`, `remove_external_ref`는 숨긴 객체의 참조를 없는 객체와 같이 다룬다. `Service.apply`는 쓰기 뒤 대상이
  그 연결에 숨겨졌는지 다시 읽어 `Applied.hidden`을 싣고, MCP 쓰기 답은 그때 `id` · `commit` · `ver` · `url`만이다(크기 경고
  `size_warning`도 없다 — #185, 숨기지 않은 대상은 그 연결로 `page.get`을 다시 읽어 길이와 종류를 본다). 같은 키의
  되풀이(`_replay` — 모든 AI 연결이 같은 사람이라 키 공간을 함께 쓴다)도 숨긴 커밋은 위 두 쓰기(`BLIND_WRITES`)를 같은 곳에
  (같은 페이지 · 같은 부모, `_same_place`) 할 때만 최소 답으로 주고 나머지는 이름 없는 `not_found`다.
- **연결별 쓰기 예산**(2026-12-12 내부 보안 점검 C8 · `atrium/app/mcp/write_budget.py`): 쓰기 도구 호출은 인자를 JSON으로 적은
  UTF-8 바이트만큼 그 연결(`pat-<n>` · `oauth-<n>`)의 예산을 쓴다. 지난 한 시간(미끄러지는 창)에 32 MiB 또는 3,000회를 넘으면 실행하지
  않고 `too_many_writes`로 거절한다. 읽기는 세지 않는다. 메모리에만 두므로 재시작하면 새로 센다. 리비전이 본문 전체를 저장하므로
  새거나 고장 난 연결이 DB를 몇 시간 만에 기가바이트로 키우는 것을 막는다. [미결] 리비전을 차이(diff)로 저장하기 · 설치별 예산 설정.
- as-built(I-08 — `atrium/core/auth/personal.py` · `atrium/app/mcp/server.py` · `atrium/cli/tokens.py`):
  - 토큰 = `atr_pat_` + 랜덤 32바이트(URL-safe). 저장은 SHA-256과 이름(1~80자 — 커밋의 `client`가 된다) · 범위 · 만료 · 마지막 사용 시각이다.
    원문은 발급 때 한 번 출력된다. 마지막 사용 시각은 5분 넘게 묵었을 때만 고친다.
  - 발급(Settings › Connections 전까지): `token create <email|P-n> --name "<이름>" --scope read|write [--expires-in-days N(기본 90 · 최대 3650)]`
    · `token list [<email|P-n>]`(원문 없이) · `token revoke <id>`. id는 정리 뒤에도 다시 쓰이지 않는다(`AUTOINCREMENT`, #29).
  - `/mcp`의 Bearer 검사는 SDK의 `BearerAuthBackend` + `RequireAuthMiddleware`가 하고, 토큰 판정은 `TokenCheck`가 `PersonalTokens.verify`로
    한다 — 없음 · 모름 · 폐기 · 만료 · 비활성 팀원이면 401과 `WWW-Authenticate: Bearer error="invalid_token"`이다. OAuth를 켜면
    `resource_metadata`가 더해진다(아래 I-09).
  - 호출은 `via=mcp` · `client` = 토큰 이름 · `scope` = 토큰 범위로 쓰기 함수에 간다. 전송은 상태 없음 · JSON 응답이라 세션 id가 없고,
    DNS 재바인딩 보호로 `Host`는 `server.base_url`의 호스트와 루프백만 받는다(그 밖은 421).
  - 실측(2026-11-18, 합성 데이터 · 127.0.0.1 · `mcp` 2.3.0): `atrimem serve`에 PAT를 발급하고 SDK 클라이언트(`mcp.Client` + Streamable HTTP)와
    `curl`로 붙었다. 도구 목록 11개 · `describe_schema` · `create`(연락처) · `search`(2글자 `서울` · 3글자 `구매팀`) · `update`(`base_ver`) ·
    `get` · `list_activity`(`via=mcp` · `client` = 토큰 이름 기록 확인) · 팀원 만들기 거절(`human_only`) · 토큰 없음·틀림 401(`WWW-Authenticate`) ·
    실행 중 `token revoke` 뒤 401을 확인했다. 프로토콜은 2025-06-18(`initialize`)과 2026-07-28(SDK 클라이언트가 고른 판) 둘 다 응답했고
    두 판 모두 `[mcp] instructions`가 전달됐다. Claude Code 앱 자체의 연결(`claude mcp add --transport http …`)은 사용자 설정을 바꾸므로
    이 실측에 넣지 않았다 — 운영 개시 이슈(I-11)에서 실제 설정으로 확인한다.
- as-built(#133 — `atrium/app/web/capture.py` · `atrium/core/domain/capture.py` · ADR-022): `POST /capture`(라우트 대장 접근 수준 `capture`)는
  `[capture] inbox`가 없으면 404 `capture_disabled`다. `Authorization` 머리글이 있으면 그것만 본다 — `capture` 토큰이면 그 팀원 ·
  연결(`pat-<n>`과 스위치 값) · `client` = 토큰 이름 · `scope` = `capture`, 없음 · 폐기 · 만료는 401(`WWW-Authenticate: Bearer`),
  `read` · `write` 토큰은 403 `insufficient_scope`. 머리글이 없으면 로그인 세션 + CSRF(없으면 401 · CSRF가 틀리면 403)이고 연결이 없다.
  본문은 JSON 객체나 폼(그 밖 · 파서가 감당 못 할 만큼 깊은 JSON은 400), 필드가 틀리면 400 `{error: invalid, field}`. Bearer 머리글이 있는
  요청의 답에는 CSRF 쿠키를 싣지 않는다(기기 — 세션 경로는 싣는다). 첫 줄은 공백과 서식 문자(U+200B · U+FEFF 등 `Cf`)만 있는 줄을 건너뛴다. 토큰(`pat-<n>`) · 세션(쿠키 해시)마다 1분에
  30건(`SlidingWindow` — 메모리), 넘으면 429 `Retry-After: 60`. 명령은 `page.create`(`via=web` · `kind=note` · `parent` = 수집함)이고
  id는 `Idempotency-Key`(없으면 필드 `key`)가 있으면 `capture:<P-n>:<키>`, 없으면 새 UUID다. 쓰기 함수의 거절은 비밀값이면 422
  `{error: secret_found, kinds}`, 그 밖의 필드 오류는 422 `{error: invalid, fields}`, 범위 · 역할 · 행위자는 403, 나머지는 409
  `{error: <거절 코드>}`다. 답은 `{id, url}`뿐(새로 만들면 201, 같은 키면 200) — 민감 수집함(ADR-021 판단 2 = C)도 같다.
- as-built(ADR-023 — `atrium/app/web/feed.py` · `atrium/core/domain/feed.py` · `atrium/core/domain/ics.py`): `GET /feeds/{token}/tasks.ics`
  (HEAD 포함 · 라우트 대장 접근 수준 `feed` · REQ-010 공개 목록)는 주소 속 토큰만 본다 — 세션 · `Authorization` 머리글 · CSRF 쿠키 없음.
  `feed` 범위의 살아 있는 토큰(폐기 · 만료 아님 · 주인이 활성 팀원)이 아니면 어떤 경우든 같은 404 `Not found`(`text/plain` ·
  `WWW-Authenticate` 없음 · `Cache-Control: no-store`)다. 통과하면 마지막 사용 시각을 갱신하고(5분 단위 — 다른 PAT와 같다), 토큰
  (`pat-<n>`)마다 1분에 30건(`SlidingWindow` — 메모리, 31번째는 429 `Retry-After: 60`). 내용은 주인 팀원으로 `task.list`를 읽은 것이다
  (`via=web` · 연결 = 그 토큰, 민감 읽기는 늘 끔 — 행의 스위치 값과 상관없이 · 거름 `status ≠ done` · `due` 있음 · 토큰의 우선순위 ·
  `due` 오름차순 · 최대 1,000행). 담당(`me_or_none` 기본 · `me` · `anyone`)과 에이전트 우편(제목이 `[to:`로 시작 — 대소문자 무시 ·
  `exclude` 기본 · `include` · `only`) 거름은 `core/domain/feed.py`가 적용한다. 작업 하나 = 종일 VEVENT 하나: `UID` `T-<n>@<base_url
  호스트>` · `DTSTAMP` = `updated_at`(UTC) · `DTSTART;VALUE=DATE` = 마감일 · `DTEND;VALUE=DATE` = 다음 날 · `SUMMARY` `[p1] <제목>`(가림이면
  `[p1] Atrium task T-<n>` — 주인의 언어, 카탈로그 `feed.masked_title`) · `PRIORITY` p1 → 1 · p2 → 5 · p3 → 9 · `URL` = `DESCRIPTION` =
  `<base_url>/tasks/T-<n>` · `TRANSP:TRANSPARENT`. 순서는 마감일, 같은 날은 작업 번호. 달력 머리는 `VERSION:2.0` ·
  `PRODID:-//AtriMem//Atrium task feed//EN` · `CALSCALE:GREGORIAN` · `METHOD:PUBLISH` · `X-WR-CALNAME` = 토큰 이름. 텍스트는 RFC 5545로
  이스케이프하고(`\\` `;` `,` 줄바꿈 → `\n`, 그 밖 제어 문자는 뺀다) 줄은 75옥텟에서 접는다(UTF-8 문자를 자르지 않음 · CRLF). 답은
  `text/calendar; charset=utf-8` · `Cache-Control: private, max-age=900`. 접근 기록(`RedactLinkTokens`)은 `/feeds/` 뒤의 토큰을
  `[redacted]`로 가린다.
- as-built(I-09 — `atrium/core/auth/oauth.py` · `atrium/core/auth/redirects.py` · `atrium/app/mcp/server.py` · `atrium/app/web/server.py`):
  - 켜기: `[mcp] oauth = true`(`[mcp] enabled`도 켜져 있어야 한다). 끄면 OAuth 경로는 404이고 401에 `resource_metadata`가 없다.
  - SDK가 맡는 것: 인가 서버 메타데이터(`/.well-known/oauth-authorization-server`) · 보호 자원 메타데이터(`/.well-known/oauth-protected-resource/mcp`) ·
    동적 등록(`/register`) · 인가(`/authorize` — 클라이언트·리디렉션 주소·범위 확인, `code_challenge_method`는 S256만) · 토큰(`/token` — 코드 만료 ·
    리디렉션 주소 일치 · PKCE 검증 · 갱신) · 폐기(`/revoke`). 경로는 SDK가 정하고 라우트 대장(REQ-010)에 OAUTH 접근 수준으로 올라 있다.
  - Atrium이 공급자 훅(`OAuthProvider`)에서 정한 것: 저장은 전부 `OAuthGrants`(SHA-256만 — REQ-009) · `/authorize`는 동의 화면(SCR-092)으로 보낸다 ·
    리디렉션 주소는 `https://claude.ai/api/mcp/auth_callback`, ChatGPT 커넥터의 `https://chatgpt.com/connector_platform_oauth_redirect`와
    `https://chatgpt.com/connector/oauth/{callback_id}`(경로 한 조각 `[A-Za-z0-9_-]` · 질의·조각·포트 없음 — RFC 9207 발급자 식별을 알리지 않으므로
    ChatGPT는 뒤의 것을 쓴다, #63), 루프백(`http://127.0.0.1` · `[::1]` · `localhost`, 포트 무관 — 등록 때와 포트만
    달라도 받는다)만 등록된다 · 클라이언트는 **공개 클라이언트**로 등록된다(요청이 `client_secret_post`여도 `none`으로 바꾸고 비밀값을 내지도
    저장하지도 않는다 — PKCE가 대신한다) · 허용 grant는 `authorization_code` · `refresh_token`뿐 · `resource`가 있으면 이 서버의 `/mcp`여야 한다(아니면
    `invalid_target`).
  - 수명: 동의 대기 10분 · 코드 5분 한 번 · 액세스 토큰 1시간 · 갱신 토큰 30일(쓸 때마다 회전 — 새 갱신 토큰이 다시 30일). 쓴 코드나 회전된 갱신
    토큰이 다시 오면 재사용으로 보고 그 연결 전체를 폐기한다(`invalid_grant`). 갱신으로 범위를 좁힐 수는 있어도 넓힐 수는 없다.
  - 범위: `read` | `write`(`write`가 `read`를 포함 — 토큰 응답의 `scope`는 `read` 또는 `read write`). 동의 화면은 클라이언트가 요청한 만큼만 보이고
    기본 선택은 `read`다. 호출은 `via=mcp` · `client` = 등록 이름(`client_name`, 공백 정리 · 80자 · 없으면 `OAuth client`) · `scope` = 토큰 범위로 간다.
  - 동의 화면(`/oauth/authorize`)은 세션이 필요하다. 로그인 전이면 401 화면의 [Sign in]이 요청 id를 담아 돌아온다(`next`가 GET의 쿼리를 유지).
    동의 화면은 **그 인가를 시작한 브라우저에서만** 답한다: SDK의 `/authorize`가 동의 화면으로 보내는 302에 요청별 쿠키
    (`atrium_consent_<요청 id 해시 16자>` · `Path=/oauth/authorize` · `HttpOnly` · `SameSite=Lax` · https면 `Secure` · 10분 — `ConsentBinding`)를 붙이고,
    화면과 답은 그 쿠키가 없으면 403 "Open this from the app"이다 — 누군가 자기 브라우저에서 시작한 동의 링크를 팀원에게 보내 허용을 받아 내지 못한다
    (2026-12-12 내부 보안 점검 C4). 클라이언트 이름은 스스로 등록한 이름이라 "검증되지 않음"을 함께 보인다.
    허용·거부 모두 303으로 리디렉션 주소에 돌아가고 `state`와 `iss`(RFC 9207 — 메타데이터의 issuer와 같은 문자열)를 단다. 거부는 `access_denied`.
    브라우저는 폼 제출 뒤의 리디렉션에도 `form-action`을 적용하므로(issue #37), 대기 중인 동의 화면 응답만 CSP를
    `form-action 'self' <리디렉션 origin>`으로 바꾼다. origin은 저장된(검증된) 요청의 리디렉션 주소에서 스킴·호스트·포트만 다시 만든 값이고
    (`redirect_origin`), 평범한 origin 꼴이 아니면 `'self'`만 남는다(`consent_policy`). 다른 모든 응답은 `form-action 'self'`다(문서 대시보드 파일만 `'none'` — SCR-095 · #198).
  - 액세스 토큰은 `atr_oat_`, 갱신 토큰은 `atr_ort_`, 코드는 `atr_oac_`로 시작한다. `TokenCheck`는 접두어로 PAT와 구별한다. 연결을 폐기하거나
    팀원을 비활성화하면 그 연결의 토큰은 다음 요청부터 401이다. housekeeping은 결정·만료된 요청 · 만료 코드 · 만료 토큰 · 폐기·토큰 없는 연결 ·
    등록 뒤 하루가 지나도록 연결·코드·대기 요청이 없는 클라이언트를 지운다(회전된 갱신 토큰은 만료까지 남겨 재사용을 잡는다). 시작 때 한 번,
    실행 중에는 `/register`·`/authorize`가 쓰일 때 5분에 한 번까지(`OAuthSweep` → `prune_oauth_rows`) 돈다. `/authorize`는 요청을 저장한 뒤에
    정리하므로 그 요청의 클라이언트는 지워지지 않는다.
  - 로그인 없는 표면의 상한(issue #32): 본문은 콘솔이 1 MiB에서 413으로 끊는다(아래 I-05). `/mcp`는 2 MiB(`MCP_MAX_BODY_BYTES` — 가장 큰 페이지
    본문을 JSON으로 이스케이프해도 약 300 KB)에서 같은 방식으로 끊는다 — SDK의 4 MiB보다 먼저, SDK 버전과 상관없이(2026-12-12 내부 보안 점검 C7). 등록 클라이언트는 쓰는 필드
    (`client_id` · `client_id_issued_at` · `client_name` · `redirect_uris` · `grant_types` · `response_types` · `token_endpoint_auth_method` · `scope`)만
    저장·응답하고 그 JSON이 4096바이트를 넘으면 `invalid_client_metadata`다. `/register`는 주소당 1시간에 10번, 연결 없는 클라이언트가 200개
    이상이면 누구도 등록하지 못한다(둘 다 본문을 읽기 전 429 `too_many_requests` · `Retry-After`). `/authorize`는 `state` 512자 · `code_challenge`
    128자를 넘으면 `invalid_request`, 한 클라이언트의 미결정 요청이 10개면 `temporarily_unavailable`로 리디렉션 주소에 돌려준다(저장 없음).
  - CLI: `token list`가 PAT 뒤에 OAuth 연결을 `oauth-<n>`으로 보이고(`<클라이언트> (OAuth)` · 범위 · 시작 시각 · 마지막 사용), `token revoke oauth-<n>`이
    연결을 끊는다.
  - 실측(2026-11-18, 합성 데이터 · 127.0.0.1 · `mcp` 2.3.0): `atrimem serve`를 `[mcp] oauth = true`로 띄우고 SDK 클라이언트(`OAuthClientProvider` +
    `mcp.Client`)가 실제 HTTP로 401(`resource_metadata`) → 보호 자원·인가 서버 메타데이터 → 동적 등록(공개 클라이언트로 바뀜) → `/authorize` → 동의 화면
    허용(로그인 세션 · CSRF) → 코드 + PKCE → 토큰 → 도구 목록·`create`·`list_activity`(`client` = 등록 이름) → 저장된 토큰이 만료된 것으로 두고 갱신
    (동의 없이 · 갱신 토큰 회전) → 옛 갱신 토큰 재사용 `invalid_grant` → 연결 폐기로 새 토큰도 401 → 실행 중 `token revoke oauth-<n>` 뒤 401까지
    확인했다. 같은 흐름을 `tests/test_mcp_oauth.py`가 ASGI 전송으로 돈다.
- as-built(I-05 — `atrium/core/auth` · `atrium/app/web/sessions.py`):
  - 계정 = `kind=member` Person. 연락처는 계정이 없다. 이메일은 앞뒤 공백을 빼고 소문자로 맞춰 찾는다.
  - 비밀번호: `scrypt$n$r$p$<솔트 hex>$<해시 hex>`로 저장하고(n=2^14 · r=8 · p=1 · 솔트 16바이트 · 해시 32바이트) 상수 시간으로
    비교한다. 길이 12~256자. 모르는 이메일도 미끼 해시를 한 번 계산해 응답 시간으로 계정 유무가 드러나지 않는다.
  - 로그인 거절은 한 문장이다(모르는 이메일 · 틀린 비밀번호 · 비활성 · 아직 비밀번호 없음).
  - 시도 제한: **실패**만 센다. IP별 10분에 5회가 차면 그 IP는 어느 이메일이든 맞는 비밀번호도 429다. 이메일별 10분에 5회가 차면 그 이메일은
    창 안에 실패 기록이 있는 IP(이메일 무관)와 IP를 모르는 요청에서 429이고, 실패 기록이 없는 IP에서는 확인한다 — 맞으면 들어오고, 틀리면 그
    IP에 실패가 남아 다음부터 거절된다(issue #32 — 남의 추측이 주인을 막지 않게. ADR-006 Amendment 2026-11-19). 프로세스 메모리에 두므로
    (1 worker) 재시작하면 초기화되고, 창이 지난 키는 창마다 한 번 쓸어 낸다. 계정별 상한(#199 · ADR-006 Amendment 2026-12-10): 이메일별
    1시간에 10회 실패하면 실패 기록이 없는 IP도 429다. 예외는 기기 표지(`atrium_device` = `<팀원 id>.<HMAC-SHA256(세션 키, "device|" + id)>`,
    `HttpOnly` · `SameSite=Lax` · https면 `Secure` · 1년)가 입력한 이메일의 팀원 것인 브라우저다 — IP별 · 이메일별 규칙만 받는다. 표지는
    로그인 성공 · 링크로 비밀번호를 정했을 때 · 로그인한 채 콘솔을 쓸 때(없거나 다른 팀원 것이면) 준다. 콘솔은 scrypt 검사를 작업 스레드에서 돌린다(`sign_in_async` —
    DB는 이벤트 루프 스레드에서만 만진다). 한 번에 도는 scrypt 검사는 `MAX_PARALLEL_PASSWORD_CHECKS`(2)개까지이고 나머지는 기다린다.
    254자를 넘는 이메일은 시도 제한 키도 비밀번호 검사도 없이 틀린 로그인이다(2026-12-12 내부 보안 점검 C9).
  - 접근 로그: uvicorn 접근 로그 줄의 `/invite/<token>`과 동의 화면의 `request=<id>`(인코딩된 `next` 안 포함)를 `[redacted]`로 바꾼다
    (`RedactLinkTokens`).
  - 세션: 쿠키 `atrium_session` = 랜덤 32바이트(URL-safe), 저장 = SHA-256. 마지막 사용 뒤 14일, 또는 로그인(`created_at`) 뒤
    `[auth] session_max_days`(기본 30일)가 지나면 무효(마지막 사용 시각은 5분 넘게 묵었을 때만 고친다 — #199). 쿠키는 `HttpOnly`·`SameSite=Lax`·(https면)`Secure`·Max-Age 14일이고 로그인한 응답마다 다시 내려
    유휴 기준을 맞춘다. 요청마다 팀원이 활성·철회 안 됨인지 다시 본다 — 비활성화하면 다음 요청부터 401이다.
  - CSRF: 로그인 전 폼(로그인 · 초대 수락)은 이중 제출 쿠키, 로그인 뒤에는 세션에 결합한 토큰(HMAC-SHA256(세션 키, 세션 쿠키))만 받는다.
  - 일회용 링크: `/invite/<token>`, 랜덤 32바이트 · SHA-256 저장 · 72시간 · 한 번(`UPDATE … WHERE used_at IS NULL`로 경쟁해도 하나만 쓰임).
    비밀번호가 없으면 `invite`, 있으면 `reset`이다. 새 링크를 만들면 그 팀원의 열린 링크는 폐기된다. 링크로 비밀번호를 정하면
    그 팀원의 세션과 열린 링크가 모두 무효가 된다. 비밀번호 변경(`Accounts.change_password` — 화면은 I-14)도 세션을 모두 끊는다.
  - 링크 발급은 Settings › Users(I-14) 전까지 CLI `user invite <email> [--name] [--role] [--by P-n]`(새 이메일이면 쓰기 함수로 팀원을
    만든다 — `via=cli`, 행위자 = 관리자) · `user reset <email> [--by P-n]`이다. 서버는 메일을 보내지 않고 링크를 한 번 출력한다.

## 8. 회사별 설정 패키지

설정 패키지 = `config/atrium.toml` + 선택 `config/branding/logo.svg`. **코드는 회사를 모른다**(REQ-011).
설치 사이의 차이도 이 설정의 값과 확장 설치 여부로만 둔다(ADR-017 ③). 워크스페이스 하나가 설치 하나 · 데이터 폴더
하나다(ADR-017).

- 설정은 파일로만 바꾸고 재시작으로 반영한다. 화면(Settings › Company)은 읽기 전용이다.
- 설치 때 `atrimem init`이 합성 예시에서 만든다.

```toml
[company]
name = "Example Co"
timezone = "America/Chicago"
currency = "USD"
default_locale = "en"        # en | ko
week_starts_on = "monday"

[server]
base_url = "https://atrium.example.com"   # 초대 링크·MCP 안내·OAuth의 기준 주소
# trusted_proxies = ["172.18.0.0/16"]      # X-Forwarded-For를 믿을 앞단 프록시 — 주소 하나 또는 사설 · 로컬 범위 안의 망. 없으면 127.0.0.1 · ::1만(#177)

[types]
# 켤 타입(기본 = 설치된 코드가 정의한 타입 전부). person · task는 항상 켜진다. 끈 타입은 사이드바·라우트·MCP 도구·관계 후보에서 함께 사라진다.
# 나머지 예약 타입 이름은 확장의 몫이다 — 설치된 것이 아무도 정의하지 않은 이름을 넣으면 시작 때 경고하고 무시한다.
enabled = ["page"]

[meetings]
agenda_limit = 3

[skins]
home = "overview"            # Home에 띄울 스킨 — 데이터 폴더 skins/ 또는 내장 스킨 이름

[auth]
local_login = true
google_login = false
google_client_id = ""        # 시크릿은 secrets/google_client_secret
google_allowed_domains = []  # 비어 있으면 도메인 제한 없음(등록된 이메일만 통과는 항상)
# session_max_days = 30      # 세션은 쓰고 있어도 로그인 뒤 이 날수가 지나면 끝난다(1~365 — #199)

[mcp]
enabled = true
oauth = false                # Claude 앱·ChatGPT 웹 커넥터용 OAuth(ADR-006 ⑤)
instructions = "This is the memory of Alex Admin: wiki pages and tasks. Write in the language the page is in."  # 연결 때 AI에게 주는 범위 안내

[backup]
daily_at = "03:30"           # 회사 시간대
slots = 7                    # 요일 슬롯 순환
recipients = []              # age 공개키(age1…) — 넣으면 아카이브를 봉인한다(ADR-020). 비밀키는 서버에 두지 않는다

[docs]
enabled = false              # true = 서버 체크아웃의 docs/(대시보드 · 정본 · ADR)를 /docs에 읽기 전용으로(이 프로젝트 설치 전용 — REQ-087)

[lint]
# map_page = "W-1"           # 모든 AI가 처음 읽는 지도 페이지 — 넣으면 `atrimem lint`가 그 깨진 참조와 14일 넘은 갱신을 보고한다(#95)

# [lint.speaker]             # 기록 페이지에서 말한 이 표시가 없는 결정 줄(#104) — 없으면 그 절이 없다
# since = 2026-11-24         # 이 날(회사 시간대)부터 더해진 줄만 센다 — 기록 페이지는 덧붙이기만 하므로
# title_prefixes = ["[Decisions]"]  # 제목이 이것으로 시작하고 …
# kinds = ["log"]            # … 종류가 이것인 페이지(하나 이상 넣는다 · 넣은 거름은 모두 맞아야 한다)
# markers = ["Owner(", "Agent(", "Proposal:"]  # 예시 — 결정 줄(맨 위 목록 줄)이 이 중 하나로 시작하면 표시가 있다

[index]
areas = []                   # `atrimem index`의 영역 색인(#94): [{ parent = "W-n", page = "W-m" }, …] — parent의 하위 페이지 목록을 page에 쓴다

[metrics]
mcp_response_sizes = false   # true = MCP 도구 응답마다 크기를 기록(도구 · 대상 id · 부른 쪽 · 바이트 — 인자 · 내용은 안 남김) · `atrimem lint`가 큰 응답을 보고(#98)

[capture]
# inbox = "W-1"              # `POST /capture`가 메모를 저장할 수집함 페이지(ADR-022) — 없으면 꺼짐(404)

[review]
skip_page_kinds = []         # Review가 빼는 페이지 종류의 갱신(#155) — 예: 규칙대로 고쳐 쓰는 상태·기록 페이지면 ["status", "log"].
                             # 커밋의 모든 변경이 그 종류 페이지의 갱신일 때만 뺀다 — 만들기 · 철회 · 다른 항목이 섞인 커밋은 남는다. Activity는 그대로

[console]
theme = "light"              # light | dark — 팀원이 자기 테마를 고르기 전의 테마 · 로그인 등 세션 없는 화면의 테마(#165)

[search]                     # 검색 순위(#108) — 콘솔 · MCP `search` · `atrimem eval recall`이 같다
title_weight = 4             # 검색어 낱말마다 그 낱말이 든 필드의 가중치를 더해 큰 순(0~100 · 0 = 세지 않음) ·
summary_weight = 2           # 같으면 같은 가중치의 bm25, 그다음 갱신 역순. 두 배씩이라 제목 일치가 요약+본문 일치보다,
body_weight = 1              # 요약 일치가 본문만의 일치보다 늘 앞선다

[[bootstrap.users]]          # `atrimem init`이 한 번만 읽는다 — 그 뒤 팀원은 DB 데이터
name = "Alex Admin"
email = "alex@example.com"
role = "admin"
```

- 팀원 목록은 **설치 때만** 설정에서 읽고, 그 뒤로는 DB 데이터(Settings › Users)다. 사람을 추가·변경한 기록이 Activity에
  남게 하려는 것이다. as-built(`atrium/core/service/bootstrap.py`): `atrimem init`이 팀원이 하나도 없을 때만 `[[bootstrap.users]]`를 쓰기
  함수로 만든다(사람마다 커밋 하나 · `via=system`). 첫 admin은 자기 자신을 행위자로 만들고(행위자 = 새 id — 팀원이 없을 때 한 번만
  허용), 나머지는 그 admin이 만든다. admin이 없으면 거절한다. 멱등 키는 `bootstrap:<이메일>`이다.
- 설정 검증은 시작 때 한다. 틀리면 어느 키가 왜 틀렸는지 출력하고 시작하지 않는다. 켠 타입이 끈 타입에 필수로 기대면
  (예: `engagement`를 켜고 `organization`·`business_line`을 끔) 시작하지 않는다.
- as-built 검증 규칙(`atrium/core/config/loader.py`): 필수 키는 `company.name` · `server.base_url` 둘이고 나머지는 위 예시 값이 기본값이다
  (`company.timezone`만 기본 `UTC`). 모르는 절·키는 오타로 보고 거절한다. 문제를 하나에서 멈추지 않고 모두 모아 `절.키: 이유`로
  출력한다. 시간대는 IANA 이름 · 통화는 대문자 3글자 · `meetings.agenda_limit`은 1~20 · `backup.slots`는 1~7 · `server.trusted_proxies`는 IP 주소 하나(`/32` · `/128` 표기 포함 — 공인 주소도 된다)이거나, 사설 · 로컬 범위 안에 통째로 드는 망이다(10/8 · 172.16/12 · 192.168/16 · 127/8 · ::1 · 169.254/16 · fe80::/10 · CGNAT 100.64/10(테일넷 주소) · ULA fc00::/7 — `PROXY_NETWORKS`). 그 밖의 망(`0.0.0.0/1` · `8.0.0.0/8` · `::/1` · `/0`), IPv4 매핑 IPv6 망(`::ffff:0:0/96`), 호스트 비트가 남은 망(`172.18.0.1/16`), `*`는 항목 번호와 값을 대고 거절한다 · `backup.recipients`는 age X25519 공개키(`age1` + 58자 — 비밀키 모양이면 값을 찍지 않고 거절) · `lint.map_page`는 `W-숫자` · `lint.speaker`는 있으면 `since`(TOML 날짜 또는 `"YYYY-MM-DD"`) · 빈 값 없는 `markers` 하나 이상 · `title_prefixes`나 `kinds` 하나 이상이 필요하다 · 로그인 방식은 하나
  이상 켜져야 하고 `google_login`이면 `google_client_id`가 필요하다. `bootstrap.users`의 이메일은 소문자로 정규화하고 유일해야 한다.
  `index.areas`는 `{ parent, page }` 표의 배열이고 둘 다 `W-n` 꼴이다 — 색인 페이지가 자기 영역의 상위 페이지이거나 두 영역이 한 색인 페이지를
  나눠 쓰거나, 색인 페이지가 `lint.map_page`(손으로 쓰는 지도)이면 거절한다. 페이지가 실제로 있고 철회되지 않았는지는 `atrimem index`가 돌 때 본다(#94).
- 켤 수 있는 타입과 필수 의존은 레지스트리에서 구한다(#146 · ADR-017 Amendment 2026-11-27): 시작 순서는 레지스트리 → 설정이고,
  `atrium/app/wiring.py` `type_catalog`가 만든 `TypeCatalog`(정의된 타입 · 항상 켜진 타입 · 늘 필수인 `ref` 필드마다 그 `to`)를 로더에 넘긴다.
  `[types] enabled`의 기본값은 정의된 타입 중 항상 켜진 것이 아닌 전부다(코어만이면 `page`). 예약 이름(ADR-013 ③ 열두 개) 중 아무것도
  정의하지 않은 것은 경고(`types.enabled: <이름들> — reserved type(s) that no installed extension defines; ignored`) 후 무시하고, 예약 밖 이름은
  오류다. 경고는 `AtriumConfig.warnings` → `Assembled.warnings`로 가서 `atrimem serve`가 stderr에 `WARNING:`으로 찍는다.
- 확장의 설정 절(`ConfigSection`)은 코어 절 목록(`CORE_SECTIONS`)에 합쳐진다. 값은 `AtriumConfig.extensions[<절 이름>]`이고, 절의 문제는
  코어 문제와 함께 `<절>: <이유>`로 나온다. 확장이 빠지면 그 절은 다시 "is not a known section"이다. 코어 절과 같은 이름은 시작 때 거절한다.
- 합성 예시 설정의 정본은 `atrium/core/config/atrium.example.toml`이고, `atrimem init`은 설정 파일이 없을 때만 이것을 복사한다.
- `[docs] enabled`는 기본 꺼짐이다. 켜면 `atrium/app/wiring.py`가 코드 위치에서 계산한 `docs/`(`DOCS_DIR`)로 `DocsLibrary`를 만들어 콘솔에 넘긴다 —
  경로는 설정으로 바꾸지 않는다. 문서를 볼 필요가 없는 설치는 끈 채로 둔다(SCR-095 · issue #49). wheel에는 `docs/`가 없다 — 코드 위치의 부모에
  `pyproject.toml`과 `docs/`가 둘 다 있을 때(소스 체크아웃)만 문서를 보이고, 아니면 `/docs`는 404이고 `serve`가 시작 때 stderr에
  `WARNING: [docs] is enabled, but this install has no project docs …`를 남긴다(`Assembled.docs_problem` — #145).
  대시보드 파일(`docs/derived`)은 스크립트 · 폼 없이 sandbox CSP로 보낸다 — 저장소 기여로 들어온 스크립트가 콘솔 origin에서 돌지 않는다(SCR-095 · #198).
- `[lint] map_page`는 기본 없음이다. 지도 페이지 번호는 설치마다 다른 데이터라 코드에 넣지 않고 이 설정으로만 받는다. 있으면 `atrimem lint`
  보고 끝에 `지도` 절이 붙는다(`atrium/core/domain/lint.py` `check_map` — 참조 규칙은 `broken_ref`와 같은 `references()` · RUNBOOK §6.8 · #95).
- `[lint.speaker]`는 기본 없음이다(#104). 어떤 줄 머리를 말한 이 표시로 칠지는 설치마다 다른 기록 규칙이라 코어에는 기본값이 없고 예시 설정에만 있다.
  있으면 `atrimem lint` 보고 끝(지도 절 뒤)에 `말한 이 표시 없음` 절이 붙는다(`atrium/core/domain/lint.py` `check_speaker`): 거름에 맞는 페이지의 맨 위 목록 줄
  중 `since` 날 0시(회사 시간대) 뒤에 더해진 것 — 지금 본문의 줄에서 그 시각 전 마지막 리비전(`atrium/core/store/page_audit.py` `body_before`)의 줄을 중복까지 세어
  뺀 것 — 이 표시로 시작하지 않으면 센다. 페이지마다 한 줄(줄 수 · 첫 줄 앞 40자)이고 줄 전체는 싣지 않는다(RUNBOOK §6.8).
- `[metrics] mcp_response_sizes`는 기본 꺼짐이다(공개 코어는 켠 설치만 기록 — #98). 켜면 `atrium/app/wiring.py`가 `ResponseSizeLog`를 `McpTools`에 넘기고,
  알려진 도구의 응답마다 한 줄을 `mcp_response_sizes`에 쓴다: 시각(UTC) · 도구 · 대상(인자 `id`가 객체 id 꼴일 때만) · 부른 쪽(커밋의 `client`와 같은
  토큰 이름 / OAuth 클라이언트 이름) · 크기(클라이언트가 받는 텍스트 `response_text`의 UTF-8 바이트) · 잘림(`truncated` 또는 `links_truncated` — 후자는 `include_links=true`일 때만, #184) ·
  ok/error · 인자 요약(`args` — #183). 예상 밖 예외로 끝난 호출(거절이 아님)도 크기 없이(NULL) error로 남고, 예외는 그대로 올라간다.
  인자 요약(`atrium/app/mcp/call_args.py` `call_args` · 도구마다 `CallShape`)은 이름순 짧은 JSON이다. 이름은 그 도구의 입력 스키마
  `properties`에 있는 것만 두고 나머지는 `"…"`에 수만 센다. 값: 수 · 참/거짓 · null과 객체 id(사람 id 포함)는 그대로, 글은 그 인자의 허용 값일
  때만 그대로다 — 스키마의 `enum`(`via` · `type` · `status` · `kind`), `enum`이 없는 `sort`는 켜진 타입의 필드 이름과 `created_at` · `updated_at`,
  `rel`은 켜진 타입의 관계 이름. `since` · `until`은 날짜 · 시각 꼴, `cursor`는 숫자일 때만. 그 밖의 글(검색어 · 본문 · 제목 · `idempotency_key` ·
  절 제목 · 허용 값 밖의 값)은 `{"len": n}` 길이만. 목록은 `{"count": n}`. 객체(`fields` · `filters`)는 한 단계만 보고 켜진 타입의 필드 이름만
  두며(나머지는 `"…"`), 그 안의 값은 객체 id · 참/거짓 · null만 그대로, 수는 `"number"`, 글은 길이, 더 깊은 객체는 이름 수다. 모든 도구에 같은
  규칙이다. 쓰기는 쓰기 함수 밖의 한 문장이고
  잠금을 기다리지 않는다(그동안만 busy timeout 0 — 다른 프로세스가 쓰는 중이면 바로 포기). 실패하면(열린 트랜잭션 · 잠김 · 표 없음) 로그 한 줄
  (`atrium.metrics`)만 남기고 응답은 그대로다.
  `atrimem lint`가 최근 7일을 `큰 응답` 절로 보고한다(`atrium/core/domain/response_sizes.py` · RUNBOOK §6.8).
- `[search]`는 검색 순위의 필드 가중치다(#108 · ADR-014 Amendment 2026-11-24). 없으면 `atrium/core/contracts/search.py`의 기본값(제목 4 · 요약 2 · 본문 1)이고,
  각 키는 정수나 소수 0~100(참/거짓 · 문자열 · 범위 밖은 거절 · 모르는 키도 거절)이다. `atrium/app/wiring.py`와 `atrimem eval recall`이 같은 값을
  `Service`에 넘기므로 콘솔 검색 · MCP `search` · 측정이 같은 순위를 본다. 바꾸면 서버를 다시 시작한다(색인은 다시 만들 필요 없다 — 질의 때만 쓴다).
- `[capture] inbox`는 기본 없음이다(ADR-022 · #133). `W-숫자` 꼴이어야 하고 `page` 타입이 켜져 있어야 한다(아니면 시작하지 않는다). 페이지가
  실제로 있고 철회되지 않았는지는 수집할 때 쓰기 함수가 본다(없으면 422 `fields: [{field: parent, code: not_found}]` — 아무것도 남지 않는다). 있으면 `atrium/app/wiring.py` `build_capture`가 `CaptureDesk`를
  만들어 콘솔에 넘긴다.
- `[review] skip_page_kinds`는 기본 빈 목록(아무것도 빼지 않음)이다(#155). 값은 페이지 타입 `kind`의 값(`atrium/core/registry/types/page.toml` —
  레지스트리에서 `type_catalog`가 `TypeCatalog.page_kinds`로 넘긴다)이고, 그 밖의 값 · 중복은 시작 때 거절한다
  (`review.skip_page_kinds: unknown page kind(s) 'diary'; the page kinds are …`). 넣으면 Review(SCR-005)의 목록과 사이드바 배지가 함께,
  커밋의 모든 이벤트가 "그 종류 페이지의 갱신"인 커밋을 뺀다: 이벤트 종류가 페이지 갱신(`page.revised` · `moved` · `renamed` · `described` —
  `page_writes.UPDATE_EVENTS`)이고, 대상 페이지의 **지금** `kind`가 목록에 있으며, 그 이벤트가 `kind`를 바꾸지 않을 때다. 페이지 만들기 ·
  철회 · 복원 · 종류 바꾸기 · 다른 항목이 섞인 커밋은 남는다. 거름은 질의 안에서 한다(`changelog.RoutineUpdates` — 확인 표시 뒤의 이벤트를
  커밋별로 한 번 묶어 보고, `kind`를 바꿨는지는 `after`를 읽지 않고 저장된 `sets_kind`로 본다 — 색인 하나로 끝난다, #195). 사이드바 배지는 화면이
  이미 센 개수(Today · Review가 맥락에 넣는 `review_count`)를 다시 써서, 한 요청이 많아야 한 번 센다. 콘솔이 `activity.list`에 `skip_page_kinds`를 넘기고, MCP `list_activity`에는 그 인자가 없다(MCP의 요약 모양 — SCREENS §11 #183 — 은 `atrium/app/mcp/tools.py`의 투영이라 콘솔의 `activity.list` 응답은 그대로다).
  Activity · "Mark all as seen"은 바뀌지 않는다.
- `[console] theme`은 기본 `light`이고 `light` · `dark`만 받는다(그 밖의 값은 시작 때 `console.theme: must be one of light, dark; got …`로 거절).
  `atrium/app/wiring.py`가 `ConsoleSettings.theme`(세션 없는 화면)과 `SessionAuth`(팀원 화면)에 넘긴다. 팀원의 선택(`user_prefs` `ui.theme` —
  사이드바 토글 `POST /nav/theme`)이 이것보다 앞선다(#165 · SCREENS §2). 바꾸면 재시작한다. 되돌리면 저장된 선택은 그냥 쓰이지 않는다.
- `[mcp] instructions`는 개인 브레인과 회사 브레인을 함께 연결한 AI가 어느 쪽에 쓸지 고르는 근거다(ADR-017 ⑤).
- `[auth] google_*`는 as-built 설정 키다(Google 로그인 작업 I-15에서 정한다). `[finance]`는 확장으로 옮겼다(ADR-017 ⑦ C4 · #148):
  코어의 "옮긴 절" 목록(`MOVED_SECTIONS` — 지금 `finance`)에 있는 절은, 맡는 확장이 설치돼 있으면 그 확장의 설정 절로 읽고, 없으면
  시작 때 `finance: moved to an extension that is not installed; ignored` 경고만 남기고 무시한다 — 옛 설정 그대로 시작한다. 그 밖의
  모르는 절은 여전히 오류다.

## 9. 외부 의존 (어댑터 파일 = THIRD_PARTY_ALLOWED)

| 라이브러리 | 용도 | 들어올 파일 | 근거 |
|---|---|---|---|
| starlette | ASGI 라우팅·요청·응답 | `atrium/app/web/server.py` | ADR-007 |
| uvicorn | ASGI 서버 | `atrium/app/web/server.py`(엔트리) | ADR-007 |
| jinja2 | 서버 렌더링 템플릿(콘솔) · 샌드박스 환경(스킨) | `atrium/app/web/templates.py`(스킨 샌드박스는 계획) | ADR-007 · ADR-012 |
| python-multipart | 폼 파싱(starlette 요구) | 직접 import 없음 | ADR-007 |
| httpx2 (dev 전용) | starlette `TestClient`가 요구 — 테스트만 쓴다 | 직접 import 없음(테스트 타입 표기만) | TEST-PLAN §2 |
| mcp (+ mcp_types) | MCP Streamable HTTP · 도구 등록 · Bearer 검사 · (OAuth 단계) 인가 서버 구성 요소 | `atrium/app/mcp/server.py` | ADR-010 |
| google-auth[requests] (선택 설치 `gcal`) | 코어 밖 구글 캘린더 브리지의 OAuth 토큰 갱신 세션 — 서버는 쓰지 않는다 | `integrations/gcal_sync/google_session.py` | ADR-024 |
| google-auth-oauthlib (선택 설치 `gcal`) | 브리지 `gcal-sync auth`의 설치형 앱 OAuth 흐름 — 서버는 쓰지 않는다 | `integrations/gcal_sync/google_oauth.py` | ADR-024 |
| keyring (선택 설치 `gcal`) | 브리지 토큰의 OS 키체인 보관 — 서버는 쓰지 않는다 | `integrations/gcal_sync/secret_store.py` | ADR-024 |

as-built(I-04 · I-08 · I-09): starlette · uvicorn · jinja2 · python-multipart, 이어서 `mcp`(2.x — `>=2.3.0,<3`)가 들어왔고(I-09는 새 의존 없이 같은 SDK의 `mcp.server.auth`를 쓴다) `THIRD_PARTY_ALLOWED`가 위 파일만 허용한다(starlette는 SDK 인증 미들웨어를 끼우는 `atrium/app/mcp/server.py`에도 허용). 그 밖은 stdlib(`sqlite3` · `tomllib` · `hashlib.scrypt` · `secrets` · `urllib` · `json` · `subprocess`)이다. 백업 봉인은 파이썬 라이브러리가 아니라 외부 명령 `age`(1.1 이상)를 `atrium/core/store/seal.py`에서만 부른다(ADR-020) — recipients를 쓰는 설치만 필요하다. 의존을 늘리려면 TEST-PLAN §3의 사유
주석과 ADR이 필요하다.

## 10. 운영 표면 (요약 — 정본 RUNBOOK · ADR-005 · ADR-016)

- **상태 점검**: `GET /healthz`(무인증 — `{"status":"ok"}`만, 버전은 로그인한 화면에서 — issue #32) · Settings › System(관리자 — REQ-083).
- **콘솔 실행**: `uv run python -m atrium.cli [--data DIR] serve [--host 127.0.0.1] [--port 8000]` — 시작 때 마이그레이션(스냅샷 먼저)을 적용하고
  uvicorn 프로세스 1개 · worker 1개로 띄운다. 로그인하지 않으면 `/healthz` · 정적 파일 · `/login` · `/invite/*` 말고 모두 401이다.
- **백업**: 앱 안 스케줄러가 매일 `VACUUM INTO`로 DB 스냅샷을 만들고, 설정·비밀값과 함께 `backups/atrium-<요일>.tar.gz`로
  묶는다. 슬롯은 요일 이름이라 같은 요일 파일을 덮어쓰며 순환한다. CLI는 `atrimem backup` · `atrimem restore <archive> [--force] [--allow-plaintext]`다
  (봉인하는 설치는 평문 아카이브를 `--allow-plaintext` 없이 거절한다 — ADR-020 Amendment 2026-12-13)
  (as-built 실행: `uv run python -m atrium.cli [--data DIR] <명령>` — 데이터 폴더 기본값은 `$ATRIUM_DATA`, 없으면 `./data`).
  as-built(I-11): 스케줄러는 `atrimem serve` 안의 스레드 하나다(`atrium/app/backup_schedule.py`). 5분마다 마지막 아카이브의 만든 시각(매니페스트)과
  가장 최근의 `[backup] daily_at`(회사 시간대)을 비교해, 그 시각 뒤의 아카이브가 없으면 자기 DB 연결로 만든다 — 꺼져 있거나 잠들었던 시각은
  다음 확인 때 따라잡고, 처음 켜질 때 백업이 하나도 없으면 바로 만든다. 별도 위치 복사는 호스트의 일이다(macOS 호스트: `ops/deploy/macos/copy-backups.sh` — RUNBOOK §6).
  오프사이트 복사(#89)도 호스트의 일이다: `copy-backups.sh --remote <remote>:<path>`가 봉인본과 사이드카만 rclone으로 올리고(`--files-from`
  이름 목록 · 평문 설치는 거절) `rclone check --one-way`로 비교한 뒤 `backups/offsite-status.json`에 기록한다. 이 동안 `backups/`에
  공유 flock을 잡아(`backups_lock`과 같은 잠금 — 백업은 배타로 잡는다) 슬롯 교체와 겹치지 않는다. 성공은 최신성으로 판단한다 —
  `atrium/core/store/offsite.py`가 이 파일을 읽어(쓰지 않음) 마지막 시도가 깨끗하고 마지막 통과 확인이 `OFFSITE_FRESH_FOR`(26시간) 안일 때만
  `ok`로 보고, Settings › System(`atrium/app/web/system_pages.py`)과 `atrimem lint` 보고의 백업 줄이 그 판단을 보인다. 오류는 고정 코드이고 보이는
  설명은 `ERROR_TEXTS` 표에서만 온다(파일의 문구 · 경로는 보이지 않는다).
  동기화 폴더(#120): `copy-backups.sh --dest`가 iCloud Drive(`…/Library/Mobile Documents/…`)나 다른 동기화 클라이언트(`…/Library/CloudStorage/…`)
  안이면 그 복사가 오프사이트 사본이다 — 같은 잠금 · 봉인본만 · 바이트 비교 뒤 같은 상태 파일에 `kind`(`icloud`|`synced`, 없으면 `rclone`)와 함께
  기록한다. iCloud Drive는 `upload-state.js`(JXA — `NSURLUbiquitousItemIsUploadedKey`)로 파일마다 업로드 여부를 읽어 `waiting_upload`에 처음 기다린
  시각을 남기고, 22시간 넘게 기다린 파일이 있으면 `upload_stuck`(warn)으로 기록한다. 보통 `--dest` 폴더는 오프사이트 사본이 아니다(상태를 쓰지 않음).
  복원 리허설은 `atrimem restore-check [<archive>]`(임시 폴더에 복원 → 살아 있는 폴더와 비교 — RUNBOOK §5).
  봉인(ADR-020): `[backup] recipients`가 있으면 아카이브를 `age`로 봉인해 `atrium-<요일>.tar.gz.age` + 사이드카 `atrium-<요일>.json`을 쓰고,
  슬롯 시각은 사이드카에서 읽는다. `age`가 없거나 실패하면 그 백업은 실패하고(평문 파일 없음 · 임시 폴더 정리) 다음 확인 때 다시 한다.
  `serve`는 시작 때 probe(`age --version` 1.1 이상 + 작은 바이트 봉인)로 시험해, 안 되면 시작은 하고 stderr에 `WARNING: backups cannot be sealed: …`를
  남긴다(이유는 `Assembled.backup_seal_problem` — Settings › System 표시는 [미결] ADR-020). `age` 실행마다 시간 제한이 있다(`seal.py` 상수).
  슬롯 파일 쓰기 · 지우기는 `backups/` 폴더에 거는 flock 안에서 한다. 봉인본의 복원 · 리허설은 `--identity-stdin`(비밀키를 표준입력 → `age -d -i -`
  파이프 — 디스크 · 환경 변수 · 로그에 두지 않음)이고 시스템 임시 폴더(데이터 폴더 밖)에 풀어 비교한다. 키 없는 점검은 `restore-check --sealed`(사이드카 · 헤더 · 해시 · 최신성)다.
- **복원**: 임시 폴더는 데이터 폴더 밖 시스템 임시 폴더(0700)다. 봉인본이면(헤더 `age-encryption.org/v1`) 맞는 사이드카의 암호문 해시를 대조하고 그 안에 복호화한 뒤(파일 0600 · 평문 해시 대조) 아래와 같이 한다. 아카이브의 항목이 배치(`manifest.json` · `atrium.sqlite` · `config/` · `secrets/` · `skins/`) 밖이거나 일반 파일·폴더가
  아니면 거절한다. 스냅샷의 무결성 검사와 스키마 버전(코드보다 새 버전이면 거절 — REQ-013 · 설치된 확장보다 새 이름공간도 거절, 설치되지
  않은 확장의 이름공간은 경고만 하고 그대로 복원 — #147)을 확인한 뒤, SQLite 백업 API로 대상
  DB에 복사한다(WAL 상태의 DB도 일관되게 바뀐다). 대상 DB가 있으면 `--force` 없이 거절하고, `--force`면 `pre-restore` 스냅샷을 먼저
  남긴다. 복원 뒤 비밀값 권한을 0700/0600으로 다시 맞춘다. 낮은 스키마 버전의 아카이브는 다음 시작 때 마이그레이션된다.
  매니페스트 · 사이드카의 `extensions`(형식 번호는 그대로)가 없는 옛 백업은 "확장 없음"으로 읽고, `atrimem restore`는 있는 항목을
  `archive extension: <name> <version> (schema <n>)`으로 알린다.
- **시작 검사**: `atrium` CLI의 모든 명령과 `open_db`는 SQLite ≥ 3.34 · FTS5 `trigram` 사용 가능 여부를 먼저 확인하고, 안 되면 이유를
  출력하고 아무것도 만들지 않은 채 끝난다(`atrium/core/store/compat.py`).
- **마이그레이션**: 시작 때 적용 안 된 마이그레이션(코어 · 확장)이 있으면 `pre-migration` 스냅샷을 한 번 만든 뒤 적용한다. DB가 코드보다
  새 버전이면(코어, 또는 설치된 확장의 이름공간) 시작을 거부한다(REQ-013 · #147 — §4.4 확장 마이그레이션).
- **실행 형태**: macOS 호스트 첫 단계는 소스 실행(`uv run` + launchd), 이후 컨테이너 이미지(ADR-005 · ADR-016). 코어는 wheel 하나로도 빌드된다(`uv build` —
  hatchling, `atrium/` 패키지만 · 콘솔 스크립트 `atrium` = `atrium.cli.main:main` · ADR-017 ⑦ C1 · #145). 체크아웃에서는 `uv sync`가 프로젝트를 editable로
  깔아 `uv run python -m atrium.cli …`(plist)과 `uv run atrium …`이 같은 CLI다. wheel 빌드 · 스모크는 RUNBOOK §6.18. as-built(I-11): `ops/deploy/macos/` —
  launchd plist 템플릿(서버 · 백업 복사 · 주간 `lint` 보고 — 매주 월요일 05:00, `--lint-page`로 켬 · 주간 영역 색인 — 매주 월요일 04:50, `--index-by`로 켬, #94 · 구글 캘린더 브리지 `gcal-sync run` — `--gcal-sync`로 켬, 일부러 멈추면 다시 띄우지 않음, ADR-024) · `install.sh` · `uninstall.sh` · `restart.sh` · `copy-backups.sh`(`install`·`uninstall`은 `bootout` 뒤 에이전트가 사라질 때까지 기다리고, `install`은 안 올라온 에이전트를 이름으로 알리고 exit 1 — #59). 데이터 폴더 · 포트 · 로그 위치는 인자로 받고, 체크아웃 안의 데이터 폴더는 거절한다(RUNBOOK §6).
- **컨테이너 이미지**(#177 · ADR-005 ①): `ops/deploy/Dockerfile` — 1단계가 wheel을 빌드하고(`uv build`) `uv.lock`의 런타임 의존을 해시째
  가상 환경 `/opt/atrium`(pip 없음 · 바이트코드 미리 컴파일)에 깐다. 2단계는 `python:3.11-slim` + `age` + 그 가상 환경이고, 비루트 사용자 `atrium`(uid · gid 10001)이
  `ATRIUM_DATA=/data`(볼륨 하나)에서 `atrimem serve --host 0.0.0.0 --port 8080`을 돌린다(`ENTRYPOINT ["atrium"]` — `docker run <이미지> init`도 된다).
  `HEALTHCHECK`는 이미지의 파이썬으로 `/healthz`를 부른다. 문서 · 테스트 · `ops/`는 넣지 않고(`.dockerignore` — 빌드 입력은 `atrium/` ·
  `pyproject.toml` · `uv.lock`), 쓰는 곳은 `/data`뿐이라 읽기 전용 루트로도 돈다. 빌드 커밋은 빌드 인자 `ATRIUM_COMMIT`을 패키지 옆
  `atrium/BUILD_COMMIT`에 쓰고, 콘솔 빌드 줄이 체크아웃이 아닐 때만 읽는다(`atrium/app/checkout.py` `running_commit` — SCREENS 빌드 줄).
  빌드는 `ops/deploy/build-image.sh`(태그 `atrium:<버전>-<짧은 커밋>` · amd64 · arm64 · `docker save` 묶음 — 레지스트리에 올리지 않는다 · 빌드 맥락은 추적 파일의 `git archive` · RUNBOOK §6.20),
  CI는 이미지 입력이 바뀐 PR에서만 amd64를 빌드해 init → serve → `/healthz`를 보고, `atrium/`에 심은 추적 안 하는 · 무시된 파일 없이 이미지의 패키지 파일이 `git ls-files atrium`과 같은지 본다(`.github/workflows/image.yml`).
  앞단 프록시: `serve`는 uvicorn을 `proxy_headers=True`로 띄우고 `[server] trusted_proxies`를 `forwarded_allow_ips`로 넘긴다(비면 uvicorn 기본
  127.0.0.1 · ::1 — `$FORWARDED_ALLOW_IPS`가 있으면 그것). 브리지 네트워크 뒤에서는 모든 방문자가 게이트웨이 주소(예: `172.17.0.1`)로 보여
  로그인 제한(ADR-006 ①)이 한 주소로 묶이므로, 앞단 프록시가 들어오는 주소(호스트 프록시면 브리지 게이트웨이, 사이드카면 그 컨테이너의 망)만
  넣는다. 넓게 넣으면 그 안의 누구나 `X-Forwarded-For`로 자기 주소를 정해 제한을 피하므로, 로더가 망은 사설 · 로컬 범위 안의 것만 받는다(§8).
  프록시 헤더(`X-Forwarded-For` · `Forwarded` · `X-Real-IP`)가 왔는데 요청 주소가 `X-Forwarded-For`에서 오지 않았으면 콘솔이 서버 로그에
  그 주소와 `[server] trusted_proxies`를 경고한다(주소당 한 번 · 최대 16개, `atrium/app/web/proxies.py` — #199). 동작은 바꾸지 않는다.
- **업데이트(이미지 단계)**: 호스트의 `atrium-ctl update <tag>`(`ops/deploy/atrium-ctl` · `compose.yaml` — RUNBOOK §6.21) → `.env`의 태그 교체
  (직전 태그 기록) → 시작 → `/healthz` 60초 확인 → 시작이나 확인이 실패하면 새 릴리스를 멈추고 직전 태그로 자동 복귀(exit 1). 실패한 릴리스가 스키마를 올렸으면 자동 복귀하지
  않고 멈춘 뒤 `atrium-ctl rollback`을 안내한다 — `rollback`이 운영자 확인을 받고 pre-migration 스냅샷을 DB로 되돌린다(바뀐 DB는
  `backups/pre-rollback-<버전>-<UTC 시각>.sqlite`로 남긴다). 스냅샷이 없으면 아무것도 바꾸지 않고 설명만 한다.
- **로그**: stdout(launchd 로그 파일 또는 컨테이너 로그). 앱이 직접 로그 파일을 쓰지 않는다.

## 11. 오픈 결정

- 한국어 검색의 색인 크기와 짧은 검색어 응답 시간 — ADR-014 ⑤, 출시 준비 이슈에서 측정.
- VM 크기(2GB 기본, 1GB 가능 여부는 출시 준비 이슈의 측정 뒤) — ADR-016의 미결.
- 로컬 설치의 포장 형태 · 공통 계정(한 사람 · 여러 워크스페이스) — ADR-017의 미결.
- 스킨 묶음 형식(매니페스트 필드)과 배포·라이선스 · 서비스 토큰 범위 표기 — ADR-012의 미결.
- 사용자 정의 필드 · `owed_to`의 충분성 — ADR-013의 미결. 레지스트리 파일 형식은 I-02에서 as-built로 정했다(§4.3).
- MCP SDK(`mcp` 2.3.0)의 인가 서버 구성 요소 제공 범위 — I-09에서 실측했다(§7 as-built). 메타데이터 · 보호 자원 메타데이터 · 동적 등록 ·
  인가 코드 + PKCE S256 · 갱신 · 폐기를 SDK가 제공하고, Atrium은 공급자 훅에 저장소 · 동의 화면 · 리디렉션 정책만 붙였다 — 직접 구현한 OAuth
  규격 표면은 없다. SDK의 한계로 확인한 것:
  - 인가 서버 메타데이터의 `token_endpoint_auth_methods_supported`가 `client_secret_post` · `client_secret_basic`으로 고정이라, 공개 클라이언트(`none`)만
    받는 Atrium의 실제 정책이 메타데이터에 드러나지 않는다(등록 응답에는 `none`으로 나온다).
  - `/revoke`가 공개 클라이언트에게도 `client_secret` 필드(빈 값 가능)를 요구한다(RFC 7009는 요구하지 않는다). 빠뜨리면 400이다 — 연결은 CLI로도 끊을 수 있다.
  - `/token`이 `client_id`를 폼 본문에서만 읽는다(Basic 인증 헤더만 보내는 클라이언트는 거절된다).
  - 인가 응답의 `iss`(RFC 9207)는 Atrium이 동의 화면에서 붙이지만 메타데이터에 `authorization_response_iss_parameter_supported`를 알리지는 못한다.
- `[미결]` Claude 앱 · Cowork · ChatGPT 웹 커넥터의 실제 연결은 공개 HTTPS 주소가 있어야 하므로 첫 운영 개시(I-11)에서 실측하고 이 절을 갱신한다.
  확인할 것: 위 SDK 한계가 각 커넥터의 연결을 막는지 · ChatGPT 커넥터의 리디렉션 주소(허용 목록에 있다 — #63, `atrium/core/auth/redirects.py`) · 커넥터가 요청하는 범위(동의 화면 기본값은 Read only로 보인다 — 쓰게 하려면 Read and write를 고른다).
  Claude 커넥터는 Anthropic 서버(`160.79.104.0/21`)에서 접속하므로 서버는 공개 IPv4로 닿아야 한다.