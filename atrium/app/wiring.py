"""Single assembly point — the only module that composes core engines into runnable objects.

Engines in atrium/core/ receive their stores, clients and policies as constructor arguments; this
file is where real implementations (and third-party adapters) meet them. Tests assemble their own.

Console: config → registry → database (migrated, with a snapshot first — REQ-013) → service →
accounts (sign-in — ADR-006) → personal access tokens and OAuth grants → catalogs → MCP endpoint at
`/mcp` (when `[mcp] enabled` — ADR-010), with the SDK's OAuth endpoints and the consent screen when
`[mcp] oauth` is on too (ADR-006 ⑤) → common type screens over the service (I-06) → Starlette app
(ARCHITECTURE §2.1), with the checkout's `docs/` read only at `/docs` when `[docs] enabled` (issue
#49) — a wheel install has no `docs/`, so there `/docs` stays 404 and the reason is kept on
`Assembled.docs_problem` for `serve` to print as a warning (#145) — and `POST /capture` into the
inbox page when `[capture] inbox` is set (ADR-022) — and the read-only task feed at
`/feeds/<token>/tasks.ics` (ADR-023). The daily backup schedule (`[backup]` — REQ-084)
is built here too and runs while `atrium serve` does; with `[backup] recipients` set, start-up first
checks that `age` can seal to them. When it cannot, Atrium still starts — refusing would take the
wiki and MCP down without protecting anything — and the problem is kept on
`Assembled.backup_seal_problem` for `serve` to print as a warning; every backup keeps failing until
`age` works (ADR-020 ③ — never plaintext).

Extensions (ADR-017 addendum · #146): `discover_extensions` is the only reader of the entry point
group `atrium.extensions`; the CLI calls it, tests hand `prepare` a list instead. `prepare` checks
them against the core (`atrium/app/extensions.py`) and loads the registry over the core's types and
theirs, refusing to start with every reason at once. The start order is registry → config: the
config is read with the registry's `TypeCatalog` and the extensions' config sections
(`read_config`). With no extension, everything is as before.

Extension migrations (#147): `assemble` migrates the core and then each extension's namespace
(`Platform.namespaces`) with one snapshot for the run; a namespace in the database that no installed
extension owns is a start-up warning, one newer than its extension refuses the start. Backups list
the installed extensions (`backup_plan`).

Screens (#148): `prepare` also reads the extensions' message catalogs after the core's and checks
their templates, menu entries and routes; `extension_screens` hands the console their template
folders, the sidebar with their entries and their routes (merged into the ledger behind sign-in).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from importlib import metadata
from pathlib import Path
from zoneinfo import ZoneInfo

from atrium.app.backup_schedule import DailyBackups
from atrium.app.checkout import running_commit
from atrium.app.connections import Connections
from atrium.app.extensions import (
    CoreSurface,
    ExtensionError,
    core_tables,
    extension_problems,
    extension_spec,
    menu_problems,
    merged_catalog,
    migration_problems,
    namespaces,
    route_type_problems,
    template_problems,
    type_problems,
)
from atrium.app.mcp.server import SERVER_NAME as MCP_SERVER_NAME
from atrium.app.mcp.server import McpEndpoint, build_endpoint
from atrium.app.mcp.tools import MESSAGE_LOCALE, McpTools
from atrium.app.web.activity_pages import ActivityPages
from atrium.app.web.capture import CaptureDesk, CaptureSettings
from atrium.app.web.connection_pages import ConnectionPages
from atrium.app.web.docs import DocsLibrary
from atrium.app.web.entity_pages import EntityPages
from atrium.app.web.extension_pages import ExtensionScreens
from atrium.app.web.feed import FeedDesk, FeedSettings
from atrium.app.web.link_pages import LinkPages
from atrium.app.web.map_pages import MapPages
from atrium.app.web.nav import with_extension_items
from atrium.app.web.page_pages import PagePages
from atrium.app.web.routes import ROUTES
from atrium.app.web.security import DeviceMarks
from atrium.app.web.server import UNKNOWN_VERSION as UNKNOWN_VERSION  # `app_version()`'s fallback
from atrium.app.web.server import Console, ConsoleSettings
from atrium.app.web.sessions import SessionAuth
from atrium.app.web.system_pages import SystemStatus
from atrium.app.web.task_pages import TaskPages
from atrium.app.web.templates import Renderer
from atrium.app.web.today_pages import TodayPages
from atrium.app.web.viewer import Authenticator, nobody
from atrium.core.auth import SESSION_IDLE, SESSION_LIFETIME, Accounts, Member
from atrium.core.auth.oauth import OAuthGrants
from atrium.core.auth.personal import PersonalTokens
from atrium.core.auth.store import AuthStore, stamp
from atrium.core.config.loader import CORE_SECTIONS, load_config
from atrium.core.config.schema import AtriumConfig, ReviewConfig
from atrium.core.config.types import TypeCatalog
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.extension import EXTENSION_GROUP, Command, ConfigSection, Extension
from atrium.core.contracts.ids import Prefix
from atrium.core.contracts.records import JsonValue
from atrium.core.domain.references import REFERENCE_PREFIXES
from atrium.core.i18n import Catalog, load_catalog
from atrium.core.registry import TYPES_DIR, FieldKind, Registry, RegistryError, load_registry
from atrium.core.service import Service
from atrium.core.service.search_rebuild import rebuild_if_empty
from atrium.core.store.connection import open_db
from atrium.core.store.daily_backup import BackupPlan
from atrium.core.store.housekeeping import prune_auth_rows, prune_pre_migration_snapshots
from atrium.core.store.migrate import Namespace, migrate
from atrium.core.store.response_sizes import ResponseSizeLog
from atrium.core.store.seal import SealError, probe

# The distributions that can carry the app (#145): `atrimem` (the public name) or `atrium` (the
# code name). The first one installed wins — its metadata gives the version and the MCP server name.
PACKAGES = ("atrimem", "atrium")
# The checkout root — or, in a wheel install, the site-packages folder, which has no `docs/`.
REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_DIR = REPO_ROOT / "atrium"  # the package itself — the image build leaves BUILD_COMMIT here
LOCALES_DIR = Path(__file__).resolve().parent / "web" / "locales"
DOCS_DIR = REPO_ROOT / "docs"  # the server checkout's docs — shown only with `[docs] enabled`
PAGE_TYPE = "page"
PAGE_KIND = "kind"  # the page field `[review] skip_page_kinds` names values of (#155)
DOCS_MISSING = (
    "[docs] is enabled, but this install has no project docs (a wheel carries none) — "
    "/docs answers 404"
)
Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


def app_version(lookup: Callable[[str], str] = metadata.version) -> str:
    """The app version — the installed package's metadata (`project.version` of the wheel, or of
    the checkout that `uv sync` installs editable — #145); `unknown` when Atrium is not installed.
    The MCP server and `atrium --version` report it; `/healthz` does not (issue #32)."""
    for package in PACKAGES:
        try:
            return lookup(package)
        except metadata.PackageNotFoundError:
            continue
    return UNKNOWN_VERSION


def app_distribution(lookup: Callable[[str], str] = metadata.version) -> str:
    """The installed distribution's name (`atrimem` or `atrium`), which the MCP server reports as
    its `serverInfo.name`; the code name `atrium` when Atrium is not installed."""
    for package in PACKAGES:
        try:
            lookup(package)
        except metadata.PackageNotFoundError:
            continue
        return package
    return MCP_SERVER_NAME


def checkout_docs(root: Path) -> Path | None:
    """`root/docs` when `root` is a source checkout (it has `pyproject.toml` and `docs/`); None in
    a wheel install, where `root` is site-packages and no docs ship (#145)."""
    docs = root / "docs"
    return docs if (root / "pyproject.toml").is_file() and docs.is_dir() else None


def build_docs(config: AtriumConfig, root: Path) -> tuple[DocsLibrary | None, str | None]:
    """The docs library when `[docs] enabled` and the checkout has docs, and the start-up warning
    when it is enabled but there are none (a wheel install — #145)."""
    if not config.docs.enabled:
        return None, None
    docs = checkout_docs(root)
    return (None, DOCS_MISSING) if docs is None else (DocsLibrary(docs), None)


EntryPoints = Callable[..., Iterable[metadata.EntryPoint]]


def _extension_of(entry: metadata.EntryPoint, problems: list[str]) -> Extension | None:
    where = f"entry point {entry.name!r} ({entry.value})"
    try:
        found = entry.load()
        if callable(found) and not isinstance(found, Extension):
            found = found()
    except Exception as exc:  # an extension's import error must not hide the others' problems
        problems.append(f"{where}: cannot be loaded: {type(exc).__name__}: {exc}")
        return None
    if not isinstance(found, Extension):
        problems.append(f"{where}: gives {type(found).__name__}, not an atrium Extension")
        return None
    return found if found.name else replace(found, name=entry.name)


def discover_extensions(entry_points: EntryPoints = metadata.entry_points) -> tuple[Extension, ...]:
    """The installed extensions: every entry point in `atrium.extensions` — the only place that
    reads the group (a test keeps it so). Raises `ExtensionError` naming every one that cannot be
    loaded."""
    problems: list[str] = []
    entries = sorted(entry_points(group=EXTENSION_GROUP), key=lambda entry: entry.name)
    found = [_extension_of(entry, problems) for entry in entries]
    if problems:
        raise ExtensionError(problems)
    return tuple(ext for ext in found if ext is not None)


def page_kinds(registry: Registry) -> frozenset[str]:
    """The page type's `kind` values (`page.toml`) — none when the registry has no page type."""
    if PAGE_TYPE not in registry.names():
        return frozenset()
    fields = registry.get(PAGE_TYPE).fields
    return frozenset(value for spec in fields if spec.name == PAGE_KIND for value in spec.values)


def type_catalog(registry: Registry) -> TypeCatalog:
    """What `[types] enabled` may switch on, from the registry (#146): every defined type that is
    not always on; each needs the targets of its always-required `ref` fields. It carries the page
    kinds too, which `[review] skip_page_kinds` must name (#155)."""
    requires = {
        typedef.name: tuple(
            frozenset(spec.to)
            for spec in typedef.fields
            if spec.kind is FieldKind.REF and spec.required and spec.when is None
        )
        for typedef in registry.types
    }
    return TypeCatalog(
        defined=frozenset(registry.names()),
        always_on=frozenset(t.name for t in registry.types if t.always_on),
        requires={name: needs for name, needs in requires.items() if needs},
        page_kinds=page_kinds(registry),
    )


@dataclass(frozen=True, slots=True)
class Platform:
    """The core with the extensions it starts with: the registry over every types folder and the
    message catalog with theirs."""

    registry: Registry
    extensions: tuple[Extension, ...] = ()
    catalog: Catalog | None = None  # the core's messages and theirs (#148); None = the core's

    @property
    def types(self) -> TypeCatalog:
        return type_catalog(self.registry)

    @property
    def sections(self) -> tuple[ConfigSection, ...]:
        return tuple(section for ext in self.extensions for section in ext.config_sections)

    @property
    def commands(self) -> tuple[Command, ...]:
        return tuple(command for ext in self.extensions for command in ext.commands)

    @property
    def namespaces(self) -> tuple[Namespace, ...]:
        """The extensions' migrations, in the order they are applied (#147)."""
        return namespaces(self.extensions)


def prepare(
    extensions: Sequence[Extension] = (),
    core_commands: Iterable[str] = (),
    version: str | None = None,
) -> Platform:
    """Check `extensions` against the core (and `core_commands`, the CLI's own) and load the
    registry over the core's types and theirs. Raises `ExtensionError` with every reason — or, with
    no extension, `RegistryError` as before."""
    core = load_registry()
    found = tuple(extensions)
    if not found:
        return Platform(core)
    surface = CoreSurface(
        version=app_version() if version is None else version,
        sections=frozenset(CORE_SECTIONS),
        commands=frozenset(core_commands),
        routes=ROUTES,
    )
    problems = extension_problems(found, surface) + migration_problems(found)
    registry: Registry | None = None
    folders = [(ext.name, ext.types_dir) for ext in found if ext.types_dir is not None]
    try:
        registry = load_registry(TYPES_DIR, folders)
    except RegistryError as exc:
        problems.extend(exc.problems)
    types = None if registry is None else registry.names()  # unknown while it cannot load
    registry = registry or core
    added = [t for t in registry.types if t.name not in core.names()]
    if added:
        problems.extend(type_problems(added, core_tables(), ROUTES))
    catalog, catalog_problems = merged_catalog(load_catalog(LOCALES_DIR), found)
    problems.extend(catalog_problems)
    problems.extend(template_problems(found))
    problems.extend(menu_problems(found, types, catalog))
    problems.extend(route_type_problems(found, (t.route for t in registry.types)))
    if problems:
        raise ExtensionError(problems)
    return Platform(registry, found, catalog=catalog)


def extension_screens(platform: Platform) -> ExtensionScreens:
    """The extensions' template folders, sidebar entries and routes for the console (#148)."""
    found = platform.extensions
    return ExtensionScreens(
        templates=tuple(e.templates_dir for e in found if e.templates_dir is not None),
        sidebar=with_extension_items([item for e in found for item in e.menu]),
        routes=tuple(extension_spec(r.path, r.name) for e in found for r in e.routes),
        endpoints={r.name: r.endpoint for e in found for r in e.routes},
    )


def read_config(path: Path, platform: Platform) -> AtriumConfig:
    """The config, read after the registry: its types and the extensions' sections (#146)."""
    return load_config(path, platform.types, platform.sections)


def console_settings(
    config: AtriumConfig, registry: Registry, version: str, commit: str | None = None
) -> ConsoleSettings:
    active = registry.active(config.enabled_types)
    return ConsoleSettings(
        company_name=config.company.name,
        base_url=config.server.base_url,
        default_locale=config.company.default_locale,
        version=version,
        type_routes={t.name: f"/{t.route}" for t in active.types},
        theme=config.console.theme,
        commit=commit,
    )


def reference_paths(active: Registry) -> dict[str, str]:
    """`W` → `/pages` · `T` → `/tasks` for the switched-on types a body's references name (#66)."""
    on = {typedef.prefix: typedef.route for typedef in active.types}
    return {p: f"/{on[Prefix(p)]}" for p in REFERENCE_PREFIXES if Prefix(p) in on}


def build_console(
    settings: ConsoleSettings,
    catalog: Catalog,
    auth: Authenticator = nobody,
    accounts: Accounts | None = None,
    mcp: McpEndpoint | None = None,
    service: Service | None = None,
    week_starts_on: str = "monday",
    oauth: OAuthGrants | None = None,
    docs: DocsLibrary | None = None,
    system: SystemStatus | None = None,
    connections: Connections | None = None,
    capture: CaptureDesk | None = None,
    extensions: ExtensionScreens | None = None,
    review: ReviewConfig | None = None,
    timezone: str = "UTC",
    devices: DeviceMarks | None = None,
    feed: FeedDesk | None = None,
) -> Console:
    """The console; with `service`, every switched-on type gets its common screens (I-06),
    the change log gets Activity and Review (I-07), Tasks get their work-flow screens (I-10) and
    Pages, when switched on, get theirs (I-21). With `oauth`, the consent screen works (I-09).
    With `docs`, the project docs are shown read only (issue #49). With `system`, admins get
    Settings > System (#89). With `connections` (and `service`), Settings > Connections lists the
    AI connections and lets an admin turn their sensitive read switch (#124). With `capture`,
    `POST /capture` saves notes into the inbox page (ADR-022). With `extensions`, their templates,
    menu entries and routes join the console's (#148). `review` is `[review]`: the page kinds whose
    updates Review leaves out (#155). `timezone` is `[company] timezone`: where Today's "since
    yesterday" starts (#158). With `service`, the memory map is at `/map` (#163) and every external
    reference at `/links` (#221). With `devices`, a
    browser that has signed in carries a device mark the sign-in limit trusts (#199). With `feed`,
    `GET /feeds/<token>/tasks.ics` answers a `feed` token's calendar (ADR-023)."""
    screens = extensions or ExtensionScreens()
    if service is None:
        return Console(
            settings,
            Renderer(catalog, extra=screens.templates),
            auth,
            accounts,
            mcp,
            oauth=oauth,
            docs=docs,
            system=system,
            capture=capture,
            extensions=screens,
            devices=devices,
        )
    entities = EntityPages(service)
    activity = ActivityPages(service, entities, (review or ReviewConfig()).skip_page_kinds)
    tasks = TaskPages(service, entities, week_starts_on)
    wiki = PagePages(service, entities) if "page" in service.active.names() else None
    switches = None if connections is None else ConnectionPages(service, connections, entities)
    today = TodayPages(
        service, entities, tasks, activity, ZoneInfo(timezone), connections=switches is not None
    )
    return Console(
        settings,
        Renderer(
            catalog,
            reference_paths=reference_paths(service.active),
            home=service.home,
            extra=screens.templates,
        ),
        auth,
        accounts,
        mcp,
        entities,
        activity,
        tasks,
        wiki,
        oauth,
        docs,
        system,
        switches,
        capture,
        screens,
        today,
        MapPages(service, entities),
        devices,
        LinkPages(service, entities),
        feed,
    )


def build_capture(
    service: Service,
    tokens: PersonalTokens,
    catalog: Catalog,
    config: AtriumConfig,
    clock: Clock = utc_now,
) -> CaptureDesk | None:
    """`POST /capture` into `[capture] inbox` (ADR-022) — None (the endpoint answers 404) unset."""
    inbox = config.capture.inbox
    if inbox is None:
        return None
    settings = CaptureSettings(
        base_url=config.server.base_url,
        default_locale=config.company.default_locale,
        zone=ZoneInfo(config.company.timezone),
    )
    return CaptureDesk(service, tokens, catalog, inbox, settings, clock)


def build_feed(
    service: Service,
    tokens: PersonalTokens,
    catalog: Catalog,
    config: AtriumConfig,
    clock: Clock = utc_now,
) -> FeedDesk:
    """`GET /feeds/<token>/tasks.ics` (ADR-023) — always built: only a `feed` token opens it."""
    settings = FeedSettings(config.server.base_url, config.company.default_locale)
    return FeedDesk(service, tokens, catalog, settings, clock)


def build_mcp(
    service: Service,
    tokens: PersonalTokens,
    catalog: Catalog,
    config: AtriumConfig,
    version: str,
    oauth: OAuthGrants | None = None,
) -> McpEndpoint:
    """The MCP endpoint: tools from the catalog, bearer check on personal access tokens and, with
    `oauth`, OAuth access tokens and the SDK's OAuth endpoints. With `[metrics]
    mcp_response_sizes` on, every answer's size is recorded (#98)."""

    def text(key: str, params: Mapping[str, object] | None) -> str:
        return catalog.text(MESSAGE_LOCALE, key, params)

    sizes = ResponseSizeLog(service.conn) if config.metrics.mcp_response_sizes else None
    tools = McpTools(service, config.server.base_url, text, sizes)
    name = app_distribution()
    return build_endpoint(tools, tokens, config.mcp.instructions, version, oauth, name)


def _member(row: dict[str, JsonValue] | None) -> Member | None:
    if row is None:
        return None
    email, locale = row.get("email"), row.get("locale")
    return Member(
        id=str(row["id"]),
        name=str(row["name"]),
        email=email if isinstance(email, str) else None,
        role=str(row["role"]),
        active=bool(row["active"]) and not bool(row["retracted"]),
        locale=locale if isinstance(locale, str) else None,
    )


class ServiceMembers:
    """`atrium.core.auth.Members` over the service: accounts are member Persons
    (ARCHITECTURE §7)."""

    def __init__(self, service: Service) -> None:
        self.service = service

    def by_email(self, email: str) -> Member | None:
        return _member(self.service.member_record(email=email))

    def by_id(self, person_id: str) -> Member | None:
        return _member(self.service.member_record(person_id=person_id))


def build_accounts(
    service: Service, clock: Clock = utc_now, session_lifetime: timedelta = SESSION_LIFETIME
) -> Accounts:
    """`session_lifetime` is `[auth] session_max_days` (issue #199)."""
    return Accounts(AuthStore(service.conn, session_lifetime), ServiceMembers(service), clock)


def build_tokens(service: Service, clock: Clock = utc_now) -> PersonalTokens:
    return PersonalTokens(service.conn, ServiceMembers(service), clock)


def build_oauth(service: Service, clock: Clock = utc_now) -> OAuthGrants:
    return OAuthGrants(service.conn, ServiceMembers(service), clock)


def read_session_key(folder: DataFolder) -> bytes:
    """The data folder's session key (`atrium init` makes it) — it signs the CSRF tokens."""
    return bytes.fromhex(folder.session_key.read_text(encoding="utf-8").strip())


def backup_plan(config: AtriumConfig, platform: Platform | None = None) -> BackupPlan:
    """`[backup]` in the company time zone, with the installed extensions for the manifest."""
    backup = config.backup
    installed = () if platform is None else tuple((e.name, e.version) for e in platform.extensions)
    zone = config.company.timezone
    return BackupPlan(backup.daily_at, backup.slots, zone, backup.recipients, installed)


@dataclass(frozen=True, slots=True)
class Assembled:
    console: Console
    service: Service
    accounts: Accounts
    tokens: PersonalTokens
    oauth: OAuthGrants  # kept even with OAuth off, so `atrium token` can list and revoke grants
    backups: DailyBackups  # not running until `atrium serve` starts it (REQ-084)
    # Why backups cannot be sealed right now (`[backup] recipients` set, `age` missing or broken);
    # None when they can or none are configured. Settings > System is to show it (REQ-083).
    backup_seal_problem: str | None = None
    # Why `[docs] enabled` shows nothing (no `docs/` in a wheel install — #145); None otherwise.
    docs_problem: str | None = None
    # Other start-up warnings — config (a reserved type nothing defines) and extensions (#146).
    warnings: tuple[str, ...] = ()
    # `[server] trusted_proxies` — the peers whose forwarded headers `serve` believes (issue 177).
    trusted_proxies: tuple[str, ...] = ()


def seal_problem(config: AtriumConfig) -> str | None:
    """The start-up seal check (ADR-020 ③): None when backups can be sealed or need not be."""
    if not config.backup.recipients:
        return None
    try:
        probe(config.backup.recipients)
    except SealError as exc:
        return str(exc)
    return None


def assemble(
    folder: DataFolder, clock: Clock = utc_now, platform: Platform | None = None
) -> Assembled:
    """Open the data folder and build the console — with `platform`'s extensions, or none. Raises
    the registry/config/store errors as they are."""
    platform = prepare() if platform is None else platform
    registry = platform.registry
    config = read_config(folder.config_file, platform)
    problem = seal_problem(config)  # reported, not fatal (ADR-020 ③)
    catalog = platform.catalog or load_catalog(LOCALES_DIR)
    key = read_session_key(folder)
    conn = open_db(folder.db, any_thread=True)
    try:
        migrated = migrate(conn, folder.backups_dir, namespaces=platform.namespaces)
    except BaseException:
        conn.close()
        raise
    prune_pre_migration_snapshots(folder.backups_dir)
    now = clock()
    lifetime = timedelta(days=config.auth.session_max_days)
    prune_auth_rows(
        conn,
        idle_before=stamp(now - SESSION_IDLE),
        now=stamp(now),
        created_before=stamp(now - lifetime),
    )
    rebuild_if_empty(conn, registry)  # after migration 0013 (#108); no-op otherwise
    service = Service(
        conn,
        registry,
        config.enabled_types,
        base_url=config.server.base_url,
        search_weights=config.search.weights,
        mirror_connection=config.mirror.connection,
        agenda_zone=config.company.timezone,
    )
    accounts = build_accounts(service, clock, lifetime)
    tokens = build_tokens(service, clock)
    grants = build_oauth(service, clock)
    connections = Connections(tokens, grants, clock)
    service.connections = connections  # `connection.set_sensitive_read` writes through it (#124)
    oauth = grants if config.mcp.enabled and config.mcp.oauth else None
    version = app_version()
    mcp = (
        build_mcp(service, tokens, catalog, config, version, oauth) if config.mcp.enabled else None
    )
    settings = console_settings(config, registry, version, running_commit(REPO_ROOT, PACKAGE_DIR))
    auth = SessionAuth(accounts, key, config.console.theme, service.user_pref)
    docs, docs_problem = build_docs(config, REPO_ROOT)
    system = SystemStatus(folder.backups_dir, clock)
    console = build_console(
        settings,
        catalog,
        auth,
        accounts,
        mcp,
        service,
        config.company.week_starts_on,
        oauth,
        docs,
        system,
        connections,
        build_capture(service, tokens, catalog, config, clock),
        extension_screens(platform),
        config.review,
        config.company.timezone,
        DeviceMarks(key),
        build_feed(service, tokens, catalog, config, clock),
    )
    backups = DailyBackups(folder, backup_plan(config, platform), clock)
    warnings = (*config.warnings, *migrated.warnings)
    return Assembled(
        console,
        service,
        accounts,
        tokens,
        grants,
        backups,
        problem,
        docs_problem,
        warnings,
        config.server.trusted_proxies,
    )
