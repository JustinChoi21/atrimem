# INFRA — 환경 · 배포 · 자원

> **유형**: 정본-스펙 · **정본여부**: 정본 · **갱신**: 2026-12-03

## 1. 환경 3분리

| 환경 | 어디 | 코드 | 데이터 | 누가 올리나 |
|---|---|---|---|---|
| LOCAL | 개발자 머신 | 작업 브랜치 | 합성 픽스처 | — |
| TEST | (스택) | `dev` 추종 | 경계 내 스모크 | 개발 세션(위임) — `ops/deploy/` |
| PROD | (스택) | 릴리스 태그 | 실데이터 | 사람만 |

- TEST는 설치마다 고른다 — 한 사람이 쓰는 설치에는 두지 않아도 된다(RUNBOOK §1).

## 2. 배포 채널 (read-only pull · 태그 릴리스 · 롤백 = 직전 태그)

- 리눅스 호스트: 이미지는 레지스트리 없이 `docker save | ssh <host> docker load`로 넘기고 `atrium-ctl update <tag>` · `rollback`으로 바꾼다
  (ADR-005 Amendment 2026-12-01 ⑤ · RUNBOOK §7.3 · §7.7). 공개 레지스트리는 오픈소스 공개 결정 뒤.

## 3. 자원 인벤토리 · 비용 기준선

| 자원 | 단계 | 역할 | 배포 파일 | 비용 |
|---|---|---|---|---|
| macOS 호스트 | ADR-016 ① 0a | PROD 역할 — 소스 실행 · launchd 상시 실행 · 운영 데이터 폴더(체크아웃 밖) · 백업 별도 위치 복사 | `ops/deploy/macos/` (RUNBOOK §6) | 추가 없음 |
| Tailscale Funnel | ADR-016 ① 0a | 프런트 도어 — 공개 HTTPS(`*.ts.net`) → `127.0.0.1:<port>` | 명령만(RUNBOOK §6.3) | 무료 |
| 리눅스 VM 호스트 | ADR-005 Amendment 2026-12-01 | PROD 역할 — Ubuntu 24.04 · 1GB · 이미지 + compose + `atrium-ctl` · 데이터 볼륨 `atrium-data` · 스왑 1GB · 들어오는 포트는 SSH 22뿐(ufw · fail2ban) · 오프사이트 복사는 systemd 타이머 | `ops/deploy/linux/` · `ops/deploy/compose.yaml` · `ops/deploy/atrium-ctl` (RUNBOOK §7) | VPS 월 정액 — 1 vCPU · 1GB · 25GB급은 공급자 공개 요금으로 월 약 $6(2026-12 · 공급자 백업 옵션은 별도) |
| Cloudflare Tunnel | ADR-005 Amendment 2026-12-01 ④ | 프런트 도어 — 공개 호스트명(자기 도메인 · DNS가 Cloudflare) → 호스트의 `cloudflared` → `127.0.0.1:<port>` | `prepare-host.sh`가 설치 · 토큰은 호스트의 root 전용 파일(RUNBOOK §7.5) | 무료 플랜(도메인 비용 별도) |

## 4. 복구
