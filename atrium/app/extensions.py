"""Checking extensions at start (ADR-017 addendum · #146) — what the core refuses, all at once.

`atrium.app.wiring.discover_extensions` finds them (the only reader of the entry point group);
`atrium.app.wiring.prepare` calls these checks and refuses to start with every reason when any
holds: a name taken twice or not usable; an `api` outside `EXTENSION_API_MIN..EXTENSION_API`; a
`requires_core` that does not hold this core; a config section, command or route that the core or
another extension already has; an extension type whose table is a core table or whose route is a
core path. Type names themselves (only reserved types nothing else defines) and duplicate type
tables or routes are the registry loader's checks. A `migrations_dir` that is missing or whose
files break the numbering rules is refused too (#147). Nothing here imports an extension.

Screens (#148): an extension route that is not a GET session route (`public` never — REQ-010) or
sits under a type's path; a template name or message key the core or another extension has; a menu
entry whose label, group or type is unknown, or that names both or neither of a path and a type.
Every contract field is loaded now, so no "not loaded" warning is left.
"""

import sqlite3
import tempfile
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from atrium.app.web.nav import SIDEBAR, NavGroup
from atrium.app.web.routes import Access, RouteSpec
from atrium.app.web.templates import TEMPLATES_DIR
from atrium.core.contracts.extension import (
    EXTENSION_API,
    EXTENSION_API_MIN,
    NAME,
    Extension,
    core_range_problem,
)
from atrium.core.i18n import DEFAULT_LOCALE, LOCALES, Catalog, CatalogError, flatten
from atrium.core.registry import TypeDef
from atrium.core.store.migrate import MigrationError, Namespace, discover, migrate

ROUTE_METHODS = frozenset({"GET"})  # what an extension route may answer (#148)
CORE_GROUPS = frozenset(node.key for node in SIDEBAR if isinstance(node, NavGroup))


class ExtensionError(ValueError):
    """Atrium refuses to start with these extensions. `problems` lists every reason."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__(
            "cannot start with these extensions:\n" + "\n".join(f"  - {p}" for p in problems)
        )


@dataclass(frozen=True, slots=True)
class CoreSurface:
    """The names the core already uses, which an extension must not take."""

    version: str
    sections: frozenset[str]
    commands: frozenset[str]
    routes: tuple[RouteSpec, ...]


def _taken(
    kind: str, owned: Iterable[tuple[str, str]], core: frozenset[str], problems: list[str]
) -> None:
    """`owned` = (extension, name) pairs: a name the core has, or two extensions have, clashes."""
    seen: dict[str, str] = {}
    for owner, name in owned:
        if name in core:
            problems.append(f"extension {owner!r}: {kind} {name!r} is the core's")
        elif name in seen:
            other = seen[name]
            problems.append(f"extension {owner!r}: {kind} {name!r} is also extension {other!r}'s")
        else:
            seen[name] = owner


def _identity(extensions: Sequence[Extension], version: str, problems: list[str]) -> None:
    seen: set[str] = set()
    for ext in extensions:
        if not NAME.fullmatch(ext.name):
            problems.append(f"extension {ext.name!r}: the name must match [a-z][a-z0-9_]*")
        elif ext.name in seen:
            problems.append(f"extension {ext.name!r}: two installed extensions have this name")
        seen.add(ext.name)
        if not EXTENSION_API_MIN <= ext.api <= EXTENSION_API:
            problems.append(
                f"extension {ext.label!r}: written for extension API {ext.api}; this core reads "
                f"{EXTENSION_API_MIN}..{EXTENSION_API}"
            )
        if ext.requires_core is not None:
            why = core_range_problem(ext.requires_core, version)
            if why is not None:
                problems.append(f"extension {ext.label!r}: {why}")


def extension_problems(extensions: Sequence[Extension], core: CoreSurface) -> list[str]:
    """Every reason to refuse these extensions that needs no type definitions loaded."""
    problems: list[str] = []
    _identity(extensions, core.version, problems)
    sections = [(e.name, s.name) for e in extensions for s in e.config_sections]
    _taken("config section", sections, core.sections, problems)
    commands = [(e.name, c.name) for e in extensions for c in e.commands]
    _taken("command", commands, core.commands, problems)
    paths = [(e.name, r.path) for e in extensions for r in e.routes]
    _taken("route", paths, frozenset(r.path for r in core.routes), problems)
    names = [(e.name, r.name) for e in extensions for r in e.routes]
    _taken("route name", names, frozenset(r.name for r in core.routes), problems)
    for ext in extensions:
        problems.extend(_route_form(ext))
    return problems


def _route_form(ext: Extension) -> list[str]:
    problems: list[str] = []
    for route in ext.routes:
        where = f"extension {ext.name!r}: route {route.path!r}"
        if route.access == Access.PUBLIC:
            problems.append(f"{where} asks for public access — only the core adds REQ-010 paths")
        elif route.access != Access.SESSION:
            problems.append(f"{where}: access {route.access!r} — extension routes are 'session'")
        if frozenset(route.methods) != ROUTE_METHODS:
            problems.append(f"{where}: only GET routes are taken from extensions")
        first = route.path.split("/")[1] if route.path.startswith("/") else ""
        if not first or first.startswith("{"):
            problems.append(f"{where}: must start with '/' and a fixed segment")
    return problems


def extension_spec(route_path: str, name: str) -> RouteSpec:
    """An extension route in the ledger: a GET session route (REQ-010 — never public)."""
    return RouteSpec(route_path, name, Access.SESSION, ROUTE_METHODS)


def route_type_problems(extensions: Sequence[Extension], type_routes: Iterable[str]) -> list[str]:
    """An extension route under a type's path (`/pages…`) would hide that type's screens."""
    taken = frozenset(type_routes)
    problems: list[str] = []
    for ext in extensions:
        for route in ext.routes:
            first = route.path.split("/")[1] if route.path.startswith("/") else ""
            if first in taken:
                where = f"extension {ext.name!r}: route {route.path!r}"
                problems.append(f"{where} is under the type route '/{first}'")
    return problems


def _template_names(folder: Path) -> frozenset[str]:
    return frozenset(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def template_problems(extensions: Sequence[Extension], core: Path = TEMPLATES_DIR) -> list[str]:
    """A template name the core or another extension has is refused (the core's would win)."""
    problems: list[str] = []
    owned: list[tuple[str, str]] = []
    for ext in extensions:
        if ext.templates_dir is None:
            continue
        if not ext.templates_dir.is_dir():
            problems.append(f"extension {ext.name!r}: templates_dir {ext.templates_dir} is missing")
            continue
        owned.extend((ext.name, name) for name in sorted(_template_names(ext.templates_dir)))
    _taken("template", owned, _template_names(core), problems)
    return problems


def _messages(ext: Extension, problems: list[str]) -> dict[str, dict[str, str]]:
    """Each `<locale>.toml` in the extension's `locales_dir` that is there (en is canonical)."""
    folder = ext.locales_dir
    if folder is None:
        return {}
    if not folder.is_dir():
        problems.append(f"extension {ext.name!r}: locales_dir {folder} is missing")
        return {}
    found: dict[str, dict[str, str]] = {}
    for locale in LOCALES:
        path = folder / f"{locale}.toml"
        if not path.is_file():
            continue
        try:
            found[locale] = flatten(tomllib.loads(path.read_text(encoding="utf-8")))
        except (tomllib.TOMLDecodeError, CatalogError) as exc:
            problems.append(f"extension {ext.name!r}: {path.name}: {exc}")
    return found


def merged_catalog(core: Catalog, extensions: Sequence[Extension]) -> tuple[Catalog, list[str]]:
    """The core's messages, then each extension's; a key the core or another extension has is
    refused (one problem per key, whatever the locale)."""
    problems: list[str] = []
    messages = {locale: dict(core.messages.get(locale, {})) for locale in LOCALES}
    core_keys = frozenset(k for locale in LOCALES for k in core.messages.get(locale, {}))
    owned: list[tuple[str, str]] = []
    for ext in extensions:
        found = _messages(ext, problems)
        owned.extend((ext.name, key) for key in sorted({k for m in found.values() for k in m}))
        for locale, texts in found.items():
            for key, text in texts.items():
                messages[locale].setdefault(key, text)
    _taken("message key", owned, core_keys, problems)
    return Catalog(messages), problems


def menu_problems(
    extensions: Sequence[Extension], types: Iterable[str] | None, catalog: Catalog
) -> list[str]:
    """Each entry opens a path or a defined type (not both), and its labels are in the catalog.
    `types` None (the registry did not load) skips the type check — its own problems say why."""
    problems: list[str] = []
    known = catalog.keys(DEFAULT_LOCALE)
    defined = None if types is None else frozenset(types)
    for ext in extensions:
        for item in ext.menu:
            where = f"extension {ext.name!r}: menu entry {item.label_key!r}"
            if bool(item.path) == (item.type_name is not None):
                problems.append(f"{where}: give a path or a type_name, not both or neither")
            if item.path and not item.path.startswith("/"):
                problems.append(f"{where}: path {item.path!r} must start with '/'")
            if item.type_name is not None and defined is not None and item.type_name not in defined:
                problems.append(f"{where}: type {item.type_name!r} is not defined")
            if item.label_key not in known:
                problems.append(f"{where}: the label is not in the en catalog")
            group = item.group
            if group and group not in CORE_GROUPS:
                if not NAME.fullmatch(group):
                    problems.append(f"{where}: group {group!r} must match [a-z][a-z0-9_]*")
                elif f"nav.group.{group}" not in known:
                    problems.append(f"{where}: group label 'nav.group.{group}' is not in en")
    return problems


def first_segments(routes: Iterable[RouteSpec]) -> frozenset[str]:
    """`docs` · `settings` · `login` … — the fixed first path segments of the core's routes."""
    segments = (spec.path.split("/")[1] for spec in routes)
    return frozenset(s for s in segments if s and "{" not in s)


def type_problems(
    added: Sequence[TypeDef], tables: frozenset[str], routes: tuple[RouteSpec, ...]
) -> list[str]:
    """Extension types must not use a core table or sit on a core path."""
    problems: list[str] = []
    fixed = first_segments(routes)
    for typedef in added:
        if typedef.table in tables:
            problems.append(f"type {typedef.name!r}: table {typedef.table!r} is a core table")
        if typedef.route in fixed:
            problems.append(f"type {typedef.name!r}: route '/{typedef.route}' is a core path")
    return problems


def core_tables() -> frozenset[str]:
    """Every table the core's migrations make — read from a scratch in-memory database."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    try:
        with tempfile.TemporaryDirectory() as scratch:  # a version-0 database takes no snapshot
            migrate(conn, Path(scratch))
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    finally:
        conn.close()
    return frozenset(str(row[0]) for row in rows)


def namespaces(extensions: Sequence[Extension]) -> tuple[Namespace, ...]:
    """The extensions' migrations (#147): one namespace per extension with a `migrations_dir`,
    named after the extension, in name order — the order they are applied in."""
    found = [Namespace(e.name, e.migrations_dir) for e in extensions if e.migrations_dir]
    return tuple(sorted(found, key=lambda space: space.name))


def migration_problems(extensions: Sequence[Extension]) -> list[str]:
    """A `migrations_dir` that is not a folder, or whose files break the numbering rules."""
    problems: list[str] = []
    for space in namespaces(extensions):
        if not space.directory.is_dir():
            problems.append(
                f"extension {space.name!r}: migrations_dir {space.directory} is missing"
            )
            continue
        try:
            discover(space.directory)
        except MigrationError as exc:
            problems.append(f"extension {space.name!r}: {exc}")
    return problems
