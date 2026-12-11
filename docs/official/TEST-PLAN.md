# TEST-PLAN

> **유형**: 정본-스펙 · **정본여부**: 정본 · **갱신**: 2026-11-16

## 1. 검증 게이트

검증 4종(pytest · ruff check · ruff format · mypy) 전부 green이어야 커밋. 문서 전용 변경은 축소 게이트 2종.

## 2. 마커

- 계층: 마커 없음 = `unit`(순수 함수) · `integration`(앱·DB·HTTP 클라이언트) · `browser`(실브라우저 — 야간·릴리스 전만).
- 경계: `llm`(실 LLM 호출 — CI 제외) · `real_data`(실데이터 경계 — CI 절대 제외).
- 규칙: HTTP 클라이언트 없이 쓸 수 있는 테스트는 그렇게 쓴다 · 앱 조립 fixture는 `tests/conftest.py` 한 곳 · PR 본문 `Tests: +N (사유)`(Δ≥100) · 시간 예산 = PR CI 5분 · 전량 10분(초과한 PR의 다음 PR이 갚는다).
- 선택 실행: 테스트 3,000개 또는 PR CI 5분 초과 시 `ops/affected_tests.py`로 PR은 영향 테스트만, dev push는 전량.

## 3. CI · 공급망 규범

- CI는 `verify` 단일 잡 · 과금은 잡별 분 올림 · `timeout-minutes` 필수 · 보호 브랜치 push는 취소 불가.
- 런타임 의존성 추가 = 사유(무엇·왜·대안·네트워크/발송 능력) 주석 + lock 재생성 + pip-audit.

## 4. 수동 회귀 런시트 (TC-001~)

| TC | 화면/기능 | 절차 | 기대 |
|---|---|---|---|
