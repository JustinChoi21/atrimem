"""`copy-backups.sh --remote` — the sealed backups off site with rclone (#89), synthetic data only.

No real rclone or remote is used: a stand-in `rclone` (a script in the test's folder) logs every
call and the `--files-from` list it was given, copies into a local folder that plays the remote,
and can fail the copy, "succeed" without copying, or be told nothing at all. Success is judged by
freshness, not by the exit code: the newest sealed sidecar the remote holds must be at most
OFFSITE_FRESH_HOURS old.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from atrium.core.store.offsite import (
    ERROR_TEXTS,
    OFFSITE_FRESH_FOR,
    OFFSITE_STATUS_NAME,
    UNKNOWN,
    UNREADABLE,
    Health,
    OffsiteKind,
    offsite_health_of,
    read_offsite_status,
)

DEPLOY = Path(__file__).resolve().parent.parent / "ops" / "deploy" / "macos"
SCRIPT = DEPLOY / "copy-backups.sh"
REMOTE = "fake:atrium/backups-sealed"
SYNTHETIC_AGE_RECIPIENT = "age1" + "qpzry9x8gf2tvdw0s3jn54khce6mua7l" + "q" * 26
HOUR = 3600

# The stand-in rclone. `copy` and `check` take `--files-from LIST SRC REMOTE`; the remote
# `fake:<path>` is the folder $FAKE_REMOTE_ROOT/<path>. FAKE_RCLONE=fail-copy fails the copy,
# FAKE_RCLONE=noop exits 0 without copying (the "succeeded but did nothing" job).
FAKE_RCLONE = r"""#!/bin/bash
echo "$*" >>"$FAKE_LOG"
cmd="$1"; shift
list=""; args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --files-from) list="$2"; shift 2 ;;
    --timeout | --contimeout | --retries) echo "$1 $2" >>"$FAKE_LOG.flags"; shift 2 ;;
    --*) shift ;;
    *) args+=("$1"); shift ;;
  esac
done
src="${args[0]}"; dst="$FAKE_REMOTE_ROOT/${args[1]#*:}"
cat "$list" >>"$FAKE_LOG.$cmd"
case "$cmd" in
  copy)
    [ "${FAKE_RCLONE:-}" = fail-copy ] && { echo "Failed to copy: Error 403" >&2; exit 1; }
    [ "${FAKE_RCLONE:-}" = noop ] && exit 0
    mkdir -p "$dst"
    while IFS= read -r name; do cp "$src/$name" "$dst/$name"; done <"$list" ;;
  check)
    bad=0
    while IFS= read -r name; do
      cmp -s "$src/$name" "$dst/$name" || { echo "ERROR : $name: not in remote" >&2; bad=1; }
    done <"$list"
    exit "$bad" ;;
  *) exit 3 ;;
esac
"""


class Rig:
    """A data folder, the stand-in rclone and the folder that plays the remote."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.data = root / "data"
        self.backups = self.data / "backups"
        self.backups.mkdir(parents=True)
        (self.data / "atrium.sqlite").write_bytes(b"synthetic")
        self.remote_root = root / "remote"
        self.log = root / "rclone.log"
        self.rclone = root / "bin" / "rclone"
        self.rclone.parent.mkdir()
        self.rclone.write_text(FAKE_RCLONE, encoding="utf-8")
        self.rclone.chmod(0o755)

    @property
    def remote(self) -> Path:
        return self.remote_root / REMOTE.partition(":")[2]

    def seal(self, slot: str, hours_old: float = 1) -> None:
        """A synthetic sealed slot: archive and sidecar, `hours_old` hours ago."""
        archive = self.backups / f"atrium-{slot}.tar.gz.age"
        sidecar = self.backups / f"atrium-{slot}.json"
        archive.write_bytes(b"age-encryption.org/v1\nsynthetic " + slot.encode())
        sidecar.write_text(json.dumps({"format": 2, "archive": archive.name}), encoding="utf-8")
        made = time.time() - hours_old * HOUR
        for path in (archive, sidecar):
            os.utime(path, (made, made))

    def recipients(self) -> None:
        (self.data / "config").mkdir(exist_ok=True)
        (self.data / "config" / "atrium.toml").write_text(
            f'[backup]\nrecipients = ["{SYNTHETIC_AGE_RECIPIENT}"]\n', encoding="utf-8"
        )

    def run(
        self,
        *extra: str,
        fake: str = "",
        script: Path = SCRIPT,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        environment = {
            **os.environ,
            "FAKE_LOG": str(self.log),
            "FAKE_REMOTE_ROOT": str(self.remote_root),
            "FAKE_RCLONE": fake,
            **(env or {}),
        }
        args = ["--data", str(self.data), "--remote", REMOTE, "--rclone", str(self.rclone)]
        return subprocess.run(
            ["bash", str(script), *args, *extra],
            capture_output=True,
            text=True,
            check=False,
            env=environment,
        )

    def status(self) -> dict[str, object]:
        loaded = json.loads((self.backups / OFFSITE_STATUS_NAME).read_text("utf-8"))
        assert isinstance(loaded, dict)
        return loaded

    def offered(self, command: str) -> list[str]:
        """Every name rclone `command` was ever asked to handle."""
        path = Path(f"{self.log}.{command}")
        return path.read_text("utf-8").split() if path.is_file() else []


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


# -- the cases: success · failure · stale · a check that finds nothing ----------------------------


def test_a_fresh_sealed_backup_is_copied_checked_and_recorded(rig: Rig) -> None:
    rig.seal("mon", hours_old=25)
    rig.seal("tue", hours_old=1)
    done = rig.run()
    assert done.returncode == 0, done.stderr
    assert "4 files on fake:atrium/backups-sealed, remote matches · newest backup " in done.stdout
    assert sorted(p.name for p in rig.remote.iterdir()) == [
        "atrium-mon.json",
        "atrium-mon.tar.gz.age",
        "atrium-tue.json",
        "atrium-tue.tar.gz.age",
    ]
    calls = rig.log.read_text("utf-8").splitlines()
    assert [c.split()[0] for c in calls] == ["copy", "check"]
    assert "--one-way" in calls[1]
    status = rig.status()
    assert status["remote"] == REMOTE and status["remote_matches"] is True
    assert status["error"] is None and status["error_code"] is None
    assert isinstance(status["last_checked_at"], str) and status["last_attempt_at"]
    read = read_offsite_status(rig.backups)
    assert read is not None and read.confirmed_backup_at is not None
    assert offsite_health_of(read, datetime.now(UTC)) is Health.OK


def test_every_rclone_call_carries_the_named_time_limits(rig: Rig) -> None:
    rig.seal("mon")
    assert rig.run().returncode == 0
    flags = Path(f"{rig.log}.flags").read_text("utf-8").splitlines()
    assert flags == ["--timeout 5m", "--contimeout 60s", "--retries 3"] * 2  # copy, then check


def test_a_failed_copy_exits_1_and_keeps_the_last_good_check(rig: Rig) -> None:
    rig.seal("mon")
    assert rig.run().returncode == 0
    good = rig.status()
    done = rig.run(fake="fail-copy")
    assert done.returncode == 1
    assert "off-site copy to fake:atrium/backups-sealed failed: copy_failed" in done.stderr
    status = rig.status()
    assert status["remote_matches"] is False and status["error_code"] == "copy_failed"
    assert status["error"] == ERROR_TEXTS["copy_failed"]
    assert status["last_checked_at"] == good["last_checked_at"]
    assert status["confirmed_backup_at"] == good["confirmed_backup_at"]
    assert rig.offered("check") == ["atrium-mon.tar.gz.age", "atrium-mon.json"]  # first run only


def test_a_copy_that_succeeds_without_copying_fails_the_check(rig: Rig) -> None:
    rig.seal("mon")
    done = rig.run(fake="noop")
    assert done.returncode == 1
    assert "the remote does not match the sealed backups" in done.stderr
    status = rig.status()
    assert status["remote_matches"] is False and status["last_checked_at"] is None
    assert status["confirmed_backup_at"] is None


def test_a_failure_after_a_check_older_than_the_limit_is_stale(rig: Rig) -> None:
    rig.seal("mon")
    assert rig.run().returncode == 0
    old = datetime.now(UTC) - OFFSITE_FRESH_FOR - timedelta(hours=4)
    status_path = rig.backups / OFFSITE_STATUS_NAME
    checked = old.strftime("%Y-%m-%dT%H:%M:%SZ")
    body = rig.status() | {"last_checked_at": checked}
    status_path.write_text(json.dumps(body, indent=2), encoding="utf-8")  # one key per line
    done = rig.run(fake="fail-copy")
    assert done.returncode == 1
    assert f"last passing check: {checked}" in done.stderr
    read = read_offsite_status(rig.backups)
    assert read is not None and read.last_checked_at is not None
    assert offsite_health_of(read, datetime.now(UTC)) is Health.ERR


def test_an_old_backup_that_the_remote_holds_is_still_a_passing_check(rig: Rig) -> None:
    """The clock runs from the check: an old local backup is the local backup line's error."""
    rig.seal("mon", hours_old=OFFSITE_FRESH_FOR / timedelta(hours=1) + 4)
    done = rig.run()
    assert done.returncode == 0, done.stderr
    assert rig.status()["remote_matches"] is True and rig.status()["error_code"] is None


def test_the_script_and_the_reader_use_the_same_freshness_limit() -> None:
    found = re.search(r"^OFFSITE_FRESH_HOURS=(\d+)$", SCRIPT.read_text("utf-8"), re.MULTILINE)
    assert found is not None
    assert timedelta(hours=int(found[1])) == OFFSITE_FRESH_FOR


def test_the_script_and_the_reader_know_the_same_error_codes_and_texts() -> None:
    pairs = re.findall(r"^    ([a-z_]+)\) echo \"([^\"]+)\" ;;$", SCRIPT.read_text("utf-8"), re.M)
    shell = dict(pairs)
    assert shell == {k: v for k, v in ERROR_TEXTS.items() if k not in (UNREADABLE, UNKNOWN)}


# -- what may leave the machine -------------------------------------------------------------------


def _plaintext_and_temporaries(rig: Rig) -> None:
    """Everything a data folder can hold next to the sealed slots that must never travel."""
    (rig.backups / "atrium-wed.tar.gz").write_bytes(b"synthetic plaintext archive")
    (rig.backups / "atrium-thu.json.next").write_text('{"format": 2}', encoding="utf-8")
    (rig.backups / "pre-migration-3.sqlite").write_bytes(b"synthetic snapshot")
    (rig.backups / "pre-restore-20261123.sqlite").write_bytes(b"synthetic snapshot")
    for temporary in (rig.backups / ".backup-x1", rig.backups / ".restore-check-x2"):
        temporary.mkdir()
        (temporary / "atrium.sqlite").write_bytes(b"synthetic plaintext")
        (temporary / "atrium-fri.json").write_text("{}", encoding="utf-8")
    rehearsal = rig.data.parent / ".restore-check-x3"  # where restore-check puts it now (#88)
    rehearsal.mkdir()
    (rehearsal / "atrium.sqlite").write_bytes(b"synthetic plaintext")
    (rig.backups / "atrium-sat.tar.gz.age.partial").write_bytes(b"half a copy")
    (rig.backups / "atrium-sun.json").symlink_to(rig.backups / "pre-migration-3.sqlite")


def test_only_sealed_archives_and_their_sidecars_are_offered_to_rclone(rig: Rig) -> None:
    rig.recipients()
    rig.seal("mon")
    _plaintext_and_temporaries(rig)
    done = rig.run()
    assert done.returncode == 0, done.stderr
    expected = ["atrium-mon.tar.gz.age", "atrium-mon.json"]
    assert rig.offered("copy") == expected
    assert rig.offered("check") == expected
    uploaded = sorted(str(p.relative_to(rig.remote)) for p in rig.remote.rglob("*"))
    assert uploaded == sorted(expected)


def test_the_upload_list_names_files_only_never_a_folder_or_pattern(rig: Rig) -> None:
    """`--files-from` takes the names literally — no filter rule or folder could widen it."""
    rig.seal("mon")
    _plaintext_and_temporaries(rig)
    rig.run()
    for name in rig.offered("copy"):
        assert "/" not in name and "*" not in name
        assert re.fullmatch(r"atrium-[a-z]+(\.tar\.gz\.age|\.json)", name)


@pytest.mark.parametrize("config", [False, True])
def test_a_plaintext_install_sends_nothing_off_site(rig: Rig, config: bool) -> None:
    if config:  # recipients commented out: still a plaintext install
        (rig.data / "config").mkdir()
        (rig.data / "config" / "atrium.toml").write_text(
            f'[backup]\n# recipients = ["{SYNTHETIC_AGE_RECIPIENT}"]\n', encoding="utf-8"
        )
    (rig.backups / "atrium-mon.tar.gz").write_bytes(b"synthetic plaintext archive")
    (rig.backups / "atrium-mon.json").write_text('{"format": 2}', encoding="utf-8")
    done = rig.run()
    assert done.returncode == 1
    assert "backups are not sealed" in done.stderr
    assert not rig.log.exists() and not rig.remote_root.exists()  # rclone never ran
    assert rig.status()["remote_matches"] is False


def test_a_sealing_install_without_a_sealed_backup_yet_fails(rig: Rig) -> None:
    rig.recipients()
    (rig.backups / "atrium-mon.tar.gz").write_bytes(b"synthetic plaintext archive")
    done = rig.run()
    assert done.returncode == 1
    assert "no sealed archive with a sidecar" in done.stderr
    assert not rig.log.exists()


# -- the rest -------------------------------------------------------------------------------------


def test_a_failed_local_copy_does_not_stop_the_off_site_copy(rig: Rig, tmp_path: Path) -> None:
    rig.seal("mon")
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file where the destination folder should be", encoding="utf-8")
    done = rig.run("--dest", str(blocked))
    assert done.returncode == 1
    assert (rig.remote / "atrium-mon.tar.gz.age").is_file()
    assert rig.status()["error"] is None


def test_the_local_and_the_off_site_copy_run_together(rig: Rig, tmp_path: Path) -> None:
    rig.seal("mon")
    dest = tmp_path / "copies"
    done = rig.run("--dest", str(dest))
    assert done.returncode == 0, done.stderr
    assert "copied 2 of 2 archives" in done.stdout and "remote matches" in done.stdout
    assert sorted(p.name for p in dest.iterdir()) == ["atrium-mon.json", "atrium-mon.tar.gz.age"]


def test_a_changed_remote_does_not_inherit_the_old_remotes_check(rig: Rig) -> None:
    rig.seal("mon")
    assert rig.run().returncode == 0
    status = rig.backups / OFFSITE_STATUS_NAME
    status.write_text(status.read_text("utf-8").replace(REMOTE, "old:elsewhere"), encoding="utf-8")
    assert rig.run(fake="fail-copy").returncode == 1
    assert rig.status()["last_checked_at"] is None


def test_dry_run_prints_the_rclone_commands_and_writes_nothing(rig: Rig) -> None:
    rig.seal("mon")
    done = rig.run("--dry-run")
    assert done.returncode == 0, done.stderr
    assert "dry-run: " in done.stdout and " copy --files-from " in done.stdout
    assert " check --one-way --files-from " in done.stdout
    assert not rig.log.exists() and not (rig.backups / OFFSITE_STATUS_NAME).exists()


@pytest.mark.parametrize("remote", ["/Volumes/disk", "drive:my folder", 'drive:"x"', "drive"])
def test_a_malformed_remote_is_refused(rig: Rig, remote: str) -> None:
    done = subprocess.run(
        ["bash", str(SCRIPT), "--data", str(rig.data), "--remote", remote],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert "bad --remote" in done.stderr


def test_a_missing_rclone_is_recorded_as_a_failure(rig: Rig, tmp_path: Path) -> None:
    rig.seal("mon")
    rig.rclone = tmp_path / "nowhere" / "rclone"
    done = rig.run()
    assert done.returncode == 1
    assert "rclone_missing" in done.stderr and str(rig.rclone) in done.stderr  # the log names it
    assert rig.status()["error_code"] == "rclone_missing"


def test_the_status_file_is_owner_only(rig: Rig) -> None:
    rig.seal("mon")
    rig.run()
    assert (rig.backups / OFFSITE_STATUS_NAME).stat().st_mode & 0o777 == 0o600


# -- no paths in the status file ------------------------------------------------------------------


@pytest.mark.parametrize(
    "setup",
    ["not_sealed", "rclone_missing", "no_sealed_backup", "copy_failed", "check_failed", "ok"],
)
def test_the_status_file_never_names_a_path(rig: Rig, tmp_path: Path, setup: str) -> None:
    fake = ""
    if setup == "not_sealed":
        (rig.backups / "atrium-mon.tar.gz").write_bytes(b"synthetic plaintext archive")
    elif setup == "no_sealed_backup":
        rig.recipients()
    else:
        rig.seal("mon")
    if setup == "rclone_missing":
        rig.rclone = tmp_path / "nowhere" / "rclone"
    fake = {"copy_failed": "fail-copy", "check_failed": "noop"}.get(setup, "")
    done = rig.run(fake=fake)
    assert done.returncode == (0 if setup == "ok" else 1)
    text = (rig.backups / OFFSITE_STATUS_NAME).read_text("utf-8")
    assert str(tmp_path) not in text and "/" not in text.replace(REMOTE, "")
    if setup != "ok":
        assert rig.status()["error_code"] == setup


# -- the lock on backups/ -------------------------------------------------------------------------

HOLD_LOCK = """
import fcntl, os, sys, time
fd = os.open(sys.argv[1], os.O_RDONLY)
fcntl.flock(fd, fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(float(sys.argv[2]))
"""


def _hold_exclusive(backups: Path, seconds: float) -> subprocess.Popen[str]:
    """Hold the lock the server's backups take (`backups_lock` — flock on the folder itself)."""
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD_LOCK, str(backups), str(seconds)],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
    return holder


def _short_wait(rig: Rig, tmp_path: Path, seconds: int) -> Path:
    """The script with a shorter LOCK_WAIT_SECONDS, next to _common.sh like the real one."""
    copy = tmp_path / "deploy"
    shutil.copytree(DEPLOY, copy)
    script = copy / "copy-backups.sh"
    text = script.read_text("utf-8")
    script.write_text(
        re.sub(r"^LOCK_WAIT_SECONDS=\d+$", f"LOCK_WAIT_SECONDS={seconds}", text, flags=re.M),
        encoding="utf-8",
    )
    return script


def test_a_backup_holding_the_lock_skips_the_run_and_records_it(rig: Rig, tmp_path: Path) -> None:
    rig.seal("mon")
    script = _short_wait(rig, tmp_path, 1)
    holder = _hold_exclusive(rig.backups, 10)
    try:
        done = rig.run(script=script)
    finally:
        holder.kill()
        holder.wait()
    assert done.returncode == 1
    assert "failed: locked" in done.stderr
    assert not rig.log.exists()  # rclone never ran
    assert rig.status()["error_code"] == "locked"


def test_the_copy_waits_for_a_short_backup_to_finish(rig: Rig, tmp_path: Path) -> None:
    rig.seal("mon")
    script = _short_wait(rig, tmp_path, 20)
    holder = _hold_exclusive(rig.backups, 1)
    try:
        done = rig.run(script=script)
    finally:
        holder.wait()
    assert done.returncode == 0, done.stderr
    assert rig.status()["error_code"] is None


def test_the_copy_holds_a_shared_lock_while_rclone_runs(rig: Rig) -> None:
    """While rclone runs, an exclusive lock (a backup replacing a slot) cannot be taken."""
    rig.seal("mon")
    probe = (
        "import fcntl, os, sys\n"
        "fd = os.open(sys.argv[1], os.O_RDONLY)\n"
        "try:\n    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n    print('free')\n"
        "except BlockingIOError:\n    print('held')\n"
    )
    wrapper = rig.rclone.with_name("rclone-probe")
    wrapper.write_text(
        f'#!/bin/bash\n"{sys.executable}" -c "$PROBE" "$PROBE_DIR" >>"$FAKE_LOG.probe"\n'
        f'exec "{rig.rclone}" "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    rig.rclone = wrapper
    done = rig.run(env={"PROBE": probe, "PROBE_DIR": str(rig.backups)})
    assert done.returncode == 0, done.stderr
    assert Path(f"{rig.log}.probe").read_text("utf-8").split() == ["held", "held"]


# -- a synced folder as the off-site copy (#120) --------------------------------------------------

# The stand-in osascript: `osascript -l JavaScript upload-state.js FILE...` prints one state per
# file: `uploaded` for the names in FAKE_UPLOADED, `waiting` for the rest. FAKE_UPLOAD=fail fails.
FAKE_OSASCRIPT = r"""#!/bin/bash
echo "$*" >>"$FAKE_LOG.osascript"
[ "${FAKE_UPLOAD:-}" = fail ] && { echo "execution error" >&2; exit 1; }
shift 3
for path in "$@"; do
  case " ${FAKE_UPLOADED:-} " in
    *" $(basename "$path") "*) echo uploaded ;;
    *) echo waiting ;;
  esac
done
"""
# A stand-in chmod that fails like chmod on an iCloud Drive folder under launchd.
REFUSING_CHMOD = '#!/bin/bash\necho "chmod: $*: Operation not permitted" >&2\nexit 1\n'


class SyncedRig(Rig):
    """A Rig whose off-site copy is a --dest inside a synced folder of a synthetic home."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.home = root / "home"
        self.icloud = self.home / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "backups"
        self.cloud_storage = self.home / "Library" / "CloudStorage" / "Example-Drive" / "backups"
        for name, text in (("osascript", FAKE_OSASCRIPT), ("chmod-refusing", REFUSING_CHMOD)):
            (self.rclone.parent / name).write_text(text, encoding="utf-8")
            (self.rclone.parent / name).chmod(0o755)

    def sync(
        self,
        dest: Path | None = None,
        *extra: str,
        uploaded: tuple[str, ...] = (),
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        environment = {
            **os.environ,
            "PATH": f"{self.rclone.parent}:{os.environ['PATH']}",
            "FAKE_LOG": str(self.log),
            "FAKE_UPLOADED": " ".join(uploaded),
            **(env or {}),
        }
        target = self.icloud if dest is None else dest
        return subprocess.run(
            ["bash", str(SCRIPT), "--data", str(self.data), "--dest", str(target), *extra],
            capture_output=True,
            text=True,
            check=False,
            env=environment,
        )

    def probed(self) -> list[str]:
        path = Path(f"{self.log}.osascript")
        return path.read_text("utf-8").splitlines() if path.is_file() else []

    def age_waiting(self, name: str, hours: float) -> None:
        """Pretend the previous check first saw NAME waiting `hours` ago (one key per line)."""
        status = self.backups / OFFSITE_STATUS_NAME
        since = (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        text = re.sub(
            rf'("{re.escape(name)}": )"[^"]*"', rf'\1"{since}"', status.read_text("utf-8")
        )
        status.write_text(text, encoding="utf-8")


@pytest.fixture
def synced(tmp_path: Path) -> SyncedRig:
    return SyncedRig(tmp_path)


SEALED_MON = ["atrium-mon.json", "atrium-mon.tar.gz.age"]


def test_an_icloud_copy_is_byte_checked_and_recorded_as_the_off_site_copy(
    synced: SyncedRig,
) -> None:
    synced.seal("mon")
    done = synced.sync()
    assert done.returncode == 0, done.stderr
    assert (
        "off-site: 2 files in the synced folder " in done.stdout and "byte-checked" in done.stdout
    )
    assert sorted(p.name for p in synced.icloud.iterdir()) == SEALED_MON
    assert synced.icloud.stat().st_mode & 0o777 == 0o700
    status = synced.status()
    assert status["kind"] == "icloud" and status["remote"] is None
    assert status["remote_matches"] is True and status["error_code"] is None
    waiting = status["waiting_upload"]
    assert status["uploaded"] == 0 and isinstance(waiting, dict) and sorted(waiting) == SEALED_MON
    read = read_offsite_status(synced.backups)
    assert read is not None and read.kind is OffsiteKind.ICLOUD
    assert offsite_health_of(read, datetime.now(UTC)) is Health.OK  # just copied: not late yet


def test_uploaded_copies_leave_nothing_waiting(synced: SyncedRig) -> None:
    synced.seal("mon")
    done = synced.sync(uploaded=tuple(SEALED_MON))
    assert done.returncode == 0, done.stderr
    assert "iCloud Drive has uploaded 2" in done.stdout
    assert synced.status()["uploaded"] == 2 and synced.status()["waiting_upload"] == {}
    (probe,) = synced.probed()
    assert probe.startswith("-l JavaScript ") and "upload-state.js" in probe


def test_a_copy_still_waiting_a_day_later_turns_the_status_warn(synced: SyncedRig) -> None:
    synced.seal("mon")
    assert synced.sync().returncode == 0
    synced.age_waiting("atrium-mon.json", hours=23)
    done = synced.sync(uploaded=("atrium-mon.tar.gz.age",))
    assert done.returncode == 1
    assert "1 file(s) in the synced folder" in done.stderr and "upload_stuck" in done.stderr
    status = synced.status()
    assert status["error_code"] == "upload_stuck" and status["remote_matches"] is True
    assert status["error"] == ERROR_TEXTS["upload_stuck"]
    assert list(status["waiting_upload"]) == ["atrium-mon.json"]  # type: ignore[call-overload]
    read = read_offsite_status(synced.backups)
    assert read is not None and offsite_health_of(read, datetime.now(UTC)) is Health.WARN


def test_a_wait_shorter_than_the_late_limit_is_still_ok(synced: SyncedRig) -> None:
    synced.seal("mon")
    assert synced.sync().returncode == 0
    synced.age_waiting("atrium-mon.json", hours=20)
    done = synced.sync()
    assert done.returncode == 0, done.stderr
    assert synced.status()["error_code"] is None


def test_a_replaced_slot_starts_waiting_afresh(synced: SyncedRig) -> None:
    synced.seal("mon")
    assert synced.sync().returncode == 0
    synced.age_waiting("atrium-mon.json", hours=30)
    synced.seal("mon")  # next week's backup replaces the slot
    (synced.backups / "atrium-mon.json").write_text('{"format": 2, "next": 1}', encoding="utf-8")
    done = synced.sync()
    assert done.returncode == 0, done.stderr
    assert synced.status()["error_code"] is None


def test_an_upload_state_that_cannot_be_read_counts_as_waiting(synced: SyncedRig) -> None:
    synced.seal("mon")
    done = synced.sync(env={"FAKE_UPLOAD": "fail"})
    assert done.returncode == 0, done.stderr
    assert "could not read the iCloud Drive upload state" in done.stderr
    assert synced.status()["uploaded"] == 0
    synced.age_waiting("atrium-mon.json", hours=23)
    assert synced.sync(env={"FAKE_UPLOAD": "fail"}).returncode == 1
    assert synced.status()["error_code"] == "upload_stuck"


def test_another_sync_clients_folder_is_recorded_without_an_upload_check(
    synced: SyncedRig,
) -> None:
    synced.seal("mon")
    done = synced.sync(synced.cloud_storage)
    assert done.returncode == 0, done.stderr
    status = synced.status()
    assert status["kind"] == "synced" and status["uploaded"] is None
    assert status["waiting_upload"] is None and status["error_code"] is None
    assert synced.probed() == []


def test_only_sealed_archives_and_their_sidecars_go_to_a_synced_folder(synced: SyncedRig) -> None:
    synced.recipients()
    synced.seal("mon")
    _plaintext_and_temporaries(synced)
    done = synced.sync()
    assert done.returncode == 0, done.stderr
    assert sorted(str(p.relative_to(synced.icloud)) for p in synced.icloud.rglob("*")) == SEALED_MON


def test_a_plaintext_install_puts_nothing_in_a_synced_folder(synced: SyncedRig) -> None:
    (synced.backups / "atrium-mon.tar.gz").write_bytes(b"synthetic plaintext archive")
    done = synced.sync()
    assert done.returncode == 1
    assert "backups are not sealed" in done.stderr
    assert not synced.icloud.exists()
    assert synced.status()["error_code"] == "not_sealed" and synced.status()["kind"] == "icloud"


def test_a_plain_destination_is_not_an_off_site_copy(synced: SyncedRig, tmp_path: Path) -> None:
    synced.seal("mon")
    done = synced.sync(tmp_path / "second-disk" / "backups")
    assert done.returncode == 0, done.stderr
    assert "copied 2 of 2 archives" in done.stdout
    assert not (synced.backups / OFFSITE_STATUS_NAME).exists()
    assert synced.probed() == []


def test_a_synced_folder_and_a_remote_together_are_refused(synced: SyncedRig) -> None:
    synced.seal("mon")
    done = synced.sync(None, "--remote", REMOTE, "--rclone", str(synced.rclone))
    assert done.returncode == 1
    assert "already is the off-site copy" in done.stderr
    assert not synced.icloud.exists() and not synced.log.exists()


def _refusing_chmod(synced: SyncedRig) -> dict[str, str]:
    """PATH where chmod fails like it does on an iCloud Drive folder under launchd."""
    bin_dir = synced.root / "chmod-bin"
    bin_dir.mkdir()
    (bin_dir / "chmod").symlink_to(synced.rclone.parent / "chmod-refusing")
    return {"PATH": f"{bin_dir}:{synced.rclone.parent}:{os.environ['PATH']}"}


def test_an_owner_only_synced_folder_needs_no_chmod(synced: SyncedRig) -> None:
    synced.seal("mon")
    synced.icloud.mkdir(parents=True, mode=0o700)
    synced.icloud.chmod(0o700)
    done = synced.sync(env=_refusing_chmod(synced))
    assert done.returncode == 0, done.stderr
    assert synced.status()["error_code"] is None


def test_a_synced_folder_that_cannot_be_made_owner_only_is_a_failed_copy(
    synced: SyncedRig,
) -> None:
    synced.seal("mon")
    synced.icloud.mkdir(parents=True)
    synced.icloud.chmod(0o755)
    done = synced.sync(env=_refusing_chmod(synced))
    assert done.returncode == 1
    assert "failed: dest_failed" in done.stderr
    assert synced.status()["error_code"] == "dest_failed"
    assert not (synced.icloud / "atrium-mon.tar.gz.age").exists()


def test_a_failure_keeps_the_last_check_and_the_waiting_times(synced: SyncedRig) -> None:
    synced.seal("mon")
    assert synced.sync().returncode == 0
    good = synced.status()
    synced.icloud.chmod(0o755)
    assert synced.sync(env=_refusing_chmod(synced)).returncode == 1
    failed = synced.status()
    assert failed["last_checked_at"] == good["last_checked_at"]
    assert failed["waiting_upload"] == good["waiting_upload"] and failed["uploaded"] is None


def test_an_rclone_status_is_not_inherited_by_a_synced_folder(synced: SyncedRig) -> None:
    synced.seal("mon")
    assert synced.run().returncode == 0  # the rclone copy first
    for name in SEALED_MON:
        (synced.backups / name).unlink()
    synced.recipients()
    done = synced.sync()
    assert done.returncode == 1 and "no_sealed_backup" in done.stderr
    assert synced.status()["kind"] == "icloud" and synced.status()["last_checked_at"] is None


@pytest.mark.parametrize("setup", ["ok", "upload_stuck", "not_sealed", "dest_failed"])
def test_a_synced_status_never_names_a_path(synced: SyncedRig, tmp_path: Path, setup: str) -> None:
    env: dict[str, str] = {}
    if setup == "not_sealed":
        (synced.backups / "atrium-mon.tar.gz").write_bytes(b"synthetic plaintext archive")
    else:
        synced.seal("mon")
    if setup == "upload_stuck":
        assert synced.sync().returncode == 0
        synced.age_waiting("atrium-mon.json", hours=23)
    if setup == "dest_failed":
        synced.icloud.mkdir(parents=True)
        synced.icloud.chmod(0o755)
        env = _refusing_chmod(synced)
    done = synced.sync(env=env)
    assert done.returncode == (0 if setup == "ok" else 1)
    text = (synced.backups / OFFSITE_STATUS_NAME).read_text("utf-8")
    assert str(tmp_path) not in text and "/" not in text and "Mobile Documents" not in text


def test_a_synced_copy_is_skipped_while_a_backup_holds_the_lock(
    synced: SyncedRig, tmp_path: Path
) -> None:
    synced.seal("mon")
    script = _short_wait(synced, tmp_path, 1)
    holder = _hold_exclusive(synced.backups, 10)
    try:
        done = subprocess.run(
            ["bash", str(script), "--data", str(synced.data), "--dest", str(synced.icloud)],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "PATH": f"{synced.rclone.parent}:{os.environ['PATH']}"},
        )
    finally:
        holder.kill()
        holder.wait()
    assert done.returncode == 1
    assert "failed: locked" in done.stderr
    assert not synced.icloud.exists()
    assert synced.status()["error_code"] == "locked"
