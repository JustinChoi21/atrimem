# SCREENS — 콘솔 · 스킨 · MCP 도구

> **유형**: 정본-스펙 · **정본여부**: 정본 · **갱신**: 2026-12-13

기본 콘솔과 기본 스킨의 화면 구성, 그리고 MCP 도구 목록의 정본이다(ADR-012 · ADR-013). 화면 구현 이슈의 수용 기준은 이 문서의
해당 절(SCR id)을 인용한다. 화면이 as-built로 바뀌면 이 문서를 같은 PR에서 고친다. UI 문자열은 영어로 적었다 — 실제 문자열은
i18n 카탈로그 키다(ADR-008). 디자인 규칙은 ADR-007. 예시 이름은 모두 합성이다.

- **콘솔**은 쓰기 · 승인 · 설정을 맡는다. 타입마다 레지스트리에서 만든 공통 화면(§4)이 있고, 업무 흐름이 있는 타입(Tasks ·
  Meetings · Decisions)은 그 위에 흐름 화면을 더한다. 확장은 템플릿 · 메뉴 항목 · 라우트를 더할 수 있다(§2 · ADR-017 ⑦ C4).
- **스킨**은 읽기 전용 보기다. 기본 스킨 Overview(§3)가 Home에 뜬다. 스킨 화면의 고치기 링크는 콘솔 화면으로 간다.

## §1 공통 규칙

| 규칙 | 내용 |
|---|---|
| 상호작용 | 폼 POST → 303 → GET · 낙관적 갱신 없음 · 성공 토스트는 반영 뒤 · 실패 시 입력값을 보존해 다시 그림 |
| 확인 | 되돌릴 수 없거나 무거운 버튼(Retract · Delete permanently · Deactivate · Revoke)은 모달 대신 2단계 확인(첫 클릭 → "Confirm?" 버튼으로 바뀜, 5초 뒤 복귀) |
| 영구 삭제 | 철회된 항목의 상세 화면에서 관리자에게만 [Delete permanently]가 보인다. 사유 입력 + 2단계 확인 + "This cannot be undone" 안내. Activity에는 삭제 사실(누가·언제·왜·id)만 남는다(REQ-086) |
| 목록 | 공용 목록 매크로: 검색창 · 접히는 필터(기본 접힘) · 활성 필터 칩(× 로 해제) · 정렬 헤더 · 페이지(50건) · 결과 수 · "Include retracted" 토글. 검색창은 한국어 부분 일치이고 1~2글자 낱말도 찾는다(REQ-028·029 · ADR-014) |
| 상태 배지 | 작업 상태 4색은 중립·강조 계열, 상태색 3종은 진행 표시 전용: `ok`(Done·Executed) · `warn`(Waiting on you) · `err`(Overdue). 항상 글자 라벨 동반 |
| 진행 표시 3종 | **Working**(시스템 처리 중 — 백업·마이그레이션) · **Your turn**(내 담당 작업 · 내가 결과를 적을 미팅 · 내가 확인할 Review) · **Overdue**(마감 지남) |
| 출처 표지 | AI 경로 커밋으로 만들어지거나 바뀐 항목: `via Claude` 칩(클라이언트 이름) · 서비스 토큰이면 `via <System 이름>` · 미팅 출처: `from M-7` 링크 |
| 갱신 표시 | 상세 화면 머리에 "Updated 3h ago by Dana (via Claude)" · Activity의 해당 커밋으로 링크 |
| 객체 링크 | 본문·표에 나오는 id(`T-42` · `O-12` 등)는 그 객체의 상세 화면 링크다. 마우스오버로 이름을 보인다 |
| 도움말 | 화면 제목 옆 "?" — 펼치면 그 화면의 용도·주요 동작 3줄(카탈로그 키 `help.<screen>`) |
| 빈 상태 | 아이콘 없이 제목 1줄 + 설명 1줄 + 주 동작 버튼 1개. 필터 결과가 비면 "No matches — Clear filters" |
| 시각 | 상대 시각("3h ago") + 마우스오버 절대 시각(사용자 시간대) |
| 반응형 | ≥1024px 사이드바 220px · 768~1023px 아이콘 레일 56px · <768px 상단 바 + 서랍 · 표는 카드 묶음 |
| 테마 | 코어 기본은 라이트 · 설치는 설정 `[console] theme`으로 자기 기본을 정하고 · 팀원마다 사이드바의 테마 토글로 바꾼다(그 값은 나중의 Settings › Profile도 쓴다 — #165) · 색은 `tokens.css` 토큰만. 스킨은 자기 테마 토큰을 가질 수 있다(ADR-007 Amendment) |

as-built(I-04 — `atrium/app/web/`):

- **공용 매크로**: `templates/_macros.html` — `page_head`(제목 + "?" 도움말 = `help.<screen>.line1~3`) · `empty_state` · `badge`(tone
  `neutral`·`accent`·`ok`·`warn`·`err`) · `via` · `confirm_button`(2단계 확인 — `console.js`가 첫 클릭에 "Confirm?"으로 바꾸고 5초 뒤 되돌린다).
- **목록 매크로**: `templates/_list.html` `list_query(view, rows, empty_title_key, empty_body_key)`. 질의와 링크(칩 해제 · 정렬 · 페이지 ·
  철회 포함 토글 · 필터 지우기)는 `listing.py`의 `ListQuery`·`ListView`가 만든다 — 한 매개변수를 바꿔도 나머지는 유지되고 1페이지로 돌아간다.
  쿼리 이름은 `q` · `sort` · `desc=1` · `page` · `retracted=1` · 필터 이름 그대로다. 정렬 머리는 오름차순으로 걸고, 현재 열을 다시 누르면 방향을 뒤집는다.
  화면은 `ListView(default_sort=…)`로 `sort`도 검색어도 없을 때의 정렬을 정할 수 있다(Pages — #154). 그 정렬은 현재 열로 보이되 URL에는 붙지 않는다. 768px 미만에서 표는 카드 묶음으로 바뀐다.
- **토큰**: ADR-007 ④의 목록에 `--on-accent`(강조색 위 글자) · `--shadow` · `--scrim`(서랍 뒤 가림막)을 더했다. `tests/test_web_design.py`가
  `tokens.css` 밖의 색 리터럴(hex · rgb/hsl 등 색 함수)을 막고, 두 테마에서 글자 토큰과 배경 토큰 쌍의 대비 ≥ 4.5:1을 검사한다.
- **상호작용**: POST는 모두 CSRF 토큰(쿠키와 같은 값의 폼 필드 `csrf_token` 또는 `X-CSRF-Token` 헤더)이 있어야 하고, 없으면 403 화면이다.
  성공한 POST는 303으로 GET 화면에 돌아간다(`/nav/collapse`가 첫 예). 돌아갈 주소는 같은 사이트 경로만 받는다.

## §2 셸과 사이드바

```
┌────────────────┬────────────────────────────────────────────────────┐
│ [logo] Co.     │  Page title  (?)                       [primary]  │
│                │  ───────────────────────────────────────────────── │
│ ◉ Home         │                                                    │
│ ⁘ Map          │                                                    │
│ ✓ Review   (3) │                                                    │
│ ☐ Work ▾       │              content                               │
│   Tasks        │                                                    │
│   Calendar     │                                                    │
│   Meetings     │                                                    │
│   Decisions    │                                                    │
│ ✎ Knowledge ▾  │                                                    │
│   People       │                                                    │
│   Facts        │                                                    │
│   Pages        │                                                    │
│   Systems      │                                                    │
│   Links        │                                                    │
│ ≡ Activity     │                                                    │
│ ⚙ Settings ▾   │                                                    │
│   Profile · Connections · Users · Company · System · Skins         │
│ ──────────────  │                                                    │
│ Dana  · EN     │                                                    │
│ [«] collapse   │                                                    │
└────────────────┴────────────────────────────────────────────────────┘
```

- 순서와 그룹은 고정이다: **Home · Map · Review · Work(Tasks · Calendar · Meetings · Decisions) · Knowledge(People · Facts · Pages · Systems · Links) ·
  Activity · Docs · Settings**(REQ-020). Docs는 설정 `[docs] enabled = true`일 때만 보인다(SCR-095 · REQ-087).
- **확장 항목**(#148): 확장의 메뉴 항목은 코어 그룹(Work · Knowledge · Settings)이면 그 끝에, 새 그룹 · 단독 행이면 Knowledge 뒤 ·
  Activity 앞에(이름이 처음 나온 순서) 붙는다. 회사용 항목(Projects · Business 그룹의 Organizations · Engagements · Business
  lines · Finance)은 코어에서 빠졌고 확장이 낸다. 아래 규칙(화면이 있는 경로만 · 꺼진 타입 · 관리자 전용)은 확장 항목에도 같다.
- 최대 2단. 그룹은 링크가 아니다(`<details>` 토글 — 활성 자식이 있을 때만 펼침). URL 계층 = 메뉴 계층. 서버가 활성·펼침을
  계산해 템플릿에 넘긴다.
- 설정 `[types] enabled`에서 끈 타입은 사이드바·라우트·MCP 도구·관계 후보에서 함께 사라진다. 자식이 모두 꺼진 그룹은 보이지
  않는다. 관리자 전용 항목은 멤버에게 숨긴다.
- 아직 구현되지 않은 화면은 사이드바에 나타나지 않는다(단계별 — 이슈 분해안).
- 메뉴 옆 배지: Review = 확인할 수, 나머지는 없음.
- 사이드바 하단: 현재 사용자 이름 · 언어(EN/KO 코드가 전환 버튼 — 본인 사람 기록의 `locale` 갱신, #170) · 로그아웃 · 테마 토글(#165) · 접기 버튼.
- 빌드 줄: 로그인한 화면 오른쪽 아래에 작은 흐린 글씨로 `v<버전> · <짧은 커밋>`(#174). 로그인 전 화면에는 없다.
- 모바일: 상단 바(☰ · 페이지 제목 · 주 동작) + 왼쪽 서랍.

as-built(I-04): 사이드바는 `atrium/app/web/nav.py`의 고정 표(`SIDEBAR`)에서 서버가 계산한다. 항목은 그 화면의 경로가 콘솔 라우트에 있을 때만 보이고,
타입 화면은 그 타입이 켜져 있을 때 레지스트리의 `route`로 링크한다. 관리자 전용 항목(Users · Company · System · Skins, 확장의
`admin_only` 항목)은 멤버에게 숨긴다. 확장 항목(`MenuItem`)은 `with_extension_items`가 표에 합치고, 라벨은 확장 번역 키 · 아이콘은
점이다. 활성 판정은 경로 접두(`/people/P-3/edit` → People)이고 `/`는 자기 자신만이다. 두 항목이 함께 걸리면 경로가 더 긴 쪽만 활성이다
(`/tasks/calendar` → Calendar, Tasks는 아님 — #220).
접기 상태는 쿠키 `atrium_nav=rail`(`console.js`가 바로 바꾸고, JS 없이는 `POST /nav/collapse`)이며 1024px 이상에서만 적용된다.
768~1023px은 항상 레일, 768px 미만은 상단 바 + 서랍(같은 사이드바가 서랍으로 미끄러져 나온다)이다.
as-built(#165) — 테마: 보는 이의 테마는 자기 선택(`user_prefs` 키 `ui.theme`) → 설치 기본(`[console] theme`) → 라이트 순으로 정하고
(`viewer.choose_theme` — 저장된 값이 테마가 아니면 선택 없음으로 친다), 로그인한 팀원이 없는 화면(로그인 · 초대 · 낯선 이의 오류)은 설치 기본을, 로그인한 팀원의 오류 화면(404 · 405 포함)은 그 팀원의 테마를 쓴다. JS 토글은 바꾼 뒤 `document`에 `atrium:theme` 이벤트(`detail.theme`)를 보낸다.
사이드바 하단의 테마 토글("Dark theme · On/Off", 아이콘 해 · 달, `aria-pressed`)은 `POST /nav/theme`(세션 + CSRF · 필드 `theme` = 바꿀 테마 ·
`next` = 지금 경로)이다. 화면 상태라 커밋 · Activity가 남지 않고, 303으로 `next`에 돌아간다 — 같은 사이트 경로가 아니면(다른 호스트 · `//` ·
스킴 · 빈 값) `/`. JS가 있으면 `console.js`가 같은 폼을 리디렉트를 따라가지 않고 보낸 뒤 `<html data-theme>`를 그 자리에서 바꾼다. 켬/끔 글자와
아이콘 모양이 `data-theme`를 따르므로 상태를 색만으로 보이지 않는다.
I-04에는 Home(`/`)만 화면이 있다. I-07부터 콘솔이 서비스와 함께 조립되면 Review·Activity가 사이드바에 나타나고, Home은 오늘 화면(SCR-001 · #158)이고 Review는 `/review`에만 있다. Review 배지는 확인할 수가 1 이상일 때만 보인다. I-06부터 켜진 타입의 목록 경로(지금은
People · Tasks)가 사이드바에 나타난다 — 콘솔이 서비스와 함께 조립될 때 `EntityPages.paths`가 화면 목록에 더해진다. 사이드바 글자는 보는 이의 언어를 따른다(`base.html`이 `_nav.html`을 context와 함께 가져온다 — I-10에서 고침).
as-built(#148) — 확장 화면: 확장 템플릿은 코어 템플릿 폴더 뒤에서 찾고(`base.html`을 이어받아 셸 안에 그린다), 확장 번역은 코어 카탈로그
뒤에 붙는다. 코어나 다른 확장과 같은 템플릿 이름 · 번역 키는 시작을 거절한다. 확장 라우트는 REQ-010 장부에 합쳐지는 로그인 필요(session)
GET 라우트뿐이다 — `public`은 거절(REQ-010 공개 목록은 코어만 늘린다), 타입 경로(`/pages…`) 아래도 거절. 처리기는 좁은 `RouteRequest`
(보는 이 · 경로 · 쿼리 값 · 보는 이로서의 읽기 · 셸 렌더 · 같은 사이트 안 리디렉트 · 404)만 받는다. 시험용 합성 확장의
`/sample/hello`가 이 길을 쓴다.
as-built(#170) — 언어 전환: 사이드바 하단 이름 옆의 언어 코드(EN/KO)가 전환 버튼이다. 누르면 콘솔이 내놓는 다음 언어(두 언어라 다른 쪽)로
바뀐다. `POST /nav/language`(세션 + CSRF · 필드 `locale` = 바꿀 언어 · `next` = 지금 경로 · `cmd` = 멱등 키)가 보는 이 본인으로 카탈로그 동작
`person.set_locale`을 실행한다 — 언어의 저장소는 본인 사람 기록의 `locale` 하나다(`user_prefs` 키 없음). 커밋이라 Activity에 보통의 사람 기록
수정 줄("… changed Language of …", 작성자 = 그 팀원 · 경로 웹)로 남고, 웹 경로라 Review 목록 · 배지에 들지 않는다(REQ-074). human 등급이라
그 커밋에 Undo는 없다 — 다시 누르면 된다. 303으로 `next`에 돌아가고(같은 사이트 경로가 아니면 `/` — 테마 토글과 같은 규칙), 페이지가 새
언어로 다시 그려진다(JS가 있어도 그 자리 번역은 하지 않는다). 콘솔이 내놓지 않는 값 · 같은 언어는 아무것도 쓰지 않고 303. 폼은 본인 id 외의
대상을 받지 않고 `locale` 외의 필드는 무시한다. 버튼 글자는 지금 코드(상태를 글자로 보인다)이고, 접근 가능한 이름은 "EN Language: English.
Switch to 한국어"처럼 코드 · 지금 언어 · 바꿀 언어이며 바꿀 언어 이름은 그 언어의 `lang`을 단다(`title`은 두지 않는다 — 화면 읽기가 이름을 두 번 읽고 `lang`도 잃는다). 1024px 이상 접힌 레일과
768~1023px 레일에서는 이름 · 구분점이 숨고 코드 버튼만 가운데에 남는다. 768px 미만 서랍에서는 넓은 사이드바와 같다.
로그인 전 화면의 `?lang=` 링크(I-05)는 그대로다.
as-built(#174) — 빌드 줄: 셸(`base.html`)의 사이드바 하단 끝에 `v0.1.0 · 311bca6`처럼 앱 버전(`app_version()`)과 짧은 커밋(7자)을
한 줄로 그린다. 전체 커밋은 `title`("Commit …")이고, 숨은 이름은 "Build"(ko "빌드")다. 링크가 아닌 글이며 live 영역이 아니다. 커밋은 시작할 때
한 번 `atrium/app/checkout.py` `head_commit`이 코드가 도는 체크아웃의 `.git/HEAD`에서 읽는다(프로세스를 띄우지 않는다 — detached HEAD는 해시,
가지는 loose ref → `packed-refs`, 연결된 워크트리는 `.git` 파일의 `gitdir` → `commondir`). 체크아웃이 아니면(`.git`이 없음 — 휠 설치 · 컨테이너 이미지)
`running_commit`이 패키지 옆 `atrium/BUILD_COMMIT`(이미지 빌드가 쓴다 — #177)을 읽고 전체 해시일 때만 쓴다. 체크아웃이면 그 파일은 보지 않는다.
어느 쪽이든 못 읽으면 버전만 보이고, 버전을 모르면(`unknown`) `v` 없이 커밋만, 둘 다 모르면 줄을 그리지 않는다. 768px 이상에서는 화면 오른쪽 아래에 고정된다 —
줄 상자는 클릭을 통과시키고(`pointer-events: none`) 글자만 포인터를 받아 마우스를 올리면 전체 커밋이 보이고 선택해 복사할 수 있다. 줄은
sticky 사이드바의 쌓임 맥락 안에서 그려지므로 위치 지정된 본문 요소와 지도 패널은 줄 위에, 위치 지정 없는 표 · 글은 줄 아래에 온다(스크롤
도중 `--bg` 배경 조각이 본문 오른쪽 아래를 잠깐 가릴 수 있다). 본문 아래 여백이 줄 높이보다 커서 페이지 끝은 가리지 않는다. 768px 미만에서는 고정하지 않고 서랍(사이드바 하단)의
끝에 둔다 — 본문 자리를 쓰지 않는다. 로그인 전 화면(로그인 · 초대 · 401 오류)과 `/healthz` · MCP 응답에는 버전 · 커밋이 없다(#32).

## §3 Home · Review

### SCR-001 Home — 오늘 (`/`)

로그인 착지 화면이다. "오늘 무엇을 하나"에 클릭 없이 답한다(#158). 모든 블록은 이미 있는 읽기 동작을 보는 이로서(`via=web`)
읽으므로 권한 · 민감 표시가 다른 화면과 같다. 새 읽기 동작 · 마이그레이션은 없다. 블록마다 전체 화면 링크가 있다.

| 블록 | 구성 |
|---|---|
| Review | `review_count(보는 이)` — 사이드바 배지와 같은 수 + "Open Review"(`/review`). 0이면 "Nothing to review"를 보이고 블록은 숨기지 않는다 |
| Quick note | `[capture] inbox`가 있을 때만. `POST /capture`로 가는 폼(CSRF · `next=/` · 화면마다 새 `key`) — JS 없이 저장하면 303으로 `/`, 거절이면 `/?note=<secret·invalid·limit·failed>`와 안내 한 줄. JS가 있으면 `capture.js`가 SCR-096처럼 보낸다(이 화면에서는 커서를 가져가지 않는다 — `data-capture-quiet`) |
| Handed to me | 내가 담당이고 `status != done`이고 `source = ai`인 작업, 최신 생성순 5건 + "See all"(`/tasks?assignee=me&source=ai`). Decisions 타입이 생기기 전 "확인할 결정"의 대역이다 |
| Today's tasks | 내 담당 미완료 작업 — Overdue → 오늘 마감 → 우선순위(같은 묶음 안에서는 우선순위 · 마감순) 10건 + "See all"(`/tasks?assignee=me`). Overdue는 `warn` 배지와 글자("Overdue"), 오늘 마감은 `accent` 배지. 날짜는 Tasks 목록과 같은 기준(서버 시계의 UTC 날짜) |
| Agent changes since yesterday | `activity.list(via=mcp, since=어제 00:00 — [company] timezone)` 한 번(최대 100커밋). 클라이언트별(없으면 행위자별) 묶음: 클라이언트 · 커밋 수 · 바뀐 객체 수 · 마지막 시각. 100건을 넘으면 전체 수(`total`)와 Activity 링크 |
| Recently changed pages | Pages가 켜졌을 때 `page.list(sort=updated_at, descending)` 8건: 제목 · 요약 · 시각 |

- 빈 상태: 보는 이가 볼 수 있는 작업과 페이지가 하나도 없으면 작업 · 페이지 블록 대신 "Welcome to Atrium" + 첫 단계 체크리스트
  (작업 만들기 · 사업과 고객 등록 · 페이지 쓰기 · AI 연결하기 — 켜진 타입 · 있는 화면만, 각 콘솔 링크). Review · Quick note · 에이전트 블록은 그대로다.
- 휴대폰은 한 열, 1024px 이상은 두 열이다. 서비스 없이 조립된 콘솔(I-04)의 Home은 빈 상태 한 줄이다.
- as-built: `atrium/app/web/today_pages.py` · `templates/home.html`. 렌더 시간은 합성 데이터(작업 200 · 페이지 60)에서
  p95 300ms 이하를 테스트가 지킨다(`tests/test_web_today.py`).
- 범위 밖(설계만): Decisions 타입과 결정 카드, 시스템 상태 줄, 팀 전체 진행 중 작업, 이번 주 미팅, 스킨(`[skins] home`).

### SCR-005 Review (`/review`)

사람이 확인할 것을 한곳에 모은다(REQ-074).

| 구역 | 구성 |
|---|---|
| Decisions to confirm | AI가 제안한 `proposed` 결정 — 제목 · via · 제안 시각 · [Review] → SCR-031 |
| Changes by AI and systems | 내가 마지막으로 확인한 뒤의 AI·System 경로 커밋 — Activity 행 모양 · 커밋마다 [Undo] · 맨 위 [Mark all as seen] |

- "Mark all as seen"은 사용자 상태(`user_prefs`)만 바꾼다. 변경 기록에 남지 않는다.
- 빈 상태: "Nothing to review" / "Changes made by your AI and connected systems appear here.".

as-built(I-07 — `atrium/app/web/activity_pages.py` · `templates/review.html`): "Changes by AI and systems"는 `via=mcp` 커밋(팀원의 AI 클라이언트와
서비스 토큰의 System 모두)을 보는 이의 확인 표시 뒤로 최신순 50건까지 보이고, 넘치면 Activity 링크를 단다. 확인 표시는 `user_prefs`의
`review.seen_seq`(마지막으로 확인한 커밋 seq — 시각 대신 seq라 같은 초의 커밋도 빠지지 않는다)이고, [Mark all as seen]은 화면에 그린 가장 새 커밋
seq까지만 올린다(그 사이 들어온 커밋은 남는다 — `POST /review/seen`, 데이터 POST가 아니다). 행·Undo는 Activity와 같은 매크로(`_activity.html`)다.
"Decisions to confirm" 구역은 Decisions(I-12)와 함께 온다. 경로 `via=system`(Atrium 자체 처리 — `atrimem init` 등)은 Review에 넣지 않는다.
설정 `[review] skip_page_kinds`(기본 빈 목록 — #155 · ARCHITECTURE §8)에 든 종류 페이지의 갱신만으로 된 커밋은 목록 · 개수 · 사이드바 배지에서
함께 빠진다(예: 에이전트가 규칙대로 고쳐 쓰는 `status` · `log` 페이지). 그런 페이지를 만들거나 철회 · 복원하거나 종류를 바꾼 커밋, 다른 항목이 섞인
커밋은 남는다. 빠진 커밋도 Activity에는 그대로 있다(거르고 되돌릴 수 있다).

### SCR-003 Map — 기억 지도 (`/map`)

기억 전체를 한눈에 — 돌려 볼 수 있는 3차원 뇌 모양의 점 구름이다(#163 · #169 · #173 · #189 · 메인테이너 승인 "dashboard cockpit" 2단계와 움직임 단계). 데이터는 `graph.overview`(#159)
한 번을 보는 이로서(`via=web`) 읽으므로 권한 · 민감 표시가 다른 화면과 같다. 새 읽기 동작 · 마이그레이션 · MCP 도구는 없다.

| 부분 | 구성 |
|---|---|
| 요약 줄 | "312 memories · 6 areas · 14 changed in the last 24 hours" — 서버가 만들고 캔버스의 `aria-label`로도 쓴다. 답이 잘렸으면(`truncated`) "N items in all — the map shows the newest M." |
| 영역 버튼 | "All areas" + 가장 큰 영역 12개(와 고른 영역)의 `?area=<key>` 링크(제목 · 수). JS 없이 거른다. 나머지 영역은 닫힌 `<details>` "N more areas" 하나에 링크 + 수로, 최대 100개와 "and N more" 한 줄. 모르는 키는 오류가 아니라 빈 상태("No such area"). JS가 있으면 영역 링크에 마우스를 올리거나 초점이 가는 동안 캔버스가 그 영역 밖의 점을 흐리게 한다 |
| 영역 목록 | 항목을 최신순으로, 각 항목은 상세 화면 링크 + 종류 · 바뀐 시각. 모든 영역을 볼 때는 가장 큰 영역 12개만 영역당 최신 10건 + "See all"(Tasks · People은 그 타입 목록, 페이지 영역은 `?area=<key>`). 한 영역(`?area=`)은 최신 200건, 넘으면 몇 건이 지도에만 있는지 한 줄. 3,000노드 · 영역 약 1,000개 합성 저장소에서 `/map`은 300KB 이하(테스트 — 실측 약 35KB). 민감 항목은 "Sensitive item", 최상위 페이지가 민감한 영역은 "Sensitive area" — 제목을 보이지 않는다 |
| 캔버스 | JS가 있을 때만 목록 위에 보인다(`static/map.js` · `defer`). 캔버스는 `role="img"` + 요약 줄 그대로(초점을 받지 않는다). 키보드 초점은 캔버스를 감싼 보기(`.map-view` — `tabindex="0"` · `role="group"` · `aria-roledescription` "3-D map"/"3차원 지도" · `aria-describedby` = 아래 두 안내 줄)가 받는다 — 접근 가능한 길은 여전히 목록이다. 4:3. 두 반구(사이에 얕은 틈)의 네 엽 · 소뇌 · 뇌간을 그리는 표면 점 껍질 2,600개는 데이터와 무관하게 늘 그린다 — 두 반구 사이 틈 · 소뇌 위 틈 · 외측 고랑이 보인다 |
| 시간 줄 | 캔버스 바로 아래 한 줄(#189): "Replay"/"다시 보기" 단추(이름은 늘 같고 상태는 `aria-pressed` + 아이콘 ▶/⏸) · 시점을 고르는 `<input type="range">`(`aria-valuetext` = 날짜) · 그 시점의 날짜(기록이 이틀 이하면 시각도, 현재면 "· now"/"· 지금"). 키보드는 브라우저 기본 그대로다. 빈 지도에서는 숨긴다 |
| 카메라 단추 | 시간 줄 아래 줄(캔버스 · 요약 줄을 가리지 않는다): 안내 두 줄 — "Drag to turn · Shift+drag to move · Ctrl/⌘+scroll or pinch to zoom · Touch: two fingers"와 "Keys on the map: arrows turn · Shift+arrows move · + and − zoom · 0 resets the view" — + `<button>` 다섯: 확대 · 축소(`aria-label`) · "Reset view" · "Labels"/"제목 표시"(#173 — 처음엔 켬, 상태는 `aria-pressed` + 테두리, 기억하지 않는다) · "Pause motion"(이름은 늘 같고 상태는 `aria-pressed` + 아이콘 ⏸/▶ · 테두리). 모든 로캘에 이름이 있다. 줄인 움직임 설정에서는 멈출 움직임이 없어 멈춤 단추를 숨긴다 |
| 옆 패널 | 점을 누르거나 목록 항목에 초점이 가면: 제목 · 종류 · 요약 · 바뀐 시각 · 에이전트가 바꾼 시각(`agent_at`이 있을 때만 "Changed by an agent" · #189) · 연결 수 · "Open page". `/map/data` 답의 값만 쓴다(추가 요청 없음). 민감 항목은 제목 · 요약 없이. 1024px 이상은 지도 옆 열, 그 아래는 화면 아래 시트 |
| 빈 지도 안내 | 실제 노드가 20개 미만이고 `[capture] inbox`가 있으면 "Leave a note and it lights up here." + Quick note 링크 |

- **라우트**(REQ-010 장부 — 둘 다 `session`): `GET /map`(화면) · `GET /map/data`(JSON — `graph.overview` 답 그대로 + 옆에 `layout`).
  로그인하지 않은 요청은 다른 세션 라우트와 같은 401 화면이다. 서비스 없이 조립된 콘솔에서는 둘 다 404이고 사이드바에 Map이 없다.
- **모형**(`atrium/app/web/map_layout.py` — 서버에서 계산, 고정 시드 · #169): 두 반구는 안쪽 면이 평평하고 가운데 면에서 0.05씩 떨어져
  얕은 틈을 두며, 앞 · 뒤 아래는 납작하고 가운데 아래(측두엽)는 처진다. 반구마다 외측 고랑 · 중심 고랑 · 뒤끝으로 전두 · 두정 · 측두 · 후두엽을
  나누고, 뒤쪽 아래에 소뇌(위에 틈), 가운데 아래에서 뒤로 비스듬히 뇌간이 내려간다 — 부위 10개. 후보 자리 8,192개를 대뇌 84% · 소뇌 12% ·
  뇌간 4%로 뽑되 반지름의 70~100% 사이에서 표면(피질) 쪽으로 몰리게 뽑고, 부위의 자리 수 = 그 부위에 떨어진 자리 수(합은 늘 8,192).
- **배치**(#169 — #163의 "가장 덜 찬 부위" 규칙을 바꿈): 영역마다 부위 10개를 가중 랑데부 해시로 줄 세운다 — `자리 수 ÷ -ln(u)`,
  `u`는 (영역 키, 부위 이름)의 해시. 영역은 크기가 아니라 **키 순서로** 자리를 잡고, 첫째 부위에 빈 자리가 모자라면 남는 노드(id 순)를 다음
  순위 부위로 넘긴다. 부위 안에서는 노드를 id 순으로 돌며 `crc32(id)`가 가리키는 자리, 차 있으면 다음 빈 자리에 앉힌다. **같은 데이터는
  언제나 같은 그림**이다. **무엇이 움직이나**: 한 영역에 노드를 더하거나 빼도 다른 영역의 부위는 바뀌지 않는다(부위가 넘칠 때만 바뀐다).
  같은 부위에서 그 자리를 지나 탐사한 이웃 몇 개만 자리가 바뀐다 — 영역 약 150개 · 노드 447개 합성 저장소에서 영역마다 노드 하나를 더하고
  빼 본 최악이 다른 영역 노드 1개, 같은 크기 영역 8개에서는 0개 — 이론상 상한이 아니라 그 두 저장소의 측정이다(가장 찬 부위가 약 1/5).
  부위가 찰수록 탐사 줄이 길어진다: 2/3 찬 부위에서는 20개 이하(#163 규칙은 평균 9% · 최악 20%를 옮겼다).
  부위별 노드 몫 ÷ 자리 몫은 3노드 영역 1,000개에서 0.82~1.18(테스트는 0.75~1.25). `tests/test_map_layout.py`가 고정 좌표 · 고정
  순위로 플랫폼 변화도 잡는다. 페이지 위성 점 `min(revs - 1, 5)`개(모두 2,000개까지). 선은 부위 사이 연결만, 400개를 넘으면 연결이
  가장 많은 200개 노드에 닿는 것만. 제목 순위 `layout.rank`(#173): 연결 수가 많은 순, 같으면 최근에 바뀐 순(시각을 못 읽으면
  가장 오래된 것으로), 둘 다 같으면 같은 순위(조밀 순위 · 0이 첫째) — `graph.overview` 답은 그대로다.
- **최근성**: 24시간 안에 바뀐 노드는 따로 표시한다(`layout.fresh` — 요약 줄의 그 수, `--map-recent` 색 + 빛무리). 나머지 밝기
  `layout.glow`는 나이의 로그 척도로 1(지금)에서 90일에 0 — 1~14일만 된 젊은 작업 공간도 밝기가 갈린다(1일 0.85 · 14일 0.39).
- **카메라 · 입력**(`static/map.js`): 처음 보기는 왼쪽 반구를 약간 앞(약 32°) · 위(약 18°)에서 본 4분의 3 보기 — 위와 두 반구 사이
  틈이 보인다. 원근 투영(카메라 거리 3 — 가까운 점이 먼 점의 약 2배 크기), 먼 쪽 점은 바닥 위 빛의 20%만(바닥 알파 아래로는 내리지
  않는다), 선은 먼 쪽일수록 옅어진다(아래 "선"). 뇌를 감싼 구가 확대 1배에서 캔버스에 들어가게 맞추므로 어느 방향으로 돌려도 잘리지 않는다.
  마우스: 끌면 돈다(가로 · 세로, 세로는 ±77°까지), Shift · Alt · 오른쪽 단추로 끌면 옮긴다(가운데 단추는 브라우저의 자동 스크롤에
  남긴다 · 끄는 동안 글자가 선택되지 않는다 · 놓침을 놓쳐도 `lostpointercapture`나 단추 없는 움직임에서 멈춘다), **휠은
  Ctrl/⌘를 누를 때만 확대**(트랙패드 핀치 포함 — 그냥 휠은 페이지를 내린다), 두 번 누르면 처음 보기. 확대는 포인터 쪽으로 0.6~8배.
  터치: **한 손가락은 페이지 스크롤**(`touch-action: pan-x pan-y`), 두 손가락 끌기는 돌리기, 벌리기 · 오므리기는 손가락 쪽으로 확대 ·
  축소(따로 옮기는 손짓은 없고, 손가락 쪽으로의 확대가 옮기기를 겸한다). 초점이 간 보기: 화살표 돌리기 · Shift+화살표 옮기기 · `+`/`-`
  확대 · 축소 · `0` 처음 보기. 고르기는 화면에서 가장 가까운 점(같으면 눈에 가까운 점) — 어느 카메라에서든. 알려진 한계: Safari의
  트랙패드 핀치(gesture 이벤트)는 받지 않는다 — 단추 · 키 · Ctrl+휠로 확대한다.
- **움직임**: 점을 고르면(목록에서 골라도) 고리 하나가 퍼지고(650ms) 카메라가 420ms 동안 부드럽게 그 점 쪽으로 간다 — 확대 2배
  이상이면 가운데까지, 전체 보기에서는 절반만(뇌가 화면에 남게). 쉬는 동안: 가로 약 3°를 96초에 한 번, 세로 약 1°를 151초에 한 번
  오가는 표류 — 진폭을 확대 배율로 나누므로 화면에서는 어느 확대에서나 같다 — 와, 실제 점마다 다른 반짝임.
  #173에서 키웠다: 가로 약 ±11°(0.19rad)를 45초에 한 번, 세로 약 ±3.5°(0.06rad)를 67초에 한 번(두 주기는 어긋난다) — 캔버스 가로
  약 1,300px의 처음 보기에서 제목이 움직이는 속도는 가장 빠른 때 약 5~9px/초(측정) · 반짝임은 5~10초 주기로 바닥 위 빛의 25% 안에서
  (빛무리는 크기가 그대로, 빛만). 상수는 `map.js` 맨 위 "idle motion" 묶음 한 곳(반짝임 깊이는 `layout.style.twinkle`). 껍질 점은
  반짝이지 않는다. 초당 20프레임. 점이 골라져 있어도 표류는 이어지고, 고리 · 퍼지는 고리 · 제목 · 강조한 선이 그 점을 따라간다(#169의 "고른
  동안 표류 멈춤"을 #173에서 바꿈). 페이지 어디에도 입력(포인터 이동 · 누르기 · 키 · 휠 · 터치 · 스크롤)이 5분(`REST_AFTER_MS`) 동안
  없으면 표류와 반짝임이 3초에 걸쳐 느려져 서고(프레임도 없다), 입력이 다시 오면 그 자리에서 이어 간다 — 멈춤 단추의 상태와는 별개다.
  탭이 숨으면 · 캔버스가
  화면 밖이면(IntersectionObserver) · 멈춤 단추를 누르면 · 입력 뒤 4초 동안은 멈추고, 멈춘 자리에서 이어진다. `prefers-reduced-motion`이면 표류 ·
  반짝임 · 이음이 없다 — 카메라는 바로 옮겨지고 고리는 멈춘 고리 하나. 멈춤은 **기억하지 않는다**(쪽마다 새로 — 스크립트는 쓰지 않는다,
  ADR-007 Amendment 2026-11-30). 바뀐 것이 없고 움직임이 멈췄으면 그리지 않는다. `devicePixelRatio`는 2까지. 점은 미리 그린 그림을
  `drawImage`로 찍는다. 3,000노드 합성 저장소(실제 점 + 위성 2,000 + 껍질)에서 한 프레임 스크립트 시간(1440×900 · DPR 2 · 로컬 측정) —
  #169(2026-11-30): 끌기 평균 1.7ms, 쉬는 중 평균 3.8ms. #173(제목 켬 · 선 강조 포함): 끌기 평균 4.2ms(p95 6.2) · 쉬는 중 평균 5.3ms
  (p95 6.4) — 영역 약 150개 · 노드 약 360개 저장소에서는 끌기 2.2ms · 쉬는 중 2.3ms.
  #189: 다시 보기 재생 평균 2.9ms(p95 4.7 · 초당 60프레임) · 고리 200개로 쉬는 중 평균 5.7ms(p95 9.4) — 노드 360개 · 고리 25개에서는 둘 다 2.4ms.
- **다시 보기**(#189): 시점은 "현재"이거나 과거의 한 때다. 현재면 아무것도 빼지 않으므로 다시 보기를 하지 않은 지도와 같은 그림이다(같은
  카메라에서 픽셀까지 같음을 브라우저에서 확인). 과거면 그때까지 나타난 것만 그리고 · 제목을 붙이고 · 고를 수 있다. 나타나는 때는 서버가
  계산한다(`layout.timeline` — 첫 기록 `start` · 지금 `end` · 노드별 · 위성별 초): 노드는 `created_at`, 위성은 첫 판 뒤의 판마다 하나씩
  `rev_times` 순서로(최신 5개보다 오래된 판은 페이지와 함께), 선은 두 끝이 다 보일 때. 못 읽는 시각은 첫 기록, 미래 시각은 지금으로 친다.
  점의 자리는 바뀌지 않고, 밝기와 24시간 색은 **지금 기준 그대로**이며, 제목 묶음도 다시 고르지 않는다(제목은 점과 함께 나타난다).
  재생은 첫 기록부터 지금까지 13초(`REPLAY_MS`) — 시간에 비례해 흐르고, 과거에 멈춰 있었으면 거기서 이어 가며, 지금에서 선다. 재생하는
  동안 표류와 반짝임은 쉰다. 탭이 숨거나 캔버스가 화면 밖이면 기다렸다가 이어 가고, 재생 중에 "Pause motion"을 누르면 언제나 선다(움직임은
  멈춘 상태가 된다). 멈춤 상태에서도 "Replay"는 재생한다. 그 시점에 아직 없던 항목을 목록에서 고르면 옆 패널은 열리지만 카메라는
  빈 자리로 가지 않고 고리 · 제목 · 선도 없다 — 시점이 그 항목이 생긴 때에 이르면 나타난다. `prefers-reduced-motion`이면 재생은 바로 지금으로 가고, 끌기는 그대로 된다.
- **에이전트 고리**(#189): `agent_at`이 있는 점(24시간 안의 에이전트 커밋)에 세 토막으로 끊어진 고리 — `--map-agent` 색 · 알파 0.9 · 2px.
  고른 점의 고리(끊기지 않은 원 · 1.5px)와 모양 · 굵기로 갈리고, 고른 점에서는 그 바깥에 선다. 3.2초에 한 번 2.5px 안에서 점마다 어긋나게
  숨 쉬며 반짝임과 같은 시계를 쓰므로 같은 때 멈춘다(줄인 움직임이면 멈춘 고리). 시점이 현재일 때만 보인다. 상수는 `layout.style`의 `agent_*`.
- **선**(#173): 처음 보기에서도 보이게 — 알파 `link_alpha` 0.3 × 깊이(먼 쪽 `link_far` 0.35 … 가까운 쪽 1) × 확대^0.5(최대 2배, 곧
  확대 4배 이상에서 알파 상한 0.6), 굵기 0.8px에서 확대의 제곱근으로 1.6px까지. 영역 초점 밖은 × 0.18. 고른 점의 선은 그 점이
  가진 **모든** 연결(같은 부위 안의 연결도 — 답의 `links`로)을 `--map-ring` 색 · 알파 0.9 · 1.4px로, 그 끝의 점마다 작은 고리(알파 0.7).
  포인터 아래 점의 선은 같은 색으로 옅게(알파 0.5). 상수는 모두 `layout.style`.
- **제목**(#173): "Labels"가 켜 있으면 화면 안에 있고 흐려지지 않은 점 가운데 `layout.rank` 순(같은 순위는 눈에 가까운 점 먼저)으로
  확대 1배에서 약 12개(`label_count`), 확대하면 12 × 확대^1.25개(3배에서 약 48개)까지 — 캔버스가 800px보다 좁으면 그 비율만큼 적게(375px
  화면에서 5개). 순서대로 놓되 이미 놓인 제목과 겹치거나 캔버스를 벗어나면 건너뛴다(왼쪽에도 놓아 본다). 28자(문자소 — 브라우저가
  `Intl.Segmenter`를 모르면 코드 포인트)를 넘는 제목은 앞부분 · "…" · 끝 7자로 가운데를 줄인다(앞이 같고 끝 번호만 다른 제목이
  구분되게). 고른 점과 포인터 아래 점은 토글과 무관하게 늘 제목이 붙는다(고른 점의 제목은 고리 밖으로 띄운다). 에이전트 고리가 있는 점의 제목도 그 고리
  밖으로 띄운다(#189). 제목이 없는 점(민감
  항목)에는 라벨을 그리지 않는다 — 옆 패널이 "Sensitive item"이라고 보인다. 제목 묶음은 카메라(돌리기 ·
  옮기기 · 확대 · 부드러운 이동) · 고르기 · 영역 초점 · 토글 · 캔버스 크기가 바뀔 때만 다시 고른다 — 표류는 카메라 밖이라 묶음을 바꾸지
  않고, 제목은 점을 따라간다. 표류 중 높은 순위 제목과 겹치게 되거나 캔버스를 벗어난 제목은 250ms에 걸쳐 사라졌다가 6px 여유가 생기면
  돌아온다(깜빡임 없음). 글자는 콘솔 UI 글꼴 12px, 색 `--map-label`, `--map-bg` 색 3px 테두리 위에 — 두 테마 모두 4.5:1 이상(테스트).
  캔버스는 여전히 `role="img"` + 요약 줄이고, 제목은 눈으로 보는 보조일 뿐이다(모든 제목은 아래 목록에 있다).
- **그리기 · 색**: 색은 `--map-bg` · `--map-dot` · `--map-recent` · `--map-ring` · `--map-link` · `--map-label` · `--map-agent`(`tokens.css`)을 `getComputedStyle`로
  읽고, `<html data-theme>`가 바뀌면(MutationObserver) 다시 읽어 그린다. 지도 배경은 두 테마 모두 어둡다. 점의 밝기 · 크기 하한과 깊이 ·
  반짝임 정도는 `layout.style`로 보내고, 테스트가 **그려진 대로 합성한 색**으로 검사한다 — 가장 흐린 실제 점(덧그리기 · 알파 0.55)도
  배경과 3:1 이상, 1일과 14일 점의 대비 비가 1.4 이상, 24시간 점이 그보다 밝고, 가장 밝은 점이 반짝임 바닥에서도 대비의 78% 이상을 지키며(#169 90% → #173),
  장식 점(껍질 — 윤곽에서 가장 밝고 조금 크다, 알파 0.48 이하)은 가장 흐린 실제 점보다
  흐리고 작다(ADR-007 Amendment 2026-11-30). 영역에 초점이 있으면(`?area=` 또는 영역 링크) 그 밖의 점 · 선은 알파 × 0.18로 흐리게 한다
  — 숨기지 않는다. 캔버스에는 영역 이름을 그리지 않는다(공유 화면). 800px보다 좁은 캔버스에서는 24시간 점의 빛무리를 줄인다.
- as-built: `atrium/app/web/map_pages.py` · `map_layout.py` · `templates/map.html` · `static/map.js` · `static/map.css`. 3,000노드 합성
  저장소에서 `/map/data` 500ms · `/map` 1초 이하, 요청당 SQL 문 수가 저장소 크기와 무관함을 테스트가 지킨다(`tests/test_web_map.py`).
- 범위 밖(다음 이슈): 홈 화면의 작은 지도 · WebGL.

## §4 공통 화면 — 타입 레지스트리에서 생성 (SCR-100 · 101 · 102)

모든 켜진 타입은 이 세 화면을 가진다(REQ-027). 업무 흐름이 있는 타입은 §5~§10의 화면이 이 공통 화면을 확장하거나 대신한다.
URL은 `/<타입 경로>` · `/<타입 경로>/<id>` · `/<타입 경로>/new` · `/<타입 경로>/<id>/edit`다(예: `/orgs/O-12`). 타입 경로는
레지스트리의 `route`다.

as-built 화면 명세(`atrium/core/registry/screens.py` — I-02): 목록 = 경로 · 제목 키 · 열 · 필터(값 목록이면 선택지) · 기본 정렬 · 50건 페이지 ·
상세 = 제목 필드 · 배지 필드(`status_field`) · 필드 전부 · 관계 패널(나가는 관계 `out` · 들어오는 관계 `in`, 켜진 타입만) · 외부 참조 패널 ·
편집 = 필드 순서대로 위젯(`text` · `textarea` · `email` · `select` · `checkbox` · `number` · `date` · `datetime` · `ref_search`) · 필수 ·
길이 상한 · `when` 조건(그 조건일 때만 보이는 필드). 라벨은 모두 i18n 키다. 들어오는 관계 패널의 라벨은 `relations_in.<rel>`이다(I-06).

| SCR | 화면 | 구성 |
|---|---|---|
| SCR-100 | 목록 | 레지스트리의 목록 열 · 필터 · 기본 정렬 · 공용 목록 매크로 · [New <type>] |
| SCR-101 | 상세 | 머리(id · 이름 · 상태 배지 · via · "Updated … by …") · 필드 · **Relations** 패널(나가는·들어오는 관계를 관계 종류별로 · [Add relation] — 허용 관계만 후보 · 관계 행의 [Remove]) · **External refs** 패널(시스템 · 링크 · 라벨 · [Add ref] · [Remove]) · **Facts** 패널(Fact 대상 타입이면 — §9) · 동작(Edit · Retract · 관리자 Restore · Delete permanently) · 이 객체의 Activity 링크 |
| SCR-102 | 새로 만들기 · 편집 | 레지스트리 필드 순서대로 · 필수 표시 · 값 목록은 셀렉트 · 다른 객체 참조는 검색 셀렉트(켜진 타입만) · `base_ver` 충돌이면 "Changed by Dana 2m ago — reload to see the latest" 와 내 입력 보존 |

- External refs 패널 안내(항상, 작게): "Link to the original. Do not copy client deliverables or raw numbers here." (REQ-095)

as-built(I-06 — `atrium/app/web/entity_pages.py` · `entity_forms.py` · `entity_display.py` · 템플릿 `entity_list.html` · `entity_detail.html` ·
`entity_form.html` · `_entity.html`):

- **라우트**: 라우트 대장의 `TYPE_ROUTES`가 경로 매개변수 `{type_route}`로 모든 켜진 타입을 받는다(고정 경로 뒤에 둔다 — 모르는 타입 경로는
  404). GET은 `/<경로>` · `/<경로>/new` · `/<경로>/<id>` · `/<경로>/<id>/edit`, POST는 `new`(`<타입>.create`) · `edit`(`<타입>.update`) ·
  `retract` · `restore` · `links/add`(`link.add`) · `links/remove`(`link.remove`) · `refs/add`(`external_ref.add`) · `refs/remove`
  (`external_ref.remove`)다. 각 POST 라우트는 실행할 카탈로그 동작을 `RouteSpec.action`으로 선언하고, 처리기는 그 동작만 보낸다.
  데이터를 바꾸지 않는 POST(로그인 · 초대 수락 · 로그아웃 · 사이드바 접기)는 `NOT_DATA_POSTS`에 이유와 함께 적는다(ADR-003 ⑥ —
  `tests/test_web_entity_registry.py`).
- **읽기·쓰기**: 모든 읽기와 쓰기는 보는 이를 행위자로 `atrium/core/service`를 `via=web`로 부른다. 폼마다 멱등 키(`cmd`)가 있어 두 번 눌러도
  커밋은 하나다. 성공하면 303으로 상세 화면에 돌아가 `?notice=`(created · saved · retracted · restored · linked · unlinked · ref_added ·
  ref_removed)로 알린다. 거절되면 같은 화면을 입력값과 함께 다시 그린다(400 · 403 · 404 · 409).
- **목록(SCR-100)**: `<타입>.list`가 정렬(`sort` — 목록 열만) · 목록 안 검색(`query` — 검색 색인으로 좁힘, 최대 1000건. `sort`가 없으면 `search`와 같은 순위(`[search]` 가중치 — #108)로 늘어선다, #111. 검색어 전체가 그 타입의 id 하나(`W-97` · `w-97` · 앞뒤 공백 무관)면 다른 조건이 남기는 한 그 객체가 정렬과 무관하게 첫 행이다, #115) · 전체 건수(`total`)를
  받는다. 첫 열(제목 필드가 열에 있으면 그 열)이 상세 링크이고, 철회 배지와 via 칩을 단다. 참조 필드 필터의 선택지는 대상 객체 이름이다.
- **상세(SCR-101)**: 머리 = 제목 · id · 상태 배지(`status_field`) · 철회 배지 · via 칩 · "Updated {when} by {name}"(대상을 건드린 마지막 커밋 —
  `activity.list`). `when` 조건이 맞지 않는 필드는 숨긴다. 참조 값은 대상 상세로 링크한다. 관계 패널은 레지스트리 명세의 나가는·들어오는
  관계별로 행을 보이고, [Add relation]은 그 패널에 허용된 켜진 타입만 후보로 보인다(검색어가 없으면 타입별 앞 10건, 있으면 검색 —
  자기 자신과 이미 이은 것 제외). 필드가 거울로 가진 관계(`link`)는 보이기만 하고 추가·제거는 필드로 한다. 본문에서 나온 관계
  (`from_text` — `mentions`, #66)는 들어오는 패널("Mentioned in")만 있고(나가는 쪽은 본문이 보인다) 손으로 잇거나 끊지 않으며, 철회된
  페이지에서 온 행은 보이지 않는다. 외부 참조 패널은 링크(새 탭 ·
  `noopener`) · 라벨 · 외부 id · (System 타입이 켜져 있으면) System을 보이고 추가·제거하며, 줄마다 같은 참조를 단 다른 항목을 보인다(역조회 — SCR-078 · #221). 철회는 사유(한 줄 · 500자) + 2단계 확인,
  복원은 철회된 상세에서 권한이 있는 사람에게만 보인다. 편집·관계·참조 버튼은 이 기록에 대한 `update` 권한(승격 포함)이 있을 때만 보인다.
  **민감 표시(ADR-021 · #124)**: 표시할 수 있는 타입(페이지 · 작업)의 민감 항목은 머리에 "Sensitive" 배지와 "marked here"(자기 표시)
  또는 "inherited from {가장 가까운 표시된 위 페이지 링크}"를 단다 — 모든 구성원에게. 관리자에게만 Sensitive 패널(설명 · [Mark
  sensitive] / [Remove the mark] — 2단계 확인 · `<타입>.set_sensitive` · `?notice=marked|unmarked`)이 있다. 관리 필드 `sensitive`의
  일반 필드 행(Sensitive: No)은 그리지 않는다.
- **새로 만들기·편집(SCR-102)**: 위젯은 화면 명세대로다. `datetime`은 `datetime-local` 입력을 UTC로 받는다. `when` 조건 필드는
  `console.js`가 조건이 맞지 않을 때 숨기고, 서버는 그때 값을 비워 보낸다. 새 폼은 레지스트리 기본값으로 시작하고 필수 체크박스는 켜진 채
  시작한다. `base_ver` 충돌이면 409로 "Changed by {name} {when} — reload to see the latest" 와 입력값을 그대로 보인다.
- `[미결]` 시각의 마우스오버 절대 시각은 사용자 시간대가 아니라 UTC다 — 보는 이 모델에 시간대가 없다(I-14 프로필과 함께).
- "Updated … by …"는 그 커밋의 상세(SCR-051 `/activity/<seq>`)로 링크한다(I-07).
- `[미결]` [Delete permanently]는 `<타입>.purge`가 `not_available`인 동안(I-23 전) 보이지 않는다.
- `[미결]` 참조 필드 셀렉트와 필터 선택지는 대상 타입마다 앞 100건까지다 — 객체가 많아지면 검색형 위젯이 필요하다.
- 폼은 `managed` 필드(Task `source`)와 고를 대상 타입이 모두 꺼진 참조 필드(Projects 전의 Task `project`)를 보이지 않고, 저장할 때 그 필드를
  보내지 않는다 — 값이 그대로 남는다(I-10).

## §5 Tasks

### SCR-010 Tasks 목록 (`/tasks` · 보드 보기 `/tasks?view=board`)

- **목록 열**: ID · 제목(+ via 칩 · 메모 수) · 상태 · 우선순위 · 담당자 · 마감 · 프로젝트 · 약속 상대 · 출처 · 갱신.
- **필터**: 상태(기본 = Done 제외) · 담당자(Me · Unassigned · 사람별) · 우선순위 · 출처(direct/meeting/ai) · 마감(overdue · this week) ·
  프로젝트 · 약속 있음(`owed_to` 있음) · 할 일 목록(`list` — 쓰이는 이름들) · 철회 포함.
- **정렬**: 기본 우선순위 → 마감 → 갱신 역순.
- **보드 보기**: 4열(Backlog · Ready · In progress · Done — Done은 최근 14일만). 카드 = ID·제목·담당자·우선순위. 이동은 카드의 "Move to…" 메뉴(드래그 없음).
- **일괄 동작**: 행 체크 → Set status · Assign to · Claim(나에게). 일괄은 명령 하나 = 커밋 하나(Undo 한 번에).
- **주 동작**: [New task] → SCR-012. 상단 빠른 추가 한 줄.
- **빈 상태**: "No tasks yet" / "Tasks you and your AI create appear here." / [New task].

### SCR-011 작업 상세 (`/tasks/T-42`)

- SCR-101을 확장한다. 머리: ID · 제목(인라인 편집) · 상태 셀렉트 · 우선순위 · 담당자 · 마감 · 프로젝트 · 약속 상대 · 출처(미팅이면 `from M-7`) · via 칩 · "Updated … by …".
- 필드 줄에 할 일 목록(`list` — 바깥 할 일 목록 이름 · ADR-025 ④)이 한 줄로 보인다. 비면 `—`.
- 본문: 설명(markdown 렌더 · Edit 토글).
- **진행 메모 타임라인**(시간순, 오래된 것 위): 작성자 · via · 시각 · 본문. 하단 입력창 [Add note]. 자기 메모의 "Retract"(사유).
- 연결: 이 작업을 안건으로 가진 미팅 · 관련 결정 · Relations · External refs.
- 동작: Claim · Retract(사유 · 2단계) / Restore(관리자) · (철회됨 · 관리자) Delete permanently · 이 작업의 Activity 보기.

### SCR-012 새 작업 (`/tasks/new`)

필드: 제목(필수) · 설명 · 상태(기본 backlog) · 우선순위(기본 p2) · 담당자 · 마감 · 프로젝트 · 약속 상대 · 할 일 목록(`list` · 100자). 저장 → SCR-011.

### SCR-013 마감일 달력 (`/tasks/calendar` · 주 보기 `/tasks/calendar?view=week`)

- **보기**: 월(기본) · 주. 칸마다 그날 마감인 **미완료** 작업(상태가 `done`이 아니고 철회되지 않음) — 우선순위 배지(p1 강조) · 제목(상세 링크) ·
  담당자(없으면 "Unassigned") · 출처 표지(`ai` · `meeting`일 때) · 마감 지남 배지. 마감일이 없는 작업은 나오지 않는다.
- **마감 지남 묶음**: 오늘 전에 마감인 미완료 작업을 격자 위에 따로 모은다(마감이 오랜 것부터 · 수 표시). 보이는 기간과 상관없이 늘 보이고,
  그 작업은 자기 날짜 칸에도 "Overdue" 배지와 함께 남는다.
- **이동**: Previous · Today · Next(월은 그 달 1일로, 주는 7일씩) · Month / Week 전환. 머리에 기간(월 "November 2026", 주 "시작 – 끝").
- **필터**: 작업 목록과 같은 담당자(Me · Unassigned · 사람별) · 상태(미완료 셋만) · 우선순위. 쿼리 문자열로 들고 다니고 모든 링크(이전 ·
  다음 · 오늘 · 월/주 · List · Board)가 유지한다. 목록(SCR-010)의 보기 전환에 "Calendar"가 있고 목록의 필터 중 달력이 받는 것을 넘긴다.
- **빈 상태**: 그 달(주)에 마감인 작업이 없으면 "No open tasks are due this month." 한 줄 — 격자는 그대로 그린다.

as-built(#220 — `atrium/app/web/task_calendar.py`(날짜 · 링크 순수 함수) · `TaskPages.calendar` · 템플릿 `task_calendar.html` ·
화면 명세 `atrium/core/registry/screens.py` `calendar_screen`):

- **읽기**: 새 읽기 동작 없이 보는 이로서의 `task.list`(경로 `web`)다 — 목록과 같은 `_filter_args`(상태 없음 = 미완료 셋)에 `due`
  범위(`gte` · `lte` = 격자의 첫날 · 끝날)를 더한다. 마감 지남은 `due` `lt` 오늘(+ 같은 필터 · `due` 오름차순)이다. 한 보기는 100건씩
  최대 500건을 읽고, 넘치면 "Showing n of m tasks" 한 줄을 보인다. 민감 작업은 콘솔의 다른 화면과 같은 규칙이다(세션은 늘 읽음).
- **쿼리**: `view` = `month`(기본 · 생략) · `week`, `date` = 기간 안의 아무 날(ISO · 생략 = 오늘 · 틀리거나 1000년 전 · 9998년 뒤면 오늘),
  `assignee` · `status`(미완료 상태가 아니면 버림) · `priority`. 오늘은 서비스 시계의 UTC 날짜(목록의 Overdue와 같음)다.
- **격자**: 주의 첫날은 회사 `week_starts_on`. 월 보기는 1일이 든 주부터 말일이 든 주까지 온전한 주로 채우고, 이웃 달의 날은 흐리게(`cal-out`)
  그 날의 작업도 보인다. 오늘 칸은 `aria-current="date"`. 768px 미만은 날짜 목록이 되고(요일 글자가 보임) 월 보기에서는 작업 없는 날 · 이웃 달
  날을 숨긴다(오늘은 남김). JS 없음(ADR-007).
- **사이드바**: Work 그룹의 Tasks 아래 "Calendar"(아이콘 달력). Tasks 화면이 조립되지 않으면 보이지 않는다.

as-built(I-10 — `atrium/app/web/task_pages.py` · 템플릿 `task_list.html` · `task_detail.html`):

- **얹는 방식**: Tasks는 공통 화면의 라우트를 그대로 쓰고, 목록·상세만 `EntityPages.add_flow`로 자기 화면을 그린다. SCR-012는 공통 SCR-102
  폼이다(레지스트리 기본값 — backlog · p2). 편집·철회·복원·관계·외부 참조 POST도 공통 라우트다. 업무 흐름 POST는 라우트 대장의
  `TASK_ROUTES`이고 각각 동작 하나를 선언한다: `POST /tasks/quick`(`task.create`) · `/tasks/bulk/status`(`task.set_status`) ·
  `/tasks/bulk/assign` · `/tasks/bulk/claim`(`task.assign`) · `/tasks/<id>/status` · `/assign` · `/claim` · `/notes`(`task.add_note`) ·
  `/notes/retract`(`task.retract_note`). 성공하면 `next`(같은 사이트 경로 — 목록·보드의 쿼리 유지) 또는 상세로 303 + `?notice=`, 거절되면 그
  화면을 입력값과 함께 다시 그린다.
- **목록**: 열 = 선택 · ID · 제목(+ 메모 수 · 철회 배지 · via 칩) · 상태 · 우선순위 · 담당자 · 마감(+ `err` "Overdue") · 프로젝트(Projects가
  켜졌을 때만) · 약속 상대 · 출처 · 갱신. 필터 쿼리 = `status`(없으면 Done 제외 · `all` = 전부) · `assignee`(`me` · `none` · P-n) · `priority` ·
  `source` · `due`(`overdue` = 오늘 전이고 미완료 · `this_week` = 회사 `week_starts_on` 기준 이번 주) · `project` · `owed_to`(`any` = 약속 있음 · P-n) · `list`(이름 그대로 —
  선택지는 살아 있는 작업이 쓰는 이름, 앞 100개).
  기본 정렬은 우선순위 → 마감(빈 값 뒤) → 갱신 역순.
- **보드**: `?view=board`(목록 링크·필터·검색이 유지하는 `sticky` 매개변수). 열마다 최대 100장, 넘치면 "n more — use the list". Done 열은
  `updated_at`이 14일 안인 완료 작업이다(완료로 바꾼 시각이 아니라 마지막 갱신 — 완료 뒤 고치면 다시 14일). "Move to…"는 `<details>` 안의
  상태 버튼(POST, JS 없음)이고 보드로 돌아온다. 768px 미만 1열 · 1024px 미만 2열.
- **일괄**: 행 체크박스는 `form="bulk"`로 일괄 폼에 속하고, 버튼마다 `formaction`으로 자기 라우트에 보낸다. 고른 게 없으면 거절 문구.
- **상세(SCR-011)**: 머리 아래 상태 셀렉트 · 담당자 셀렉트 · [Claim](내가 담당이 아닐 때) · Overdue 배지 · 출처(미팅이면 `from M-7`) ·
  설명 · 나머지 필드 · 진행 메모(오래된 것 위 · 작성자 · via 칩 · 시각 · 철회된 메모는 취소선 + 사유) · [Add note] · Relations · External refs ·
  Retract/Restore(공통). 메모의 Retract는 작성자 본인(관리자는 모두)에게만 보이고 사유 + 2단계 확인이다.
- `[미결]` 제목 인라인 편집 · 설명 markdown 렌더 · 이 작업의 Activity 링크(Activity의 대상 필터)는 아직 없다 — 제목은 Edit, 설명은 줄바꿈을
  지킨 글자로 보인다. "Updated … by …"가 마지막 커밋으로 간다.
- `[미결]` "이 작업을 안건으로 가진 미팅 · 관련 결정" 연결 구역은 Meetings(I-13)·Decisions(I-12)와 함께 온다.

## §6 Meetings

### SCR-020 Meetings 목록 (`/meetings`)

- 두 구역: **Upcoming**(planned, 가까운 순) · **Past**(held/cancelled, 최근 순 · 페이지).
- 열: ID · 제목 · 일시 · 참석자(외부 참석자는 소속 표시) · 관련 대상 · 안건 수 · 결과 기록 여부(`held`인데 결과 없음 = `warn` "Outcome missing").
- 필터: 기간 · 상태 · 참석자.
- 주 동작: [New meeting]. 빈 상태: "No meetings yet" / "Plan a meeting and pick its agenda from the backlog." / [New meeting].

### SCR-021 미팅 상세 (`/meetings/M-7`)

미팅의 생애를 한 화면에서 순서대로:

1. **Details**: 제목 · 일시 · 길이 · 참석자(팀원 + 연락처 — [Add attendee]는 People 검색, 없으면 그 자리에서 연락처 만들기) · 관련 대상 ·
   상태(Mark as held · Cancel 2단계).
2. **Agenda** (상한 표시 "2 / 3"): 안건 = 작업 카드(ID · 제목 · 상태 · 담당자) · 순서 위/아래 · Remove from agenda · Discussed 체크.
   [Add from backlog] → **안건 고르기 패널**: `backlog`·`ready` 작업 목록(우선순위순, 검색) — 상한에 닿으면 추가 버튼 비활성 +
   "Agenda limit is 3 — remove one first". 백로그에 없는 주제는 패널의 [Create task] 한 줄(→ backlog에 만들고 바로 안건에 추가).
3. **Notes**: markdown 편집기(텍스트영역) · Save는 리비전을 쌓음 · "Revision 3 · 10m ago by Dana" · [History] → 리비전 목록과 선택 판 보기.
4. **Outcome** (held 뒤 강조): 결과 3줄 입력(줄당 200자) · **Follow-ups**: 새 작업 행 추가(제목 · 담당자 · 우선순위 · 약속 상대) · 새 결정 행
   추가(제목 · 내용 · 상태 proposed/decided) · 새 사실 행 추가(대상 · 문장 — 4단계 뒤) · [Record outcome] → 한 커밋에 결과 + 작업 + 결정 + 사실(출처 = 이 미팅).
5. **Linked**: 이 미팅에서 나온 작업·결정·사실 목록(현재 상태 배지).

### SCR-022 새 미팅 (`/meetings/new`)

필드: 제목 · 일시 · 길이 · 참석자(기본 팀원 전원) · 관련 대상 · 상태(`planned` 기본 · 지난 미팅을 옮길 때 `held`) · 노트(선택 — 첫 리비전).
저장 → SCR-021(`planned`이면 안건 고르기 패널을 연 상태). 지난 일시 · `held` · 노트를 함께 넣으면 한 커밋이다(REQ-044).

## §7 Decisions

### SCR-030 Decisions 목록 (`/decisions`)

- 탭 대신 필터 칩 프리셋: **Not executed**(기본 — decided ∧ ¬executed) · All · Proposed · Executed · Withdrawn/Superseded.
- 열: ID · 제목 · 상태 · 실행(Executed 날짜 / Not executed) · 책임자 · 출처 미팅 · 결정일.
- 주 동작: [New decision]. 빈 상태: "No decisions recorded" / "Record what the team decided — and later, whether it was done." / [New decision].

### SCR-031 결정 상세 (`/decisions/D-15`)

- 머리: 상태 배지 · 실행 배지 · 책임자 · 출처 미팅 · via.
- 본문: Context · Decision(markdown).
- 동작: (proposed) Edit · **Decide** · Withdraw — (decided) **Mark executed**(메모 선택) · Unmark · Supersede(→ 새 결정 선택 또는 생성) — Retract.
- AI가 제안한 결정(via 칩)은 사람이 Decide를 눌러야 `decided`가 된다(REQ-052). Decide·Withdraw·Supersede 버튼은 콘솔에만 있다.

### SCR-032 새 결정 (`/decisions/new`)

필드: 제목 · Context · Decision · 상태(proposed/decided) · 책임자 · 출처 미팅(선택).

## §8 사람 — People

People은 공통 화면(§4)을 쓰고, 아래의 상세 구성으로 확장한다. 회사용 타입(Organizations · Business lines · Engagements · Projects · Finance)의
화면 명세는 이 문서의 범위가 아니다(ADR-017 ⑥).

| SCR | 화면 | 경로 | 상세 화면의 구성(SCR-101 위에 더하는 것) |
|---|---|---|---|
| SCR-071 | People | `/people` · `/people/P-n` | 구분 배지(Member · Contact) · 소속 조직(확장 타입이 켜졌을 때) · 연락처 · **Facts**(선호 먼저) · 참석한 미팅 · 약속한 작업. 팀원이면 역할·상태(편집은 Settings › Users). 연락처의 [Invite as member](관리자 — 초대 링크) |

## §9 지식 — 사실 메모 · 페이지 · 시스템 · 링크

| SCR | 화면 | 경로 | 구성 |
|---|---|---|---|
| SCR-075 | Facts | `/facts` · `/facts/K-n` | 목록 열: 대상 · 문장 · 종류 · 출처 · 유효 기한 · via · 기록 시각. 필터: 대상 타입 · 대상 · 종류 · 만료 포함 · 대체됨 포함. 상세: [Supersede](새 문장 → 한 커밋) · 대체 이력(이전 → 다음). **Facts 패널**(대상 타입의 SCR-101 안): 유효한 Fact만 · 종류별 · [Add fact] · 만료 Fact는 회색 "Expired". 안내(작게): "One sentence. Link the source; do not paste it." (REQ-100) |
| SCR-076 | Systems | `/systems` · `/systems/S-n` | 종류 배지 · 주소 · 책임자 · 정본 범위 · 접근 안내 · 상태 · **Service tokens**(관리자만 — New token → 이름 · 타입 목록 · 범위 · 만료(필수, ≤1년) → 원문 1회 표시 · 마지막 사용 · Revoke). [Retire]는 2단계 · 토큰 즉시 무효 안내 |
| SCR-077 | Pages | `/pages` · `/pages/W-n` · `/pages/W-n/edit` · `/pages/W-n/history` | 목록: 종류 배지 · 제목(+ 아래 한 줄 요약) · 관련 대상 · 갱신, 종류 필터 · "최상위만" 필터(`?parent=top`). 상세: 빵부스러기(Pages › 최상위 조상 › … › 부모) · 종류 배지 · 요약 · markdown 렌더(맨 `W-n` · `T-n`은 그 상세로 링크 — 코드 · 펜스 · 이미 링크인 글 · 다른 호스트 URL 안은 그대로 — `base_url`과 같은 호스트의 URL은 사이트 경로처럼 언급 · 링크가 되고 그 링크는 새 창이 아니다, #66 · #67. 이스케이프한 `W\-n`은 `W-n` 글자로만 그린다 — 링크 · 언급이 아니다, #101. 펜스 판정은 언급 · lint와 같은 `atrium/core/domain/sections.py` `fence_blocks` — 인용 안 펜스와 4칸 들여쓴 펜스는 글이다) · Relations(관련 대상 · 상위 페이지 · 하위 페이지 — 제목순, 필드가 정하므로 손으로 잇거나 끊지 않음 · "Mentioned in" — 이 페이지를 본문에서 가리키는 페이지, 철회된 것 제외, #66) · "Revision 4 · 1d ago by Dana". 편집: 종류 · 요약 · 상위 페이지(선택 목록 — 비우면 최상위) · 텍스트영역 · Save = 새 리비전(본문이 바뀔 때). 관리자가 고른 상위 페이지가 이 페이지를 민감 하위 나무 안으로 · 밖으로 옮기면 저장하지 않고 경고와 [Move anyway]로 한 번 더 묻는다(#124 — 팀원의 그런 이동은 서비스가 거절한다). 이력: 리비전 목록 · 선택 판 보기 (#65) |
| SCR-078 | Links | `/links` | 모든 외부 참조를 호스트별로(`drive.google.com` · `github.com` …). 줄마다 라벨(없으면 링크 · 외부 id) — 새 탭 링크 · 외부 id · 그 참조를 단 항목(제목 링크 · 종류 · 민감이면 "Sensitive" 배지 · 20개 넘으면 "and N more"). 거름: 호스트 · 라벨 일부 · 외부 id 시작(`gdrive:`) — 함께 걸린다. 상세 화면의 외부 참조 줄마다 "Also on n other items: …"(역조회, #221) |

as-built(I-21 — `atrium/app/web/page_pages.py` · `markdown.py` · 템플릿 `page_list.html` · `page_detail.html` · `page_history.html`):

- **얹는 방식**: Pages는 Page 타입이 켜졌을 때만 조립된다(`atrium/app/wiring.py`). 새 페이지(SCR-102 공통 폼) · 철회 · 복원 · 관계 · 외부 참조는
  공통 라우트이고, 목록·상세는 `EntityPages.add_flow`로 그린다. 라우트 대장 `PAGE_ROUTES`: `GET·POST /pages/<id>/edit`(`page.revise` — 공통
  SCR-102 폼에 제목 · 본문 · 종류(선택 상자, "—" = 미분류) · 요약(한 줄 ≤200자), `base_ver`가 다르면 409와 입력 유지 · 거절되면 400과 입력
  유지) · `GET /pages/<id>/history`. 꺼져 있으면 둘 다 404. 새 페이지 폼도 종류 · 요약을 받는다.
- **목록**: 열 = 종류(배지, 없으면 "—") · 제목(+ 철회 배지 · via 칩, 아래에 요약 한 줄 — 없으면 흐린 "No summary") · 관련 대상(`about`
  링크들) · 갱신(상대 시각). 정렬은 제목 · 갱신. `sort` 없이 열면 갱신 역순(최근에 쓰거나 고친 것 먼저 — 갱신 머리가 현재 정렬 ↓로 보이고, 누르면
  오름차순, 제목을 누르면 제목순)이다(#154). 이 기본은 이 화면만의 것이라 URL에 붙지 않고, 레지스트리 `[list] sort = "title"`이 정하는 하위 페이지 순서 ·
  `list` 도구의 기본 순서는 그대로 제목순이다. 필터 = 종류(7종, `?kind=`). 검색창은 제목 · 요약 · 최신 본문을 찾는다(한국어 부분 일치 ·
  1~2글자 — ADR-014). 검색 결과는 정렬 열을 고르지 않으면 관련도순(제목 > 요약 > 본문)이다. 페이지 id(`W-97`)를 찾으면 그 페이지가 첫 행이고 그 id를 언급한 페이지들이 뒤따른다(#115).
- **상세**: 머리 배지 = 종류 · 제목 아래 요약(없으면 흐린 "No summary") · "Revision n · … by …"(+ via 칩) → 이력 링크 · 본문 마크다운 렌더(`#` = `<h2>` — 제목 아래 한 단계 · 문단(줄바꿈 = `<br>`) · 목록 ·
  인용 · 코드 블록 · 구분선 · `|` 표(GitHub식 — 머리 행 · `---` 구분 행(`:`로 정렬) · 본문 행, 셀 수가 모자라면 채우고 넘치면 버림, `\|` = 글자 `|`,
  셀 안 인라인 표기 · 참조 링크는 다른 글과 같다 · 넓은 표는 자기 상자 안에서 가로 스크롤, #116) · 굵게 · 기울임 · 코드 · 링크(`http(s):` · `mailto:` · 같은 사이트 경로만)). 입력한 HTML은 모두 글자로 보인다. 저장
  성공 알림 `?notice=revised`. 관계 구역에 나가는 `about`과 들어오는 "Pages about it"이 보인다.
- **이력**: 리비전 목록(최신 먼저 · Latest 배지 · 시각 · 작성자 · via 칩) · `?rev=n`이면 그 판의 제목·본문 렌더. 없는 리비전은 404. 되돌리기는
  이전 본문을 다시 저장하거나 Activity의 Undo(리비전 하나가 더 쌓인다)다.
- `[미결]` 편집 미리보기 · 두 리비전 비교(diff)는 없다.

as-built(#221 — `atrium/app/web/link_pages.py` · 템플릿 `links.html` · 읽기 `atrium/core/service/ref_reads.py`):

- **읽기**: 화면은 `external_ref.list`(read · member · MCP 도구 `list_external_refs` — #222) 한 번을 보는 이로서(`via=web`) 읽는다 — 권한 · 민감 표시가 다른
  화면과 같고, 서버는 링크를 열지 않는다(REQ-012 · REQ-014 그대로). 한 참조 = 같은 System의 같은 `ext_id`인 행들(링크를 달리 적어도 —
  `atrium/core/domain/external_refs.py`), `ext_id`가 없으면 같은 `url`. 살아 있는 행 · 철회되지 않은 · 켜진 타입의 항목만 센다. 민감
  읽기가 꺼진 연결이면 민감 항목에 단 행은 질의에서 빠진다(ADR-021 ⑧ — `total` · `hosts`에도 없다). 사람 경로에서는 민감 항목이 보이고
  "Sensitive" 배지를 단다. 마이그레이션 · 색인 추가는 없다.
- **목록**: 호스트 이름순(링크 없는 참조는 맨 뒤 "No link"), 그 안은 이름(라벨 → 링크 → 외부 id, 대소문자 무시)순. 한 화면 50개 · 이전/다음.
  쿼리: `host` · `label` · `prefix`(필터 폼 — GET, 칩의 ×가 하나씩 뺀다) · `ext_id` · `url`(정확히 — 상세 화면의 "See all"이 쓴다) · `page`.
  호스트 선택지는 다른 거름이 남기는 참조의 호스트와 그 수다. 비면 "No external links yet", 거름 결과가 비면 "No matches — Clear filters".
- **상세의 역조회**: 외부 참조가 있는 상세 화면은 `external_ref.list(object=<id>)`를 한 번 더 읽어 줄마다 같은 참조를 단 다른 항목을
  "Also on n other items:" 뒤에 5개까지 링크하고, 넘치면 "See all"(`/links?ext_id=…` 또는 `?url=…`)을 단다. 다른 항목이 없으면 줄이 없다.
- 사이드바: Knowledge 그룹 끝(서비스와 함께 조립될 때만 — 라우트 대장 `LINKS_ROUTES`, `session`).

## §10 Activity · Settings · 인증

### SCR-050 Activity (`/activity`) · SCR-051 커밋 상세 (`/activity/1042`)

- 행 = 커밋: 시각 · 행위자(사람 또는 System) · via 칩(web/AI 클라이언트/System/cli/system) · 요약 문장("Dana moved T-42 Ready → In progress") ·
  대상 링크 · [Undo].
- 필터: 사람 · System · 경로(Web · AI · Service · System) · 대상 타입 · 기간.
- Undo: 되돌릴 수 있고 권한이 있으면 버튼(2단계). 막히면 회색 + 이유 툴팁("T-42 changed after this").
- SCR-051 커밋 상세: 이벤트별 전·후 값 표 · 명령 id · undo 관계 · 영구 삭제된 대상은 값 대신 "Content removed".
- 빈 상태: "Nothing has happened yet".

as-built(I-07 — `atrium/app/web/activity_pages.py` · `templates/activity.html` · `activity_commit.html` · `_activity.html`):

- 목록은 공용 목록 매크로(50건 · 결과 수 · 필터 칩 · 쪽)를 쓰고 "Include retracted" 토글은 끈다(`retracted_toggle=false`). 정렬은 최신순 고정.
  검색창(`q`)은 요약 문장의 인자(제목 · 사유 등)를 부분 일치로 찾는다.
- 필터 4개: **Who**(`actor` — 팀원과, System 타입이 켜져 있으면 System을 한 선택에) · **Path**(`path` — Web · AI · Service · CLI · System.
  AI = `via=mcp`이고 행위자가 팀원, Service = `via=mcp`이고 행위자가 System, 문서의 4종에 CLI를 더했다) · **Type**(`type` — 켜진 타입, 그
  타입 객체에 이벤트가 있는 커밋) · **Period**(`period` — 최근 24시간 · 7일 · 30일). 서비스 읽기 `activity.list`가 `actor` · `actor_kind` ·
  `via` · `target` · `type` · `since` · `until` · `after` · `query`와 `cursor`(오프셋) 또는 `before`(seq)를 받고 `total`을 돌려준다.
- 요약 문장은 커밋에 저장된 메시지 키(`activity.<이벤트 종류>`)와 인자다. 카탈로그에 그 키가 없으면 동사별 일반 키(`activity.created` ·
  `updated` · `retracted` · `restored` · `purged`)로, 그것도 아니면 `activity.fallback`으로 떨어진다(템플릿 함수 `say` · `Phrase`). 타입
  이름 · 필드 이름 · 관계 이름은 카탈로그에서, 행위자 · 객체 이름은 데이터 그대로 넣는다. 타입 고유 이벤트(`task.status_changed` 등)는 그
  타입의 이슈가 키를 더한다.
- 경로 칩: Web · CLI · System은 라벨, AI는 `via <클라이언트 이름>`(이름이 없으면 `via AI`), Service는 `via <System 이름>`.
- Undo: 실행될 때만 2단계 버튼(`POST /activity/<seq>/undo` — 동작 `commit.undo`, 돌아갈 곳 `next`). 막히면 회색 버튼에 이유 툴팁 —
  "{대상} changed after this" · "already undone (#n)" · 권한 없음. `write` 등급이 아닌 커밋(사람 등급 · Undo 자신 · bootstrap)은 버튼이
  없다. 거절되면 커밋 상세를 거절 문구와 함께 다시 그린다(409 · 403). 되돌린 커밋에는 "Undone" 배지가 붙는다.
- SCR-051: 요약 문장 · 시각 · 행위자 · 경로 · 동작 id · 명령 id(`cmd`) · Undoes/Undone by 링크 · 이벤트마다 종류 · 대상 · 적용 뒤 버전 ·
  필드별 Before/After 표(필드 이름은 그 타입의 라벨, 공통 열·관계 값은 이름 그대로). 영구 삭제로 가린 이벤트(`{"purged": true}`)는
  "Content removed"(I-23이 만든다).
- 서비스 읽기 `activity.get`(read · 콘솔 전용 — MCP 도구 없음)이 커밋 하나를 이벤트와 `undone_by`와 함께 돌려준다.

### Settings (그룹)

| SCR | 경로 | 누구 | 구성 |
|---|---|---|---|
| SCR-060 Profile | `/settings/profile` | 본인 | 이름 · 언어 · 시간대 · 테마 · 비밀번호 변경 · 내 세션 목록과 끊기 · Sign out |
| SCR-061 Connections | `/settings/connections` | 본인 | **MCP 연결 안내**(서버 주소 복사 · Claude Code 연결 명령 예시 · OAuth를 켰으면 Claude 앱/ChatGPT 연결 3단계 · 개인 브레인을 함께 쓸 때의 안내) · **AI 루틴 예시**(정해진 시간에 메일·캘린더를 읽고 약속은 작업으로, 사람에 대한 사실은 Fact로 쓰게 하는 지시문 — 복사 버튼 · "원문은 넣지 말 것" 포함) · 개인 액세스 토큰(New token → 이름·범위·만료 → 원문 1회 표시 · 마지막 사용 · Revoke) · (OAuth를 켰으면) 내 OAuth 연결 목록(클라이언트 · 마지막 사용 · Revoke) |
| SCR-062 Users | `/settings/users` | admin | 팀원 목록(이름 · 이메일 · 역할 · 상태 · 마지막 접속) · Add member → 초대 링크 생성(복사 · 72시간) · 역할 변경 · Deactivate/Reactivate · 비밀번호 재설정 링크 |
| SCR-063 Company | `/settings/company` | admin | 설정 패키지의 현재 값 읽기 전용 표(켠 타입 포함) + "To change, edit `config/atrium.toml` and restart" |
| SCR-064 System | `/settings/system` | admin | 상태 점검: 버전 · 실행 형태(소스 / 이미지 태그) · 가동 시간 · 스키마 버전 · 커밋 수 · DB 크기 · 디스크 여유 · 메모리 · 마지막 백업(슬롯별 시각·크기) · 마지막 오프사이트 확인(#89) · [Back up now] · 각 항목 ok/warn/err |
| SCR-065 Skins | `/settings/skins` | admin | 설치된 스킨 목록(이름 · 버전 · 읽기 계약 버전 · 테마 대비 검사 결과) · 현재 Home 스킨 표시 + "To change, set `[skins] home` and restart" |

빈 상태: Connections — "No AI connected yet" + 연결 안내 펼침.

`[미결]` as-built(#89): SCR-064는 **백업 줄만** 있다 — `Last backup`(마지막 슬롯 시각 · 26시간 안이면 OK, 아니면 Error) ·
`Last off-site check`(마지막 통과한 `rclone check` 시각 · 원격, 실패면 오류 코드와 고정 설명 — 경로 없음 · OK/Warning/Error/Off — 판단은 RUNBOOK §5 오프사이트 복사). 관리자만 보고(팀원 403 ·
사이드바 항목 없음), 데이터 폴더 없이 조립한 콘솔에는 화면이 없다. 나머지 항목과 [Back up now]는 I-14.

`[미결]` as-built(#124): SCR-061은 **연결 목록과 민감 읽기 스위치만** 있다(`atrium/app/web/connection_pages.py`). 개인 토큰(`pat-<n>`)과
OAuth 연결(`oauth-<n>`) — 폐기된 것 제외 — 을 이름(클라이언트) · 키 · 종류 · (관리자에게만) 주인 · 접근 범위 · 만든 때 · 마지막 사용 ·
민감 읽기로 보인다. 팀원은 자기 연결만 읽기 전용으로(상태 배지), 관리자는 모든 연결을 보고 연결마다 [Off · 1 hour · On] 버튼(현재 값
`aria-pressed`, On은 2단계 확인)으로 바꾼다 — 1시간이면 "until {UTC 시각}". 만료된 토큰은 "Expired" 배지에 버튼이 없다. 바꾸면
`connection.set_sensitive_read` 커밋(Activity: "Alex Admin let Claude Code (pat-1) read sensitive items until …")과 303
`?notice=switched#<키>`이고, 팀원의 POST는 403이다. 안내 두 줄: 토큰 하나를 여러 세션이 함께 쓰면 켠 동안 모두 읽는다 · 토큰 발급 ·
폐기는 아직 `atrimem token`. 좁은 화면에서는 표가 카드로 바뀐다. 연결 안내 · AI 루틴 예시 · New token · Revoke는 I-14.

as-built(ADR-023): 작업 피드 토큰(범위 `feed`)도 같은 목록에 보인다 — 접근 칸은 "Task feed only"이고 그 아래에 토큰 행에 저장된 거름 네
줄(담당 "Assigned to the owner or nobody" · "Assigned to the owner" · "Anyone's tasks", 우선순위 "Priorities: p1, p2" 또는 "All
priorities", 에이전트 우편 "Agent mail left out" · "included" · "only", 제목 "Titles shown" · "Titles masked")을 보인다. 피드 토큰에는
민감 읽기 스위치가 없다 — 관리자에게도 버튼 대신 "Never — feeds leave sensitive tasks out" 배지이고, 스위치 POST는 404(커밋 없음)다.
마지막 사용 시각은 다른 토큰과 같다(피드가 새었는지 보는 자리). 안내 한 줄이 더해진다: 피드 토큰은 달력 앱이 구독하는 주소이고
`atrimem token create --scope feed`로 만들며, 거름은 만들 때 정해지므로 다른 거름은 토큰을 하나 더 만든다. 발급 · 폐기는 다른 토큰처럼
CLI다(주소는 발급 때 한 번만 보인다).

### SCR-095 Docs — 프로젝트 문서 읽기 (`/docs/index` · `/docs/derived/` · `/docs/official/<이름>.md` · `/docs/decisions/<이름>.md`)

설정 `[docs] enabled = true`일 때만 있는 화면이다(기본 꺼짐 — 고객 설치에는 이 프로젝트의 문서가 보이지 않는다, REQ-087). 꺼져 있으면 아래
경로가 모두 404이고 사이드바에 Docs가 없다. 켜져 있어도 로그인한 팀원만 본다(로그인 전 401 → [Sign in]). 서버 코드 체크아웃의 `docs/`
세 폴더만 읽고, 편집 · 검색은 없다. wheel로 설치한 서버에는 `docs/`가 없으므로 켜도 꺼진 것과 같다(404 · 사이드바에 없음 — 시작 때 경고, #145).

- **문서 목록**(`/docs/index` — 사이드바 Docs · `/docs`는 303 `/docs/index#docs-dashboard`): 대시보드 페이지 · 정본 문서(`docs/official/*.md`) ·
  결정 기록(`docs/decisions/*.md`) 목록. 대시보드 행 = 페이지의 `<title>` + 파일 이름(`docs/derived/*.html` 중 허브 `index.html` 제외),
  정본 · 결정 행 = 첫 `# ` 제목 + 파일 이름. `/docs/…` 아래 어디서든 Docs 항목이 활성이다.
- **대시보드 페이지**(`/docs/derived/<파일>`): `docs/derived/`의 페이지 · `assets/`(html · css · svg · png)를 내용 그대로, 그러나 **비활성으로**
  보낸다(#198) — 저장소 문서에 들어온 스크립트가 콘솔 origin에서 돌지 않게 한다. 응답 CSP는 `script-src 'none'` · `form-action 'none'` ·
  `frame-ancestors 'none'` · `sandbox allow-same-origin`이다(`security.py` `DOCS_INERT_POLICY`). `allow-same-origin`은 스타일시트 요청에
  세션 쿠키가 실리게 하려고 남긴다 — 빼면 페이지가 불투명 origin이 되어 SameSite 쿠키가 빠지고 스타일이 401이 된다. `allow-scripts`가 없으니
  그 origin을 쓸 코드가 없다. `.js`는 보내지 않는다(404). 스크립트 허브(`/docs/derived/` · `index.html` — `file://` 전용)는 303
  `/docs/index#docs-dashboard`다. 페이지는 OS 설정의 테마를 따른다(허브의 테마 전환은 `file://`에서만). 페이지 안 정본 문서 링크
  (`../official/X.md`)는 콘솔의 읽기 화면으로 이어진다.
- **문서 읽기**(`/docs/official/<이름>.md` · `/docs/decisions/<이름>.md`): 셸 안에서 읽기 전용으로 그린다 — 머리 = 첫 `# ` 제목 · 파일 경로 ·
  "Read only", 본문 = 페이지 본문 렌더(`markdown.py` — `|` 표 포함, #116)에 줄바꿈 이음과 문서 폴더 안 상대 링크를 더한 것(`docs.py`). 위 줄에 Docs · Dashboard(목록의 대시보드 절) 링크.
- **경로 규칙**(`atrium/app/web/docs.py`): 세 폴더 밖은 보내지 않는다 — 빈 · `.` · `..` · 숨김(`.이름`) · `drafts` 조각, 백슬래시 · NUL, 허용 밖
  확장자(대시보드 html · css · svg · png / 정본 md), 심볼릭 링크(파일 · 가는 길의 폴더), 실제 경로가 폴더 밖이면 모두 404.

### SCR-096 Quick note — 한 칸 메모 (`/capture`)

설정 `[capture] inbox`가 있을 때만 있는 화면이다(ADR-022 Amendment · REQ-113 · #134). 휴대폰 홈 화면 아이콘으로 열어 "누르면 바로 적기"를
맡는다 — 셸(사이드바 · 상단 바) 밖 단독 화면이고 맨 앞이 입력 칸이다.

```
┌──────────────────────────────┐
│ [E] Quick note        [Save] │
│ Saved W-12                   │  ← 결과 한 줄(없으면 자리도 없음)
│ ┌──────────────────────────┐ │
│ │ Type or dictate a note…  │ │  ← 화면 나머지를 채우는 칸, 커서가 들어가 있다
│ │                          │ │
│ └──────────────────────────┘ │
│ ⌘/Ctrl + Enter saves. …      │
│        Open the console      │
└──────────────────────────────┘
```

- **여는 길**: 로그인한 팀원만. 로그인 전이면 303 `/login?next=%2Fcapture` → 로그인 뒤 이 화면으로 돌아온다. 설정이 없으면 404(로그인 전에는
  다른 없는 경로처럼 401). Pages 목록(SCR-077) 머리 아래 한 줄 "Quick note →"가 이 화면으로 간다(설정이 있을 때만).
- **첫 그림이 서버를 기다리지 않는다**: 서버가 그린 HTML + `tokens.css` · `app.css` + `defer` 스크립트 `capture.js`뿐이고, 칸이 쓸 수 있게 될
  때까지 다른 요청을 하지 않는다. 데이터 읽기는 없다. 저장 버튼은 위에 있어 화면 키보드에 가리지 않는다. 글자 17px(iOS가 확대하지 않는 크기).
- **넓은 화면(768px 이상)**: 칸 높이를 60vh로 묶고, 폼을 위에서 조금 내린(10vh, 최소 48px) 카드(`--surface` 위 테두리·그림자, 바탕 `--bg`)로
  보인다 — 창 높이만큼 빈 칸이 늘어나지 않는다(#137). 휴대폰 배치는 위 그림 그대로다.
- **저장**: `capture.js`가 `POST /capture`에 JSON `{"text", "source": "web"}` + `X-CSRF-Token`(화면에 그린 세션 CSRF) + `Idempotency-Key`를
  보낸다. 키는 메모마다 새로 만들되, 같은 글을 다시 보내면(답을 못 받은 뒤 · 다시 연 뒤에도) 같은 키를 써서 두 번 저장되지 않는다. 성공하면
  칸을 비우고 "Saved W-<n>"(그 페이지 링크 — 답의 `url`에서 경로만)을 보인다. 저장하는 동안 버튼은 "Saving…"이고 눌리지 않는다.
- **적는 중인 글**: 입력할 때마다(그리고 화면이 가려질 때) 브라우저 `localStorage`에 둔다. 다시 열면 칸에 되살리고 커서를 끝에 둔다.
  성공한 저장 뒤에만 지운다. 저장소를 못 쓰는 브라우저(사생활 보호 모드 등)에서도 저장은 된다 — 초안만 남지 않는다.
- **거절**: 글은 그대로 두고 이유를 한 줄로 보인다 — 422 `secret_found`("…looks like it holds a password…" — 걸린 종류의 카탈로그 말
  `boundary.<kind>`) · 400 · 422 `invalid`(너무 길거나 맞지 않음) · 429(1분 뒤 다시) · 401 · 403(로그아웃됨 — [Sign in] 링크, 로그인 뒤
  돌아온다) · 연결 실패(기기에 남아 있음) · 그 밖(오류 번호). 말은 모두 카탈로그 `capture.screen.*`이고 화면의 data 속성으로 스크립트에 간다.
- **홈 화면 아이콘**: `static/capture.webmanifest`(`start_url` `/capture` · `scope` `/` — 로그인도 앱 안에서 · `display` `standalone` · 아이콘
  192 · 512 · 512 maskable) + `apple-touch-icon` 180px. 매니페스트에는 색을 적지 않는다(색은 `tokens.css`만 — ADR-007 ④).
- 접근성: 칸의 라벨 "Note"(화면에는 숨김) · 결과 줄은 `role="status"`(읽어 준다) · 라이트 · 다크는 보는 이의 테마 · 375px에서 가로 스크롤 없음.

### 인증 화면 (사이드바 밖)

| SCR | 경로 | 구성 |
|---|---|---|
| SCR-090 Sign in | `/login` | 회사 이름·로고 · 이메일 · 비밀번호 · [Sign in] · 언어 전환 |
| SCR-091 Accept invite | `/invite/<token>` | 이름 확인 · 비밀번호 설정 · 만료면 "Ask your admin for a new link" |
| SCR-092 Authorize app | `/oauth/authorize` | (OAuth를 켰을 때) "Claude wants to access Atrium as Dana" · 범위(read / read+write) · 민감 항목 읽기 꺼짐 한 줄(#124) · [Allow] [Deny] |
| SCR-093 Error | — | 403 · 404 · 409(충돌) · 500 — 홈 링크. as-built(I-04): 셸 밖 단독 화면(사이드바 없음) + 401(로그인 필요)·405. 로그인 전에는 없는 경로도 401로 답해 라우트 목록이 바깥에 보이지 않는다. as-built(I-05): 401의 버튼은 [Sign in](`/login?next=<경로>`) |

as-built(I-05) — SCR-090 · 091:
- 둘 다 셸 밖 단독 화면(`_auth.html`)이고 `Cache-Control: no-store`이고 `<meta name="referrer" content="no-referrer">`로 링크 토큰이 바깥으로 새지 않게 한다.
  회사 이름과 첫 글자 표지를 보이고, 로고 파일(`config/branding/`)은 아직 서빙하지 않는다.
- 언어: 아래 [English · 한국어] 링크가 `?lang=`으로 화면 언어를 바꾼다(폼에 실어 오류 화면에도 유지). 없으면 `Accept-Language` > 회사 기본.
- SCR-090: 오류는 한 문장 "Email or password is incorrect."(401) · 시도 초과 "Too many attempts…"(429). 성공하면 303으로 `next`(같은 사이트
  경로만, `/login` 제외) 또는 Home. 이미 로그인했으면 바로 이동한다. `?notice=password_set`·`signed_out` 안내 한 줄.
- SCR-091: 같은 경로가 초대와 재설정을 함께 맡는다 — 제목이 "Set your password"(첫 비밀번호) / "Choose a new password"(재설정).
  새 비밀번호 + 확인(12자 이상). 맞지 않거나 짧으면 400으로 같은 화면에 오류, 링크는 그대로 쓸 수 있다. 성공하면
  `/login?notice=password_set`. 사용·교체·만료·비활성 팀원이면 410 "This link no longer works … Ask your admin for a new link."
- 사이드바 하단에 [Sign out](`POST /logout` — 세션 결합 CSRF)이 있다. 로그아웃하면 `/login?notice=signed_out`.

as-built(I-09) — SCR-092:
- `[mcp] oauth = true`일 때만 있다. SDK의 `/authorize`가 `/oauth/authorize?request=<일회용 id>`로 보낸다(10분 · 한 번 답한다). 셸 밖 단독 화면(`_auth.html`)이고
  로그인 세션이 필요하다 — 로그인 전이면 401 화면의 [Sign in]이 요청 id를 담은 `next`로 돌아온다. 화면 언어는 팀원의 설정을 따르므로 언어 링크가 없다.
- 문장: "{클라이언트} wants to access {회사} as {팀원}." · 경고 "Only allow this if you just started connecting {클라이언트} yourself. If you did
  not, choose Deny." · "Registered {상대 시각}"(클라이언트 등록 시각 — 방금 등록된 클라이언트는 직접 시작한 연결이라는 단서, issue #32) · 접근 범위 라디오(Read only — search and read / Read and write — also create and update) —
  클라이언트가 `read`만 요청했으면 쓰기는 나오지 않고, 기본 선택은 Read only다 · "The app acts as you and never goes beyond your role…" ·
  "After you answer, you go back to {호스트}."(리디렉션 주소의 호스트) · "Sensitive items: off. An admin can turn them on for this
  connection in Settings › Connections."(새 연결은 늘 끔 — ADR-021 · #124) · [Allow] [Deny].
- 답은 세션 결합 CSRF를 검사하고 303으로 클라이언트의 리디렉션 주소에 돌아간다(허용 = `code` · 거부 = `error=access_denied`, 둘 다 `state` · `iss`).
  이미 답했거나 만료된 요청은 410 "This request no longer works".
- 시작한 브라우저 확인: `/authorize`가 302와 함께 요청별 쿠키를 심고, 그 쿠키가 없는 브라우저(다른 사람이 시작한 링크를 받은 경우)는 화면과 답 모두
  403 "Open this from the app" — "This request was started in another browser…". 요청은 열린 채 남는다(ARCHITECTURE §7). 클라이언트 이름 아래에
  "\"{클라이언트}\" is the name the app gave itself when it registered. Atrium has not verified it."를 보인다.
- 대기 중인 이 화면만 CSP `form-action`에 리디렉션 주소의 origin을 더한다 — 그래야 브라우저가 답의 303을 따라간다(issue #37 · ARCHITECTURE §7).

## §11 MCP 도구 목록 (타입 레지스트리의 투영 — ADR-010 Amendment · ADR-013 ⑤)

도구는 레지스트리(공통 도구)와 동작 카탈로그(이름 붙은 도구)에서 생성한다. 이 표가 정본 목록이며, 레지스트리·카탈로그와 다르면
함께 고친다.
- 공통 도구는 `type` 인자를 받는다(`task` · `meeting` · `organization` …). 꺼진 타입은 거절하고, 호출된 타입·동작이 `human`이면 거절한다.
  입력 스키마의 `type` 값 목록에는 그 동작이 human이 아닌 켜진 타입만 있고, 값 하나가 동작을 human으로 올리면(Person `kind=member`)
  `create` 스키마에서 그 값과 그 값일 때만 쓰는 필드를 뺀다(`atrium/core/registry/mcp.py`).
- 쓰기 도구는 `idempotency_key`(선택)를, 편집 도구는 `base_ver`(선택)를 받는다.
- 결과에는 항상 대상 id와 콘솔 URL이 있다. `get`은 그 객체의 관계와 유효한 Fact를 함께 돌려준다(REQ-102).
- 연결 때 서버는 설정 `[mcp] instructions`의 범위 안내를 주고, 그 뒤에 모든 연결에 같은 일반 문장 하나 — 일부 항목은 이 연결에서
  보이지 않을 수 있고, 필요하면 콘솔에서 보거나 관리자에게 연결 설정을 바꿔 달라고 하라 — 를 붙인다(ADR-021 ⑧ · #122). 민감 읽기가
  꺼진 연결에는 민감 항목이 없는 것과 같다(`get` `not_found` · `list` · `search` · 링크와 그 개수 · `list_activity`에서 빠짐 — 닿은
  커밋은 통째로). 그 연결도 민감 부모 아래 `create`(페이지)와 민감 페이지 `append_page`는 할 수 있고, 답은 `id` · `commit` · `ver` ·
  `url`뿐이다(`base_ver`는 보지 않음). 민감 항목에 대한 다른 쓰기는 없는 id와 같은 답이다(#123).
- as-built(I-08 — `atrium/app/mcp/tools.py`): `search`의 `type`은 선택이다(없으면 AI가 찾을 수 있는 모든 타입). 목록 도구(`search` · `list` ·
  `list_activity` · `list_external_refs`)는 `limit` 기본 20 · 최대 100이고 다음 쪽은 `next_cursor`를 `cursor`로 넘긴다. `list_activity`는 `actor` · `via` · `target` · `since` · `until`로
  거른다(요약 · `detail` — 아래 #183). 쓰기 결과는 `id` · `commit` · `ver` · `url` · `replayed` · `undo`(Activity 안내)이고, `idempotency_key`는 토큰 주인별로 구분된다.
  거절은 `isError`와 `{error, message, fields?}`(영어 카탈로그 문장)다. `get`의 긴 글은 8,000자에서 자르고 `truncated`에 필드 이름을 적는다.
  도구 설명은 카탈로그 키 `mcp.tools.<도구>`다. 토큰 범위가 `read`면 쓰기 도구는 `out_of_scope`로 거절된다.
- as-built(I-21 · #43): `revise_page`(`id` · `title`? · `body`? · `kind`? · `summary`? — 하나 이상 · `base_ver`?)는 `page.revise`다. 새 본문은
  다음 리비전이 된다. `kind` · `summary`는 null로 비운다(null 제목·본문은 무시). 공통 `create` · `update`(page)도 `kind` · `summary`를 받고
  (스키마는 레지스트리), `create`·`revise_page` 도구 설명이 종류·요약을 채우라고 안내한다. `get`(page)은 필드에 `kind` · `summary`, 그리고
  `revision`(최신 리비전 정보)과 `revision_count`를 더하고, 본문은 다른 긴 글처럼 8,000자에서 자르지만 `search`는 요약과 최신 본문 전체를
  찾는다. `search`의 페이지 항목은 `kind` · `summary`를 싣고, `list`(page)는 `filters: {kind: ...}`(null = 미분류)로 거른다. 리비전 목록·이전
  판 본문을 읽는 도구는 없다(콘솔 이력 화면).
- as-built(#65): `revise_page`와 공통 `create` · `update`(page)는 `parent`(W-n · null = 최상위)도 받는다. `get`(page)은 `path`(조상들의
  `id` · `title`, 최상위부터 부모까지)를 더하고 관계에 `child_of`가 보인다. `list`(page)는 `filters: {parent: "W-5"}`(그 자식들) ·
  `{parent: null}`(최상위만)로 거르고 제목순이다. 순환 · 철회되거나 없는 부모 · 7단은 `invalid`(필드 `parent`), `link`/`unlink`의
  `child_of`는 `field_owned`다.
- as-built(#66): 페이지 본문의 `W-n` · `T-n`(코드 밖)은 관계 `mentions`다. `get`의 `links`에 양쪽으로 보이고(페이지 · 작업이 받는 쪽은
  "Mentioned in"), 철회된 페이지에서 온 것은 빠진다. `link`/`unlink`의 `mentions`는 `field_owned`다 — 본문을 고친다.
- as-built(#67 — `atrium/app/mcp/longtext.py` `cap_links` · `atrium/core/service/reads.py`): `get`의 `links` 항목마다 상대 쪽 `title`(꺼진 타입이면
  null)이 실린다. 한 응답의 `links`는 `LINK_LIMIT`(100 — 목록 도구 최대와 같다, ADR-010 ⑥)개까지이고 자기 쪽에서 나가는 관계가 먼저,
  다른 객체가 이 객체로 거는 관계(허브 페이지의 언급)가 뒤다(각각 오래된 것부터). `links_total`(전체 개수)과 `links_truncated`(잘렸는지)가
  함께 실린다 — #184부터 `links`는 `include_links=true`일 때만 실린다(아래). 상대 제목은 링크 수와 상관없이 타입마다 쿼리 하나로 읽는다(콘솔의 같은 `get`은 자르지 않는다).
- as-built(#98 — `atrium/app/mcp/tools.py` `measured` · `atrium/core/store/response_sizes.py`): `[metrics] mcp_response_sizes`가 켜져 있으면 알려진 도구의 응답마다
  크기를 기록한다(도구 · 대상 `id` · 부른 쪽 · 응답 텍스트의 UTF-8 바이트 · 잘림 · ok/error · 인자 요약 — 이름과 짧은 값, 자유 글은 길이만 · #183 · ARCHITECTURE §8 `[metrics]`).
  응답 모양은 바뀌지 않고, 기록이 실패해도 응답은 그대로다.
- as-built(#183 — `atrium/app/mcp/tools.py` `_activity`): `list_activity`는 기본이 요약이다 — 커밋마다 `seq` · `ts` · `action` · `actor` · `via` · `client` ·
  `undo_of` · `undone_by` · `summary`와 `events[{type, target, ver}]`(이름은 전체 모양과 같다 · `cmd`와 이벤트의 `n` · `before` · `after`는 없다).
  `detail=true`면 커밋이 콘솔과 같은 전체 모양(core `activity.list` 그대로)이고 `limit`은 최대 20이다(넘으면 `invalid` · 필드 `limit` · 코드 `too_many`).
  `since` · `until`(UTC ISO-8601 · `since` 포함 · `until` 제외 — core와 같은 글자 비교)로 시간 범위를 거른다. 도구 설명이 바뀐 내용은 `detail=true`나
  `get`으로 보라고 한다. 콘솔 Activity는 MCP 투영을 거치지 않으므로 그대로다.
- as-built(#53 — `atrium/app/mcp/longtext.py` · `atrium/core/domain/sections.py`): 8,000자 상한은 그대로 두고 이어 읽게 한다. 잘린 `get`은 `truncated`
  (필드 이름 — 이전과 같음)에 더해 `ranges`(필드별 `offset` · `length` · `next_offset`, 끝이면 null)와, 페이지면 본문 `outline`(제목마다
  `level` · `text` · `start`)을 싣는다. `get`의 `offset`(0 이상 정수)은 `markdown` 필드를 그 글자부터 8,000자 읽고, `section`(페이지만 · 제목 글자,
  앞뒤 공백 무시 · 대소문자 그대로 · 같은 제목이면 첫 번째)은 그 제목 줄부터 같은 단계 이하의 다음 제목 앞까지(하위 제목 포함 · 코드 블록 안
  `#` 줄은 제목 아님)를 읽고 `section`(`title` · `start` · `length`)을 싣는다 — 이때 `offset`은 절 안의 위치다. 없는 절은 `not_found`, 페이지
  아닌 타입의 `section`은 `invalid`(`not_applicable`), 정수 아닌 `offset`은 `not_int`(숫자만으로 된 문자열 `"16000"`은 정수로 받는다 — 도구 목록이 오래된 클라이언트, #58), 음수·읽을 글보다 큰 `offset`은 `out_of_range`로
  거절하고, 글 길이와 같은 `offset`은 빈 글(`next_offset` null)이다. 잘리지 않고 두 인자도 없으면 응답은 이전과 같다. `list`(MCP)의 항목에는
  `markdown` 필드(페이지 `body` · 작업 `description` 등)가 없다 — 콘솔 목록은 그대로다. `search` 항목마다 `excerpt`(검색 대상 본문에서 처음
  찾은 낱말 앞 60자부터 160자, 공백 묶음은 한 칸, 잘린 끝은 `…` · 제목에서만 찾았으면 본문 앞부분)가 실린다.
- as-built(#184 — `atrium/app/mcp/longtext.py` `links_count_only` · `window_of`): `get`은 기본으로 `links`와 `links_truncated`를 빼고
  `links_total`(관계 개수 — `include_links`일 때와 같은 수, 읽기가 꺼진 연결이면 민감 항목 쪽 관계를 뺀 수)만 싣는다. `include_links=true`면
  응답이 #184 이전과 바이트까지 같다(`links` 100개까지 · `links_truncated`). 참/거짓이 아닌 `include_links`는 `invalid`(`not_bool`)다.
  `tail`(1~8,000 정수 · 숫자만으로 된 문자열도 받는다)은 `markdown` 필드마다 마지막 N자를 읽고 `ranges`(`offset` = 그 시작 위치 · `length` ·
  `next_offset` — 끝까지 읽었으므로 늘 null)를 싣는다. 페이지면 `outline`도 싣는다. 위치는 `offset`과 같이 글자(유니코드 코드 포인트) 단위라
  글자 하나를 가르지 않고, 받은 `offset`으로 다시 읽으면 같은 글이다. 글보다 큰 `tail`은 글 전체(`offset` 0)다. `tail`과 `offset` 또는 `section`을
  함께 보내면 `invalid`(필드 `tail` · `not_together` · 문장에 함께 보낸 인자 이름), 1보다 작으면 `too_few`, 8,000보다 크면 `too_many`다(스키마도 `minimum` 1 · `maximum` 8,000 — core `GET_TAIL_MAX`를 테스트가 `TEXT_LIMIT`와 맞춘다).
  인자 검사는 객체를 찾기 전이라 민감 id와 없는 id에 같은 거절이다. 도구 설명은 연결을 보려면 `include_links=true`(페이지의 하위 페이지는 `child_of` 관계나
  `list`의 `parent` 필터), 기록 페이지의 끝은 `tail`을 쓰라고 한다. 응답 크기 기록의 인자 요약에는 두 인자가 값 그대로(참/거짓 · 수) 남는다. 콘솔 화면은 MCP 투영을 거치지 않으므로 그대로다.
- as-built(#185 — `atrium/app/mcp/tools.py` `_size_warning` · `atrium/core/domain/lint.py` `size_over`): 페이지 쓰기(`create` · `update`의 page,
  `revise_page` · `edit_page` · `append_page`)의 답은 쓴 뒤 본문이 그 종류의 크기 기준을 넘으면 `size_warning` 한 줄을 더 싣는다 —
  `"<길이>/<기준> (<kind>)"`(천 단위 쉼표, 예: `"3,485/3,000 (status)"` · 종류가 없으면 `unclassified`). 기준과 길이 단위(글자 = 코드 포인트)는
  `atrimem lint`의 크기 초과 검사와 같은 표(`SIZE_LIMITS` · `DEFAULT_SIZE_LIMIT` — `status` 3,000 · `policy`·`guide` 5,000 · 그 밖과 미분류 7,500)를 쓴다.
  기준 안이면 필드가 없고, 쓰기는 막지 않는다. 종류만 바꾸거나 제목만 바꿔도 결과 본문이 넘으면 싣는다. 길이와 종류는 쓴 뒤 부른 연결로
  `page.get`을 다시 읽어 구한다 — 그 연결이 읽지 못하는 대상(민감 부모 아래 만들기 · 민감 페이지에 덧붙이기, #123)의 최소 답에는 싣지 않는다.
  다시 읽기가 거절되거나 예상 밖 오류로 끝나도 저장된 쓰기의 답은 평소 성공 답이고 경고만 빠진다(오류는 종류 이름과 페이지 id만 로그 경고로 — 본문은 없다).
  네 도구 설명(en · ko)에 한 문장을 더했다. 콘솔 쓰기는 MCP 투영을 거치지 않으므로 그대로다.
- as-built(#54 — `atrium/core/service/page_writes.py`): `edit_page`(`id` · `base_ver` 필수 · `section` + `content` 또는 `old` + `new` 중 한 쌍)는
  `page.edit`, `append_page`(`id` · `content` · `base_ver`?)는 `page.append`다. 둘 다 새 본문 전체를 만들어 `revise_page`와 같은 길(길이 ·
  민감값 · `base_ver` 검사 → 다음 리비전 · `page.revised` 이벤트 · 같은 Undo)로 저장하고 결과 형태도 같다. `section`은 #53의 절 정의를 쓰고
  `content`는 제목 줄을 포함한 새 절 전체다(빈 글이면 절을 지운다 · 뒤에 글이 이어지는데 줄바꿈으로 끝나지 않으면 줄바꿈 하나를 더한다).
  없는 절은 `not_found`, 같은 제목의 절이 여럿이면 `invalid`(`heading_count` — 문장에 절 수 · `get`의 `section` 읽기는 첫 번째를 읽는다).
  빈 글이 아닌 `content`의 첫 줄(앞의 빈 줄은 건너뜀)이 제목이 아니면 `invalid`(필드 `content` · `heading_required` — 본문 · 리비전은 그대로, #67).
  `old`는 본문에 정확히 한 번 나와야 하고(겹치는 출현도 센다 — `x === y`의 `==`는 2번), 0번 · 2번 이상이면 `invalid`(`match_count` —
  문장에 나온 횟수). `base_ver`는 인자 검사 · 본문 계산보다 먼저 확인해, 낡은 판이면 언제나 `conflict`다. 두 쌍을 함께
  보내면 `not_applicable`, 한 쌍도 없으면 `required`. `append_page`는 본문이 빈 줄로 끝나지 않으면 줄바꿈을 채워 빈 줄 하나 뒤에 붙인다(앞
  본문은 한 글자도 바뀌지 않음 · 빈 본문이면 그대로 `content`) · 빈 `content`는 거절한다.
- as-built(I-10): `set_task_status`(`id` · `status` · `base_ver`?) · `assign_task`(`id` · `assignee` — P-n 또는 null, 필수) · `add_task_note`(`id` ·
  `body`)는 작업 하나를 받는다(일괄은 콘솔만). `get`(task)은 `notes`를, `list`(task)는 항목마다 `note_count`를 더한다. `list`의 `filters`는 값 ·
  null · 값 목록 · `{lt|lte|gt|gte|ne, present}`를 받는다. `list`는 선택 `query`(검색에 걸린 것만 · `sort` 없이 관련도순)도 받는다. `list`의 `query`와
  `search`의 검색어가 객체 id 하나(`W-97` · `T-12` — 대소문자 · 앞뒤 공백 무관)면 그 객체가 맨 앞이고 글 일치가 뒤따른다 — 없는 id나 철회된 객체(철회 숨김일 때)는
  보통 글 검색과 같다(#115). Task의 `source` · `source_ref`는 `create`·`update` 스키마에 없고 보내면 거절된다.
- as-built(#133 · ADR-022): `list`는 `sort`(목록 열 · `created_at` · `updated_at` — `describe_schema`의 타입마다 `list_sort`)와 `descending`도
  받아 서비스에 넘긴다. `sort` 없는 `descending: true`는 `fields.sort required`, 참/거짓이 아닌 `descending`은 `not_bool`, 모르는 `sort`는
  `unknown_field`로 거절한다. `filters: {parent: "W-n", created_at: {gt: "<시각>"}}` + `sort: "created_at"` + `descending: true`가 "수집함의
  하위 페이지 중 그 시각 뒤, 최신순"이다. 같은 값끼리는 id의 숫자 순(첫 정렬 기준과 같은 방향)이라 같은 초에 만든 것도 나중 것이 먼저다
  (`atrium/core/store/entities.py` `list_entities` — 콘솔 목록도 같다).
- as-built(#222): `list_external_refs`는 `external_ref.list`다 — 인자 `host` · `ext_id_prefix` · `ext_id` · `url` · `label` · `object`(모두 선택,
  함께 걸림 · 빈 글자는 `not_text`) · `limit` · `cursor`. 답은 `items`(각 `host` · `url` · `ext_id` · `system_id` · `label` · `objects`(`id` ·
  `type` · `title` · `sensitive`) · `object_count`) · `total` · `next_cursor` · `hosts`(호스트별 참조 수). 참조마다 `objects`는 5개까지
  (`REF_OBJECTS`), `ext_id`나 `url`로 참조 하나를 고르면 코어의 20개까지다 — `object_count`는 늘 전체 수. 본문은 싣지 않는다. 민감 읽기가
  꺼진 연결에는 민감 항목에 단 행이 질의에서 빠진다(`total` · `hosts`에도 없음 — ADR-021). 서버는 링크를 열지 않는다.

| 구분 | 도구 | 등급 | 하는 일 | 이슈 |
|---|---|---|---|---|
| 맥락 | `get_overview` | read | 내 차례(내 작업 · 결과 대기 미팅 · Review 수) · 진행 중 · 이번 주 미팅 · 최근 결정 — 대화 시작 때 회사 맥락 | I-13 |
| | `describe_schema` | read | 켜진 타입 · 필드 · 값 목록 · 허용 관계(나가는 · 들어오는) · 목록 필터 · 동작별 등급과 human이 되는 조건 · AI가 할 수 있는 동작 · `create`·`update`의 `fields` 입력 스키마. 결과 생성은 `atrium/core/registry/mcp.py`(I-02) | I-08 |
| 공통 읽기 | `search` | read | 전문 검색(한국어 부분 일치 · 1~2글자 낱말 포함 — ADR-014) — 타입 필터 | I-08 |
| | `get` | read | 객체 하나 + 관계 + 외부 참조 + 유효한 Fact(+ 작업이면 진행 메모 · 미팅이면 안건·노트 최신판·결과 · 페이지면 리비전 정보와 상위 경로 `path`) | I-08 · #65 |
| | `list` | read | 타입별 목록 — 레지스트리의 필터(상태 · 담당자 · 기간 등) · 커서 | I-08 |
| | `list_activity` | read | 최근 커밋 — 사람·System·경로·대상으로 거름, `exclude_client`로 한 연결(예: 달력 동기화 브리지)의 커밋 빼기 | I-08 · #244 |
| | `agenda` | read | 며칠 치 일정과 열린 마감 작업 — 현지 시각 순 한 줄씩(시각 · 제목 · 달력 · 장소 · 사람 5명 · 동기화 상태), `from` · `to`(현지 날짜, 최대 31일) · `calendars` · `include_tasks`, 최대 200항목 | #244 |
| | `list_external_refs` | read | 외부 참조(드라이브 폴더 · 저장소 · 문서)와 그것을 단 객체 — 호스트 · `ext_id` 앞부분 · 정확한 `ext_id`/`url` · 라벨 · 객체로 거름 | #222 |
| 공통 쓰기 | `create` | write | 객체 생성. Decision은 `proposed`만 · 미팅은 지난 일시 · `held` · 첫 노트를 함께 받음 · 팀원은 거절(human) | I-08 |
| | `update` | write | 필드 수정(`base_ver`). Decision은 `proposed`일 때만 | I-08 |
| | `link` · `unlink` | write | 허용된 관계 추가·제거 | I-08 |
| | `add_external_ref` · `remove_external_ref` | write | 바깥 시스템의 대응 항목 링크 — 비밀값 금지 | I-08 |
| Tasks | `set_task_status` | write | 상태 변경(완료 포함) | I-10 |
| | `assign_task` | write | 담당자 지정·해제 | I-10 |
| | `add_task_note` | write | 진행 메모 추가 | I-10 |
| Meetings | `set_meeting_agenda` | write | 안건을 작업 id 목록으로 설정(상한·상태 규칙) | I-13 |
| | `revise_meeting_notes` | write | 노트 새 리비전 | I-13 |
| | `record_meeting_outcome` | write | 결과 3줄 + 후속 작업 · 결정(`proposed`) · 사실을 한 커밋으로 | I-13 |
| | `cancel_meeting` | write | 미팅 취소 | I-13 |
| Decisions | `propose_decision` | write | `proposed` 결정 생성 — 확정은 사람이 콘솔에서 | I-12 |
| | `mark_decision_executed` | write | 실행 표시(메모) | I-12 |
| Facts | `record_fact` | write | 대상에 사실 한 문장 기록(종류 · 출처 링크 · 유효 기한) | I-19 |
| | `supersede_fact` | write | 이전 Fact를 새 문장으로 대체(한 커밋) | I-19 |
| Pages | `revise_page` | write | 페이지 고치기(제목 · 본문 = 새 리비전 · 종류 · 요약 · 상위 페이지) | I-21 · #43 · #65 |
| | `edit_page` | write | 본문 일부 고치기(절 하나 또는 한 번 나오는 글 — `base_ver` 필수 · 새 리비전) | #54 |
| | `append_page` | write | 본문 끝에 덧붙이기(빈 줄 하나 뒤 · `base_ver` 선택 · 새 리비전) | #54 |

총 28개(read 8 · write 20). 공통 도구가 타입별 읽기·만들기·고치기를 맡으므로 타입이 늘어도 도구 수는 늘지 않는다.

**없는 도구**(의도적 — 등급 `human`): 결정 확정·철회·대체 · 팀원 만들기·역할·비활성화 · 철회·복원 ·
영구 삭제 · Undo · 사용자·설정·토큰·서비스 토큰·세션·스킨 관리 · 자유 질의. Settings는 투영하지 않는다.

**서비스 토큰**으로 부를 때도 같은 도구를 쓴다. 토큰에 적힌 타입만, `write`까지만 실행된다(REQ-007 · REQ-104).

## §12 화면 인벤토리

| SCR | 화면 | 경로 | 이슈 |
|---|---|---|---|
| SCR-001 | Home — 오늘 | `/` | #158 |
| SCR-003 | Map — 기억 지도 | `/map` · `/map/data` | #163 · #169 · #173 · #189 |
| SCR-005 | Review | `/review` | I-07 · I-12 |
| SCR-100 · 101 · 102 | 공통 목록 · 상세 · 편집 | `/<타입 경로>` · `/<타입 경로>/<id>` · `/<타입 경로>/new` | I-06 |
| SCR-010 · 011 · 012 | Tasks 목록·보드 · 상세 · 새 작업 | `/tasks` · `/tasks/T-n` · `/tasks/new` | I-10 |
| SCR-013 | Tasks 마감일 달력(월 · 주) | `/tasks/calendar` | #220 |
| SCR-020 · 021 · 022 | Meetings 목록 · 상세 · 새 미팅 | `/meetings` · `/meetings/M-n` · `/meetings/new` | I-13 |
| SCR-030 · 031 · 032 | Decisions 목록 · 상세 · 새 결정 | `/decisions` · `/decisions/D-n` · `/decisions/new` | I-12 |
| SCR-071 | People | `/people` | I-16 |
| SCR-075 | Facts | `/facts` | I-19 |
| SCR-076 | Systems · 서비스 토큰 | `/systems` | I-20 |
| SCR-077 | Pages | `/pages` | I-21 |
| SCR-078 | Links — 외부 참조 모아 보기 | `/links` | #221 |
| SCR-050 · 051 | Activity · 커밋 상세 | `/activity` · `/activity/<seq>` | I-07 |
| SCR-060~064 | Settings 5종 | `/settings/*` | I-14 · I-09(OAuth 연결 목록) |
| SCR-065 | Settings › Skins | `/settings/skins` | I-22 |
| SCR-090 · 091 · 093 | 로그인 · 초대 수락 · 오류 | `/login` · `/invite/*` | I-04 · I-05 · I-15 |
| SCR-092 | OAuth 동의 | `/oauth/authorize` | I-09 |
| SCR-095 | Docs — 대시보드 · 정본 문서 읽기(설정으로 켬) | `/docs/index` · `/docs/derived/` · `/docs/official/*` · `/docs/decisions/*` | #49 |
| SCR-096 | Quick note — 한 칸 메모(설정으로 켬) | `/capture` | #134 |
| (공통) | 영구 삭제 버튼 · 확인 | 각 상세 화면 | I-23 |
