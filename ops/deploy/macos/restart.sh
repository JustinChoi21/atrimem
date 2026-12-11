#!/usr/bin/env bash
# Restart the running Atrium agent (after `git pull` of a new tag, or a config change), then wait
# for /healthz (ADR-016 ① 0a).
#
#   restart.sh [--label LABEL] [--host HOST] [--port PORT] [--agents-dir DIR] [--dry-run]
#
# Host and port come from the installed plist (<agents-dir>/<label>.plist — the `serve` arguments
# install.sh wrote); --host / --port override it. Without a plist: 127.0.0.1:8000.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

LABEL="$DEFAULT_LABEL" HOST="" PORT="" AGENTS_DIR="$DEFAULT_AGENTS_DIR"
FALLBACK_HOST="127.0.0.1" FALLBACK_PORT="8000"
HEALTH_TRIES=30
while [ $# -gt 0 ]; do
  case "$1" in
    --label) LABEL="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --agents-dir) AGENTS_DIR="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) sed -n '5p' "$0" >&2; exit 2 ;;
  esac
done

# The value after FLAG in the plist's ProgramArguments, or nothing.
installed_arg() {
  local plist="$1" flag="$2" count i
  count="$(plutil -extract ProgramArguments raw -o - "$plist" 2>/dev/null)" || return 0
  for ((i = 0; i + 1 < count; i++)); do
    if [ "$(plutil -extract "ProgramArguments.$i" raw -o - "$plist")" = "$flag" ]; then
      plutil -extract "ProgramArguments.$((i + 1))" raw -o - "$plist"
      return 0
    fi
  done
}

PLIST="$AGENTS_DIR/$LABEL.plist"
if [ -f "$PLIST" ] && command -v plutil >/dev/null; then
  [ -n "$PORT" ] || PORT="$(installed_arg "$PLIST" --port)"
  [ -n "$HOST" ] || HOST="$(installed_arg "$PLIST" --host)"
fi
PORT="${PORT:-$FALLBACK_PORT}" HOST="${HOST:-$FALLBACK_HOST}"
case "$HOST" in
  0.0.0.0 | ::) HOST="$FALLBACK_HOST" ;;  # listening everywhere: ask over loopback
esac
[[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "bad port: $PORT"

run launchctl kickstart -k "$(gui_domain)/$LABEL"
if [ "$DRY_RUN" -eq 1 ]; then
  say "dry-run: would wait for http://$HOST:$PORT/healthz"
  exit 0
fi
for _ in $(seq "$HEALTH_TRIES"); do
  if curl -fsS "http://$HOST:$PORT/healthz"; then
    echo
    exit 0
  fi
  sleep 1
done
die "no healthy answer from http://$HOST:$PORT/healthz after ${HEALTH_TRIES}s — see the logs"
