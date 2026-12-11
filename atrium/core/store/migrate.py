"""Schema migrations (ADR-002 ④ · ADR-017 ⑥ · REQ-013).

Migrations are `migrations/NNNN_<slug>.sql`, numbered from 0001 without gaps; the core's schema
version is `PRAGMA user_version`. An extension brings its own migrations folder with the same rules
and counts them under its name (its namespace) in `schema_versions` (0016 — #147). One run applies
the core's first, then each extension's in name order, every migration in its own transaction with
its version bump.

Before applying anything to a database that already has a schema, the runner takes one snapshot
for the whole run: `pre-migration-<core version>-<UTC time>.sqlite`, the core version being the one
before the run (the time keeps extension-only upgrades apart). A database newer than the code — the
core, or a namespace of an installed extension — is refused before anything is touched. A namespace
no installed extension owns is only warned about: its tables and rows stay as they are.
"""

import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from atrium.core.store.snapshot import snapshot

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_MIGRATION_NAME = re.compile(r"(?P<number>\d{4})_(?P<slug>[a-z0-9_]+)\.sql")
PRE_MIGRATION_PREFIX = "pre-migration-"
PRE_MIGRATION_SUFFIX = ".sqlite"
SNAPSHOT_TIME = "%Y%m%dT%H%M%S%fZ"  # UTC, to the microsecond: two runs never share a name
NAMESPACE_TABLE = "schema_versions"
UNKNOWN_NAMESPACE = (
    "schema namespace {name!r} (version {version}) belongs to no installed extension — its tables "
    "and rows are kept but not shown; installing the extension again shows them"
)


class MigrationError(RuntimeError):
    """The migration set or the database's schema version is not usable."""


class SchemaTooNewError(MigrationError):
    """The database was written by a newer Atrium or extension than this code (REQ-013)."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    path: Path


@dataclass(frozen=True, slots=True)
class Namespace:
    """An installed extension's migrations: its name and its folder of `NNNN_<slug>.sql`."""

    name: str
    directory: Path


@dataclass(frozen=True, slots=True)
class MigrationResult:
    from_version: int
    to_version: int
    snapshot: Path | None  # None when nothing was applied or the database was empty
    # namespace → (version before, version after) for every extension namespace that moved
    namespaces: Mapping[str, tuple[int, int]] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()  # namespaces in the database that no installed extension owns


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """Migrations in order. Their numbers must run 1, 2, 3, … without gaps or duplicates."""
    found: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        match = _MIGRATION_NAME.fullmatch(path.name)
        if match is None:
            raise MigrationError(f"migration file name must be NNNN_<slug>.sql: {path.name}")
        found.append(Migration(int(match["number"]), path))
    for expected, migration in enumerate(found, start=1):
        if migration.version != expected:
            raise MigrationError(
                f"migration numbers must run 1, 2, 3, … — expected {expected:04d}, "
                f"found {migration.path.name}"
            )
    return found


def schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def code_version(directory: Path = MIGRATIONS_DIR) -> int:
    """The schema version this code produces — the number of the last migration."""
    migrations = discover(directory)
    return migrations[-1].version if migrations else 0


def namespace_versions(conn: sqlite3.Connection) -> dict[str, int]:
    """Every extension namespace the database records; empty before 0016."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (NAMESPACE_TABLE,)
    ).fetchone()
    if exists is None:
        return {}
    rows = conn.execute(f"SELECT namespace, version FROM {NAMESPACE_TABLE} ORDER BY namespace")
    return {str(name): int(version) for name, version in rows}


def ensure_not_newer(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> int:
    """Return the database's version, or raise if it is newer than this code (REQ-013)."""
    current, latest = schema_version(conn), code_version(directory)
    if current > latest:
        raise SchemaTooNewError(
            f"database schema version {current} is newer than this Atrium (knows up to "
            f"{latest}). Refusing to start — run the newer version, or restore a backup."
        )
    return current


def check_namespaces(
    conn: sqlite3.Connection, namespaces: Sequence[Namespace]
) -> tuple[dict[str, int], tuple[str, ...]]:
    """The database's namespace versions and a warning per namespace no extension owns. Raises
    `SchemaTooNewError` naming every installed extension the database is newer than."""
    stored = namespace_versions(conn)
    newer = []
    for space in namespaces:
        have, knows = stored.get(space.name, 0), code_version(space.directory)
        if have > knows:
            newer.append(
                f"schema namespace {space.name!r} is at version {have}, newer than the installed "
                f"extension (knows up to {knows})"
            )
    if newer:
        raise SchemaTooNewError(
            "; ".join(newer) + ". Refusing — install the newer extension, or restore a backup."
        )
    owned = {space.name for space in namespaces}
    warnings = tuple(
        UNKNOWN_NAMESPACE.format(name=name, version=version)
        for name, version in stored.items()
        if name not in owned
    )
    return stored, warnings


def _run(conn: sqlite3.Connection, migration: Migration, bump: str) -> None:
    sql = migration.path.read_text(encoding="utf-8")
    script = f"BEGIN IMMEDIATE;\n{sql}\n{bump}\nCOMMIT;\n"
    try:
        conn.executescript(script)
    except sqlite3.Error as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise MigrationError(f"migration {migration.path.name} failed: {exc}") from exc


def _apply(conn: sqlite3.Connection, migration: Migration) -> None:
    _run(conn, migration, f"PRAGMA user_version = {migration.version};")


def _apply_extension(conn: sqlite3.Connection, name: str, migration: Migration) -> None:
    """One extension migration and its `schema_versions` row, in one transaction."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):  # the name goes into the SQL text below
        raise MigrationError(f"schema namespace {name!r} must match [a-z][a-z0-9_]*")
    bump = (
        f"INSERT INTO {NAMESPACE_TABLE} (namespace, version) VALUES ('{name}', "
        f"{migration.version}) ON CONFLICT (namespace) DO UPDATE SET version = excluded.version;"
    )
    try:
        _run(conn, migration, bump)
    except MigrationError as exc:
        raise MigrationError(f"extension {name!r}: {exc}") from exc


def snapshot_name(core_version: int, now: datetime) -> str:
    """`pre-migration-<core version>-<UTC time>.sqlite`."""
    stamp = now.astimezone(UTC).strftime(SNAPSHOT_TIME)
    return f"{PRE_MIGRATION_PREFIX}{core_version}-{stamp}{PRE_MIGRATION_SUFFIX}"


def snapshot_time(name: str) -> datetime | None:
    """When a snapshot named by `snapshot_name` was taken; None for other names (the older
    `pre-migration-<version>.sqlite` included)."""
    stem = name.removeprefix(PRE_MIGRATION_PREFIX).removesuffix(PRE_MIGRATION_SUFFIX)
    version, _, stamp = stem.partition("-")
    if not version.isdigit() or not stamp:
        return None
    try:
        return datetime.strptime(stamp, SNAPSHOT_TIME).replace(tzinfo=UTC)
    except ValueError:
        return None


def migrate(
    conn: sqlite3.Connection,
    backups_dir: Path,
    directory: Path = MIGRATIONS_DIR,
    namespaces: Sequence[Namespace] = (),
    now: datetime | None = None,
) -> MigrationResult:
    """Bring the database up to the code's schema version — the core's, then each namespace's.

    A database at core version 0 holds no schema yet, so it gets no snapshot. Each migration runs in
    its own transaction together with its version bump — a failure leaves the previous version.
    """
    current = ensure_not_newer(conn, directory)
    ordered = sorted(namespaces, key=lambda space: space.name)
    stored, warnings = check_namespaces(conn, ordered)
    core = [m for m in discover(directory) if m.version > current]
    extension = [
        (
            space.name,
            [m for m in discover(space.directory) if m.version > stored.get(space.name, 0)],
        )
        for space in ordered
    ]
    pending = [(name, todo) for name, todo in extension if todo]
    if not core and not pending:
        return MigrationResult(current, current, None, warnings=warnings)
    taken = None
    if current > 0:
        moment = datetime.now(UTC) if now is None else now
        taken = snapshot(conn, backups_dir / snapshot_name(current, moment))
    for migration in core:
        _apply(conn, migration)
    for name, todo in pending:
        for migration in todo:
            _apply_extension(conn, name, migration)
    moved = {name: (stored.get(name, 0), todo[-1].version) for name, todo in pending}
    return MigrationResult(current, schema_version(conn), taken, moved, warnings)
