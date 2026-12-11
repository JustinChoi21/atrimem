"""The extension contract (ADR-017 ⑥ · addendum 2026-11-27) — stdlib only.

An extension is a separate package that adds types, config sections, commands, migrations,
templates, messages, menus and routes without editing core files. It names an `Extension` in the
entry point group `atrium.extensions`; `atrium.app.wiring.discover_extensions` is the only place
that reads that group. The value is an `Extension`, or a callable with no arguments returning one.

Every field may be left empty. At start the core refuses — with every reason at once, never by
switching the extension off silently — an extension whose `api` is outside
`EXTENSION_API_MIN..EXTENSION_API`, whose `requires_core` does not hold the running core, whose name
is taken, or whose types, tables, routes, config sections or commands clash with the core's or
another extension's.

API policy: adding a field raises `EXTENSION_API`; removing a field or changing what one means
raises `EXTENSION_API_MIN` as well (so older extensions are refused instead of misread).

`migrations_dir` (#147) holds `NNNN_<slug>.sql` files numbered from 0001 without gaps, like the
core's. They are counted under the extension's name in `schema_versions` and applied after the
core's, extensions in name order, each file in one transaction with its version row — so a file
must not open or end a transaction itself, and touches only the extension's own tables. A database
whose namespace is newer than the files refuses the start and a restore.

Screens (#148): `templates_dir` and `locales_dir` are read after the core's — a template name or a
message key the core or another extension already has is refused. `menu` entries join the sidebar
and show only when their path has a screen; `routes` join the route ledger (REQ-010) behind sign-in
and are GET only. Each `endpoint` gets a `RouteRequest` — the viewer, the request's values, reads
through the service as the viewer and the shell's render — and returns what one of its `render` ·
`redirect` · `not_found` gave. Every field is loaded now.
"""

import argparse
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from atrium.core.contracts.datafolder import DataFolder

EXTENSION_GROUP = "atrium.extensions"  # the entry point group extensions register under
EXTENSION_API = 1  # the contract version this core speaks — raised when a field is added
EXTENSION_API_MIN = 1  # the oldest contract it still reads — raised when a field goes or changes
NAME = re.compile(r"[a-z][a-z0-9_]*")
# `requires_core` — only this form: ">=X.Y,<X.Z" (lower bound inclusive, upper bound exclusive).
_CORE_RANGE = re.compile(r">=(\d+)\.(\d+),<(\d+)\.(\d+)")
_VERSION = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


@dataclass(frozen=True, slots=True)
class ConfigSection:
    """A `[name]` table in `config/atrium.toml` that the extension owns.

    `parse` gets the table as written (`{}` when absent) and returns the value kept in
    `AtriumConfig.extensions[name]`. It raises `ValueError` when the table is wrong; each line of
    the message becomes one config problem (`name: <line>`), listed with the core's own.
    """

    name: str
    parse: Callable[[Mapping[str, object]], object]


@dataclass(frozen=True, slots=True)
class CommandContext:
    """What an extension command runs with: the data folder, its parsed arguments, and every
    extension config section's value (`AtriumConfig.extensions`)."""

    folder: DataFolder
    args: argparse.Namespace
    settings: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class Command:
    """An `atrium <name>` subcommand, appended after the core's. `add_arguments` fills its parser;
    `run` returns the exit code (None means 0). The config is read — and must be valid — first."""

    name: str
    add_arguments: Callable[[argparse.ArgumentParser], None]
    run: Callable[[CommandContext], int | None]
    help: str = ""


@dataclass(frozen=True, slots=True)
class MenuItem:
    """A sidebar entry (#148): the catalog key of its label, and what it opens — a fixed `path`, or
    the route of `type_name` while that type is switched on (then `path` stays empty). It shows
    only when that path has a screen, and to admins only when `admin_only`. `group` is a core group
    (`work` · `knowledge` · `settings`) to join at its end, or a new group (`[a-z][a-z0-9_]*`, its
    label the catalog key `nav.group.<group>`) placed after the core's content groups; empty makes
    a row of its own there."""

    label_key: str
    path: str = ""
    group: str = ""
    type_name: str | None = None
    admin_only: bool = False


class RouteRequest(Protocol):
    """What an extension route's `endpoint` gets (#148) — a narrow view of one signed-in request.

    `read` runs a read action of the catalog as the viewer (as the console does); a refusal ends
    the request with 404. `render` draws `template` inside the console shell with `context`."""

    @property
    def viewer_id(self) -> str: ...

    @property
    def viewer_is_admin(self) -> bool: ...

    @property
    def locale(self) -> str: ...

    @property
    def path_params(self) -> Mapping[str, str]: ...

    @property
    def query(self) -> Mapping[str, str]: ...

    def read(self, action: str, args: Mapping[str, object] | None = None) -> object: ...

    def render(self, template: str, **context: object) -> object: ...

    def redirect(self, path: str) -> object: ...

    def not_found(self) -> object: ...


@dataclass(frozen=True, slots=True)
class Route:
    """A console route (#148). `name` and `path` must not clash with the core's ledger (REQ-010), a
    type's path or another extension's route. `access` is `session` (sign-in); `public` is refused
    — only the core adds REQ-010 public paths. Only GET routes are taken for now."""

    path: str
    name: str
    endpoint: Callable[[RouteRequest], object]
    methods: frozenset[str] = frozenset({"GET"})
    access: str = "session"


@dataclass(frozen=True, slots=True)
class Extension:
    name: str = ""  # `[a-z][a-z0-9_]*`; empty takes the entry point's name
    version: str = ""  # the extension's own version, shown in messages
    api: int = EXTENSION_API  # the contract version it was written for
    requires_core: str | None = None  # ">=0.1,<0.2" — None accepts any core
    types_dir: Path | None = None  # `<type>.toml` files — reserved types the core does not define
    migrations_dir: Path | None = None  # namespaced migrations (#147)
    templates_dir: Path | None = None  # screen templates, after the core's (#148)
    locales_dir: Path | None = None  # `<locale>.toml` message catalogs, after the core's (#148)
    config_sections: tuple[ConfigSection, ...] = ()
    commands: tuple[Command, ...] = ()
    menu: tuple[MenuItem, ...] = ()  # sidebar entries (#148)
    routes: tuple[Route, ...] = ()  # console routes behind sign-in (#148)

    @property
    def label(self) -> str:
        """`name` or `name version` — how messages name it."""
        return f"{self.name} {self.version}" if self.version else self.name


def version_tuple(version: str) -> tuple[int, int, int] | None:
    """`0.1.0` → (0, 1, 0); `0.1` → (0, 1, 0); None when it does not start with numbers."""
    found = _VERSION.match(version)
    if found is None:
        return None
    major, minor, patch = found.groups()
    return int(major), int(minor), int(patch or 0)


def core_range(spec: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """`">=0.1,<0.2"` → ((0, 1), (0, 2)); None when the string is not in that one form."""
    found = _CORE_RANGE.fullmatch(spec.replace(" ", ""))
    if found is None:
        return None
    low_major, low_minor, high_major, high_minor = (int(part) for part in found.groups())
    return (low_major, low_minor), (high_major, high_minor)


def core_range_problem(spec: str, core_version: str) -> str | None:
    """Why `requires_core` refuses `core_version` — None when the core is in range."""
    bounds = core_range(spec)
    if bounds is None:
        return f"requires_core {spec!r} must be written as '>=X.Y,<X.Z'"
    if bounds[0] >= bounds[1]:
        return f"requires_core {spec!r} is an empty range"
    running = version_tuple(core_version)
    if running is None:
        return f"requires_core {spec!r} cannot be checked: the core version is {core_version!r}"
    if not bounds[0] <= running[:2] < bounds[1]:
        return f"requires_core {spec!r} does not include this core ({core_version})"
    return None
