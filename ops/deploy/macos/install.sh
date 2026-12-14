#!/usr/bin/env bash
# Install Atrium as a launchd agent on macOS (ADR-016 ① 0a — source run, kept alive by launchd).
#
#   install.sh --data DIR --repo DIR [--host 127.0.0.1] [--port 8000] [--label LABEL]
#              [--log-dir DIR] [--backup-dest DIR] [--offsite REMOTE:PATH] [--copy-at HH:MM]
#              [--agents-dir DIR] [--dry-run] [--lint-page W-n --lint-by P-n] [--index-by P-n]
#              [--gcal-sync]
#
# The data folder must already exist (`atrium init`) and must not be the development folder inside
# the repo. With --dry-run the plists are rendered and linted into a scratch folder (or --agents-dir)
# and the launchctl commands are printed, not run. With --lint-page the weekly report job is installed
# too: every Monday 05:00 `atrium lint --write <page> --by <admin>` (#55). With --index-by the weekly
# area index job is installed: every Monday 04:50 `atrium index --write --by <admin>` (#94 — the
# areas come from `[index] areas` in the config). With --gcal-sync the Google Calendar sync bridge
# runs as its own agent (`gcal-sync run` — ADR-024; set it up first with `gcal-sync auth`, RUNBOOK
# §6.27). With --backup-dest and/or
# --offsite (an rclone remote set up with `rclone config` — #89) the daily backup-copy job is
# installed; --offsite needs rclone on PATH and sealed backups. A --backup-dest inside iCloud Drive or
# another synced folder (Library/CloudStorage) is the off-site copy itself (#120): it cannot be combined
# with --offsite, and the folder is made here, owner-only — under launchd, chmod on a folder inside
# iCloud Drive fails with "Operation not permitted". An agent that is already
# loaded is booted out and waited for before it is bootstrapped again, and retried once; any agent
# that does not come up is named (the server first) and the script exits 1 (#59). See RUNBOOK §6.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"

usage() {
  sed -n '4,6p' "$0" >&2
  exit 2
}

DATA="" REPO="" HOST="127.0.0.1" PORT="8000" LABEL="$DEFAULT_LABEL" LOG_DIR="$DEFAULT_LOG_DIR"
BACKUP_DEST="" SYNCED="" OFFSITE="" COPY_AT="05:00" AGENTS_DIR="" LINT_PAGE="" LINT_BY="" INDEX_BY=""
GCAL_SYNC=0
while [ $# -gt 0 ]; do
  case "$1" in
    --data) DATA="$2"; shift 2 ;;
    --repo) REPO="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --label) LABEL="$2"; shift 2 ;;
    --log-dir) LOG_DIR="$2"; shift 2 ;;
    --backup-dest) BACKUP_DEST="$2"; shift 2 ;;
    --offsite) OFFSITE="$2"; shift 2 ;;
    --copy-at) COPY_AT="$2"; shift 2 ;;
    --agents-dir) AGENTS_DIR="$2"; shift 2 ;;
    --lint-page) LINT_PAGE="$2"; shift 2 ;;
    --lint-by) LINT_BY="$2"; shift 2 ;;
    --index-by) INDEX_BY="$2"; shift 2 ;;
    --gcal-sync) GCAL_SYNC=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h | --help) usage ;;
    *) echo "unknown option: $1" >&2; usage ;;
  esac
done

[ -n "$DATA" ] && [ -n "$REPO" ] || usage
DATA="$(abs_path "$DATA")" REPO="$(abs_path "$REPO")" LOG_DIR="$(abs_path "$LOG_DIR")"
[[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "bad --port: $PORT"
[[ "$COPY_AT" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || die "bad --copy-at (HH:MM): $COPY_AT"
[[ "$LABEL" =~ ^[A-Za-z0-9.-]+$ ]] || die "bad --label: $LABEL"
if [ -n "$LINT_PAGE$LINT_BY" ]; then
  [[ "$LINT_PAGE" =~ ^W-[1-9][0-9]*$ ]] || die "bad --lint-page (W-n): $LINT_PAGE"
  [[ "$LINT_BY" =~ ^P-[1-9][0-9]*$ ]] || die "--lint-page needs --lint-by P-n (the admin the report is written as): $LINT_BY"
fi
if [ -n "$INDEX_BY" ]; then
  [[ "$INDEX_BY" =~ ^P-[1-9][0-9]*$ ]] || die "bad --index-by (P-n — the admin the index pages are written as): $INDEX_BY"
fi
for pair in "data:$DATA" "repo:$REPO" "log-dir:$LOG_DIR" "backup-dest:$BACKUP_DEST" "offsite:$OFFSITE"; do
  check_plain "--${pair%%:*}" "${pair#*:}"
done

[ -f "$REPO/atrium/cli/main.py" ] || die "--repo is not an Atrium checkout: $REPO"
case "$DATA/" in
  "$REPO"/*) die "the operating data folder must live outside the checkout (ADR-016 ①): $DATA" ;;
esac
[ -f "$DATA/atrium.sqlite" ] || die "no database in $DATA — run 'uv run python -m atrium.cli --data $DATA init' first"
if [ "$GCAL_SYNC" -eq 1 ]; then
  [ -f "$DATA/config/gcal-sync.toml" ] || die "--gcal-sync needs $DATA/config/gcal-sync.toml — set the bridge up first (RUNBOOK §6.27)"
fi
if [ -n "$BACKUP_DEST" ]; then
  BACKUP_DEST="$(abs_path "$BACKUP_DEST")"
  case "$BACKUP_DEST/" in
    "$DATA"/*) die "--backup-dest must be outside the data folder: $BACKUP_DEST" ;;
  esac
  SYNCED="$(synced_kind "$BACKUP_DEST")"
fi
if [ -n "$SYNCED" ]; then
  [ -z "$OFFSITE" ] || die "--backup-dest is a synced folder, which already is the off-site copy: give it or --offsite, not both"
  [ -d "$(dirname "$BACKUP_DEST")" ] || die "the synced folder's parent does not exist (is the sync client signed in?): $(dirname "$BACKUP_DEST")"
fi
RCLONE=""
if [ -n "$OFFSITE" ]; then
  [[ "$OFFSITE" =~ ^[A-Za-z0-9_.+@-]+:[A-Za-z0-9_./+@-]*$ ]] || die "bad --offsite (<remote>:<path>, no spaces): $OFFSITE"
  RCLONE="$(command -v rclone || true)"
  [ -n "$RCLONE" ] || die "--offsite needs rclone on PATH (brew install rclone, then rclone config)"
fi
UV="$(command -v uv || true)"
[ -n "$UV" ] || die "uv not found on PATH"
# The agents' PATH: uv's folder, then age's when it is elsewhere — with [backup] recipients the
# server seals its backups with age and refuses to start without it (ADR-020).
# The lint report page is overwritten weekly; it must not be an index page `atrium index` writes (#94).
if [ -n "$LINT_PAGE" ]; then
  INDEX_PAGES="$(cd "$REPO" && "$UV" run --frozen python -c \
    'import sys; from pathlib import Path; import atrium.cli.index_pages as i; print(*i.configured_pages(Path(sys.argv[1])))' \
    "$DATA/config/atrium.toml")" || die "cannot read [index] areas from $DATA/config/atrium.toml"
  for page in $INDEX_PAGES; do
    if [ "$page" = "$LINT_PAGE" ]; then
      die "--lint-page $LINT_PAGE is an [index] areas index page — atrium index writes it; choose another report page"
    fi
  done
fi
AGENT_PATH="$(dirname "$UV")"
AGE="$(command -v age || true)"
if [ -n "$AGE" ] && [ "$(dirname "$AGE")" != "$AGENT_PATH" ]; then
  AGENT_PATH="$AGENT_PATH:$(dirname "$AGE")"
fi
AGENT_PATH="$AGENT_PATH:/usr/bin:/bin:/usr/sbin:/sbin"

if [ -z "$AGENTS_DIR" ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    AGENTS_DIR="$(mktemp -d "${TMPDIR:-/tmp}/atrium-agents.XXXXXX")"
  else
    AGENTS_DIR="$DEFAULT_AGENTS_DIR"
  fi
fi
mkdir -p "$AGENTS_DIR"
run mkdir -p "$LOG_DIR"
if [ -n "$SYNCED" ]; then
  run mkdir -p -m 700 "$BACKUP_DEST"
  owner_only "$BACKUP_DEST"
fi

SERVER_PLIST="$AGENTS_DIR/$LABEL.plist"
render "$SCRIPT_DIR/atrium.plist.template" "$SERVER_PLIST" \
  "LABEL=$LABEL" "UV=$UV" "REPO=$REPO" "DATA=$DATA" "HOST=$HOST" "PORT=$PORT" \
  "LOG_DIR=$LOG_DIR" "PATH=$AGENT_PATH"
plutil -lint "$SERVER_PLIST"
PLISTS=("$SERVER_PLIST")

if [ -n "$BACKUP_DEST$OFFSITE" ]; then
  COPY_PLIST="$AGENTS_DIR/$LABEL.backup-copy.plist"
  render "$SCRIPT_DIR/backup-copy.plist.template" "$COPY_PLIST" \
    "LABEL=$LABEL" "REPO=$REPO" "DATA=$DATA" "BACKUP_DEST=$BACKUP_DEST" "LOG_DIR=$LOG_DIR" \
    "OFFSITE=$OFFSITE" "RCLONE=$RCLONE" \
    "COPY_HOUR=$((10#${COPY_AT%%:*}))" "COPY_MINUTE=$((10#${COPY_AT##*:}))"
  plutil -lint "$COPY_PLIST"
  PLISTS+=("$COPY_PLIST")
fi

if [ -n "$LINT_PAGE" ]; then
  LINT_PLIST="$AGENTS_DIR/$LABEL.lint.plist"
  render "$SCRIPT_DIR/lint.plist.template" "$LINT_PLIST" \
    "LABEL=$LABEL" "UV=$UV" "REPO=$REPO" "DATA=$DATA" "LOG_DIR=$LOG_DIR" \
    "PATH=$AGENT_PATH" "LINT_PAGE=$LINT_PAGE" "LINT_BY=$LINT_BY"
  plutil -lint "$LINT_PLIST"
  PLISTS+=("$LINT_PLIST")
fi

if [ -n "$INDEX_BY" ]; then
  INDEX_PLIST="$AGENTS_DIR/$LABEL.index.plist"
  render "$SCRIPT_DIR/index.plist.template" "$INDEX_PLIST" \
    "LABEL=$LABEL" "UV=$UV" "REPO=$REPO" "DATA=$DATA" "LOG_DIR=$LOG_DIR" \
    "PATH=$AGENT_PATH" "INDEX_BY=$INDEX_BY"
  plutil -lint "$INDEX_PLIST"
  PLISTS+=("$INDEX_PLIST")
fi

if [ "$GCAL_SYNC" -eq 1 ]; then
  GCAL_PLIST="$AGENTS_DIR/$LABEL.gcal-sync.plist"
  render "$SCRIPT_DIR/gcal-sync.plist.template" "$GCAL_PLIST" \
    "LABEL=$LABEL" "UV=$UV" "REPO=$REPO" "DATA=$DATA" "LOG_DIR=$LOG_DIR" "PATH=$AGENT_PATH"
  plutil -lint "$GCAL_PLIST"
  PLISTS+=("$GCAL_PLIST")
fi

# Every agent is tried even when one fails; the server (PLISTS[0]) is reported first.
DOMAIN="$(gui_domain)"
FAILED=()
for plist in "${PLISTS[@]}"; do
  load_agent "$DOMAIN" "$plist" || FAILED+=("$(basename "$plist" .plist)")
done
if [ "${#FAILED[@]}" -gt 0 ]; then
  for name in "${FAILED[@]}"; do
    if [ "$name" = "$LABEL" ]; then
      echo "error: the server agent $name is NOT running — Atrium is down" >&2
    else
      echo "error: agent $name is NOT running" >&2
    fi
  done
  echo "recover: launchctl bootstrap $DOMAIN $AGENTS_DIR/<name>.plist · check: launchctl print $DOMAIN/<name>" >&2
  exit 1
fi

say "installed: ${PLISTS[*]}"
say "logs: $LOG_DIR/atrium.out.log · $LOG_DIR/atrium.err.log"
say "check: curl -fsS http://$HOST:$PORT/healthz"
if [ -n "$SYNCED" ]; then
  say "off-site: daily at $COPY_AT into the synced folder $BACKUP_DEST · status $DATA/backups/offsite-status.json · log $LOG_DIR/backup-copy.log"
fi
if [ -n "$OFFSITE" ]; then
  say "off-site: daily at $COPY_AT to $OFFSITE · status $DATA/backups/offsite-status.json · log $LOG_DIR/backup-copy.log"
fi
if [ -n "$LINT_PAGE" ]; then
  say "weekly report: $LINT_PAGE every Monday 05:00 as $LINT_BY · log $LOG_DIR/lint.log"
fi
if [ "$GCAL_SYNC" -eq 1 ]; then
  say "google calendar sync: every 60 s · log $LOG_DIR/gcal-sync.err.log · status: uv run --extra gcal python -m integrations.gcal_sync --data $DATA status"
fi
if [ -n "$INDEX_BY" ]; then
  say "weekly area index: every Monday 04:50 as $INDEX_BY · log $LOG_DIR/index.log"
fi
