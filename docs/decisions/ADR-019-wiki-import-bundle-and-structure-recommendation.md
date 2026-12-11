> 요약: 마크다운 위키는 변환기가 만든 가져오기 묶음(`atrium.import/1` — `manifest.json` + `pages/<key>.md`)으로만 들어온다. 구성은 사용자의 AI가 추천 문서(`atrium.structure-recommendation/1`)로 내고, 서버는 형식 검증과 결정론적 미리 보기(`atrium import plan` — DB 쓰기 없음)만 한다. 서버에 LLM을 두지 않는 원칙(REQ-002)은 그대로다.

## ADR-019: 위키 가져오기 — 가져오기 묶음 · 구성 추천 문서 · 미리 보기

> **유형**: 결정-로그 · **정본여부**: 정본 · **갱신**: 2026-11-24

Status: Accepted · Date: 2026-11-23

### Context

Atrium을 쓰기 시작하는 사람은 대개 이미 개인 마크다운 위키(옵시디언식 폴더 · 위키 링크 · 체크박스 · 앞머리 메타)를 갖고 있다. 이것을
페이지로 옮기는 흐름은 "자료 훑기 → 사용자의 AI가 구성 추천 → 미리 보기 → 적용 → 통째 되돌리기"이고, 이 ADR은 그 앞 세 단계의 형식과
서버의 몫을 정한다(#81). 적용 · 되돌리기는 #82, 옵시디언 폴더를 묶음으로 바꾸는 변환은 #83이다.

설치 사이 이동(ADR-017 ②)은 같은 백업 형식으로 하므로 변환 도구가 없다. 이 ADR은 그것과 다른 일 — Atrium 밖의 문서를 처음 들이는 일 — 이다.
미팅을 하나씩 옮기는 요구(REQ-044 — "여러 파일을 한꺼번에 가져오는 명령은 두지 않는다")는 미팅의 범위이고 페이지에는 닿지 않는다.

### 대안

| 축 | 안 | 판단 |
|---|---|---|
| 서버가 받는 입력 | ⓐ 위키 폴더를 서버가 직접 읽음 | 원본 형식마다 서버 코드가 늘고, 서버가 바깥 자료를 읽지 않는 원칙(REQ-014)과 맞지 않다 — 기각 |
| | ⓑ **변환기가 만든 하나의 묶음 형식** | 채택 — 서버는 형식 하나만 안다. 원본별 변환은 서버 밖 도구(#83)다 |
| 구성(부모 · 종류 · 요약 · 건너뛰기)을 누가 정하나 | ⓐ 서버가 LLM으로 추천 | REQ-002 위반 — 기각 |
| | ⓑ 서버가 규칙으로 추측 | 폴더 구조 말고는 근거가 없고 사람의 의도와 어긋난다 — 기각 |
| | ⓒ **사용자의 AI가 추천 문서를 쓰고 서버는 검증만** | 채택 — AI는 MCP 클라이언트로만 붙는다(REQ-002)는 원칙의 연장이다 |
| 적용 전 확인 | ⓐ 바로 적용하고 Undo | 수백 페이지를 한 번에 쓰고 나서야 문제를 안다 — 기각 |
| | ⓑ **DB를 읽기만 하는 미리 보기 보고서** | 채택 — 무엇이 생기고 바뀌고 남는지, 먼저 고칠 것(크기 · 링크 · 민감값 · 깊이)을 적용 전에 본다 |

### Decision

① **가져오기 묶음 `atrium.import/1`**: 폴더 하나(관례로 데이터 폴더 `imports/<batch>/`)에 `manifest.json`과 페이지마다 본문 파일
   `pages/<key>.md`(본문만)가 있다. 매니페스트는 `format` · `source{kind, root_label}` · `pages[]`이고, 페이지는 `key`(원본 상대 경로 ·
   확장자 없음) · `title` · `parent`(key 또는 null) · `kind?` · `summary?` · `origin`(원본에서의 이름) · `sources[]` ·
   `meta{created, updated, status, tags, aliases}` · `split_of?`를 가진다. 모르는 필드 · 다른 형식 버전 · 없는 key · 순환 parent ·
   순환 `split_of` · 겹치는 key나 origin · 대소문자만 다른 key(`key_collision` — 대소문자를 가리지 않는 파일 시스템에서 한 파일이 된다)는
   거절한다(`core/domain/import_bundle.py` — stdlib만, 파일을 읽지 않는다). 파일은 묶음 안의 것만 읽는다: `pages/`나 `manifest.json`이
   묶음 밖을 가리키는 링크이거나 본문 파일이 링크로 밖을 가리키면 거절하고, 본문 파일 이름은 NFC로 맞춰 찾는다. 파일은 크기 상한까지만
   읽는다(본문 = 페이지 한도의 10배 × UTF-8 4바이트 · 매니페스트와 추천 문서 32 MiB — 넘으면 `too_large`) · BOM이 있어도 UTF-8로 읽는다.
② **본문 안 링크는 자리표시자** `[표시](atrium-import:<key>)`(key는 퍼센트 인코딩)이고 적용 때 `/pages/W-n`이 된다. 대상은 key가 같으면
   그 페이지, 아니면 마지막 경로 조각을 대소문자 없이 맞춰 하나면 그 페이지(위키 링크처럼 이름만 쓴 경우), 둘 이상이면 모호함, 없으면
   깨짐이다. 깨짐 · 모호함 · 건너뛴 페이지로 가는 링크는 표시 글자만 남는다.
③ **같은 페이지를 다시 찾는 열쇠는 외부 참조**다: 시스템 없이 `ext_id = import:<root_label>/<origin>`(ADR-013 `external_refs`).
   적용은 명령의 클라이언트를 `atrium-import`로 남기고, 그 페이지의 가장 최근 변경(본문에서 그려지는 `mentions` 채우기는 빼고)이 다른
   클라이언트이거나 페이지가 철회됐으면 **Atrium에서 고쳐진 것**으로 보고 건너뛴다 — 가져오기가 사람의 수정을 덮지 않는다.
④ **구성 추천 문서 `atrium.structure-recommendation/1`**: `types.enable[]` · `sidebar[]`(`title` · `key`) · `pages.map[]`(`key` ·
   `parent` · `title` · `kind` · `summary` · `skip`) · `tasks.from_checkboxes`. 서버는 형식과 묶음과의 정합(없는 key · 건너뛴 부모 ·
   순환)만 검사한다. 계획을 바꾸는 것은 `pages.map`뿐이고, `types` · `sidebar` · `tasks`는 "아직 적용 안 됨"으로 보고한다(ADR-017 ⑦의 확장 지점 C2 · C4
   뒤 — 그때 이 ADR에 Amendment).
⑤ **`atrium import plan <bundle> [--recommendation f.json]`**은 DB를 읽기 전용으로 열고 아무것도 쓰지 않는다. 보고: 만들기 · 갱신 · 변화
   없음 · Atrium에만 있음(묶음에서 빠짐 — 그대로 둔다) · Atrium에서 고쳐짐(건너뜀) · 추천이 건너뜀 수, 본문 50,000자 초과(적용 전 분할
   대상) · 7,500자 초과(보고만), 깨진 · 모호한 링크, 민감값(페이지 · 종류만 — 경계 검사 `find_sensitive` 재사용, 원문은 보고서에 없다),
   나무 깊이(6단 한도), 체크박스 수, 본문 안 `W-n` · `T-n` 글자 수(적용하면 Atrium 객체로 연결되는 글자다), 매니페스트에 없는 본문 파일.
   계산은 순수 함수(`core/domain/import_plan.py`)이고 적용(#82)이 같은 규칙을 쓴다.
⑥ **서버에 LLM이 없다**(REQ-002 · ADR-004)는 그대로다. 추천 문서는 사용자의 AI가 쓰는 데이터이고, 서버는 그것을 만들지도 고치지도 않는다.
⑦ `imports/`는 백업 아카이브에 넣지 않는다 — 묶음은 원본에서 다시 만들 수 있는 입력이다. 이름으로 부르면 데이터 폴더의
   `imports/<이름>/`을 먼저, 그다음 현재 폴더 기준 경로를 찾는다(절대 경로는 그대로).
⑧ **보고서와 문제 목록이 찍는 글자**(key · 링크 대상 · 파일 이름)는 `shown`을 거친다: 민감값 모양이면 통째로 `[redacted:<종류>]`,
   아니면 제어 문자(ESC 등 — 링크 대상은 퍼센트 디코딩되므로 `%1b`도) · 방향 표시 문자를 `?`로 바꾼다. 제목은 찍지 않는다.

### Rationale

서버가 아는 형식을 하나로 두면 원본 종류가 늘어도 서버 코드는 그대로이고, 변환 · 추천은 사람과 그 AI의 도구에 남는다. 미리 보기가 적용과 같은
순수 함수를 쓰므로 "보고서에서 본 것"과 "적용이 하는 것"이 어긋나지 않는다. 외부 참조를 열쇠로 쓰면 다시 가져오기가 새 페이지를 겹쳐 만들지 않고,
마지막 변경의 클라이언트로 사람의 수정을 알아보므로 다시 가져와도 그 수정을 잃지 않는다.

### 미결

- MCP 도구(나중). 적용 · 통째 되돌리기(#82)와 옵시디언 변환 · 자료 훑기(#83)는 아래 Amendment.
- `types` · `sidebar` · `tasks.from_checkboxes` 적용 — ADR-017 ⑦의 확장 지점 C2 · C4 뒤.

Affects: core/domain/import_bundle.py · core/domain/import_plan.py · core/store/page_audit.py · core/contracts/datafolder.py · ops/imports.py · ops/atrium.py · docs/official/(REQUIREMENTS · ARCHITECTURE · RUNBOOK · GLOSSARY)

### Amendment 2026-11-23 — 적용 · 통째 되돌리기 (#82)

사용자 승인 2026-11-23("권장대로" — S4 설계 · 계획). 미리 보기(⑤)에 이어 묶음을 실제로 쓰고, 한 번에 되돌린다.

- **동작 `page.import`**: 등급 write · 역할 admin · MCP 도구 없음(`atrium import apply`만 부른다). 묶음 하나 = **커밋 하나**이고, 이벤트는
  페이지마다 `page.created` + `external_ref.added`(③의 참조) 또는 갱신 이벤트(`page.revised` · `page.moved` · …)다. write 등급이므로 콘솔
  `commit.undo` 한 번이 전체를 되돌린다(만든 페이지 철회 · 갱신 원복 · 참조 제거). 가져온 뒤 고쳐진 페이지가 하나라도 있으면 `changed_after`다.
- **쓰기 목록은 순수 함수**(`core/domain/import_apply.py`): 부모 먼저(단계별 · 같은 단계는 묶음 순서), 새 페이지는 다음 번호부터 미리 정한 id
  (`W-n`)를 받아 링크 자리표시자를 쓰기 전에 `/pages/W-n`으로 바꾼다. 분류는 미리 보기와 같은 규칙(`page_action` — ③)이다. dry run과 처리기가
  같은 입력으로 같은 목록을 만들고, 목록의 해시가 명령 id(`import-<해시>`)이자 `plan` 인자다 — 같은 목록은 replay, 트랜잭션 안에서 다시 만든
  목록이 다르면(그사이 Atrium이 바뀜) `conflict`.
  `import plan`도 이 함수로 계산해, 분할된 페이지는 부모와 조각을 함께 판정한다(조각은 "묶음에 없음"으로 세지 않는다).
- **"Atrium에서 고쳐짐"은 내용으로 판정한다**(③을 좁힘): 페이지가 철회됐거나, 지금의 제목 · 본문 · 종류 · 요약 · 부모가 가져오기(클라이언트
  `atrium-import`의 커밋)가 남긴 어느 판과도 같지 않으면 고쳐진 것이다. 그래서 재가져오기를 Undo해 이전 판으로 돌아간 페이지는 다음 가져오기에서
  다시 갱신된다. 고쳐진 분할 페이지의 조각은 함께 건너뛴다(보고 `parts held back`) — 그 아래 만들면 고친 원문과 겹친다.
- **Undo의 나무 검사**는 커밋의 모든 `parent`를 되돌린 최종 나무에서 한 번 한다 — 부모를 맞바꾼 재가져오기도 되돌릴 수 있다.
- **긴 본문 분할**(`core/domain/import_split.py`): 50,000자 초과 본문은 `##` → `###` → 문단(빈 줄) 순으로 자르고(코드 블록 안은 자르지 않는다)
  48,000자 이하 조각으로 이웃끼리 묶어 자식 페이지로 만든다. 부모에는 머리말(25,000자 이하일 때)과 자식 목록이 남는다. 자식의 참조는
  `<origin>#part-<n>`이라 다시 가져오기에서 찾아진다.
- **거절**(우회 플래그 없음): 민감값이 묶음 어디에든(추천 문서가 덮어쓰는 제목 · 요약 포함) 있음 · 쓰기 500페이지(`MAX_IMPORT_PAGES`) 초과 · 나무 6단 초과(자식 포함) · 새 부모가
  Atrium에서 철회됨 · 참조가 200자 초과 · 같은 참조가 다른 객체에 이미 있음(역조회 `objects_with_ref` — 색인 `external_refs_ext`, 마이그레이션 0011).
  기본은 dry run이고 `--yes`일 때만 쓰며, dry run은 적용 전 백업을 안내한다.

Affects: core/domain/import_apply.py · core/domain/import_split.py · core/domain/actions.py · core/service/import_writes.py ·
core/service/entity_writes.py · core/service/page_writes.py · core/store/relations.py · core/store/page_audit.py ·
core/store/migrations/0011_external_ref_lookup.sql · ops/imports.py · ops/atrium.py · app/web/activity_pages.py ·
docs/official/(REQUIREMENTS · ARCHITECTURE · RUNBOOK)

### Amendment 2026-11-23 — 옵시디언 변환 · 자료 훑기 · 채울 목록 (#83)

사용자 승인 2026-11-23("권장대로"). 위 미결의 "옵시디언 변환과 자료
훑기(#83)"를 닫는다. 원본별 변환은 서버 밖 ops 도구다(ⓑ) — 서버 코드와 DB에 닿지 않는다.

- `atrium import survey --from obsidian <볼트>`: 구조 통계만 낸다(폴더 나무 · 수, 크기 분포, 앞머리 키 빈도, 링크 · 체크박스 수). 쓰지 않고
  노트 글을 찍지 않는다.
- `atrium import convert --from obsidian <볼트> --out <묶음>`: ① 형식의 묶음을 만들고 원본은 그대로 둔다. 나무는 루트 하나 > 영역 >
  하위 폴더 > 노트 — 영역 페이지는 본문이 없고, 하위 폴더의 `overview.md`가 그 폴더 페이지의 본문, 맨 위 `index.md` · `overview.md`가
  루트 본문이다. 노트 없이 하위 폴더 하나만 든 하위 폴더는 아래 폴더에 접고, 그래도 6단을 넘으면 경고한다. key는 이름 앞뒤 공백을 뺀
  경로이고, 매니페스트는 쓰기 전에 ①의 검사로 다시 읽어 key · 부모 · origin · 제목이 쓴 그대로인지 본다. 앞머리 `title` → 제목 ·
  `category` 버림 · `sources` → 출처 · 나머지 → 본문 끝 `## Source metadata`. 위키 링크는 경로 접미사 → 같은 폴더 → 파일 이름 → aliases로 찾아 ②의 자리표시자로 바꾸고(`.md`로 가는 마크다운 링크도 — 노트 폴더 기준 경로 먼저),
  못 찾거나 모호하면 `[[…]]` 글자로 남겨 보고한다. 코드(펜스 · 4칸 들여쓰기 · 인라인) 안은 건드리지 않는다. 50,000자 넘는 페이지는 통째로
  담고 보고만 한다(분할은 위 Amendment의 적용 — #82).
- `atrium import todo <묶음>`: 종류나 요약이 빈 페이지를 `atrium.import-todo/1` JSON으로 낸다(본문 앞 600자 — 본문에 민감값이 있으면 ⑤의
  판정과 같게 발췌 전체를 `[redacted:<종류>]`로, 아니면 제어 문자를 `?`로). 사용자의 AI가 이것으로 ④의 `pages.map`을 채운다 — 서버가 추천하지 않는다는 ⑥은 그대로다.

Affects: ops/import_obsidian.py · ops/obsidian_text.py · ops/atrium.py · RUNBOOK §6.12 · ARCHITECTURE §1 · GLOSSARY

### Amendment 2026-11-24 — 원본의 `W-n` · `T-n` 글자는 글자로 (#101)

이슈 #101의 제안대로(실행 세션이 계획에서 정함 · PR 검토로 확정). 원본 위키의 `W-2` · `W-9`(미국 세금 서식 이름) 같은 글자가 적용 뒤
Atrium의 엉뚱한 `W-n`으로 링크되고 `mentions`가 되던 것을 막는다. ⑤의 "`W-n` · `T-n` 글자 수" 보고만으로는 고칠 길이 없었다.

- **이스케이프 표기 `W\-2`**(하이픈 앞 역슬래시 — 마크다운의 이스케이프): 참조가 아니다. 참조 규칙(`core/domain/references.py`)의
  정규식이 하이픈을 글자 그대로 요구하므로 lint · `mentions`는 세지 않고, 콘솔 렌더러는 같은 모듈의 `ESCAPED_REFERENCE`로 `W-2`라고만
  그린다(링크 없음 · 코드 안은 쓴 그대로). 가져오기 밖의 보통 쓰기(콘솔 · MCP)도 같은 표기로 서식 이름을 쓴다(REQ-108). 다른 마크다운
  뷰어도 `W\-2`를 `W-2`로 보인다. 검색 색인도 마크다운 필드를 보이는 대로 담는다(`shown_references` — 렌더러와 같은 펜스 · 코드 스팬
  규칙) — `W-2`로 찾으면 `Form W-2`를 보이는 페이지가 나오고 발췌도 그 글자로 보인다(REQ-028).
- **`import convert`는 맨 글자를 이스케이프한다**: 렌더러가 맨 글자로 링크할 `W-n` · `T-n`만(`escape_references` — 펜스 · 인라인 코드 ·
  링크의 대상과 글자 · URL 안은 그대로라 쓴 링크는 계속 이어진다) `W\-n`으로 쓰고, 보고에 `W-n / T-n text escaped: <수> in <페이지 수>`
  한 줄을 낸다. 판정은 옵시디언이 아니라 Atrium의 규칙이다 — 4칸 들여쓴 줄도 Atrium에서는 글이므로 이스케이프한다.
- **`--keep-ids`**: 정말로 Atrium id를 쓰는 볼트를 위해 지금까지처럼 남기고 같은 수를 `kept as references`로 보고한다.
- **`import plan`**: ⑤의 `W-n / T-n text`에 이스케이프된 글자 수(`escaped`)를 함께 보이고, 묶음의 자리표시자 링크(`atrium-import:` — 적용하면
  새 페이지 id가 된다) 안의 글자는 더는 세지 않는다.

Affects: core/domain/references.py · app/web/markdown.py · core/service/records.py · core/domain/import_plan.py · ops/import_obsidian.py ·
ops/imports.py · docs/official/(REQUIREMENTS REQ-028 · REQ-108 · RUNBOOK §6.10 · §6.12 · SCREENS SCR-077)
