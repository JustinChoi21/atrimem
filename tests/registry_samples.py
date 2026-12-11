"""Synthetic type definitions for registry tests — a second type next to the real Person file."""

import shutil
from pathlib import Path

from atrium.core.registry import TYPES_DIR, Registry, load_registry

# A minimal Organization so relation panels, ref fields and schema drift have something to point at.
ORGANIZATION_TOML = """
[type]
name = "organization"
prefix = "O"
table = "organizations"
route = "orgs"
title_field = "name"
status_field = "relationship"

[[fields]]
name = "name"
kind = "str"
required = true
max_length = 200

[[fields]]
name = "relationship"
kind = "enum"
required = true
values = ["prospect", "client"]
default = "prospect"

[[fields]]
name = "founded_on"
kind = "date"

[[fields]]
name = "next_call_at"
kind = "datetime"

[[fields]]
name = "headcount"
kind = "int"

[[fields]]
name = "owner"
kind = "ref"
to = ["person"]

[search]
title = "name"
body = []

[list]
columns = ["name", "relationship"]
filters = ["relationship"]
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

ORGANIZATION_SQL = """
CREATE TABLE organizations (
  id               TEXT PRIMARY KEY NOT NULL,
  ver              INTEGER NOT NULL,
  created_at       TEXT NOT NULL,
  created_by       TEXT NOT NULL,
  created_via      TEXT NOT NULL,
  updated_at       TEXT NOT NULL,
  retracted        INTEGER NOT NULL DEFAULT 0,
  retracted_reason TEXT,
  name             TEXT NOT NULL,
  relationship     TEXT NOT NULL DEFAULT 'prospect' CHECK (relationship IN ('prospect', 'client')),
  founded_on       TEXT,
  next_call_at     TEXT,
  headcount        INTEGER,
  owner            TEXT
);
"""


def types_dir_with(tmp_path: Path, **extra: str) -> Path:
    """A copy of the real type folder plus extra `<name>.toml` files."""
    directory = tmp_path / "types"
    shutil.copytree(TYPES_DIR, directory)
    for name, text in extra.items():
        (directory / f"{name}.toml").write_text(text, encoding="utf-8")
    return directory


def registry_with_organization(tmp_path: Path) -> Registry:
    return load_registry(types_dir_with(tmp_path, organization=ORGANIZATION_TOML))
