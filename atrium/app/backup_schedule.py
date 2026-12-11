"""The app's daily backup schedule (REQ-084 · ARCHITECTURE §10).

`atrium serve` runs one background thread that checks every few minutes whether the daily backup is
due (`atrium/core/store/daily_backup.py`) and takes it on a database connection of its own, so
requests keep running while the snapshot is written. A failed backup is reported on stderr (the
launchd log) and tried again at the next check; it never stops the app.
"""

import sqlite3
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType

from atrium.core.contracts.datafolder import DataFolder
from atrium.core.store.backup import BackupError
from atrium.core.store.connection import StoreError
from atrium.core.store.daily_backup import BackupPlan, backup_if_due
from atrium.core.store.migrate import MigrationError
from atrium.core.store.seal import SealError

CHECK_INTERVAL_SECONDS = 300.0
STOP_WAIT_SECONDS = 30.0
_BACKUP_ERRORS = (BackupError, SealError, StoreError, MigrationError, sqlite3.Error, OSError)

Clock = Callable[[], datetime]
Report = Callable[[str], None]


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _stdout(line: str) -> None:
    print(line, flush=True)


class DailyBackups:
    """Start with `with DailyBackups(...):` around the server; the thread stops on exit."""

    def __init__(
        self,
        folder: DataFolder,
        plan: BackupPlan,
        clock: Clock = lambda: datetime.now(UTC),
        interval: float = CHECK_INTERVAL_SECONDS,
        report: Report = _stdout,
        report_error: Report = _stderr,
    ) -> None:
        self.folder = folder
        self.plan = plan
        self.clock = clock
        self.interval = interval
        self.report = report
        self.report_error = report_error
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check(self) -> Path | None:
        """One check: the archive written, or None when none was due or it failed."""
        try:
            written = backup_if_due(self.folder, self.plan, self.clock())
        except _BACKUP_ERRORS as exc:
            self.report_error(f"daily backup failed (will retry): {exc}")
            return None
        if written is not None:
            self.report(f"daily backup written: {written}")
        return written

    def _run(self) -> None:
        while True:
            self.check()
            if self._stop.wait(self.interval):
                return

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="atrium-daily-backup", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(STOP_WAIT_SECONDS)
            self._thread = None

    def __enter__(self) -> "DailyBackups":
        self.start()
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _value: BaseException | None,
        _tb: TracebackType | None,
    ) -> None:
        self.stop()
