"""The daily backup (REQ-084 · ADR-002 ⑤) — when one is due, and taking it.

The app checks every few minutes (`atrium/app/backup_schedule.py`). A backup is due once the latest
scheduled time (`[backup] daily_at` in the company time zone) has passed and no archive was made
since, so a machine that slept or was down at that time catches up at the next check. The archive
goes into the slot of the day it is made; then the slots beyond `[backup] slots` are pruned. With
`[backup] recipients` the archive is sealed (ADR-020) and every plaintext archive older than it —
left by earlier, unencrypted backups — is removed. Temporary folders a killed backup left behind
are swept first.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from atrium.core.contracts.datafolder import DataFolder
from atrium.core.store.backup import WEEKDAY_SLOTS, create_archive, slot_created_at, slot_for
from atrium.core.store.connection import open_db
from atrium.core.store.housekeeping import (
    prune_backup_archives,
    prune_plaintext_archives,
    prune_stale_staging,
)
from atrium.core.store.migrate import ensure_not_newer

ONE_DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class BackupPlan:
    """`[backup]` of the config plus the company time zone it is read in."""

    daily_at: str  # HH:MM, validated by the config loader
    slots: int
    timezone: str
    recipients: tuple[str, ...] = ()  # age public keys; empty = plaintext archives
    # (name, version) of the installed extensions, for the manifest and sidecar (#147)
    extensions: tuple[tuple[str, str], ...] = ()


def latest_scheduled(now: datetime, plan: BackupPlan) -> datetime:
    """The most recent `daily_at` at or before `now`, in UTC."""
    zone = ZoneInfo(plan.timezone)
    local = now.astimezone(zone)
    hour, minute = (int(part) for part in plan.daily_at.split(":"))
    at = time(hour, minute)
    candidate = datetime.combine(local.date(), at, tzinfo=zone)
    if candidate > local:
        candidate = datetime.combine(local.date() - ONE_DAY, at, tzinfo=zone)
    return candidate.astimezone(UTC)


def last_backup_at(backups_dir: Path) -> datetime | None:
    """When the newest readable slot was made (Settings > System shows it — REQ-083)."""
    made = [slot_created_at(backups_dir, slot) for slot in WEEKDAY_SLOTS]
    known = [moment for moment in made if moment is not None]
    return max(known) if known else None


def backup_due(backups_dir: Path, plan: BackupPlan, now: datetime) -> bool:
    last = last_backup_at(backups_dir)
    return last is None or last < latest_scheduled(now, plan)


def take_backup(folder: DataFolder, plan: BackupPlan, now: datetime) -> Path:
    """Write today's slot archive on a connection of its own, then rotate the slots."""
    slot = slot_for(now, plan.timezone)
    prune_stale_staging(folder.backups_dir, now)
    conn = open_db(folder.db)
    try:
        ensure_not_newer(conn)
        path = create_archive(conn, folder, slot, now, plan.recipients, plan.extensions)
    finally:
        conn.close()
    if plan.recipients:
        prune_plaintext_archives(folder.backups_dir)
    prune_backup_archives(folder.backups_dir, plan.slots)
    return path


def backup_if_due(folder: DataFolder, plan: BackupPlan, now: datetime) -> Path | None:
    """Take the daily backup when it is due; None when today's is already there."""
    if not backup_due(folder.backups_dir, plan, now):
        return None
    return take_backup(folder, plan, now)
