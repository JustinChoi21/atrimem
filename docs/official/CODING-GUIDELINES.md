# CODING-GUIDELINES

> **유형**: 정본-스펙 · **정본여부**: 정본 · **갱신**: 2026-11-26

## 1. 모듈 경계·의존 규칙

정본은 `tests/test_import_rules.py`의 표다. 표를 바꾸면 같은 PR에 ADR.

## 2. 레포 레이아웃

`atrium/core/`(공용 엔진) · `atrium/app/`(프로젝트 전용 조립) · `atrium/cli/`(운영 CLI) · `ops/`(개발 스크립트·생성기·배포 파일) · `tests/`(합성 전용) · `docs/`

## 3. 코딩 원칙

- 결정론 우선 · Python 3.11 · stdlib 우선 · SRP · 함수 50줄 이하 · 명명 상수 · 명시적 에러 처리.
- 새 기능·버그픽스에는 behavior-based 네이밍의 합성 테스트 동반. 로직은 순수 모듈을 직접 테스트하고 라우트 테스트는 배선 확인용 한 벌만(TEST-PLAN §2).
