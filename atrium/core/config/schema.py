"""The company config package, as loaded and validated (ARCHITECTURE §8)."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

from atrium.core.contracts.search import SearchWeights


@dataclass(frozen=True, slots=True)
class CompanyConfig:
    name: str
    timezone: str
    currency: str
    default_locale: str
    week_starts_on: str


@dataclass(frozen=True, slots=True)
class ServerConfig:
    base_url: str
    # Peers whose X-Forwarded-For / X-Forwarded-Proto the server believes (uvicorn's
    # `forwarded_allow_ips` — issue 177): IP addresses or networks. Empty = uvicorn's own default
    # (127.0.0.1 and ::1, or $FORWARDED_ALLOW_IPS), as before the setting existed.
    trusted_proxies: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MeetingsConfig:
    agenda_limit: int


@dataclass(frozen=True, slots=True)
class SkinsConfig:
    home: str


DEFAULT_SESSION_MAX_DAYS = 30  # `[auth] session_max_days` (issue #199)
MAX_SESSION_MAX_DAYS = 365


@dataclass(frozen=True, slots=True)
class AuthConfig:
    local_login: bool
    google_login: bool
    google_client_id: str
    google_allowed_domains: tuple[str, ...]
    session_max_days: int = DEFAULT_SESSION_MAX_DAYS  # a session ends this long after sign-in


@dataclass(frozen=True, slots=True)
class McpConfig:
    enabled: bool
    oauth: bool
    instructions: str


@dataclass(frozen=True, slots=True)
class BackupConfig:
    daily_at: str  # HH:MM in the company time zone
    slots: int
    # age public keys (`age1…`) the archives are sealed to (ADR-020); empty = plaintext archives.
    recipients: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DocsConfig:
    """Read-only project docs in the console (`/docs` — issue #49). Off unless switched on, so a
    customer install never shows this project's documents."""

    enabled: bool = False


@dataclass(frozen=True, slots=True)
class SpeakerConfig:
    """`[lint.speaker]` (#104): decision lines without a speaker marker on log pages. The markers
    are each owner's own words — the code ships none. `since` is a day in the company time
    zone; only lines added from its start on count. Pages pass every filter that is set."""

    since: date
    markers: tuple[str, ...]
    title_prefixes: tuple[str, ...] = ()
    kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LintConfig:
    """`atrium lint` settings. `map_page` is the map page every AI starts from (`W-<n>`); unset,
    the map check is off (#95). `speaker` unset, the speaker check is off (#104)."""

    map_page: str | None = None
    speaker: SpeakerConfig | None = None


@dataclass(frozen=True, slots=True)
class IndexArea:
    """One area index (#94): the child pages of `parent`, written into `page` by `atrium index`."""

    parent: str  # W-<n>
    page: str  # W-<n>


@dataclass(frozen=True, slots=True)
class IndexConfig:
    """`[index]` — which page trees `atrium index` lists, and where (#94). Empty = nothing to do."""

    areas: tuple[IndexArea, ...] = ()


@dataclass(frozen=True, slots=True)
class MetricsConfig:
    """`[metrics]` — what Atrium measures about its own use (#98). Everything is off unless switched
    on, so an install records nothing it was not asked to."""

    mcp_response_sizes: bool = False  # one row per MCP tool answer: tool · id · caller · size


@dataclass(frozen=True, slots=True)
class SearchConfig:
    """`[search]` (#108) — how much a query word found in each index column counts when ranking
    hits; the defaults are `atrium/core/contracts/search.py`'s. Console, MCP and `atrium eval
    recall` all rank with these."""

    weights: SearchWeights = field(default_factory=SearchWeights)


@dataclass(frozen=True, slots=True)
class CaptureConfig:
    """`[capture]` (ADR-022 · #133) — the inbox page (`W-<n>`) `POST /capture` saves notes under.
    Unset, the endpoint is off and answers 404."""

    inbox: str | None = None


@dataclass(frozen=True, slots=True)
class ReviewConfig:
    """`[review]` (#155) — what Review (SCR-005 · REQ-074) leaves out. `skip_page_kinds` names page
    kinds (the page type's `kind` values) whose updates are routine records: a commit whose every
    event updates such a page is not listed or counted. Empty — the default — leaves nothing out."""

    skip_page_kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConsoleConfig:
    """`[console]` (#165) — `theme` is the colour theme a member sees until they pick their own,
    and the one the sign-in and other public screens use. Light unless an install says dark."""

    theme: str = "light"


@dataclass(frozen=True, slots=True)
class MirrorConfig:
    """`[mirror]` (ADR-025 ③ · #242) — `connection` is the one AI connection (`pat-<n>` ·
    `oauth-<n>`) that writes the managed fields of a mirror type (Event): the bridge that copies
    an outside calendar. Unset, no connection does; every other write marks the copy `pending`."""

    connection: str | None = None


@dataclass(frozen=True, slots=True)
class BootstrapUser:
    """A member `atrium init` creates once; afterwards members are database data."""

    name: str
    email: str  # lower-case normalized
    role: str


@dataclass(frozen=True, slots=True)
class AtriumConfig:
    company: CompanyConfig
    server: ServerConfig
    types: frozenset[str]  # switchable types switched on (defined by the registry — #146)
    meetings: MeetingsConfig
    skins: SkinsConfig
    auth: AuthConfig
    mcp: McpConfig
    backup: BackupConfig
    bootstrap_users: tuple[BootstrapUser, ...]
    docs: DocsConfig = DocsConfig()
    lint: LintConfig = LintConfig()
    index: IndexConfig = IndexConfig()
    metrics: MetricsConfig = MetricsConfig()
    search: SearchConfig = SearchConfig()
    capture: CaptureConfig = CaptureConfig()
    review: ReviewConfig = ReviewConfig()
    console: ConsoleConfig = ConsoleConfig()
    mirror: MirrorConfig = MirrorConfig()
    always_on: frozenset[str] = frozenset()  # the registry's always-on types (Person · Task)
    # Each extension config section's value, by section name (`ConfigSection.parse` — #146).
    extensions: Mapping[str, object] = field(default_factory=dict)
    # Kept, not fatal: e.g. a reserved type in `[types] enabled` that nothing defines (#146).
    warnings: tuple[str, ...] = ()

    @property
    def enabled_types(self) -> frozenset[str]:
        """Every type that is on, including the always-on ones."""
        return self.types | self.always_on
