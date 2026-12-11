#!/usr/bin/env bash
# shellcheck disable=SC2317,SC2329  # the step functions are called by name: "check_$step", "do_$step"
# Prepare a fresh Ubuntu 24.04 host for Atrium (ADR-005 Amendment 2026-12-01 · RUNBOOK §7).
#
#   prepare-host.sh [--operator NAME] [--swap-size SIZE] [--trim-services] [--firewall] [--key-login-confirmed] [--tunnel-token-stdin | --tunnel-token-file FILE] [--no-updates] [--only STEPS] [--unattended] [--yes] [--log FILE] [--dry-run] [--user-data]
#
# Steps, in order (each says `ok` when the host already is that way and changes nothing then, so a
# second run changes nothing):
#   updates     refresh the package lists, apply pending security updates (unattended-upgrade),
#               report /var/run/reboot-required. Never reboots.
#   autoupgrade unattended security upgrades on (APT::Periodic).
#   swap        a swap file (default 1G at /swapfile) when the host has no swap.
#   docker      Docker Engine and the compose plugin from Docker's apt repository.
#   operator    a non-root operator (default atrium-ops) in the docker group, with root's SSH keys
#               when it has none, owning the install root /opt/atrium (atrium-ctl).
#   cloudflared cloudflared from Cloudflare's apt repository and a cloudflared.service that reads
#               the tunnel token from /etc/cloudflared/tunnel.env (0600) and waits until it exists.
#   token       only with --tunnel-token-stdin / --tunnel-token-file: writes that file and
#               (re)starts cloudflared. The token is never printed, logged or put on a command line.
#   fail2ban    fail2ban with an sshd jail (systemd journal backend).
#   trim        only with --trim-services: stop and disable multipathd, ModemManager and udisks2.
#               Nothing else — monitoring agents (DigitalOcean's do-agent, droplet-agent) stay.
#   ssh         password and keyboard-interactive login off, root only with a key.
#   firewall    only with --firewall: ufw, default deny incoming, allow outgoing, allow 22/tcp.
#
# Lock-out guard: root's key login is the only way to administer this host (the operator has no
# sudo), so `ssh` (when it would change anything) and `firewall` run only when root has a usable
# authorized key and a root login with one of those keys has been seen — "Accepted publickey for
# root … SHA256:<a key in /root/.ssh/authorized_keys>" in sshd's log — or the operator passes
# --key-login-confirmed. A provider's web console that logs in with a temporary key must not be what
# confirms it: log in with your own key. `firewall` also refuses unless SSH listens on port 22 and
# nowhere else (sshd -T, ssh.socket and the listening sockets). A guarded step that cannot run yet is
# deferred, not failed: log in as root with your key, then run this again. If you are ever locked
# out, the provider's web console still reaches the host.
#
# --dry-run prints the plan (what each step would do) and changes nothing. --unattended never asks
# (cloud-init); otherwise, at a terminal, the plan is shown and you are asked once (--yes answers).
# Everything is also appended to --log (default /var/log/atrium-prepare-host.log). --only runs a
# comma-separated subset (e.g. --only firewall). --user-data prints cloud-init user-data that writes
# this script to /usr/local/sbin/atrium-prepare-host and runs it with the other flags given, once,
# at first boot; it refuses token flags (a tunnel token never goes into user-data) and
# --key-login-confirmed (at first boot nobody can have confirmed a key login). One run at a time:
# a second run waits for the first (a lock on /run/atrium-prepare-host.lock).
#
# Exit: 0 every requested step is in place · 3 a guarded step was deferred (the rest is in place) ·
# 1 an error · 2 usage.
set -euo pipefail

ALL_STEPS="updates autoupgrade swap docker operator cloudflared token fail2ban trim ssh firewall"
OPERATOR="atrium-ops"
INSTALL_ROOT="${ATRIUM_ROOT:-/opt/atrium}" # atrium-ctl's install root (it reads the same variable)
SWAP_FILE="/swapfile"
SWAP_SIZE="1G"
LOG_FILE="/var/log/atrium-prepare-host.log"
LOCK_FILE="${PREPARE_LOCK:-/run/atrium-prepare-host.lock}"
LOCK_WAIT_SECONDS="${PREPARE_LOCK_WAIT:-1800}"
ROOT_HOME="${PREPARE_ROOT_HOME:-/root}" # tests point it at a scratch folder
TUNNEL_WAIT_SECONDS=60
SSHD_DROPIN="/etc/ssh/sshd_config.d/00-atrium.conf"
F2B_JAIL="/etc/fail2ban/jail.d/atrium-sshd.local"
AUTO_UPGRADES="/etc/apt/apt.conf.d/20auto-upgrades"
DOCKER_KEY="/etc/apt/keyrings/docker.asc"
DOCKER_LIST="/etc/apt/sources.list.d/docker.list"
CF_KEY="/usr/share/keyrings/cloudflare-main.gpg"
CF_LIST="/etc/apt/sources.list.d/cloudflared.list"
CF_UNIT="/etc/systemd/system/cloudflared.service"
CF_ENV="${PREPARE_CF_ENV:-/etc/cloudflared/tunnel.env}" # tests point it at a scratch file
TRIM_UNITS="multipathd.service multipathd.socket ModemManager.service udisks2.service"
MIN_DOCKER=28 # atrium-ctl needs 28+ (RUNBOOK §6.21)
APT_WAIT_SECONDS=900
OS_RELEASE="${PREPARE_OS_RELEASE:-/etc/os-release}"
SELF="${BASH_SOURCE[0]}"
EMERGENCY="If SSH ever locks you out, use the provider's web console (DigitalOcean: the Droplet's Access › Recovery Console)."

usage() {
  sed -n 's/^#   \(prepare-host.sh .*\)/usage: \1/p' "$SELF" >&2
  exit 2
}

DRY_RUN=0 UNATTENDED=0 ASSUME_YES=0 FIREWALL=0 TRIM=0 UPDATES=1 KEY_CONFIRMED=0 USER_DATA=0
TOKEN_FROM="" TOKEN_FILE="" ONLY="" PASS_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --operator | --swap-size | --tunnel-token-file | --only | --log)
      [ $# -ge 2 ] || usage
      case "$1" in
        --operator) OPERATOR="$2" ;;
        --swap-size) SWAP_SIZE="$2" ;;
        --tunnel-token-file) TOKEN_FROM="file" TOKEN_FILE="$2" ;;
        --only) ONLY="$2" ;;
        --log) LOG_FILE="$2" ;;
      esac
      [ "$1" = --tunnel-token-file ] || PASS_ARGS+=("$1" "$2")
      shift 2
      ;;
    --tunnel-token-stdin) TOKEN_FROM="stdin"; shift ;;
    --trim-services) TRIM=1; PASS_ARGS+=("$1"); shift ;;
    --firewall) FIREWALL=1; PASS_ARGS+=("$1"); shift ;;
    --key-login-confirmed) KEY_CONFIRMED=1; PASS_ARGS+=("$1"); shift ;;
    --no-updates) UPDATES=0; PASS_ARGS+=("$1"); shift ;;
    --unattended) UNATTENDED=1; shift ;;
    --yes | -y) ASSUME_YES=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --user-data) USER_DATA=1; shift ;;
    -h | --help) usage ;;
    *) usage ;;
  esac
done

die() {
  echo "error: $*" >&2
  exit 1
}

[[ "$OPERATOR" =~ ^[a-z_][a-z0-9_-]{0,30}$ ]] || die "bad --operator (a lower-case user name): $OPERATOR"
[ "$OPERATOR" != root ] || die "--operator must not be root"
[[ "$SWAP_SIZE" =~ ^[1-9][0-9]*[MG]$ ]] || die "bad --swap-size (e.g. 1G or 512M): $SWAP_SIZE"
for step in ${ONLY//,/ }; do
  case " $ALL_STEPS " in
    *" $step "*) ;;
    *) die "unknown step in --only: $step (steps: $ALL_STEPS)" ;;
  esac
done

# ---- cloud-init user-data -----------------------------------------------------------------------

if [ "$USER_DATA" -eq 1 ]; then
  [ -z "$TOKEN_FROM" ] || die "--user-data takes no tunnel token: user-data is readable from the provider's metadata service by anything on the host — give the token over SSH afterwards (--tunnel-token-stdin)"
  [ "$KEY_CONFIRMED" -eq 0 ] || die "--user-data takes no --key-login-confirmed: at first boot nobody has logged in yet — log in as root with your key, then run atrium-prepare-host again"
  args="--unattended"
  for arg in "${PASS_ARGS[@]}"; do
    [[ "$arg" =~ ^[A-Za-z0-9_.,/=:-]+$ ]] || die "a flag value user-data cannot carry as is: $arg"
    args+=" $arg"
  done
  cat <<EOF
#cloud-config
# Atrium host preparation (RUNBOOK §7.2), made by: prepare-host.sh --user-data${PASS_ARGS[*]:+ ${PASS_ARGS[*]}}
# Writes the script below to /usr/local/sbin/atrium-prepare-host and runs it once at first boot;
# its log is /var/log/atrium-prepare-host.log. Exit 3 (a step waits for your first root key login)
# is expected here and not an error. Holds no secrets.
write_files:
  - path: /usr/local/sbin/atrium-prepare-host
    owner: root:root
    permissions: "0755"
    encoding: b64
    content: $(base64 <"$SELF" | tr -d '\n')
runcmd:
  - [sh, -c, "/usr/local/sbin/atrium-prepare-host $args; rc=\$?; [ \$rc -eq 0 ] || [ \$rc -eq 3 ]"]
EOF
  exit 0
fi

# ---- what runs ----------------------------------------------------------------------------------

wanted() {
  if [ -n "$ONLY" ]; then
    case ",$ONLY," in *",$1,"*) return 0 ;; esac
    return 1
  fi
  case "$1" in
    updates) [ "$UPDATES" -eq 1 ] ;;
    token) [ -n "$TOKEN_FROM" ] ;;
    trim) [ "$TRIM" -eq 1 ] ;;
    firewall) [ "$FIREWALL" -eq 1 ] ;;
    *) return 0 ;;
  esac
}

[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"
[ -r "$OS_RELEASE" ] || die "cannot read $OS_RELEASE"
OS_ID="$(sed -n 's/^ID=//p' "$OS_RELEASE" | tr -d '"')"
OS_VERSION="$(sed -n 's/^VERSION_ID=//p' "$OS_RELEASE" | tr -d '"')"
CODENAME="$(sed -n 's/^VERSION_CODENAME=//p' "$OS_RELEASE" | tr -d '"')"
{ [ "$OS_ID" = ubuntu ] && [ "$OS_VERSION" = 24.04 ]; } || die "this script is for Ubuntu 24.04 (found $OS_ID $OS_VERSION)"

# The tunnel token: read once, kept in this shell only, never echoed.
TOKEN=""
if [ "$TOKEN_FROM" = stdin ]; then
  if [ -t 0 ]; then
    printf 'Cloudflare Tunnel token (not shown): ' >&2
    IFS= read -rs TOKEN || true
    echo >&2
  else
    IFS= read -r TOKEN || true
  fi
elif [ "$TOKEN_FROM" = file ]; then
  [ -r "$TOKEN_FILE" ] || die "cannot read --tunnel-token-file $TOKEN_FILE"
  TOKEN="$(head -n 1 "$TOKEN_FILE")"
fi
TOKEN="${TOKEN//[[:space:]]/}"
if [ -n "$TOKEN_FROM" ] && ! [[ "$TOKEN" =~ ^[A-Za-z0-9+/=_-]{32,}$ ]]; then
  die "the tunnel token is empty or not a token (base64 from the Cloudflare dashboard) — not shown"
fi

export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
APT=(apt-get -y -qq -o DPkg::Lock::Timeout="$APT_WAIT_SECONDS"
  -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

if [ "$DRY_RUN" -eq 0 ]; then
  # One run at a time (cloud-init's first-boot run and one by hand would race on apt and the units).
  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    echo "another prepare-host.sh run holds $LOCK_FILE (cloud-init at first boot?) — waiting up to ${LOCK_WAIT_SECONDS}s" >&2
    flock -w "$LOCK_WAIT_SECONDS" 9 || die "another prepare-host.sh run still holds $LOCK_FILE — try again when it is done"
  fi
  mkdir -p "$(dirname "$LOG_FILE")"
  touch "$LOG_FILE" && chmod 600 "$LOG_FILE"
  exec > >(tee -a "$LOG_FILE") 2>&1
  echo "==== $(date -u '+%Y-%m-%dT%H:%M:%SZ') prepare-host.sh$( [ "$UNATTENDED" -eq 0 ] || echo ' --unattended')"
fi

# ---- small helpers ------------------------------------------------------------------------------

installed() {
  [ "$(dpkg-query -W -f '${Status}' "$1" 2>/dev/null)" = "install ok installed" ]
}

# The expected text of a file (stdin) equals PATH?
same_as() {
  [ -f "$1" ] && cmp -s - "$1"
}

# put_file PATH MODE — write stdin to PATH (root-owned) unless it already holds exactly that.
put_file() {
  local tmp
  tmp="$(mktemp)"
  cat >"$tmp"
  if [ -f "$1" ] && cmp -s "$tmp" "$1"; then
    rm -f "$tmp"
    return 0
  fi
  mkdir -p "$(dirname "$1")"
  install -m "$2" -o root -g root "$tmp" "$1"
  rm -f "$tmp"
}

# Wait for apt jobs this host runs by itself (apt-daily, unattended-upgrades at first boot). Matched
# on the command line: unattended-upgrades.service keeps an idle unattended-upgrade-shutdown running.
APT_JOBS='apt\.systemd\.daily|/usr/bin/unattended-upgrade( |$)|^(/usr/bin/)?(apt|apt-get|dpkg) '
wait_for_apt() {
  local waited=0
  while pgrep -f "$APT_JOBS" >/dev/null 2>&1; do
    if [ "$waited" -ge "$APT_WAIT_SECONDS" ]; then
      echo "warning: another apt job is still running after ${APT_WAIT_SECONDS}s — going on" >&2
      return 0
    fi
    [ "$waited" -gt 0 ] || echo "   waiting for another apt job to finish"
    sleep 5
    waited=$((waited + 5))
  done
}

APT_UPDATED=0
apt_update() {
  wait_for_apt
  "${APT[@]}" update >/dev/null
  APT_UPDATED=1
}

security_pending() {
  apt-get -s upgrade 2>/dev/null | grep -c '^Inst .*-security' || true
}

sshd_value() {
  sshd -T 2>/dev/null | sed -n "s/^$1 //p" | head -n 1
}

# The fingerprints (SHA256:…) of the keys in root's authorized_keys, one per line.
root_key_fingerprints() {
  local file="$ROOT_HOME/.ssh/authorized_keys"
  [ -s "$file" ] || return 0
  ssh-keygen -l -f "$file" 2>/dev/null | grep -oE 'SHA256:[A-Za-z0-9+/]+' || true
}

# Has root logged in with one of the keys in its authorized_keys? (sshd logs the key's fingerprint.)
root_key_login_seen() {
  local log seen keys
  keys="$(root_key_fingerprints)"
  [ -n "$keys" ] || return 1
  log="$({
    journalctl -q --no-pager -t sshd -t sshd-session 2>/dev/null || true
    cat /var/log/auth.log 2>/dev/null || true
  })"
  seen="$(grep -E 'Accepted publickey for root from ' <<<"$log" | grep -oE 'SHA256:[A-Za-z0-9+/]+' || true)"
  [ -n "$seen" ] && grep -qxFf <(printf '%s\n' "$keys") <<<"$seen"
}

# Why the lock-out guard holds a step back, or nothing when it may run.
guard_reason() {
  [ -n "$(root_key_fingerprints)" ] || { echo "root has no authorized SSH key ($ROOT_HOME/.ssh/authorized_keys)"; return 0; }
  [ "$KEY_CONFIRMED" -eq 1 ] || root_key_login_seen \
    || echo "no root login with a key from root's authorized_keys seen yet — log in as root with your own key (not the provider's web console), then run again"
}

# ---- the steps: check_<step> (read-only: in place?) · do_<step> (make it so) ---------------------

describe() {
  case "$1" in
    updates) echo "refresh package lists, apply pending security updates" ;;
    autoupgrade) echo "unattended security upgrades on" ;;
    swap) echo "swap file $SWAP_FILE ($SWAP_SIZE) when there is no swap" ;;
    docker) echo "Docker Engine $MIN_DOCKER+ with the compose plugin (Docker's apt repository)" ;;
    operator) echo "operator $OPERATOR in the docker group, SSH keys, owns $INSTALL_ROOT" ;;
    cloudflared) echo "cloudflared (Cloudflare's apt repository) + cloudflared.service reading $CF_ENV" ;;
    token) echo "tunnel token into $CF_ENV (0600, not shown), restart cloudflared" ;;
    fail2ban) echo "fail2ban with an sshd jail" ;;
    trim) echo "stop and disable unused services: multipathd, ModemManager, udisks2" ;;
    ssh) echo "sshd: no password or keyboard-interactive login, root with a key only" ;;
    firewall) echo "ufw: deny incoming, allow outgoing, allow 22/tcp only" ;;
  esac
}

do_updates() {
  local before after
  apt_update
  before="$(security_pending)"
  if [ "$before" -eq 0 ]; then
    echo "   no pending security updates"
    return 0
  fi
  echo "   $before security update(s) pending — unattended-upgrade"
  wait_for_apt
  unattended-upgrade || echo "warning: unattended-upgrade exited $? — see /var/log/unattended-upgrades/" >&2
  after="$(security_pending)"
  echo "   security updates still pending: $after"
  CHANGED=$((CHANGED + 1))
}

auto_upgrades_text() {
  printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n'
}
check_autoupgrade() {
  installed unattended-upgrades \
    && [ "$(apt-config dump APT::Periodic::Unattended-Upgrade 2>/dev/null | sed -n 's/.*"\(.*\)";/\1/p')" = 1 ] \
    && [ "$(apt-config dump APT::Periodic::Update-Package-Lists 2>/dev/null | sed -n 's/.*"\(.*\)";/\1/p')" = 1 ]
}
do_autoupgrade() {
  installed unattended-upgrades || { [ "$APT_UPDATED" -eq 1 ] || apt_update; "${APT[@]}" install unattended-upgrades; }
  auto_upgrades_text | put_file "$AUTO_UPGRADES" 644
}

check_swap() { [ -n "$(swapon --show=NAME --noheadings 2>/dev/null)" ]; }
do_swap() {
  if [ ! -f "$SWAP_FILE" ]; then
    fallocate -l "$SWAP_SIZE" "$SWAP_FILE"
  fi
  chmod 600 "$SWAP_FILE"
  mkswap "$SWAP_FILE" >/dev/null
  swapon "$SWAP_FILE"
  grep -Eq "^${SWAP_FILE}[[:space:]]" /etc/fstab || echo "$SWAP_FILE none swap sw 0 0" >>/etc/fstab
}

docker_major() {
  local version
  version="$(docker version --format '{{.Server.Version}}' 2>/dev/null)" || return 1
  echo "${version%%.*}"
}
check_docker() {
  local major
  major="$(docker_major)" || return 1
  [[ "$major" =~ ^[0-9]+$ ]] && [ "$major" -ge "$MIN_DOCKER" ] && docker compose version >/dev/null 2>&1 \
    && systemctl is-enabled docker >/dev/null 2>&1
}
do_docker() {
  if installed docker.io; then
    die "Ubuntu's docker.io package is installed — remove it (apt-get remove docker.io) and run again; this host uses Docker's own packages"
  fi
  install -m 0755 -d /etc/apt/keyrings
  if [ ! -s "$DOCKER_KEY" ]; then
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o "$DOCKER_KEY"
    chmod 644 "$DOCKER_KEY"
  fi
  echo "deb [arch=$(dpkg --print-architecture) signed-by=$DOCKER_KEY] https://download.docker.com/linux/ubuntu $CODENAME stable" \
    | put_file "$DOCKER_LIST" 644
  apt_update
  "${APT[@]}" install docker-ce docker-ce-cli containerd.io docker-compose-plugin
  systemctl enable --now docker
  echo "   $(docker version --format 'Docker Engine {{.Server.Version}}') · $(docker compose version)"
}

operator_home() { getent passwd "$OPERATOR" | cut -d: -f6; }
check_operator() {
  local home
  id "$OPERATOR" >/dev/null 2>&1 || return 1
  home="$(operator_home)"
  grep -qx docker < <(id -nG "$OPERATOR" | tr ' ' '\n') || return 1
  [ -s "$home/.ssh/authorized_keys" ] || [ ! -s /root/.ssh/authorized_keys ] || return 1
  [ -d "$INSTALL_ROOT" ] && [ "$(stat -c %U "$INSTALL_ROOT")" = "$OPERATOR" ]
}
do_operator() {
  local home
  if ! id "$OPERATOR" >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash "$OPERATOR"
    echo "   created $OPERATOR (no password: SSH keys only)"
  fi
  getent group docker >/dev/null || groupadd docker
  usermod -aG docker "$OPERATOR"
  home="$(operator_home)"
  if [ ! -s "$home/.ssh/authorized_keys" ] && [ -s /root/.ssh/authorized_keys ]; then
    install -d -m 700 -o "$OPERATOR" -g "$OPERATOR" "$home/.ssh"
    install -m 600 -o "$OPERATOR" -g "$OPERATOR" /root/.ssh/authorized_keys "$home/.ssh/authorized_keys"
    echo "   copied root's authorized keys to $OPERATOR"
  fi
  install -d -m 750 -o "$OPERATOR" -g "$OPERATOR" "$INSTALL_ROOT"
}

cf_unit_text() {
  cat <<EOF
# Written by prepare-host.sh (Atrium, RUNBOOK §7). The tunnel token lives in $CF_ENV (root, 0600)
# as TUNNEL_TOKEN=…, so it is on no command line and in no log; the service waits for that file.
[Unit]
Description=Cloudflare Tunnel (Atrium front door)
After=network-online.target
Wants=network-online.target
ConditionPathExists=$CF_ENV

[Service]
Type=notify
EnvironmentFile=$CF_ENV
ExecStart=/usr/bin/cloudflared --no-autoupdate tunnel run
Restart=on-failure
RestartSec=5s
TimeoutStartSec=0
DynamicUser=yes
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
EOF
}
check_cloudflared() {
  installed cloudflared && cf_unit_text | same_as "$CF_UNIT" && systemctl is-enabled cloudflared >/dev/null 2>&1
}
do_cloudflared() {
  if ! installed cloudflared; then
    install -m 0755 -d "$(dirname "$CF_KEY")"
    [ -s "$CF_KEY" ] || curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o "$CF_KEY"
    echo "deb [signed-by=$CF_KEY] https://pkg.cloudflare.com/cloudflared any main" | put_file "$CF_LIST" 644
    apt_update
    "${APT[@]}" install cloudflared
  fi
  if [ -f "$CF_UNIT" ] && ! cf_unit_text | same_as "$CF_UNIT"; then
    echo "   replacing $CF_UNIT (a unit from \`cloudflared service install\` carries the token on its command line)"
  fi
  cf_unit_text | put_file "$CF_UNIT" 644
  systemctl daemon-reload
  systemctl enable cloudflared >/dev/null 2>&1
  echo "   $(cloudflared --version 2>/dev/null | head -n 1)"
}

check_token() {
  printf 'TUNNEL_TOKEN=%s\n' "$TOKEN" | same_as "$CF_ENV"
}
# cloudflared is Type=notify: it is `active` only once connected to Cloudflare's edge, so the
# restart is not waited on (it could block for ever) — its state is polled for TUNNEL_WAIT_SECONDS.
do_token() {
  local restarts state waited=0
  install -d -m 755 "$(dirname "$CF_ENV")"
  (umask 077; printf 'TUNNEL_TOKEN=%s\n' "$TOKEN" >"$CF_ENV.new") # root's, 0600, never on a command line
  mv -f "$CF_ENV.new" "$CF_ENV"
  restarts="$(systemctl show -p NRestarts --value cloudflared 2>/dev/null || echo 0)"
  systemctl restart --no-block cloudflared
  while :; do
    sleep 2
    waited=$((waited + 2))
    state="$(systemctl is-active cloudflared 2>/dev/null || true)"
    [ "$state" != active ] || break
    if [ "$state" = failed ] || [ "$(systemctl show -p NRestarts --value cloudflared 2>/dev/null || echo 0)" != "$restarts" ]; then
      die "the token is written, but cloudflared exits with it — journalctl -u cloudflared (the token is not in it); copy the token again from the Cloudflare dashboard"
    fi
    [ "$waited" -lt "$TUNNEL_WAIT_SECONDS" ] \
      || die "the token is written, but cloudflared has not connected to Cloudflare in ${TUNNEL_WAIT_SECONDS}s — can this host reach the edge (outbound TCP and UDP port 7844)? journalctl -u cloudflared; it keeps trying"
  done
  echo "   cloudflared is connected — the tunnel shows HEALTHY in the Cloudflare dashboard"
}

f2b_jail_text() {
  cat <<'EOF'
# Written by prepare-host.sh (Atrium, RUNBOOK §7): ban an address for an hour after 5 failed SSH
# logins within 10 minutes. sshd logs to the journal on this host.
[sshd]
enabled = true
backend = systemd
port = 22
maxretry = 5
findtime = 10m
bantime = 1h
EOF
}
check_fail2ban() {
  installed fail2ban && installed python3-systemd && f2b_jail_text | same_as "$F2B_JAIL" \
    && systemctl is-enabled fail2ban >/dev/null 2>&1 && systemctl is-active fail2ban >/dev/null 2>&1
}
do_fail2ban() {
  if ! installed fail2ban || ! installed python3-systemd; then
    [ "$APT_UPDATED" -eq 1 ] || apt_update
    "${APT[@]}" install fail2ban python3-systemd
  fi
  f2b_jail_text | put_file "$F2B_JAIL" 644
  systemctl enable fail2ban >/dev/null 2>&1
  systemctl restart fail2ban
  sleep 2
  fail2ban-client status sshd 2>/dev/null | sed -n 's/^.*\(Currently banned\|Total failed\).*/   &/p' | head -n 2 || true
}

unit_known() { [ -n "$(systemctl list-unit-files --no-legend "$1" 2>/dev/null)" ]; }
check_trim() {
  local unit
  for unit in $TRIM_UNITS; do
    unit_known "$unit" || continue
    systemctl is-enabled "$unit" >/dev/null 2>&1 && return 1
    systemctl is-active "$unit" >/dev/null 2>&1 && return 1
  done
  return 0
}
do_trim() {
  local unit
  for unit in $TRIM_UNITS; do
    if ! unit_known "$unit"; then
      echo "   $unit: not on this host"
      continue
    fi
    if systemctl is-enabled "$unit" >/dev/null 2>&1 || systemctl is-active "$unit" >/dev/null 2>&1; then
      systemctl disable --now "$unit" >/dev/null 2>&1 || true
      echo "   disabled $unit"
    fi
  done
  echo "   kept everything else (monitoring agents such as do-agent and droplet-agent included)"
}

sshd_text() {
  cat <<'EOF'
# Written by prepare-host.sh (Atrium, RUNBOOK §7). Sorted before 50-cloud-init.conf, so these win
# (sshd keeps the first value it reads). Keys only; root may log in with a key, never a password.
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
PubkeyAuthentication yes
EOF
}
check_ssh() {
  [ "$(sshd_value passwordauthentication)" = no ] \
    && [ "$(sshd_value kbdinteractiveauthentication)" = no ] \
    && case "$(sshd_value permitrootlogin)" in without-password | prohibit-password | no) true ;; *) false ;; esac \
    && [ "$(sshd_value pubkeyauthentication)" = yes ]
}
do_ssh() {
  local previous=""
  [ ! -f "$SSHD_DROPIN" ] || previous="$(cat "$SSHD_DROPIN")"
  sshd_text | put_file "$SSHD_DROPIN" 644
  if ! sshd -t; then
    if [ -n "$previous" ]; then printf '%s\n' "$previous" >"$SSHD_DROPIN"; else rm -f "$SSHD_DROPIN"; fi
    die "sshd rejected the new settings — put back as it was"
  fi
  systemctl try-reload-or-restart ssh
  check_ssh || die "sshd does not report the new settings (sshd -T) — check $SSHD_DROPIN"
  echo "   new SSH logins: key only. Sessions already open stay open."
}

ufw_ok() {
  local status
  status="$(ufw status verbose 2>/dev/null)" || return 1
  grep -q '^Status: active' <<<"$status" \
    && grep -q 'Default: deny (incoming), allow (outgoing)' <<<"$status" \
    && grep -Eq '^22/tcp +ALLOW IN +Anywhere( |$)' <<<"$status"
}
ufw_extra_rules() {
  ufw status 2>/dev/null | sed -n '/^--/,$p' | sed '1d' | grep -Ev '^22/tcp( \(v6\))? +ALLOW +Anywhere( \(v6\))?( |$)' | grep -v '^$' || true
}
check_firewall() { command -v ufw >/dev/null 2>&1 && ufw_ok; }
# The ports SSH is set to, or does, listen on: sshd's config, ssh.socket (Ubuntu 24.04 starts sshd
# by socket activation) and the TCP sockets sshd holds now.
ssh_ports() {
  {
    sshd -T 2>/dev/null | sed -n 's/^port //p'
    systemctl show -p Listen --value ssh.socket 2>/dev/null | grep -oE ':[0-9]+ \(Stream\)' | grep -oE '[0-9]+' || true
    ss -Hltnp 2>/dev/null | awk '/"sshd"/ { n = split($4, a, ":"); print a[n] }'
  } | sort -un | tr '\n' ' '
}
do_firewall() {
  local ports extra
  ports="$(ssh_ports)"
  [ "$ports" = "22 " ] || die "SSH is set to or listens on port(s) ${ports:-unknown}, not 22 only — the firewall allows 22 only; not enabling it"
  [ -n "$(ss -Hltn 'sport = :22' 2>/dev/null)" ] || die "nothing listens on TCP port 22 — not enabling a firewall that allows SSH there only"
  command -v ufw >/dev/null 2>&1 || { [ "$APT_UPDATED" -eq 1 ] || apt_update; "${APT[@]}" install ufw; }
  ufw allow 22/tcp comment 'ssh' >/dev/null # first: SSH stays allowed whatever happens next
  ufw default deny incoming >/dev/null
  ufw default allow outgoing >/dev/null
  ufw --force enable >/dev/null
  ufw_ok || die "ufw does not show the expected rules — ufw status verbose"
  extra="$(ufw_extra_rules)"
  [ -z "$extra" ] || printf 'warning: ufw keeps other rules it already had (remove them by hand if unwanted):\n%s\n' "$extra" >&2
  echo "   ufw active: incoming denied except 22/tcp (published Docker ports bypass ufw — Atrium's is on 127.0.0.1 only)"
}

# ---- plan · run · summary -----------------------------------------------------------------------

STEPS=()
for step in $ALL_STEPS; do
  wanted "$step" && STEPS+=("$step")
done
[ ${#STEPS[@]} -gt 0 ] || die "no step to run"
[ "${#STEPS[@]}" -ne 1 ] || [ "${STEPS[0]}" != token ] || [ -n "$TOKEN_FROM" ] \
  || die "--only token needs --tunnel-token-stdin or --tunnel-token-file"

GUARD="$(guard_reason)"
STATES=() # STATES[i] is ok, do or wait for STEPS[i]
echo "Atrium host preparation — $OS_ID $OS_VERSION ($(dpkg --print-architecture)), operator $OPERATOR"
echo "Plan:"
for i in "${!STEPS[@]}"; do
  step="${STEPS[$i]}"
  if [ "$step" = updates ]; then
    state="do"
    note="$(security_pending) pending by the package lists as they are (refreshed first)"
  elif "check_$step"; then
    state="ok"
    note="already in place"
  elif { [ "$step" = ssh ] || [ "$step" = firewall ]; } && [ -n "$GUARD" ]; then
    state="wait"
    note="$GUARD"
  else
    state="do"
    note=""
  fi
  STATES[i]="$state"
  printf '  %-4s %-11s %s%s\n' "$state" "$step" "$(describe "$step")" "${note:+ — $note}"
done
echo "  $EMERGENCY"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "dry run: nothing changed"
  exit 0
fi
if [ "$UNATTENDED" -eq 0 ] && [ "$ASSUME_YES" -eq 0 ] && [ -t 0 ] && [ "$TOKEN_FROM" != stdin ]; then
  printf 'Go ahead? [y/N] '
  read -r reply || reply=""
  case "$reply" in y | Y | yes) ;; *) echo "nothing changed"; exit 0 ;; esac
fi

CHANGED=0 DEFERRED=()
for i in "${!STEPS[@]}"; do
  step="${STEPS[$i]}"
  case "${STATES[$i]}" in
    ok) echo "ok      $step" ;;
    wait)
      echo "wait    $step — $GUARD"
      DEFERRED+=("$step")
      ;;
    do)
      echo "doing   $step — $(describe "$step")"
      if [ "$step" = updates ]; then
        do_updates
      else
        "do_$step"
        CHANGED=$((CHANGED + 1))
        "check_$step" || die "$step is still not in place after running it"
      fi
      echo "done    $step"
      ;;
  esac
done

echo "Summary: $CHANGED step(s) changed the host, ${#DEFERRED[@]} deferred."
if [ -f /var/run/reboot-required ]; then
  echo "  reboot required by: $(tr '\n' ' ' </var/run/reboot-required.pkgs 2>/dev/null)— reboot when convenient (sudo reboot); nothing here reboots."
else
  echo "  no reboot required"
fi
if [ -f "$CF_ENV" ]; then
  echo "  tunnel token: present ($CF_ENV) · cloudflared $(systemctl is-active cloudflared 2>/dev/null || true)"
elif wanted cloudflared; then
  echo "  tunnel token: not yet — give it over SSH: sudo $SELF --only token --tunnel-token-stdin"
fi
if [ ${#DEFERRED[@]} -gt 0 ]; then
  echo "  deferred: ${DEFERRED[*]} — log in as root with your own SSH key (not the provider's web console), then run this again"
  echo "  $EMERGENCY"
  exit 3
fi
exit 0
