"""Synthetic workspace for write-function tests — Person plus two synthetic types.

`organization` has an `owner` reference mirrored into `links` (`owned_by`), so the field ↔ relation
rule is exercised; `system` lets external references name a System. Both are test-only stand-ins
for the real definitions that later issues add. Every name and address here is synthetic.
"""

import itertools
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from registry_samples import types_dir_with

from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.registry import Registry, load_registry
from atrium.core.service import BootstrapMember, Service, bootstrap_members
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import migrate

ORGANIZATION_TOML = """
[type]
name = "organization"
prefix = "O"
table = "organizations"
route = "orgs"
title_field = "name"

[[fields]]
name = "name"
kind = "str"
required = true
max_length = 200

[[fields]]
name = "memo"
kind = "markdown"
max_length = 5000
default = ""

[[fields]]
name = "owner"
kind = "ref"
to = ["person"]
link = "owned_by"

[[relations]]
rel = "owned_by"
to = ["person"]

[search]
title = "name"
body = ["memo"]

[list]
columns = ["name"]
filters = ["owner"]
sort = "name"

[actions.list]
grade = "read"
[actions.get]
grade = "read"
[actions.search]
grade = "read"
[actions.create]
grade = "write"
[actions.update]
grade = "write"
[actions.retract]
grade = "human"
[actions.restore]
grade = "human"
role = "admin"
[actions.purge]
grade = "human"
role = "admin"
"""

SYSTEM_TOML = (
    ORGANIZATION_TOML.replace('name = "organization"', 'name = "system"')
    .replace('prefix = "O"', 'prefix = "S"')
    .replace('table = "organizations"', 'table = "systems"')
    .replace('route = "orgs"', 'route = "systems"')
)

_TABLE = """
CREATE TABLE {table} (
  id               TEXT PRIMARY KEY NOT NULL,
  ver              INTEGER NOT NULL,
  created_at       TEXT NOT NULL,
  created_by       TEXT NOT NULL,
  created_via      TEXT NOT NULL,
  updated_at       TEXT NOT NULL,
  retracted        INTEGER NOT NULL DEFAULT 0,
  retracted_reason TEXT,
  name             TEXT NOT NULL,
  memo             TEXT NOT NULL DEFAULT '',
  owner            TEXT
);
"""

ADMIN = "P-1"  # Alex Admin — bootstrap admin
MEMBER = "P-2"  # Bo Member — bootstrap member
ALL_TYPES = ("organization", "system")

BOOTSTRAP = (
    BootstrapMember("Alex Admin", "alex@example.com", "admin"),
    BootstrapMember("Bo Member", "bo@example.com", "member"),
)


def sample_registry(tmp_path: Path) -> Registry:
    return load_registry(
        types_dir_with(tmp_path, organization=ORGANIZATION_TOML, system=SYSTEM_TOML)
    )


class StepClock:
    """A clock that moves one minute per reading, so `updated_at` orders writes."""

    def __init__(self) -> None:
        self._ticks = itertools.count()

    def __call__(self) -> datetime:
        return datetime(2026, 11, 18, 9, 0, tzinfo=UTC) + timedelta(minutes=next(self._ticks))


def open_workspace(tmp_path: Path, any_thread: bool = False) -> sqlite3.Connection:
    """`any_thread` for a console test: the test client serves requests from another thread."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=any_thread)
    migrate(conn, tmp_path / "backups")
    conn.executescript(_TABLE.format(table="organizations") + _TABLE.format(table="systems"))
    return conn


def make_service(
    tmp_path: Path,
    enabled: tuple[str, ...] = ALL_TYPES,
    bootstrap: bool = True,
    any_thread: bool = False,
) -> Service:
    conn = open_workspace(tmp_path, any_thread)
    service = Service(conn, sample_registry(tmp_path), enabled, clock=StepClock())
    if bootstrap:
        bootstrap_members(service, BOOTSTRAP)
    return service


_cmd_numbers = itertools.count(1)


def command(
    action: str,
    actor: str = MEMBER,
    via: Via = Via.WEB,
    target: str | None = None,
    base_ver: int | None = None,
    cmd: str | None = None,
    client: str | None = None,
    args: Mapping[str, JsonValue] | None = None,
    **fields: JsonValue,
) -> Command:
    """A test command; `args` and keyword `fields` together become `Command.args`."""
    return Command(
        cmd=cmd or f"test-{next(_cmd_numbers)}",
        action=action,
        actor=actor,
        via=via,
        client=client,
        target=target,
        base_ver=base_ver,
        args={**(args or {}), **fields},
    )


def as_object(result: JsonValue) -> dict[str, Any]:
    """A read result that is a JSON object."""
    assert isinstance(result, dict)
    return result


def items(result: JsonValue) -> list[dict[str, Any]]:
    """The `items` of a paged read result."""
    found = as_object(result)["items"]
    assert isinstance(found, list)
    return found


def counts(service: Service) -> Mapping[str, int]:
    """Row counts of every table a write touches — equal before and after a refused command."""
    tables = ("commits", "commit_events", "persons", "organizations", "links", "external_refs")
    found = {t: service.conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}
    found["search"] = service.conn.execute("SELECT count(*) FROM search").fetchone()[0]
    found["id_counters"] = service.conn.execute(
        "SELECT coalesce(sum(last), 0) FROM id_counters"
    ).fetchone()[0]
    return found
