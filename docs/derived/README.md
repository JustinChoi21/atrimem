# docs/derived — 문서 대시보드

> **유형**: 참고-입력 · **정본여부**: 비정본 · **갱신**: 2026-12-10

사람이 읽기 쉬운 시각 문서(HTML · 다이어그램 · 표)를 한곳에서 넘겨 보는 대시보드다. `index.html`을 브라우저로 연다
(`file://`로 열어도 된다). 왼쪽 사이드바에서 페이지를 고르면 오른쪽에 그 페이지가 뜨고, 주소의 `#slug`가 현재 페이지다.
설정(`[docs] enabled = true`)을 켠 Atrium 콘솔에서는 `/docs` 목록에서 페이지를 하나씩 연다(SCR-095) — 정본 문서 링크는 콘솔 안 읽기 화면으로 이어진다.
콘솔은 이 폴더의 파일을 **스크립트 없이** 보낸다(#198): 응답 CSP가 `script-src 'none'` · `sandbox`이고 `.js`는 보내지 않는다. 그래서 허브
(`index.html` — 사이드바 · iframe · 테마 전환)는 `file://`에서만 동작하고, 콘솔의 `/docs/derived/`는 문서 목록으로 넘어간다.
페이지는 스크립트 없이도 읽히게 만든다(테마는 OS 설정을 따른다). 이 폴더의 변경은 `.github/CODEOWNERS`에 따라 메인테이너 검토를 받는다.

## 이 폴더의 성격

- 여기 페이지는 **정본 문서(`docs/official/` · `docs/decisions/`)와 as-built 코드의 시각 투영**이다. 결정의 정본은 ADR과 REQ다.
- 페이지와 정본 문서 · 코드가 어긋나면 **코드와 정본 문서가 맞다.** 페이지를 고치거나, 고칠 수 없으면 페이지 안에 어긋남을 적는다.
- 페이지에 새 결정을 적지 않는다. 결정은 ADR · REQ에 먼저 적고, 페이지는 그것을 보여 준다.
- 상태 범례 3종을 쓴다: `As-built`(지금 코드에 있음) · `Decided`(정본 문서 · ADR로 정했고 아직 코드가 없음) · `Proposed`(제안 — 아직 정하지 않음).
  스타일은 `assets/style.css`의 `.status-built` · `.status-decided` · `.status-proposed`다. 상태는 색만이 아니라 글자로도 적는다.

## 구성

| 경로 | 무엇 |
|---|---|
| `index.html` | 허브 — 사이드바(그룹 아래 페이지) · 제목 줄 · 본문 iframe · 테마 전환 · 좁은 화면의 메뉴 패널 |
| `assets/nav.js` | 페이지 목록의 단일 원천 `PAGES`와 그룹 `GROUPS` |
| `assets/app.js` | 허브 동작(사이드바 그리기 · `#slug` 라우팅 · 테마 · 메뉴) |
| `assets/theme.js` | 각 페이지 `<head>`에서 테마를 먼저 적용(허브가 넘긴 `?theme=` 또는 저장된 값) |
| `assets/style.css` | 색 · 글꼴 토큰, 허브 레이아웃, 페이지 공통 스타일, 상태 범례, SVG 그림용 클래스 |
| `drafts/` | 검토 중인 초안과 화면 캡처 — `.gitignore`에 있어 커밋되지 않는다 |

## 색 · 글꼴 토큰

`assets/style.css`의 색 값은 콘솔의 `atrium/app/web/static/tokens.css`를 **복제**한 것이고, 글꼴 스택은 `atrium/app/web/static/app.css`에서 복제했다.
대시보드가 `file://`로 열려야 해서 콘솔 파일을 직접 불러오지 않는다. 콘솔 토큰이 바뀌면 같은 PR에서 여기도 같은 값으로 고친다.
페이지와 SVG는 토큰(`var(--…)`)과 `style.css`의 클래스만 쓰고 색 값을 직접 적지 않는다 — 그래야 다크 테마가 그림까지 닿는다.

## 페이지를 더하는 절차

1. 페이지 파일을 이 폴더에 만든다(예: `db-structure.html`). `<head>`에 다음 두 줄을 넣는다.
   `<script src="assets/theme.js"></script>` · `<link rel="stylesheet" href="assets/style.css">`
2. `assets/nav.js`의 `PAGES`에 항목 하나를 더한다: `slug` · `file` · `title` · `desc` · `group` · `sources`(그려 온 원천 경로) · `updatedAt`.
   새 그룹이 필요하면 `GROUPS`에 더한다. 페이지가 없는 그룹은 사이드바에 보이지 않는다.
3. 헤드리스 브라우저로 라이트 · 다크 · 좁은 폭을 캡처해 깨짐이 없는지 본다. 캡처는 `drafts/` 같은 커밋 안 되는 곳에 둔다.
4. 문서 게이트를 돌린다: `uv run pytest tests/test_no_internal_markers.py tests/test_doc_headers.py`.

고치는 것도 같다 — 페이지 파일과 `PAGES` 항목의 `updatedAt` · `sources`만 바꾼다.

## 손으로 쓴 페이지와 생성물

- 지금 페이지는 모두 **손으로 쓴 페이지**다. 원천이 바뀌면 사람이나 세션이 `sources`를 보고 고친다.
- 생성기가 만든 페이지(예: 마이그레이션에서 그린 ERD, `docs/official/*.md`를 렌더한 HTML)를 둘 때는 페이지 맨 위에
  "생성물 — 손으로 고치지 않는다 · 원천 = 경로"를 적고, `PAGES` 항목에 `gen: true`를 단다. 생성물은 생성기로만 다시 만든다.

## 지킬 것

- **합성 자료만.** 예시 내용(이름 · 회사 · 주소 · 금액 · 대화)은 지어낸 것만 쓴다. 실명 · 실데이터 · 운영 주소를 넣지 않는다.
  `tests/test_no_internal_markers.py`가 이 폴더의 추적되는 `.html` · `.md`도 검사한다.
- **인라인 스타일 · 인라인 스크립트 0.** 콘솔의 CSP(`style-src 'self'` · `script-src 'none'`)가 막는다 — `style="…"` 대신 `style.css`의 클래스를 쓴다.
  페이지 본문은 스크립트에 기대지 않는다 — 콘솔에서는 어떤 스크립트도 돌지 않는다.
- **정본 문서 링크는 `../official/X.md` · `../decisions/X.md` 상대 경로에 `target="_top"`.** 콘솔에서는 읽기 화면으로, `file://` 허브에서는 iframe 밖 파일로 열린다.
- **외부 네트워크 참조 0.** 스크립트 · 글꼴 · 이미지를 바깥에서 불러오지 않는다. 그림은 인라인 SVG로 그린다.
- **페이지 목록은 JS 상수로.** `file://`에서는 `fetch`가 막히므로 `PAGES`를 JSON 파일로 빼지 않는다.
- **이 README에 페이지 개수나 페이지별 갱신 메타를 적지 않는다.** 병행 세션이 같은 줄을 고쳐 충돌한다 — 페이지 메타는 `PAGES`에만 둔다.
- 언어: 한국어 산문 + 영어 식별자. 허브의 버튼 · 메뉴 글은 영어다.
