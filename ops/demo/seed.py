"""Fill a new data folder with the demo workspace — invented content only (#190 · RUNBOOK §6.23).

    uv run python -m ops.demo.seed <folder> [--lang en|ko] [--timezone TZ] [--base-url URL]
                                   [--now ISO] [--seed N]

`<folder>` is missing or empty — the seed then writes its config (company, language, time zone,
address, quick-note inbox) and makes the workspace — or was just made by `atrium init`, whose config
is kept. Anything else is refused and no record or config is changed: a folder with a page, a task,
more than the first admin, any later change, an access token or an OAuth client, and a folder that
is not Atrium's. (SQLite may leave `-wal` and `-shm` files beside a database it has read.) The
folder is always named; `$ATRIUM_DATA` and `./data` are never used.

Every record goes through the write function with a clock set to its moment, so the checks, the
change log and the search index are the real ones. The same `--now`, `--seed`, `--lang` and
`--timezone` give the same records. Seed on the day of the demo: due dates count from `--now`.
"""

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from atrium.app.web.activity_pages import SEEN_PREF
from atrium.app.wiring import Platform, prepare, read_config
from atrium.core.config.datafolder import prepare_data_folder
from atrium.core.config.loader import ConfigError
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.service import BootstrapMember, Rejected, Service, bootstrap_members
from atrium.core.store.compat import UnsupportedSQLiteError
from atrium.core.store.connection import StoreError, open_db
from atrium.core.store.migrate import MigrationError, migrate
from atrium.core.store.page_audit import open_read_only
from ops.demo.content import LANGUAGES, Content, load
from ops.demo.plan import DAYS, Planner, Step, numbered, with_ids

DEFAULT_TIMEZONE = "America/Chicago"
DEFAULT_BASE_URL = "http://127.0.0.1:8791"
DEFAULT_SEED = 190
OWNER_EMAIL = "owner@example.com"
INBOX = "inbox"  # the page key of the quick-note inbox
REVIEWED = timedelta(hours=24)  # older agent changes count as seen, so Review shows the last day
# Rows after `atrium init` with one admin. Issuing a token or registering a client makes no commit.
AFTER_INIT = {
    "pages": 0,
    "tasks": 0,
    "persons": 1,
    "commits": 1,
    "personal_tokens": 0,
    "oauth_clients": 0,
}
CONFIG = """\
# Written by ops/demo/seed.py — a demo workspace with invented content (RUNBOOK §6.23).
[company]
name = {company}
timezone = {timezone}
default_locale = "{language}"

[server]
base_url = {base_url}

[types]
enabled = ["page"]

[mcp]
instructions = {instructions}

[capture]
inbox = "{inbox}"

[[bootstrap.users]]
name = {owner}
email = "{email}"
role = "admin"
"""
_EXPECTED_ERRORS = (
    ConfigError,
    MigrationError,
    StoreError,
    UnsupportedSQLiteError,
    Rejected,
    OSError,
)


class SeedError(ValueError):
    """The folder cannot be seeded — the message says why."""


class SetClock:
    """The service's clock: whatever moment the seed sets."""

    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


def is_new(root: Path) -> bool:
    """Whether the folder is missing or empty. An `atrium init` folder with nothing in it but the
    first admin is not new but may be seeded; everything else raises `SeedError`."""
    if not root.exists() or (root.is_dir() and not any(root.iterdir())):
        return True
    folder = DataFolder(root)
    if not folder.db.is_file() or not folder.config_file.is_file():
        raise SeedError(f"{root} is not empty and not a data folder made by `atrium init`")
    try:
        with closing(open_read_only(folder.db)) as conn:
            found = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in AFTER_INIT}
            admins = conn.execute("SELECT id FROM persons WHERE role = 'admin'").fetchall()
    except sqlite3.DatabaseError as exc:
        raise SeedError(f"{folder.db} cannot be read ({exc}) — name a new folder") from exc
    if found != AFTER_INIT or admins != [("P-1",)]:
        counts = ", ".join(f"{n} {t.replace('_', ' ')}" for t, n in found.items() if n)
        raise SeedError(f"{root} already holds a workspace ({counts}) — name a new folder")
    return False


def config_text(
    content: Content, language: str, timezone: str, base_url: str, ids: dict[str, str]
) -> str:
    words = content.workspace
    quoted = {
        "company": words["company"],
        "timezone": timezone,
        "base_url": base_url,
        "instructions": words["instructions"],
        "owner": words["owner"],
    }  # a JSON string is a TOML basic string
    return CONFIG.format(
        **{name: json.dumps(value, ensure_ascii=False) for name, value in quoted.items()},
        language=language,
        inbox=ids[INBOX],
        email=OWNER_EMAIL,
    )


def command(n: int, step: Step, ids: dict[str, str]) -> Command:
    """The step as the owner's command — through an AI client (`mcp`) or the console (`web`)."""
    args: dict[str, JsonValue] = {}
    for name, value in step.args.items():
        if name in ("parent", "assignee", "owed_to", "to") and value is not None:
            args[name] = ids[value]
        elif name in ("body", "description"):
            args[name] = with_ids(value, ids)
        else:
            args[name] = value
    target: str | None = ids[step.key]
    if step.action.endswith(".create"):
        target = None
    elif step.action == "link.add":
        args["from"], target = ids[step.key], None
    via = Via.WEB if step.client is None else Via.MCP
    return Command(f"demo:{n}", step.action, ids["owner"], via, step.client, target, args=args)


def write(service: Service, clock: SetClock, steps: Sequence[Step], now: datetime) -> None:
    ids, seen = numbered(list(steps)), 0
    for n, step in enumerate(steps, 1):
        clock.at = step.at
        applied = service.apply(command(n, step, ids))
        if step.action.endswith(".create") and applied.target != ids[step.key]:
            raise SeedError(f"{step.key} became {applied.target}, not {ids[step.key]}")
        if step.at < now - REVIEWED:
            seen = applied.seq
    service.set_user_pref(ids["owner"], SEEN_PREF, str(seen))


def seed(
    root: Path,
    language: str = "en",
    now: datetime | None = None,
    value: int = DEFAULT_SEED,
    timezone: str | None = None,
    base_url: str | None = None,
) -> int:
    """Seed the folder and return how many commits were written."""
    new, folder, platform = is_new(root), DataFolder(root), prepare()
    if not new:
        if timezone is not None or base_url is not None:
            raise SeedError("the folder has its own config — set the time zone and address there")
        timezone = read_config(folder.config_file, platform).company.timezone
    timezone = timezone or DEFAULT_TIMEZONE
    now, content = now or datetime.now(UTC), load(language)
    steps = Planner(content, now, ZoneInfo(timezone), value).run()
    if new:
        address = base_url or DEFAULT_BASE_URL
        text = config_text(content, language, timezone, address, numbered(steps))
        prepare_data_folder(folder)
        folder.config_file.write_text(text, encoding="utf-8")
    _fill(folder, platform, steps, now)
    return len(steps)


def _fill(folder: DataFolder, platform: Platform, steps: list[Step], now: datetime) -> None:
    config, clock = read_config(folder.config_file, platform), SetClock(now - timedelta(days=DAYS))
    with closing(open_db(folder.db)) as conn:
        migrate(conn, folder.backups_dir)
        types, home = config.enabled_types, config.server.base_url
        service = Service(conn, platform.registry, types, clock=clock, base_url=home)
        members = [BootstrapMember(u.name, u.email, u.role) for u in config.bootstrap_users]
        bootstrap_members(service, members)  # does nothing after `atrium init`
        write(service, clock, steps, now)


def _moment(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise argparse.ArgumentTypeError("give the offset too, e.g. 2026-01-15T08:00-06:00")
    return moment


def _timezone(text: str) -> str:
    try:
        return ZoneInfo(text).key
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise argparse.ArgumentTypeError(f"unknown time zone {text!r}") from None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ops.demo.seed", description="Fill a new data folder with invented content"
    )
    parser.add_argument("folder", type=Path, help="a new folder, or one just made by `atrium init`")
    parser.add_argument("--lang", choices=LANGUAGES, default=LANGUAGES[0], help="content language")
    parser.add_argument("--now", type=_moment, help="the seeding moment (default: the real time)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="the seed value")
    parser.add_argument(
        "--timezone", type=_timezone, help=f"new folder only (default: {DEFAULT_TIMEZONE})"
    )
    parser.add_argument("--base-url", help=f"new folder only (default: {DEFAULT_BASE_URL})")
    args = parser.parse_args(argv)
    root = args.folder.resolve()
    try:
        count = seed(root, args.lang, args.now, args.seed, args.timezone, args.base_url)
    except (SeedError, *_EXPECTED_ERRORS) as exc:
        print(f"demo seed: {exc}", file=sys.stderr)
        return 1
    print(f"seeded {root}: {count} changes over {DAYS} days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
