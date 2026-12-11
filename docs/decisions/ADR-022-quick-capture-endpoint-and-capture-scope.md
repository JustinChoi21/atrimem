> 요약: 휴대폰 단축어 · 웹 화면이 AI를 거치지 않고 메모 · 링크를 받은 그대로 설정 `[capture] inbox` 페이지의 하위 페이지로 저장하는 `POST /capture`를 공개 코어에 둔다. 기기는 새 개인 토큰 범위 `capture`(메모 보내기만 — 읽기 · MCP 없음)로, 브라우저는 로그인 세션 + CSRF로 들어오고, 저장은 쓰기 함수 `page.create`를 거친다(경계 검사 · 변경 기록 · 중복 방지 키 `capture:<사람>:<키>` · 분당 30건). MCP `list`는 `sort` · `descending`을 넘긴다.

## ADR-022: 빠른 메모 수집 — `POST /capture` · 토큰 범위 `capture` · MCP `list` 정렬

> **유형**: 결정-로그 · **정본여부**: 정본 · **갱신**: 2026-11-25

Status: Accepted · Date: 2026-11-25

### Context

사람이 휴대폰에서 떠오른 생각이나 링크를 몇 초 안에 Atrium에 넣을 길이 없다. 지금 쓰는 경로는 콘솔과 MCP뿐이고, 둘 다 휴대폰에서는
느리거나 AI를 거친다. 서버는 LLM을 부르지 않는다(ADR-004 · REQ-002) — 받은 글을 고치거나 분류하는 일은 서버가 하지 않는다. 토큰은
범위가 `read` · `write` 둘뿐이라(ADR-006 ④), 휴대폰 단축어에 넣은 토큰이 새면 남이 Atrium 전체를 읽을 수 있다. 정리는 나중에
사용자의 AI가 MCP로 한다 — 그때 "수집함의 하위 페이지, 어느 시각 이후, 최신순"을 한 번에 읽어야 하는데 MCP `list`가 정렬을 넘기지
않았다.

### 대안

| 축 | 안 | 판단 |
|---|---|---|
| 어디에 두나 | ⓐ 확장(ADR-017 ⑥) | 확장 지점(C1~C4)이 아직 없고, 사람이 직접 넣는 입구는 개인 브레인의 기본기다. 기각 |
| | ⓑ **공개 코어** | 채택 — 팀 · 회사용 묶음과 겹치지 않는다 |
| 기기 인증 | ⓐ `write` 토큰 | 새면 읽기 · 고치기가 다 열린다. 기각 |
| | ⓑ 새 신원 체계(기기 키 등) | 발급 · 폐기 · 목록을 새로 만들어야 한다. 기각 |
| | ⓒ **개인 토큰의 새 범위 `capture`** | 채택 — 발급 · 폐기 · 이름(기기) · 마지막 사용이 이미 있다 |
| 어떤 문으로 | ⓐ `capture` 토큰도 `/mcp`에 | 도구 목록을 걸러야 하고 읽기 도구가 새기 쉽다. 기각 |
| | ⓑ **문마다 자기 토큰** | 채택 — `/capture`는 `capture` 토큰만, `/mcp`는 `read` · `write`만 |
| 저장 경로 | ⓐ 수집 전용 표 | 검색 · 변경 기록 · Undo · 백업을 따로 붙여야 한다. 기각 |
| | ⓑ **쓰기 함수의 `page.create`** | 채택 — 경계 검사 · 변경 기록 · 색인 · 중복 방지가 그대로 따라온다(REQ-005) |

### Decision

① **수집 주소.** `POST /capture`가 `text`(필수) · `url`(선택, http · https, 2000자까지) · `source`(선택, 영숫자 · `_` · `.` · `-`
   40자까지 — 예: `shortcut` · `web` · `share`)를 JSON 또는 폼으로 받는다. 설정 `[capture] inbox = "W-<n>"`이 없으면 꺼져 있고 404다
   (설정은 페이지 타입이 켜져 있어야 받는다). 라우트 대장의 접근 수준은 `capture`다(REQ-010 — 세션 또는 Bearer 토큰 없이는 401).
② **저장.** 수집함의 하위 페이지, 종류 `note`. 제목 = 접두어 + 받은 글의 비지 않은 첫 줄 앞 60자, 요약 = 같은 줄 앞 200자(분류 안 됨
   방지), 본문 = 받은 글 그대로 → 빈 줄 → 링크 → 빈 줄 → 한 줄 `<수집 표지>: <source> · <회사 시간대의 시각과 오프셋>`. 접두어와 수집
   표지는 보낸 팀원의 언어(없으면 회사 기본 언어)의 카탈로그 말이다(en `[Note] ` · `Captured:`, ko `[메모] ` · `수집:`). `source`가
   없으면 토큰은 `api`, 웹은 `web`이다. 규칙은 `core/domain/capture.py`(순수 함수)이고, 서버는 글을 고치지도 AI에 묻지도 않는다.
   쓰기는 `page.create` 하나(경로 `web`, 토큰이면 `client` = 토큰 이름)라 경계 검사(REQ-008) · 변경 기록 · 검색 색인 · 본문 언급
   관계가 다른 경로와 같다.
③ **인증 두 가지.** 기기는 `Authorization: Bearer <capture 토큰>`. 브라우저는 로그인 세션 + CSRF 토큰(머리글 `X-CSRF-Token` 또는 폼
   필드). Bearer 머리글이 있으면 그것만으로 판단한다 — 없는 · 폐기된 · 만료된 토큰은 401(`WWW-Authenticate: Bearer`), `read` ·
   `write` 토큰은 403 `insufficient_scope`다.
④ **범위 `capture`.** `TokenScope.CAPTURE` — 개인 토큰만 가진다(OAuth 연결은 `read` · `write`뿐, 동의 화면도 거절). `/mcp`의
   `TokenCheck`는 이 토큰을 없는 토큰과 같은 401로 막고, 콘솔 화면은 원래 세션만 받으므로 401이다. 쓰기 함수도 `capture` 범위에는
   `page.create`만 허용한다(`CAPTURE_ACTIONS` — 그 밖은 `out_of_scope`). 발급 · 목록 · 폐기는 다른 범위와 같은
   `atrium token create … --scope capture` · `token list` · `token revoke`이고, 마이그레이션 0015가 `personal_tokens`의 CHECK를 넓힌다
   (행 · id · 스위치 · id 카운터 그대로).
⑤ **다시 보내기.** 머리글 `Idempotency-Key`(없으면 필드 `key`, 200자까지)를 명령 id `capture:<사람>:<키>`로 쓴다. 같은 키로 다시
   보내면 처음 만든 페이지를 그대로 답하고(200) 아무것도 만들지 않는다. 키가 없으면 매번 새 명령이다.
⑥ **남용 막기.** 토큰(`pat-<n>`)마다 또는 세션마다 1분에 30건, 31번째는 429(`Retry-After: 60`). 메모리에서 센다(프로세스 하나 —
   ADR-007 ①, 재시작하면 비워진다). 본문 상한 1 MiB(콘솔 공통)와 페이지 본문 상한(50,000자 — 넘으면 422 `invalid`)은 그대로다.
⑦ **거절 답.** 비밀값 · 민감 식별자가 걸리면 422 `{"error": "secret_found", "kinds": [...]}` — 받은 글은 답에 싣지 않고 아무것도
   남지 않는다. 필드 모양이 틀리면 400 `{"error": "invalid", "field": ...}`.
⑧ **민감 수집함(ADR-021 판단 2 = C).** 토큰은 연결(`pat-<n>`)이라 그 스위치 값과 함께 쓰기 함수에 간다. 수집함이 민감이어도 꺼진
   연결의 "민감 부모 아래 새 페이지"이므로 저장된다. 답은 언제나 `{"id", "url"}`뿐이라(새로 만들면 201, 같은 키면 200) 민감 수집함에서도
   더 알려 주는 것이 없다.
⑨ **MCP `list`의 `sort` · `descending`.** `list`가 `sort`(목록 열 · `created_at` · `updated_at` — `describe_schema`의 `list_sort`)와
   `descending`을 서비스에 넘긴다. `sort` 없는 `descending`은 `sort required`로 거절한다(조용히 무시하지 않는다). 그래서
   `filters: {parent: "W-<n>", created_at: {gt: "<시각>"}}` + `sort: "created_at"` + `descending: true` 한 번으로 정리할 메모를 최신순으로
   읽는다. `created_at`은 초 단위라, 목록의 마지막 정렬 기준을 id의 숫자(첫 정렬 기준과 같은 방향)로 바꿔 같은 초에 만든 메모도
   나중 것이 먼저 온다(그전에는 id 글자 순 — `W-10`이 `W-9`보다 앞섰다). 콘솔 목록의 같은 값끼리 순서도 이 규칙을 따른다.

### Rationale

- 범위를 개인 토큰에 더하면 발급 · 폐기 · 기기 이름 · 마지막 사용 · 비활성 팀원 즉시 무효 · 민감 스위치가 새 코드 없이 따라온다.
  새어도 쓸 수 있는 것은 수집함에 메모를 더하는 일뿐이다.
- 문마다 자기 토큰만 받으면 "이 토큰으로 무엇을 할 수 있나"가 토큰의 범위 하나로 정해진다. MCP 도구 목록을 범위별로 거를 필요가 없다.
- 쓰기 함수를 그대로 쓰면 비밀값 거절 · 변경 기록 · 검색 · Undo · 백업이 다른 페이지와 같다(REQ-005 · REQ-006 · REQ-008).
- 접두어 · 수집 표지를 카탈로그 말로 두면 코드에 특정 언어 글자가 박히지 않고, 설치마다 설정을 더하지 않아도 된다.

### 비목표

- 첨부(이미지 · 파일 · 음성), 한 칸짜리 웹 화면(`GET /capture`, #134), 휴대폰 앱은 이 결정 밖이다. 첨부는 같은 주소가 multipart를
  받게 넓히는 것으로 따로 정한다.
- 서버의 받아쓰기 · 요약 · 분류(ADR-004 — 서버에 AI 없음).

### 한계 (받아들인 것)

- 분당 제한은 프로세스 메모리라 재시작하면 처음부터 센다.
- 분당 제한은 토큰마다 · 세션마다 센다 — 사람 단위가 아니라, 토큰이나 세션을 여럿 가진 팀원은 그만큼 더 보낼 수 있다.
- 제목 · 요약은 코드 포인트로 자른다(60 · 200) — 결합 문자나 이모지 묶음이 경계에서 갈릴 수 있다(자소 묶음 의존성은 들이지 않는다).

### Amendment 2026-11-25 — 한 칸 웹 화면 `GET /capture` (#134)

비목표에 두었던 웹 화면을 같은 주소의 GET으로 더한다. 라우트 대장의 `/capture`는 메서드가 GET · POST가 되고 접근 수준은 그대로
`capture`다(엔드포인트가 스스로 판단한다).

① **누르면 바로 적기.** 셸 밖 단독 화면, 맨 앞이 입력 칸(`autofocus`)과 위쪽 저장 버튼이다. 칸이 쓸 수 있게 될 때까지 서버에 다른
   요청을 하지 않는다 — HTML · 공용 CSS 두 개 · `defer` 스크립트뿐이고 데이터를 읽지 않는다.
② **로그인.** 로그인 전 GET은 303 `/login?next=%2Fcapture`(로그인 뒤 돌아온다). 수집이 꺼져 있으면 로그인 전에는 다른 없는 경로와 같은
   401, 로그인 뒤에는 404다. 저장은 ③의 세션 + CSRF 경로(`X-CSRF-Token`)이고 `source = web`이다.
③ **다시 보내기.** 메모마다 새 `Idempotency-Key`를 만들되 그 키를 보낸 글과 함께 기기에 두어, 같은 글을 다시 보내면(답을 못 받은 뒤 ·
   다시 연 뒤에도) 같은 키를 쓴다 — 두 번 저장되지 않는다. 글을 고치면 새 키다.
④ **초안은 기기에만.** 적는 중인 글은 `localStorage`에만 두고(서버에 초안을 두지 않는다) 성공한 저장 뒤에만 지운다. 거절 · 연결 실패는 글을
   그대로 두고 이유를 한 줄로 보인다.
⑤ **홈 화면 아이콘.** 정적 매니페스트(`start_url` `/capture` · `scope` `/` · `standalone`)와 PNG 아이콘. 매니페스트에는 색을 적지 않는다
   (ADR-007 ④). 오프라인 실행(서비스 워커)은 하지 않는다 — 화면 HTML은 서버가 그린다.

Affects: core/contracts/records.py · core/store/migrations/0015_capture_scope.sql · core/auth/oauth.py · core/service/context.py · core/domain/capture.py · core/config/(schema · loader) · core/registry/mcp.py · core/store/entities.py · app/web/(capture · server · routes · templates/capture.html · static/capture.* · locales) · app/mcp/(server · tools) · app/wiring.py · ops/(tokens · atrium) · docs/official/(REQUIREMENTS · ARCHITECTURE · SCREENS · RUNBOOK)
