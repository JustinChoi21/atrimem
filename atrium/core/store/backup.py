"""Backup archives and restore (ADR-002 ⑤ · ADR-017 ② · ADR-020 · REQ-084).

An archive is one `.tar.gz` holding a `VACUUM INTO` snapshot of the database, the config package,
the secrets and the installed skins, plus a small manifest. Restoring copies the snapshot into the
target database through SQLite's backup API, so a live WAL database is replaced consistently.

With `[backup] recipients` the archive is sealed (ADR-020): the tarball is streamed through `age`
(`atrium/core/store/seal.py`) into `atrium-<slot>.tar.gz.age`, so no plaintext archive is ever
written, and a plaintext sidecar `atrium-<slot>.json` records when it was made and the hashes. Slot
times are read from the sidecar, or from the manifest inside a plaintext archive.

A sealed slot is replaced in three renames — the new sidecar to `atrium-<slot>.json.next`, the
archive, then the sidecar into place — so an interrupted backup always leaves one sidecar that
matches the archive; readers take the one whose recorded size (and, to restore, hash) matches.
Writes to the slots hold a lock on the `backups/` folder itself so two backups never interleave.
Restores and rehearsals unpack in the system's temporary folder, never inside the data folder.

Extensions (ADR-017 ⑥ · #147): the manifest and the sidecar list `extensions: [{name, version,
schema}]` — every installed extension and every schema namespace the database records, with the
extension's version (null when it is not installed) and its namespace version (0 without one).
`format` is unchanged, so an older archive without the key reads as "no extensions". A restore is
refused when the archive's database holds a namespace newer than the installed extension; a
namespace no installed extension owns is restored as it is — tables and rows kept, the type not
shown — with a warning.
"""

import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import IO
from zoneinfo import ZoneInfo

from atrium.core.contracts.datafolder import (
    ARCHIVED_DIRS,
    DB_NAME,
    SECRET_FILE_MODE,
    SECRETS_DIR,
    SECRETS_DIR_MODE,
    DataFolder,
)
from atrium.core.store import seal
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import (
    Namespace,
    check_namespaces,
    ensure_not_newer,
    namespace_versions,
    schema_version,
)
from atrium.core.store.snapshot import snapshot

ARCHIVE_FORMAT = 1
SIDECAR_FORMAT = 2
MANIFEST_NAME = "manifest.json"
ARCHIVE_PREFIX = "atrium-"
ARCHIVE_SUFFIX = ".tar.gz"
SEALED_SUFFIX = ARCHIVE_SUFFIX + ".age"
SIDECAR_SUFFIX = ".json"
PENDING_SUFFIX = ".next"  # a sidecar written ahead of its archive (see the module docstring)
UNSEALED_NAME = "unsealed.tar.gz"  # the decrypted archive inside a restore's temporary folder
EXTRACTED_NAME = "extracted"  # the archive's members, next to it in that folder
HASH_CHUNK = 1 << 20
PRE_RESTORE_PREFIX = "pre-restore-"
STAGING_PREFIX = ".backup-"  # a backup's temporary folder inside backups/ (holds the snapshot)
RESTORE_PREFIX = ".restore-"  # a restore's temporary folder, in the system's temporary folder
# Archive slots are weekday names in the company time zone, Monday first (REQ-084).
WEEKDAY_SLOTS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_ALLOWED_TOP = frozenset({MANIFEST_NAME, DB_NAME, *ARCHIVED_DIRS})


PLAINTEXT_REFUSED = (
    "{name} is not encrypted, but this install seals its backups ([backup] recipients) — "
    "restore a sealed archive, or pass --allow-plaintext if you made this one yourself"
)


class BackupError(RuntimeError):
    """A backup could not be made or an archive could not be restored. The message says why."""


@dataclass(frozen=True, slots=True)
class ArchivedExtension:
    """One `extensions` entry of a manifest or sidecar."""

    name: str
    version: str | None  # the extension's version when the backup was made; None: not installed
    schema: int  # its namespace version in the database; 0 when it has no migrations

    def as_json(self) -> dict[str, object]:
        return {"name": self.name, "version": self.version, "schema": self.schema}


@dataclass(frozen=True, slots=True)
class RestoreResult:
    schema_version: int
    created_at: str
    pre_restore_snapshot: Path | None
    extensions: tuple[ArchivedExtension, ...] = ()  # from the manifest; () for an older archive
    warnings: tuple[str, ...] = ()  # namespaces in the archive that no installed extension owns


def archive_path_in(backups_dir: Path, slot: str) -> Path:
    return backups_dir / f"{ARCHIVE_PREFIX}{slot}{ARCHIVE_SUFFIX}"


def sealed_path_in(backups_dir: Path, slot: str) -> Path:
    return backups_dir / f"{ARCHIVE_PREFIX}{slot}{SEALED_SUFFIX}"


def sidecar_path_in(backups_dir: Path, slot: str) -> Path:
    return backups_dir / f"{ARCHIVE_PREFIX}{slot}{SIDECAR_SUFFIX}"


def pending_path_for(sidecar: Path) -> Path:
    return sidecar.with_name(sidecar.name + PENDING_SUFFIX)


def slot_files(backups_dir: Path, slot: str) -> list[Path]:
    """The files of `slot` that exist: plaintext archive, sealed archive, sidecar(s)."""
    sidecar = sidecar_path_in(backups_dir, slot)
    paths = (archive_path_in(backups_dir, slot), sealed_path_in(backups_dir, slot), sidecar)
    return [p for p in (*paths, pending_path_for(sidecar)) if p.is_file()]


@contextmanager
def backups_lock(backups_dir: Path, *, shared: bool = False) -> Iterator[None]:
    """Hold the lock on `backups/` itself (no lock file): exclusive to write or remove slot files —
    `backup`, the schedule and `restore-check` never interleave — shared to read them."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(backups_dir, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing releases the lock


def archive_path(folder: DataFolder, slot: str) -> Path:
    """`backups/atrium-<slot>.tar.gz` — slots are weekday names, so seven files rotate."""
    return archive_path_in(folder.backups_dir, slot)


def sidecar_for(archive: Path) -> Path | None:
    """`atrium-<slot>.json` next to a sealed `atrium-<slot>.tar.gz.age`; None for other names."""
    if not archive.name.endswith(SEALED_SUFFIX):
        return None
    return archive.with_name(archive.name.removesuffix(SEALED_SUFFIX) + SIDECAR_SUFFIX)


def slot_for(moment: datetime, timezone: str) -> str:
    """The weekday slot `moment` falls on in `timezone` (an IANA name the config validated)."""
    return WEEKDAY_SLOTS[moment.astimezone(ZoneInfo(timezone)).weekday()]


def _aware(created: object) -> datetime | None:
    try:
        made = datetime.fromisoformat(created) if isinstance(created, str) else None
    except ValueError:
        return None
    return made if made is not None and made.tzinfo is not None else None


def archive_created_at(archive: Path) -> datetime | None:
    """When a plaintext archive was made, from its manifest; None when it cannot be read."""
    try:
        with tarfile.open(archive, "r:gz") as tar:
            member = tar.extractfile(MANIFEST_NAME)
            manifest = json.loads(member.read()) if member is not None else None
    except (OSError, KeyError, ValueError, tarfile.TarError):
        return None
    return _aware(manifest.get("created_at") if isinstance(manifest, dict) else None)


def read_sidecar(path: Path) -> dict[str, object] | None:
    """The sidecar of a sealed archive (format 2); None when missing or unreadable."""
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict) or body.get("format") != SIDECAR_FORMAT:
        return None
    return body


def sidecar_created_at(body: dict[str, object] | None) -> datetime | None:
    return _aware(body.get("created_at")) if body is not None else None


@dataclass(frozen=True, slots=True)
class SidecarMatch:
    """The sidecar that describes a sealed archive, and whether it is the pending one."""

    body: dict[str, object]
    path: Path

    @property
    def pending(self) -> bool:
        return self.path.name.endswith(PENDING_SUFFIX)


def sidecar_candidates(archive: Path) -> list[Path]:
    """`atrium-<slot>.json` and `.json.next` beside a sealed archive that exist."""
    sidecar = sidecar_for(archive)
    if sidecar is None:
        return []
    return [p for p in (sidecar, pending_path_for(sidecar)) if p.is_file()]


def _recorded(body: dict[str, object], key: str) -> tuple[object, object]:
    part = body.get(key)
    return (part.get("sha256"), part.get("size")) if isinstance(part, dict) else (None, None)


def matching_sidecar(archive: Path, *, check_hash: bool) -> SidecarMatch | None:
    """The sidecar whose archive name and size (and hash, with `check_hash`) match `archive`.

    When a pending `.json.next` is there too the hash always decides: two backups of unchanged
    data can have the same size, and only the hash tells which sidecar the archive belongs to.
    """
    if not archive.is_file():
        return None
    candidates = sidecar_candidates(archive)
    size = archive.stat().st_size
    by_hash = check_hash or len(candidates) > 1
    sha = file_digest(archive)[0] if by_hash else None
    for path in candidates:
        body = read_sidecar(path)
        if body is None or body.get("archive") != archive.name:
            continue
        recorded_sha, recorded_size = _recorded(body, "sealed")
        if recorded_size == size and (sha is None or recorded_sha == sha):
            return SidecarMatch(body, path)
    return None


def slot_created_at(backups_dir: Path, slot: str) -> datetime | None:
    """When `slot` was last written: the newer of its matching sidecar and plaintext manifest.

    A sealed archive with no sidecar of its size counts as unknown, so the slot is backed up again.
    """
    match = matching_sidecar(sealed_path_in(backups_dir, slot), check_hash=False)
    plain = archive_path_in(backups_dir, slot)
    made = [
        sidecar_created_at(match.body) if match is not None else None,
        archive_created_at(plain) if plain.is_file() else None,
    ]
    known = [moment for moment in made if moment is not None]
    return max(known) if known else None


def file_digest(path: Path) -> tuple[str, int]:
    """SHA-256 (hex) and size of a file."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


Installed = Sequence[tuple[str, str]]  # (name, version) of every installed extension


def archived_extensions(conn: sqlite3.Connection, installed: Installed) -> list[ArchivedExtension]:
    """Every installed extension and every namespace the database records, by name."""
    stored = namespace_versions(conn)
    versions: dict[str, str | None] = {name: None for name in stored}
    versions.update(dict(installed))
    return [ArchivedExtension(n, versions[n], stored.get(n, 0)) for n in sorted(versions)]


def read_extensions(body: dict[str, object], shown: str) -> tuple[ArchivedExtension, ...]:
    """The `extensions` of a manifest or sidecar — () when the key is absent (an older backup)."""
    entries = body.get("extensions", [])
    if not isinstance(entries, list):
        raise BackupError(f"{shown}: extensions must be a list")
    found = []
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else None
        version = entry.get("version") if isinstance(entry, dict) else None
        schema = entry.get("schema") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not isinstance(version, str | None):
            raise BackupError(f"{shown}: unreadable extensions entry {entry!r}")
        if not isinstance(schema, int) or isinstance(schema, bool) or schema < 0:
            raise BackupError(f"{shown}: unreadable extensions entry {entry!r}")
        found.append(ArchivedExtension(name, version, schema))
    return tuple(found)


def _manifest(conn: sqlite3.Connection, now: datetime, installed: Installed) -> bytes:
    body = {
        "format": ARCHIVE_FORMAT,
        "schema_version": schema_version(conn),
        "created_at": now.isoformat(),
        "extensions": [e.as_json() for e in archived_extensions(conn, installed)],
    }
    return json.dumps(body, indent=2).encode("utf-8")


class _HashingWriter:
    """Counts and hashes the plaintext on its way to `age`."""

    def __init__(self, sink: IO[bytes]) -> None:
        self.sink = sink
        self.digest = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
        self.digest.update(data)
        self.size += len(data)
        return self.sink.write(data)


def _add_members(tar: tarfile.TarFile, staging: Path, folder: DataFolder) -> None:
    tar.add(staging / MANIFEST_NAME, arcname=MANIFEST_NAME)
    tar.add(staging / DB_NAME, arcname=DB_NAME)
    for name in ARCHIVED_DIRS:
        if (folder.root / name).is_dir():
            tar.add(folder.root / name, arcname=name)


def _stage(
    conn: sqlite3.Connection, staging: Path, now: datetime, installed: Installed
) -> dict[str, object]:
    """Snapshot the database and write the manifest into `staging`; the manifest's body."""
    snapshot(conn, staging / DB_NAME)
    manifest = _manifest(conn, now, installed)
    (staging / MANIFEST_NAME).write_bytes(manifest)
    body = json.loads(manifest)
    assert isinstance(body, dict)
    return body


def _sidecar(
    manifest: dict[str, object],
    now: datetime,
    plain: _HashingWriter,
    sealed: Path,
    recipients: tuple[str, ...],
) -> bytes:
    sealed_sha, sealed_size = file_digest(sealed)
    body = {
        "format": SIDECAR_FORMAT,
        "created_at": now.isoformat(),
        "schema_version": manifest["schema_version"],
        "extensions": manifest["extensions"],
        "archive": sealed.name,
        "plaintext": {"sha256": plain.digest.hexdigest(), "size": plain.size},
        "sealed": {"sha256": sealed_sha, "size": sealed_size},
        "recipients": sorted(seal.recipient_fingerprint(r) for r in recipients),
    }
    return json.dumps(body, indent=2).encode("utf-8")


def _create_sealed(
    conn: sqlite3.Connection,
    folder: DataFolder,
    slot: str,
    now: datetime,
    recipients: tuple[str, ...],
    installed: Installed,
) -> Path:
    seal.age_program()  # fail before any snapshot is taken when age is missing
    dest = sealed_path_in(folder.backups_dir, slot)
    sidecar = sidecar_path_in(folder.backups_dir, slot)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with (
        backups_lock(folder.backups_dir),
        tempfile.TemporaryDirectory(prefix=STAGING_PREFIX, dir=dest.parent) as tmp,
    ):
        staging = Path(tmp)
        manifest = _stage(conn, staging, now, installed)
        staged, staged_sidecar = staging / dest.name, staging / sidecar.name
        with seal.sealed_writer(recipients, staged) as sink:
            plain = _HashingWriter(sink)
            with tarfile.open(fileobj=plain, mode="w|gz") as tar:  # type: ignore[call-overload]
                _add_members(tar, staging, folder)
        staged_sidecar.write_bytes(_sidecar(manifest, now, plain, staged, recipients))
        os.chmod(staged_sidecar, SECRET_FILE_MODE)
        os.replace(staged_sidecar, pending_path_for(sidecar))  # 1: the new sidecar, ahead
        os.replace(staged, dest)  # 2: the archive it describes
        os.replace(pending_path_for(sidecar), sidecar)  # 3: the sidecar into place
    return dest


def create_archive(
    conn: sqlite3.Connection,
    folder: DataFolder,
    slot: str,
    now: datetime,
    recipients: tuple[str, ...] = (),
    installed: Installed = (),
) -> Path:
    """Write the archive for `slot`, replacing the previous one in that slot.

    With `recipients` the archive is sealed to them and nothing unencrypted is left behind on any
    failure; without, it is the plaintext `.tar.gz` (development and synthetic installs).
    `installed` names the installed extensions and their versions for the manifest.
    """
    if recipients:
        return _create_sealed(conn, folder, slot, now, recipients, installed)
    dest = archive_path(folder, slot)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with (
        backups_lock(folder.backups_dir),
        tempfile.TemporaryDirectory(prefix=STAGING_PREFIX, dir=dest.parent) as tmp,
    ):
        staging = Path(tmp)
        _stage(conn, staging, now, installed)
        staged_archive = staging / dest.name
        with tarfile.open(staged_archive, "w:gz") as tar:
            _add_members(tar, staging, folder)
        os.chmod(staged_archive, SECRET_FILE_MODE)  # the archive carries secrets
        os.replace(staged_archive, dest)
    return dest


def _check_members(tar: tarfile.TarFile) -> None:
    for member in tar.getmembers():
        parts = PurePosixPath(member.name).parts
        if not parts or parts[0] not in _ALLOWED_TOP or ".." in parts:
            raise BackupError(f"unexpected entry in archive: {member.name!r}")
        if not (member.isfile() or member.isdir()):
            raise BackupError(f"archive entry is not a plain file or folder: {member.name!r}")


def _read_manifest(staging: Path) -> dict[str, object]:
    try:
        manifest = json.loads((staging / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError(f"archive has no readable {MANIFEST_NAME}: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != ARCHIVE_FORMAT:
        raise BackupError(f"unsupported archive format: {manifest!r}")
    if not (staging / DB_NAME).is_file():
        raise BackupError(f"archive has no {DB_NAME}")
    return manifest


def _check_snapshot(path: Path, namespaces: Sequence[Namespace]) -> tuple[int, tuple[str, ...]]:
    """Integrity, then the core and namespace versions (newer than the code → refused); the core
    version and a warning per namespace no installed extension owns."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise BackupError(f"database in archive failed the integrity check: {result}")
        version = ensure_not_newer(conn)
        _, warnings = check_namespaces(conn, namespaces)
        return version, warnings
    finally:
        conn.close()


def _secure_secrets(secrets_dir: Path) -> None:
    if not secrets_dir.is_dir():
        return
    os.chmod(secrets_dir, SECRETS_DIR_MODE)
    for path in secrets_dir.rglob("*"):
        os.chmod(path, SECRETS_DIR_MODE if path.is_dir() else SECRET_FILE_MODE)


def _copy_database(source: Path, folder: DataFolder, now: datetime) -> Path | None:
    """Copy the snapshot into the target database; snapshot the target first if it exists."""
    existed = folder.db.exists()
    target = open_db(folder.db)
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        taken = None
        if existed:
            stamp = now.strftime("%Y%m%dT%H%M%S")
            taken = snapshot(target, folder.backups_dir / f"{PRE_RESTORE_PREFIX}{stamp}.sqlite")
        src.backup(target)
        return taken
    finally:
        src.close()
        target.close()


SIDECAR_MISMATCH = (
    "no sidecar matches {name} (hash or size differs) — the archive was changed after it was "
    "written; move {sidecar} aside to restore it with age's own integrity check only"
)


def _unseal_into(archive: Path, staging: Path, identity: str | None) -> Path:
    """Decrypt a sealed archive into `staging` (0600), checking the sidecar when there is one."""
    if identity is None:
        raise BackupError(
            f"{archive.name} is encrypted — pass --identity-stdin and give the age secret key "
            "on standard input"
        )
    candidates = sidecar_candidates(archive)
    match = matching_sidecar(archive, check_hash=True) if candidates else None
    if candidates and match is None:
        names = " and ".join(p.name for p in candidates)
        raise BackupError(SIDECAR_MISMATCH.format(name=archive.name, sidecar=names))
    plain = staging / UNSEALED_NAME
    seal.unseal(archive, identity, plain)
    if match is not None and file_digest(plain) != _recorded(match.body, "plaintext"):
        raise BackupError(f"decrypted {archive.name} does not match its sidecar (hash or size)")
    return plain


def _extract(tarball: Path, staging: Path, shown: Path) -> None:
    try:
        with tarfile.open(tarball, "r:gz") as tar:
            _check_members(tar)
            tar.extractall(staging, filter="data")
    except (OSError, tarfile.TarError) as exc:
        raise BackupError(f"cannot read archive {shown}: {exc}") from exc


def restore_archive(
    archive: Path,
    folder: DataFolder,
    now: datetime,
    *,
    force: bool = False,
    identity: str | None = None,
    namespaces: Sequence[Namespace] = (),
    require_sealed: bool = False,
) -> RestoreResult:
    """Restore `archive` into `folder`. An existing database is replaced only with `force`.

    A sealed archive needs `identity` (the age secret key text); it is decrypted inside the
    restore's temporary folder — in the system's temporary folder, not the data folder (0700) —
    which is removed afterwards. `namespaces` are the installed extensions' migrations: a database
    newer than one of them is refused before anything is replaced (`SchemaTooNewError`).
    `require_sealed` (an install that seals its backups) refuses a plaintext archive before
    anything is read or replaced — someone who can write to the backup store but cannot decrypt
    it must not be able to plant an archive of their own.
    """
    if require_sealed and not seal.is_sealed(archive):
        raise BackupError(PLAINTEXT_REFUSED.format(name=archive.name))
    if folder.db.exists() and not force:
        raise BackupError(
            f"{folder.db} already exists — pass --force to replace it "
            "(a pre-restore snapshot is taken first)"
        )
    folder.root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=RESTORE_PREFIX) as tmp:
        work = Path(tmp)
        tarball = _unseal_into(archive, work, identity) if seal.is_sealed(archive) else archive
        staging = work / EXTRACTED_NAME
        staging.mkdir()
        _extract(tarball, staging, archive)
        manifest = _read_manifest(staging)
        extensions = read_extensions(manifest, MANIFEST_NAME)
        version, warnings = _check_snapshot(staging / DB_NAME, namespaces)
        taken = _copy_database(staging / DB_NAME, folder, now)
        for name in ARCHIVED_DIRS:
            if (staging / name).is_dir():
                shutil.copytree(staging / name, folder.root / name, dirs_exist_ok=True)
    _secure_secrets(folder.root / SECRETS_DIR)
    made = str(manifest.get("created_at", ""))
    return RestoreResult(version, made, taken, extensions, warnings)
