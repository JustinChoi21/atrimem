# Shared helpers for the macOS deploy scripts (sourced, not run). ADR-016 ① 0a.
# shellcheck shell=bash

DEFAULT_LABEL="com.atrium.server"
DEFAULT_AGENTS_DIR="$HOME/Library/LaunchAgents"
DEFAULT_LOG_DIR="$HOME/Library/Logs/atrium"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

DRY_RUN=0

# `launchctl bootout` returns before the agent has stopped; bootstrapping the same label while it
# is still going down fails with "5: Input/output error" (#59). launchd gives an agent 20 seconds
# (its default ExitTimeOut) before SIGKILL, so wait a little longer than that.
BOOTOUT_WAIT_SECONDS=30
BOOTOUT_POLL_SECONDS=1
BOOTSTRAP_TRIES=2
BOOTSTRAP_RETRY_PAUSE_SECONDS=2

die() {
  echo "error: $*" >&2
  exit 1
}

say() {
  echo "$*"
}

# Run a command, or print it under --dry-run.
run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf 'dry-run:'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

gui_domain() {
  echo "gui/$(id -u)"
}

# An absolute, normalized path (the target need not exist yet).
abs_path() {
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    *) printf '%s/%s\n' "$(pwd)" "$1" ;;
  esac
}

# Paths and labels go into XML: refuse the characters that would need escaping.
check_plain() {
  case "$2" in
    *'&'* | *'<'* | *'>'* | *'"'* | *'|'*) die "$1 must not contain & < > \" |: $2" ;;
  esac
}

# Fill the @@KEY@@ placeholders of a template: render TEMPLATE OUT KEY=VALUE...
render() {
  local template="$1" out="$2" expr=() pair
  shift 2
  for pair in "$@"; do
    expr+=(-e "s|@@${pair%%=*}@@|${pair#*=}|g")
  done
  sed "${expr[@]}" "$template" >"$out"
  if grep -q '@@[A-Z_]*@@' "$out"; then
    die "unfilled placeholder in $out"
  fi
}

# Is the agent DOMAIN/NAME loaded?
agent_loaded() {
  launchctl print "$1" >/dev/null 2>&1
}

# Wait until DOMAIN/NAME is gone from launchd; false if it is still there after the wait.
wait_until_gone() {
  local target="$1" waited=0
  while agent_loaded "$target"; do
    if [ "$waited" -ge "$BOOTOUT_WAIT_SECONDS" ]; then
      return 1
    fi
    sleep "$BOOTOUT_POLL_SECONDS"
    waited=$((waited + BOOTOUT_POLL_SECONDS))
  done
}

# Stop DOMAIN/NAME if it is loaded and wait until it is gone; false if it does not go.
stop_agent() {
  local target="$1"
  if [ "$DRY_RUN" -eq 1 ]; then
    run launchctl bootout "$target"
    return 0
  fi
  agent_loaded "$target" || return 0
  launchctl bootout "$target" || true  # it may finish going down on its own between the calls
  wait_until_gone "$target"
}

# (Re)load PLIST as DOMAIN/NAME: stop the running one first, then bootstrap. Tried
# BOOTSTRAP_TRIES times; false (after saying why) when the agent did not come up.
load_agent() {
  local domain="$1" plist="$2" name attempt
  name="$(basename "$plist" .plist)"
  if [ "$DRY_RUN" -eq 1 ]; then
    run launchctl bootstrap "$domain" "$plist"
    return 0
  fi
  for ((attempt = 1; attempt <= BOOTSTRAP_TRIES; attempt++)); do
    if [ "$attempt" -gt 1 ]; then
      echo "retrying $name (attempt $attempt of $BOOTSTRAP_TRIES)" >&2
      sleep "$BOOTSTRAP_RETRY_PAUSE_SECONDS"
    fi
    if ! stop_agent "$domain/$name"; then
      echo "$name is still running ${BOOTOUT_WAIT_SECONDS}s after bootout" >&2
      continue
    fi
    if launchctl bootstrap "$domain" "$plist"; then
      return 0
    fi
  done
  return 1
}

# Is DIR inside a folder a sync client uploads (#120)? Prints `icloud` for iCloud Drive (…/Library/Mobile
# Documents/…), `synced` for a File Provider client such as Google Drive, Dropbox or OneDrive
# (…/Library/CloudStorage/…), and nothing for any other folder.
synced_kind() {
  case "$1/" in
    */Library/Mobile\ Documents/?*) echo icloud ;;
    */Library/CloudStorage/?*) echo synced ;;
  esac
}

# The permission bits of PATH in octal, e.g. 700 (GNU stat, then BSD stat).
mode_of() {
  stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"
}

# The numeric owner and group of PATH, e.g. 10001:10001 (GNU stat, then BSD stat).
owner_of() {
  stat -c %u:%g "$1" 2>/dev/null || stat -f %u:%g "$1"
}

# Make DIR owner-only (0700). chmod runs only when the mode differs: under launchd, chmod on a folder
# inside iCloud Drive fails with "Operation not permitted" even when it would change nothing (#120).
owner_only() {
  if [ "$DRY_RUN" -eq 0 ] && [ "$(mode_of "$1")" = 700 ]; then
    return 0
  fi
  run chmod 700 "$1"
}
