> 요약: 페이지 · 작업에 `sensitive` 표시를 두고(페이지는 조상의 표시를 물려받는다), AI 연결(개인 토큰 `pat-<n>` · OAuth 연결 `oauth-<n>`)마다 "민감 읽기" 스위치(끔 · 1시간 켬 · 켬, 기본 끔)를 둔다. 표시 · 해제 · 민감 여부를 바꾸는 이동과 스위치는 사람(관리자)만 바꾸고, 스위치가 꺼진 연결에는 민감 항목이 없는 것과 같다. 저장 암호화나 사람별 권한이 아니다.

## ADR-021: 민감 표시와 연결별 민감 읽기 스위치

> **유형**: 결정-로그 · **정본여부**: 정본 · **갱신**: 2026-11-25

Status: Accepted · Date: 2026-11-25

### Context

모든 AI 클라이언트는 연결한 팀원(대개 설치 주인 한 사람)으로 들어온다(REQ-007). 역할 · 사람으로는 AI 하나와 다른 AI를 가를 수 없다.
그런데 개인 브레인에는 가족의 건강 · 재정 기록처럼 **주인이 고른 AI만** 읽어야 하는 페이지가 생긴다. 지금은 그것이 글로 쓴 약속일
뿐이고, MCP로 붙은 어떤 AI든 `get` · `search` · `list_activity`로 읽을 수 있다. 가를 수 있는 단위는 연결(개인 토큰 하나 · OAuth 연결
하나)뿐이므로, 서버가 연결마다 민감 항목을 걸러야 한다. 이 ADR은 S7 계획의 이슈 다섯 개(#121~#125)가 함께 따르는 결정이다.

### 대안

| 축 | 안 | 판단 |
|---|---|---|
| 무엇을 표시하나 | ⓐ 종류(`kind`) | 종류는 "무엇에 쓰나"라 민감과 축이 다르다. 기각 |
| | ⓑ 설정 파일의 id 목록 | DB 밖이라 백업 · 복원과 어긋나고 새 하위 페이지를 놓친다. 기각 |
| | ⓒ **페이지 · 작업의 필드 + 페이지는 조상에서 물려받음** | 채택 — 영역 루트 하나만 표시하면 새 하위 페이지까지 덮이고, 이동해도 규칙이 따라간다 |
| 누구를 가르나 | ⓐ 사람 · 역할 | 모든 AI가 같은 사람으로 들어온다. 가를 수 없다. 기각 |
| | ⓑ **연결(PAT · OAuth grant)** | 채택 — 토큰 · 연결은 이미 하나씩 발급 · 폐기된다 |
| 스위치를 누가 바꾸나 | ⓐ CLI 명령 | 서버 호스트에서 셸을 쓰는 로컬 AI가 스스로 켤 수 있다. 기각 |
| | ⓑ **콘솔의 관리자만** | 채택 — 사람이 화면에서 누른다(#124). MCP 도구 · CLI 명령이 없다 |
| 꺼진 연결이 보는 것 | ⓐ "숨김" 표지 · 별도 오류 | 무엇이 있는지 알려 준다. 기각 |
| | ⓑ **없는 것과 같음(`not_found` · 목록 · 개수에서 빠짐)** | 채택(#122 · #123) |

### Decision

① **표시.** `pages.sensitive` · `tasks.sensitive`(0/1, 기본 0 — 마이그레이션 0014). 페이지는 자기 표시나 **조상 중 하나라도**(철회된
   조상 포함) 표시되어 있으면 민감이다. 작업은 자기 표시만 센다. 사람(P)은 표시하지 않는다. 요청 하나가 쓸 민감 id 집합은 재귀 질의
   하나가 준다(`core/store/sensitive.py`). 한 페이지를 어느 나무(저장된 나무 · 이동이나 Undo 뒤의 나무) 위에서 판정하는 규칙은
   `core/domain/page.py` `is_sensitive`다. 필드는 레지스트리의 `managed` bool(기본 `false`)이라 `describe_schema`와 `get`에 보인다.
② **누가 표시하나.** 이름 붙은 동작 `page.set_sensitive` · `task.set_sensitive`(`human` · `admin` · MCP 도구 없음)만 표시를 쓴다
   (`{"sensitive": true | false}` · 철회된 객체도 표시할 수 있다). `create` · `update` · `revise_page`는 이 필드를 거절한다. 이벤트는
   `<type>.sensitivity_changed`, Activity 문장은 `activity.<type>.marked_sensitive` · `unmarked_sensitive`. human 등급이라 Undo가 없다.
③ **이동.** 페이지의 민감 여부가 **바뀌는** 이동(표시된 하위 나무 안으로 · 밖으로)은 `human` · `admin`이다 — MCP는 `human_only`.
   민감 여부가 그대로인 이동과 민감 부모 아래의 새 페이지는 지금처럼 `write`다. 판정은 옮기는 페이지 하나로 충분하다(아래 페이지는
   그 페이지를 따라간다). 이동을 되돌리는 Undo가 지금 민감 여부를 바꾸게 되면 `not_undoable`이다.
④ **영구 삭제.** 표시된 페이지 아래에 살아 있는(철회되지 않은) 페이지가 있으면 영구 삭제를 `marked_parent`로 거절한다 — 아래 페이지가
   물려받던 표시를 잃지 않게.
⑤ **연결과 스위치.** 연결 = 개인 토큰 하나(`pat-<n>`) 또는 OAuth 연결 하나(`oauth-<n>`). `personal_tokens` · `oauth_grants`에
   `sensitive_read`(0/1) · `sensitive_read_until`(시각 또는 NULL)을 더한다. 값은 셋: 끔(0 · NULL) · 1시간 켬(1 · 끝나는 시각) · 켬(1 · NULL).
   새 연결과 0014 이전 연결 모두 끔이다. OAuth 클라이언트가 다시 연결하면 새 grant라 다시 끔이다. 끝나는 시각은 요청마다 토큰을
   확인할 때 판정한다(`core/auth/sensitive_read.py`) — 지난 1시간은 다음 요청부터 끔이고, 따로 지우는 일이 없다.
⑥ **누가 스위치를 바꾸나.** 관리자가 콘솔 Settings › Connections에서만(#124). 바꾼 일은 Activity에 남긴다 — 이름 붙은 동작
   `connection.set_sensitive_read`(`human` · `admin` · MCP 도구 없음)의 커밋이고, 열은 여전히 두 저장소만 쓴다(#124). CLI 명령과 MCP
   도구는 없다 — `tests/test_sensitive_switch_policy.py`가 `ops/`에 스위치에 닿는 코드가 없고 스위치 열을 쓰는 곳이 두 저장소뿐임을
   강제한다.
⑦ **연결이 서비스까지 간다.** 토큰 확인이 연결 키와 그 요청의 스위치 값을 토큰 클레임에 싣고, MCP `Caller.connection`(`AiConnection`)이
   `Service.read` · `Service.search` · `Command.connection`으로 모든 읽기 · 검색 · 쓰기에 넘긴다. 연결 클레임이 없는 토큰은 호출자가 되지
   못한다. 콘솔 세션과 CLI는 사람의 경로라 연결이 없고 늘 읽는다(`WriteContext.reads_sensitive`).
⑧ **꺼진 연결이 보는 것(#122 · #123).** 민감 항목은 없는 것과 구별되지 않는다 — `get`은 `not_found`, `list` · `search` · 링크 ·
   Activity에서 빠지고 개수도 준다. Activity는 이벤트 대상이거나 요약 · 이벤트 값(전후 값)이 이름으로 가리키는(`W-7` · `W-7.r3` ·
   `T-4.2`) 민감 항목이 하나라도 있는 커밋을 **통째로** 빼고(`total`도), 커밋 하나 읽기는 없는 seq와 같은 `not_found`다. 판단은
   읽는 때의 표시 기준이라 표시를 풀면 옛 커밋도 보인다. 사용자 결정(2026-11-25 판단 2 = C): 꺼진 연결도 민감 부모 아래 새 페이지
   만들기와 민감 페이지 덧붙이기(`append_page`)는 할 수 있다. 답은 id · 커밋 · 새 ver · 주소뿐이고(`replayed` · `undo` 안내도 없음)
   만든 뒤에도 읽지 못한다. 덧붙이기의 `base_ver`는 보지 않는다(읽지 못하니 알 수 없고, 충돌 답이 ver를 알려 준다). 그 밖의 쓰기 —
   `update` · `edit_page` · `revise_page` · 철회 · 복원 · 영구 삭제 · `link` · `unlink` · 외부 참조 · 작업 상태 · 담당 · 메모, 민감
   페이지를 새 부모로 고르는 이동 — 는 없는 id와 **바이트까지 같은** 답이다. 두 예외는 페이지에만 해당한다(숨긴 작업 id는 어디서든
   없는 id). 모든 AI가 같은 사람으로 들어와 `idempotency_key`를 함께 쓰므로, 민감 항목에 닿은 커밋의 키를 꺼진 연결이 다시 보내면
   위 두 쓰기를 **같은 곳에**(같은 페이지에 덧붙이기 · 같은 부모 아래 만들기) 하는 경우만 최소 답으로 되풀이하고 나머지는
   `not_found`다.
⑨ **공개 코어.** 표시 · 스위치 · 거르기는 신뢰 · 안전 불변식(REQ-018)이라 모두 코어에 둔다(ADR-017). 여러 단계 등급 · 사람별 권한 ·
   민감 읽기 기록 보고서 · 자동 표시는 이 결정 밖이다.

### Rationale

- 표시를 필드에 두면 백업 · 복원 · Undo · 변경 기록이 지금 구조 그대로 따라온다. 상속은 "영역 하나 = 민감"이라는 쓰는 방식과 맞고,
  새 하위 페이지를 놓치지 않는다.
- 연결은 이미 발급 · 폐기되는 단위라 새 신원 체계가 필요 없다. 스위치를 콘솔에만 두면 셸이 있는 로컬 AI도 스스로 켤 수 없다.
- 이동 · 표시 규칙을 사람에게만 두어, AI가 페이지를 옮겨 다른 AI에게서 숨기거나 드러내는 길을 막는다.

### 비목표 (PRD §3)

- 저장 암호화가 아니다 — DB와 백업은 그대로다(백업 봉인은 ADR-020).
- 사람별 · 그룹별 권한(ACL)이 아니다 — 콘솔에 로그인한 구성원은 모두 본다.
- DB 파일이나 백업을 직접 열 수 있는 로컬 프로세스(서버 호스트에서 셸을 쓰는 AI 포함)는 막지 못한다.

### 한계 (받아들인 것)

- **있다는 것은 짐작할 수 있다.** id 번호가 비는 것(영구 삭제가 아직 없고, 철회된 항목은 보인다)과 커밋 seq가 비는 것, 그리고
  판단 2 = C에 따라 민감 부모 아래 만들기 · 덧붙이기가 성공하는 것으로, 꺼진 연결도 민감 항목이 **있다는 것**은 알 수 있다
  (내용은 못 본다). 아무것도 쓰지 않는 확인도 된다 — 숨긴 페이지에 빈 덧붙이기는 `content required`(없는 id는 `not_found`),
  철회된 숨긴 부모 아래 만들기는 `parent_retracted`다. 덧붙이기에서 본문 전체에 걸리는 거절(길이 한도 · 경계 검사)과 이동의
  깊이 검사도 민감 쪽 크기를 조금 비친다.
- **보이는 페이지의 변화.** 읽기가 켜진 쪽이 보이는 페이지에서 민감 항목으로 관계를 걸거나 본문에 민감 id를 적으면, 꺼진 연결은
  관계 · 그 커밋을 보지 못하지만 본문 글자와 본문 변경의 `ver` 증가는 본다(관계 걸기만으로는 `ver`가 오르지 않는다). 본문 글자는
  서버가 고치지 않는다(#125 `sensitive_ref` lint).
- **검색 통계.** bm25 순위의 문서 빈도 통계에는 숨긴 문서도 들어 있다 — 순위가 조금 달라질 뿐 적중 · 개수에는 나오지 않는다.

### 미결

- #121은 바탕만 깐다(마이그레이션 · 표시 · 스위치 · 연결 전달) — 동작 변화가 없다. 거르기는 #122(읽기) · #123(Activity · 쓰기),
  콘솔 화면은 #124, 색인 · lint · 회상 평가는 #125다. #122 · #123 · #124는 함께 반영한다.

Affects: core/store/migrations/0014_sensitive.sql · core/store/(sensitive · changelog) · core/domain/page.py · core/domain/actions.py · core/service/(sensitive_writes · connection_writes · page_writes · entity_writes · relation_writes · reads · undo · context · service) · core/auth/(sensitive_read · personal · oauth) · core/contracts/records.py · app/mcp/(server · tools) · app/connections.py · app/web/(connection_pages · entity_pages · page_pages · activity_pages) · core/registry/types/(page · task) · core/domain/(area_index · lint) · ops/(index_pages · lint · eval_recall) · docs/official/(REQUIREMENTS · PRD · ARCHITECTURE · SCREENS)
