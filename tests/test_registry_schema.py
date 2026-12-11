"""Registry ↔ schema agreement (REQ-016): the migrated database matches every type definition."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from registry_samples import ORGANIZATION_SQL, ORGANIZATION_TOML, types_dir_with

from atrium.core.registry import load_registry, schema_mismatches
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import migrate

pytestmark = pytest.mark.integration


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_db(tmp_path / "atrium.sqlite")
    migrate(connection, tmp_path / "backups")
    yield connection
    connection.close()


def test_migrated_database_matches_the_registry(conn: sqlite3.Connection) -> None:
    assert schema_mismatches(conn, load_registry()) == []


def test_defined_type_without_a_table_is_reported(conn: sqlite3.Connection, tmp_path: Path) -> None:
    registry = load_registry(types_dir_with(tmp_path, organization=ORGANIZATION_TOML))
    assert schema_mismatches(conn, registry) == [
        "organizations: table missing for type organization"
    ]


def test_matching_synthetic_table_passes(conn: sqlite3.Connection, tmp_path: Path) -> None:
    conn.executescript(ORGANIZATION_SQL)
    registry = load_registry(types_dir_with(tmp_path, organization=ORGANIZATION_TOML))
    assert schema_mismatches(conn, registry) == []


def test_drift_in_columns_types_nulls_defaults_and_values_is_reported(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    drifted = (
        ORGANIZATION_SQL.replace("'prospect', 'client'", "'prospect', 'client', 'former'")
        .replace("headcount        INTEGER", "headcount        TEXT")
        .replace("name             TEXT NOT NULL,", "name             TEXT,")
        .replace("DEFAULT 'prospect'", "DEFAULT 'client'")
        .replace("owner            TEXT", "owner_id         TEXT")
    )
    conn.executescript(drifted)
    registry = load_registry(types_dir_with(tmp_path, organization=ORGANIZATION_TOML))
    problems = schema_mismatches(conn, registry)
    assert "organizations.owner: column missing" in problems
    assert "organizations.owner_id: column not in the registry" in problems
    assert "organizations.headcount: column type TEXT, expected INTEGER (int)" in problems
    assert "organizations.name: registry says NOT NULL, the table disagrees" in problems
    assert any(p.startswith("organizations.relationship: default 'client'") for p in problems)
    assert any(p.startswith("organizations.relationship: CHECK values") for p in problems)


def test_enum_value_added_only_to_the_registry_is_reported(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    widened = ORGANIZATION_TOML.replace(
        '["prospect", "client"]', '["prospect", "client", "vendor"]'
    )
    conn.executescript(ORGANIZATION_SQL)
    registry = load_registry(types_dir_with(tmp_path, organization=widened))
    assert any("CHECK values" in p for p in schema_mismatches(conn, registry))


def test_nullable_primary_key_is_reported(conn: sqlite3.Connection, tmp_path: Path) -> None:
    conn.executescript(
        ORGANIZATION_SQL.replace("id               TEXT PRIMARY KEY NOT NULL", "id TEXT")
    )
    registry = load_registry(types_dir_with(tmp_path, organization=ORGANIZATION_TOML))
    problems = schema_mismatches(conn, registry)
    assert "organizations.id: must be NOT NULL" in problems
    assert "organizations.id: must be the primary key" in problems
