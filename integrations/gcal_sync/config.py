"""The bridge's settings: `<data folder>/config/gcal-sync.toml` (ADR-024 ⑩).

Only the owner's own values live here (the Atrium address, the member, the OAuth client file's
path, the calendar name, which parts run — `[calendar_tasks]` · `[google_tasks]`); secrets do
not — those are in the keychain (`secrets.py`). The repo has only the example,
`integrations/gcal_sync/gcal-sync.example.toml`.
"""

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from integrations.gcal_sync.engine import CHANGE_LIMIT, DEFAULT_CALENDAR, Settings
from integrations.gcal_sync.google_session import (
    SCOPE_APP_CREATED,
    SCOPE_CALENDAR_LIST,
    SCOPE_EVENTS,
    SCOPE_EVENTS_READ,
    SCOPE_TASKS,
)
from integrations.gcal_sync.tasks_engine import TasksSettings

CONFIG_FILE = "gcal-sync.toml"
BRIDGE_DIR = "gcal-sync"  # the bridge's own folder in the data folder (state, file secrets)
EXAMPLE = Path(__file__).with_name("gcal-sync.example.toml")
# The calendar scope; "none" once the dedicated calendar is retired (ADR-025 ⑧).
SCOPES = {"app_created": SCOPE_APP_CREATED, "events": SCOPE_EVENTS, "none": None}
READ_SCOPES = (SCOPE_CALENDAR_LIST, SCOPE_EVENTS_READ)  # `[calendar]` — reading every calendar
INTERVAL_SECONDS = 60
DEFAULT_NOTIFY_TO = "Atrium admin"


class ConfigError(Exception):
    """The settings are missing or wrong — the message says which."""


@dataclass(frozen=True, slots=True)
class Config:
    data: Path
    atrium_url: str
    member: str
    client_file: Path
    calendar_name: str = DEFAULT_CALENDAR
    time_zone: str | None = None
    scope: str = "app_created"
    calendar_id: str | None = None
    interval_seconds: int = INTERVAL_SECONDS
    limit: int = CHANGE_LIMIT
    notify_to: str = DEFAULT_NOTIFY_TO
    secret_store: str = "auto"
    calendar_tasks: bool = False  # the old tasks ↔ dedicated calendar path (ADR-024 · ADR-025 ⑨)
    google_tasks: bool = False  # tasks ↔ Google Tasks (ADR-025 ④)
    default_list: str = ""  # the Google list for a task without `list`; "" = Google's first
    # Reading every calendar into Atrium event copies (ADR-025 ③ · issue 246): `[calendar]`.
    calendar_read: bool = False
    include: tuple[str, ...] = ()  # calendar names or ids; empty = every one not excluded
    exclude: tuple[str, ...] = ()  # names or ids never read (subscribed ones are left out anyway)

    @property
    def folder(self) -> Path:
        return self.data / BRIDGE_DIR

    @property
    def scopes(self) -> tuple[str, ...]:
        """The calendar scope stays until the dedicated calendar is retired (ADR-025 ⑧); then
        `scope = "none"` drops it at the next `auth`."""
        calendar = SCOPES[self.scope]
        found = ((calendar,) if calendar else ()) + ((SCOPE_TASKS,) if self.google_tasks else ())
        return found + (READ_SCOPES if self.calendar_read else ())

    def reads(self, key: str, name: str, subscribed: bool) -> bool:
        """Whether the reader copies this calendar: in `include` (when set), not in `exclude`, and
        not a subscribed one (holidays and the like) unless `include` names it."""
        named = {key, name}
        if named & set(self.exclude):
            return False
        if self.include:
            return bool(named & set(self.include))
        return not subscribed

    def settings(self) -> Settings:
        return Settings(self.member, self.calendar_name, self.time_zone, self.limit)

    def tasks_settings(self) -> TasksSettings:
        return TasksSettings(self.member, self.default_list, self.limit)


PRIMARY = "primary"  # the account's main calendar — everyone's invitations land there


def _section(raw: dict[str, Any], name: str) -> dict[str, Any]:
    value = raw.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{name}] must be a table")
    return value


def _switch(table: dict[str, Any], section: str) -> bool:
    value = table.get("enabled", False)
    if not isinstance(value, bool):
        raise ConfigError(f"[{section}] enabled must be true or false")
    return value


def _required(table: dict[str, Any], section: str, key: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"[{section}] {key} is required")
    return value.strip()


def _check(config: Config) -> Config:
    if config.scope not in SCOPES:
        raise ConfigError(f"[google] scope must be one of {', '.join(SCOPES)}")
    if config.scope == "events" and not config.calendar_id:
        raise ConfigError('[google] scope = "events" cannot make a calendar: set calendar_id')
    if (config.calendar_id or "").strip().lower() == PRIMARY:
        raise ConfigError(
            '[google] calendar_id = "primary" is refused: tasks come only from a calendar kept for '
            "them (#276). Use the dedicated calendar's id, or leave it empty to make one."
        )
    if config.scope == "none" and (
        config.calendar_tasks or not (config.google_tasks or config.calendar_read)
    ):
        raise ConfigError(
            '[google] scope = "none" leaves only Google Tasks and calendar reading: it needs '
            "[google_tasks] or [calendar] enabled = true and [calendar_tasks] enabled = false"
        )
    if not config.member.startswith("P-"):
        raise ConfigError("[atrium] member must be a team member's id such as P-1")
    if config.interval_seconds < 1 or config.limit < 1:
        raise ConfigError("[sync] interval_seconds and limit must be positive")
    return config


def load(data: Path) -> Config:
    """Read `<data>/config/gcal-sync.toml`; the client file path is relative to that folder."""
    path = data / "config" / CONFIG_FILE
    if not path.is_file():
        raise ConfigError(f"no {path} — copy {EXAMPLE.name} there and fill it in (RUNBOOK)")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    try:
        return _check(_build(data, path, raw))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def _build(data: Path, path: Path, raw: dict[str, Any]) -> Config:
    atrium, google = _section(raw, "atrium"), _section(raw, "google")
    sync, secrets = _section(raw, "sync"), _section(raw, "secrets")
    calendar_tasks, google_tasks = _section(raw, "calendar_tasks"), _section(raw, "google_tasks")
    calendar = _section(raw, "calendar")
    return Config(
        data=data,
        atrium_url=_required(atrium, "atrium", "url"),
        member=_required(atrium, "atrium", "member"),
        client_file=path.parent / _required(google, "google", "client_file"),
        calendar_name=google.get("calendar_name") or DEFAULT_CALENDAR,
        time_zone=google.get("time_zone") or None,
        scope=google.get("scope") or "app_created",
        calendar_id=google.get("calendar_id") or None,
        interval_seconds=int(sync.get("interval_seconds", INTERVAL_SECONDS)),
        limit=int(sync.get("limit", CHANGE_LIMIT)),
        notify_to=sync.get("notify_to") or DEFAULT_NOTIFY_TO,
        secret_store=secrets.get("store") or "auto",
        calendar_tasks=_switch(calendar_tasks, "calendar_tasks"),
        google_tasks=_switch(google_tasks, "google_tasks"),
        default_list=str(google_tasks.get("default_list") or "").strip(),
        calendar_read=_switch(calendar, "calendar"),
        include=_names(calendar, "include"),
        exclude=_names(calendar, "exclude"),
    )


def _names(table: dict[str, Any], key: str) -> tuple[str, ...]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"[calendar] {key} must be a list of calendar names or ids")
    return tuple(v.strip() for v in value if v.strip())


def client_ids(client_file: Path) -> tuple[str, str]:
    """The installed-app OAuth client's id and secret from the JSON Google gives out."""
    try:
        raw = json.loads(client_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read the OAuth client file {client_file}: {exc}") from exc
    client = raw.get("installed") if isinstance(raw, dict) else None
    if not isinstance(client, dict) or not client.get("client_id"):
        raise ConfigError(f"{client_file} is not a Desktop app OAuth client (no 'installed')")
    return str(client["client_id"]), str(client.get("client_secret", ""))
