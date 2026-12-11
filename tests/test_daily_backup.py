"""The daily backup: when it is due, the slot it lands in, slot rotation and the app's schedule
(REQ-084). Synthetic workspace only."""

import os
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from atrium.app.backup_schedule import DailyBackups
from atrium.core.contracts import DataFolder
from atrium.core.store.backup import WEEKDAY_SLOTS, archive_path, create_archive, slot_for
from atrium.core.store.connection import open_db
from atrium.core.store.daily_backup import (
    BackupPlan,
    backup_due,
    backup_if_due,
    last_backup_at,
    latest_scheduled,
)
from atrium.core.store.housekeeping import prune_backup_archives
from atrium.core.store.migrate import migrate

pytestmark = pytest.mark.integration

SEOUL = "Asia/Seoul"  # UTC+9, no daylight saving
PLAN = BackupPlan(daily_at="03:30", slots=7, timezone=SEOUL)
# 2026-01-07 (Wednesday) 03:30 in Seoul is 2026-01-06 18:30 UTC.
SCHEDULED_WED = datetime(2026, 1, 6, 18, 30, tzinfo=UTC)


def _workspace(root: Path) -> DataFolder:
    folder = DataFolder(root)
    folder.config_dir.mkdir(parents=True)
    folder.config_file.write_text('[company]\nname = "Example Co"\n', encoding="utf-8")
    conn = open_db(folder.db)
    migrate(conn, folder.backups_dir)
    conn.close()
    return folder


def _archive(folder: DataFolder, slot: str, made: datetime) -> Path:
    conn = open_db(folder.db)
    try:
        return create_archive(conn, folder, slot, made)
    finally:
        conn.close()


def test_latest_scheduled_is_today_after_the_time_and_yesterday_before_it() -> None:
    assert latest_scheduled(SCHEDULED_WED + timedelta(minutes=1), PLAN) == SCHEDULED_WED
    assert latest_scheduled(SCHEDULED_WED, PLAN) == SCHEDULED_WED
    before = SCHEDULED_WED - timedelta(minutes=1)
    assert latest_scheduled(before, PLAN) == SCHEDULED_WED - timedelta(days=1)


def test_slot_is_the_weekday_in_the_company_time_zone() -> None:
    late_tuesday_utc = datetime(2026, 1, 6, 20, 0, tzinfo=UTC)
    assert slot_for(late_tuesday_utc, "UTC") == "tue"
    assert slot_for(late_tuesday_utc, SEOUL) == "wed"


def test_backup_is_due_when_none_exists_and_not_again_until_the_next_time(
    tmp_path: Path,
) -> None:
    folder = _workspace(tmp_path / "data")
    now = SCHEDULED_WED + timedelta(hours=2)
    assert backup_due(folder.backups_dir, PLAN, now)
    written = backup_if_due(folder, PLAN, now)
    assert written == archive_path(folder, "wed")
    assert last_backup_at(folder.backups_dir) == now
    assert backup_if_due(folder, PLAN, now + timedelta(hours=12)) is None
    assert backup_due(folder.backups_dir, PLAN, SCHEDULED_WED + timedelta(days=1))


def test_a_missed_time_is_caught_up_at_the_next_check(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    _archive(folder, "mon", SCHEDULED_WED - timedelta(days=2))
    asleep_until = SCHEDULED_WED + timedelta(days=1, hours=5)  # slept through Wed and Thu 03:30
    written = backup_if_due(folder, PLAN, asleep_until)
    assert written == archive_path(folder, "thu")


def test_seven_slots_rotate_by_overwriting_the_same_weekday(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    for day in range(9):
        assert backup_if_due(folder, PLAN, SCHEDULED_WED + timedelta(days=day, minutes=5))
    names = sorted(p.name for p in folder.backups_dir.glob("atrium-*.tar.gz"))
    assert names == sorted(f"atrium-{slot}.tar.gz" for slot in WEEKDAY_SLOTS)


def test_fewer_slots_keep_only_the_newest_days(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    plan = BackupPlan(daily_at="03:30", slots=3, timezone=SEOUL)
    for day in range(5):
        assert backup_if_due(folder, plan, SCHEDULED_WED + timedelta(days=day, minutes=5))
    names = {p.name for p in folder.backups_dir.glob("atrium-*.tar.gz")}
    assert names == {"atrium-fri.tar.gz", "atrium-sat.tar.gz", "atrium-sun.tar.gz"}


def test_pruning_leaves_other_backup_files_alone(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    _archive(folder, "mon", SCHEDULED_WED - timedelta(days=2))
    _archive(folder, "tue", SCHEDULED_WED - timedelta(days=1))
    keep = folder.backups_dir / "pre-migration-1.sqlite"
    keep.write_bytes(b"synthetic")
    removed = prune_backup_archives(folder.backups_dir, keep=1)
    assert removed == [archive_path(folder, "mon")]
    assert keep.is_file()
    assert archive_path(folder, "tue").is_file()


def test_unreadable_archive_falls_back_to_its_file_time(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    _archive(folder, "tue", SCHEDULED_WED - timedelta(days=1))
    broken = archive_path(folder, "mon")
    broken.write_bytes(b"not a tarball")
    os.utime(broken, (0, 0))
    assert last_backup_at(folder.backups_dir) == SCHEDULED_WED - timedelta(days=1)
    assert prune_backup_archives(folder.backups_dir, keep=1) == [broken]


def test_schedule_writes_the_backup_and_reports_it(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    lines: list[str] = []
    schedule = DailyBackups(folder, PLAN, clock=lambda: SCHEDULED_WED, report=lines.append)
    assert schedule.check() == archive_path(folder, "wed")
    assert schedule.check() is None
    assert lines == [f"daily backup written: {archive_path(folder, 'wed')}"]


def test_failed_backup_is_reported_and_does_not_raise(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    conn = sqlite3.connect(folder.db)
    conn.execute("PRAGMA user_version = 9999")  # a database newer than the code
    conn.close()
    errors: list[str] = []
    schedule = DailyBackups(folder, PLAN, clock=lambda: SCHEDULED_WED, report_error=errors.append)
    assert schedule.check() is None
    assert len(errors) == 1
    assert errors[0].startswith("daily backup failed (will retry):")


def test_schedule_thread_checks_at_start_and_stops_on_exit(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    written = threading.Event()

    def report(_line: str) -> None:
        written.set()

    with DailyBackups(folder, PLAN, clock=lambda: SCHEDULED_WED, interval=60, report=report) as s:
        assert written.wait(10)
        assert s._thread is not None and s._thread.is_alive()
    assert s._thread is None
    assert archive_path(folder, "wed").is_file()
