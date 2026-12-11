> 요약: 배포 형태는 systemd 서비스가 아니라 OCI 컨테이너 이미지 1개(멀티 아키텍처 · 데이터 볼륨 `/data` 하나)이고, 호스트에는 compose 파일과 `atrium-ctl` 스크립트만 두어 설치·업데이트·롤백을 버전 태그 한 줄로 하며, TLS는 프런트 도어(Caddy 사이드카 · 터널 · 호스트 프록시 중 하나)가 맡는다.

## ADR-005: 배포 형태 — 컨테이너 이미지 1개 + 데이터 볼륨 1개 (systemd 대비)

> **유형**: 결정-로그 · **정본여부**: 정본 · **갱신**: 2026-12-11

Status: Accepted · Date: 2026-11-16

### Context

브리프 §6 미결정 "컨테이너 1개 / systemd 서비스"를 ADR로 비교한다. 기준: ① 1~2GB 메모리 VM ② 설치할 호스팅이 제각각(우분투 버전 ·
PaaS · NAS · macOS 호스트) ③ 운영·유지보수 품 최소화 ④ 한 줄 설치·업데이트·롤백 ⑤ 호스트 이전이 설치의 리허설(ADR-016 ④).
이전 프로젝트의 systemd 운영은 유닛 파일이 `git pull`로 따라오지 않아 조용히 기능만 실패하는 사고가 반복됐고, 유닛 수가 늘수록
유지 비용이 컸다(플레이북 §7).

### 대안 비교

| 기준 | ⓐ **컨테이너 이미지 1개** | ⓑ systemd + venv(uv) |
|---|---|---|
| 호스트 OS 차이 | 이미지 안 Python·라이브러리 고정 — 호스트는 Docker/Podman만 | 호스트 Python 버전·OS 패키지에 좌우(오래된 우분투는 3.11 없음) |
| 설치 호스팅 범위 | VM · Mac(colima) · PaaS(컨테이너 실행형) · NAS | systemd 있는 리눅스 VM만 · Mac은 launchd 따로 |
| 설치 | Docker 설치 + compose 파일 + `up` | Python·uv 설치 + 클론 + lock 설치 + 유닛 설치 |
| 업데이트 | 이미지 태그 교체 · 재시작 | `git fetch` + checkout + lock 재설치 + 유닛 재설치 판정 |
| 롤백 | 직전 태그로 교체(이미지가 캐시에 있음) | 직전 태그 checkout + venv 재구성 |
| 메모리 | Docker 데몬 ≈ 50~100MB 추가 | 추가 없음 |
| 빌드·배포 채널 | 이미지 레지스트리 필요(CI가 빌드) | git 접근만 |
| 재현성 | 개발·macOS 호스트·VM·모든 설치가 같은 이미지 | 호스트마다 venv가 다름 |

### Decision

① **배포 단위 = OCI 이미지 1개** `atrium:<semver 태그>`(linux/amd64 + linux/arm64). 베이스 `python:3.11-slim`, 비루트 사용자,
앱 프로세스 1개(uvicorn 1 worker), 데이터는 볼륨 `/data` 하나(ARCHITECTURE §3), 포트는 컨테이너 안 8080.
② **호스트에 두는 것은 둘뿐**: `/opt/atrium/compose.yaml`(정본은 repo `ops/deploy/compose.yaml`)과 `atrium-ctl`(정본 `ops/deploy/atrium-ctl`).
`atrium-ctl install <tag> --domain <host>` · `update <tag>` · `rollback` · `status` · `backup-now` · `logs`.
③ **업데이트 = 태그 교체 → 시작 → `/healthz` 60초 확인 → 실패면 직전 태그로 자동 복귀.** 직전 태그는 `/opt/atrium/.env`에 남긴다.
DB 스키마를 올리는 릴리스는 시작 때 마이그레이션 전 백업을 만든다(ADR-002 ④). 롤백은 직전 태그 + 그 백업 복원이고,
`atrium-ctl rollback`이 둘을 함께 한다. 앱은 자기보다 높은 스키마 버전을 보면 시작을 거부한다(데이터를 망치지 않는다).
④ **TLS·공개 주소는 프런트 도어**가 맡는다 — 앱은 평문 HTTP를 localhost에만 연다. 지원하는 프런트 도어 3종: (a) compose의
Caddy 사이드카(공인 IP + 도메인이 있는 VM — 자동 인증서) (b) 터널(Cloudflare Tunnel · Tailscale Funnel — macOS 호스트 · 공인 IP 없는 곳)
(c) 호스트의 기존 리버스 프록시·PaaS 라우터. "프로세스 1개"는 앱 프로세스를 뜻하고 프런트 도어는 표준 인프라 구성 요소로 본다.
⑤ **이미지 배포 채널**: CI가 릴리스 태그에서 빌드해 **공개 컨테이너 레지스트리**(GHCR)에 올린다. 설치·업데이트는 태그를 받아
`atrium-ctl`로 한다 — 호스트에 레지스트리 자격증명이 필요 없다. 코어는 오픈소스라(ADR-017) 공개 이미지가 가장 간단한 길이다.
   - 레지스트리에 닿지 못하는 호스트는 `docker save | ssh <host> docker load`로 이미지를 넘기고, `atrium-ctl`은 호스트에 이미 올라온
     태그만 쓴다.
   - 확장(ADR-017 ⑥)을 담은 이미지의 배포는 그 확장이 정한다.
⑥ 소스 실행(`uv run`)은 개발과 macOS 호스트 첫 단계용이다(ADR-016 ①). 이미지는 VM 이전 전에 만들고, macOS 호스트를 먼저 이미지로
바꿔 설치를 리허설한다. 첫 사용이 패키징을 기다리지 않게 하려는 순서다.

### Rationale

설치형(사용자의 호스팅에 설치, 유지보수 최소)에서 가장 큰 위험은 호스트마다 다른 런타임이다. 이미지는 그 변수를 없애고, 업데이트·
롤백을 "태그 하나"로 줄인다. 데몬 메모리(≈100MB)는 1GB VM에서도 감당 가능한 비용이다(앱 목표 상시 ≤300MB + Caddy ≈30MB).
systemd는 유닛·venv·Python 버전의 호스트별 차이가 설치 수만큼 늘어나는 운영 품이다.

### Amendment 2026-12-01 — 첫 리눅스 설치: Cloudflare Tunnel · `docker save | ssh` · 호스트 준비 (#179)

메인테이너 승인 2026-12-01(이슈 #179 — 2026-12-03 범위 갱신 포함). 첫 리눅스 설치를 앞두고 ②④⑤⑥을 이렇게 고친다.

- ② 설치 명령은 `--domain`이 아니라 `--base-url URL`을 받는다(#178 as-built: `atrium-ctl install <tag> --base-url https://…`). 공개 주소의 정본은
  설정 `server.base_url`이고, Caddy 프로필의 인증서 이름(`ATRIUM_DOMAIN`)은 그 주소의 호스트에서 얻는다.
- ④ 첫 리눅스 설치의 프런트 도어는 (b) 터널, 그중 **Cloudflare Tunnel**이다. 호스트의 `cloudflared` 서비스가 공개 호스트명을
  `http://127.0.0.1:<port>`(atrium-ctl이 루프백에만 연 포트)로 넘긴다. 들어오는 포트는 SSH 22 하나다(ufw · fail2ban). 터널 토큰은 호스트의
  root 전용 파일에만 두고 명령줄 · 로그 · 레포에 남기지 않는다. (a) Caddy 사이드카는 compose 프로필로 함께 싣되 실제 도메인으로 확인하지 않았다.
  Tailscale은 기본 설치에 넣지 않는다. 이 첫 설치에는 ADR-016 ③의 "VM 기본 = Caddy"를 적용하지 않는다.
- ⑤ 공개 레지스트리는 오픈소스 공개 결정을 기다린다. 그때까지 기본 채널은 `docker save | ssh <host> docker load`다(RUNBOOK §6.20 · §7.3).
- ⑥ macOS 호스트는 소스 실행으로 남는다 — 이미지로 바꾸지 않는다. 설치 리허설은 로컬 리눅스 VM에서 하고(RUNBOOK §4.2), 그다음이 첫 VPS다
  (1GB · Ubuntu 24.04 · amd64).
- 호스트 준비는 `ops/deploy/linux/prepare-host.sh`(Ubuntu 24.04 · 멱등 · 무인 cloud-init user-data로도 실행 · 잠금 방지 가드 — RUNBOOK §7.2),
  오프사이트 복사는 macOS와 같은 `copy-backups.sh`를 systemd 타이머로 돈다(§7.8).
- Rationale의 메모리 추정(앱 ≤ 300MB + 데몬 ≈ 100MB)은 로컬 VM 리허설(arm64)에서 처음 쟀다 — RUNBOOK §4.2. 1GB amd64 실측은 첫 VPS에서 한다.

Affects: ops/deploy/(Dockerfile · compose.yaml · atrium-ctl · linux/) · .github/workflows(이미지 빌드) · INFRA · RUNBOOK
