#!/usr/bin/env bash
# Stop and remove the Atrium launchd agents (ADR-016 ① 0a). The data folder and logs stay.
#
#   uninstall.sh [--label LABEL] [--agents-dir DIR] [--lint-only] [--index-only] [--gcal-sync-only] [--dry-run]
#
# --lint-only turns off just the weekly report job (#55) and leaves the server and the copy running;
# --index-only does the same for the weekly area index job (#94), --gcal-sync-only for the Google
# Calendar sync bridge (ADR-024 — its state and the calendar stay).
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

LABEL="$DEFAULT_LABEL" AGENTS_DIR="$DEFAULT_AGENTS_DIR" LINT_ONLY=0 INDEX_ONLY=0 GCAL_ONLY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --label) LABEL="$2"; shift 2 ;;
    --agents-dir) AGENTS_DIR="$2"; shift 2 ;;
    --lint-only) LINT_ONLY=1; shift ;;
    --index-only) INDEX_ONLY=1; shift ;;
    --gcal-sync-only) GCAL_ONLY=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) sed -n '4p' "$0" >&2; exit 2 ;;
  esac
done

NAMES=("$LABEL" "$LABEL.backup-copy" "$LABEL.lint" "$LABEL.index" "$LABEL.gcal-sync")
if [ "$LINT_ONLY" -eq 1 ] || [ "$INDEX_ONLY" -eq 1 ] || [ "$GCAL_ONLY" -eq 1 ]; then
  NAMES=()
  if [ "$LINT_ONLY" -eq 1 ]; then NAMES+=("$LABEL.lint"); fi
  if [ "$INDEX_ONLY" -eq 1 ]; then NAMES+=("$LABEL.index"); fi
  if [ "$GCAL_ONLY" -eq 1 ]; then NAMES+=("$LABEL.gcal-sync"); fi
fi
DOMAIN="$(gui_domain)"
LINGERING=()
for name in "${NAMES[@]}"; do
  stop_agent "$DOMAIN/$name" || LINGERING+=("$name")
  if [ -f "$AGENTS_DIR/$name.plist" ]; then
    run rm "$AGENTS_DIR/$name.plist"
  fi
done
if [ "${#LINGERING[@]}" -gt 0 ]; then
  die "still running ${BOOTOUT_WAIT_SECONDS}s after bootout: ${LINGERING[*]} (check: launchctl print $DOMAIN/<name>)"
fi
say "removed ${NAMES[*]} (data folder and logs are untouched)"
