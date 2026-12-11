"""How fresh the backups are, here and off site (#89) — for Settings > System and `atrium lint`.

`ops/deploy/macos/copy-backups.sh` copies the sealed archives and their sidecars off site — with
rclone (`--remote`, kind `rclone`) or into a folder a sync client uploads (`--dest` inside iCloud
Drive, kind `icloud`, or another synced folder, kind `synced` — #120) — and records every attempt in
`backups/offsite-status.json`. Success is judged by freshness, not by an exit code: the off-site
copy is `ok` only when the last attempt copied and checked cleanly — the remote or the synced folder
then held every sealed archive and sidecar of this machine byte for byte, the newest included — and
that check (`last_checked_at`) is at most `OFFSITE_FRESH_FOR` old when this is read. The clock runs
from the check, not from when the backup was made, so a daily check after a daily backup never
flags a gap between the two. A copy job that stops running, or "succeeds" without copying, turns
`err` within a day. For iCloud Drive the script also asks macOS whether each copy is uploaded; one
still waiting a day later is recorded as `upload_stuck`, a warning like any other failed last
attempt. Reading never writes.

Errors are fixed codes; the text shown for one comes from `ERROR_TEXTS` here, never from the file,
so no path or other detail reaches the System screen or the lint page (members and MCP read it).
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

from atrium.core.store.daily_backup import last_backup_at

OFFSITE_STATUS_NAME = "offsite-status.json"
OFFSITE_STATUS_FORMAT = 2
# A daily check plus two hours of slack (a 25-hour day at a daylight-saving change still fits).
# copy-backups.sh OFFSITE_FRESH_HOURS must match (a test compares them).
OFFSITE_FRESH_FOR = timedelta(hours=26)
BACKUP_FRESH_FOR = OFFSITE_FRESH_FOR  # the local backup is held to the same day
UNREADABLE = "unreadable"
UNKNOWN = "unknown"
# copy-backups.sh `error_text` must match (a test compares them).
ERROR_TEXTS: dict[str, str] = {
    "not_sealed": "backups are not sealed; plaintext archives never leave this machine",
    "rclone_missing": "rclone was not found",
    "lock_unavailable": "backups could not be locked",
    "locked": "a backup was writing the slots; this run was skipped",
    "no_sealed_backup": "no sealed archive with a sidecar yet",
    "unexpected_file": "a file that is not a sealed archive or a sidecar was about to be sent",
    "copy_failed": "rclone copy failed",
    "check_failed": "the remote does not match the sealed backups (rclone check)",
    "dest_failed": "the copy into the synced folder failed",
    "dest_mismatch": "a copy in the synced folder differs from the original",
    "upload_stuck": "iCloud Drive has not uploaded a copy for a day",
    UNREADABLE: "the status file cannot be read",
    UNKNOWN: "unknown error",
}
_REMOTE = re.compile(r"[A-Za-z0-9_.+@-]+:[A-Za-z0-9_./+@-]*")  # copy-backups.sh REMOTE_PATTERN


class OffsiteKind(StrEnum):
    """Which copy wrote the status (copy-backups.sh `KIND`); a file without `kind` is rclone's."""

    RCLONE = "rclone"
    ICLOUD = "icloud"  # a --dest inside iCloud Drive
    SYNCED = "synced"  # a --dest inside another sync client's folder (Library/CloudStorage)


class Health(StrEnum):
    OK = "ok"
    WARN = "warn"  # the last attempt failed, but the last passing check is still fresh
    ERR = "err"
    OFF = "off"  # no off-site copy is set up on this installation


@dataclass(frozen=True, slots=True)
class OffsiteStatus:
    """`backups/offsite-status.json` as copy-backups.sh last wrote it."""

    remote: str | None
    last_attempt_at: datetime | None
    last_checked_at: datetime | None  # the last time `rclone check` found the remote matching
    confirmed_backup_at: datetime | None  # the newest sealed backup the remote held at that check
    remote_matches: bool  # the remote or the synced folder held every file at the last attempt
    error_code: str | None  # a key of ERROR_TEXTS
    kind: OffsiteKind = OffsiteKind.RCLONE

    @property
    def error(self) -> str | None:
        """`<code> — <fixed text>`; None when the last attempt passed."""
        if self.error_code is None:
            return None
        return f"{self.error_code} — {ERROR_TEXTS[self.error_code]}"


@dataclass(frozen=True, slots=True)
class BackupHealth:
    """The one line Settings > System and the weekly lint report show."""

    last_backup_at: datetime | None
    backup: Health
    offsite: OffsiteStatus | None
    offsite_health: Health


def _moment(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _remote(value: object) -> str | None:
    return value if isinstance(value, str) and _REMOTE.fullmatch(value) else None


def _kind(value: object) -> OffsiteKind | None:
    if value is None:
        return OffsiteKind.RCLONE
    return next((kind for kind in OffsiteKind if kind == value), None)


def _code(value: object) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) and value in ERROR_TEXTS else UNKNOWN


def read_offsite_status(backups_dir: Path) -> OffsiteStatus | None:
    """The recorded status; None when no off-site copy has run here. A file that cannot be read
    is reported as a failed attempt, never as a missing one."""
    path = backups_dir / OFFSITE_STATUS_NAME
    if not path.is_file():
        return None
    try:
        body = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        body = None
    unreadable = OffsiteStatus(None, None, None, None, False, UNREADABLE)
    if not isinstance(body, dict) or body.get("format") != OFFSITE_STATUS_FORMAT:
        return unreadable
    kind = _kind(body.get("kind"))
    if kind is None:
        return unreadable
    return OffsiteStatus(
        remote=_remote(body.get("remote")),
        last_attempt_at=_moment(body.get("last_attempt_at")),
        last_checked_at=_moment(body.get("last_checked_at")),
        confirmed_backup_at=_moment(body.get("confirmed_backup_at")),
        remote_matches=body.get("remote_matches") is True,
        error_code=_code(body.get("error_code")),
        kind=kind,
    )


def backup_health_of(made: datetime | None, now: datetime) -> Health:
    if made is None or now - made > BACKUP_FRESH_FOR:
        return Health.ERR
    return Health.OK


def offsite_health_of(status: OffsiteStatus | None, now: datetime) -> Health:
    if status is None:
        return Health.OFF
    checked = status.last_checked_at
    if checked is None or now - checked > OFFSITE_FRESH_FOR:
        return Health.ERR
    if status.error_code is not None or not status.remote_matches:
        return Health.WARN
    return Health.OK


def backup_health(backups_dir: Path, now: datetime) -> BackupHealth:
    made = last_backup_at(backups_dir)
    status = read_offsite_status(backups_dir)
    return BackupHealth(made, backup_health_of(made, now), status, offsite_health_of(status, now))
