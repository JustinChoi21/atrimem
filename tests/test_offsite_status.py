"""Reading `backups/offsite-status.json` (#89): the backup line of Settings > System and of the
weekly lint report — synthetic status files only. Freshness is judged when the line is read, so a
copy job that stops writing turns `err` by itself."""

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

import atrium.cli.main as cli
from atrium.app.web.system_pages import SystemStatus, backup_rows
from atrium.app.wiring import build_console
from atrium.cli.lint import backup_line
from atrium.core.i18n import Catalog
from atrium.core.store.offsite import (
    OFFSITE_FRESH_FOR,
    OFFSITE_STATUS_NAME,
    UNKNOWN,
    UNREADABLE,
    BackupHealth,
    Health,
    OffsiteKind,
    OffsiteStatus,
    backup_health,
    backup_health_of,
    offsite_health_of,
    read_offsite_status,
)

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
REMOTE = "example:atrium/backups-sealed"
BASE_URL = "https://atrium.example.com"


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_status(backups: Path, **changes: object) -> None:
    body: dict[str, object] = {
        "format": 2,
        "remote": REMOTE,
        "last_attempt_at": _iso(NOW - timedelta(hours=1)),
        "last_checked_at": _iso(NOW - timedelta(hours=1)),
        "confirmed_backup_at": _iso(NOW - timedelta(hours=2)),
        "remote_matches": True,
        "fresh_hours": 26,
        "error_code": None,
        "error": None,
    }
    backups.mkdir(parents=True, exist_ok=True)
    (backups / OFFSITE_STATUS_NAME).write_text(json.dumps(body | changes), encoding="utf-8")


def _status(**changes: object) -> OffsiteStatus:
    base = OffsiteStatus(
        remote=REMOTE,
        last_attempt_at=NOW - timedelta(hours=1),
        last_checked_at=NOW - timedelta(hours=1),
        confirmed_backup_at=NOW - timedelta(hours=2),
        remote_matches=True,
        error_code=None,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


# -- reading the file -----------------------------------------------------------------------------


def test_no_status_file_means_no_off_site_copy_here(tmp_path: Path) -> None:
    assert read_offsite_status(tmp_path) is None
    assert offsite_health_of(None, NOW) is Health.OFF


def test_a_written_status_is_read_back(tmp_path: Path) -> None:
    _write_status(tmp_path)
    status = read_offsite_status(tmp_path)
    assert status == _status()


@pytest.mark.parametrize("text", ["{not json", '{"format": 9}', "[1, 2]", ""])
def test_an_unreadable_status_file_is_a_failure_not_an_absence(tmp_path: Path, text: str) -> None:
    (tmp_path / OFFSITE_STATUS_NAME).write_text(text, encoding="utf-8")
    status = read_offsite_status(tmp_path)
    assert status is not None and status.error_code == UNREADABLE
    assert offsite_health_of(status, NOW) is Health.ERR


# -- judging freshness ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "health"),
    [
        ({}, Health.OK),
        ({"error_code": "copy_failed", "remote_matches": False}, Health.WARN),
        ({"error_code": "locked", "remote_matches": False}, Health.WARN),
        ({"last_checked_at": NOW - OFFSITE_FRESH_FOR - timedelta(minutes=1)}, Health.ERR),
        ({"confirmed_backup_at": None, "last_checked_at": None}, Health.ERR),
        ({"error_code": "copy_failed", "last_checked_at": NOW - timedelta(hours=30)}, Health.ERR),
        # what the remote holds may be old — the local backup line reports that, not this one
        ({"confirmed_backup_at": NOW - timedelta(hours=40)}, Health.OK),
    ],
)
def test_the_off_site_copy_is_ok_only_while_what_the_remote_holds_is_fresh(
    changes: dict[str, object], health: Health
) -> None:
    assert offsite_health_of(_status(**changes), NOW) is health


def test_a_status_that_stops_being_written_goes_stale_by_itself() -> None:
    later = NOW + OFFSITE_FRESH_FOR
    assert offsite_health_of(_status(), later) is Health.ERR


CHICAGO = ZoneInfo("America/Chicago")


def _local(day: int, hour: int, month: int = 11) -> datetime:
    return datetime(2026, month, day, hour, 0, tzinfo=CHICAGO)


@pytest.mark.parametrize("hour", range(24))
def test_a_daily_check_after_a_daily_backup_is_ok_at_every_hour(hour: int) -> None:
    """`daily_at = "01:00"`, copy at 05:00: yesterday's 05:00 check holds until today's — the
    hours between today's 01:00 backup and today's 05:00 check are no error."""
    backup, check = _local(22, 1), _local(22, 5)
    status = _status(last_checked_at=check, confirmed_backup_at=backup)
    now = _local(23, 0) + timedelta(hours=hour, minutes=4)  # up to 05:04, the next check
    if now >= _local(23, 5):
        status = _status(last_checked_at=_local(23, 5), confirmed_backup_at=_local(23, 1))
    assert offsite_health_of(status, now) is Health.OK


def test_the_25_hour_day_of_a_daylight_saving_change_is_ok() -> None:
    before = _local(31, 5, month=10).astimezone(UTC)  # 2026-10-31 05:00 CDT
    after = _local(1, 5).astimezone(UTC)  # 2026-11-01 05:00 CST — 25 hours later
    assert after - before == timedelta(hours=25)
    just_before_next = after - timedelta(minutes=1)
    assert offsite_health_of(_status(last_checked_at=before), just_before_next) is Health.OK


def test_the_local_backup_is_held_to_the_same_day() -> None:
    assert backup_health_of(None, NOW) is Health.ERR
    assert backup_health_of(NOW - timedelta(hours=3), NOW) is Health.OK
    assert backup_health_of(NOW - timedelta(hours=27), NOW) is Health.ERR


# -- the lint report line -------------------------------------------------------------------------


def test_the_lint_line_names_both_times_and_their_states() -> None:
    health = BackupHealth(NOW - timedelta(hours=2), Health.OK, _status(), Health.OK)
    assert backup_line(health) == (
        "백업: 마지막 백업 2026-11-23T10:00:00Z (ok) · "
        "마지막 오프사이트 확인 2026-11-23T11:00:00Z (ok)"
    )


def test_the_lint_line_carries_the_code_and_fixed_text_of_a_failing_copy() -> None:
    status = _status(error_code="copy_failed", remote_matches=False)
    line = backup_line(BackupHealth(None, Health.ERR, status, Health.WARN))
    assert line.startswith("백업: 마지막 백업 없음 (err) · ")
    assert line.endswith("(warn: copy_failed — rclone copy failed)")


def test_a_status_file_with_a_path_in_it_never_shows_the_path(tmp_path: Path) -> None:
    """Whatever the file says, only the code's fixed text is shown (lint pages are shared)."""
    leaky = "/Users/example/atrium-data/backups"
    _write_status(
        tmp_path,
        error_code="no_sealed_backup",
        error=f"no sealed archive in {leaky}",
        remote=f"drive:{leaky} x",
    )
    status = read_offsite_status(tmp_path)
    assert status is not None and status.remote is None
    line = backup_line(BackupHealth(None, Health.ERR, status, Health.WARN))
    rows = backup_rows(BackupHealth(None, Health.ERR, status, Health.WARN))
    assert leaky not in line and all(leaky not in (row.detail or "") for row in rows)
    _write_status(tmp_path, error_code=f"made_up {leaky}")
    unknown = read_offsite_status(tmp_path)
    assert unknown is not None and unknown.error_code == UNKNOWN


def test_the_lint_line_says_when_no_off_site_copy_is_set_up() -> None:
    line = backup_line(BackupHealth(None, Health.ERR, None, Health.OFF))
    assert line.endswith("오프사이트 복사 설정 안 됨")


@pytest.mark.integration
def test_atrium_lint_prints_the_backup_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == 0
    _write_status(data / "backups", error_code="copy_failed", remote_matches=False)
    capsys.readouterr()
    assert cli.main(["--data", str(data), "lint"]) == cli.EXIT_OK
    lines = capsys.readouterr().out.splitlines()
    backup = [line for line in lines if line.startswith("백업: ")]
    assert len(backup) == 1
    assert "마지막 백업 없음 (err)" in backup[0] and "마지막 오프사이트 확인 " in backup[0]


# -- Settings > System ----------------------------------------------------------------------------


def test_the_system_rows_show_the_remote_when_ok_and_the_error_otherwise() -> None:
    ok = backup_rows(BackupHealth(NOW, Health.OK, _status(), Health.OK))
    assert ok[0].when == "2026-11-23 12:00 UTC" and ok[0].tone == "ok"
    assert ok[1].when == "2026-11-23 11:00 UTC" and ok[1].detail == REMOTE
    failing = _status(error_code="copy_failed", remote_matches=False)
    bad = backup_rows(BackupHealth(None, Health.ERR, failing, Health.WARN))
    assert bad[0].when is None and bad[0].tone == "err"
    assert bad[1].detail == "copy_failed — rclone copy failed"
    assert bad[1].health_key == "system.health.warn"


@pytest.fixture
def system_client(catalog: Catalog, tmp_path: Path) -> Iterator[TestClient]:
    _write_status(tmp_path / "backups")
    system = SystemStatus(tmp_path / "backups", lambda: NOW)
    auth = cookie_auth({v.id: v for v in (DANA, SAM)})
    console = build_console(synthetic_settings(), catalog, auth, system=system)
    with TestClient(console.app(), base_url=BASE_URL) as client:
        yield client


@pytest.mark.integration
def test_an_admin_sees_the_backup_line_on_settings_system(system_client: TestClient) -> None:
    system_client.cookies.set(SESSION_COOKIE, DANA.id)
    page = system_client.get("/settings/system")
    assert page.status_code == 200
    assert "Last backup" in page.text and "No backup yet" in page.text
    assert "Last off-site check" in page.text and "2026-11-23 11:00 UTC" in page.text
    assert REMOTE in page.text and "badge-ok" in page.text and "badge-err" in page.text
    assert 'href="/settings/system"' in system_client.get("/").text


@pytest.mark.integration
def test_a_member_is_refused_settings_system_and_has_no_sidebar_item(
    system_client: TestClient,
) -> None:
    system_client.cookies.set(SESSION_COOKIE, SAM.id)
    assert system_client.get("/settings/system").status_code == 403
    assert 'href="/settings/system"' not in system_client.get("/").text


@pytest.mark.integration
def test_a_stranger_is_sent_to_sign_in_from_settings_system(system_client: TestClient) -> None:
    response = system_client.get("/settings/system", follow_redirects=False)
    assert response.status_code == 401
    assert "/login?next=%2Fsettings%2Fsystem" in response.text
    assert REMOTE not in response.text and "Last off-site check" not in response.text


@pytest.mark.integration
def test_without_a_data_folder_there_is_no_system_screen(catalog: Catalog) -> None:
    auth = cookie_auth({DANA.id: DANA})
    console = build_console(synthetic_settings(), catalog, auth)
    with TestClient(console.app(), base_url=BASE_URL) as client:
        client.cookies.set(SESSION_COOKIE, DANA.id)
        assert client.get("/settings/system").status_code == 404
        assert 'href="/settings/system"' not in client.get("/").text


def test_backup_health_reads_the_folder(tmp_path: Path) -> None:
    _write_status(tmp_path)
    health = backup_health(tmp_path, NOW)
    assert health.backup is Health.ERR and health.offsite_health is Health.OK


# -- a synced folder as the off-site copy (#120) --------------------------------------------------


def _icloud_status(backups: Path, **changes: object) -> None:
    waiting = {"atrium-mon.json": _iso(NOW - timedelta(hours=1))}
    _write_status(
        backups, kind="icloud", remote=None, uploaded=1, waiting_upload=waiting, **changes
    )


def test_a_status_without_a_kind_was_written_by_rclone(tmp_path: Path) -> None:
    _write_status(tmp_path)
    status = read_offsite_status(tmp_path)
    assert status is not None and status.kind is OffsiteKind.RCLONE


def test_a_synced_folder_status_reads_with_the_same_freshness_rule(tmp_path: Path) -> None:
    _icloud_status(tmp_path)
    status = read_offsite_status(tmp_path)
    assert status is not None and status.kind is OffsiteKind.ICLOUD and status.remote is None
    assert offsite_health_of(status, NOW) is Health.OK
    assert offsite_health_of(status, NOW + OFFSITE_FRESH_FOR) is Health.ERR


def test_an_upload_stuck_for_a_day_is_a_warning(tmp_path: Path) -> None:
    _icloud_status(tmp_path, error_code="upload_stuck")
    status = read_offsite_status(tmp_path)
    assert status is not None and offsite_health_of(status, NOW) is Health.WARN
    line = backup_line(BackupHealth(NOW, Health.OK, status, Health.WARN))
    assert line.endswith("(warn: upload_stuck — iCloud Drive has not uploaded a copy for a day)")


def test_an_unknown_kind_is_an_unreadable_status(tmp_path: Path) -> None:
    _write_status(tmp_path, kind="/Users/example/elsewhere")
    status = read_offsite_status(tmp_path)
    assert status is not None and status.error_code == UNREADABLE


@pytest.mark.parametrize("kind", ["icloud", "synced"])
def test_the_system_row_names_the_kind_of_synced_folder_never_its_path(kind: str) -> None:
    status = _status(kind=OffsiteKind(kind), remote=None)
    _, row = backup_rows(BackupHealth(NOW, Health.OK, status, Health.OK))
    assert row.detail is None and row.detail_key == f"system.offsite_kind.{kind}"
    assert row.when == "2026-11-23 11:00 UTC"
    failing = _status(kind=OffsiteKind(kind), remote=None, error_code="dest_failed")
    _, bad = backup_rows(BackupHealth(NOW, Health.OK, failing, Health.WARN))
    assert bad.detail == "dest_failed — the copy into the synced folder failed"


def test_an_rclone_row_has_no_kind_label() -> None:
    _, row = backup_rows(BackupHealth(NOW, Health.OK, _status(), Health.OK))
    assert row.detail == REMOTE and row.detail_key is None


@pytest.mark.integration
def test_settings_system_shows_an_icloud_copy(catalog: Catalog, tmp_path: Path) -> None:
    _icloud_status(tmp_path / "backups")
    system = SystemStatus(tmp_path / "backups", lambda: NOW)
    auth = cookie_auth({DANA.id: DANA})
    console = build_console(synthetic_settings(), catalog, auth, system=system)
    with TestClient(console.app(), base_url=BASE_URL) as client:
        client.cookies.set(SESSION_COOKIE, DANA.id)
        page = client.get("/settings/system")
    assert page.status_code == 200
    assert "iCloud Drive folder" in page.text and "2026-11-23 11:00 UTC" in page.text
    assert "badge-ok" in page.text


@pytest.mark.integration
def test_atrium_lint_reads_an_icloud_copy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == 0
    _icloud_status(data / "backups", last_checked_at=_iso(datetime.now(UTC)))
    capsys.readouterr()
    assert cli.main(["--data", str(data), "lint"]) == cli.EXIT_OK
    (backup,) = [line for line in capsys.readouterr().out.splitlines() if line.startswith("백업: ")]
    assert backup.endswith("(ok)") and "마지막 오프사이트 확인 " in backup
