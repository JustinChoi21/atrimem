> 요약: Atrium은 macOS 호스트에서 소스로(launchd) 또는 리눅스 VM에서 컨테이너 이미지로 돈다. 공개 HTTPS는 터널(Tailscale Funnel · Cloudflare Tunnel)이나 자기 도메인 + Caddy로 열고, 호스트를 옮기는 절차는 설치 절차와 같다(백업 → 새 호스트에서 복원).

## ADR-016: 호스팅 선택지 — macOS 호스트(소스 실행) 또는 리눅스 VM(이미지)

> **유형**: 결정-로그 · **정본여부**: 정본 · **갱신**: 2026-11-23

Status: Accepted · Date: 2026-11-23

### Context

Atrium은 설치형이다(ADR-005). 로컬 MCP 클라이언트(Claude Code · Claude 데스크톱)는 로컬 주소로 붙지만, MCP 웹 커넥터(Claude 앱 ·
ChatGPT)는 공개 HTTPS 주소와 상시 켜진 서버가 필요하다. 소스 실행은 컨테이너 패키징보다 먼저 쓸 수 있고, macOS에는 Docker
Desktop 대신 colima 같은 런타임이 있을 수 있다. 이 ADR은 옛 ADR-009의 기술 부분을 공개용으로 다시 쓴 것이다(#79).

### 대안

| 축 | 안 | 판단 |
|---|---|---|
| macOS 호스트 실행 | ⓐ 처음부터 이미지 | 첫 사용이 패키징(Dockerfile · compose · `atrium-ctl`)을 기다린다 — 기각 |
| | ⓑ **소스 + launchd로 시작 → 이미지가 준비되면 전환** | 채택 — 전환 자체가 설치 리허설이 된다 |
| 공개 HTTPS | ⓐ Tailscale Funnel | 도메인 불필요(`*.ts.net`) · 호스트가 바뀌면 주소가 바뀐다 |
| | ⓑ Cloudflare Tunnel | 고정 호스트명(자기 도메인) · 도메인 DNS가 Cloudflare에 있어야 한다 |
| | ⓒ 자기 도메인 + Caddy 사이드카 | VM에서 기본(ADR-005 ④a) |

### Decision

① **macOS 호스트**
   - 0a: 소스 실행(`uv run`, launchd가 상시 실행 · 재시작 — `ops/deploy/macos/`). 공개 HTTPS는 ②의 터널로 연다.
   - 0b: 컨테이너 이미지가 준비되면 이미지로 바꾼다. 같은 데이터 폴더를 볼륨으로 넘긴다.
   - 공통: 데이터 폴더는 어떤 체크아웃 안에도 두지 않는다. 백업은 별도 위치로 매일 복사한다. 개발용 실행과 운영 실행은 데이터 폴더를 분리한다.
② **공개 HTTPS**는 Tailscale Funnel · Cloudflare Tunnel · 자기 도메인 + Caddy 중에서 고른다. 주소가 바뀌면 MCP 커넥터를 다시 연결한다.
   공개 주소가 없는 설치에는 로컬 MCP 클라이언트만 연결된다.
③ **리눅스 VM**: 메모리 1~2GB · x86_64 또는 arm64 · Ubuntu LTS. 프런트 도어 = Caddy 사이드카(ADR-005 ④a) + 자기 도메인.
④ **호스트 이전 = 설치 절차**: 새 호스트에 설치 → 옛 호스트에서 `atrium backup` → 새 호스트에서 `atrium restore` → 주소 전환 →
   MCP 연결 재등록(주소가 바뀌면) → 데이터 확인 체크리스트 → 걸린 시간 · 막힌 곳을 RUNBOOK §4.2 실적 원장에 기록한다.
⑤ VM 생성 · DNS 변경은 사람이 한다(콘솔 · 비용 발생).

### Rationale

소스 실행으로 먼저 쓰기 시작하고, 이미지 전환과 호스트 이전을 같은 백업 형식으로 하면 이전마다 설치 절차를 그대로 연습한다.
1~2GB VM은 앱(≤300MB) + Docker + Caddy를 여유 있게 담는다.

### 미결

- VM 1GB로 충분한지 — 상시 메모리 측정(≤512MB) 뒤에 정한다. Caddy 자동 인증서에는 자기 도메인이 필요하다.

Affects: INFRA §1·§3 · RUNBOOK §4.2 · §6 · ops/deploy/
