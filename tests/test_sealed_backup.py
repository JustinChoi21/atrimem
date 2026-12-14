"""Sealed backups with age (ADR-020 · REQ-084) on a synthetic workspace, against a stand-in `age`
(`tests/age_samples.py`) so they run everywhere. `test_sealed_backup_real_age.py` repeats the round
trip with the real `age` when it is installed."""

import io
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from age_samples import (
    environment_holds,
    fake_identity,
    fake_recipient,
    files_containing,
    hide_age,
    install_fake_age,
    logged_calls,
)

import atrium.cli.main as cli
from atrium.app.wiring import assemble, backup_plan
from atrium.cli.restore_check import differences
from atrium.core.config.loader import load_config
from atrium.core.contracts import DataFolder
from atrium.core.contracts.records import Command, Via
from atrium.core.registry import load_registry
from atrium.core.service import Service
from atrium.core.store.backup import (
    SIDECAR_FORMAT,
    archive_path_in,
    create_archive,
    file_digest,
    sealed_path_in,
    sidecar_path_in,
)
from atrium.core.store.connection import open_db
from atrium.core.store.daily_backup import BackupPlan, backup_due, last_backup_at, take_backup
from atrium.core.store.housekeeping import prune_backup_archives
from atrium.core.store.seal import (
    AGE_HEADER,
    SealError,
    check_identity,
    probe,
    recipient_fingerprint,
)

pytestmark = pytest.mark.integration

IDENTITY = fake_identity("synthetic-owner")
RECIPIENT = fake_recipient(IDENTITY)
OTHER_IDENTITY = fake_identity("synthetic-stranger")
TASK_TITLES = ("Draft the welcome note", "견적서 검토")
NOW = datetime(2026, 1, 7, 2, 0, tzinfo=UTC)  # a Wednesday in UTC, after 00:30 UTC
PLAN = BackupPlan("00:30", 7, "UTC", (RECIPIENT,))


def _run(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), *args])


def _sealed_workspace(data: Path, recipients: tuple[str, ...] = (RECIPIENT,)) -> DataFolder:
    """A synthetic workspace whose config seals backups to `recipients`."""
    assert _run(data, "init") == 0
    folder = DataFolder(data.resolve())
    text = folder.config_file.read_text(encoding="utf-8")
    listed = ", ".join(f'"{r}"' for r in recipients)
    assert "recipients = []" in text
    folder.config_file.write_text(
        text.replace("recipients = []", f"recipients = [{listed}]"), encoding="utf-8"
    )
    config = load_config(folder.config_file)
    conn = open_db(folder.db)
    try:
        service = Service(conn, load_registry(), config.enabled_types)
        for number, title in enumerate(TASK_TITLES, start=1):
            service.apply(
                Command(f"seed-{number}", "task.create", "P-1", Via.CLI, args={"title": title})
            )
    finally:
        conn.close()
    return folder


def _backup(folder: DataFolder, now: datetime = NOW, plan: BackupPlan = PLAN) -> Path:
    return take_backup(folder, plan, now)


def _stdin(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def _leftovers(backups: Path) -> list[str]:
    return sorted(p.name for p in backups.iterdir() if p.name.startswith("."))


@pytest.fixture
def fake_age(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return install_fake_age(tmp_path / "bin", monkeypatch)


def test_sealed_backup_writes_an_age_file_and_a_sidecar_and_no_plaintext(
    tmp_path: Path, fake_age: Path
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    written = _backup(folder)
    assert written == sealed_path_in(folder.backups_dir, "wed")
    assert written.read_bytes().startswith(AGE_HEADER)
    assert b"manifest.json" not in written.read_bytes()  # the tarball went in scrambled
    assert written.stat().st_mode & 0o777 == 0o600
    assert not archive_path_in(folder.backups_dir, "wed").exists()
    assert sorted(p.name for p in folder.backups_dir.glob("atrium-*")) == [
        "atrium-wed.json",
        "atrium-wed.tar.gz.age",
    ]
    assert _leftovers(folder.backups_dir) == []
    sidecar = json.loads(sidecar_path_in(folder.backups_dir, "wed").read_text(encoding="utf-8"))
    sha, size = file_digest(written)
    assert sidecar["format"] == SIDECAR_FORMAT
    assert sidecar["created_at"] == NOW.isoformat()
    assert sidecar["archive"] == written.name
    assert sidecar["sealed"] == {"sha256": sha, "size": size}
    assert sidecar["plaintext"]["size"] > 0
    assert sidecar["recipients"] == [recipient_fingerprint(RECIPIENT)]
    assert isinstance(sidecar["schema_version"], int)


def test_sealed_archive_restores_with_the_key_on_stdin_and_the_key_stays_off_disk(
    tmp_path: Path, fake_age: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _sealed_workspace(tmp_path / "data")
    archive = _backup(source)
    target = DataFolder((tmp_path / "restored").resolve())
    _stdin(monkeypatch, f"# created: synthetic\n{IDENTITY}\n")
    assert _run(target.root, "restore", str(archive), "--identity-stdin") == cli.EXIT_OK
    assert differences(source, target) == []
    assert files_containing(tmp_path, IDENTITY) == []
    assert not environment_holds(IDENTITY)
    calls = logged_calls(fake_age)
    decrypts = [c for c in calls if "--decrypt" in c["argv"]]  # type: ignore[operator]
    assert len(decrypts) == 1
    assert all(IDENTITY not in json.dumps(c["argv"]) for c in calls)
    assert not any(c["env_has_secret_key"] for c in calls)
    assert [p.name for p in target.root.iterdir() if p.name.startswith(".restore-")] == []


def test_sealed_archive_without_the_flag_names_it(
    tmp_path: Path, fake_age: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive = _backup(_sealed_workspace(tmp_path / "data"))
    target = tmp_path / "restored"
    capsys.readouterr()
    assert _run(target, "restore", str(archive)) == cli.EXIT_FAILED
    assert "--identity-stdin" in capsys.readouterr().err
    assert not (target / "atrium.sqlite").exists()


def _planted_plaintext(tmp_path: Path) -> Path:
    """A plaintext archive from another, unsealed workspace — what someone who can write to the
    backup store but cannot decrypt it could leave there (2026-12-12 internal security audit
    C10)."""
    other = tmp_path / "other"
    assert _run(other, "init") == 0
    return take_backup(DataFolder(other.resolve()), BackupPlan("00:30", 7, "UTC", ()), NOW)


def test_a_sealing_install_refuses_a_plaintext_archive_and_keeps_its_database(
    tmp_path: Path, fake_age: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    before = folder.db.read_bytes()
    planted = _planted_plaintext(tmp_path)
    capsys.readouterr()
    assert _run(folder.root, "restore", str(planted), "--force") == cli.EXIT_FAILED
    err = capsys.readouterr().err
    assert "is not encrypted" in err and "--allow-plaintext" in err
    assert folder.db.read_bytes() == before
    assert list(folder.backups_dir.glob("pre-restore-*")) == []


def test_allow_plaintext_restores_a_plaintext_archive_into_a_sealing_install(
    tmp_path: Path, fake_age: Path
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    planted = _planted_plaintext(tmp_path)
    args = ("restore", str(planted), "--force", "--allow-plaintext")
    assert _run(folder.root, *args) == cli.EXIT_OK


def test_an_install_without_recipients_restores_a_plaintext_archive_as_before(
    tmp_path: Path,
) -> None:
    target = tmp_path / "data"
    assert _run(target, "init") == 0
    planted = _planted_plaintext(tmp_path)
    assert _run(target, "restore", str(planted), "--force") == cli.EXIT_OK


def test_wrong_key_fails_restores_nothing_and_is_not_echoed(
    tmp_path: Path,
    fake_age: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    archive = _backup(_sealed_workspace(tmp_path / "data"))
    target = tmp_path / "restored"
    _stdin(monkeypatch, OTHER_IDENTITY + "\n")
    capsys.readouterr()
    assert _run(target, "restore", str(archive), "--identity-stdin") == cli.EXIT_FAILED
    err = capsys.readouterr().err
    assert "no identity matched" in err
    assert OTHER_IDENTITY not in err
    assert not (target / "atrium.sqlite").exists()
    assert [p.name for p in target.iterdir() if p.name.startswith(".")] == []


def test_age_messages_are_redacted_when_they_repeat_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    install_fake_age(tmp_path / "bin", monkeypatch)
    archive = _backup(_sealed_workspace(tmp_path / "data"))
    install_fake_age(tmp_path / "leaky", monkeypatch, mode="leak")
    _stdin(monkeypatch, IDENTITY + "\n")
    capsys.readouterr()
    assert _run(tmp_path / "restored", "restore", str(archive), "--identity-stdin") == 1
    err = capsys.readouterr().err
    assert "could not parse identity" in err
    assert "[redacted]" in err
    assert IDENTITY not in err


def test_stdin_without_a_secret_key_is_refused_without_echo(
    tmp_path: Path,
    fake_age: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    archive = _backup(_sealed_workspace(tmp_path / "data"))
    _stdin(monkeypatch, "hunter2-not-a-key\n")
    capsys.readouterr()
    assert _run(tmp_path / "restored", "restore", str(archive), "--identity-stdin") == 1
    err = capsys.readouterr().err
    assert "no age secret key" in err
    assert "hunter2" not in err
    with pytest.raises(SealError):
        check_identity("")


def test_tampered_sealed_archive_is_refused_before_decrypting(
    tmp_path: Path, fake_age: Path
) -> None:
    from atrium.core.store.backup import BackupError, restore_archive

    archive = _backup(_sealed_workspace(tmp_path / "data"))
    with archive.open("ab") as handle:
        handle.write(b"x")
    with pytest.raises(BackupError, match=r"no sidecar matches atrium-wed\.tar\.gz\.age"):
        restore_archive(archive, DataFolder(tmp_path / "restored"), NOW, identity=IDENTITY)


@pytest.mark.parametrize("mode", ["fail", "die", "garbage"])
def test_failing_age_fails_the_backup_and_leaves_nothing_unencrypted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    install_fake_age(tmp_path / "ok-bin", monkeypatch)
    folder = _sealed_workspace(tmp_path / "data")
    install_fake_age(tmp_path / f"{mode}-bin", monkeypatch, mode=mode)
    with pytest.raises(SealError):
        _backup(folder)
    assert [p.name for p in folder.backups_dir.glob("atrium-*")] == []
    assert _leftovers(folder.backups_dir) == []


def test_missing_age_fails_the_backup_command_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    hide_age(tmp_path / "empty-bin", monkeypatch)
    capsys.readouterr()
    assert _run(folder.root, "backup") == cli.EXIT_FAILED
    assert "age is not installed" in capsys.readouterr().err
    assert [p.name for p in folder.backups_dir.glob("atrium-*")] == []
    assert _leftovers(folder.backups_dir) == []


def test_start_up_reports_a_broken_age_and_still_assembles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    cases = [
        ("empty-bin", None, "age is not installed"),
        ("fail-bin", "fail", "could not encrypt a probe"),
        ("old-bin", "old", "age 1.1 or newer is needed; found v1.0.1"),
        ("ok-bin", "ok", None),
    ]
    for name, mode, expected in cases:
        if mode is None:
            hide_age(tmp_path / name, monkeypatch)
        else:
            install_fake_age(tmp_path / name, monkeypatch, mode=mode)
        assembled = assemble(folder)
        assembled.service.conn.close()
        problem = assembled.backup_seal_problem
        assert problem is None if expected is None else expected in (problem or "")
    with pytest.raises(SealError, match="no recipients"):
        probe(())


def test_serve_warns_loudly_and_keeps_running_without_age(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    hide_age(tmp_path / "empty-bin", monkeypatch)
    served: list[str] = []
    monkeypatch.setattr(cli, "serve", lambda _app, host, _port, _proxies: served.append(host))
    capsys.readouterr()
    assert _run(folder.root, "serve") == cli.EXIT_OK
    err = capsys.readouterr().err
    assert "WARNING: backups cannot be sealed: age is not installed" in err
    assert "every backup fails until age works" in err
    assert served == ["127.0.0.1"]
    assert list(folder.backups_dir.glob("atrium-*")) == []


def test_a_hung_age_is_stopped_and_the_backup_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from atrium.core.store import seal

    folder = _sealed_workspace(tmp_path / "data")
    install_fake_age(tmp_path / "hang-bin", monkeypatch, mode="hang")
    monkeypatch.setattr(seal, "SEAL_TIMEOUT_SECONDS", 0.5)
    monkeypatch.setattr(seal, "PROBE_TIMEOUT_SECONDS", 0.5)
    with pytest.raises(SealError, match=r"did not finish within 0.5 s"):
        _backup(folder)
    assert [p.name for p in folder.backups_dir.glob("atrium-*")] == []
    assert _leftovers(folder.backups_dir) == []
    with pytest.raises(SealError, match=r"encrypt a probe: it did not finish within 0.5 s"):
        probe((RECIPIENT,))


def test_plan_carries_the_configured_recipients(tmp_path: Path, fake_age: Path) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    assert backup_plan(load_config(folder.config_file)).recipients == (RECIPIENT,)


def test_a_sealed_backup_removes_every_older_plaintext_archive(
    tmp_path: Path, fake_age: Path
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    conn = open_db(folder.db)
    try:  # plaintext slots from before recipients were set — the Mac was off on Tuesdays since
        create_archive(conn, folder, "tue", NOW - timedelta(days=1))
        create_archive(conn, folder, "wed", NOW - timedelta(days=7))
        create_archive(conn, folder, "fri", NOW - timedelta(days=5))
    finally:
        conn.close()
    _backup(folder)
    names = sorted(p.name for p in folder.backups_dir.glob("atrium-*"))
    assert names == ["atrium-wed.json", "atrium-wed.tar.gz.age"]


def test_without_a_sealed_archive_no_plaintext_is_removed(tmp_path: Path, fake_age: Path) -> None:
    from atrium.core.store.housekeeping import prune_plaintext_archives

    folder = _sealed_workspace(tmp_path / "data")
    conn = open_db(folder.db)
    try:
        create_archive(conn, folder, "tue", NOW - timedelta(days=1))
    finally:
        conn.close()
    assert prune_plaintext_archives(folder.backups_dir) == []
    assert archive_path_in(folder.backups_dir, "tue").is_file()


def test_slot_times_and_last_backup_come_from_the_sidecar(tmp_path: Path, fake_age: Path) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    assert backup_due(folder.backups_dir, PLAN, NOW)
    _backup(folder)
    assert last_backup_at(folder.backups_dir) == NOW
    assert not backup_due(folder.backups_dir, PLAN, NOW + timedelta(hours=12))
    assert backup_due(folder.backups_dir, PLAN, NOW + timedelta(days=1))


def test_sealed_slots_rotate_and_prune_with_their_sidecars(tmp_path: Path, fake_age: Path) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    plan = BackupPlan("00:30", 3, "UTC", (RECIPIENT,))
    for day in range(5):
        _backup(folder, NOW + timedelta(days=day), plan)
    names = sorted(p.name for p in folder.backups_dir.glob("atrium-*"))
    expected = [f"atrium-{s}{x}" for s in ("fri", "sat", "sun") for x in (".json", ".tar.gz.age")]
    assert names == sorted(expected)


def test_pruning_orders_sealed_slots_by_their_sidecars_and_takes_every_file(
    tmp_path: Path, fake_age: Path
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    conn = open_db(folder.db)
    try:
        create_archive(conn, folder, "mon", NOW - timedelta(days=2), (RECIPIENT,))
        create_archive(conn, folder, "wed", NOW, (RECIPIENT,))
    finally:
        conn.close()
    pending = sidecar_path_in(folder.backups_dir, "mon").with_name("atrium-mon.json.next")
    pending.write_text("{}", encoding="utf-8")
    removed = prune_backup_archives(folder.backups_dir, keep=1)
    assert sorted(p.name for p in removed) == [
        "atrium-mon.json",
        "atrium-mon.json.next",
        "atrium-mon.tar.gz.age",
    ]


def _interrupt_after_the_archive(folder: DataFolder, first: datetime, second: datetime) -> None:
    """Leave the slot as a backup killed between renames 2 and 3: the new archive in place, the
    old sidecar still `atrium-wed.json`, the new one still `atrium-wed.json.next`."""
    _backup(folder, first)
    sidecar = sidecar_path_in(folder.backups_dir, "wed")
    old = sidecar.read_bytes()
    _backup(folder, second)
    sidecar.rename(sidecar.with_name("atrium-wed.json.next"))
    sidecar.write_bytes(old)


def test_a_backup_interrupted_after_the_archive_still_restores_and_dates_right(
    tmp_path: Path, fake_age: Path
) -> None:
    from atrium.cli.restore_check import check_sealed
    from atrium.core.store.backup import restore_archive

    source = _sealed_workspace(tmp_path / "data")
    later = NOW + timedelta(days=7)
    _interrupt_after_the_archive(source, NOW, later)
    assert last_backup_at(source.backups_dir) == later
    target = DataFolder((tmp_path / "restored").resolve())
    archive = sealed_path_in(source.backups_dir, "wed")
    assert (
        restore_archive(archive, target, later, identity=IDENTITY).created_at == later.isoformat()
    )
    result = check_sealed(source.backups_dir, PLAN, later + timedelta(hours=1))
    assert result.ok
    assert result.slots[0].warnings == [
        "an interrupted backup left the matching sidecar as atrium-wed.json.next — it is used; "
        "the next backup of this slot tidies it"
    ]
    _backup(source, later + timedelta(days=7))
    assert sorted(p.name for p in source.backups_dir.glob("atrium-wed*")) == [
        "atrium-wed.json",
        "atrium-wed.tar.gz.age",
    ]


def test_a_backup_interrupted_before_the_archive_keeps_the_old_pair(
    tmp_path: Path, fake_age: Path
) -> None:
    from atrium.core.store.backup import restore_archive

    source = _sealed_workspace(tmp_path / "data")
    _backup(source)
    sidecar = sidecar_path_in(source.backups_dir, "wed")
    stale = json.loads(sidecar.read_text(encoding="utf-8"))
    stale.update(
        created_at=(NOW + timedelta(days=7)).isoformat(), sealed={"sha256": "0", "size": 1}
    )
    sidecar.with_name("atrium-wed.json.next").write_text(json.dumps(stale), encoding="utf-8")
    assert last_backup_at(source.backups_dir) == NOW
    target = DataFolder((tmp_path / "restored").resolve())
    archive = sealed_path_in(source.backups_dir, "wed")
    assert restore_archive(archive, target, NOW, identity=IDENTITY).created_at == NOW.isoformat()


def test_a_slot_whose_sidecar_does_not_fit_is_backed_up_again(
    tmp_path: Path, fake_age: Path
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    _backup(folder)
    with sealed_path_in(folder.backups_dir, "wed").open("ab") as handle:
        handle.write(b"x")
    assert last_backup_at(folder.backups_dir) is None
    assert backup_due(folder.backups_dir, PLAN, NOW + timedelta(minutes=5))


def test_stale_staging_folders_are_swept_and_fresh_ones_kept(
    tmp_path: Path, fake_age: Path
) -> None:
    import os

    folder = _sealed_workspace(tmp_path / "data")
    folder.backups_dir.mkdir(exist_ok=True)
    old_backup = folder.backups_dir / ".backup-killed"
    old_rehearsal = folder.backups_dir / ".restore-check-killed"
    running = folder.backups_dir / ".backup-running"
    for path, age in ((old_backup, 7), (old_rehearsal, 30), (running, 1)):
        path.mkdir()
        (path / "atrium.sqlite").write_bytes(b"synthetic plaintext snapshot")
        stamp = (NOW - timedelta(hours=age)).timestamp()
        os.utime(path, (stamp, stamp))
    _backup(folder)
    assert sorted(p.name for p in folder.backups_dir.iterdir() if p.name.startswith(".")) == [
        ".backup-running"
    ]


def test_restore_and_rehearsal_unpack_outside_the_data_folder(
    tmp_path: Path, fake_age: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from atrium.cli.restore_check import rehearse
    from atrium.core.store import seal

    folder = _sealed_workspace(tmp_path / "data")
    archive = _backup(folder)
    seen: list[Path] = []
    real_unseal = seal.unseal

    def spy(source: Path, identity: str, dest: Path) -> None:
        seen.append(dest)
        real_unseal(source, identity, dest)

    monkeypatch.setattr(seal, "unseal", spy)
    result = rehearse(folder, archive, NOW, lambda: archive, IDENTITY)
    assert result.differences == []
    assert len(seen) == 1
    assert folder.root not in seen[0].parents
    assert not seen[0].exists()


def test_sealed_rehearsal_restores_with_the_key_and_matches(
    tmp_path: Path,
    fake_age: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    _stdin(monkeypatch, IDENTITY)
    capsys.readouterr()
    assert _run(folder.root, "restore-check", "--identity-stdin") == cli.EXIT_OK
    assert "match: database and files are identical" in capsys.readouterr().out
    assert files_containing(tmp_path, IDENTITY) == []


def test_sealed_check_passes_without_a_key_after_a_backup(
    tmp_path: Path, fake_age: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    assert _run(folder.root, "backup") == 0
    capsys.readouterr()
    assert _run(folder.root, "restore-check", "--sealed") == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "sealed slots: 1" in out
    assert "(fresh)" in out
    assert "sealed check: ok" in out


def test_sealed_check_names_a_tampered_archive_and_a_missing_sidecar(
    tmp_path: Path, fake_age: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from atrium.cli.restore_check import check_sealed

    folder = _sealed_workspace(tmp_path / "data")
    _backup(folder)
    _backup(folder, NOW + timedelta(days=1))
    with sealed_path_in(folder.backups_dir, "wed").open("ab") as handle:
        handle.write(b"x")
    shutil.move(sidecar_path_in(folder.backups_dir, "thu"), tmp_path / "moved.json")
    result = check_sealed(folder.backups_dir, PLAN, NOW + timedelta(days=1, hours=1))
    problems = {slot.slot: slot.problems for slot in result.slots}
    assert problems["wed"] == [
        "no sidecar matches the sealed archive (hash or size differs) — it was changed after it "
        "was written; the next backup of this slot writes both again"
    ]
    assert problems["thu"] == ["sidecar missing or unreadable"]
    assert not result.ok


def test_sealed_check_reports_stale_backups_other_keys_and_plaintext_left(
    tmp_path: Path, fake_age: Path
) -> None:
    from atrium.cli.restore_check import STALE, check_sealed, sealed_report_lines

    folder = _sealed_workspace(tmp_path / "data")
    _backup(folder)
    conn = open_db(folder.db)
    try:  # a plaintext archive put back by hand after sealing
        create_archive(conn, folder, "mon", NOW - timedelta(days=2))
    finally:
        conn.close()
    rotated = BackupPlan("00:30", 7, "UTC", (fake_recipient(OTHER_IDENTITY),))
    fresh = check_sealed(folder.backups_dir, rotated, NOW + timedelta(hours=1))
    assert fresh.ok
    assert fresh.slots[0].warnings == ["sealed to other keys than [backup] recipients"]
    assert [p.name for p in fresh.plaintext] == ["atrium-mon.tar.gz"]
    late = check_sealed(folder.backups_dir, PLAN, NOW + timedelta(days=3))
    assert late.freshness == STALE
    assert not late.ok
    assert sealed_report_lines(late)[-1] == "sealed check: FAILED"


def test_sealed_check_fails_when_there_is_no_sealed_archive(
    tmp_path: Path, fake_age: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _sealed_workspace(tmp_path / "data")
    capsys.readouterr()
    assert _run(folder.root, "restore-check", "--sealed") == cli.EXIT_FAILED
    assert "sealed check: FAILED" in capsys.readouterr().out
    assert _run(folder.root, "restore-check", "--sealed", "--identity-stdin") == cli.EXIT_USAGE
