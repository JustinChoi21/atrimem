> 요약: 이 저장소는 프로젝트 킷(레이어 규칙·문서 거버넌스·CI 게이트·세션 워크플로)을 채택하며, 레이어 표와 정책 스캔은 ADR로만 바꾼다.

## ADR-001: 프로젝트 킷 채택 — 레이어 규칙 · 문서 거버넌스 · CI 게이트
Status: Accepted · Date: 2026-11-16
Decision: ① 모듈 레이어는 `core/contracts`(stdlib만) → `core/*` → `app/`(조립은 `app/wiring.py` 한 곳) →
`ops/`의 하향 의존만 허용하고 `tests/test_import_rules.py`가 강제한다. ② 제3자 라이브러리는 어댑터 파일에만
import한다(같은 테스트의 THIRD_PARTY_ALLOWED). ③ 코드에 넣지 않기로 한 능력(구조적 부재)은
REQUIREMENTS §1에 적고 `tests/test_policy_scan.py`가 강제한다. ④ 정본 문서는 `docs/INDEX.md`가 등재한
official 세트 + 이 ADR 로그이며, 헤더 1줄(유형·정본여부·갱신 날짜)을 갖는다. ⑤ CI는 `verify` 단일 잡이고
dev HEAD의 green이 TEST 배포 게이트다. ⑥ 이 표·정책·게이트를 바꾸는 변경은 같은 PR에 ADR을 단다.
Rationale: 규칙을 사람의 기억이 아니라 CI 테스트에 두면 병행 세션·다른 도구·다른 기기에서도 같은 규칙이
집행된다. 레이어와 정책을 ADR로만 바꾸게 하면 "편의상 한 줄" 예외가 쌓이지 않는다.
Affects: tests/test_import_rules.py · tests/test_policy_scan.py · tests/test_doc_headers.py · .github/workflows/ci.yml · docs/INDEX.md

### Amendment 2026-11-18 — `core/service`·`core/domain`의 엔진 조립 의존 (I-02 · ARCHITECTURE §2)

- ①의 `core/*` 규칙(→ `core.contracts` + 자기 패키지)에 예외 두 줄을 더한다. 쓰기 함수 `core/service`는
  `core.registry` · `core.domain` · `core.store`를, 타입 고유 규칙 `core/domain`은 `core.registry`를 import해도 된다.
  그 밖의 `core/*` 사이 import는 계속 금지다. `core/registry`는 `core.contracts`만 쓴다.
- 같은 PR에서 `tests/test_import_rules.py`의 "자기 패키지" 판정을 `core.<패키지>` 단위로 좁혔다. 이전 판정은 최상위
  `core`만 비교해서 `core/*` 사이의 모든 import를 통과시켰다(규칙이 집행되지 않았다).
