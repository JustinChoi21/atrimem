> 요약: MCP 서버는 같은 프로세스의 `/mcp`에 공식 Python SDK의 Streamable HTTP(상태 없음 · JSON 응답)로 마운트하고, 도구는 동작 카탈로그에서 생성한 메뉴의 투영이며 human 등급(확정 · 철회 · 삭제 · 관리) 도구는 없다.

## ADR-010: MCP 서버 — 메뉴 투영 · 공식 SDK

> **유형**: 결정-로그 · **정본여부**: 정본 · **갱신**: 2026-12-11

Status: Accepted · Date: 2026-11-16

### Context

브리프의 요구: AI는 각자의 Claude·ChatGPT가 MCP로 붙는다, MCP 도구는 메뉴의 투영이다, 삭제 도구는 없다.

이전 프로젝트는 JSON-RPC를 직접 구현했다. 그러나 MCP 사양(전송·인증)은 계속 개정되고, Atrium은 설치형이라 규격을 따라가는
코드를 설치마다 배포해야 한다.

### 대안

| 안 | 장점 | 단점 |
|---|---|---|
| ⓐ **공식 Python SDK(`mcp`)** | 규격 추종·전송·인증 표면을 SDK가 맡는다, Starlette 위라 같은 앱에 마운트된다 | 의존이 늘어난다(pydantic·httpx·anyio 등), SDK 갱신을 따라가야 한다 — lock과 릴리스 점검으로 관리 |
| ⓑ JSON-RPC 직접 구현 | 의존 0 추가 | 규격 개정을 우리가 따라가야 하고 OAuth까지 직접 짜야 한다 — 유지보수 최소 목표와 충돌 |
| ⓒ stdio 서버 + 로컬 프록시 | 단순 | 사용 기기마다 설치해야 한다, 원격 커넥터 불가 |

### Decision

① **전송**: SDK의 Streamable HTTP를 `/mcp`에 마운트한다. 상태 없음(stateless) + JSON 응답 모드다. SDK import는 어댑터
파일 `app/mcp/server.py` 하나에만 둔다.
② **인증**: Bearer 토큰(PAT, 이어서 OAuth 액세스 토큰 — ADR-006)이 필요하다. 없거나 틀리면 401과 `WWW-Authenticate`를 돌려준다.
③ **도구 = 메뉴의 투영**
   - 카탈로그에서 MCP 도구 이름이 있는 동작만 등록한다. 목록은 SCREENS §11이 정본이다.
   - 입력 스키마는 카탈로그의 인자 정의에서 만든다. 도구는 `core/service`만 부른다.
   - 메뉴를 구현하는 이슈가 그 메뉴의 도구를 함께 연다.
④ **쓰기 결과**: 대상 id, 커밋 seq, 대시보드 URL, "되돌리기는 대시보드 Activity에서" 안내를 돌려준다. 오류는 `isError`와
사유 문장으로 돌려준다.
⑤ **없는 것**
   - human 등급 동작 전부: 결정 확정, 철회·복원, 영구 삭제, 되돌리기, 사용자·설정·토큰 관리
   - 자유 질의(SQL) 도구
⑥ **출력 크기**: 목록 도구는 기본 20건, 최대 100건이며 커서로 넘긴다. 본문은 길이 상한을 두고, 잘렸으면 표지를 단다.

### Rationale

Atrium에 필요한 MCP 표면은 작지만, 규격(특히 인증)은 우리가 소유할 대상이 아니다. 설치마다 규격 개정을 직접 고쳐 배포하는
것보다, SDK 의존을 lock과 릴리스 점검으로 관리하는 편이 싸다. 도구를 카탈로그에서 생성하므로 웹과 MCP의 권한·등급이 어긋날
수 없다.

Affects: app/mcp/** · core/domain/actions.py · SCREENS §11 · REQ-007 · pyproject 의존성

### Amendment 2026-11-17 — 도구는 타입 레지스트리의 투영 (ADR-012 · ADR-013)

- ③의 "메뉴의 투영"을 "타입 레지스트리의 투영"으로 바꾼다. 도구는 공통 도구(`describe_schema` · `search` · `get` · `list` ·
  `create` · `update` · `link` · `unlink` · `add_external_ref`)와 자주 쓰는 업무 동작의 이름 붙은 도구로 이루어진다(ADR-013 ⑤).
  공통 도구의 입력 스키마는 레지스트리에서 만든다. 목록의 정본은 계속 SCREENS §11이다.
- 행위자에 System(서비스 토큰)이 더해진다(ADR-012 ⑤). 서비스 토큰의 등급 상한은 write다.
- ⑤ "없는 것"은 그대로다 — human 등급 동작과 자유 질의 도구는 MCP에 없다.
