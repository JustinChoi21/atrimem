# RUNBOOK — 운영 · 배포 · 복구

> **유형**: 운영-런북 · **정본여부**: 정본 · **갱신**: 2026-12-11

## §1 TEST 반영 (dev HEAD green → TEST pull)

- TEST 환경은 설치마다 고른다. 한 사람이 쓰는 설치에는 두지 않아도 된다 — 반영 전 확인은 로컬 실행 확인(임시 데이터)이 맡고, 운영에서는
  반영 전 백업 · 마이그레이션 전 스냅샷(§5) · 직전 태그나 커밋으로 되돌리기(§3 · §6.2 6)가 안전장치다.

## §2 릴리스 (검증 게이트 → dev→main PR → annotated 태그 → PROD checkout) — 사람 전용

## §3 롤백 (직전 태그)

## §4 실적 원장

### §4.1 릴리스

| 태그 | 날짜 | 포함 PR | TEST 검증 | PROD 반영 |
|---|---|---|---|---|

### §4.2 설치 · 이전 · 복원 리허설 (PRD M4 · M5 · ADR-016 ④)

한 줄 = 한 번의 작업. `작업`은 설치 · 이전 · 복원 리허설 · 업데이트 · 복구 중 하나. `걸린 시간`은 첫 명령부터 확인 끝까지(DNS 대기 제외),
`막힌 곳`은 다음 번 절차를 고칠 거리다. 실명 · 실제 호스트명은 쓰지 않는다(`<your-machine>` 같은 자리표시자).

| 날짜 | 작업 | 환경 | 코드(태그·커밋) | 걸린 시간 | 결과 | 막힌 곳 · 고친 절차 |
|---|---|---|---|---|---|---|
| 2026-12-03 | 설치 리허설(§7 — 준비 → 설치 → 업데이트 → 롤백 · 오프사이트 타이머) | 로컬 VM: lima(vz) · Ubuntu 24.04.5 **arm64** · 1 CPU · 메모리 955MB · 디스크 20GB · 스왑 1GB(스크립트가 만듦) · 터널 없음(대리 프록시) | 이미지 `0.1.0-a84fda6`(#179 브랜치 = dev + #178) · Docker 29.10.1 · Compose v5.8.1 | 준비 250초(첫 실행 — 보안 업데이트 104개 포함) + 키 로그인 뒤 3초 · 이미지 넘기기 1초(64MB) · 설치 → healthy 3초 · update 2초 · 깨진 update 복귀: 바로 끝나는 릴리스 3초, 답 없는 릴리스 68초 · rollback 2초 | 목표: 상시 ≤ 500MB **충족**(아래) · 설치 → healthy ≤ 10분 **충족** · 깨진 update — 실패를 60초 안에 알아채고 곧바로 되돌리기 시작(직전 태그까지 약 70초 — 메인테이너 결정 2026-12-03) **충족**: 바로 끝나는 릴리스 3초, 답 없는 릴리스 68초(60초 대기 + 정지 5초 + 시작) · 데이터 그대로 **충족**(DB 지문 같음) | `prepare-host.sh`의 apt 대기가 늘 떠 있는 `unattended-upgrade-shutdown`을 apt 작업으로 봐서 멈춤 → 명령줄로 가림(고침). 재부팅이 `/tmp`를 비움 → 스크립트를 `/usr/local/sbin/atrium-prepare-host`에 둔다(§7.2). 실제 `cloudflared` · 1GB amd64 실측은 첫 VPS에서 |

- 2026-12-03 VM 리허설 메모리(arm64 — amd64 VPS에서 다시 잰다). **설치 10분 뒤 유휴**(프록시 · 터널 없음): 호스트 사용 389MB / 955MB(available 565MB) ·
  스왑 사용 5MB. 프로세스별 RSS: atrium 앱 112MB(컨테이너 cgroup 98MiB / 한도 512MiB) · `dockerd` 96MB · `containerd` 56MB · `containerd-shim` 11MB ·
  `docker-proxy` 5MB · `fail2ban-server` 27MB — 합계 307MB. 기본 OS: `sshd` 19MB · `systemd-journald` 17MB. 준비 전 깨끗한 VM은 사용 약 230MB.
  **읽기 · 쓰기 뒤**(MCP로 작업 20개 만들기 · 목록 · 검색 · 로그인 화면 5번): 호스트 사용 393MB · 스왑 7MB · 앱 112MB. `cloudflared`는 토큰이 없어 돌지 않았다 —
  **재지 못함**(첫 VPS에서 잰다). `--trim-services`가 `multipathd` · `ModemManager` · `udisks2`를 껐다.
- 같은 날 확인한 것: 두 번째 · 세 번째 `prepare-host.sh` 실행은 `0 step(s) changed`(재부팅 뒤 포함) · 키 로그인 전에는 `ssh` · `firewall`이 미뤄지고(exit 3)
  로그인 뒤에 됨 · 바깥(맥 → VM 주소)에서 22만 열리고 다른 포트(시험용 8099)는 막힘, ufw를 끄면 열림 · 비밀번호 로그인 `Permission denied (publickey)` ·
  sshd 실패 5번에 fail2ban 차단 · cloud-init user-data(35KB)가 `cloud-init schema`를 통과하고 그 `runcmd`가 exit 0 · 가짜 토큰이 출력 · 로그 · 저널 ·
  프로세스 목록 어디에도 없음(`cloudflared`는 `Provided Tunnel token is not valid`로 거절) · 오프사이트 타이머가 로컬 폴더 rclone 원격으로 봉인본 2개를
  올리고, 같은 요일 슬롯을 새로 만든 뒤 다음 타이머 실행이 원격 사본을 바꿈(해시가 새 원본과 같음 · 파일 2개 그대로) · 상태 파일 주인이 10001이라 앱이 읽음 ·
  `restore-check` `match` · 봉인본 `restore --force --identity-stdin`으로 복원(§7.7). 대리 프록시(`X-Forwarded-For` · `CF-Connecting-IP`를 방문자 주소
  하나로 붙임)를 거친 로그인: 방문자 A는 5번 틀린 뒤 6번째가 429, 다른 방문자 B는 401 — 방문자마다 센다. 목록이 두 주소(`<왼쪽>, <오른쪽>`)면
  앱은 오른쪽 끝 주소를 방문자로 쓴다(재현). Cloudflare 엣지는 접속한 주소를 오른쪽 끝에 붙이므로 실제 설치에서는 그것이 방문자 주소다 — 가짜
  `X-Forwarded-For`를 보내 로그를 보는 확인은 첫 VPS에서 한다(§7.5 4).

## §5 백업 · 복원 · 설치 (데이터 폴더 — ARCHITECTURE §3 · §10)

명령은 repo 루트에서 `uv run python -m atrium.cli [--data DIR] <명령>`이다. `--data`가 없으면 `$ATRIUM_DATA`, 그것도 없으면 `./data`.

- **설치**: `init` — 데이터 폴더 · `secrets/`(0700) · 세션 키(0600) · 합성 예시 설정을 만들고 스키마를 최신으로 올린다. 다시 실행해도
  있는 것은 그대로 둔다. 설정이 틀리면 키와 이유를 출력하고 DB를 만들지 않는다. 팀원이 아직 없으면 설정의 `[[bootstrap.users]]`를
  팀원으로 만들고(사람마다 커밋 하나 — `created member P-1 (commit #1)`), 팀원이 있으면 건너뛴다.
- **콘솔 실행**: `serve [--host 127.0.0.1] [--port 8000]` — 마이그레이션을 적용(스냅샷 먼저)한 뒤 콘솔을 띄운다. `GET /healthz`가
  `{"status":"ok"}`이면 정상이다(버전은 공개 응답에 없다). 팀원은 `/login`으로 들어온다.
- **팀원 초대 · 비밀번호 재설정**(Settings › Users 전까지): `user invite <email> --name "<이름>" [--role member|admin] [--by P-<n>]`은
  새 이메일이면 팀원을 만들고 첫 비밀번호 링크를 출력한다. 이미 있는 팀원이 비밀번호가 없으면 링크만 다시 낸다.
  `user reset <email> [--by P-<n>]`은 새 비밀번호 링크를 낸다. 링크는 72시간 · 한 번이고, 새 링크가 이전 링크를 대신한다.
  Atrium은 메일을 보내지 않는다 — 출력된 링크를 관리자가 직접 전한다(링크는 다시 볼 수 없다). `--by`는 행위자가 될 활성 관리자이며,
  활성 관리자가 하나면 생략한다. 링크로 비밀번호를 정하면 그 팀원은 모든 기기에서 로그아웃된다.
- **MCP 연결 토큰**(Settings › Connections 전까지 — ADR-006 ④): `token create <email|P-n> --name "<클라이언트 이름>" --scope read|write|capture
  [--expires-in-days N]`가 개인 액세스 토큰을 한 번 출력한다(기본 만료 90일 · 최대 3650일 · 만료 없는 토큰은 새로 만들 수 없다 — #199 ·
  다시 볼 수 없다). `token list [<email|P-n>]`은
  원문 없이 목록을, `token revoke <id>`는 즉시 폐기한다. 목록에는 OAuth 연결(웹 커넥터가 동의 화면에서 받은 것)도 `oauth-<n>`으로 나오고
  `token revoke oauth-<n>`이 끊는다. 팀원을 비활성화하면 그 팀원의 토큰과 OAuth 연결은 바로 무효다. Claude Code에서는
  `claude mcp add --transport http atrium <server.base_url>/mcp --header "Authorization: Bearer <token>"`으로 붙는다
  (토큰은 그 사람의 기기 설정에만 둔다). `[mcp] enabled = false`면 `/mcp`는 404다.
- **메모 수집 토큰**(ADR-022 · #133): `--scope capture` 토큰은 `POST /capture`로 수집함에 메모를 더하는 일만 한다 — 읽기 · `/mcp` ·
  콘솔 화면은 401이다. 발급 · 목록 · 폐기와 절차는 §6.17.
- **OAuth(Claude 앱 · Cowork · ChatGPT 웹 커넥터 — ADR-006 ⑤)**: 설정 `[mcp] oauth = true` + 재시작. `server.base_url`이 커넥터가 닿는 공개
  HTTPS 주소여야 한다(issuer · 메타데이터 · 리디렉션이 모두 이 주소를 쓴다). 커넥터에는 `<server.base_url>/mcp`만 넣으면 커넥터가 등록·인가를
  스스로 하고, 팀원은 동의 화면(SCR-092)에서 범위를 고른다. 실제 커넥터 연결 절차와 결과는 운영 개시(I-11) 때 이 절에 적는다.
- **DB 파일 권한**: `atrium.sqlite`와 `-wal`·`-shm`, `backups/`의 스냅샷은 모두 0600이다. 앱과 CLI가 DB를 열 때마다 다시 좁힌다.
- **백업**: `serve`가 도는 동안 앱이 스스로 매일 만든다 — 5분마다 확인해, 설정 `[backup] daily_at`(회사 시간대)이 지났는데 그 뒤의
  아카이브가 없으면 만든다(잠들었거나 꺼져 있던 Mac은 다음 확인 때 따라잡는다). 손으로는 `backup`. 둘 다 `backups/atrium-<요일>.tar.gz`(0600)를
  쓰고, `[backup] slots`(1~7, 기본 7)보다 오래된 요일 아카이브를 정리한다. 성공은 stdout에 `daily backup written: …`, 실패는 stderr에
  `daily backup failed (will retry): …`로 남고 앱은 계속 돈다. 비밀값이 들어 있으므로 바깥에 둘 때는 민감물로 다룬다.
- **백업 봉인(age — ADR-020)**: 설정 `[backup] recipients = ["age1…"]`(공개키 — 여러 개 가능)를 넣으면 아카이브가
  `backups/atrium-<요일>.tar.gz.age`(age로 봉인) + `atrium-<요일>.json`(평문 사이드카 — 시각 · 해시 · 키 지문)이 된다. 서버에는 `age`(1.1 이상 —
  시작 때 `age --version`으로 확인) 명령이 PATH에 있어야 한다. 없거나 실패하면(시간 초과 포함) 백업이 실패하고 평문 파일은 생기지 않는다 —
  평문으로 돌아가는 길은 없다. 서버는 그래도 뜨고 `atrium.err.log`에 이렇게 남긴다:
  `WARNING: backups cannot be sealed: age is not installed (or not on PATH) but [backup] recipients are set — …` ·
  `WARNING: Atrium is running, but every backup fails until age works — backups are never written unencrypted (ADR-020)`. 그 뒤 5분마다
  `daily backup failed (will retry): …`가 이어진다. 손으로 하면 `atrimem backup: age is not installed …` · exit 1. 이 경고가 보이면 `age`를
  고치고(§6.1) 재시작한다. 봉인 백업이 하나 끝나면 그보다 오래된 평문 `.tar.gz`는 요일과 상관없이 모두 지워진다.
  `pre-migration-*` · `pre-restore-*` 스냅샷은 봉인하지 않는다 — 로컬에만 두고 밖으로 복사하지 않는다.
  - **키 만들기**(서버가 아닌 곳에서 해도 된다): `age-keygen` — 출력 전체(`# public key: age1…` 줄과 `AGE-SECRET-KEY-1…` 줄)를 비밀번호 관리자에
    넣고, 오프라인 사본(종이 등)을 하나 더 둔다. 파일로 저장했다면 옮긴 뒤 지운다. **비밀키를 잃으면 봉인된 백업은 되살릴 수 없다.**
    공개키는 `age-keygen -y`로 비밀키에서 다시 얻을 수 있다.
  - **켜기**: 공개키(`age1…`)만 서버의 `[backup] recipients`에 넣고 재시작(§6.2 5) → `atrium.out.log`에 `daily backup written: …tar.gz.age`
    (다음 백업 시각에) 또는 손으로 `backup` → `restore-check --sealed`가 `sealed check: ok`. 설정에 비밀키 모양을 넣으면 값을 찍지 않고 거절한다.
  - **키 바꾸기**: 새 공개키를 옛 키 **옆에** 더해 재시작 → 7일 뒤 모든 슬롯이 두 키로 봉인되면 옛 키를 빼고 재시작. 그 사이 `--sealed`는
    다른 키로 봉인된 슬롯을 `!` 경고로 보인다.
- **키 없는 점검**: `restore-check --sealed` — 슬롯마다 사이드카 · age 헤더 · 암호문 해시와 크기를 보고, 가장 새 백업이 `fresh`(마지막
  `daily_at` 뒤) · `due`(오늘 몫 아직) · `STALE`(하루 넘게 빠짐)인지 출력한다. 문제(해시 불일치 · 사이드카 없음 · 헤더 아님 · `STALE` · 봉인본
  없음)가 있으면 `sealed check: FAILED` · exit 1. 다른 키로 봉인된 슬롯(`! sealed to other keys than [backup] recipients`) · 끊긴 백업이 남긴
  `.json.next`(`! an interrupted backup left the matching sidecar as …`) · 남은 평문(`plaintext archives left (the next sealed backup removes them): …`)은
  경고만 한다. 맞는 사이드카가 없으면 `- no sidecar matches the sealed archive …` — 그 슬롯은 다음 백업이 다시 쓴다. 읽기만 하므로 언제 돌려도 된다.
- **백업 별도 위치 복사**: `ops/deploy/macos/copy-backups.sh --data <DATA> --dest <DEST>` — 아카이브(평문 `.tar.gz` · 봉인본 `.tar.gz.age` ·
  사이드카 `.json`)를 `DEST`(0700)로 복사하고 원본과 바이트 단위로 비교한다. 같은 요일 이름을 쓰므로 `DEST`도 7개가 순환한다. 매일 자동으로는
  `install.sh --backup-dest`(§6.2). 봉인하는 설치(설정에 `age1…` 키가 있거나 봉인본이 있음)에서는 평문 `.tar.gz`를 복사하지 않고
  (`sealed install: not copying N plaintext archive(s)`), `DEST`에 옛 평문 사본이 남아 있으면 `warning: <DEST> still holds N plaintext archive(s) from before
  sealing — delete them by hand`를 남긴다 — 스크립트는 지우지 않으므로 사람이 지운다. 보통 폴더(다른 디스크 · 이 Mac의 폴더)는 둘째 사본일 뿐
  오프사이트 사본이 아니다 — 오프사이트 상태를 쓰지 않으므로 Settings › System은 오프사이트를 `Off`로 보인다. `DEST`가 동기화 폴더(iCloud Drive ·
  `~/Library/CloudStorage/` 아래 Google Drive · Dropbox · OneDrive)면 그 복사가 오프사이트 사본이다 — 아래 오프사이트 복사 규칙을 따른다(#120 · §6.13).
- **오프사이트 복사**(봉인한 설치만 — #89): `copy-backups.sh --data <DATA> --remote <remote>:<path> [--dest <DEST>]` — `rclone`으로 봉인본
  `atrium-*.tar.gz.age`와 사이드카 `atrium-*.json`만 원격에 올린다(`rclone copy --files-from` — 파일 이름을 하나씩 적은 목록만 넘기므로
  평문 `.tar.gz` · `.json.next` · `pre-*` 스냅샷 · 임시 폴더는 올라갈 길이 없다). 이어서 `rclone check --one-way`로 원격과 비교한다.
  rclone 호출마다 `--timeout 5m --contimeout 60s --retries 3`. 목록 만들기 · 복사 · 비교 동안 `backups/`에 공유 잠금을 잡는다(서버 백업이
  슬롯을 바꿀 때 잡는 잠금 — 새 `.age`와 옛 `.json`이 섞여 올라가지 않는다. `perl`로 잡으며 macOS · Linux에 기본으로 있다). 백업이 60초 넘게
  잡고 있으면 이번 회차는 건너뛰고 `locked`로 기록한다 — 다음 회차가 올린다.
  **종료 코드가 아니라 최신성으로 판단한다**: exit 0은 복사와 비교가 모두 통과했을 때뿐이다 — 그때 원격은 이 기기의 모든 봉인본 · 사이드카(가장
  새 것 포함)를 갖고 있다(`off-site: N files on <remote>:<path>, remote matches · newest backup <시각>`). 아니면 exit 1과 stderr에
  `error: … off-site copy to <remote>:<path> failed: <코드> — <설명> (<자세히 — 경로 등>)` · `last passing check: <시각|never>`. 코드:
  `not_sealed` · `rclone_missing` · `lock_unavailable` · `locked` · `no_sealed_backup` · `unexpected_file` · `copy_failed` · `check_failed`.
  시도마다 `backups/offsite-status.json`(0600 — 마지막 시도 · 마지막 통과 확인 · 그때 가장 새 백업 · 원격 일치 · 오류 코드와 고정 설명)을
  다시 쓴다. **경로는 stderr 로그에만** 남고 상태 파일 · Settings › System · 주간 `lint` 보고에는 코드와 고정 설명만 나온다(보고 페이지는
  팀원 · MCP가 읽는다). 읽는 쪽은 **마지막 통과 확인**부터 26시간을 센다 — 하루 한 번 확인이면 `daily_at`과 `--copy-at` 사이나 서머타임의
  25시간 날에도 `OK`이고, 복사 작업이 멈춰 파일이 더 바뀌지 않으면 26시간 뒤 `Error`. 마지막 시도만 실패했으면 `Warning`. 원격이 가진
  백업이 오래된 것은 이 줄이 아니라 `Last backup` 줄(26시간)이 알린다. 평문 설치에서 `--remote`는 아무것도 올리지 않고 실패한다.
  로컬 복사(`--dest`)가 실패해도 오프사이트 복사는 돈다(그 실행은 exit 1). 설치 · 원격 만들기는 §6.13.
- **동기화 폴더 오프사이트 복사**(봉인한 설치만 — #120): `copy-backups.sh --data <DATA> --dest <동기화 폴더>` — 경로에 `/Library/Mobile Documents/`가
  있으면 iCloud Drive(상태 `kind: icloud`), `/Library/CloudStorage/`가 있으면 다른 동기화 클라이언트(`kind: synced`)로 본다. 그 밖의 폴더는 위의
  보통 복사다. rclone과 같은 규칙: 봉인본과 사이드카만(파일 이름 목록 — 평문 설치는 `not_sealed`로 실패하고 아무것도 넣지 않는다) · `backups/`
  공유 잠금 · 바뀐 슬롯만 `.partial`로 복사한 뒤 이름 바꾸기 · 모든 파일을 원본과 바이트 비교 · 시도마다 `offsite-status.json` · 26시간 최신성.
  출력 `off-site: N files in the synced folder <폴더>, byte-checked · newest backup <시각>`. 추가 오류 코드: `dest_failed`(폴더를 못 만들거나 0700으로
  못 바꾸거나 복사 실패) · `dest_mismatch`(사본이 원본과 다름) · `upload_stuck`(아래). **iCloud Drive는 업로드도 확인한다**: 복사 뒤 파일마다 macOS에
  업로드됐는지 묻는다(`ops/deploy/macos/upload-state.js` — `osascript -l JavaScript`로 `NSURLUbiquitousItemIsUploadedKey`를 읽는다. 메타데이터만 읽으므로
  클라우드에만 있는 파일을 내려받지 않는다). 상태 파일에 `uploaded`(업로드된 수)와 `waiting_upload`(아직 안 올라간 파일 → 처음 기다리는 것을 본
  시각)를 적는다. 다음 날 확인(처음 본 뒤 22시간 이상)에도 안 올라간 파일이 있으면 `upload_stuck` · exit 1 · `Warning`(복사와 비교는 통과했으므로
  마지막 통과 확인은 갱신된다). 업로드 상태를 못 읽으면(stderr `could not read the iCloud Drive upload state`) 모든 파일을 기다리는 중으로 센다.
  다른 동기화 클라이언트는 업로드 확인을 하지 않는다(`uploaded` · `waiting_upload`가 `null`). 동기화 폴더와 `--remote`는 함께 줄 수 없다 —
  오프사이트 사본은 하나다. 설치는 §6.13.
- **복원 리허설**: `restore-check [<archive>]` — 아카이브(없으면 지금 백업을 하나 만든다)를 `backups/` 안의 임시 폴더에 복원하고, 살아 있는
  데이터 폴더와 스키마 버전 · 테이블별 행(SQL 덤프 해시) · `config/`·`secrets/`·`skins/` 파일을 비교한 뒤 임시 폴더를 지운다. 걸린 시간과
  `match` 또는 `MISMATCH`(다른 항목 목록 · exit 1)를 출력한다. 백업 뒤에 쓰기가 있었으면 그만큼 차이로 나오므로 조용할 때 돌린다.
  봉인한 설치는 `--identity-stdin`을 붙인다(아래 복원과 같이 비밀키를 받는다).
- **복원 · 이전**: 새 데이터 폴더에 `restore <archive>`. 기존 DB를 덮을 때는 앱을 멈추고 `restore <archive> --force` — 덮기 전 DB는
  `backups/pre-restore-<시각>.sqlite`로 남는다. 복원 뒤 앱을 다시 시작하면 남은 마이그레이션이 적용된다.
  봉인본은 `restore <atrium-<요일>.tar.gz.age> [--force] --identity-stdin` — 터미널에서는 `age secret key …` 프롬프트에 비밀키 줄을 붙여 넣는다
  (화면에 보이지 않는다). 비밀번호 관리자 CLI가 있으면 파이프로 넘겨도 된다(`<관리자 CLI가 키를 출력> | … restore <archive> --identity-stdin`).
  키는 `age`에 파이프로만 넘어가고 디스크 · 환경 변수 · 셸 기록 · 로그에 남지 않는다 — 키를 명령 인자나 `echo`로 쓰지 않는다. 같은 폴더의
  사이드카가 있으면 복호화 전후 해시를 대조한다(맞는 사이드카가 없으면 거절 — 사이드카를 치우면 age 자체 검사만으로 복원한다). 복호화와 풀기는
  데이터 폴더 밖 시스템 임시 폴더에서 하고 끝나면 지운다. 복원할 기기에도 `age`가 있어야 한다.
- **월간 키 리허설**(봉인한 설치): 한 달에 한 번, 보관한 비밀키(비밀번호 관리자 사본과 오프라인 사본을 번갈아)로
  `restore-check <가장 새 atrium-<요일>.tar.gz.age> --identity-stdin`을 돌려 `match`를 본다 — 키가 살아 있고 백업이 열리는지를 함께 확인한다.
  결과를 §4.2에 한 줄. 실패하면 키 보관부터 점검한다(백업은 그 키 없이는 열 수 없다).
- **마이그레이션 롤백**(REQ-013): 직전 버전 코드로 되돌리고 그 실행의 스냅샷 `backups/pre-migration-<코어 버전>-<UTC 시각>.sqlite`(가장 새 것 —
  #147 전에 만든 것은 `pre-migration-<버전>.sqlite`)를 DB로 쓴다. 확장 마이그레이션도 같은 실행의 스냅샷 하나에 들어 있다.
- **확장과 복원**(#147): 확장 데이터가 든 백업을 그 확장이 없는 설치에 복원하면 테이블 · 행은 그대로 남고 화면 · 검색에는 안 보인다 —
  `restore`와 시작 때 `WARNING: schema namespace '<확장>' … belongs to no installed extension`이 나온다(정상). 확장을 다시 설치하고 재시작하면
  남은 마이그레이션만 적용되고 다시 보인다. 백업의 확장이 설치된 확장보다 새로우면(이름공간 버전이 더 큼) `restore` · 시작이 거절된다 —
  새 확장을 먼저 설치한다. 확장을 빼고 시작할 때는 설정의 그 확장 절(`[<절>]`)도 지운다 — 남아 있으면 `is not a known section`으로 시작을
  거절한다(#146).
- 시작 검사(SQLite ≥ 3.34 · FTS5 `trigram`)에 걸리면 메시지대로 더 새 SQLite에 링크된 Python을 쓴다.

## §6 macOS 호스트 운영 (ADR-016 ① 단계 0a — 소스 실행 + launchd + Tailscale Funnel)

자리표시자: `<PROD>` = 운영용 체크아웃(예: `~/atrium-prod`, 개발 체크아웃과 별개) · `<DATA>` = 운영 데이터 폴더(예: `~/atrium-data`, 어떤
체크아웃 안에도 두지 않는다) · `<DEST>` = 백업 복사 위치(다른 디스크 권장) · `<remote>:<path>` = 오프사이트 rclone 원격과 그 안의 폴더
(§6.13 — 이 기기의 실제 값은 레포에 적지 않는다) · `<your-machine>.<tailnet>.ts.net` = Funnel 주소.
명령의 `atrimem`(같은 명령의 다른 이름 `atrium`)은 `<PROD>`에서 `uv run python -m atrium.cli --data <DATA>`의 줄임이다.

### §6.1 준비

- Mac이 잠들지 않게 한다(시스템 설정 › 에너지 — 디스플레이가 꺼져도 자동 잠자기 방지). launchd 에이전트는 **사용자 로그인 세션**에서 돌므로
  재부팅 뒤 그 사용자가 자동 로그인되게 한다.
- `uv` · `git` · Tailscale(로그인된 상태)이 있어야 한다. 백업을 봉인하면(`[backup] recipients` — §5) `age`도 있어야 한다(`brew install age`). `install.sh`는
  설치할 때 `age`가 있는 폴더를 에이전트의 PATH에 넣으므로, `age`를 나중에 설치했으면 `install.sh`를 다시 실행한다. 오프사이트 복사(§6.13)를
  켜면 `rclone`도 있어야 한다(`brew install rclone`).
- 운영 체크아웃: `git clone <repo> <PROD>` → `git -C <PROD> checkout <tag 또는 dev>` → `cd <PROD> && uv sync --frozen`.

### §6.2 설치

1. **설정 먼저**: `<DATA>/config/atrium.toml`을 `atrium/core/config/atrium.example.toml`에서 복사해 고친다 — `company`(이름 · 시간대) ·
   `server.base_url = "https://<your-machine>.<tailnet>.ts.net"` · `[backup] daily_at` · `[[bootstrap.users]]`(첫 관리자 1명).
   `init`은 설정이 없으면 예시 설정을 만들고 그 예시 팀원을 바로 만들기 때문에, 설정을 먼저 둔다.
2. `atrimem init` → `created member P-1 …` · `ready: …`를 확인한다.
3. `bash <PROD>/ops/deploy/macos/install.sh --data <DATA> --repo <PROD> --port 8000 --backup-dest <DEST> --dry-run`으로 만들어질 plist와
   `launchctl` 명령을 본다. 이상이 없으면 `--dry-run` 없이 다시 실행한다.
   - 서버 에이전트 `com.atrium.server`: `RunAtLoad` · `KeepAlive`(죽으면 10초 뒤 재시작) · `127.0.0.1:<port>`에만 연다.
   - 복사 에이전트 `com.atrium.server.backup-copy`: 매일 `--copy-at`(기본 05:00, Mac의 시계)에 `copy-backups.sh`. `daily_at`보다 뒤로 둔다.
     `--backup-dest`나 `--offsite <remote>:<path>`(§6.13) 중 하나라도 주면 설치된다. `--backup-dest`가 동기화 폴더면 그것이 오프사이트 복사다(§6.13).
   - 로그: `~/Library/Logs/atrium/atrium.out.log` · `atrium.err.log` · `backup-copy.log`(`--log-dir`로 바꾼다). 앱은 로그 파일을 직접 쓰지 않는다.
   - `<DEST>`가 외장 디스크나 `~/Documents` 아래면 macOS가 `/bin/bash`에 전체 디스크 접근 권한을 요구할 수 있다 — `backup-copy.log`에
     `Operation not permitted`가 보이면 허용한다.
   - 이미 올라 있는 에이전트는 `bootout` 뒤 launchd에서 사라질 때까지(최대 30초) 기다렸다가 `bootstrap`하고, 실패하면 한 번 더 한다(#59).
     그래도 안 올라온 에이전트가 있으면 `error: … is NOT running`(서버가 맨 앞 — `Atrium is down`)과 exit 1로 끝난다.
4. `curl -fsS http://127.0.0.1:8000/healthz` → `{"status":"ok",…}` · `atrium.out.log`에 `daily backup written:`이 한 번 찍힌다(첫 백업).
   **설치한 에이전트가 모두 올라왔는지 확인**: `for a in com.atrium.server com.atrium.server.backup-copy com.atrium.server.lint com.atrium.server.index; do
   launchctl print gui/$(id -u)/$a >/dev/null 2>&1 && echo "up $a" || echo "DOWN $a"; done`(설치하지 않은 것은 `DOWN`이 맞다).
   설치했는데 `DOWN`이면: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<label>.plist` → 다시 `launchctl print`(서버면 `/healthz`도).
5. 재시작: `bash <PROD>/ops/deploy/macos/restart.sh` (`/healthz`가 답할 때까지 30초 기다린다 — 호스트·포트는 설치된 plist의 `serve` 인자에서
   읽고, `--port`·`--host`로 바꿀 수 있다. plist가 없으면 `127.0.0.1:8000`). 제거: `uninstall.sh`(데이터와 로그는 남는다).
6. 업데이트(소스 단계): `git -C <PROD> fetch --tags && git -C <PROD> checkout <tag> && (cd <PROD> && uv sync --frozen) && restart.sh` —
   시작 때 마이그레이션 전 스냅샷이 남는다(§5). 실패하면 직전 태그로 checkout하고 같은 순서.
   - 진입점 이동(#144): CLI는 `python -m atrium.cli`다. 그 전에 설치한 plist는 `python -m ops.atrium`을 부르며, 한 릴리스 동안 남겨 둔
     shim(`ops/atrium.py`)이 같은 CLI를 실행하므로 업데이트 직후에도 그대로 돈다. 업데이트 뒤 §6.2 3의 `install.sh`를 기존 설치 인자
     그대로(§6.8 주의 — `--lint-page` · `--index-by` · `--backup-dest` · `--offsite` 등 포함) 다시 실행해 plist를 새 진입점으로 바꾼다.
     shim은 다음 릴리스에서 지운다.
   - 패키징(#145): 이 변경이 든 버전에서 처음 `uv sync --frozen`을 하면 프로젝트가 `.venv`에 editable로 깔린다(`uv.lock`의 `atrium`이
     `editable`). 그때 빌드 백엔드(hatchling)를 한 번 받으므로 네트워크가 되는 상태에서 재시작 **전에** 한다(빠뜨려도 첫
     `uv run --frozen`이 같은 설치를 하지만, 그때 네트워크도 uv 캐시도 없으면 시작이 실패한다). plist는 그대로이고, 재시작 뒤 MCP 서버가 알리는 버전이 `0.0.0`에서 `pyproject.toml`의 버전(`0.1.0`~)으로 바뀐다.
     `uv run atrimem --version`으로도 본다.

### §6.3 공개 HTTPS — Tailscale Funnel

- 전제: tailnet 정책에 Funnel 허용(`nodeAttrs`의 `funnel`)과 HTTPS 인증서가 켜져 있어야 한다(Tailscale 관리 콘솔 — 사람이 한다).
- **열기**: `tailscale funnel --bg 8000` → 출력된 `https://<your-machine>.<tailnet>.ts.net`이 `server.base_url`과 같아야 한다.
  다르면 설정을 고치고 `restart.sh`.
- **확인**: `tailscale funnel status` · 바깥 망(휴대폰 LTE 등)에서 `https://<your-machine>.<tailnet>.ts.net/healthz`.
- **닫기**: `tailscale funnel --https=443 off`(전부 지우려면 `tailscale funnel reset`). 닫아도 앱과 로컬 접속(`127.0.0.1`)은 그대로다.
- 콘솔 쿠키는 `base_url`이 https면 `Secure`다 — 팀원은 Funnel 주소로 접속한다.

### §6.4 MCP 연결

- **Claude Code(개인 액세스 토큰)**: 관리자가 `atrimem token create <email> --name "Claude Code <기기>" --scope write`(기본 90일) → 출력된
  토큰을 그 사람에게만 전한다 → 그 사람의 기기에서
  `claude mcp add --transport http atrimem https://<your-machine>.<tailnet>.ts.net/mcp --header "Authorization: Bearer <token>"`
  (호스트 자신에서는 `http://127.0.0.1:8000/mcp`도 된다) → Claude Code에서 `/mcp`로 연결 확인 · 작업 목록을 읽어 본다.
  잃어버리면 `atrimem token revoke <id>` 후 새로 만든다.
- **Claude 앱 · Cowork(OAuth 커넥터)**: 설정 `[mcp] oauth = true` → `restart.sh` → claude.ai 설정의 커넥터에서 사용자 지정 커넥터를 추가하고
  URL에 `https://<your-machine>.<tailnet>.ts.net/mcp`만 넣는다 → 브라우저가 Atrium 동의 화면(SCR-092)으로 오면 로그인 · 범위 선택 →
  `atrimem token list`에 `oauth-<n>`이 보이면 연결된 것이다. Cowork는 같은 계정의 커넥터를 쓴다. 끊기는 `atrimem token revoke oauth-<n>`.
  결과(되는지 · 막히면 어디서 · 커넥터가 요청한 범위)는 ARCHITECTURE §11에 적는다.
- **ChatGPT(OAuth 커넥터)**: 같은 설정(`[mcp] oauth = true`) 뒤 chatgpt.com › plugins › Add custom MCP server → URL에 `…/mcp` → 인증 방식 OAuth →
  Create as a plugin. 리디렉션 주소는 이미 허용 목록에 있다(`atrium/core/auth/redirects.py` · ARCHITECTURE §11 · #63) — 따로 할 작업이 없다.
- claude.ai 커넥터는 URL만 넣으면 OAuth 메타데이터와 동적 클라이언트 등록을 스스로 찾는다 — 클라이언트 ID · 비밀을 따로 넣지 않는다.
  동의 화면(SCR-092)의 범위 기본값이 Read only로 보인다 — AI가 쓰게 하려면 Read and write를 고른다.

### §6.5 복원 (macOS 호스트)

1. 서버를 멈춘다(재시작이 아니라 정지): `launchctl bootout gui/$(id -u)/com.atrium.server`.
2. 쓸 아카이브를 고른다(`<DATA>/backups/` 또는 `<DEST>/`의 `atrium-<요일>.tar.gz`, 봉인한 설치는 `atrium-<요일>.tar.gz.age` — 같은 요일의
   `.json` 사이드카와 같은 폴더에 둔다).
3. 같은 폴더에 덮기: `atrimem restore <archive> --force`(덮기 전 DB는 `backups/pre-restore-<시각>.sqlite`) · 새 폴더로: `--data <NEW>`로
   `restore <archive>` 후 `install.sh --data <NEW> …`로 다시 설치. 봉인본이면 `--identity-stdin`을 붙이고 비밀키를 준다(§5).
4. 서버를 다시 올린다: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.atrium.server.plist` → `/healthz` → 로그인 · 최근 작업 확인.
5. 정기 리허설: 한 달에 한 번 조용한 시간에 `atrimem restore-check`(봉인한 설치는 §5 월간 키 리허설) → 결과를 §4.2에 한 줄.

### §6.6 초기 데이터 체크리스트 (PRD §5-11 — 배포 ≠ 데이터 채움)

- [ ] 첫 관리자 로그인(`atrimem user invite <email>`로 받은 링크 → 비밀번호)
- [ ] 다른 팀원 초대(`atrimem user invite <email> --name "<이름>"`) · 로그인 확인
- [ ] 팀원의 Claude Code 연결(§6.4) · 필요하면 Claude 앱 커넥터 연결
- [ ] 진행 중 작업 입력(담당 · 마감 · 상태) — 콘솔 또는 AI로
- [ ] 백로그 입력
- [ ] 확인: Tasks 목록 건수가 입력한 수와 같다 · Activity에 입력이 커밋으로 보인다 · 검색이 한국어 제목을 찾는다 · AI가 MCP로 작업 목록을 읽는다
- [ ] 첫 일일 백업과 복사 확인(`backups/` · `<DEST>/`) · `restore-check` 1회 → §4.2에 설치 한 줄

### §6.7 운영 반영 · 운영 확인

업데이트와 그 뒤 확인은 §6.2 6을 따른다. 설치마다 따로 정한 절차가 있으면 그 설치의 운영자가 관리한다.

### §6.8 기록 규칙 주간 점검 — `atrimem lint` (#55)

- **무엇**: 페이지가 기록 규칙(종류별 크기 · 한 사실은 한 곳에 · 맨 위 요약)에서 어긋난 곳을 코드로만 찾아 보고서 한 장을 낸다. AI를 부르지 않고
  고치지도 않는다. 검사 9가지(문턱은 `atrium/core/domain/lint.py`의 상수): 크기 초과(`status` 3,000 · `policy`·`guide` 5,000 · 그 밖과 미분류 7,500자 — MCP 페이지 쓰기의 `size_warning`도 같은 표, #185) ·
  get 잘림(종류와 상관없이 8,000자 초과) · 깨진 참조(본문의 `W-`·`T-` 번호가 없거나 철회된 객체 — 코드 스팬 · 펜스 안과 다른 호스트 URL 안은
  보지 않고(`base_url`과 같은 호스트의 URL은 센다), 링크는 대상만 센다 — `mentions`와 같은 규칙, #66 · #67) · 고아 페이지(`orphan` — 부모 페이지가 철회됐거나 없는데
  살아 있는 하위 페이지, #67) ·
  방치된 상태 페이지(`status`가 14일 넘게 안 바뀜) · 잦은 통째 다시 쓰기(최근 7일 리비전 10개 초과) · 페이지 사이 중복 문단(공백을 정규화한
  200자 이상 문단이 두 페이지 이상에 똑같이) · 종류·요약 없음 · 민감 참조(`sensitive_ref` — 민감이 아닌 페이지 본문의 `W-` 번호가 민감 페이지를
  가리킴, 표시된 맨 위 페이지는 빼고 · 작업은 하나씩 표시하므로 빼고 — 깨진 참조와 같은 참조 규칙, #125). 철회된 페이지는 검사하지 않는다. 검사마다 표는 30줄까지 · 값 칸은 120자까지(id 목록은 5개 뒤 `… 외 N`) · 보고서 전체는 7,500자 안 — 넘으면 표 뒤쪽 줄을 줄이고 `외 n건`만 남긴다(요약 줄 건수는 그대로).
- **지도 점검**(#95): 데이터 폴더 설정(`config/atrium.toml` — repo가 아니다)에 `[lint] map_page = "W-<n>"`(모든 AI가 처음 읽는 지도 페이지)이 있을 때만 보고 끝에 `지도` 절이 붙고 요약 줄 끝에
  `지도 <건수>`가 더해진다 — 설정이 없으면 절도 건수도 없다. 줄 하나가 문제 하나다: 지도 본문의 `W-`·`T-` 번호 중 없거나 철회된 것(깨진 참조와
  같은 규칙 — 깨진 참조 절에도 함께 나온다) · 마지막 갱신이 14일(`MAP_STALE_DAYS`) 넘음 · 지도 페이지 자체가 없거나 철회됨(점검 실패가 아니라
  보고 줄). `--write`로 지도 페이지를 고르면 지도를 덮어쓰므로 exit 1로 거절한다. lint는 실행 때마다 설정을 읽으므로 서버를 다시 시작할 필요는 없다
  (값은 `W-숫자`여야 한다 — 틀리면 lint와 다음 서버 시작이 그 키를 알리고 거절한다).
- **말한 이 표시 점검**(#104): 데이터 폴더 설정에 `[lint.speaker]` 표가 있을 때만 보고 끝(지도 절 뒤)에 `말한 이 표시 없음` 절이 붙고 요약 줄 끝에
  `말한 이 표시 없음 <건수>`가 더해진다 — 표가 없으면 절도 건수도 없다. 키: `since`(날짜 — 그날 0시, 회사 시간대부터 더해진 줄만 센다) · `markers`(줄 머리
  목록 — 예: `Owner(` · `Agent(` · `Proposal:`, 코드에는 기본값이 없다 · 예시는 `atrium.example.toml`) · `title_prefixes`(제목 머리 목록) · `kinds`(페이지 종류 목록).
  거름은 하나 이상 넣고, 넣은 거름은 모두 맞아야 대상이다. **결정 줄** = 줄 맨 앞(들여쓰기 없음)의 목록 줄(`-` · `*` · `+` · `1.` · `1)`) — 들여쓴 하위 줄 ·
  제목 · 문단 · 펜스 안은 세지 않는다. 줄 글이(앞의 `*` · `_` 강조는 빼고) 표시 하나로 시작하면 표시가 있다. 기록 페이지는 지난 줄을 고치지 않으므로
  `since` 전 마지막 리비전에 있던 줄은 세지 않는다(리비전 기록으로 가린다 — 같은 줄은 개수까지 맞추고, 그 뒤에 고친 옛 줄은 새 줄로 센다 · `since` 전 리비전이 없는
  페이지는 모든 줄이 새 줄). 한 페이지가 한 줄이다: `<n>줄 · 첫 줄 "<앞 40자>…"` — 줄 전체는 싣지 않는다. 기준 줄에 대상 페이지 수와 `since`가 나온다 — 대상이
  0개면 거름(`kinds` 철자 등)을 다시 본다. 설정이 틀리면(날짜 꼴 · 빈 표시 · 거름 없음 · 모르는 키) lint와 다음 서버 시작이 그 키를 알리고 거절한다.
- **큰 응답**(#98): 데이터 폴더 설정에 `[metrics] mcp_response_sizes = true`면 서버가 MCP 도구 응답마다 크기를 `mcp_response_sizes` 표에 남긴다(도구 ·
  대상 id · 부른 쪽 · UTF-8 바이트 · 잘림 · ok/error · 인자 요약 `args` — 응답 내용은 남기지 않고, 인자는 이름과 짧은 값만 · 자유 글은 길이만 — #183). 서버가 시작 때 설정을 읽으므로 켜고 끈 뒤에는 서버를 다시
  시작한다. 최근 7일 기록이 있을 때만 보고 끝에 `큰 응답 (<건수>)` 절이 붙고 요약 줄 끝에 `큰 응답 기록 <건수>`가 더해진다: 도구별 호출 수 · 중앙값 ·
  최댓값(바이트, 최댓값 큰 순 — 예외로 끝나 크기가 없는 호출은 호출 수에만 들고 크기가 하나도 없으면 `—`), 가장 큰 응답 10건(도구 · 대상 · 부른 쪽 · 크기 · 시각 — 같은 크기면
  나중 호출 먼저). 대상 id는 코드 표기(`` `W-n` ``)라 `--write` 보고 페이지가 그 페이지를 언급(`mentions`)하거나 깨진 참조로 잡히지 않는다. 기록이 없거나 7일보다 오래됐으면
  절도 건수도 없다. 기록은 지우지 않는다(ADR-004) — 한 줄이 색인까지 약 100바이트라 하루 1,000번이면 한 해 약 36MB, 5,000번이면 약 180MB다. 기록 쓰기가 실패하면 서버
  로그에 `MCP response size not recorded` 한 줄이 남고 도구 응답은 정상이다 — CLI(`import apply` · `index --write` · `lint --write`)가 쓰는 중이면
  기다리지 않고 그 기록만 버린다.
- **민감 페이지**(ADR-021 · #125): 보고 페이지가 민감이 아니면(모든 연결이 읽는다) 어느 표에서나 민감 페이지 줄은 id만이다 — 제목 칸은 `—`,
  값 칸에서 본문 글(중복 문단 앞부분 · 말한 이 표시 없는 첫 줄)을 뺀다(`<id>에도 있음` · `<n>줄`). 표준 출력 보고서도 같다. 보고 페이지가 민감(표시된 페이지 아래)이면
  제목과 글을 그대로 싣는다. 민감 참조 줄은 가리킨 민감 페이지를 id로만 적는다 — 그 본문을 표시된 맨 위 페이지만 가리키게 고친다.
- **손으로 돌리기**: `atrimem lint` → 표준 출력에 markdown 보고서. DB를 읽기 전용으로 열어 아무것도 쓰지 않는다. 문제가 없어도 보고서를 내고
  exit 0, 실행 오류(DB 없음 · 스키마가 옛 버전 등)만 exit 1이다. 손으로 돌리면 보고 페이지도 검사 대상이다(지난 보고서가 적어 둔 깨진 참조가 다시 잡힌다).
  `atrimem lint` 줄 아래에 백업 한 줄이 있다(#89): `백업: 마지막 백업 <시각> (ok|err) · 마지막 오프사이트 확인 <시각> (ok|warn|err[: <코드> — <설명>])` — 오프사이트
  복사를 켜지 않았으면 `오프사이트 복사 설정 안 됨`. 판단 기준은 §5 오프사이트 복사와 같다(26시간).
- **페이지에 저장**: `atrimem lint --write W-<n> [--by P-<n>]` → 그 페이지의 다음 리비전으로 저장한다(쓰기 함수 · `via=cli` · 행위자는 `--by`
  또는 하나뿐인 활성 관리자 — `atrimem user`와 같다). Activity에 `cli`로 보인다. 보고 페이지 자신은 검사에서 빠진다. 페이지가 없거나 철회됐으면
  exit 1과 이유. 같은 초에 두 번 돌려 본문이 같으면 `report unchanged`로 끝난다.
- **주간 예약 설치**: 보고 페이지를 먼저 만든다(종류 `reference` — 매주 통째로 덮어쓰므로 덧붙이기만 하는 `log`가 아니다 · 이 번호를 코드나 설정 파일에 넣지 않는다) → §6.2 3의 `install.sh`에
  `--lint-page W-<n> --lint-by P-<n>`를 더해 다시 실행한다(`--dry-run`으로 먼저 본다).
  **`install.sh`는 서버 plist도 다시 쓰고 서버를 재시작하므로, 기존 설치 인자(`--port` · `--host` · `--backup-dest` · `--offsite` · `--copy-at` · `--log-dir`)를 그대로 함께 넣는다** —
  빠뜨리면 서버가 기본값(`127.0.0.1:8000`)으로 다시 올라가고 백업 복사 plist는 새로 쓰이지 않는다. 에이전트
  `com.atrium.server.lint`가 매주 월요일 05:00(Mac의 시계)에 `atrimem lint --write W-<n> --by P-<n>`를 돈다. 로그: `~/Library/Logs/atrium/lint.log`.
- **확인**: 설치가 exit 0인지 본다 — `install.sh`는 서버 · 백업 복사 · lint 에이전트를 모두 다시 올리고, 하나라도 안 올라오면 그 이름(서버가 맨 앞)과
  exit 1로 끝난다. 이어서 §6.2 4의 세 에이전트 확인(`launchctl print gui/$(id -u)/com.atrium.server` 등)을 하고, `DOWN`이면
  `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<label>.plist`로 올린다(서버를 먼저). lint 상태:
  `launchctl print gui/$(id -u)/com.atrium.server.lint | grep -E 'state|last exit'` · 바로 한 번 돌려 보기:
  `launchctl kickstart gui/$(id -u)/com.atrium.server.lint` → `lint.log`에 `report saved to W-<n> as W-<n>.r<k>` · 보고 페이지 맨 위 `**요약:**`.
- **끄기**: `bash <PROD>/ops/deploy/macos/uninstall.sh --lint-only`(서버 · 백업 복사는 그대로). `uninstall.sh`(옵션 없이)는 모두 지운다(영역 색인 에이전트 포함 — §6.14).
  다시 켤 때는 위 설치를 다시 한다. 보고 페이지를 바꿀 때도 `--lint-page`만 바꾸고 나머지 인자는 그대로 다시 설치한다.

### §6.9 본문 언급 채우기 — `atrimem links backfill-mentions` (#66)

- **무엇**: 페이지 본문의 `W-n` · `T-n`(코드 밖)은 관계 `mentions`다. 본문을 쓸 때마다 서버가 같은 커밋에서 맞추므로 평소에는 할 일이 없다.
  이 명령은 그 기능 전에 쓴 페이지와, 나중에 생긴 대상을 가리키던 페이지를 한 번에 맞춘다.
- **언제**: #66이 든 버전으로 업데이트한 직후 한 번(§6.2 6 다음). 언급을 뽑는 규칙(`atrium/core/domain/references.py`)이 바뀐 배포 뒤에도
  한 번(#67 — 다른 호스트 URL 안 · 링크 글자 · `T-3rd` 같은 번호를 더는 세지 않으므로, 이전 규칙으로 생긴 행이 이때 끊긴다. 같은
  호스트(`base_url`) URL의 언급은 남는다 — 설정의 `base_url`이 실제 주소와 같은지 먼저 본다). 그 밖에는
  "Mentioned in"이 빠져 보일 때만.
- **명령**: `uv run python -m atrium.cli --data <DATA> links backfill-mentions [--by P-<n>]` — 행위자는 `--by` 또는 하나뿐인 활성 관리자
  (`atrimem user`와 같다), 경로는 `system`이다. 바뀐 페이지가 있으면 `filled the mentions of <n> page(s): <a> added, <r> removed (commit #<seq>)`
  · Activity에 커밋 하나(페이지마다 `page.mentions_filled` 이벤트 — 페이지 `ver`는 그대로). 다시 돌리면 `nothing to fill: …`이고 커밋을 남기지
  않는다. 서버가 도는 중에 돌려도 된다(쓰기 함수의 트랜잭션 하나). Undo로 되돌릴 수 없다 — 본문이 정본이므로 되돌릴 일이 없다.
- **확인**: 본문에 다른 페이지 번호가 있는 페이지 하나를 골라, 그 대상 페이지 상세의 "Mentioned in"에 보이는지 본다.

### §6.10 위키 가져오기 미리 보기 — `atrimem import plan` (#81 · ADR-019)

- **무엇**: 가져오기 묶음(`atrium.import/1` — `manifest.json` + `pages/<key>.md`)을 검증하고, 적용하면 무엇이 생기고 바뀌고 남는지와 적용 전에
  고칠 것을 보고한다. DB를 읽기 전용으로 열어 **아무것도 쓰지 않는다**. 적용 · 되돌리기는 §6.11, 옵시디언 폴더를 묶음으로 바꾸기는 #83이다.
- **묶음 두기**: 데이터 폴더 `imports/<batch>/`에 두면 이름으로 부를 수 있다. 이름은 `imports/<이름>/`을 먼저, 그다음 현재 폴더 기준
  경로로 찾는다(절대 경로는 그대로). `imports/`는 백업에 들어가지 않는다.
- **명령**: `uv run python -m atrium.cli --data <DATA> import plan <batch|경로> [--recommendation <추천.json>]`.
  추천 문서(`atrium.structure-recommendation/1`)는 사용자의 AI가 묶음을 훑고 쓴 것이다 — `pages.map`(부모 · 제목 · 종류 · 요약 · 건너뛰기)만
  계획에 반영되고 `types` · `sidebar` · `tasks.from_checkboxes`는 "not applied yet"으로 보인다.
- **보고 읽기**: `pages`(create · update · unchanged · changed in Atrium — 지난 가져오기 뒤 Atrium에서 고쳐져 건너뜀 · in Atrium but not in the
  bundle — 그대로 둠 · skipped by the recommendation) · `size`(50,000자 초과는 적용하면 자식 페이지로 나뉜다 — §6.11 · 7,500자 초과는 보고만) · `links`(resolved ·
  broken · ambiguous · to skipped pages — 뒤의 셋은 글자만 남는다 · to the page they are in — 링크는 되지만 자기 페이지로 가므로(제목 링크 `#…`는 빼고)
  거의 늘 잘못 찾은 것이다, #110) · `sensitive values`(페이지와 종류만 — 원문은 보이지 않는다. 적용하면 쓰기 함수가
  거절하므로 원본에서 지운다) · `tree`(6단 한도) · `checkboxes` · `W-n / T-n text`(적용하면 Atrium의 객체로 연결되는 글자 — 원본에서 다른 뜻이면
  `W\-2`처럼 이스케이프한다 · 묶음 안 페이지로 가는 자리표시자 링크는 세지 않는다. `escaped`는 이미 이스케이프된 글자 수 — 글자로 남는다, #101) · 매니페스트에 없는 본문 파일. 목록은 항목마다 20개까지 보이고 나머지는 `… and N more`.
- **결과**: 묶음이 유효하면 exit 0(보고 항목이 있어도). 매니페스트 · 추천 문서 · 본문 파일이 형식에 어긋나면 exit 1이고 표준 오류에 문제마다
  `<위치>: <코드>`(예: `pages Home.parent: cycle` · `pages a/b.key: key_collision` · `pages Scratch: body_missing` · `pages: outside_bundle` ·
  `pages Big: body_too_large`)를 적는다 — 값은 되풀이하지 않는다. 보고서와 문제 목록의 key · 링크 대상 · 파일 이름은 민감값이면
  `[redacted:<종류>]`, 제어 문자는 `?`로 찍힌다. 본문 파일은 2,000,000바이트, 매니페스트 · 추천 문서는 32 MiB까지 읽는다.

### §6.11 위키 가져오기 적용 · 통째 되돌리기 — `atrimem import apply` (#82 · ADR-019 Amendment)

- **무엇**: 묶음을 **커밋 하나**로 Atrium 페이지에 쓴다. 기본은 dry run(아무것도 쓰지 않음)이고 `--yes`일 때만 쓴다. 쓰기 함수의 동작
  `page.import`(write 등급 · admin · MCP 도구 없음)를 CLI 경로 · 클라이언트 `atrium-import`로 부른다. 서버가 도는 중에 돌려도 된다.
- **먼저**: §6.10의 `import plan`으로 깨진 링크 · 민감값 · 깊이를 본다. 쓰기 전에 **백업을 한 번 받는다** — `atrimem backup`(§5). 실제 위키는
  백업 암호화와 사용자 승인 뒤에 가져온다.
- **명령**: `uv run python -m atrium.cli --data <DATA> import apply <batch|경로> [--recommendation <추천.json>] [--by P-<n>] [--yes]`.
  `--by`는 행위자 관리자(활성 관리자가 하나면 생략 — `atrimem user`와 같다).
- **보고 읽기**: `writes`(create · update · unchanged · changed in Atrium — 지난 가져오기 뒤 Atrium에서 고쳐졌거나 철회돼 건너뜀 · in Atrium but not
  in the bundle — 그대로 둠 · skipped by the recommendation · `over 50,000 characters` — 자식 페이지 몇 개로 나뉘는지) · `links`(수만 — 목록은
  `import plan`) · `refused`(있으면 쓰지 않는다). key · 링크 대상은 §6.10과 같은 규칙으로 찍힌다(민감값은 `[redacted:<종류>]`, 제어 문자는 `?`).
- **거절(우회 없음)**: 민감값이 하나라도 있음(추천 문서의 제목 · 요약 포함 — 원본이나 추천 문서에서 지운다) · 한 번에 500페이지(`MAX_IMPORT_PAGES`) 초과(묶음을 나눠 차례로 적용) · 나무 6단
  초과(분할로 생기는 자식 포함) · 새 부모가 Atrium에서 철회됨(추천 문서로 그 페이지를 건너뛰거나 부모를 바꾼다). 거절이면 exit 1.
- **분할**: 본문이 50,000자를 넘으면 `##` → `###` → 빈 줄(문단) 순으로 잘라 48,000자 이하 조각으로 묶고, 각 조각이 자식 페이지가 된다(제목 =
  조각의 첫 제목, 없으면 `<제목> (part n)`). 부모 페이지에는 머리말(첫 제목 앞 글, 25,000자 이하일 때)과 자식 목록이 남는다. 코드 블록 안에서는
  자르지 않는다. 자식도 외부 참조(`<origin>#part-<n>`)를 가져 다시 가져오기에서 찾아진다.
- **결과**: `imported: commit #<seq> — <n> created, <m> updated`. Activity에 커밋 하나(페이지마다 `page.created` + `external_ref.added`,
  갱신은 `page.revised` 등). 다시 돌리면 `nothing to import: no page to create or update`(커밋 없음). 같은 쓰기 목록이 두 번 보내지면(두 창에서
  동시에 돌림 등) 두 번째는 `already applied as commit #<seq>`(replay — 명령 id = 쓰기 목록의 해시). dry run과 `--yes` 사이에 Atrium이 바뀌면
  `Atrium changed since the plan — run it again`(exit 1)이다.
- **다시 가져오기**: 원본을 고치고 묶음을 다시 만들어 적용하면 같은 외부 참조(`import:<root_label>/<origin>`)의 페이지를 **갱신만** 한다 — 새로
  만들지 않는다. Atrium에서 고친 페이지는 건너뛴다(사람 · AI의 수정이 이긴다). "고쳤다"는 내용으로 본다 — 지금 값이 어느 가져오기가 남긴
  판과도 다르면 고친 것이고, Undo로 이전 가져오기 판에 돌아간 페이지는 다시 갱신된다. 고친 페이지가 분할 대상이면 그 조각도 만들지 않는다
  (`parts held back`).
- **되돌리기**: 콘솔 Activity에서 그 커밋을 열어 **Undo 한 번** — 만든 페이지는 모두 철회(`Undone`), 갱신은 이전 값으로, 외부 참조는 제거된다.
  가져온 뒤 그 페이지 중 하나라도 고쳐졌으면 `changed_after`로 거절된다(고친 것을 먼저 되돌리거나 그대로 둔다). 부모를 맞바꾼
  재가져오기도 되돌릴 수 있다(나무는 모든 부모를 되돌린 결과로 검사). 커밋 상세 화면은 이벤트를
  처음 200개까지 보여 주고 전체 수를 적는다.
- **확인**: 페이지 목록에서 묶음의 최상위 페이지와 그 아래 나무를 보고, 본문 링크가 `/pages/W-n`으로 이어지는지 하나 눌러 본다.

### §6.12 옵시디언 위키 가져오기 — `atrimem import survey · convert · todo` (#83 · ADR-019)

- **순서**: ① `survey`로 구조를 본다 → ② `convert`로 묶음을 만든다 → ③ `todo`를 사용자의 AI에게 주고 추천 문서(`pages.map`의 종류 ·
  요약 — 부모 · 제목 · 건너뛰기도)를 받는다 → ④ `plan --recommendation`으로 미리 본다(§6.10) → ⑤ `import apply`로 적용한다(§6.11). 추천은 **적용 전에** 채운다 —
  적용 뒤 페이지를 고치면 통째 되돌리기가 그 페이지에서 멈춘다. 원본 위키는 어느 단계에서도 바뀌지 않는다.
- **명령** (`uv run python -m atrium.cli --data <DATA> import …`):
  - `survey --from obsidian <볼트>` — 폴더 나무와 폴더마다 노트 수, 크기 분포(50,000자 초과 목록), 앞머리 키 빈도 · 읽지 못한 앞머리,
    위키 링크(노트로 · 깨짐 · 모호함 · 파일로 · 페이지 안 · 자기 노트로) · `.md`로 가는 마크다운 링크 · 체크박스 수, `overview.md`가 있는 폴더 수. 아무것도 쓰지 않고(데이터 폴더도
    만들지 않는다) **노트 글은 찍지 않는다** — 경로만 `shown`을 거쳐 찍는다.
  - `convert --from obsidian <볼트> --out <DATA>/imports/<batch> [--label <이름>] [--keep-ids]` — 새 폴더나 빈 폴더에만 쓴다(볼트 안 · 볼트를 품은 폴더는
    거절). 루트 라벨은 `--label`, 없으면 볼트 폴더 이름(영문 · 숫자 · `.` · `_` · `-` 밖의 글자는 `-`)이다. 보고: 페이지 수(루트 · 폴더 ·
    노트), 바꾼 링크 · 깨진 · 모호한 링크(`[[…]]` 글자로 남는다 — 모호한 것은 원본에 폴더 경로를 써서 고른다) · 마크다운 링크, 50,000자
    초과(적용 전 분할), 자기 페이지로 가는 링크(`to the page they are in` — 바꾸기는 하지만 거의 늘 잘못 찾은 것이라 원본을 본다, #110), 읽지 못한 앞머리(본문에 그대로 남는다), 이름이 겹쳐 바꾼 key(` (2)`), 빠진 노트(경로가 너무 김 · key가 될 수 없는
    이름), 읽지 않은 파일, 접은 폴더, 나무 깊이(6단 한도 — 넘으면 그 key를 경고한다. 원본에서 올리거나 추천 문서의 `parent`로 옮긴다).
    만든 매니페스트는 쓰기 전에 형식 검사로 다시 읽어, key · 부모 · origin · 제목이 쓴 그대로 읽히지 않으면 아무것도 쓰지 않는다.
    본문의 맨 `W-n` · `T-n` 글자(`Form W-2` 같은 원본의 글 — 코드 · 링크 · URL 안은 그대로)는 `W\-2`로 이스케이프해 Atrium에서 링크도
    언급도 되지 않는 글자로 남기고, 보고 `W-n / T-n text escaped: <수> in <페이지 수>`로 센다(#101). 볼트가 정말로 Atrium의 id를 쓰면
    `--keep-ids`로 그대로 두고 같은 수를 `kept as references`로 보고한다.
  - `todo <batch|경로> [--recommendation <추천.json>]` — 종류나 요약이 빈 페이지를 JSON(`atrium.import-todo/1`)으로: key · 제목 · 부모 ·
    빈 칸 · 본문 길이 · 본문 앞 600자. 본문 어디든 민감값이 있으면(plan의 `sensitive values`와 같은 판정 — 여러 줄에 걸친 키 블록 ·
    `password:` 아래 줄의 값도) 발췌는 `[redacted:<종류>]`뿐이고, 아니면 제어 문자만 `?`로 바뀐다. 추천 문서를 주면 이미
    채운 페이지와 건너뛸 페이지는 빠진다 — 빈 목록이 될 때까지 되풀이한다.
- **변환 규칙**: 루트 페이지(key `index`) 아래 영역(맨 위 폴더) > 하위 폴더 > 노트. 영역 페이지는 본문이 없고 영역의 `overview.md`는 그 아래
  페이지가 된다. 하위 폴더의 `overview.md`는 그 폴더 페이지의 본문이다. 맨 위 `index.md` · `overview.md`는 루트 본문, `log.md` 등 나머지
  맨 위 노트는 루트 아래 페이지다. 노트가 없고 하위 폴더가 하나뿐인 하위 폴더는 그 아래 폴더에 접힌다(제목 `Old / 2024 / q1`).
  key는 폴더 · 파일 이름의 앞뒤 공백을 뺀 경로다(원래 경로는 origin). 앞머리 `title` → 제목, `category`는 버림, `sources` → 출처,
  나머지는 본문 끝 `## Source metadata`(`related`는 따옴표가 없어도 링크). 위키 링크는 경로 접미사 → 같은 폴더 → 맨 앞이 볼트 폴더 이름이면 그것을 뺀 경로로 다시 →
  파일 이름(여럿이면 쓴 경로와 뒤쪽 폴더가 가장 많이 같은 것, 그다음 같은 폴더) → aliases 순으로 찾고(#110), `.md`로 가는 마크다운 링크는 그 노트 폴더 기준 경로를 먼저 본다(`../`로 볼트 밖이면 그대로). 코드(펜스 · 4칸 들여쓰기 · 인라인)
  안 링크와 체크박스는 그대로 둔다. `.`으로 시작하는 폴더 · 파일(`.obsidian` · `.trash`)과 링크는 읽지 않는다. `--out`이 링크면 거절한다.
- **확인**: 실제 위키로 돌리기 전에 합성 볼트(`tests/obsidian_samples.py`)로 위 순서를 한 번 돌려 본다. 실제 위키는 백업 암호화와 사용자
  승인 뒤에만 다룬다 — 묶음은 데이터 폴더 `imports/`에 두고 repo에 넣지 않는다(REQ-001).

### §6.13 오프사이트 복사 — rclone (#89) · 동기화 폴더 (#120)

오프사이트 사본은 둘 중 하나다: **rclone 원격**(아래 1~6 — Mac 밖 어디서나, OAuth 토큰이 필요) 또는 **동기화 폴더**(아래 7 — iCloud Drive처럼
Mac에 로그인된 동기화 클라이언트가 올린다. rclone · 토큰이 필요 없다). 둘 다 같은 상태 파일 · 같은 26시간 규칙으로 Settings › System과 주간
`lint` 보고에 보인다. 함께 켜지 않는다(`install.sh`가 거절).

봉인한 백업(§5 백업 봉인)만 기기 밖으로 보낸다. 원격 이름 · 경로 · 토큰은 이 레포에 두지 않는다 — 토큰은 rclone 설정 파일(레포 밖, 보통
`~/.config/rclone/rclone.conf`)에, 이 기기의 실제 원격 값은 운영자가 레포 밖에 따로 적어 둔다.

1. **먼저**: `restore-check --sealed`가 `sealed check: ok`인지 본다(봉인이 켜져 있어야 올릴 것이 있다). `brew install rclone`.
2. **원격 만들기**(사람이 한다 — 브라우저 로그인이 필요): `rclone config` → `n`(새 원격) → 이름(예: `<remote>`) → 저장소 `drive` →
   `client_id` · `client_secret`은 비워 둔다 → **scope는 `drive.file`**(rclone이 만든 파일만 보고 쓸 수 있다 — 드라이브의 다른 파일은 못 본다) →
   `root_folder_id` · `service_account_file`은 비워 둔다 → 고급 설정 `n` → 자동 설정 `y`(브라우저에서 구글 계정으로 로그인하고 허용) →
   공유 드라이브 `n` → `y`(저장). 확인: `rclone lsd <remote>:` (오류가 없으면 된다 — `drive.file`이라 처음엔 비어 보인다).
3. **손으로 한 번**: `bash <PROD>/ops/deploy/macos/copy-backups.sh --data <DATA> --remote <remote>:<path> --dry-run`으로 `rclone copy` · `rclone check`
   명령을 본 뒤 `--dry-run` 없이 → `off-site: N files on <remote>:<path>, remote matches · newest backup <시각>` · exit 0 ·
   `<DATA>/backups/offsite-status.json`의 `"remote_matches": true` · `"error": null`. 원격에서도 본다: `rclone ls <remote>:<path>` — `atrium-<요일>.tar.gz.age`와
   `atrium-<요일>.json`만 있어야 한다.
4. **매일 자동**: §6.2 3의 `install.sh`에 `--offsite <remote>:<path>`를 더해(기존 인자는 그대로 — §6.8 주의) 다시 실행한다. `install.sh`는
   `rclone`의 절대 경로를 찾아 복사 에이전트 plist에 넣는다(없으면 `--offsite needs rclone on PATH`로 거절). 출력:
   `off-site: daily at <HH:MM> to <remote>:<path> · status … · log …/backup-copy.log`.
5. **확인**: Settings › System(관리자)에 `Last backup` · `Last off-site check`가 `OK`로 보인다 · 주간 lint 보고의 백업 줄 ·
   `backup-copy.log`. `Warning`(마지막 시도는 실패했지만 마지막 통과 확인은 아직 26시간 안) · `Error`(26시간 넘게 통과한 확인이 없음, 또는 상태 파일을 못 읽음)면
   `backup-copy.log`의 `error:` 줄(경로 등 자세한 내용은 여기에만)을 본다. 토큰이 만료됐으면 `rclone config reconnect <remote>:`.
6. **끄기**: `--offsite` 없이 `install.sh`를 다시 실행한다. 원격의 사본과 `offsite-status.json`은 그대로 남는다 — 남은 상태 파일은 26시간 뒤
   `Error`로 보이므로 지울 때는 사람이 지운다. 원격 권한을 거둘 때는 구글 계정의 보안 › 서드파티 앱 접근에서 rclone을 지운다.
7. **동기화 폴더 — iCloud Drive**(#120): 봉인 확인(1과 같다) 뒤, `install.sh`에 `--backup-dest "$HOME/Library/Mobile Documents/com~apple~CloudDocs/<폴더>"`를
   주어(기존 인자는 그대로 — §6.8 주의, `--offsite`는 빼고) 다시 실행한다. 폴더 이름은 그대로 레포 밖 비공개 운영 문서에 적는다.
   - `install.sh`가 폴더를 0700으로 만든다(터미널에서 실행하므로 된다). launchd 아래에서는 iCloud Drive 안 폴더의 `chmod`가
     `Operation not permitted`로 실패하므로, 복사 스크립트는 이미 0700이면 `chmod`를 하지 않는다. 손으로 chmod할 필요는 없다 — 다른 권한의
     폴더가 이미 있으면 `install.sh`가 0700으로 바꾼다. iCloud Drive(또는 동기화 클라이언트)가 꺼져 있어 부모 폴더가 없으면
     `the synced folder's parent does not exist`로 거절한다.
   - 출력: `off-site: daily at <HH:MM> into the synced folder <폴더> · status … · log …/backup-copy.log`.
   - 손으로 한 번: `bash <PROD>/ops/deploy/macos/copy-backups.sh --data <DATA> --dest "<폴더>"` → `off-site: N files in the synced folder …, byte-checked ·
     newest backup <시각> · iCloud Drive has uploaded <n>` · 상태 파일 `"kind": "icloud"`. 방금 복사한 파일은 아직 업로드 전일 수 있다(`waiting_upload`).
     업로드 상태만 읽어 보기(읽기만 한다): `osascript -l JavaScript <PROD>/ops/deploy/macos/upload-state.js "<폴더>"/atrium-*.json` → 파일마다
     `uploaded` · `waiting` · `unknown`(iCloud Drive 항목이 아님).
   - 확인: Settings › System의 `Last off-site check` 옆에 `iCloud Drive folder`. `Warning: upload_stuck`이면 Mac의 iCloud 로그인 · 저장 공간 ·
     네트워크를 본다. `rclone` 원격에서 옮겨 왔으면 옛 상태 파일은 그대로 덮인다(종류가 다르면 옛 통과 확인을 이어받지 않는다).
   - Google Drive · Dropbox · OneDrive 데스크톱 앱은 `~/Library/CloudStorage/<앱 폴더>/…`를 준다 — 같은 방법으로 쓴다(업로드 확인은 없다).
   - 끄기: `--backup-dest` 없이(또는 보통 폴더로) `install.sh`를 다시 실행한다. 남은 상태 파일은 26시간 뒤 `Error`로 보이므로 사람이 지운다.

### §6.14 영역 색인 페이지 — `atrimem index` (#94)

- **무엇**: AI가 페이지를 찾을 때 지도(출발점 페이지)에서 영역 색인으로, 거기서 필요한 페이지로 간다. 이 명령은 설정에 적은 영역마다
  상위 페이지의 하위 페이지 목록을 그 영역의 색인 페이지 본문으로 만든다. AI를 부르지 않는다. 줄마다 `[제목](/pages/W-n) · 종류 · 요약`
  — 요약이 "이럴 때 읽어라"를 겸한다(요약이 비면 `(요약 없음)`, 종류가 비면 `(종류 없음)`). 하위의 하위는 한 단계 들여쓰고(`INDEX_DEPTH = 2`),
  더 깊은 하위가 있으면 그 줄 끝에 `하위 N개`. 철회된 페이지(와 그 아래)는 빠지고, 형제는 제목순이다(#65). 색인 페이지 자신은 목록에서 빠진다.
  **민감 페이지**(ADR-021 · #125): 색인 페이지가 민감이 아니면(모든 연결이 읽는다) 민감 페이지는 줄에도 개수(`<n> page(s)` · 요약 줄 · `하위 N개`)에도 없고,
  영역 상위 페이지가 민감이면 그 이름 대신 id만 적는다. 색인 페이지가 민감(표시된 페이지 아래)이면 민감 페이지도 싣는다 — 민감 영역의 색인은 그 영역 안에 둔다.
  본문 맨 위는 `**요약:**` 줄과 ``> 자동 생성 — 손으로 고치지 말 것 · `atrimem index` · 만든 시각 <UTC>`` 줄이다 — **색인 페이지는 손으로 고치지 않는다**
  (다음 실행이 덮어쓴다). 손으로 쓸 설명은 상위 페이지나 지도에 둔다.
- **덮어쓰기 안전장치**: 색인 페이지는 본문이 비었거나 위 표지 줄이 머리(요약 줄 아래)에 있을 때만 쓴다. 사람이 쓴 페이지를 가리키면
  (설정 오타 등) `W-<n> holds a page people wrote, not an index — …`로 그 번호를 대고 exit 1이며 **어느 영역도 쓰지 않는다**.
  손으로 쓴 기존 페이지를 처음 색인으로 바꿀 때만 `atrimem index --write --adopt W-<n>`(그 페이지 하나 · 사람이 손으로 한 번 — 주간 에이전트는 쓰지 않는다).
  그 뒤로는 색인이므로 `--adopt` 없이 돈다. 자동으로 쓰는 페이지끼리도 겹치지 않는다: 색인 페이지가 `[lint] map_page`(지도 — 손으로 쓴다)이면 설정 오류,
  `install.sh --lint-page`가 색인 페이지이면 설치가 거절한다.
- **설정**: 색인 페이지를 먼저 만든다(종류 `reference` 권장 — 통째로 다시 쓰이므로 `log`가 아니다). `<DATA>/config/atrium.toml`에
  `[index]` `areas = [{ parent = "W-<상위>", page = "W-<색인>" }, …]`(번호는 이 설정에만 — 코드에 넣지 않는다). `atrimem index`는 돌 때마다 설정을 읽으므로 재시작은 필요 없지만, 서버도 시작 때 같은 검증을 하므로
  고친 뒤 `atrimem index`를 한 번 돌려 오류가 없는지 본다 — 색인 페이지가 자기 영역의 상위 페이지이거나, 두 영역이 한 색인 페이지를 나눠 쓰면 설정 오류다.
- **손으로 돌리기**: `uv run python -m atrium.cli --data <DATA> index` → 영역마다
  `W-<색인> (index of W-<상위>): <n> page(s), <k> without a summary, <c> chars — would change|up to date|refused: …`와 만들 본문
  (`refused`가 하나라도 있으면 exit 1). DB를 읽기 전용으로 연다.
  본문이 7,500자를 넘으면 그 줄에 `(over 7,500 — consider splitting the area)`가 붙는다(기록 규칙의 페이지 크기 — 영역을 나눈다).
  설정한 페이지가 없거나 철회됐으면 전부 이름을 대고 exit 1이며, 아무것도 쓰지 않는다. `[index] areas`가 비었으면 `no areas: …`로 exit 0.
- **쓰기**: `… index --write [--by P-<n>]` → 내용이 바뀐 색인만 그 페이지의 다음 리비전으로 쓴다(쓰기 함수 `page.revise` · `via=system` ·
  행위자는 `--by` 또는 하나뿐인 활성 관리자 — `atrimem user`와 같다). 줄 끝이 `— saved as W-<n>.r<k> (commit #<seq>)`, 같으면(만든 시각만 다르면)
  `— unchanged`이고 커밋을 남기지 않는다. Activity에 페이지마다 커밋 하나(`system`)로 보이고, 그 커밋의 Undo가 이전 본문을 새 리비전으로 되돌린다.
  색인 줄의 링크는 사이트 경로라 관계 `mentions`가 같은 커밋에서 잡힌다(#66) — 각 페이지 상세의 "Mentioned in"에 색인 페이지가 보인다.
  MCP `get`은 기본으로 링크 수 `links_total`만 싣고(#184), `include_links=true`면 링크를 100개까지 싣고 `links_truncated`로 나머지를 알린다(#67) — 본문에는 전부 있다.
- **주간 예약 설치**: §6.2 3의 `install.sh`에 `--index-by P-<n>`을 더해 다시 실행한다(`--dry-run`으로 먼저 본다 · 기존 설치 인자는 그대로 —
  §6.8 주의와 같다). 에이전트 `com.atrium.server.index`가 매주 월요일 04:50(Mac의 시계 — 05:00 lint 보고보다 먼저)에
  `atrimem index --write --by P-<n>`을 돈다. 출력 `weekly area index: every Monday 04:50 as P-<n> · log …/index.log`. 영역을 더하거나 바꿀 때는
  설정만 고친다 — 에이전트는 다시 설치하지 않는다.
- **확인**: `launchctl print gui/$(id -u)/com.atrium.server.index | grep -E 'state|last exit'` · 바로 한 번 돌려 보기:
  `launchctl kickstart gui/$(id -u)/com.atrium.server.index` → `index.log`에 영역마다 `saved as …` 또는 `unchanged` · 색인 페이지 맨 위 `**요약:**`.
- **끄기**: `bash <PROD>/ops/deploy/macos/uninstall.sh --index-only`(서버 · 백업 복사 · lint는 그대로).

### §6.15 검색 회수율 측정 — `atrimem eval recall` (#105)

- **무엇**: 에이전트가 `search`로 맥락을 찾을 때 "맞는 페이지가 돌아오는가"를 숫자로 본다. 큰 가져오기 · 검색 변경 전에 기준을 재고,
  뒤에 다시 재서 비교한다. AI를 부르지 않는다. DB를 읽기 전용으로 열고 크기 기록기를 넘기지 않으므로 `[metrics] mcp_response_sizes`가
  켜져 있어도 아무것도 쓰지 않는다.
- **질문 파일**(TOML · 각자의 비공개 데이터 — 실제 페이지를 가리키므로 코드 repo에 넣지 않는다): 데이터 폴더에 둔다(예 `<DATA>/eval/recall.toml`).
  합성 예시와 형식 설명은 `atrium/cli/recall.example.toml`, 정본 설명은 `atrium/core/domain/recall.py` 머리말이다. 질문마다 `[[question]]` 한 표:
  `id`(고유) · `queries`(에이전트가 보낼 검색어 — 순서대로 시도) · `type`(선택 — MCP `search`의 `type`, 없으면 모든 타입) ·
  `expect`(객체 id — 하나라도 나오면 찾은 것). 다른 키는 오타로 보고 거절한다.
- **채점**: 검색어를 순서대로 보내다 기대 id가 처음 나온 응답에서 멈춘다(에이전트가 거기서 멈추므로) — 그 응답 안의 순위(1부터)가 질문의 순위다.
  바이트는 그때까지 읽은 응답을 모두 더한다(놓친 질문은 모든 검색어 몫). 검색은 MCP `search` 도구 그대로다 — 기본 20건(그 밖은 놓침) ·
  설정의 `base_url`로 만든 `url` 포함 · 크기는 `[metrics] mcp_response_sizes`와 같은 응답 텍스트의 UTF-8 바이트(#98).
  요약: hit@1 · hit@5(순위가 1 · 5 이내인 질문 수) · MRR(1/순위 평균, 놓침 0) · 놓침 · 바이트 합계와 질문당 평균.
- **돌리기**: `uv run python -m atrium.cli --data <DATA> eval recall <DATA>/eval/recall.toml` → 질문마다
  `<id>: rank <n> · query <k> of <m> · <b> bytes` 또는 `<id>: miss · <m> queries · <b> bytes`, 이어서
  `recall: <n> question(s) · hit@1 … · hit@5 … · MRR … · misses …` · `bytes: … total · … mean per question` · `missed: …`.
  검색이 거절되면(없는 `type` 등) 그 줄 끝에 `refused: <코드>`. 검색은 `--as P-<n>`(기본: 번호가 가장 작은 활성 팀원) 읽기 범위로 돈다 — 답은 누가 묻든 같다.
  마지막 줄 `sensitive: deny|allow — …`가 연결 방식을 알린다.
- **민감 항목**(ADR-021 · #125): 검색은 AI 연결 하나로 돈다(평가 전용 연결 — 어느 연결의 스위치도 읽거나 바꾸지 않는다). `--sensitive deny`(기본)는
  민감 읽기가 꺼진 연결 — 민감 항목이 답에 없다 · `--sensitive allow`는 켜진 연결 — ADR-021 전과 같다. `--json`의 `sensitive`가 그 값이고,
  `--compare`는 두 값이 다르면 `sensitive: allow → deny`를 먼저 적는다. 민감 표시 전후 확인: 표시 전 `--sensitive allow --json`을 보관 →
  표시 뒤 `--sensitive allow`는 같아야 하고(표시가 표시한 페이지의 갱신 시각을 바꾸므로 점수가 똑같은 동점 순서만 달라질 수 있다),
  `--sensitive deny`는 기대 id가 모두 민감인 질문만 놓침이 된다 — 그 밖의 질문은 답에서 민감 항목이 빠진 만큼 순위가 오르거나 바이트가 줄 수만 있다.
- **기준 보관과 비교**: `… eval recall <질문 파일> --json > <DATA>/eval/recall-<날짜>.json`으로 보관하고, 다음에
  `… eval recall <질문 파일> --compare <DATA>/eval/recall-<날짜>.json` → 보고 뒤에 순위가 바뀐 질문(`better` · `worse`),
  새 질문 · 빠진 질문(`new` · `gone`), hit@1 · hit@5 · MRR · 바이트의 전후. `--json`과 `--compare`는 함께 쓰지 않는다.
- **오류**: 질문 파일의 문제는 전부 이름을 대고(`question <n>: …`) exit 1 — 아무 검색도 하지 않는다. 측정 결과(놓침이 있어도)는 exit 0.

### §6.16 검색 순위 가중치 — `[search]` (#108)

- **무엇**: 검색 결과의 순서를 정하는 필드 가중치다. 검색어 낱말마다 그 낱말이 든 필드(제목 · 요약 · 본문)의 가중치를 더해 큰 순으로 보이고,
  같으면 같은 가중치의 `bm25`, 그다음 최근 갱신 순이다. 콘솔 검색 · MCP `search` · `atrimem eval recall`(§6.15)이 모두 같은 값을 쓴다.
- **기본값**: `title_weight = 4` · `summary_weight = 2` · `body_weight = 1`. 두 배씩이라 한 낱말에 대해 제목 일치 > 요약+본문 일치 > 요약 일치 >
  본문만의 일치다 — 긴 본문이 낱말을 아무리 되풀이해도 제목 · 요약에 그 낱말이 있는 페이지가 앞선다. 짧은 낱말(1~2글자)도 같은 순서다.
- **바꾸기**: `<DATA>/config/atrium.toml`에 `[search]` 절을 두고 바꿀 키만 적는다(정수나 소수 0~100, 0 = 그 필드는 세지 않음 — 찾기는 그대로).
  모르는 키 · 숫자가 아닌 값 · 범위 밖은 서버가 시작하지 않고 `search.<키>: 이유`로 알린다. 바꾼 뒤 서버를 다시 시작한다
  (`launchctl kickstart -k gui/$(id -u)/com.atrium.server`) — 색인은 다시 만들 필요가 없다(질의 때만 쓴다).
- **조정 순서**: 바꾸기 전 `… eval recall <질문 파일> --json > <DATA>/eval/recall-<날짜>.json`으로 기준을 남기고, 설정을 고친 뒤
  `… eval recall <질문 파일> --compare <그 파일>`로 `better` · `worse`와 hit@1 · hit@5 · MRR 전후를 본다. `eval`은 설정 파일을 직접 읽으므로
  서버를 재시작하기 전에도 새 가중치로 잰다. 나빠지면 설정을 되돌린다.
- **업그레이드(마이그레이션 0013)**: 이 변경이 든 버전으로 처음 시작하면 `search` 색인을 `summary` 열이 있는 표로 다시 만들고(마이그레이션 전
  스냅숏 `backups/pre-migration-<이전 버전>.sqlite`는 늘 그렇듯 남는다), 저장된 행에서 바로 다시 채운 뒤 서비스를 시작한다. 회사 데이터 · 변경 기록은
  바뀌지 않는다. `atrimem init`으로 올리면 `search index rebuilt: <n> row(s)`가 찍힌다. 읽기 전용 명령(`eval recall` · `lint` · `index`)은 스키마가
  옛 버전이면 마이그레이션부터 하라고 거절하므로, 서버를 먼저 한 번 시작하거나 `atrimem init`을 돈다.

### §6.17 빠른 메모 수집 — `[capture]` · `capture` 토큰 (#133 · ADR-022)

- **무엇**: 휴대폰 단축어 · 웹 화면이 AI를 거치지 않고 글 · 링크를 수집함 페이지의 하위 페이지(종류 `note`)로 저장하는 `POST /capture`다.
  서버는 받은 글을 고치지 않는다. 제목 · 요약은 첫 줄에서, 본문 끝에 링크와 수집 표지 한 줄(`Captured:` · `수집:` — 보낸 팀원의 언어)이 붙는다.
- **켜기**: `<DATA>/config/atrium.toml`에 `[capture]` 절 → `inbox = "W-<n>"`(수집함으로 쓸 페이지 — 먼저 만들어 둔다. `page` 타입이 켜져
  있어야 한다) → 서버 재시작(`launchctl kickstart -k gui/$(id -u)/com.atrium.server`). 절이 없으면 `/capture`는 404 `capture_disabled`다.
- **기기 토큰 발급**(기기마다 하나 — 이름 = 기기): `uv run python -m atrium.cli --data <DATA> token create <email|P-n> --name "<기기 이름>"
  --scope capture [--expires-in-days N]`(기본 90일 · 최대 3650일). 출력된 토큰은 그때 한 번만 보이므로 바로 그 기기의 단축어 · 앱에만 넣는다
  (메모 · 위키 · 채팅에 남기지 않는다). 출력 끝 줄 `Capture endpoint: POST <server.base_url>/capture`가 보낼 주소다.
  잃어버리거나 기기를 바꾸면 `token list`로 id를 보고 `token revoke <id>` 뒤 새로 만든다. 팀원을 비활성화하면 그 토큰도 바로 무효다.
- **보내는 모양**: `Authorization: Bearer <토큰>` 머리글 + JSON `{"text": "…", "url": "…", "source": "shortcut"}`(또는 같은 이름의 폼 필드).
  `text`만 필수다. 다시 보낼 수 있는 클라이언트는 메모마다 UUID를 만들어 `Idempotency-Key` 머리글로 보낸다 — 같은 키는 처음 페이지를 답하고
  새로 만들지 않는다. 답은 `{"id": "W-<n>", "url": "…"}`(새로 만들면 201, 같은 키면 200)뿐이다.
- **확인**(호스트에서): `curl -sS -X POST http://127.0.0.1:8000/capture -H "Authorization: Bearer <토큰>" -H "Content-Type: application/json"
  -d '{"text":"capture check"}'` → 201과 `id` · `url`. 같은 토큰으로 `/mcp`는 401이다. 확인용 페이지는 콘솔에서 철회한다.
- **거절**: 401(토큰 없음 · 폐기 · 만료) · 403 `insufficient_scope`(`read` · `write` 토큰) · 400 `{"error": "invalid", "field": …}`(글이 없음 ·
  링크가 http(s)가 아님 · `source` 모양) · 422 `secret_found`(비밀값 · 민감 식별자 — 걸린 종류만 답하고 아무것도 남지 않는다) · 422 `invalid`
  (수집함 페이지가 없음 등 — `fields`가 이유) · 429(토큰 · 세션마다 1분에 30건 — `Retry-After: 60`).
- **휴대폰 홈 화면(웹 화면 `/capture` — SCR-096 · #134)**: 휴대폰 Safari에서 `<server.base_url>/capture`를 연다 → 로그인(처음 한 번 —
  로그인하면 `/capture`로 돌아온다) → 공유 버튼 → "홈 화면에 추가". 아이콘을 누르면 주소창 없이 한 칸짜리 화면이 열린다. 홈 화면 앱은
  Safari와 쿠키 · 저장소를 따로 쓰므로 아이콘으로 연 화면에서 한 번 더 로그인한다(세션은 마지막 사용 뒤 14일 · 로그인 뒤 최대 30일). 적는 중인 글은 그 기기에만
  남고 저장되면 지워진다. iOS는 페이지가 커서를 둬도 키보드를 스스로 올리지 않는다 — 칸을 한 번 누르면 올라온다.
- **민감 수집함**: 수집함을 민감으로 표시해도 수집은 된다(ADR-021 판단 2 = C). 정리할 AI 연결은 민감 읽기가 켜져 있어야 그 메모를 읽는다.
- **정리 쪽(AI)**: MCP `list`(`type: page`) + `filters: {parent: "W-<n>", created_at: {gt: "<마지막 정리 시각>"}}` + `sort: "created_at"` +
  `descending: true`로 새 메모를 최신순으로 읽는다.
- **업그레이드(마이그레이션 0015)**: 이 변경이 든 버전으로 처음 시작하면 `personal_tokens`를 다시 만든다(마이그레이션 전 스냅숏이 남는다).
  기존 토큰 · 민감 스위치 · id는 그대로다.

### §6.18 wheel 빌드 · 스모크 (#145 · ADR-017 ⑦ C1)

- **무엇**: 코어(`atrium/` 패키지 하나 — `docs/` · `ops/` · `tests/`는 넣지 않는다)를 wheel로 빌드하고, 새 가상 환경에 깔아 `init` · `serve`가
  되는지 본다. 이 설치의 운영은 여전히 체크아웃 실행(§6.2)이다 — 이 절은 wheel이 깨지지 않았는지 확인하는 절차다. 빌드에는 PyPI에서
  hatchling을 받으므로 네트워크가 필요하다.
- **버전**: 앱 버전의 정본은 `pyproject.toml`의 `project.version`이고, 실행 중에는 패키지 메타데이터로 읽는다(`atrimem --version` · MCP
  `initialize`의 `serverInfo.version`). `/healthz`는 버전을 알리지 않는다(#32). 버전을 올리는 것은 릴리스 절차(§2 — 사람)다.
- **빌드**(repo 루트): `uv build --out-dir <OUT>` → `<OUT>/atrium-<버전>-py3-none-any.whl`(과 sdist). 레포 안의 `dist/`에 두지 않는다.
- **스모크**(임시 폴더 · 운영과 다른 포트 — 데이터 폴더는 체크아웃 밖):
  1. `python3.11 -m venv <TMP>/venv && <TMP>/venv/bin/pip install <OUT>/atrium-<버전>-py3-none-any.whl`
  2. `<TMP>/venv/bin/atrium --version` → `atrium <버전>`(`pyproject.toml`과 같다)
  3. `<TMP>/venv/bin/atrium --data <TMP>/data init` → `ready: Example Co at …`
  4. `<TMP>/venv/bin/atrium --data <TMP>/data serve --port <PORT>` → 다른 창에서 `curl -fsS http://127.0.0.1:<PORT>/healthz` → `{"status":"ok"}`
  5. (선택) 버전을 MCP로: `atrimem --data <TMP>/data token create P-1 --name smoke --scope read --expires-in-days 1`의 토큰으로
     `POST /mcp` `initialize`(머리글 `Host: <server.base_url의 호스트>` · `Authorization: Bearer <토큰>` · `Accept: application/json, text/event-stream`)
     → `serverInfo.version`이 2와 같다.
  6. 서버를 끄고 `<TMP>`를 지운다.
- **`[docs]`**: wheel에는 문서가 없다. `[docs] enabled = true`로 시작하면 stderr에 `WARNING: [docs] is enabled, but this install has no project docs
  (a wheel carries none) — /docs answers 404`가 찍히고 `/docs`는 404다(사이드바에도 없다). 문서를 보이는 설치는 체크아웃 실행으로 둔다.

### §6.19 마이그레이션 0016 · 확장 마이그레이션 리허설 (#147 · ADR-017 ⑥)

- **무엇**: 0016은 빈 표 `schema_versions` 하나를 더한다(기존 행은 그대로). 운영 DB에 적용하기 전에 백업 사본으로 먼저 돌려 본다.
  확장을 처음 설치하거나 올릴 때도 같은 절차다(그때는 2에서 확장도 함께 깐 코드로). 자리표시자: `<NEW>` = 새 코드 체크아웃 · `<TMP>` = 임시
  폴더(운영 데이터 폴더 밖) · `<PORT>` = 운영과 다른 포트.
- **리허설**(운영은 그대로 돈다):
  1. 지금 백업을 하나 만든다: 운영 코드로 `atrimem --data <DATA> backup` → `backup written: <archive>`.
  2. 새 코드로 사본에 복원: `cd <NEW> && uv sync --frozen && uv run atrimem --data <TMP>/data restore <archive>`(봉인본은 `--identity-stdin`).
     출력의 `schema version 15`를 확인한다.
  3. 사본에 마이그레이션: `uv run atrimem --data <TMP>/data init` → `snapshot before migrating: …/pre-migration-15-<UTC 시각>.sqlite` ·
     `schema version 15 -> 16`. 확장이 있으면 `schema namespace <확장> 0 -> <n>`이 이어진다. `WARNING:` 줄이 없어야 한다.
  4. 비교: `uv run atrimem --data <TMP>/data restore-check` → `match: database and files are identical`. 그리고
     `sqlite3 <TMP>/data/atrium.sqlite 'PRAGMA user_version; SELECT count(*) FROM schema_versions;'` → `16` · `0`(확장이 없을 때).
  5. 띄워 보기: `uv run atrimem --data <TMP>/data serve --port <PORT>` → `curl -fsS http://127.0.0.1:<PORT>/healthz` → `{"status":"ok"}`. 끄고
     `<TMP>`를 지운다. 결과를 §4.2에 한 줄.
- **반영**: 반영 전 백업 → 코드 갱신 · `uv sync --frozen` → 재시작. 시작이 0016을 적용하고 `backups/pre-migration-15-<UTC 시각>.sqlite`를 남긴다.
  확인: `/healthz` · 로그인 · 최근 작업 · `atrium.err.log`에 새 `WARNING:` 없음 · 다음 백업의 매니페스트(봉인본은 사이드카)에 `"extensions": []`.
  되돌리기: 직전 코드로 돌리고 그 스냅샷을 DB로 쓴다(§5 마이그레이션 롤백) — 옛 코드는 16을 모르므로 스냅샷 없이는 시작을 거절한다.

### §6.20 컨테이너 이미지 빌드 (#177 · ADR-005 ①⑤)

- **무엇**: 체크아웃에서 이미지 `atrium:<버전>-<짧은 커밋>`을 만든다. 레지스트리에 올리지 않는다(로그인 · push 없음). 리눅스 설치 절차는 뒤 이슈다 —
  이 절은 빌드와 스모크만. Docker(맥은 colima)가 필요하고, 다른 아키텍처는 에뮬레이션이라 느리다(같은 아키텍처는 몇십 초).
- **빌드**(repo 루트 · 커밋된 상태): `ops/deploy/build-image.sh` → `built atrium:<버전>-<짧은 커밋>`(호스트 아키텍처).
  `--platform amd64|arm64|both` · `--save <DIR>`이면 아키텍처마다 `<DIR>/atrium-<태그>-<arch>.tar`(`both`는 `--save`가 있어야 한다).
  빌드 맥락은 빌드 입력(`atrium/` · `pyproject.toml` · `uv.lock` · `.dockerignore` · `.gitignore` · Dockerfile)의 `git archive`라 git이 추적하는
  파일만 이미지에 들어간다(`atrium/` 아래의 추적 안 하는 · 무시된 파일은 안 들어간다 — 작업 트리로 `docker build .`을 직접 하지 않는다).
  추적하는 입력에 커밋 안 한 변경이 있으면 거절하고, `--allow-dirty`면 그 변경(`git stash create`)으로 `<태그>-dirty`를 커밋 없이(빌드 줄은 버전만)
  만든다. `--save`의 상대 경로는 스크립트를 실행한 폴더 기준이다. 레지스트리에 닿지 않는 호스트는 `docker load -i <tar>`로 같은 태그를 받는다.
  다른 아키텍처는 BuildKit(buildx 플러그인)이 있어야 하고, Docker Engine 25 이상이 필요하다(`HEALTHCHECK --start-interval`).
- **스모크**(`<TAG>` = 위 태그 · `<PORT>` = 운영과 다른 포트):
  1. `docker volume create atrium-smoke && docker run --rm -v atrium-smoke:/data atrium:<TAG> init` → `ready: Example Co at /data`
  2. `docker run -d --name atrium-smoke --read-only -p 127.0.0.1:<PORT>:8080 -v atrium-smoke:/data atrium:<TAG>` →
     `curl -fsS http://127.0.0.1:<PORT>/healthz` → `{"status":"ok"}` · `docker exec atrium-smoke id -u` → `10001` ·
     잠시 뒤 `docker inspect -f '{{.State.Health.Status}}' atrium-smoke` → `healthy`
  3. 끄고 지운다: `docker rm -f atrium-smoke && docker volume rm atrium-smoke`.
- **바인드 마운트**: 이름 있는 볼륨 대신 호스트 폴더를 `/data`에 붙이면 그 폴더를 먼저 `chown 10001:10001 <폴더>`로 컨테이너 사용자에게 준다.
- **앞단 프록시**: 컨테이너 안에서는 모든 방문자가 브리지 게이트웨이(기본 `172.17.0.1`)나 사이드카 컨테이너 주소로 보인다. 앞단 프록시를
  `[server] trusted_proxies`에 넣어야 로그인 제한이 방문자별로 센다(ARCHITECTURE §10). 게이트웨이를 넣으면 호스트에서 그 포트에 닿는 모든 것이
  주소를 정할 수 있으므로 포트는 `127.0.0.1`에만 연다. 빠뜨리면 서버 로그에 `requests from <주소> carry proxy headers that are not used`
  경고가 그 주소마다 한 번 나온다 — 그 주소를 넣고 다시 시작한다(#199).

### §6.21 Docker 호스트 — `atrium-ctl` 요약 (#178 · ADR-005 ②③)

리눅스 호스트 준비(Docker · 방화벽 · 스왑 · 터널)와 처음부터의 설치 절차는 §7이다. 이 절은 여섯 명령의 짧은 참고다.
아래 `docker compose`는 플러그인이 없는 호스트에서 `docker-compose`(v2 이상)로 읽는다 — `atrium-ctl`이 출력하는 명령은 그 호스트에서 쓰는 쪽으로 나온다.

- **무엇이 어디에**: 설치 루트(기본 `/opt/atrium` — `ATRIUM_ROOT`로 바꾼다)에 `compose.yaml`(정본 `ops/deploy/compose.yaml`) · `atrium-ctl`
  (정본 `ops/deploy/atrium-ctl` — POSIX `sh`) · `.env`만 둔다. `.env`는 스크립트가 쓴다: `COMPOSE_PROJECT_NAME`(설치 때 `--project`, 없으면 `$ATRIUM_PROJECT`, 기본 `atrium`) ·
  `ATRIUM_TAG` · `ATRIUM_PREVIOUS_TAG`(두 태그는 늘 한 번에 원자적으로 쓴다) · `ATRIUM_PORT` · `ATRIUM_SUBNET` · `ATRIUM_IP_RANGE` · `ATRIUM_GATEWAY` ·
  `ATRIUM_IP` · `ATRIUM_CADDY_IP` · `ATRIUM_DOMAIN`. 같은 이름의 셸 환경 변수는 무시한다(compose가 `.env`보다 셸 값을 먼저 읽기 때문). 데이터는
  Docker 볼륨 `<프로젝트>-data`(기본 `atrium-data`) 하나이고 compose 밖(external)이라 `docker compose down -v`로도 지워지지 않는다.
  **Docker Engine 28 이상**(28 전 엔진은 같은 망의 다른 기계가 컨테이너 주소로 바로 라우팅할 수 있어 `127.0.0.1` 공개를 우회한다) + Compose v2 이상
  (`docker compose` 플러그인, 없으면 v2 이상의 `docker-compose` — v1은 거절)이 필요하고, `/healthz` 확인에 `curl`을 쓴다(프록시 설정을 타지 않게 `--noproxy '*'` — 없으면 이미지의 HEALTHCHECK).
  Docker를 쓸 수 있고 설치 루트에 쓸 수 있는 사용자로 실행한다. 이미지는 레지스트리에서 받지 않는다 — `docker load -i atrium-<태그>-<arch>.tar`
  (§6.20)로 먼저 올린 태그만 쓴다.
- **`install <tag> [--base-url URL] [--port N] [--timezone TZ] [--company 이름] [--admin-email 메일] [--admin-name 이름] [--subnet CIDR] [--project 이름]`**:
  빠진 값은 터미널이면 묻고, 아니면 플래그를 요구한다(시간대 기본 `UTC` · 포트 기본 8000 · 망 기본 `172.30.78.0/24`). 무엇이든 만들기 전에 값을 모두 검사한다 —
  망은 사설 범위(10/8 · 172.16/12 · 192.168/16) 안의 /16~/28이고 호스트 비트가 0이며 있는 Docker 망과 겹치지 않아야 한다. 그 망에서 게이트웨이는 `.1`,
  atrium은 `.2`, Caddy는 `.3`으로 고정하고 Docker가 스스로 나눠 주는 주소는 위쪽 절반(`ATRIUM_IP_RANGE`)뿐이라 두 고정 주소는 다른 컨테이너가 가져갈 수 없다.
  프로젝트 이름 하나는 설치 루트 하나의 것이다 — 그 프로젝트의 컨테이너가 다른 루트에서 만들어졌거나(compose `working_dir` 라벨) 데이터 볼륨에 다른 루트가
  적혀 있으면(볼륨을 만들 때 `org.atrium.root` 라벨로 루트를 적는다) 아무것도 바꾸지 않고 거절하며 `--project <이름>`을 안내한다.
  데이터 볼륨이 없으면 만들고, 있으면 그대로 쓴다. `config/atrium.toml`: 없으면 새로 쓴다(회사 이름 · 시간대 · `server.base_url` ·
  `trusted_proxies = ["<게이트웨이>", "<Caddy 주소>"]` · 첫 관리자 `[[bootstrap.users]]`). 있으면 그대로 두고 `[server] trusted_proxies`만 이번 설치의 두 주소로
  바꾼다(이전 값을 출력한다 — 다른 주소를 더 넣어 두었다면 다시 더한다). 예외: 끝나지 않은 시도가 쓴 설정(첫 줄 `# Written by atrium-ctl install`)이고 DB가
  아직 없으면 새로 쓴다. DB는 건드리지 않는다. 그다음 `atrimem init` → 시작 → `/healthz`를 기다린다. 포트는 `127.0.0.1`에만
  연다 — 터널 · 프록시는 호스트에서 `http://127.0.0.1:<포트>`로 붙는다. 끝에 첫 관리자 초대 링크를 만드는 명령(`cd <루트> && docker compose exec atrium atrium
  user invite <메일>`)을 보여 준다 — 링크는 그 명령이 한 번 출력한다(§5).
  **`.env`는 서비스가 `/healthz`에 답한 뒤에야 생긴다.** 그 전에 실패하면(init 실패 · 시작 실패 · 헬스 실패) 서비스를 멈추고 시도를 `.env.install`에
  남긴 채 exit 1 — 설치된 것으로 치지 않는다(`status`는 `UNFINISHED`, `logs`는 그 시도의 로그). 원인을 고치고 `install`을 다시 돌리면 그 시도의
  멈춘 컨테이너와 망을 지우고 처음부터 한다. **데이터 볼륨은 어떤 경우에도 지우지 않는다** — 빈 볼륨에서 다시 하려면 `docker ps -a --filter volume=<볼륨>`이
  아무것도 보이지 않는 것을 확인한 뒤 사람이 `docker volume rm <볼륨>`을 한다(스크립트가 그 한 줄을 출력한다). 그 시도의 컨테이너가 돌고 있으면(손으로
  띄워 데이터를 쓰고 있을 수 있다) 또는 그 프로젝트의 컨테이너가 다른 루트의 것이면 아무것도 바꾸지 않고 거절한다. 손으로 띄운 경우 `status`는
  `NOT RECORDED`와 마무리 방법을 보인다: `cd <루트> && docker compose --env-file .env.install stop` → `install`을 다시 — 볼륨 · DB · 설정은 그대로 쓴다.
  이미 설치된 루트(`.env`가 있음)에서 다시 실행하면 아무것도 바꾸지 않고 그렇다고 말한다.
- **`update <tag>`**: 지금 태그를 `ATRIUM_PREVIOUS_TAG`로 적고 바꾼 뒤 시작해 `/healthz`를 60초(`ATRIUM_HEALTH_TIMEOUT`) 기다린다. 시작이 실패하거나,
  컨테이너가 끝나거나 재시작을 되풀이하면 바로, 답이 없으면 60초 뒤 — 새 릴리스를 먼저 멈추고(유예 5초) 스키마를 확인한 뒤 직전 태그로 스스로
  돌아가고(`.env`도 시도 전으로) exit 1. 실패한 릴리스가 스키마를 올렸으면 직전 태그는 시작을 거절하므로 돌아가지 않는다 — 멈춘 채 `rollback`을
  안내한다(`.env`는 새 태그 · 직전 태그 그대로).
- **`rollback [--yes]`**: 직전 태그로 돌아간다(두 태그를 맞바꾼다). 떠나는 릴리스가 스키마를 올렸으면(DB 버전 > 직전 태그가 아는 버전) 앱이 시작 때
  만든 `backups/pre-migration-<직전 버전>-<UTC 시각>.sqlite`(가장 새 것)를 DB로 되돌린다 — 그 뒤의 변경은 빠진다고 알리고 확인을 받은 뒤에만
  (`--yes`가 답한다 · 터미널이 아니면 `--yes` 없이는 거절). 서비스를 멈추고 멈춘 것을 확인한 뒤(안 멈추면 거절), 지금 DB를
  `backups/pre-rollback-<버전>-<UTC 시각>.sqlite`로 남기고서 바꾼다. 복원이 실패하면 DB는 바뀌지 않았고, 지금 태그를 그대로 다시 띄운다.
  그 스냅샷이 없으면 아무것도 바꾸지 않고 멈춘다 — 그 버전 때의 백업 아카이브를 손으로 복원한다(§5).
- **Ctrl-C**(update · rollback 중): `.env`는 마지막으로 띄운 태그를 가리킨 채 일관되게 남고(`interrupted. .env names …`), exit 130. 헬스 대기 중에
  누르면 새 릴리스는 확인 안 된 채 떠 있고 자동 복귀는 없다 — `status`를 보고 `update`나 `rollback`을 직접 한다.
- **`status`**: 설치 루트 · (끝나지 않은 설치면 `UNFINISHED`, 그 컨테이너가 돌고 있으면 `NOT RECORDED`와 마무리 방법) · 태그 · 직전 태그 · 컨테이너 상태 · 헬스 · 주소 · 데이터 볼륨 크기.
  **`backup-now`**: 도는 컨테이너에서 `atrimem backup`(`backup written: /data/backups/…`). **`logs [-f]`**: 최근 200줄(`-f`면 이어서). 로그는
  json-file 10MB × 3개로 돈다.
- **compose 설정**: 서비스 `atrium` 하나 — `restart: unless-stopped` · 메모리 512MB · 읽기 전용 루트(쓰기는 `/data`와 `/tmp` tmpfs) · 권한 모두 뺌.
  브리지 뒤에서는 호스트의 앞단 프록시가 게이트웨이 주소로, 사이드카가 Caddy 주소로 오므로 둘을 `trusted_proxies`에 넣는다(§6.20 앞단 프록시).
  설정을 고친 뒤에는 `cd <루트> && docker compose restart atrium`. Caddy 사이드카(ADR-005 ④(a))는 프로필 `caddy`로만 켠다
  (`cd <루트> && docker compose --profile caddy up -d` · `ATRIUM_DOMAIN`이 인증서 이름 · 호스트 포트는 `ATRIUM_HTTP_PORT` · `ATRIUM_HTTPS_PORT`, 기본 80 · 443).
- **검증**: `ops/deploy/ctl-smoke.sh <tag> [--port N]`이 실제 Docker에서 합성 릴리스(서버가 끝남 · 답 없음 · 같은 코드의 새 태그 · 마이그레이션 하나 더 ·
  마이그레이션한 뒤 끝남)를 만들어 init이 실패하는 install(설치 안 됨) → 서버가 뜨지 않는 install을 손으로 띄워 데이터를 쓴 경우(`status`는
  `NOT RECORDED` · 다시 install은 거절 · 손으로 멈춘 뒤 다시 install하면 볼륨 · 데이터 그대로 설치) → 같은 프로젝트 이름의 둘째 루트(거절 · 첫 루트 그대로) → 깨진 update(자동 복귀 · 데이터 그대로) →
  update → rollback → update → 스키마 rollback(확인 없이는 거절 · `--yes`로 스냅샷 복원) → 스키마를 올리고 실패하는 update(멈춤 → rollback으로 복원) →
  Caddy 프로필(`localhost` 인증서로 시작 · 고정 주소 · 프록시 통과) → 스냅샷 없는 rollback(거절)을 돌리고, 만든 것을 모두 지운다(`caddy:2` 이미지는 남긴다).
  CI `image` 작업이 이미지 입력이나 이 파일들이 바뀐 PR에서 돌린다.

### §6.22 마이그레이션 0017 · 측정 표의 인자 요약 열 (#183)

- **무엇**: 0017은 `mcp_response_sizes`에 NULL 허용 열 `args` 하나를 더한다(표 다시 만들기 없음 · 기존 행은 NULL · 다른 표는 그대로). 적용 전 리허설은
  §6.19 절차와 같다(사본 복원 → `init` → `schema version 16 -> 17` · `restore-check` → `match`). 사본에서
  `sqlite3 <TMP>/data/atrium.sqlite 'PRAGMA user_version; SELECT count(*) FROM mcp_response_sizes WHERE args IS NOT NULL;'` → `17` · `0`.
- **반영 뒤**: `[metrics] mcp_response_sizes = true`인 설치는 새 행에 `args`가 찬다. 부른 쪽별로 무엇을 묻는지 보려면
  `sqlite3 <DATA>/atrium.sqlite "SELECT client, tool, args, size FROM mcp_response_sizes WHERE at >= '<UTC 날짜>' ORDER BY at"`.
  같은 시기에 `list_activity` 기본 응답이 요약으로 바뀌므로(#183) 그 전후 크기를 비교할 수 있다. 되돌리기는 §6.19와 같다(스냅샷 `pre-migration-16-…`).

### §6.23 시연용 작업 공간 — `ops.demo.seed` (#190)

- **무엇**: 지어낸 내용(작은 빵집 주인의 90일 기록)으로 새 데이터 폴더를 채운다 — 페이지 약 150 · 작업 약 60 · 사람 20 · 리비전 약 600 · AI 커밋 200
  (`via=mcp`, 클라이언트 4개). 화면 캡처와 시연은 실제 작업 공간 대신 이것으로 한다. 체크아웃에서만 돈다(wheel · 이미지에는 없다).
  기한과 "최근 24시간"은 `--now`(기본: 실행한 순간)부터 센다 — 시연하는 날 아침에 만들거나 아래처럼 미리 만든다.
- **만들기**(repo 루트 · `<DEMO>` = 없는 폴더나 빈 폴더): `uv run python -m ops.demo.seed <DEMO> --lang ko --timezone America/Chicago` →
  `seeded <DEMO>: 750 changes over 90 days`. `--lang`은 `en`(기본) · `ko`, `--timezone`은 **시연하는 곳**의 시간대(기본 `America/Chicago`),
  `--base-url`은 브라우저로 열 주소(기본 `http://127.0.0.1:8791`). 같은 `--now` · `--seed` · `--lang` · `--timezone`은 같은 기록을 만든다.
  새 폴더에는 설정도 쓴다(관리자 `owner@example.com` · 빠른 메모 수집함). `init`만 한 폴더도 받으며 그때는 그 폴더의 설정을 그대로 쓴다
  (`--timezone` · `--base-url`은 거절). 페이지나 작업이 하나라도 있거나 첫 관리자 말고 다른 사람 · 변경 · 접속 토큰 · OAuth 클라이언트가 있는 폴더,
  Atrium 것이 아닌 폴더, DB를 읽을 수 없는 폴더는 거절한다 — 기록과 설정은 바뀌지 않는다(읽는 동안 SQLite가 `-wal` · `-shm` 파일을 남길 수 있다).
  `$ATRIUM_DATA`와 `./data`는 보지 않는다.
- **하루 이틀 미리 만들기**: `--now <시연 직전 시각>`을 준다(시간대 차이까지 — 예: `--now 2026-01-15T09:30-06:00`). 그 시각부터 몇 시간은 아침에 만든 것과
  같다(기한 지남 1 · 오늘 마감 4 · 지도의 에이전트 고리 약 28개). **그 전에 열면 이상해 보인다**: 최근 바뀐 페이지가 모두 "방금"이고, 기한 지남이 없고
  오늘 마감이 0~1개이며, 아직 오지 않은 시각의 변경이 이미 보인다. 미리 열어 고친 것은 그대로 남고 시간 순서도 섞이므로 연습은 따로 만든 폴더로 한다.
  `--now` 없이 전날 오후에 만들면 시연 때 기한 지남이 5개, 에이전트 고리가 절반 아래(12개)가 된다.
- **띄우기**(운영과 다른 포트): `uv run python -m atrium.cli --data <DEMO> user invite owner@example.com` → 링크에서 비밀번호를 정한다 →
  `uv run python -m atrium.cli --data <DEMO> serve --port 8791` → `http://127.0.0.1:8791`. 로그인 쿠키는 포트를 가리지 않으므로, 같은 브라우저에서 다른
  Atrium을 `127.0.0.1`로 쓰고 있으면 `--base-url http://demo.localhost:8791`로 만들고 그 주소로 연다.
- **민감 표시 시연**: `나와 가족 › 비공개 서랍` 아래가 민감이다. `token create owner@example.com --name "Claude Code" --scope read`로 AI를 붙이고
  (§5), 콘솔 설정 › 연결에서 읽기 스위치를 켜고 끄며 같은 질문을 한다.
- **다른 설치로 옮기기**: 받는 쪽은 **시연 전용 설치**여야 한다. 복원은 그 설치의 DB · `config/` · `secrets/`를 통째로 바꾼다. **사라지는 것**: 있던 기록과
  관리자(비밀번호 포함) · 모든 접속 토큰과 OAuth 연결 · 세션 키(모두 로그아웃) · 설정 전부(`base_url` · `trusted_proxies` · `[mcp] oauth` ·
  `[backup] recipients` 등). 그래서 설정을 **백업하기 전에** 맞춘다.
  1. (체크아웃) 공개 주소로 만든다: `uv run python -m ops.demo.seed <DEMO> --lang ko --timezone <TZ> --base-url https://<공개 주소>`(미리 만들면 `--now`도).
  2. `<DEMO>/config/atrium.toml`을 고친다: `[server]`에 받는 설치의 `trusted_proxies = [...]` 줄을 그대로 옮기고, `[mcp]`에 `oauth = true`를 더한다
     (없으면 OAuth 주소가 404라 Claude · ChatGPT 커넥터가 붙지 않는다). `[backup] recipients`는 여기 넣지 않는다 — 넣으면 이 아카이브도 봉인된다.
     받는 설치가 봉인을 쓰면 복원한 뒤 다시 넣는다(그때까지 그 설치의 백업은 평문이다).
  3. `uv run python -m atrium.cli --data <DEMO> backup` → `cp <DEMO>/backups/atrium-<요일>.tar.gz demo.tar.gz`. 이름을 바꾸는 까닭: 받는 설치의 그 요일
     백업과 이름이 같아 덮어쓴다. 아카이브에는 비밀값이 들어 있다 — 옮긴 뒤 사본을 지운다.
  4. (컨테이너 호스트 · root) `demo.tar.gz`를 호스트로 옮긴 뒤
     `install -o 10001 -g 10001 -m 600 demo.tar.gz "$(docker volume inspect -f '{{.Mountpoint}}' atrium-data)/backups/demo.tar.gz"` →
     §7.7 복원을 `/data/backups/demo.tar.gz`로 한다. 체크아웃 설치는 `uv run python -m atrium.cli --data <NEW> restore demo.tar.gz`(이미 `init`한 폴더는 `--force`).
  5. 받는 설치에서 `atrimem user invite owner@example.com` → 링크에서 비밀번호를 정한다.
  6. **AI 앱은 마지막 복원이 끝난 뒤에 연결한다.** 다시 복원하면 연결이 모두 사라져 처음부터 다시 붙여야 한다.
- **다시 만들기 · 지우기**: 서버를 멈추고(Ctrl-C) `rm -rf <DEMO>` → 다시 만들려면 위 명령을 다시. 다른 곳에 남는 것은 없다.
- **확인**(2026-12-08): 로컬에서 `ko`로 만들기 → `backup` → `restore-check` `match` → `init`한 다른 폴더에 `restore --force` → 다른 포트로 띄워 로그인 ·
  오늘 · 지도 · 검토 확인. 위 1~5(설정 먼저 · `demo.tar.gz`)는 로컬 폴더로 따라 했다. 컨테이너 복원은 아직 해 보지 않았다(Docker가 꺼져 있었음).

### §6.24 마이그레이션 0018 · 변경 기록 이벤트의 종류 표시 (#195)

- **무엇**: 0018은 `commit_events`에 `sets_kind`(0/1) 열과 색인 `commit_events_routine` · 그 열을 채우는 트리거를 더하고, 기존 행의 값을 `after`에서
  한 번 채운다(다른 열 · 행 · 표는 그대로). Review 배지가 화면마다 페이지 본문을 읽던 비용을 없앤다. 기존 행을 다시 쓰므로 `commit_events`가 큰 설치는
  적용에 몇 초 걸리고 DB 파일이 잠깐 커질 수 있다. 적용 전 리허설은 §6.19 절차와 같다(사본 복원 → `init` → `schema version 17 -> 18` ·
  `restore-check` → `match`). 사본에서
  `sqlite3 <TMP>/data/atrium.sqlite "PRAGMA user_version; SELECT count(*) FROM commit_events WHERE sets_kind != (json_type(after, '$.kind') IS NOT NULL);"`
  → `18` · `0`.
- **반영 뒤**: 배지 · `/review` · Today가 빨라진다(`[review] skip_page_kinds`를 쓰는 설치). 되돌리기는 §6.19와 같다(스냅샷 `pre-migration-17-…`).

## §7 리눅스 호스트 (ADR-005 — 이미지 + compose + 터널)

새 Ubuntu 24.04 VPS(1GB면 된다)에 Atrium을 이미지로 설치하고 Cloudflare Tunnel로 공개 HTTPS를 연다(ADR-005 Amendment 2026-12-01). 순서:
호스트 준비(§7.2) → 이미지 옮기기(§7.3) → 설치(§7.4) → 공개 주소(§7.5) → 첫 관리자 · MCP 연결(§7.6) → 운영(§7.7) → 오프사이트 복사(§7.8).
이 레포만 있으면 위에서 아래로 따라 할 수 있게 썼다. 끝나면 §4.2에 한 줄 적는다.

자리표시자: `<host>` = 호스트의 공인 IP나 DNS 이름 · `atrium-ops` = 운영자 계정(`prepare-host.sh --operator`로 바꾼다) · `<TAG>` = 이미지 태그
(`0.1.0-1a2b3c4` 꼴 — §6.20) · `https://atrium.example.com` = 공개 주소(자기 도메인의 하위 이름) · `<remote>:<path>` = rclone 원격(§6.13).
명령 앞의 **(내 컴퓨터)** · **(호스트 · root)** · **(호스트 · 운영자)**가 어디서 누구로 실행하는지다. root는 키로만 로그인한다(비밀번호 로그인은 꺼진다).
운영자는 `docker` 그룹이라 Docker를 쓸 수 있고 설치 루트 `/opt/atrium`의 주인이다 — sudo 권한은 없다. 호스트 설정(패키지 · 방화벽 · 타이머)은 root로 한다.
**`docker` 그룹은 root와 같다**(호스트의 어떤 파일이든 컨테이너에 붙여 읽고 쓸 수 있다) — 운영자 계정은 권한 경계가 아니라 일상 명령을 root 셸 밖에서
하려는 구분일 뿐이다. 운영자 키도 root 키처럼 다룬다.
**잠겼을 때**는 공급자의 웹 콘솔로 들어간다(DigitalOcean: Droplet › Access › Recovery Console) — SSH 설정을 바꾸기 전에 그 길이 있는지 확인해 둔다.

### §7.1 준비물

- 이 레포의 체크아웃(설치할 커밋이나 태그) · Docker(이미지 빌드 — 호스트와 아키텍처가 다르면 buildx 플러그인, §6.20) · SSH 키.
- VPS: Ubuntu 24.04 · 메모리 1GB 이상 · **SSH 키로 만든다**(공급자 콘솔 — 사람이 한다 · ADR-016 ⑤). 공급자 감시 에이전트(DigitalOcean `do-agent` ·
  `droplet-agent`)는 그대로 둔다.
- 도메인과 Cloudflare 계정(무료 플랜으로 된다): 도메인의 DNS가 Cloudflare에 있어야 터널에 공개 호스트명을 붙일 수 있다.
- **시작 전 점검**: 일부 망(공용 Wi-Fi 등)은 바깥으로 나가는 SSH 22번 포트를 막는다. 시작 전에 **(내 컴퓨터)** `ssh -T git@github.com`이 응답하는지
  본다(인증 안내가 나오면 된다 — 멈추거나 거절되면 막힌 것). 막히면 휴대폰 핫스팟으로 바꾼다.

### §7.2 호스트 준비 — `ops/deploy/linux/prepare-host.sh`

한 단계씩 "이미 그렇다(`ok`) / 한다(`do`) / 기다린다(`wait`)"를 먼저 보이고 실행한다. 다시 돌려도 이미 된 것은 건드리지 않는다
(두 번째 실행은 `Summary: 0 step(s) changed the host`). 로그는 `/var/log/atrium-prepare-host.log`(0600)에 쌓인다. 종료 코드: 0 다 됨 · 3 잠금 방지
가드로 미룬 단계가 있음(나머지는 됨) · 1 오류.

| 단계 | 하는 일 |
|---|---|
| `updates` | 패키지 목록을 새로 받고 대기 중인 보안 업데이트를 `unattended-upgrade`로 적용 · `/var/run/reboot-required`를 알린다(재부팅은 하지 않는다) |
| `autoupgrade` | 자동 보안 업데이트 켜기(`/etc/apt/apt.conf.d/20auto-upgrades`) |
| `swap` | 스왑이 없으면 `/swapfile`(기본 1G · `--swap-size`) + `/etc/fstab` |
| `docker` | Docker 공식 apt 저장소의 Docker Engine(28 이상) + compose 플러그인. Ubuntu의 `docker.io`가 깔려 있으면 거절한다 |
| `operator` | 운영자 계정(비밀번호 없음 · 키만) · `docker` 그룹 · 키가 없으면 root의 `authorized_keys`를 복사 · `/opt/atrium`의 주인 |
| `cloudflared` | Cloudflare apt 저장소의 `cloudflared` + `cloudflared.service`(토큰은 `/etc/cloudflared/tunnel.env`에서 읽고, 그 파일이 생길 때까지 기다린다) |
| `token` | `--tunnel-token-stdin` · `--tunnel-token-file`일 때만: 토큰을 그 파일(root · 0600)에 쓰고 `cloudflared`를 다시 띄운다(§7.5) |
| `fail2ban` | sshd 감옥(저널 · 10분에 5번 실패하면 1시간 차단) |
| `trim` | `--trim-services`일 때만: `multipathd` · `ModemManager` · `udisks2`를 멈추고 끈다(약 50MB). 다른 서비스는 건드리지 않는다 |
| `ssh` | 비밀번호 · 키보드 대화형 로그인 끄기, root는 키로만(`/etc/ssh/sshd_config.d/00-atrium.conf` — cloud-init의 `50-cloud-init.conf`보다 먼저 읽힌다) |
| `firewall` | `--firewall`일 때만: ufw — 들어오는 것은 거부, 나가는 것은 허용, `22/tcp`만 허용 |

**잠금 방지 가드**: 이 호스트를 관리하는 길은 root의 키 로그인뿐이다(운영자는 sudo가 없다). 그래서 `ssh`(바꿀 것이 있을 때)와 `firewall`은
root의 `authorized_keys`에 쓸 수 있는 키가 있고, **그 키 중 하나로 한 root 로그인**(sshd 로그의 `Accepted publickey for root … SHA256:<그 키의 지문>`)을
본 뒤에만 한다. 운영자 로그인은 세지 않는다. **DigitalOcean 웹 콘솔(Droplet Console)은 임시 키로 로그인하므로 가드를 풀어 주는 로그인으로 쓰지 않는다** —
내 컴퓨터에서 내 키로 `ssh root@<host>`한 뒤 다시 돌린다. 아직이면 `wait`로 미루고 exit 3. `--key-login-confirmed`는 "root 키 로그인이 된다"를 사람이
대신 말하는 것이다(root 키가 없으면 그래도 거절 · `--user-data`에는 받지 않는다 — 첫 부팅 때는 아무도 로그인하지 않았다). SSH가 22 말고 다른 포트로
설정돼 있거나(`sshd -T` · `ssh.socket`) 다른 포트에서 듣고 있거나(`ss -ltn`), 22에서 아무것도 듣지 않으면 `firewall`은 거절한다. ufw는 `22/tcp` 허용을
먼저 넣고 나서 기본 거부를 건다. 한 번에 한 실행만 돈다(`/run/atrium-prepare-host.lock` — 두 번째 실행은 첫 실행이 끝날 때까지 기다린다). Docker가 공개하는 포트는 ufw를 거치지 않는다 — Atrium의 포트는 `127.0.0.1`에만 열리므로 바깥에서 닿지 않지만,
Caddy 프로필(80 · 443)을 켜면 그 포트는 ufw와 상관없이 열린다.

**A. cloud-init으로(권장 — 호스트를 만들 때 한 번에)**

1. **(내 컴퓨터)** `bash ops/deploy/linux/prepare-host.sh --user-data --trim-services --firewall > user-data.yaml` — 이 스크립트를 담은 cloud-init
   user-data(약 35KB · 비밀값 없음)가 나온다. 토큰 플래그는 거절한다: user-data는 호스트 안의 무엇이든(컨테이너 포함) 공급자 메타데이터 주소에서
   읽을 수 있으므로 토큰을 넣지 않는다.
2. 공급자 콘솔에서 VPS를 만들 때 user-data 칸(DigitalOcean: Advanced options › Add initialization scripts)에 파일 내용을 붙여 넣는다. 첫 부팅이
   스크립트를 `/usr/local/sbin/atrium-prepare-host`에 쓰고 `--unattended`로 한 번 돌린다. 아직 키 로그인이 없으므로 `ssh` · `firewall`은 미뤄지는 것이
   정상이다(이미 키로만 로그인되는 호스트면 `ssh`는 `ok`).
3. **(내 컴퓨터)** 내 키로 root 로그인해 첫 부팅 실행이 끝나기를 기다린다: `ssh root@<host>` → `cloud-init status --wait`(끝나면 `status: done`) →
   `grep -E '^(Summary|  )' /var/log/atrium-prepare-host.log | tail`.
4. **(호스트 · root)** 같은 세션에서 `atrium-prepare-host --trim-services --firewall` — 방금 root 키 로그인을 봤으므로 `ssh` · `firewall`까지 하고
   `Summary: … 0 deferred` · exit 0. **이 세션을 닫기 전에** 다른 창에서 `ssh atrium-ops@<host> true`와 `ssh root@<host> true`가 되는지 본다.
5. `reboot required by: …`가 나왔으면 `reboot` → 다시 로그인해 `atrium-prepare-host --trim-services --firewall`이 `0 step(s) changed`인지 본다.

**B. 이미 만든 호스트에서**: **(내 컴퓨터)** `scp ops/deploy/linux/prepare-host.sh root@<host>:/usr/local/sbin/atrium-prepare-host` →
`ssh root@<host>` → `atrium-prepare-host --dry-run --trim-services --firewall`(계획만 · 아무것도 바꾸지 않는다) → `--dry-run` 없이(터미널이면
한 번 묻는다 · `--yes`) → 위 4~5와 같다.

**확인**(호스트 · 운영자): `docker version --format '{{.Server.Version}}'`(28 이상) · `docker compose version` · `swapon --show` · (root) `ufw status verbose`
(`Default: deny (incoming)` · `22/tcp ALLOW IN`) · `fail2ban-client status sshd` · `sshd -T | grep -E '^(passwordauthentication|permitrootlogin)'`
(`no` · `without-password`). 바깥에서 `ssh -o PubkeyAuthentication=no atrium-ops@<host>`는 `Permission denied (publickey)`여야 한다.

### §7.3 이미지와 호스트 파일 옮기기

레지스트리를 쓰지 않는다(ADR-005 Amendment ⑤) — 이미지는 `docker save | ssh … docker load`로 넘긴다.

1. **(내 컴퓨터)** 설치할 커밋에서 `ops/deploy/build-image.sh --platform amd64 --save <DIR>`(arm64 호스트면 `arm64`) →
   `built atrium:<TAG>` · `<DIR>/atrium-<TAG>-amd64.tar`. 아키텍처가 다른 컴퓨터(Apple Silicon → amd64)는 buildx가 있어야 한다(§6.20).
2. **(내 컴퓨터)** `gzip -c <DIR>/atrium-<TAG>-amd64.tar | ssh atrium-ops@<host> 'gunzip | docker load'` → `Loaded image: atrium:<TAG>`.
   (같은 기계에 이미지가 있으면 `docker save atrium:<TAG> | gzip | ssh atrium-ops@<host> 'gunzip | docker load'`.)
3. **(내 컴퓨터)** 첫 설치 때만: `scp ops/deploy/compose.yaml ops/deploy/atrium-ctl atrium-ops@<host>:` — `install`이 이 둘을 `/opt/atrium`에 복사한다.

### §7.4 설치 — `atrium-ctl install`

**(호스트 · 운영자)**

```bash
./atrium-ctl install <TAG> --base-url https://atrium.example.com --company "Example Co" \
  --timezone America/Chicago --admin-email admin@example.com --admin-name "Example Admin"
```

→ `Atrium <TAG> is up on http://127.0.0.1:8000`. 데이터는 Docker 볼륨 `atrium-data`, 설정은 그 안의 `config/atrium.toml`이고,
`trusted_proxies`에는 compose 망의 게이트웨이(기본 `172.30.78.1`)와 Caddy 자리 주소가 들어간다 — 호스트의 `cloudflared`는 게이트웨이로
들어오므로 방문자 주소(`X-Forwarded-For`)를 믿는다. 플래그 · 실패 때 동작 · 다시 돌리기는 §6.21. 이후 명령은 `/opt/atrium/atrium-ctl …`(`status`에서
`health: healthy`).

- 이 절에서 `atrimem <명령>`은 **(호스트 · 운영자)** `cd /opt/atrium && docker compose exec atrium atrimem <명령>`의 줄임이다(파이프로 넘길 때는
  `exec -T`). 컨테이너 안에서 `--data`는 필요 없다(`/data`).
- **설정 고치기**(호스트 · root): `nano "$(docker volume inspect -f '{{.Mountpoint}}' atrium-data)/config/atrium.toml"` → (운영자)
  `cd /opt/atrium && docker compose restart atrium` → `atrium-ctl status`. 파일 주인(10001)과 0600은 그대로 둔다.

### §7.5 공개 주소 — Cloudflare Tunnel

1. **(Cloudflare 대시보드 — 사람)** Networking › Tunnels › Create Tunnel › Cloudflared → 이름(예: `atrium`) → 설치 안내 화면의
   명령 `cloudflared service install eyJ…`에서 `eyJ…` 긴 문자열이 터널 토큰이다. **안내의 설치 명령은 실행하지 않는다**(토큰을 명령줄과 서비스 파일에 남긴다).
   공개 호스트명은 그 터널의 Routes › Add route › Published application에서 붙인다: Hostname `atrium.example.com` · Service URL `http://127.0.0.1:8000`
   (유형과 URL이 한 칸이다) → 저장. 공개 호스트명은 `--base-url`의 호스트와 같아야 한다.
   **새 호스트명은 이 경로를 만든 뒤에 그 기기에서 처음 연다** — 그 전에 조회하면 "없음" 답이 DNS에 캐시되어 그 기기가 한동안 주소를 못 찾는다.
2. **(호스트 · root)** `atrium-prepare-host --only token --tunnel-token-stdin` → 프롬프트에 토큰을 붙여 넣는다(화면에 보이지 않는다) →
   `cloudflared is connected`(Cloudflare 엣지에 붙을 때까지 최대 60초 기다린다). 토큰이 틀리면 `cloudflared exits with it`, 60초 안에 붙지 못하면
   `has not connected … outbound TCP and UDP port 7844`로 exit 1 — 호스트(또는 공급자 방화벽)가 바깥 7844를 막는지 본다(`cloudflared`는 계속 시도한다).
   토큰은 `/etc/cloudflared/tunnel.env`(root · 0600)에만 남고 명령줄 · 로그 · 저널에 없다. 비밀번호 관리자 CLI가 있으면
   `<관리자 CLI가 토큰을 출력> | ssh root@<host> atrium-prepare-host --only token --tunnel-token-stdin`. 토큰을 바꿀 때도 같은 명령이다.
   Cloudflare의 복사 버튼은 토큰이 아니라 `cloudflared service install eyJ…` 명령 전체를 복사한다. **명령 전체를 프롬프트에 붙여 넣지 않는다** —
   입력 검사가 공백을 뺀 글자 종류만 보므로 명령 전체가 안전한 입력으로 걸러지지 않는다. 토큰만 뽑아 바로 넘기는 한 줄(**내 컴퓨터**, macOS):
   `pbpaste | grep -oE 'eyJ[A-Za-z0-9+/=_-]{100,}' | head -1 | ssh root@<host> atrium-prepare-host --only token --tunnel-token-stdin`
3. **(Cloudflare 대시보드 — 사람)** 도메인의 SSL/TLS의 **Always Use HTTPS**를 켠다. 끄면 `http://<host>/login`이 https로 넘기지 않고
   평문으로 200을 준다. 도메인(zone) 단위 설정이라 모든 하위 이름에 적용된다. 확인: **(내 컴퓨터)** `curl -sI http://atrium.example.com/` → `301`과 `https://` 주소의 `Location`.
4. 확인: 대시보드에서 터널이 `HEALTHY` · **바깥 망**(휴대폰 LTE 등)에서 `https://atrium.example.com/healthz` → `{"status":"ok"}`.
   **방문자 주소**(로그인 제한 ADR-006 ①이 방문자마다 세는지가 여기에 달려 있다): **(내 컴퓨터 — 바깥 망)**
   `curl -s -o /dev/null -w '%{http_code}\n' -H 'X-Forwarded-For: 1.2.3.4' -d 'email=nobody@example.com&password=wrong' https://atrium.example.com/login`
   (폼 토큰이 없어 403이어도 된다) → **(호스트 · 운영자)** `/opt/atrium/atrium-ctl logs | grep 'POST /login' | tail -1`이 **내 공인 IP**로 시작해야 한다.
   `1.2.3.4`로 시작하면 방문자가 자기 주소를 정할 수 있는 것이고, `172.30.78.1`이면 `trusted_proxies`가 빠진 것이다 — 둘 다 고친 뒤에 공개한다.
   `trusted_proxies`에 `127.0.0.1`을 넣지 않는다.
5. 끄기: **(호스트 · root)** `systemctl disable --now cloudflared`(앱과 `127.0.0.1` 접속은 그대로). 다시: `systemctl enable --now cloudflared`.

- 앱은 `X-Forwarded-For`만 본다(`CF-Connecting-IP`는 읽지 않는다). uvicorn은 그 목록의 **오른쪽 끝에서부터** 믿지 않는 첫 주소를 방문자로 본다.
  Cloudflare 엣지는 자기에게 접속한 주소를 목록의 오른쪽 끝에 붙이므로, 방문자가 보낸 가짜 주소는 그 왼쪽에 남고 방문자로 쓰이지 않는다 —
  그것을 실제로 보는 것이 위 4의 확인이다(VM 리허설의 대리 프록시로는 한 주소 · 덧붙은 주소 두 모양을 재현했다 — §4.2).
- `/mcp`는 상태 없는 JSON 응답이라(요청마다 POST 하나 · 오래 열린 스트림 없음) 쉬었다가 다음 도구 호출은 새 요청으로 간다. Cloudflare는 원본이
  100초 안에 답하지 않는 요청을 끊으므로(524) 그보다 오래 걸리는 도구 호출만 영향을 받는다 — **첫 실제 설치에서 확인할 것**: 몇 시간 쉰 뒤
  Claude Code의 첫 도구 호출이 다시 연결 없이 되는지.

### §7.6 첫 관리자 · MCP 연결

1. 첫 관리자: `atrimem user invite admin@example.com` → 출력된 링크(한 번만 보인다 · 72시간)를 그 사람에게만 전한다 → 링크에서 비밀번호를 정하고
   `https://atrium.example.com/login`.
2. 초기 데이터 체크리스트는 §6.6과 같다(명령은 위의 `atrium` 줄임으로).
3. MCP: §6.4와 같고 주소만 `https://atrium.example.com/mcp`다. 토큰은 `atrimem token create admin@example.com --name "Claude Code <기기>" --scope write`
   (출력은 한 번만 — 그 사람의 기기 설정에만 둔다). OAuth 커넥터는 설정 `[mcp] oauth = true`(§7.4 설정 고치기) 뒤 §6.4.

### §7.7 업데이트 · 롤백 · 백업 · 복원 확인

- **업데이트**: 새 이미지를 §7.3 1~2로 올린 뒤 **(호스트 · 운영자)** `/opt/atrium/atrium-ctl update <NEW_TAG>` → `Atrium <NEW_TAG> is healthy`.
  60초 안에 `/healthz`가 답하지 않으면 스스로 직전 태그로 돌아가고 exit 1(§6.21) — 실패는 60초 안에 알아채고 곧바로 되돌리기 시작하며, 직전 태그가
  다시 답하기까지 약 70초다(정지 5초 + 시작). 새 릴리스가 `compose.yaml`이나 `atrium-ctl`을 바꿨으면 update 전에
  그 둘을 `/opt/atrium/`에 덮어쓴다(`scp … atrium-ops@<host>:/opt/atrium/` — `.env`는 그대로).
- **롤백**: `/opt/atrium/atrium-ctl rollback`(스키마를 올린 릴리스에서 돌아갈 때는 확인을 묻는다 — `--yes`) → `Atrium <PREVIOUS> is healthy`.
- **백업**: 앱이 매일 `[backup] daily_at`(회사 시간대)에 만든다(§5). 지금 하나: `/opt/atrium/atrium-ctl backup-now`. 봉인(age — ADR-020)은 공개키를
  설정 `[backup] recipients`에 넣고 재시작한다(§7.4 설정 고치기 · 키 만들기는 §5). 이미지에 `age`가 들어 있다.
- **복원 확인**: `atrimem restore-check`(평문) → `match …` · 봉인한 설치는 `atrimem restore-check --sealed`(키 없이) → `sealed check: ok`, 월간 키 리허설은
  비밀키를 파이프로: `<관리자 CLI가 키를 출력> | docker compose exec -T atrium atrimem restore-check <가장 새 .tar.gz.age> --identity-stdin`(§5).
- **복원**(데이터를 백업으로 되돌릴 때): `/opt/atrium/atrium-ctl status`로 태그를 보고 → `cd /opt/atrium && docker compose stop atrium` →
  `docker run --rm -i --network none -v atrium-data:/data atrium:<TAG> restore /data/backups/<archive> --force`(봉인본은 `--identity-stdin`을 붙이고
  키를 파이프로) → `docker compose start atrium` → `atrium-ctl status`가 `healthy` · 로그인 · 최근 작업 확인. 덮기 전 DB는
  `backups/pre-restore-<시각>.sqlite`로 남는다(§5).
- **호스트 이전**(ADR-016 ④): 새 호스트에 §7.2~7.4 → 옛 호스트의 아카이브를 새 호스트의 `backups/`에 넣고(root로 볼륨 폴더에 복사 · `chown 10001:10001`)
  위 복원 → §7.5에서 같은 공개 호스트명을 새 터널로 옮긴다.

### §7.8 오프사이트 복사 — systemd 타이머 (`install-backup-copy.sh`)

macOS와 같은 `ops/deploy/macos/copy-backups.sh`를 root의 systemd 타이머가 매일 돈다 — 규칙 · 출력 · 오류 코드 · 상태 파일은 §5 오프사이트 복사와 같다
(봉인한 설치만 · 봉인본과 사이드카만 · `rclone check` · 26시간 최신성). cron이 아니라 타이머인 이유: 꺼져 있던 동안 놓친 실행을 다음 부팅에 하고
(`Persistent=true`), 실행마다 출력과 종료 코드가 저널에 남으며, Ubuntu에 따로 깔 것이 없다. root로 도는 것은 볼륨 폴더가 root 전용이기 때문이고,
상태 파일은 `backups/`의 주인(컨테이너 사용자 10001)에게 돌려주어 앱(Settings › System)이 읽는다.

1. 먼저 봉인: `atrimem restore-check --sealed`가 `sealed check: ok`(§7.7 백업).
2. **(호스트 · root)** `apt-get install -y rclone` → 원격 만들기는 §6.13 2와 같다. 호스트에는 브라우저가 없으므로 자동 설정을 묻는 곳에서 `n`을 고르고,
   rclone이 보여 주는 `rclone authorize "drive" …`를 **(내 컴퓨터)**에서 돌려 받은 토큰을 붙여 넣는다. 설정은 `/root/.config/rclone/rclone.conf`에
   남는다(레포 밖). 확인: `rclone lsd <remote>:`.
3. **(내 컴퓨터)** `scp -r ops/deploy/linux ops/deploy/macos root@<host>:/root/atrium-deploy/`(두 폴더를 나란히 — 설치 스크립트가 `../macos/`에서
   복사 스크립트를 가져간다).
4. **(호스트 · root)** `bash /root/atrium-deploy/linux/install-backup-copy.sh --remote <remote>:<path> --copy-at 05:00 --dry-run`
   → 만들어질 유닛을 본 뒤 `--dry-run` 없이 → `backup copy: daily at 05:00 America/Chicago (after the backup at 03:30) …`와 다음 실행 시각.
   시각은 **회사 시간대**다 — 설치 설정의 `[company] timezone`을 읽는다(호스트 시계는 보통 UTC라 그대로 두면 그날 백업 전에 돌아 전날 슬롯을 보낼 수 있다).
   `--copy-at`이 `[backup] daily_at`(기본 03:30)보다 이르거나 같으면, `--timezone`이 회사 시간대와 다르면 거절한다. 설정을 읽을 수 없을 때만
   `--timezone <회사 시간대>`를 준다. 복사 스크립트는 `/usr/local/lib/atrium/`(root 소유)에, 유닛은
   `/etc/systemd/system/atrium-backup-copy.{service,timer}`에 놓인다. 보통 폴더 복사(`--dest <폴더>`)도 같은 플래그다.
5. 한 번 손으로: `systemctl start atrium-backup-copy.service && journalctl -u atrium-backup-copy -n 20 --no-pager` →
   `off-site: N files on <remote>:<path>, remote matches · newest backup <시각>` · `rclone ls <remote>:<path>`에 `atrium-<요일>.tar.gz.age`와 `.json`만.
6. 확인: `systemctl list-timers atrium-backup-copy.timer` · Settings › System의 `Last off-site check`. 실패는 저널의 `error:` 줄(경로는 여기에만).
   끄기: `install-backup-copy.sh --remove`(복사본 · 원격 · 상태 파일은 남는다 — 남은 상태 파일은 26시간 뒤 `Error`로 보이므로 사람이 지운다).
   시각 · 원격을 바꿀 때는 새 플래그로 4를 다시 한다.
