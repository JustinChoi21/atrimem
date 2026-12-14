"""Restore rehearsal (REQ-084 · ADR-016 ④) — `atrium restore-check [archive]`.

Restores a backup archive into a fresh folder and compares it with the live
data folder: schema version, every table's rows (an SQL dump digest) and every file under
`config/`, `secrets/` and `skins/`. Without an archive it takes a backup first. Any write between
the backup and the comparison shows up as a difference, so run it while the workspace is quiet.
The rehearsal folder is made in the system's temporary folder (0700) — never inside the data folder,
so a decrypted archive can never be swept up with `backups/` — and removed afterwards; nothing in
the live folder changes except the backup slot it writes. A sealed archive (ADR-020) needs the age
secret key for this (`--identity-stdin`).

`restore-check --sealed` needs no key: for every sealed slot (under a shared lock on `backups/`) it
checks the age header and that a sidecar matches the ciphertext's hash and size, names a slot
whose matching sidecar is still the pending `.json.next` (an interrupted backup), slots sealed to
other keys than `[backup] recipients` and plaintext archives still left, and says whether the
newest backup is fresh. It reads only.
"""

import hashlib
import sqlite3
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from atrium.core.contracts.datafolder import ARCHIVED_DIRS, DataFolder
from atrium.core.store.backup import (
    WEEKDAY_SLOTS,
    SidecarMatch,
    archive_path_in,
    backups_lock,
    matching_sidecar,
    read_sidecar,
    restore_archive,
    sealed_path_in,
    sidecar_candidates,
    sidecar_created_at,
)
from atrium.core.store.daily_backup import ONE_DAY, BackupPlan, latest_scheduled
from atrium.core.store.migrate import Namespace
from atrium.core.store.seal import is_sealed, recipient_fingerprint

REHEARSAL_PREFIX = ".restore-check-"
# Indexes, triggers and views: the dump lists them in the order `sqlite_master` holds them, which a
# backup (`VACUUM INTO`) may change — an index a later migration adds after a trigger is copied
# before it (#218). They are compared by their text, in any order.
_SCHEMA_OBJECTS = ("CREATE INDEX", "CREATE UNIQUE INDEX", "CREATE TRIGGER", "CREATE VIEW")
RESTORED_NAME = "restored"


@dataclass(frozen=True, slots=True)
class DatabaseDigest:
    schema_version: int
    row_counts: dict[str, int]
    dump_sha256: str


@dataclass(frozen=True, slots=True)
class Rehearsal:
    archive: Path
    backup_seconds: float | None  # None when an existing archive was given
    restore_seconds: float
    compare_seconds: float
    row_counts: dict[str, int]
    files: int
    differences: list[str]


def database_digest(db: Path) -> DatabaseDigest:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        counts = {t: int(conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]) for t in tables}
        digest = hashlib.sha256()
        schema: list[str] = []
        for line in conn.iterdump():
            if line.startswith(_SCHEMA_OBJECTS):
                schema.append(line)  # hashed last, by text: their order is not content
                continue
            digest.update(line.encode("utf-8"))
            digest.update(b"\n")
        for line in sorted(schema):
            digest.update(line.encode("utf-8"))
            digest.update(b"\n")
    finally:
        conn.close()
    return DatabaseDigest(version, counts, digest.hexdigest())


def archived_files(root: Path) -> dict[str, str]:
    """Relative path → SHA-256 of every file the archive carries besides the database."""
    found: dict[str, str] = {}
    for name in ARCHIVED_DIRS:
        base = root / name
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file():
                found[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def differences(source: DataFolder, restored: DataFolder) -> list[str]:
    """What the restored folder does not reproduce; empty when they match."""
    found: list[str] = []
    live, back = database_digest(source.db), database_digest(restored.db)
    if live.schema_version != back.schema_version:
        found.append(f"schema version {live.schema_version} != {back.schema_version}")
    for table in sorted(set(live.row_counts) | set(back.row_counts)):
        a, b = live.row_counts.get(table), back.row_counts.get(table)
        if a != b:
            found.append(f"table {table}: {a} rows live, {b} restored")
    if not found and live.dump_sha256 != back.dump_sha256:
        found.append("database content differs (same row counts)")
    live_files, back_files = archived_files(source.root), archived_files(restored.root)
    for rel in sorted(set(live_files) | set(back_files)):
        if live_files.get(rel) != back_files.get(rel):
            found.append(f"file {rel} differs")
    return found


def rehearse(
    source: DataFolder,
    archive: Path | None,
    now: datetime,
    take_backup: Callable[[], Path],
    identity: str | None = None,
    namespaces: Sequence[Namespace] = (),
) -> Rehearsal:
    """Back up (when no archive is given), restore into a scratch folder, compare, clean up.
    `namespaces` are the installed extensions' migrations: an archive newer than one is refused."""
    backup_seconds = None
    if archive is None:
        started = time.perf_counter()
        archive = take_backup()
        backup_seconds = time.perf_counter() - started
    with tempfile.TemporaryDirectory(prefix=REHEARSAL_PREFIX) as tmp:  # outside the data folder
        restored = DataFolder(Path(tmp) / RESTORED_NAME)
        started = time.perf_counter()
        restore_archive(archive, restored, now, identity=identity, namespaces=namespaces)
        restore_seconds = time.perf_counter() - started
        started = time.perf_counter()
        found = differences(source, restored)
        counts = database_digest(restored.db).row_counts
        files = len(archived_files(restored.root))
        compare_seconds = time.perf_counter() - started
    return Rehearsal(
        archive, backup_seconds, restore_seconds, compare_seconds, counts, files, found
    )


def report_lines(result: Rehearsal) -> list[str]:
    lines = [f"archive: {result.archive}"]
    if result.backup_seconds is not None:
        lines.append(f"backup: {result.backup_seconds:.2f}s")
    lines.append(f"restore into a fresh folder: {result.restore_seconds:.2f}s")
    lines.append(f"compare: {result.compare_seconds:.2f}s")
    rows = sum(result.row_counts.values())
    lines.append(f"restored {len(result.row_counts)} tables, {rows} rows, {result.files} files")
    if result.differences:
        lines.append("MISMATCH:")
        lines.extend(f"  - {item}" for item in result.differences)
    else:
        lines.append("match: database and files are identical")
    return lines


FRESH, DUE, STALE, NONE = "fresh", "due", "STALE", "none"


@dataclass(frozen=True, slots=True)
class SealedSlot:
    slot: str
    created_at: datetime | None
    size: int
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SealedCheck:
    slots: list[SealedSlot]
    newest: datetime | None
    freshness: str  # fresh: after the latest daily_at · due: one day older · STALE: older still
    plaintext: list[Path]

    @property
    def ok(self) -> bool:
        clean = all(not slot.problems for slot in self.slots)
        return bool(self.slots) and clean and self.freshness in (FRESH, DUE)


MISSING_SIDECAR = "sidecar missing or unreadable"
MISMATCHED_SIDECAR = (
    "no sidecar matches the sealed archive (hash or size differs) — it was changed after it was "
    "written; the next backup of this slot writes both again"
)
PENDING_SIDECAR = (
    "an interrupted backup left the matching sidecar as {name} — it is used; "
    "the next backup of this slot tidies it"
)
OTHER_KEYS = "sealed to other keys than [backup] recipients"


def _sidecar_findings(
    sealed: Path, match: SidecarMatch | None, result: "SealedSlot", recipients: Sequence[str]
) -> None:
    if not any(read_sidecar(path) is not None for path in sidecar_candidates(sealed)):
        result.problems.append(MISSING_SIDECAR)
        return
    if match is None:
        result.problems.append(MISMATCHED_SIDECAR)
        return
    if match.pending:
        result.warnings.append(PENDING_SIDECAR.format(name=match.path.name))
    if sidecar_created_at(match.body) is None:
        result.problems.append("sidecar has no time it was made")
    expected = sorted(recipient_fingerprint(r) for r in recipients)
    if recipients and match.body.get("recipients") != expected:
        result.warnings.append(OTHER_KEYS)


def check_sealed_slot(backups_dir: Path, slot: str, recipients: Sequence[str]) -> SealedSlot | None:
    """Check one slot's sealed archive without a key; None when the slot holds none."""
    sealed = sealed_path_in(backups_dir, slot)
    with backups_lock(backups_dir, shared=True):
        if not sealed.is_file():
            return None
        match = matching_sidecar(sealed, check_hash=True)
        made = sidecar_created_at(match.body) if match is not None else None
        result = SealedSlot(slot, made, sealed.stat().st_size)
        if not is_sealed(sealed):
            result.problems.append("not an age file (header age-encryption.org/v1 missing)")
        _sidecar_findings(sealed, match, result, recipients)
    return result


def _freshness(newest: datetime | None, plan: BackupPlan, now: datetime) -> str:
    if newest is None:
        return NONE
    scheduled = latest_scheduled(now, plan)
    if newest >= scheduled:
        return FRESH
    return DUE if newest >= scheduled - ONE_DAY else STALE


def check_sealed(backups_dir: Path, plan: BackupPlan, now: datetime) -> SealedCheck:
    """`restore-check --sealed` — every slot's sealed archive and how fresh the newest is."""
    found = [check_sealed_slot(backups_dir, slot, plan.recipients) for slot in WEEKDAY_SLOTS]
    slots = [slot for slot in found if slot is not None]
    made = [slot.created_at for slot in slots if slot.created_at is not None]
    newest = max(made) if made else None
    plaintext = [p for p in (archive_path_in(backups_dir, s) for s in WEEKDAY_SLOTS) if p.is_file()]
    return SealedCheck(slots, newest, _freshness(newest, plan, now), plaintext)


def sealed_report_lines(result: SealedCheck) -> list[str]:
    lines = [f"sealed slots: {len(result.slots)}"]
    for slot in result.slots:
        made = slot.created_at.isoformat() if slot.created_at else "unknown"
        state = "PROBLEM" if slot.problems else "ok"
        lines.append(f"  {slot.slot}: {state} — made {made}, {slot.size} bytes")
        lines.extend(f"    - {item}" for item in slot.problems)
        lines.extend(f"    ! {item}" for item in slot.warnings)
    newest = result.newest.isoformat() if result.newest else "none"
    lines.append(f"newest: {newest} ({result.freshness})")
    if result.plaintext:
        names = ", ".join(path.name for path in result.plaintext)
        lines.append(f"plaintext archives left (the next sealed backup removes them): {names}")
    lines.append("sealed check: ok" if result.ok else "sealed check: FAILED")
    return lines
