#!/usr/bin/env bash
# Copy the backup archives to a second location (ADR-016 ①) and the sealed ones off site (#89).
#
#   copy-backups.sh --data DIR [--dest DIR] [--remote REMOTE:PATH [--rclone PATH]] [--dry-run]
#
# --dest: copies backups/atrium-<weekday>.tar.gz, or with [backup] recipients only the sealed
# atrium-<weekday>.tar.gz.age and its atrium-<weekday>.json sidecar (ADR-020). The archives hold
# secrets — the destination folder is made owner-only and each copy is checked byte for byte. The
# destination keeps the same seven slots, so it rotates the same way. A plain folder (another disk,
# a folder on this Mac) is a second copy, not an off-site one: it writes no off-site status.
#
# --dest into a synced folder (#120) — iCloud Drive (under Library/Mobile Documents/) or a File
# Provider client such as Google Drive, Dropbox or OneDrive (under Library/CloudStorage/), whose sync
# client uploads what lands there — is the off-site copy instead, and follows the --remote rules
# below: only a sealing install's atrium-*.tar.gz.age and atrium-*.json files, under the shared lock,
# each copy compared byte for byte, every attempt recorded in the off-site status. For iCloud Drive
# the script then asks macOS whether each file is uploaded (upload-state.js — the resource value
# NSURLUbiquitousItemIsUploadedKey, read through osascript); a file still waiting at a check
# UPLOAD_LATE_HOURS after it was first seen waiting is recorded as upload_stuck, which readers show
# as a warning. One off-site copy at a time: a synced --dest together with --remote is refused.
#
# --remote: an rclone remote (`rclone config` — outside the repo). Only a sealing install goes off
# site, and only its atrium-*.tar.gz.age and atrium-*.json files: they are named one by one to
# `rclone copy --files-from`, so nothing else in backups/ can travel. `rclone check --one-way` then
# compares them with the remote. The step holds a shared lock on backups/ (the one the server's
# backups take exclusively — atrium/core/store/backup.py backups_lock), so a slot is never sent half
# replaced; when a backup holds it for longer than LOCK_WAIT_SECONDS the run is skipped and the next
# one sends. The run succeeds (exit 0) only when the copy and the check both pass — then the remote
# holds every sealed archive and sidecar this machine has, the newest included. Every attempt is
# recorded in backups/offsite-status.json with a fixed error code and text (never a path — Settings ›
# System and the weekly lint report show it); a failure exits 1 and logs the details on stderr.
# Readers count the copy as fresh for OFFSITE_FRESH_HOURS after the last passing check. The status
# file's `kind` says which copy wrote it: rclone, icloud or synced.
#
# Run daily by the backup-copy agent (install.sh --backup-dest / --offsite), on a Linux Docker host
# by the atrium-backup-copy timer (ops/deploy/linux/install-backup-copy.sh — as root, so the status
# file is handed to the owner of backups/, the container user that reads it), or by hand. A failed
# local copy does not stop the off-site copy; the run then exits 1. `--under-lock` is internal: the
# script runs itself with it once the lock is held.
#
# backups/ belongs to the app (the container user on a Linux host), so under root nothing in it is
# trusted (2026-12-12 internal security audit C2): every read from it and every write into it runs
# as its owner (`setpriv`, util-linux), so a symlink planted there can only reach what the owner
# could reach anyway; archives that are symlinks or not regular files are skipped; backups/ itself
# must not be a symlink; and values read back from the previous status file are checked before
# they are written again.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_common.sh"
SELF="$SCRIPT_DIR/$(basename "${BASH_SOURCE[0]}")"

# A daily check plus two hours of slack (a 25-hour day at a daylight-saving change still fits).
# atrium/core/store/offsite.py OFFSITE_FRESH_FOR must match (a test compares them).
OFFSITE_FRESH_HOURS=26
OFFSITE_STATUS_NAME="offsite-status.json"
OFFSITE_STATUS_FORMAT=2
# rclone remote names, then a path without spaces, quotes or characters XML or JSON would escape.
REMOTE_PATTERN='^[A-Za-z0-9_.+@-]+:[A-Za-z0-9_./+@-]*$'
# rclone limits: an idle transfer is dropped after RCLONE_TIMEOUT, a connection attempt after
# RCLONE_CONTIMEOUT, and the whole copy or check is tried RCLONE_RETRIES times.
RCLONE_TIMEOUT="5m"
RCLONE_CONTIMEOUT="60s"
RCLONE_RETRIES=3
# How long to wait for a running backup to let go of backups/ before skipping this run.
LOCK_WAIT_SECONDS=60
LOCK_BUSY_EXIT=75 # EX_TEMPFAIL: the lock was not free in time
LOCK_OPEN_EXIT=74 # backups/ could not be opened to lock it
# A file iCloud Drive has not uploaded by the next daily check is late. 22 hours, not 24: the next
# day's run still counts when it starts a little earlier, or on the 23-hour day of a daylight-saving
# change.
UPLOAD_LATE_HOURS=22
ISO_PATTERN='^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$'
# The names a status file may list as waiting for upload: a slot's archive or sidecar.
SLOT_NAME_PATTERN='^atrium-[A-Za-z0-9._-]+$'
KIND_PATTERN='^(rclone|icloud|synced)$'

# Error codes → the fixed text the status file carries (atrium/core/store/offsite.py ERROR_TEXTS matches).
error_text() {
  case "$1" in
    not_sealed) echo "backups are not sealed; plaintext archives never leave this machine" ;;
    rclone_missing) echo "rclone was not found" ;;
    lock_unavailable) echo "backups could not be locked" ;;
    locked) echo "a backup was writing the slots; this run was skipped" ;;
    no_sealed_backup) echo "no sealed archive with a sidecar yet" ;;
    unexpected_file) echo "a file that is not a sealed archive or a sidecar was about to be sent" ;;
    copy_failed) echo "rclone copy failed" ;;
    check_failed) echo "the remote does not match the sealed backups (rclone check)" ;;
    dest_failed) echo "the copy into the synced folder failed" ;;
    dest_mismatch) echo "a copy in the synced folder differs from the original" ;;
    upload_stuck) echo "iCloud Drive has not uploaded a copy for a day" ;;
    *) echo "unknown error" ;;
  esac
}

usage() {
  sed -n '4p' "$0" >&2
  exit 2
}

DATA="" DEST="" REMOTE="" RCLONE="" UNDER_LOCK=0
while [ $# -gt 0 ]; do
  case "$1" in
    --data) DATA="$2"; shift 2 ;;
    --dest) DEST="$2"; shift 2 ;;
    --remote) REMOTE="$2"; shift 2 ;;
    --rclone) RCLONE="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --under-lock) UNDER_LOCK=1; shift ;;
    *) usage ;;
  esac
done
[ -n "$DATA" ] && [ -n "$DEST$REMOTE" ] || usage
RCLONE="${RCLONE:-rclone}"
SRC="$(abs_path "$DATA")/backups"
[ -d "$SRC" ] || die "no backups folder: $SRC"
[ ! -L "$SRC" ] || die "the backups folder is a symlink, refusing it: $SRC"
if [ -n "$REMOTE" ] && ! [[ "$REMOTE" =~ $REMOTE_PATTERN ]]; then
  die "bad --remote (<remote>:<path>, no spaces): $REMOTE"
fi
# The off-site copy this run makes: rclone (--remote), icloud or synced (a synced --dest), or none.
SYNCED=""
[ -z "$DEST" ] || SYNCED="$(synced_kind "$(abs_path "$DEST")")"
if [ -n "$SYNCED" ] && [ -n "$REMOTE" ]; then
  die "--dest is a synced folder, which already is the off-site copy: give it or --remote, not both"
fi
KIND="$SYNCED"
[ -z "$REMOTE" ] || KIND="rclone"

shopt -s nullglob
umask 077
# A sealing install ([backup] recipients set, or sealed archives already present) never copies a
# plaintext archive out: only atrium-*.tar.gz.age and their sidecars travel (ADR-020).
CONFIG="$(abs_path "$DATA")/config/atrium.toml"
SEALED=0
if [ -f "$CONFIG" ] && grep -Eq '^[^#]*"age1[02-9ac-hj-np-z]{58}"' "$CONFIG"; then SEALED=1; fi
sealed_present=("$SRC"/atrium-*.tar.gz.age)
[ ${#sealed_present[@]} -gt 0 ] && SEALED=1

stamp() {
  date -u '+%Y-%m-%dT%H:%M:%SZ'
}

# Run a command as the owner of backups/ — directly when this run is that owner or not root, through
# setpriv when root runs it for another owner (the Linux timer). Never as root inside backups/.
as_backups_owner() {
  local owner
  owner="$(owner_of "$SRC")"
  if [ "$(id -u)" -ne 0 ] || [ "${owner%%:*}" = 0 ]; then
    "$@"
    return
  fi
  setpriv --reuid="${owner%%:*}" --regid="${owner#*:}" --clear-groups -- "$@"
}

# A root run for another owner needs setpriv; check before anything is read or written.
if [ "$(id -u)" -eq 0 ] && [ "$(owner_of "$SRC" | cut -d: -f1)" != 0 ] && ! command -v setpriv >/dev/null 2>&1; then
  die "setpriv not found: a root run reads and writes backups/ only as its owner"
fi

# Is PATH a slot file this run may read — a regular file, not a symlink?
plain_file() {
  [ -f "$1" ] && [ ! -L "$1" ]
}

# Do SOURCE (in backups/, read as its owner) and COPY hold the same bytes?
same_bytes() {
  plain_file "$1" && [ -f "$2" ] && as_backups_owner cat -- "$1" 2>/dev/null | cmp -s - "$2"
}

# Copy SOURCE (in backups/, read as its owner) to TARGET, keeping its modification time.
copy_slot() {
  if [ "$DRY_RUN" -eq 1 ]; then
    run cp -p "$1" "$2"
    return
  fi
  as_backups_owner cat -- "$1" >"$2" && touch -r "$1" "$2"
}

# ---- the local copy -------------------------------------------------------------------------------

copy_local() {
  local archives plain dest_abs copied=0 archive target left
  dest_abs="$(abs_path "$DEST")"
  if [ "$SEALED" -eq 1 ]; then
    archives=("$SRC"/atrium-*.tar.gz.age "$SRC"/atrium-*.json)
    plain=("$SRC"/atrium-*.tar.gz)
    [ ${#plain[@]} -eq 0 ] || say "sealed install: not copying ${#plain[@]} plaintext archive(s)"
  else
    archives=("$SRC"/atrium-*.tar.gz)
  fi
  [ ${#archives[@]} -gt 0 ] || die "no archives in $SRC yet"
  run mkdir -p "$dest_abs"
  owner_only "$dest_abs"
  for archive in "${archives[@]}"; do
    plain_file "$archive" || { say "skipping $(basename "$archive"): not a regular file"; continue; }
    target="$dest_abs/$(basename "$archive")"
    if same_bytes "$archive" "$target"; then
      continue
    fi
    copy_slot "$archive" "$target.partial"
    run mv -f "$target.partial" "$target"
    if [ "$DRY_RUN" -eq 0 ]; then
      same_bytes "$archive" "$target" || die "copy differs from the original: $target"
    fi
    copied=$((copied + 1))
  done
  say "$(stamp) copied $copied of ${#archives[@]} archives to $dest_abs"
  if [ "$SEALED" -eq 1 ]; then
    left=("$dest_abs"/atrium-*.tar.gz)
    [ ${#left[@]} -eq 0 ] || say "warning: $dest_abs still holds ${#left[@]} plaintext archive(s) from before sealing — delete them by hand"
  fi
}

# ---- the off-site status file ---------------------------------------------------------------------

STATUS="$SRC/$OFFSITE_STATUS_NAME"

# Seconds since the epoch a file was last modified (GNU stat, then BSD stat).
mtime() {
  stat -c %Y "$1" 2>/dev/null || stat -f %m "$1"
}

# ISO 8601 UTC of an epoch second (BSD date, then GNU date).
iso_utc() {
  date -u -r "$1" '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || date -u -d "@$1" '+%Y-%m-%dT%H:%M:%SZ'
}

# Epoch seconds of an ISO 8601 UTC stamp written by `stamp` (BSD date, then GNU date).
epoch_of() {
  date -u -j -f '%Y-%m-%dT%H:%M:%SZ' "$1" +%s 2>/dev/null || date -u -d "$1" +%s
}

# A JSON string, or null for an empty one. Every value written is ours or a checked remote name.
json_str() {
  if [ -z "$1" ]; then
    printf 'null'
  else
    printf '"%s"' "$1"
  fi
}

# The previous status file as its owner reads it, or nothing (not there, or not a regular file).
previous_status() {
  plain_file "$STATUS" || return 0
  as_backups_owner cat -- "$STATUS" 2>/dev/null || true
}

# A value of the previous status file (one key per line — this script wrote it), or nothing. The
# file is the app's to write, so a value is passed on only in the shape this script writes.
previous() {
  local value pattern
  case "$1" in
    kind) pattern="$KIND_PATTERN" ;;
    remote) pattern="$REMOTE_PATTERN" ;;
    *) pattern="$ISO_PATTERN" ;;
  esac
  value="$(previous_status | sed -n "s/^  \"$1\": \"\\(.*\\)\",\\{0,1\\}\$/\\1/p" | head -n 1)"
  [[ "$value" =~ $pattern ]] || return 0
  printf '%s' "$value"
}

# Was the previous status file written by this same off-site copy? A file from before `kind` was
# recorded came from rclone.
same_target() {
  local kind
  kind="$(previous kind)"
  [ "${kind:-rclone}" = "$KIND" ] && [ "$(previous remote)" = "$REMOTE" ]
}

# The `waiting_upload` entries of the previous status file as "<name> <since>" lines (iCloud Drive).
previous_waiting() {
  local name since
  while read -r name since; do
    if ! [[ "$name" =~ $SLOT_NAME_PATTERN ]] || ! [[ "$since" =~ $ISO_PATTERN ]]; then continue; fi
    printf '%s %s\n' "$name" "$since"
  done <<<"$(previous_status | sed -n 's/^    "\(atrium-[^"]*\)": "\([^"]*\)",\{0,1\}$/\1 \2/p')"
}

# When the previous status file first saw NAME waiting for iCloud Drive to upload it, or nothing.
waited_since() {
  local name since
  while read -r name since; do
    if [ "$name" = "$1" ]; then printf '%s' "$since"; return 0; fi
  done <<<"$(previous_waiting)"
}

# For iCloud Drive: the files confirmed uploaded at this check (UPLOADED) and the ones still waiting,
# as "<name> <since>" lines (WAITING), and how many of those are late (LATE). Empty for the others.
UPLOADED="" WAITING="" LATE=0

# The `uploaded` and `waiting_upload` lines: numbers and file names only, null when not iCloud Drive.
write_uploads() {
  local name since sep=""
  if [ "$KIND" != icloud ]; then
    printf '  "uploaded": null,\n  "waiting_upload": null,\n'
    return 0
  fi
  printf '  "uploaded": %s,\n' "${UPLOADED:-null}"
  if [ -z "$WAITING" ]; then
    printf '  "waiting_upload": {},\n'
    return 0
  fi
  printf '  "waiting_upload": {\n'
  while read -r name since; do
    [ -n "$name" ] || continue
    printf '%s    "%s": "%s"' "$sep" "$name" "$since"
    sep=$',\n'
  done <<<"$WAITING"
  printf '\n  },\n'
}

# Replace the status file with standard input in one rename, as the owner of backups/: a new
# temporary file (mktemp — never an existing name or a symlink), then `mv`.
replace_status() {
  # shellcheck disable=SC2016 # $1 is expanded by the inner shell
  as_backups_owner /bin/sh -c 'umask 077 && part="$(mktemp "$1.XXXXXX")" && cat >"$part" && mv -f "$part" "$1"' sh "$STATUS"
}

# write_status CHECKED_AT CONFIRMED_BACKUP_AT MATCHES ERROR_CODE — replaces the file in one rename.
write_status() {
  local text=""
  [ "$DRY_RUN" -eq 0 ] || return 0
  [ -z "$4" ] || text="$(error_text "$4")"
  {
    printf '{\n'
    printf '  "format": %s,\n' "$OFFSITE_STATUS_FORMAT"
    printf '  "kind": %s,\n' "$(json_str "$KIND")"
    printf '  "remote": %s,\n' "$(json_str "$REMOTE")"
    printf '  "last_attempt_at": %s,\n' "$(json_str "$(stamp)")"
    printf '  "last_checked_at": %s,\n' "$(json_str "$1")"
    printf '  "confirmed_backup_at": %s,\n' "$(json_str "$2")"
    printf '  "remote_matches": %s,\n' "$3"
    printf '  "fresh_hours": %s,\n' "$OFFSITE_FRESH_HOURS"
    write_uploads
    printf '  "error_code": %s,\n' "$(json_str "$4")"
    printf '  "error": %s\n' "$(json_str "$text")"
    printf '}\n'
  } | replace_status
}

# Where the off-site copy goes, for the log only (the status file never names a path).
target_name() {
  if [ "$KIND" = rclone ]; then
    printf '%s' "$REMOTE"
  else
    printf 'the synced folder %s' "$(abs_path "$DEST")"
  fi
}

# offsite_failed CODE [DETAIL] — record the failed attempt (the last passing check of the same
# off-site copy, what it confirmed and the files still waiting to upload are kept) and log it.
# DETAIL, which may name paths, goes to stderr only.
offsite_failed() {
  local checked="" confirmed=""
  UPLOADED="" WAITING=""
  if same_target; then
    checked="$(previous last_checked_at)" confirmed="$(previous confirmed_backup_at)"
    WAITING="$(previous_waiting)"
  fi
  write_status "$checked" "$confirmed" false "$1"
  echo "error: $(stamp) off-site copy to $(target_name) failed: $1 — $(error_text "$1")${2:+ ($2)}" >&2
  echo "  last passing check: ${checked:-never} · Settings > System shows Error ${OFFSITE_FRESH_HOURS}h after it" >&2
  return 1
}

# ---- the off-site copy (under the lock) -----------------------------------------------------------

# The names that may leave this machine: sealed archives and their sidecars, nothing else. The
# second test is a guard of its own: a name that is not one of the two shapes stops the run.
offsite_names() {
  local path name
  for path in "$SRC"/atrium-*.tar.gz.age "$SRC"/atrium-*.json; do
    [ -f "$path" ] && [ ! -L "$path" ] || continue
    name="$(basename "$path")"
    case "$name" in
      atrium-*.tar.gz.age | atrium-*.json) printf '%s\n' "$name" ;;
      *) echo "refusing to send $name off site" >&2; return 1 ;;
    esac
  done
}

# The newest mtime (epoch seconds) of the sidecars named in LIST; nothing when there is none.
newest_sidecar() {
  local name newest="" made
  while IFS= read -r name; do
    case "$name" in *.json) ;; *) continue ;; esac
    made="$(mtime "$SRC/$name")"
    if [ -z "$newest" ] || [ "$made" -gt "$newest" ]; then newest="$made"; fi
  done <"$1"
  printf '%s' "$newest"
}

rclone_run() {
  run "$RCLONE" "$@" --timeout "$RCLONE_TIMEOUT" --contimeout "$RCLONE_CONTIMEOUT" \
    --retries "$RCLONE_RETRIES"
}

# Build the list, copy, check, record. Runs with the shared lock on backups/ held.
copy_offsite_locked() {
  local list newest rc=0
  list="$(mktemp "${TMPDIR:-/tmp}/atrium-offsite.XXXXXX")"
  if ! offsite_names >"$list"; then
    rc=1; offsite_failed unexpected_file || true
  else
    newest="$(newest_sidecar "$list")"
    if [ -z "$newest" ]; then
      rc=1; offsite_failed no_sealed_backup "in $SRC" || true
    elif ! rclone_run copy --files-from "$list" "$SRC" "$REMOTE"; then
      rc=1; offsite_failed copy_failed || true
    elif ! rclone_run check --one-way --files-from "$list" "$SRC" "$REMOTE"; then
      rc=1; offsite_failed check_failed || true
    elif [ "$DRY_RUN" -eq 0 ]; then
      say "$(stamp) off-site: $(wc -l <"$list" | tr -d ' ') files on $REMOTE, remote matches · newest backup $(iso_utc "$newest")"
      write_status "$(stamp)" "$(iso_utc "$newest")" true ""
    fi
  fi
  rm -f "$list"
  return "$rc"
}

# ---- the synced-folder copy (under the lock) ------------------------------------------------------

COPIED_NOW="" # the names this run wrote into the synced folder, one per line

# Copy the names in LIST into DIR (owner-only), skipping a slot whose copy is already identical;
# false at the first step that fails.
sync_into() {
  local list="$1" dir="$2" name target
  run mkdir -p "$dir" || return 1
  owner_only "$dir" || return 1
  while IFS= read -r name; do
    target="$dir/$name"
    if same_bytes "$SRC/$name" "$target"; then
      continue
    fi
    copy_slot "$SRC/$name" "$target.partial" || return 1
    run mv -f "$target.partial" "$target" || return 1
    COPIED_NOW+="$name"$'\n'
  done <"$list"
}

# Is every name in LIST in DIR, byte for byte?
sync_matches() {
  local list="$1" dir="$2" name
  while IFS= read -r name; do
    same_bytes "$SRC/$name" "$dir/$name" || { echo "differs from the original: $dir/$name" >&2; return 1; }
  done <"$list"
}

copied_now() {
  case $'\n'"$COPIED_NOW" in
    *$'\n'"$1"$'\n'*) return 0 ;;
  esac
  return 1
}

# Ask macOS which copies in DIR iCloud Drive has uploaded (upload-state.js prints uploaded, waiting
# or unknown per file). Sets UPLOADED, WAITING and LATE — how many files have been waiting since a
# check UPLOAD_LATE_HOURS or more ago. A file this run copied starts waiting now; one that was already
# there keeps the time the previous status first saw it waiting. A probe that fails, or a file macOS
# does not know as an iCloud Drive item, counts as waiting.
check_uploads() {
  local list="$1" dir="$2" names=() paths=() states=() name state since now now_epoch i
  while IFS= read -r name; do
    names+=("$name")
    paths+=("$dir/$name")
  done <"$list"
  while IFS= read -r state; do
    [ -z "$state" ] || states+=("$state")
  done <<<"$(osascript -l JavaScript "$SCRIPT_DIR/upload-state.js" "${paths[@]}" || true)"
  if [ "${#states[@]}" -ne "${#names[@]}" ]; then
    echo "warning: $(stamp) could not read the iCloud Drive upload state; counting every file as waiting" >&2
    states=()
  fi
  now="$(stamp)" now_epoch="$(date -u +%s)" UPLOADED=0 WAITING="" LATE=0
  for i in "${!names[@]}"; do
    name="${names[$i]}" state="${states[$i]:-unknown}"
    if [ "$state" = uploaded ]; then
      UPLOADED=$((UPLOADED + 1))
      continue
    fi
    since=""
    if ! copied_now "$name" && same_target; then since="$(waited_since "$name")"; fi
    [[ "$since" =~ $ISO_PATTERN ]] || since="$now"
    WAITING+="$name $since"$'\n'
    if [ $((now_epoch - $(epoch_of "$since"))) -ge $((UPLOAD_LATE_HOURS * 3600)) ]; then
      LATE=$((LATE + 1))
    fi
  done
}

# Build the list, copy, compare, ask iCloud Drive, record. Runs with the shared lock on backups/ held.
copy_synced_locked() {
  local list dir newest count code="" rc=0
  dir="$(abs_path "$DEST")"
  list="$(mktemp "${TMPDIR:-/tmp}/atrium-offsite.XXXXXX")"
  if ! offsite_names >"$list"; then
    rc=1; offsite_failed unexpected_file || true
  else
    newest="$(newest_sidecar "$list")"
    if [ -z "$newest" ]; then
      rc=1; offsite_failed no_sealed_backup "in $SRC" || true
    elif ! sync_into "$list" "$dir"; then
      rc=1; offsite_failed dest_failed "$dir" || true
    elif [ "$DRY_RUN" -eq 1 ]; then
      :
    elif ! sync_matches "$list" "$dir"; then
      rc=1; offsite_failed dest_mismatch || true
    else
      count="$(wc -l <"$list" | tr -d ' ')"
      [ "$KIND" != icloud ] || check_uploads "$list" "$dir"
      [ "$LATE" -eq 0 ] || { code=upload_stuck; rc=1; }
      write_status "$(stamp)" "$(iso_utc "$newest")" true "$code"
      say "$(stamp) off-site: $count files in $(target_name), byte-checked · newest backup $(iso_utc "$newest")${UPLOADED:+ · iCloud Drive has uploaded $UPLOADED}"
      [ -z "$code" ] || echo "warning: $(stamp) $LATE file(s) in $(target_name) not uploaded ${UPLOAD_LATE_HOURS}h after they were first seen waiting — upload_stuck" >&2
    fi
    plaintext_left "$dir"
  fi
  rm -f "$list"
  return "$rc"
}

# A sealing install never puts plaintext in the synced folder; old copies from before are named.
plaintext_left() {
  local left=("$1"/atrium-*.tar.gz)
  [ ${#left[@]} -eq 0 ] || echo "warning: $1 still holds ${#left[@]} plaintext archive(s) — delete them by hand" >&2
}

# Take the shared lock on backups/ (flock on the folder itself, like backups_lock) and run this
# script again with --under-lock; LOCK_BUSY_EXIT when a backup holds it past LOCK_WAIT_SECONDS.
with_backups_lock() {
  perl -MFcntl=:DEFAULT,:flock -e '
    my ($dir, $wait, $busy, $unopened, @cmd) = @ARGV;
    sysopen(my $fh, $dir, O_RDONLY) or exit $unopened;
    my $waited = 0;
    until (flock($fh, LOCK_SH | LOCK_NB)) {
      exit $busy if $waited >= $wait;
      sleep 1;
      $waited++;
    }
    my $status = system(@cmd);
    exit($status == -1 ? 1 : $status >> 8);
  ' "$SRC" "$LOCK_WAIT_SECONDS" "$LOCK_BUSY_EXIT" "$LOCK_OPEN_EXIT" "$@"
}

copy_offsite() {
  local args rc=0
  [ "$SEALED" -eq 1 ] || { offsite_failed not_sealed; return 1; }
  if [ "$KIND" = rclone ]; then
    command -v "$RCLONE" >/dev/null 2>&1 || { offsite_failed rclone_missing "$RCLONE"; return 1; }
    args=(--data "$DATA" --remote "$REMOTE" --rclone "$RCLONE" --under-lock)
  else
    args=(--data "$DATA" --dest "$DEST" --under-lock)
  fi
  command -v perl >/dev/null 2>&1 || { offsite_failed lock_unavailable "perl not found"; return 1; }
  [ "$DRY_RUN" -eq 0 ] || args+=(--dry-run)
  with_backups_lock /bin/bash "$SELF" "${args[@]}" || rc=$?
  case "$rc" in
    0) return 0 ;;
    "$LOCK_BUSY_EXIT") offsite_failed locked "held past ${LOCK_WAIT_SECONDS}s — the next run sends" ;;
    "$LOCK_OPEN_EXIT") offsite_failed lock_unavailable "$SRC" ;;
    *) return 1 ;; # recorded by the run under the lock
  esac
}

if [ "$UNDER_LOCK" -eq 1 ]; then
  if [ "$KIND" = rclone ]; then
    if copy_offsite_locked; then exit 0; else exit 1; fi
  fi
  if copy_synced_locked; then exit 0; else exit 1; fi
fi
FAILED=0
if [ -n "$DEST" ] && [ -z "$SYNCED" ]; then
  set +e
  (set -e; copy_local)  # its own shell: any failure ends the local copy, not the off-site one
  [ $? -eq 0 ] || FAILED=1
  set -e
fi
if [ -n "$KIND" ]; then
  copy_offsite || FAILED=1
fi
exit "$FAILED"
