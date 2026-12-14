"""Load and validate `config/atrium.toml` (ARCHITECTURE §8 · REQ-011).

Validation happens at startup. When anything is wrong the loader raises `ConfigError` listing every
key and why, and the caller refuses to start.

The registry is loaded first (#146): the caller passes the `TypeCatalog` it gives (which types
`[types] enabled` may switch on, and what each needs) and the config sections extensions bring
(`ConfigSection` — their values land in `AtriumConfig.extensions`). Without a catalog every
reserved type counts as defined — the config is then checked on its own.
"""

import ipaddress
import re
import tomllib
import zoneinfo
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from atrium.core.config.reader import SectionReader
from atrium.core.config.schema import (
    DEFAULT_SESSION_MAX_DAYS,
    MAX_SESSION_MAX_DAYS,
    AtriumConfig,
    AuthConfig,
    BackupConfig,
    BootstrapUser,
    CaptureConfig,
    CompanyConfig,
    ConsoleConfig,
    DocsConfig,
    IndexArea,
    IndexConfig,
    LintConfig,
    McpConfig,
    MeetingsConfig,
    MetricsConfig,
    MirrorConfig,
    ReviewConfig,
    SearchConfig,
    ServerConfig,
    SkinsConfig,
    SpeakerConfig,
)
from atrium.core.config.types import RESERVED_TYPES, TypeCatalog, needs_text
from atrium.core.contracts.extension import ConfigSection
from atrium.core.contracts.search import (
    DEFAULT_BODY_WEIGHT,
    DEFAULT_SUMMARY_WEIGHT,
    DEFAULT_TITLE_WEIGHT,
    SearchWeights,
)

LOCALES = ("en", "ko")
WEEK_STARTS = ("monday", "sunday")
ROLES = ("admin", "member")
THEMES = ("light", "dark")  # `[console] theme` (#165) — the console's two token sets
DEFAULT_AGENDA_LIMIT = 3
MAX_AGENDA_LIMIT = 20
WEEKDAY_SLOTS = 7  # one backup archive per weekday (REQ-084)
MAX_SEARCH_WEIGHT = 100.0  # a search column weight (#108): 0 (not counted) up to this
_CURRENCY = re.compile(r"[A-Z]{3}")
_BASE_URL = re.compile(r"https?://[^\s/]+(/[^\s]*)?")
_PAGE_ID = re.compile(r"W-[1-9][0-9]*")
# An AI connection's key: a personal access token or an OAuth grant (`[mirror] connection`).
_CONNECTION = re.compile(r"(pat|oauth)-[1-9][0-9]*")
PAGE_TYPE = "page"
_CLOCK = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# An age X25519 public key: "age1" + 58 bech32 characters (ADR-020 — `age-keygen` makes them).
_AGE_RECIPIENT = re.compile(r"age1[02-9ac-hj-np-z]{58}")
_AGE_SECRET_PREFIX = "AGE-SECRET-KEY-"
_Network = ipaddress.IPv4Network | ipaddress.IPv6Network
# Where a `[server] trusted_proxies` network may lie (issue 177): private and local ranges only —
# RFC 1918, loopback, link-local, CGNAT (tailnet addresses) and IPv6 unique-local. Outside them an
# entry is one address.
PROXY_NETWORKS: tuple[_Network, ...] = tuple(
    ipaddress.ip_network(net)
    for net in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16",
        "100.64.0.0/10", "::1/128", "fe80::/10", "fc00::/7",
    )
)  # fmt: skip
_IPV4_MAPPED = ipaddress.IPv6Network("::ffff:0:0/96")
CORE_SECTIONS = (
    "company", "server", "types", "meetings", "skins", "auth", "mcp", "backup", "bootstrap",
    "docs", "lint", "index", "metrics", "search", "capture", "review", "console", "mirror",
)  # fmt: skip
# Sections the core read once and an extension owns now (ADR-017 ⑦ C4 · #148). With no installed
# extension claiming one, it is ignored with a warning — an existing config still starts. Any other
# unknown section stays an error.
MOVED_SECTIONS = ("finance",)
MOVED_SECTION = "{name}: moved to an extension that is not installed; ignored"


class ConfigError(ValueError):
    """The config package is invalid. `problems` lists each key and why."""

    def __init__(self, source: str, problems: list[str]) -> None:
        self.problems = problems
        super().__init__(f"invalid config {source}:\n" + "\n".join(f"  - {p}" for p in problems))


def _check_timezone(value: str) -> str | None:
    try:
        zoneinfo.ZoneInfo(value)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return f"is not a known IANA time zone: {value!r}"
    return None


def _table(root: Mapping[str, object], name: str, problems: list[str]) -> Mapping[str, object]:
    value = root.get(name, {})
    if not isinstance(value, dict):
        problems.append(f"{name}: must be a table")
        return {}
    return value


def _company(r: SectionReader) -> CompanyConfig:
    return CompanyConfig(
        name=r.string("name"),
        timezone=r.string("timezone", "UTC", check=_check_timezone),
        currency=r.string("currency", "USD", pattern=_CURRENCY),
        default_locale=r.string("default_locale", "en", choices=LOCALES),
        week_starts_on=r.string("week_starts_on", "monday", choices=WEEK_STARTS),
    )


# Checking a config on its own (no registry at hand): every reserved type counts as defined.
ANY_RESERVED = TypeCatalog(defined=RESERVED_TYPES, always_on=frozenset())
UNDEFINED_TYPES = (
    "types.enabled: {names} — reserved type(s) that no installed extension defines; ignored"
)


def _types(r: SectionReader, catalog: TypeCatalog, warnings: list[str]) -> frozenset[str]:
    """The switched-on types. A reserved name nothing defines is a warning; others are errors."""
    enabled = frozenset(r.string_list("enabled", tuple(sorted(catalog.switchable))))
    for name in sorted(enabled - RESERVED_TYPES):
        r.problem("enabled", f"unknown type {name!r}")
    undefined = sorted((enabled & RESERVED_TYPES) - catalog.defined)
    if undefined:
        warnings.append(UNDEFINED_TYPES.format(names=", ".join(undefined)))
    for name, missing in sorted(catalog.missing_dependencies(enabled).items()):
        r.problem("enabled", f"{name!r} needs {needs_text(missing)} switched on as well")
    return enabled & catalog.switchable


def _extension_sections(
    raw: Mapping[str, object], sections: Sequence[ConfigSection], problems: list[str]
) -> dict[str, object]:
    """Each extension section's value; a `ValueError` from its `parse` is one problem per line."""
    values: dict[str, object] = {}
    for section in sections:
        table = _table(raw, section.name, problems)
        try:
            values[section.name] = section.parse(table)
        except ValueError as exc:
            lines = [line.strip() for line in str(exc).splitlines() if line.strip()]
            problems.extend(f"{section.name}: {line}" for line in lines or ["is invalid"])
    return values


def _auth(r: SectionReader) -> AuthConfig:
    auth = AuthConfig(
        local_login=r.boolean("local_login", True),
        google_login=r.boolean("google_login", False),
        google_client_id=r.string("google_client_id", ""),
        google_allowed_domains=r.string_list("google_allowed_domains", ()),
        session_max_days=r.integer(
            "session_max_days",
            DEFAULT_SESSION_MAX_DAYS,
            minimum=1,
            maximum=MAX_SESSION_MAX_DAYS,
        ),
    )
    if not (auth.local_login or auth.google_login):
        r.problem("local_login", "at least one of local_login and google_login must be true")
    if auth.google_login and not auth.google_client_id:
        r.problem("google_client_id", "is required when google_login is true")
    return auth


def _mcp(r: SectionReader) -> McpConfig:
    return McpConfig(
        enabled=r.boolean("enabled", True),
        oauth=r.boolean("oauth", False),
        instructions=r.string("instructions", ""),
    )


def _recipients(r: SectionReader) -> tuple[str, ...]:
    recipients = r.string_list("recipients", ())
    for index, value in enumerate(recipients):
        if value.strip().upper().startswith(_AGE_SECRET_PREFIX):
            # never echo it: a secret key pasted here would land in the start-up log
            r.problem(f"recipients[{index}]", "is a secret key — remove it; list public keys only")
        elif not _AGE_RECIPIENT.fullmatch(value):
            r.problem(f"recipients[{index}]", f"is not an age public key (age1…): {value!r}")
    return recipients


def _server(r: SectionReader) -> ServerConfig:
    return ServerConfig(
        base_url=r.string("base_url", pattern=_BASE_URL),
        trusted_proxies=_trusted_proxies(r),
    )


def _trusted_proxies(r: SectionReader) -> tuple[str, ...]:
    """Addresses (`203.0.113.7`) or networks (`172.18.0.0/16`) of the forwarding proxies in front.
    Each is checked here: uvicorn would quietly treat a malformed one as a name that never matches.
    A network must lie inside a private or local range (`PROXY_NETWORKS`); anything else must be one
    address — a wide entry would let any client in it set its own address and step around the
    sign-in limit (ADR-006 ①)."""
    proxies = r.string_list("trusted_proxies", ())
    for index, value in enumerate(proxies):
        problem = _proxy_problem(value)
        if problem is not None:
            r.problem(f"trusted_proxies[{index}]", f"{problem}: {value!r}")
    return proxies


def _proxy_problem(value: str) -> str | None:
    """Why one `trusted_proxies` entry is refused, or None."""
    try:
        if "/" not in value:
            ipaddress.ip_address(value)
            return None
        network = ipaddress.ip_network(value)
    except ValueError:
        return "is not an IP address or network (host bits clear, e.g. 172.18.0.0/16)"
    if network.num_addresses == 1:
        return None  # one address written as /32 or /128
    if isinstance(network, ipaddress.IPv6Network) and network.subnet_of(_IPV4_MAPPED):
        return "is an IPv4-mapped IPv6 network — list the IPv4 network instead"
    if not any(_within(network, allowed) for allowed in PROXY_NETWORKS):
        return (
            "is a network outside the private and local ranges — list a single address "
            "(or a network inside 10/8, 172.16/12, 192.168/16, 127/8, 169.254/16, 100.64/10, "
            "fc00::/7, fe80::/10)"
        )
    return None


def _within(network: ipaddress.IPv4Network | ipaddress.IPv6Network, allowed: _Network) -> bool:
    if network.version != allowed.version:
        return False
    return network.subnet_of(allowed)  # type: ignore[arg-type]  # same version, checked above


def _backup(r: SectionReader) -> BackupConfig:
    return BackupConfig(
        daily_at=r.string("daily_at", "03:30", pattern=_CLOCK),
        slots=r.integer("slots", WEEKDAY_SLOTS, minimum=1, maximum=WEEKDAY_SLOTS),
        recipients=_recipients(r),
    )


def _user(index: int, entry: object, problems: list[str]) -> BootstrapUser | None:
    if not isinstance(entry, dict):
        problems.append(f"bootstrap.users[{index}]: must be a table")
        return None
    r = SectionReader(f"bootstrap.users[{index}]", entry, problems)
    user = BootstrapUser(
        name=r.string("name"),
        email=r.string("email", pattern=_EMAIL).strip().lower(),
        role=r.string("role", "member", choices=ROLES),
    )
    r.finish()
    return user


def _bootstrap(r: SectionReader) -> tuple[BootstrapUser, ...]:
    entries = r.raw("users")
    if entries is None:
        return ()
    if not isinstance(entries, list):
        r.problem("users", "must be an array of tables ([[bootstrap.users]])")
        return ()
    users = [u for i, e in enumerate(entries) if (u := _user(i, e, r.problems)) is not None]
    emails = [u.email for u in users]
    if len(set(emails)) != len(emails):
        r.problem("users", "emails must be unique")
    return tuple(users)


def _area(index: int, entry: object, problems: list[str]) -> IndexArea | None:
    if not isinstance(entry, dict):
        problems.append(f"index.areas[{index}]: must be a table with parent and page")
        return None
    r = SectionReader(f"index.areas[{index}]", entry, problems)
    area = IndexArea(r.string("parent", pattern=_PAGE_ID), r.string("page", pattern=_PAGE_ID))
    r.finish()
    if area.parent and area.parent == area.page:
        r.problem("page", f"is the area's own parent page {area.page} — choose another page")
    return area


def _index(r: SectionReader) -> IndexConfig:
    """`[index] areas` (#94): each index page is a different page, and not its own parent."""
    entries = r.raw("areas")
    if entries is None:
        return IndexConfig()
    if not isinstance(entries, list):
        r.problem("areas", "must be an array of tables")
        return IndexConfig()
    areas = [a for i, e in enumerate(entries) if (a := _area(i, e, r.problems)) is not None]
    pages = [a.page for a in areas]
    shared = sorted({p for p in pages if p and pages.count(p) > 1})
    if shared:
        r.problem("areas", f"each area needs its own index page; shared: {', '.join(shared)}")
    return IndexConfig(tuple(areas))


def _search(r: SectionReader) -> SearchConfig:
    """`[search]` (#108): each column weight from 0 (a word there does not count) up to
    `MAX_SEARCH_WEIGHT`."""

    def weight(key: str, default: float) -> float:
        return r.number(key, default, minimum=0.0, maximum=MAX_SEARCH_WEIGHT)

    return SearchConfig(
        SearchWeights(
            title=weight("title_weight", DEFAULT_TITLE_WEIGHT),
            summary=weight("summary_weight", DEFAULT_SUMMARY_WEIGHT),
            body=weight("body_weight", DEFAULT_BODY_WEIGHT),
        )
    )


def _day(r: SectionReader, key: str) -> date:
    """A TOML date (`2026-11-24`) or the same as a string; required."""
    value = r.raw(key)
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    r.problem(key, "is required" if value is None else f"must be a date (YYYY-MM-DD): {value!r}")
    return date.min


def _speaker(lint: SectionReader) -> SpeakerConfig | None:
    """`[lint.speaker]` (#104): absent = off. When present it needs `since`, at least one marker and
    at least one page filter (`title_prefixes` · `kinds`), so it never checks every page."""
    raw = lint.raw("speaker")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        lint.problem("speaker", "must be a table ([lint.speaker])")
        return None
    r = SectionReader("lint.speaker", raw, lint.problems)
    speaker = SpeakerConfig(
        since=_day(r, "since"),
        markers=r.string_list("markers", ()),
        title_prefixes=r.string_list("title_prefixes", ()),
        kinds=r.string_list("kinds", ()),
    )
    if not speaker.markers or not all(m.strip() for m in speaker.markers):
        r.problem("markers", "needs at least one marker, none of them empty")
    if not (speaker.title_prefixes or speaker.kinds):
        r.problem("title_prefixes", "set title_prefixes or kinds — which pages to check")
    if not all(p.strip() for p in speaker.title_prefixes):
        r.problem("title_prefixes", "must not hold an empty prefix")
    r.finish()
    return speaker


def _lint(r: SectionReader) -> LintConfig:
    return LintConfig(
        map_page=r.string("map_page", "", pattern=_PAGE_ID) or None, speaker=_speaker(r)
    )


def _capture(r: SectionReader, types: frozenset[str]) -> CaptureConfig:
    """`[capture] inbox` (ADR-022): a page id, and the page type switched on to hold the notes."""
    inbox = r.string("inbox", "", pattern=_PAGE_ID) or None
    if inbox is not None and PAGE_TYPE not in types:
        r.problem("inbox", f"needs the {PAGE_TYPE} type switched on ([types] enabled)")
    return CaptureConfig(inbox=inbox)


def _review(r: SectionReader, types: TypeCatalog) -> ReviewConfig:
    """`[review] skip_page_kinds` (#155): page kinds whose updates Review leaves out — each one of
    the page type's `kind` values when the registry is at hand."""
    kinds = r.string_list("skip_page_kinds", ())
    known = types.page_kinds
    unknown = [kind for kind in kinds if known is not None and kind not in known]
    if unknown:
        named = ", ".join(repr(kind) for kind in unknown)
        allowed = ", ".join(sorted(known or ())) or "none"
        r.problem("skip_page_kinds", f"unknown page kind(s) {named}; the page kinds are {allowed}")
    return ReviewConfig(skip_page_kinds=kinds)


def _index_overlaps(config: AtriumConfig, problems: list[str]) -> None:
    """An area index page is written by `atrium index` alone: never the map page, which people
    write by hand (`[lint] map_page` — #95)."""
    pages = {area.page for area in config.index.areas}
    if config.lint.map_page is not None and config.lint.map_page in pages:
        problems.append(
            f"index.areas: {config.lint.map_page} is the [lint] map_page — the map is written by "
            "hand; choose another index page"
        )


def parse_config(
    raw: Mapping[str, object],
    source: str = "config",
    types: TypeCatalog = ANY_RESERVED,
    sections: Sequence[ConfigSection] = (),
) -> AtriumConfig:
    """Validate a parsed TOML document; raise `ConfigError` listing every problem."""
    known = set(CORE_SECTIONS) | {section.name for section in sections}
    moved = sorted((set(raw) - known) & set(MOVED_SECTIONS))
    warnings = [MOVED_SECTION.format(name=name) for name in moved]
    problems = [f"{name}: is not a known section" for name in sorted(set(raw) - known - set(moved))]
    readers = {
        name: SectionReader(name, _table(raw, name, problems), problems) for name in CORE_SECTIONS
    }
    config = AtriumConfig(
        company=_company(readers["company"]),
        server=_server(readers["server"]),
        types=_types(readers["types"], types, warnings),
        meetings=MeetingsConfig(
            agenda_limit=readers["meetings"].integer(
                "agenda_limit", DEFAULT_AGENDA_LIMIT, minimum=1, maximum=MAX_AGENDA_LIMIT
            )
        ),
        skins=SkinsConfig(home=readers["skins"].string("home", "overview")),
        auth=_auth(readers["auth"]),
        mcp=_mcp(readers["mcp"]),
        backup=_backup(readers["backup"]),
        bootstrap_users=_bootstrap(readers["bootstrap"]),
        docs=DocsConfig(enabled=readers["docs"].boolean("enabled", False)),
        lint=_lint(readers["lint"]),
        index=_index(readers["index"]),
        metrics=MetricsConfig(
            mcp_response_sizes=readers["metrics"].boolean("mcp_response_sizes", False)
        ),
        search=_search(readers["search"]),
        review=_review(readers["review"], types),
        console=ConsoleConfig(theme=readers["console"].string("theme", "light", choices=THEMES)),
        mirror=MirrorConfig(
            readers["mirror"].string("connection", "", pattern=_CONNECTION) or None
        ),
        always_on=types.always_on,
        extensions=_extension_sections(raw, sections, problems),
    )
    config = replace(config, capture=_capture(readers["capture"], config.enabled_types))
    for reader in readers.values():
        reader.finish()
    _index_overlaps(config, problems)
    if problems:
        raise ConfigError(source, problems)
    return replace(config, warnings=tuple(warnings))


def load_config(
    path: Path, types: TypeCatalog = ANY_RESERVED, sections: Sequence[ConfigSection] = ()
) -> AtriumConfig:
    """Read and validate the config file at `path` (see `parse_config`)."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(str(path), ["file not found"]) from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(str(path), [f"not valid TOML: {exc}"]) from exc
    return parse_config(raw, str(path), types, sections)
