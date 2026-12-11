"""Settings > System (SCR-064 — admin only): so far the backup line (#89).

Two rows: the last backup and the last off-site check, each with its ok/warn/err state from
`atrium/core/store/offsite.py`. Beside the check: the rclone remote, "iCloud Drive folder" or
"Synced folder" for a synced-folder copy (issue 120 — the folder's path is never shown), or the
error. The rest of SCR-064 (version · uptime · sizes · [Back up now]) comes with I-14. Reading only:
the screen never writes the status file or touches the remote.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from atrium.core.store.offsite import (
    OFFSITE_FRESH_FOR,
    BackupHealth,
    Health,
    OffsiteKind,
    backup_health,
)

HEALTH_TONES = {Health.OK: "ok", Health.WARN: "warn", Health.ERR: "err", Health.OFF: "neutral"}


def shown(moment: datetime | None) -> str | None:
    """`2026-11-23 05:10 UTC` — the viewer model has no time zone yet (I-14)."""
    if moment is None:
        return None
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


@dataclass(frozen=True, slots=True)
class BackupRow:
    label_key: str
    when: str | None  # None → the row's `never_key`
    never_key: str
    health: Health
    detail: str | None = None  # the remote, or the last attempt's error
    detail_key: str | None = None  # shown when there is no detail: what kind of copy it is

    @property
    def tone(self) -> str:
        return HEALTH_TONES[self.health]

    @property
    def health_key(self) -> str:
        return f"system.health.{self.health}"


def backup_rows(health: BackupHealth) -> tuple[BackupRow, BackupRow]:
    backup = BackupRow(
        "system.last_backup", shown(health.last_backup_at), "system.never_backed_up", health.backup
    )
    status = health.offsite
    if status is None:
        offsite = BackupRow(
            "system.last_offsite", None, "system.offsite_off", health.offsite_health
        )
        return backup, offsite
    detail = status.error if health.offsite_health is not Health.OK else status.remote
    kind_key = None if status.kind is OffsiteKind.RCLONE else f"system.offsite_kind.{status.kind}"
    offsite = BackupRow(
        "system.last_offsite",
        shown(status.last_checked_at),
        "system.never_checked",
        health.offsite_health,
        detail or status.remote,
        kind_key,
    )
    return backup, offsite


class SystemStatus:
    """What Settings > System reads: the data folder's `backups/` at the console's clock."""

    def __init__(self, backups_dir: Path, clock: Callable[[], datetime]) -> None:
        self.backups_dir = backups_dir
        self.clock = clock

    @property
    def fresh_hours(self) -> int:
        return OFFSITE_FRESH_FOR // timedelta(hours=1)

    def rows(self) -> tuple[BackupRow, BackupRow]:
        return backup_rows(backup_health(self.backups_dir, self.clock()))
