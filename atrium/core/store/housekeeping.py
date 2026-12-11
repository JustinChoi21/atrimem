"""Housekeeping — the one place old backups and expired auth rows are removed (ARCHITECTURE §5.2).

The structural-absence scan (ADR-004) allows file removal only here and in `purge.py`.
"""

import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from atrium.core.store.backup import (
    STAGING_PREFIX,
    WEEKDAY_SLOTS,
    archive_created_at,
    archive_path_in,
    backups_lock,
    matching_sidecar,
    sealed_path_in,
    sidecar_created_at,
    slot_created_at,
    slot_files,
)
from atrium.core.store.migrate import PRE_MIGRATION_PREFIX, snapshot_time

PRE_MIGRATION_KEEP = 3  # ARCHITECTURE §3 — keep the latest three pre-migration snapshots
# A backup's temporary folder (`backups/.backup-*`) holds a plaintext snapshot while it runs. One
# this old was left by a process that was killed — far past the `age` time limit (seal.py).
STALE_STAGING_AGE = timedelta(hours=6)
# Rehearsal folders an earlier version made inside backups/ (now in the system's temp folder).
LEGACY_REHEARSAL_PREFIX = ".restore-check-"


def _snapshot_age(path: Path) -> tuple[int, float] | None:
    """Sort key, oldest first: `pre-migration-<version>-<UTC time>` by its time; the older
    `pre-migration-<version>.sqlite` (before #147) by version, before every timed one."""
    taken = snapshot_time(path.name)
    if taken is not None:
        return 1, taken.timestamp()
    stem = path.name.removeprefix(PRE_MIGRATION_PREFIX).removesuffix(".sqlite")
    return (0, float(stem)) if stem.isdigit() else None


def prune_pre_migration_snapshots(backups_dir: Path, keep: int = PRE_MIGRATION_KEEP) -> list[Path]:
    """Remove all but the `keep` newest pre-migration snapshots (by the time in their names);
    return what was removed."""
    aged: list[tuple[tuple[int, float], Path]] = []
    for path in backups_dir.glob(f"{PRE_MIGRATION_PREFIX}*.sqlite"):
        age = _snapshot_age(path)
        if age is not None:
            aged.append((age, path))
    aged.sort(reverse=True)
    removed = [path for _, path in aged[keep:]]
    for path in removed:
        path.unlink()
    return removed


def _slot_age_key(backups_dir: Path, slot: str) -> datetime:
    made = slot_created_at(backups_dir, slot)
    if made is not None:
        return made
    newest = max(path.stat().st_mtime for path in slot_files(backups_dir, slot))
    return datetime.fromtimestamp(newest, UTC)


def prune_backup_archives(backups_dir: Path, keep: int) -> list[Path]:
    """Keep the `keep` newest weekday slots (`[backup] slots`); return the files removed.

    Seven slots rotate by themselves — each weekday overwrites its own files. With fewer slots the
    oldest weekday slots go — plaintext archive, sealed archive and sidecars together, under the
    `backups/` lock — so only the latest `keep` days stay (REQ-084). A slot's age is its sidecar or
    manifest time, else the newest file time.
    """
    present = [slot for slot in WEEKDAY_SLOTS if slot_files(backups_dir, slot)]
    present.sort(key=lambda slot: _slot_age_key(backups_dir, slot), reverse=True)
    with backups_lock(backups_dir):
        removed = [path for slot in present[keep:] for path in slot_files(backups_dir, slot)]
        for path in removed:
            path.unlink()
    return removed


def _newest_sealed(backups_dir: Path) -> datetime | None:
    made = [
        sidecar_created_at(match.body)
        for slot in WEEKDAY_SLOTS
        if (match := matching_sidecar(sealed_path_in(backups_dir, slot), check_hash=False))
    ]
    known = [moment for moment in made if moment is not None]
    return max(known) if known else None


def prune_plaintext_archives(backups_dir: Path) -> list[Path]:
    """Remove every plaintext slot archive older than the newest sealed one (ADR-020 ⑥).

    Called after each sealed backup, so a weekday the machine was off on does not keep its old
    plaintext archive. Returns what was removed.
    """
    newest = _newest_sealed(backups_dir)
    if newest is None:
        return []
    removed: list[Path] = []
    with backups_lock(backups_dir):
        for slot in WEEKDAY_SLOTS:
            plain = archive_path_in(backups_dir, slot)
            if not plain.is_file():
                continue
            made = archive_created_at(plain)
            if made is None or made < newest:
                plain.unlink()
                removed.append(plain)
    return removed


def prune_stale_staging(backups_dir: Path, now: datetime) -> list[Path]:
    """Remove temporary folders a killed backup or rehearsal left in backups/ (they may hold a
    plaintext snapshot); folders younger than `STALE_STAGING_AGE` may belong to a running one."""
    if not backups_dir.is_dir():
        return []
    cutoff = (now - STALE_STAGING_AGE).timestamp()
    prefixes = (STAGING_PREFIX, LEGACY_REHEARSAL_PREFIX)
    stale = [
        path
        for path in backups_dir.iterdir()
        if path.is_dir() and path.name.startswith(prefixes) and path.stat().st_mtime < cutoff
    ]
    for path in stale:
        shutil.rmtree(path)
    return stale


def prune_auth_rows(
    conn: sqlite3.Connection, idle_before: str, now: str, created_before: str | None = None
) -> int:
    """Remove sessions idle since `idle_before`, signed in at or before `created_before` (past the
    session lifetime — issue #199) or revoked, links used, replaced or expired, personal access
    tokens revoked or expired, and dead OAuth rows (ADR-006 ⑦).

    Times are the UTC `…Z` stamps the auth tables hold. Returns how many rows went.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        sessions = conn.execute(
            "DELETE FROM sessions WHERE revoked_at IS NOT NULL OR last_seen_at <= ? "
            "OR created_at <= ?",
            (idle_before, created_before or ""),
        ).rowcount
        links = conn.execute(
            "DELETE FROM invites WHERE used_at IS NOT NULL OR revoked_at IS NOT NULL "
            "OR expires_at <= ?",
            (now,),
        ).rowcount
        tokens = conn.execute(
            "DELETE FROM personal_tokens WHERE revoked_at IS NOT NULL OR expires_at <= ?",
            (now,),
        ).rowcount
        oauth = _prune_oauth_rows(conn, now)
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return sessions + links + tokens + oauth


_DEAD_GRANTS = (
    "SELECT id FROM oauth_grants WHERE revoked_at IS NOT NULL "
    "OR NOT EXISTS (SELECT 1 FROM oauth_tokens t WHERE t.grant_id = oauth_grants.id)"
)

UNUSED_CLIENT_AGE = "-1 day"  # SQLite date modifier: a client with no connection after a day goes
_UNUSED_CLIENTS = (
    "DELETE FROM oauth_clients "
    f"WHERE created_at <= strftime('%Y-%m-%dT%H:%M:%SZ', ?, '{UNUSED_CLIENT_AGE}') "
    + " ".join(
        f"AND NOT EXISTS (SELECT 1 FROM {table} t WHERE t.client_id = oauth_clients.client_id)"
        for table in ("oauth_grants", "oauth_codes", "oauth_requests")
    )
)


def _prune_oauth_rows(conn: sqlite3.Connection, now: str) -> int:
    """Decided or expired consent requests, expired codes, expired tokens and the tokens of revoked
    grants, then grants that are revoked or have no token left, then clients registered a day ago or
    more that nothing refers to any more (issue #32). A rotated refresh token stays until it
    expires, so a replay of it is still recognised (atrium/core/auth/oauth.py)."""
    statements = (
        ("DELETE FROM oauth_requests WHERE decided_at IS NOT NULL OR expires_at <= ?", (now,)),
        ("DELETE FROM oauth_codes WHERE expires_at <= ?", (now,)),
        ("DELETE FROM oauth_tokens WHERE expires_at <= ?", (now,)),
        (
            "DELETE FROM oauth_tokens WHERE grant_id IN "
            "(SELECT id FROM oauth_grants WHERE revoked_at IS NOT NULL)",
            (),
        ),
        (f"DELETE FROM oauth_codes WHERE grant_id IN ({_DEAD_GRANTS})", ()),
        (f"DELETE FROM oauth_grants WHERE id IN ({_DEAD_GRANTS})", ()),
        (_UNUSED_CLIENTS, (now,)),
    )
    return sum(conn.execute(sql, params).rowcount for sql, params in statements)


def prune_oauth_rows(conn: sqlite3.Connection, now: str) -> int:
    """The OAuth part of `prune_auth_rows`, for the running server: registration and `/authorize`
    need no sign-in, so their rows are swept while it runs, not only at start (issue #32)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        removed = _prune_oauth_rows(conn, now)
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return removed
