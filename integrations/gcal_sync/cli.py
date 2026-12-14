"""`gcal-sync` — connect and run the Google Calendar · Tasks bridge (ADR-024 · ADR-025).

    python -m integrations.gcal_sync [--data DIR] auth | once [--force] | run | status | unlink
        | import tasks --dry-run [--pair GTASK=T-n] [--new GTASK] | --apply --plan HASH
        | --undo HASH | retire-calendar --dry-run | --apply

- `auth` — stores the Atrium token (asked once, hidden), runs Google's installed-app OAuth flow in
  the browser, stores the refresh token in the keychain and, with `[calendar_tasks]` on, makes the
  dedicated calendar.
- `once` — one sync cycle of each part that is on: tasks ↔ the dedicated calendar
  (`[calendar_tasks]`, ADR-024) and tasks ↔ Google Tasks (`[google_tasks]`, ADR-025 ④). `--force`
  lets a cycle that would change more than the limit go ahead.
- `run` — a cycle every 60 seconds; on an error it waits longer each time (up to 15 minutes). It
  stops — and leaves one Atrium task "[to:<notify_to>] Google Calendar sync stopped" — when Google
  access is lost or a cycle would change too many tasks; a stop is a clean exit (code 0), so a
  launchd agent with `KeepAlive.SuccessfulExit = false` stays down until someone looks. A part
  whose Google scope the owner left out at consent is skipped and the others keep running
  (`scopes.py`, ADR-025 ⑧); with every part that is on skipped, the bridge stops.
- `status` — last success, last error, number of pairs, parts off for a missing scope.
- `unlink` — forgets the pairs and cursors; the calendar stays in Google.
- `import tasks` — the first pairing with Google Tasks, planned, reviewed and applied by the plan's
  hash; undone by it too (`tasks_import.py`, ADR-025 ⑦). Run it with the agent stopped.
- `retire-calendar` — forget the calendar pairs, then delete the dedicated calendar
  (`retire.py`, ADR-025 ⑨).
"""

import argparse
import getpass
import logging
import os
import sys
import time
from collections.abc import Callable, Coroutine
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, cast

import anyio

from integrations.gcal_sync import calendar_cli, retire, scopes
from integrations.gcal_sync.atrium_mcp import (
    AtriumError,
    AtriumRefused,
    AtriumUnavailable,
    TasksAtrium,
    connect,
)
from integrations.gcal_sync.calendar_engine import EventsAtrium, ReaderReport, ReaderStop
from integrations.gcal_sync.config import Config, ConfigError, client_ids, load
from integrations.gcal_sync.engine import NotLinked, Report, SafetyStop, SyncEngine
from integrations.gcal_sync.google import (
    Calendar,
    GoogleAuthLost,
    GoogleError,
    GoogleScopeMissing,
)
from integrations.gcal_sync.google_calendars import CalendarSource
from integrations.gcal_sync.google_session import Consent, Grant
from integrations.gcal_sync.google_tasks import GoogleTasks
from integrations.gcal_sync.secret_store import (
    ATRIUM_TOKEN,
    GOOGLE_REFRESH_TOKEN,
    SecretStore,
    SecretUnavailable,
    open_store,
)
from integrations.gcal_sync.state import (
    CALENDAR_ID,
    CALENDAR_RETIRED_AT,
    GTASKS_FULL_AT,
    LAST_ERROR,
    LAST_ERROR_AT,
    LAST_SUCCESS,
    STATE_FILE,
    STOP_NOTICE,
    StateStore,
)
from integrations.gcal_sync.tasks_engine import TasksSync
from integrations.gcal_sync.tasks_import import (
    Choices,
    Importer,
    ImportRefused,
    describe,
    plan_json,
)

PROG = "gcal-sync"
DATA_ENV = "ATRIUM_DATA"
DEFAULT_DATA = "data"
EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_STOPPED = 0, 1, 2, 3
MAX_BACKOFF_SECONDS = 900
STOP_TITLE = "[to:{to}] Google Calendar sync stopped"
PART_OFF_TITLE = "[to:{to}] Google sync: a part is off (permission not granted)"
NOTICE_GOOGLE = "google-access"
NOTICE_SAFETY = "safety-stop"
_log = logging.getLogger("integrations.gcal_sync")


class NotAuthorized(Exception):
    """A secret is missing — run `gcal-sync auth`."""


class NothingOn(Exception):
    """Neither part is switched on in the settings — the bridge would do nothing."""


# Errors that retrying will not fix: the loop stops and waits for a person (RUNBOOK §6.27).
STOPS = (
    SafetyStop,
    ReaderStop,
    GoogleAuthLost,
    AtriumRefused,
    NotLinked,
    NotAuthorized,
    NothingOn,
    SecretUnavailable,
    ConfigError,
)


class Outcome(Enum):
    OK = "ok"
    FAILED = "failed"  # try again later
    STOPPED = "stopped"  # stop the loop: someone has to look


def _browser_authorize(client_file: Path, wanted: tuple[str, ...]) -> Consent:
    from integrations.gcal_sync.google_oauth import browser_authorize

    return browser_authorize(client_file, wanted)


def _rest_calendar(grant: Grant) -> Calendar:
    from integrations.gcal_sync.google_session import rest_calendar

    return rest_calendar(grant)


def _rest_calendars(grant: Grant) -> CalendarSource:
    from integrations.gcal_sync.google_session import rest_calendars

    return rest_calendars(grant)


def _rest_tasks(grant: Grant) -> GoogleTasks:
    from integrations.gcal_sync.google_session import rest_tasks

    return rest_tasks(grant)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Tools:
    """What the commands reach the world through; the tests swap in fakes."""

    open_secrets: Callable[[Config], SecretStore] = lambda c: open_store(c.data, c.secret_store)
    authorize: Callable[[Path, tuple[str, ...]], Consent] = _browser_authorize
    calendar: Callable[[Grant], Calendar] = _rest_calendar
    tasks: Callable[[Grant], GoogleTasks] = _rest_tasks
    calendars: Callable[[Grant], CalendarSource] = _rest_calendars
    atrium: Callable[[str, str], AbstractAsyncContextManager[TasksAtrium]] = field(
        default=lambda url, token: connect(url, token)
    )
    ask_secret: Callable[[str], str] = getpass.getpass
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], datetime] = _now


def _stamp(tools: Tools) -> str:
    return tools.now().isoformat(timespec="seconds").replace("+00:00", "Z")


def _state(config: Config) -> StateStore:
    return StateStore(config.folder / STATE_FILE)


def _grant(config: Config, secrets: SecretStore, state: StateStore) -> Grant:
    """The stored grant, refreshed for the configured scopes Google granted (ADR-025 ⑧)."""
    refresh = secrets.get(GOOGLE_REFRESH_TOKEN)
    if not refresh:
        raise NotAuthorized("no Google grant stored: run `gcal-sync auth`")
    client_id, client_secret = client_ids(config.client_file)
    return Grant(client_id, client_secret, refresh, scopes.grant_scopes(config, state))


def _atrium_token(secrets: SecretStore) -> str:
    token = secrets.get(ATRIUM_TOKEN)
    if not token:
        raise NotAuthorized("no Atrium token stored: run `gcal-sync auth`")
    return token


# --- auth ----------------------------------------------------------------------------------------


async def _check_atrium(config: Config, tools: Tools, token: str) -> None:
    async with tools.atrium(config.atrium_url, token) as atrium:
        await atrium.head()


def auth(config: Config, tools: Tools, new_atrium_token: bool) -> int:
    secrets = tools.open_secrets(config)
    client_ids(config.client_file)  # fail before the browser opens
    token = None if new_atrium_token else secrets.get(ATRIUM_TOKEN)
    if not token:
        prompt = f"Atrium token (write scope) for {config.atrium_url}: "
        token = tools.ask_secret(prompt).strip()
        if not token:
            raise NotAuthorized("no Atrium token given")
    anyio.run(_check_atrium, config, tools, token)
    secrets.set(ATRIUM_TOKEN, token)
    print("Opening the browser for Google — sign in and allow access to the calendar and tasks.")
    consent = tools.authorize(config.client_file, config.scopes)
    secrets.set(GOOGLE_REFRESH_TOKEN, consent.refresh_token)
    state = _state(config)
    try:
        scopes.remember_grant(state, consent.granted)
        for off in scopes.parts_off(config, state):
            print(f"warning: {off.reason()} — {off.fix()}")
        linked = _link_calendar(config, tools, secrets, state)
        for key in (STOP_NOTICE, LAST_ERROR, LAST_ERROR_AT):
            state.put(key, None)
    finally:
        state.close()
    print(
        f"linked: {linked} · Atrium {config.atrium_url} as {config.member} · secrets in "
        f"{secrets.where}"
    )
    print(f"next: {PROG} once, then load the launchd agent (RUNBOOK)")
    return EXIT_OK


def _link_calendar(config: Config, tools: Tools, secrets: SecretStore, state: StateStore) -> str:
    """Make the dedicated calendar the first time, when that part is on; what was linked."""
    parts = ["Google Tasks"] if config.google_tasks else []
    if not config.calendar_tasks:
        return " · ".join(parts) or "nothing (no part is on)"
    if scopes.is_off(config, state, scopes.PART_CALENDAR):
        return " · ".join(["calendar part off (scope not granted)", *parts])
    made = not state.get(CALENDAR_ID)
    if made:
        calendar = tools.calendar(_grant(config, secrets, state))
        state.put(
            CALENDAR_ID,
            config.calendar_id or calendar.create_calendar(config.calendar_name, config.time_zone),
        )
    what = "made" if made and not config.calendar_id else "kept"
    return " · ".join([f'calendar "{config.calendar_name}" {what}', *parts])


# --- one cycle -----------------------------------------------------------------------------------


async def _cycle(config: Config, tools: Tools, state: StateStore, force: bool) -> Report:
    """One cycle of each part that is on — the calendar first, then Google Tasks. A part that
    stops (a safety stop, lost access) stops the cycle; the other part's cursors stay put. A part
    whose Google scope was not granted is skipped and the others run (ADR-025 ⑧); with none left,
    the bridge stops."""
    if not (config.calendar_tasks or config.google_tasks or config.calendar_read):
        raise NothingOn(
            "no part is on: set [google_tasks] enabled = true and/or [calendar] enabled = true "
            "(or, until the dedicated calendar is retired, [calendar_tasks] enabled = true) in "
            "gcal-sync.toml"
        )
    _check_some_part_runs(config, state)
    secrets = tools.open_secrets(config)
    grant = _grant(config, secrets, state)
    report = Report()
    async with tools.atrium(config.atrium_url, _atrium_token(secrets)) as atrium:
        if config.calendar_tasks and not scopes.is_off(config, state, scopes.PART_CALENDAR):
            engine = SyncEngine(tools.calendar(grant), atrium, state, config.settings())
            await _run_part(report, state, scopes.PART_CALENDAR, engine.run_cycle(force))
        if config.google_tasks and not scopes.is_off(config, state, scopes.PART_TASKS):
            tasks = TasksSync(tools.tasks(grant), atrium, state, config.tasks_settings())
            await _run_part(report, state, scopes.PART_TASKS, tasks.run_cycle(force))
        if config.calendar_read and not scopes.is_off(config, state, scopes.PART_READER):
            events = cast(EventsAtrium, atrium)
            read = calendar_cli.reader(config, tools.calendars(grant), events, state, tools.now)
            await _run_part(report, state, scopes.PART_READER, _as_report(read.run_cycle()))
    _check_some_part_runs(config, state)
    return report


async def _as_report(cycle: Coroutine[Any, Any, ReaderReport]) -> Report:
    found = await cycle
    return Report(dict(found.counts), list(found.skipped))


def _check_some_part_runs(config: Config, state: StateStore) -> None:
    """Every part that is on lacks its scope: stop as for lost access (ADR-025 ⑧)."""
    off = scopes.parts_off(config, state)
    if off and len(off) == len(scopes.needed(config)):
        reasons = "; ".join(o.reason() for o in off)
        raise GoogleScopeMissing(f"{reasons} — run `gcal-sync auth` and tick them")


async def _run_part(
    report: Report, state: StateStore, part: str, cycle: Coroutine[Any, Any, Report]
) -> None:
    try:
        _add(report, await cycle)
    except GoogleScopeMissing as exc:
        _log.error("the %s part is off: %s", part, exc)
        scopes.turn_off(state, part)


def _add(total: Report, part: Report) -> None:
    for kind, n in part.counts.items():
        total.counts[kind] = total.counts.get(kind, 0) + n
    total.skipped.extend(part.skipped)
    total.errors.extend(part.errors)


def _summary(report: Report) -> str:
    parts = [f"{kind} {n}" for kind, n in sorted(report.counts.items())] or ["no changes"]
    parts += [f"skipped {len(report.skipped)}"] if report.skipped else []
    parts += [f"refused {len(report.errors)}"] if report.errors else []
    return " · ".join(parts)


def _record_error(state: StateStore, tools: Tools, message: str) -> None:
    state.put(LAST_ERROR, message)
    state.put(LAST_ERROR_AT, _stamp(tools))


async def _leave_notice(config: Config, tools: Tools, reason: str, kind: str) -> None:
    fields = {
        "title": STOP_TITLE.format(to=config.notify_to),
        "description": f"{reason}\n\nCheck `{PROG} status`, fix the cause (RUNBOOK), then start "
        "the bridge again.",
        "status": "ready",
        "priority": "p1",
    }
    await _leave_task(config, tools, fields, f"gcal-stop:{kind}:{_stamp(tools)}")


async def _leave_task(config: Config, tools: Tools, fields: dict[str, str], key: str) -> None:
    secrets = tools.open_secrets(config)
    async with tools.atrium(config.atrium_url, _atrium_token(secrets)) as atrium:
        await atrium.create_task(fields, key)


def _stop(config: Config, tools: Tools, state: StateStore, exc: Exception) -> None:
    """Record why the bridge stops and, for lost Google access or a safety stop, leave one
    Atrium task — once per stop, until a cycle succeeds again."""
    reason = f"Google Calendar sync stopped: {exc}"
    _log.error("%s", reason)
    _record_error(state, tools, reason)
    kind = NOTICE_GOOGLE if isinstance(exc, GoogleAuthLost) else NOTICE_SAFETY
    if not isinstance(exc, GoogleAuthLost | SafetyStop) or state.get(STOP_NOTICE) == kind:
        return
    try:
        anyio.run(_leave_notice, config, tools, reason, kind)
    except (AtriumUnavailable, AtriumError, NotAuthorized, SecretUnavailable) as notice_error:
        _log.warning("could not leave the stop notice in Atrium: %s", notice_error)
        return
    state.put(STOP_NOTICE, kind)


def attempt(config: Config, tools: Tools, state: StateStore, force: bool = False) -> Outcome:
    """One cycle with its bookkeeping: success, a failure to retry, or a stop."""
    try:
        report = anyio.run(_cycle, config, tools, state, force)
    except STOPS as exc:
        _stop(config, tools, state, exc)
        return Outcome.STOPPED
    except (GoogleError, AtriumUnavailable, AtriumError) as exc:
        _log.warning("cycle failed, will retry: %s", exc)
        _record_error(state, tools, f"{type(exc).__name__}: {exc}")
        return Outcome.FAILED
    state.put(LAST_SUCCESS, _stamp(tools))
    for key in (LAST_ERROR, LAST_ERROR_AT, STOP_NOTICE):
        state.put(key, None)
    _log.info("cycle done: %s", _summary(report))
    _notice_parts_off(config, tools, state)
    return Outcome.OK


def _notice_parts_off(config: Config, tools: Tools, state: StateStore) -> None:
    """Leave one Atrium task when a part is off for a missing scope while the rest runs — once
    per set of parts, until the next `auth` (ADR-025 ⑧)."""
    off = scopes.parts_off(config, state)
    noticed = scopes.SEPARATOR.join(o.part for o in off)
    if not off or state.get(scopes.PARTS_NOTICE) == noticed:
        return
    lines = [f"{o.reason()}.\nFix: {o.fix()}." for o in off]
    for line in lines:
        _log.warning("%s", line.replace("\n", " "))
    fields = {
        "title": PART_OFF_TITLE.format(to=config.notify_to),
        "description": "\n\n".join(lines) + "\n\nThe other parts keep running. Check "
        f"`{PROG} status`.",
        "status": "ready",
        "priority": "p1",
    }
    try:
        anyio.run(_leave_task, config, tools, fields, f"gcal-part-off:{noticed}:{_stamp(tools)}")
    except (AtriumUnavailable, AtriumError, NotAuthorized, SecretUnavailable) as notice_error:
        _log.warning("could not leave the part-off notice in Atrium: %s", notice_error)
        return
    state.put(scopes.PARTS_NOTICE, noticed)


def once(config: Config, tools: Tools, force: bool) -> int:
    state = _state(config)
    try:
        outcome = attempt(config, tools, state, force)
    finally:
        state.close()
    return {Outcome.OK: EXIT_OK, Outcome.FAILED: EXIT_ERROR, Outcome.STOPPED: EXIT_STOPPED}[outcome]


def delay(config: Config, failures: int) -> float:
    """The wait before the next cycle: the interval, doubled per failure in a row (max 15 min)."""
    if failures == 0:
        return float(config.interval_seconds)
    return float(min(config.interval_seconds * 2**failures, MAX_BACKOFF_SECONDS))


def run(config: Config, tools: Tools, max_cycles: int | None = None) -> int:
    state = _state(config)
    failures = cycles = 0
    try:
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            outcome = attempt(config, tools, state)
            if outcome is Outcome.STOPPED:
                return EXIT_OK  # a deliberate stop: launchd leaves it down
            failures = 0 if outcome is Outcome.OK else failures + 1
            tools.sleep(delay(config, failures))
    finally:
        state.close()
    return EXIT_OK


# --- status · unlink -----------------------------------------------------------------------------


def status(config: Config, tools: Tools) -> int:
    state = _state(config)
    secrets = tools.open_secrets(config)
    try:
        linked = state.get(CALENDAR_ID)
        on = "on" if config.calendar_tasks else "off ([calendar_tasks] enabled = false)"
        print(f"calendar part: {on}")
        retired = state.get(CALENDAR_RETIRED_AT)
        shown = f"linked ({config.calendar_name})" if linked else "not linked"
        print(f"calendar: {shown}{f' · retired {retired}' if retired else ''}")
        on = "on" if config.google_tasks else "off ([google_tasks] enabled = false)"
        print(f"google tasks part: {on} · last full check: {state.get(GTASKS_FULL_AT) or 'never'}")
        on = "on" if config.calendar_read else "off ([calendar] enabled = false)"
        print(f"calendar reading part: {on} · event copies: {state.copy_count()}")
        for off in scopes.parts_off(config, state):
            print(f"not running: {off.reason()} — {off.fix()}")
        print(f"last success: {state.get(LAST_SUCCESS) or 'never'}")
        error = state.get(LAST_ERROR)
        print(f"last error: {f'{error} (at {state.get(LAST_ERROR_AT)})' if error else 'none'}")
        print(f"pairs: {state.count()} event · {state.gtask_count()} google task")
        stopped = state.get(STOP_NOTICE)
        if stopped:
            print(f"stopped: {stopped} (a notice task was left in Atrium)")
        held = [n for n in (GOOGLE_REFRESH_TOKEN, ATRIUM_TOKEN) if secrets.get(n)]
        print(f"secrets in {secrets.where}: {', '.join(held) or 'none'}")
    finally:
        state.close()
    return EXIT_OK


def unlink(config: Config, tools: Tools, forget_secrets: bool) -> int:
    state = _state(config)
    try:
        gone = state.forget_all()
    finally:
        state.close()
    print(f"forgot {gone} pairs and the calendar link; the calendar and tasks stay in Google")
    if forget_secrets:
        secrets = tools.open_secrets(config)
        for name in (GOOGLE_REFRESH_TOKEN, ATRIUM_TOKEN):
            secrets.delete(name)
        print(f"removed the stored tokens from {secrets.where}")
    print("to revoke Google access, remove the app in your Google account's security settings")
    return EXIT_OK


# --- import tasks · retire-calendar -------------------------------------------------------------


def _choices(pairs: list[str], new: list[str]) -> Choices:
    settled: list[tuple[str, str]] = []
    for text in pairs:
        gtask_id, sign, task_id = text.partition("=")
        if not sign or not gtask_id.strip() or not task_id.strip():
            raise ImportRefused(f"--pair takes GTASK=T-n, not {text!r}")
        settled.append((gtask_id.strip(), task_id.strip()))
    return Choices(tuple(settled), tuple(g.strip() for g in new))


async def _import(config: Config, tools: Tools, args: argparse.Namespace) -> int:
    if not config.google_tasks:
        raise ConfigError(
            "import tasks needs [google_tasks] enabled = true and an `auth` with the tasks scope "
            "(keep the agent stopped until the import is done)"
        )
    secrets = tools.open_secrets(config)
    state = _state(config)
    try:
        if scopes.is_off(config, state, scopes.PART_TASKS):
            raise ConfigError(
                "Google did not grant the tasks scope: run `gcal-sync auth` and tick it first"
            )
        google = tools.tasks(_grant(config, secrets, state))
        async with tools.atrium(config.atrium_url, _atrium_token(secrets)) as atrium:
            importer = Importer(google, atrium, state, config.tasks_settings(), config.folder)
            return await _import_with(importer, tools, args)
    finally:
        state.close()


async def _import_with(importer: Importer, tools: Tools, args: argparse.Namespace) -> int:
    if args.undo:
        done = await importer.undo(args.undo, _stamp(tools))
        print(
            f"deleted {len(done.deleted)} Google tasks the import made · put back "
            f"{len(done.restored)} of your Google tasks · left {len(done.left)} edited since"
        )
        if done.made:
            print(
                f"tasks the import made in Atrium: {', '.join(done.made)} — withdraw them in "
                "the console (Activity, Undo) if they should go too"
            )
        return EXIT_OK
    if args.apply:
        record = await importer.apply(args.plan)
        print(
            f"applied plan {record.plan}: {len(record.created)} tasks made · "
            f"{len(record.paired)} paired · {len(record.uploaded)} Google tasks made"
        )
        print(f"undo with: {PROG} import tasks --undo {record.plan}")
        return EXIT_OK
    name, path, plan = await importer.dry_run(_choices(args.pair, args.new))
    print(f"import plan {name} (nothing was written) — {path}")
    print("\n".join(describe(plan_json(plan))))
    if plan.ambiguous:
        print(
            "settle each ambiguous item with --pair GTASK=T-n or --new GTASK in a new dry run; "
            "until then the plan cannot be applied"
        )
    else:
        print(f"apply with: {PROG} import tasks --apply --plan {name}")
    return EXIT_OK


def import_tasks(config: Config, tools: Tools, args: argparse.Namespace) -> int:
    if args.apply and not args.plan:
        raise ImportRefused("--apply needs --plan HASH (from the dry run)")
    if (args.pair or args.new) and not args.dry_run:
        raise ImportRefused("--pair and --new belong to a dry run")
    return anyio.run(_import, config, tools, args)


def _reader_source(config: Config, tools: Tools, state: StateStore) -> CalendarSource:
    if scopes.is_off(config, state, scopes.PART_READER) or not config.calendar_read:
        raise ConfigError(
            "reading calendars needs [calendar] enabled = true and an `auth` granting the "
            "calendar list and events read permissions (RUNBOOK §6.31)"
        )
    return tools.calendars(_grant(config, tools.open_secrets(config), state))


def list_calendars(config: Config, tools: Tools) -> int:
    state = _state(config)
    try:
        source = _reader_source(config, tools, state)
        print("\n".join(calendar_cli.calendars_lines(config, source, tools.now())))
    finally:
        state.close()
    return EXIT_OK


async def _import_calendar(config: Config, tools: Tools, args: argparse.Namespace) -> int:
    state = _state(config)
    try:
        source = _reader_source(config, tools, state)
        if args.dry_run:
            plan = calendar_cli.reader(config, source, None, state, tools.now).plan()
            print("\n".join(calendar_cli.plan_lines(plan)))
            return EXIT_OK
        secrets = tools.open_secrets(config)
        async with tools.atrium(config.atrium_url, _atrium_token(secrets)) as atrium:
            events = cast(EventsAtrium, atrium)
            read = calendar_cli.reader(config, source, events, state, tools.now)
            done = await read.apply(calendar_cli.checked(read.plan(), args.plan))
        print(f"applied calendar plan {args.plan}: {_summary(Report(dict(done.counts)))}")
        return EXIT_OK
    finally:
        state.close()


def import_calendar(config: Config, tools: Tools, args: argparse.Namespace) -> int:
    if args.undo or args.pair or args.new:
        raise ImportRefused("import calendar takes only --dry-run, or --apply --plan HASH")
    return anyio.run(_import_calendar, config, tools, args)


def retire_calendar(config: Config, tools: Tools, apply: bool) -> int:
    state = _state(config)
    try:
        planned = retire.plan(config, state)
        problems = retire.blockers(config, planned)
        if not apply:
            print("retire-calendar plan (nothing was written):")
            print("\n".join(retire.describe(config, planned)))
            for problem in problems:
                print(f"before --apply: {problem}")
            return EXIT_OK

        def calendar() -> Calendar:
            return tools.calendar(_grant(config, tools.open_secrets(config), state))

        done = retire.apply(config, state, calendar, _stamp(tools))
        print("\n".join(retire.done(config, done)))
    finally:
        state.close()
    return EXIT_OK


# --- entry -------------------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog=PROG, description="Google Calendar · Tasks sync bridge (ADR-024 · ADR-025)"
    )
    top.add_argument(
        "--data",
        type=Path,
        default=Path(os.environ.get(DATA_ENV, DEFAULT_DATA)),
        help=f"Atrium data folder (default: ${DATA_ENV} or ./{DEFAULT_DATA})",
    )
    commands = top.add_subparsers(dest="command", required=True)
    auth_cmd = commands.add_parser("auth", help="connect Google and store the tokens")
    auth_cmd.add_argument("--new-atrium-token", action="store_true", help="ask for it again")
    once_cmd = commands.add_parser("once", help="one sync cycle")
    once_cmd.add_argument("--force", action="store_true", help="go past the change limit")
    run_cmd = commands.add_parser("run", help="a cycle every interval, until stopped")
    run_cmd.add_argument("--max-cycles", type=int, default=None, help=argparse.SUPPRESS)
    commands.add_parser("status", help="last success, last error, pairs")
    commands.add_parser("calendars", help="every calendar: name, access, read or not, events")
    unlink_cmd = commands.add_parser("unlink", help="forget the pairing; keep the calendar")
    unlink_cmd.add_argument("--forget-secrets", action="store_true", help="also drop the tokens")
    _import_parser(commands)
    retire_cmd = commands.add_parser(
        "retire-calendar", help="forget the calendar pairs, then delete the dedicated calendar"
    )
    retire_mode = retire_cmd.add_mutually_exclusive_group(required=True)
    retire_mode.add_argument("--dry-run", action="store_true", help="say what it would do")
    retire_mode.add_argument("--apply", action="store_true", help="do it")
    return top


def _import_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    cmd = commands.add_parser("import", help="first pairing with Google Tasks (plan, apply, undo)")
    cmd.add_argument("what", choices=["tasks", "calendar"])
    mode = cmd.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="write a plan file; nothing else")
    mode.add_argument("--apply", action="store_true", help="apply the plan named by --plan")
    mode.add_argument("--undo", metavar="HASH", help="undo the import of that plan")
    cmd.add_argument("--plan", metavar="HASH", help="the plan's hash from the dry run")
    cmd.add_argument("--pair", action="append", default=[], metavar="GTASK=T-n")
    cmd.add_argument("--new", action="append", default=[], metavar="GTASK")


def dispatch(args: argparse.Namespace, config: Config, tools: Tools) -> int:
    if args.command == "auth":
        return auth(config, tools, args.new_atrium_token)
    if args.command == "once":
        return once(config, tools, args.force)
    if args.command == "run":
        return run(config, tools, args.max_cycles)
    if args.command == "status":
        return status(config, tools)
    if args.command == "calendars":
        return list_calendars(config, tools)
    if args.command == "import" and args.what == "calendar":
        return import_calendar(config, tools, args)
    if args.command == "import":
        return import_tasks(config, tools, args)
    if args.command == "retire-calendar":
        return retire_calendar(config, tools, args.apply)
    return unlink(config, tools, args.forget_secrets)


def main(argv: list[str] | None = None, tools: Tools | None = None) -> int:
    args = parser().parse_args(argv)
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        return dispatch(args, load(args.data.expanduser().resolve()), tools or Tools())
    except (
        ConfigError,
        NotAuthorized,
        SecretUnavailable,
        AtriumUnavailable,
        AtriumError,
        GoogleError,
        NothingOn,
        ImportRefused,
        retire.RetireRefused,
    ) as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
