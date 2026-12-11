#!/usr/bin/env bash
# Install the daily backup copy on a Linux Docker host as a systemd timer (RUNBOOK §7.8 · #179).
#
#   install-backup-copy.sh (--remote REMOTE:PATH | --dest DIR | both) [--copy-at HH:MM] [--timezone TZ] [--volume NAME | --data DIR] [--rclone PATH] [--dry-run] | --remove [--dry-run]
#
# The copy itself is ops/deploy/macos/copy-backups.sh — the same script, flags and rules as on a
# macOS host (RUNBOOK §5 · §6.13): --remote sends a sealing install's atrium-*.tar.gz.age and
# atrium-*.json with rclone and checks them, --dest copies into a folder, and every off-site attempt
# is recorded in backups/offsite-status.json. This installer copies that script and _common.sh to
# /usr/local/lib/atrium (root-owned — the timer runs them as root), finds the data volume's folder
# on the host (`docker volume inspect`, default volume atrium-data), and renders
# atrium-backup-copy.service and .timer into /etc/systemd/system: daily at --copy-at (default 05:00)
# in the company time zone — the install's [company] timezone, or --timezone when there is no config
# to read (the host clock is UTC on most cloud hosts, so a bare 05:00 could run before the day's
# backup and send the previous day's slot). --copy-at must be later in the day than [backup]
# daily_at (default 03:30) in that zone; an earlier time, or a --timezone that differs from the
# company's, is refused. Persistent=true runs a missed copy at the next boot. Logs: journalctl -u
# atrium-backup-copy. Running it again replaces the units with the new flags. --remove disables the
# timer and deletes the units; the copies, the remote and offsite-status.json are left as they are.
#
# A systemd timer, not cron: it catches up a run missed while the host was down (Persistent), keeps
# each run's output in the journal with its exit code, and needs nothing that is not on Ubuntu.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COPY_SOURCES=("$HERE/../macos/copy-backups.sh" "$HERE/../macos/_common.sh")
LIB_DIR="${ATRIUM_BACKUP_COPY_LIB:-/usr/local/lib/atrium}"
UNIT_DIR="${ATRIUM_BACKUP_COPY_UNITS:-/etc/systemd/system}"
NAME="atrium-backup-copy"
REMOTE_PATTERN='^[A-Za-z0-9_.+@-]+:[A-Za-z0-9_./+@-]*$'
PLAIN_PATH='^/[A-Za-z0-9_./+@-]*$'

usage() {
  sed -n 's/^#   \(install-backup-copy.sh .*\)/usage: \1/p' "${BASH_SOURCE[0]}" >&2
  exit 2
}

die() {
  echo "error: $*" >&2
  exit 1
}

DEFAULT_DAILY_AT="03:30" # atrium/core/config/loader.py — [backup] daily_at
REMOTE="" DEST="" COPY_AT="05:00" TIMEZONE="" VOLUME="atrium-data" DATA="" RCLONE="" REMOVE=0 DRY_RUN=0
while [ $# -gt 0 ]; do
  case "$1" in
    --remote | --dest | --copy-at | --timezone | --volume | --data | --rclone)
      [ $# -ge 2 ] || usage
      case "$1" in
        --remote) REMOTE="$2" ;;
        --dest) DEST="$2" ;;
        --copy-at) COPY_AT="$2" ;;
        --timezone) TIMEZONE="$2" ;;
        --volume) VOLUME="$2" ;;
        --data) DATA="$2" ;;
        --rclone) RCLONE="$2" ;;
      esac
      shift 2
      ;;
    --remove) REMOVE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) usage ;;
  esac
done

run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf 'dry-run:'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

[ "$DRY_RUN" -eq 1 ] || [ "$(id -u)" -eq 0 ] || die "run as root (sudo): the timer runs as root"

if [ "$REMOVE" -eq 1 ]; then
  run systemctl disable --now "$NAME.timer" || true
  run rm -f "$UNIT_DIR/$NAME.timer" "$UNIT_DIR/$NAME.service"
  run systemctl daemon-reload
  echo "removed the $NAME timer — copies, the remote and backups/offsite-status.json are left as they are"
  exit 0
fi

[ -n "$REMOTE$DEST" ] || usage
[ -z "$REMOTE" ] || [[ "$REMOTE" =~ $REMOTE_PATTERN ]] || die "bad --remote (<remote>:<path>, no spaces): $REMOTE"
[ -z "$DEST" ] || [[ "$DEST" =~ $PLAIN_PATH ]] || die "bad --dest (an absolute path without spaces or quotes): $DEST"
[[ "$COPY_AT" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || die "bad --copy-at (HH:MM, 24-hour): $COPY_AT"
[ -z "$TIMEZONE" ] || [[ "$TIMEZONE" =~ ^[A-Za-z0-9_+/-]+$ ]] || die "bad --timezone (IANA, e.g. America/Chicago): $TIMEZONE"
[[ "$VOLUME" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || die "bad --volume: $VOLUME"
for source in "${COPY_SOURCES[@]}"; do
  [ -f "$source" ] || die "missing $source — copy ops/deploy/linux and ops/deploy/macos from the repository together"
done

# The data volume's folder on the host.
if [ -z "$DATA" ]; then
  command -v docker >/dev/null 2>&1 || die "docker is not installed — give --data DIR instead"
  DATA="$(docker volume inspect -f '{{.Mountpoint}}' "$VOLUME" 2>/dev/null)" \
    || die "no Docker volume $VOLUME — install Atrium first (atrium-ctl install), or give --volume / --data"
fi
[[ "$DATA" =~ $PLAIN_PATH ]] || die "the data folder has a path this unit cannot carry: $DATA"
[ "$DRY_RUN" -eq 1 ] || [ -d "$DATA/backups" ] \
  || die "no backups/ in $DATA yet — make the first backup: atrium-ctl backup-now"

# A `key = "value"` of one [section] of the install's config, or nothing.
config_value() {
  [ -r "$CONFIG" ] || return 0
  awk -v want="[$1]" -v key="$2" '
    /^[[:space:]]*\[/ { section = $1; next }
    section == want && $1 == key && $2 == "=" { v = $3; gsub(/"/, "", v); print v; exit }
  ' "$CONFIG"
}
minutes() { echo $((10#${1%%:*} * 60 + 10#${1##*:})); }

# The copy runs in the company's time zone, after the day's backup.
CONFIG="$DATA/config/atrium.toml"
COMPANY_TZ="$(config_value company timezone)"
DAILY_AT="$(config_value backup daily_at)"
DAILY_AT="${DAILY_AT:-$DEFAULT_DAILY_AT}"
if [ -n "$COMPANY_TZ" ] && [ -n "$TIMEZONE" ] && [ "$TIMEZONE" != "$COMPANY_TZ" ]; then
  die "--timezone $TIMEZONE is not the company time zone $COMPANY_TZ ([company] timezone) — the backup runs in that one; leave --timezone out"
fi
TIMEZONE="${TIMEZONE:-$COMPANY_TZ}"
[ -n "$TIMEZONE" ] || die "no company time zone to read ($CONFIG) — give --timezone (the install's [company] timezone)"
[[ "$TIMEZONE" =~ ^[A-Za-z0-9_+/-]+$ ]] || die "cannot read [company] timezone in $CONFIG: $TIMEZONE"
[[ "$DAILY_AT" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || die "cannot read [backup] daily_at in $CONFIG: $DAILY_AT"
[ "$(minutes "$COPY_AT")" -gt "$(minutes "$DAILY_AT")" ] \
  || die "--copy-at $COPY_AT is not after the daily backup at $DAILY_AT ($TIMEZONE) — it would send the previous day's slot; pick a later time"

ARGS=""
[ -z "$DEST" ] || ARGS+=" --dest $DEST"
if [ -n "$REMOTE" ]; then
  RCLONE="${RCLONE:-$(command -v rclone || true)}"
  [ -n "$RCLONE" ] || die "--remote needs rclone (apt-get install rclone, then rclone config as root)"
  [[ "$RCLONE" =~ $PLAIN_PATH ]] || die "bad --rclone (an absolute path): $RCLONE"
  ARGS+=" --remote $REMOTE --rclone $RCLONE"
fi
CALENDAR="*-*-* $COPY_AT:00 $TIMEZONE"
if [ "$DRY_RUN" -eq 0 ] && command -v systemd-analyze >/dev/null 2>&1; then
  systemd-analyze calendar "$CALENDAR" >/dev/null 2>&1 || die "systemd does not accept the time: $CALENDAR"
fi

# render TEMPLATE OUT — fill the @@KEY@@ placeholders (every value was checked above).
render() {
  local text
  text="$(cat "$1")"
  text="${text//@@LIB@@/$LIB_DIR}"
  text="${text//@@DATA@@/$DATA}"
  text="${text//@@ARGS@@/$ARGS}"
  text="${text//@@CALENDAR@@/$CALENDAR}"
  if [[ "$text" == *@@* ]]; then die "unfilled placeholder in $1"; fi
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "--- $2"
    printf '%s\n' "$text"
  else
    printf '%s\n' "$text" >"$2.tmp"
    chmod 644 "$2.tmp"
    mv -f "$2.tmp" "$2"
  fi
}

run install -d -m 755 "$LIB_DIR"
run install -m 755 "${COPY_SOURCES[0]}" "$LIB_DIR/copy-backups.sh"
run install -m 644 "${COPY_SOURCES[1]}" "$LIB_DIR/_common.sh"
render "$HERE/$NAME.service.template" "$UNIT_DIR/$NAME.service"
render "$HERE/$NAME.timer.template" "$UNIT_DIR/$NAME.timer"
run systemctl daemon-reload
run systemctl enable --now "$NAME.timer"
[ "$DRY_RUN" -eq 1 ] && exit 0
echo "backup copy: daily at $COPY_AT $TIMEZONE (after the backup at $DAILY_AT) from $DATA/backups${DEST:+ to $DEST}${REMOTE:+ to $REMOTE} · logs: journalctl -u $NAME"
systemctl list-timers --no-pager "$NAME.timer" | sed -n '1,2p'
echo "run it once now: sudo systemctl start $NAME.service && journalctl -u $NAME -n 20 --no-pager"
