"""`gcal-sync auth · once · run · status · unlink` with a fake Google and a real Atrium (ADR-024).

Atrium is the real app on a synthetic data folder; every connection the CLI opens gets a freshly
assembled in-process server on that folder (as if the server restarted), reached over an ASGI
transport — no network. Google is `tests/gcal_fakes.py`; the browser OAuth flow and the keychain are
fakes too.
"""

import json
import stat
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from gcal_fakes import CALENDAR_ID, FakeCalendar
from gtasks_fakes import FakeTasks

from atrium.app.wiring import assemble
from atrium.cli.main import main as atrium_main
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, TokenScope, Via
from integrations.gcal_sync import cli
from integrations.gcal_sync.atrium_mcp import McpAtrium, connect
from integrations.gcal_sync.config import ConfigError, client_ids, load
from integrations.gcal_sync.google_session import SCOPE_APP_CREATED, SCOPE_TASKS, Consent, Grant
from integrations.gcal_sync.secret_store import (
    ATRIUM_TOKEN,
    GOOGLE_REFRESH_TOKEN,
    FileStore,
    KeyringStore,
    SecretUnavailable,
    open_store,
)
from integrations.gcal_sync.state import STATE_FILE, StateStore

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"
REFRESH = "refresh-value-for-tests"
STOP_TITLE = "[to:Atrium admin] Google Calendar sync stopped"
CONFIG = """
[calendar_tasks]
enabled = true

[atrium]
url = "https://atrium.example.com/mcp"
member = "P-1"

[google]
client_file = "google-oauth-client.json"
"""
CLIENT = {"installed": {"client_id": "client-id.example", "client_secret": "client-value"}}


class MemorySecrets:
    """A keychain stand-in."""

    where = "a test keychain"

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)


@dataclass
class World:
    data: Path
    token: str
    calendar: FakeCalendar = field(default_factory=FakeCalendar)
    gtasks: FakeTasks = field(default_factory=FakeTasks)
    secrets: MemorySecrets = field(default_factory=MemorySecrets)
    typed: list[str] = field(default_factory=list)
    authorized: list[tuple[Path, tuple[str, ...]]] = field(default_factory=list)
    grants: list[Grant] = field(default_factory=list)
    sleeps: list[float] = field(default_factory=list)
    granted: tuple[str, ...] | None = None  # what the consent screen allows; None = all asked
    google_says_granted: bool = True  # False: Google's answer does not list the scopes
    atrium_down: int = 0  # the next N connections fail

    def tools(self) -> cli.Tools:
        return cli.Tools(
            open_secrets=lambda _config: self.secrets,
            authorize=self._authorize,
            calendar=self._calendar,
            tasks=self._tasks,
            atrium=self._atrium,
            ask_secret=lambda _prompt: self.typed.pop(0),
            sleep=self.sleeps.append,
            now=lambda: datetime(2026, 12, 12, 10, tzinfo=UTC),
        )

    def _authorize(self, client_file: Path, scopes: tuple[str, ...]) -> Consent:
        self.authorized.append((client_file, scopes))
        if not self.google_says_granted:
            return Consent(REFRESH, None)
        return Consent(REFRESH, scopes if self.granted is None else self.granted)

    def _calendar(self, grant: Grant) -> FakeCalendar:
        self.grants.append(grant)
        return self.calendar

    def _tasks(self, grant: Grant) -> FakeTasks:
        self.grants.append(grant)
        return self.gtasks

    @asynccontextmanager
    async def _atrium(self, url: str, token: str) -> AsyncIterator[McpAtrium]:
        if self.atrium_down:
            self.atrium_down -= 1
            async with connect("http://127.0.0.1:1/mcp", token, _Refused()) as never:
                yield never  # pragma: no cover — connect raises first
            return
        built = assemble(DataFolder(self.data))
        app = built.console.app()
        try:
            async with (
                app.router.lifespan_context(app),
                connect(url, token, httpx2.ASGITransport(app=app)) as atrium,
            ):
                yield atrium
        except BaseExceptionGroup as group:  # the lifespan's task group wraps what was raised
            raise _single(group) from None
        finally:
            built.service.conn.close()

    def cmd(self, *argv: str) -> int:
        return cli.main(["--data", str(self.data), *argv], self.tools())

    # --- Atrium as the owner sees it in the console --------------------------------------------

    def apply(self, action: str, target: str | None = None, **args: Any) -> str:
        built = assemble(DataFolder(self.data))
        try:
            command = Command(uuid4().hex, action, "P-1", Via.WEB, target=target, args=args)
            return built.service.apply(command).target
        finally:
            built.service.conn.close()

    def task_titles(self) -> list[str]:
        built = assemble(DataFolder(self.data))
        try:
            rows = built.service.conn.execute("SELECT title FROM tasks ORDER BY id").fetchall()
            return [str(r[0]) for r in rows]
        finally:
            built.service.conn.close()

    def statuses(self) -> list[str]:
        built = assemble(DataFolder(self.data))
        try:
            rows = built.service.conn.execute("SELECT status FROM tasks ORDER BY id").fetchall()
            return [str(r[0]) for r in rows]
        finally:
            built.service.conn.close()

    def config(self, text: str) -> None:
        (self.data / "config" / "gcal-sync.toml").write_text(text, "utf-8")

    def state(self) -> StateStore:
        return StateStore(self.data / "gcal-sync" / STATE_FILE)


def _single(group: BaseExceptionGroup[BaseException]) -> BaseException:
    found: BaseException = group
    while isinstance(found, BaseExceptionGroup) and len(found.exceptions) == 1:
        found = found.exceptions[0]
    return found


class _Refused(httpx2.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    data = tmp_path / "data"
    assert atrium_main(["--data", str(data), "init"]) == 0
    built = assemble(DataFolder(data))
    token = built.tokens.create("P-1", "Google Calendar sync", TokenScope.WRITE).token
    built.service.conn.close()
    (data / "config" / "gcal-sync.toml").write_text(CONFIG, encoding="utf-8")
    (data / "config" / "google-oauth-client.json").write_text(json.dumps(CLIENT), "utf-8")
    yield World(data, token)


def linked(world: World) -> World:
    world.typed.append(world.token)
    assert world.cmd("auth") == 0
    return world


# --- auth ---------------------------------------------------------------------------------------


def test_auth_stores_both_tokens_and_makes_the_calendar(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    linked(world)
    assert world.secrets.values == {ATRIUM_TOKEN: world.token, GOOGLE_REFRESH_TOKEN: REFRESH}
    assert world.authorized == [
        (world.data / "config" / "google-oauth-client.json", (SCOPE_APP_CREATED,))
    ]
    assert world.grants[-1] == Grant(
        "client-id.example", "client-value", REFRESH, (SCOPE_APP_CREATED,)
    )
    assert world.calendar.created_calendars == ["Atrium tasks"]
    state = world.state()
    assert state.get("calendar_id") == CALENDAR_ID
    state.close()
    out = capsys.readouterr().out
    assert 'linked: calendar "Atrium tasks" made' in out and world.token not in out
    assert REFRESH not in out


def test_auth_again_keeps_the_calendar_and_the_atrium_token(world: World) -> None:
    linked(world)
    assert world.cmd("auth") == 0  # no token typed: the stored one is used
    assert world.calendar.created_calendars == ["Atrium tasks"]


def test_auth_with_a_wrong_atrium_token_stops_before_google(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.typed.append("atr_pat_not-a-real-token")
    assert world.cmd("auth") == cli.EXIT_ERROR
    assert world.authorized == [] and world.secrets.values == {}
    assert "gcal-sync:" in capsys.readouterr().err


def test_auth_uses_a_configured_calendar_with_the_events_scope(world: World) -> None:
    config = world.data / "config" / "gcal-sync.toml"
    config.write_text(
        CONFIG + 'scope = "events"\ncalendar_id = "made-by-hand@group.calendar.example"\n', "utf-8"
    )
    linked(world)
    assert world.calendar.created_calendars == []
    state = world.state()
    assert state.get("calendar_id") == "made-by-hand@group.calendar.example"
    state.close()


def test_without_a_config_file_the_command_says_what_to_do(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.data / "config" / "gcal-sync.toml").unlink()
    assert world.cmd("status") == cli.EXIT_ERROR
    assert "gcal-sync.example.toml" in capsys.readouterr().err


# --- once · status ------------------------------------------------------------------------------


def test_once_syncs_and_status_reports_it(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    linked(world)
    world.apply("task.create", title="Book the dentist", due="2026-12-20", status="ready")
    assert world.cmd("once") == 0
    assert [e["summary"] for e in world.calendar.live()] == ["[p2] Book the dentist"]
    capsys.readouterr()
    assert world.cmd("status") == 0
    out = capsys.readouterr().out
    assert "calendar: linked (Atrium tasks)" in out
    assert "last success: 2026-12-12T10:00:00Z" in out
    assert "last error: none" in out and "pairs: 1" in out
    assert f"{GOOGLE_REFRESH_TOKEN}, {ATRIUM_TOKEN}" in out and REFRESH not in out


def test_once_before_auth_stops_and_says_so(world: World) -> None:
    assert world.cmd("once") == cli.EXIT_STOPPED
    state = world.state()
    assert "gcal-sync auth" in (state.get("last_error") or "")
    state.close()


def test_a_safety_stop_leaves_one_notice_and_force_goes_ahead(world: World) -> None:
    linked(world)
    for n in range(21):
        world.apply("task.create", title=f"Errand {n}", due="2026-12-20")
    assert world.cmd("once") == cli.EXIT_STOPPED
    assert world.cmd("once") == cli.EXIT_STOPPED
    assert world.task_titles().count(STOP_TITLE) == 1
    assert world.calendar.writes == []
    assert world.cmd("once", "--force") == 0
    assert len(world.calendar.live()) == 21  # the notice task is agent mail: it never goes out


# --- the Google Tasks part (ADR-025 ④) ---------------------------------------------------------

TASKS_ONLY = CONFIG.replace("[calendar_tasks]\nenabled = true", "[google_tasks]\nenabled = true")


def test_with_only_google_tasks_on_auth_asks_for_tasks_and_makes_no_calendar(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.data / "config" / "gcal-sync.toml").write_text(TASKS_ONLY, "utf-8")
    linked(world)
    assert world.authorized[-1][1] == (SCOPE_APP_CREATED, SCOPE_TASKS)
    assert world.calendar.created_calendars == []
    assert "linked: Google Tasks" in capsys.readouterr().out


def test_once_with_google_tasks_on_syncs_the_owners_tasks(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.data / "config" / "gcal-sync.toml").write_text(TASKS_ONLY, "utf-8")
    world.gtasks.user_list("My Tasks")
    linked(world)
    world.apply("task.create", title="Book the dentist", status="ready", assignee="P-1")
    assert world.cmd("once") == 0
    assert [i["title"] for i in world.gtasks.items.values()] == ["Book the dentist"]
    assert world.calendar.writes == []  # the calendar part is off
    capsys.readouterr()
    assert world.cmd("status") == 0
    out = capsys.readouterr().out
    assert "calendar part: off" in out and "google tasks part: on" in out
    assert "pairs: 0 event · 1 google task" in out


def test_once_with_no_part_on_stops_and_says_which_setting(world: World) -> None:
    (world.data / "config" / "gcal-sync.toml").write_text(
        CONFIG.replace("enabled = true", "enabled = false"), "utf-8"
    )
    linked(world)
    assert world.cmd("once") == cli.EXIT_STOPPED
    state = world.state()
    assert "[google_tasks] enabled = true" in (state.get("last_error") or "")
    state.close()


def test_a_part_switch_that_is_not_true_or_false_is_refused(world: World) -> None:
    (world.data / "config" / "gcal-sync.toml").write_text(
        CONFIG.replace("enabled = true", 'enabled = "yes"'), "utf-8"
    )
    with pytest.raises(ConfigError, match="enabled must be true or false"):
        load(world.data)


# --- run ----------------------------------------------------------------------------------------


def test_run_waits_the_interval_and_backs_off_while_atrium_is_down(world: World) -> None:
    linked(world)
    world.atrium_down = 2
    assert world.cmd("run", "--max-cycles", "4") == 0
    assert world.sleeps == [120.0, 240.0, 60.0, 60.0]
    state = world.state()
    assert state.get("last_error") is None and state.get("last_success")
    state.close()


def test_run_stops_once_google_access_is_lost_and_leaves_one_notice(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    linked(world)
    world.calendar.auth_lost = True
    assert world.cmd("run", "--max-cycles", "5") == 0  # a stop, not a crash
    assert world.sleeps == []
    assert world.cmd("run", "--max-cycles", "5") == 0
    assert world.task_titles() == [STOP_TITLE]
    capsys.readouterr()
    world.cmd("status")
    out = capsys.readouterr().out
    assert "stopped: google-access" in out and "grant revoked" in out
    world.calendar.auth_lost = False
    assert world.cmd("once") == 0
    state = world.state()
    assert state.get("stop_notice") is None
    state.close()


def test_a_revoked_atrium_token_stops_the_loop_instead_of_retrying(world: World) -> None:
    linked(world)
    built = assemble(DataFolder(world.data))
    for row in built.tokens.listed():
        built.tokens.revoke(row.id)
    built.service.conn.close()
    assert world.cmd("run", "--max-cycles", "5") == 0
    assert world.sleeps == []
    state = world.state()
    assert "refused the bridge's token (HTTP 401)" in (state.get("last_error") or "")
    state.close()


def test_the_backoff_doubles_up_to_fifteen_minutes(world: World) -> None:
    config = load(world.data)
    assert [cli.delay(config, n) for n in range(6)] == [60, 120, 240, 480, 900, 900]


# --- import tasks · retire-calendar (ADR-025 ⑦ ⑨) -----------------------------------------------

BOTH_PARTS = CONFIG + "\n[google_tasks]\nenabled = true\n"
RETIRING = BOTH_PARTS.replace(
    "[calendar_tasks]\nenabled = true", "[calendar_tasks]\nenabled = false"
)


def _ten_paired_events(world: World) -> None:
    linked(world)
    for n in range(10):
        world.apply("task.create", title=f"Errand {n}", due="2026-12-20", assignee="P-1")
    assert world.cmd("once") == 0
    state = world.state()
    assert state.count() == 10 and len(world.calendar.live()) == 10
    state.close()


def test_retiring_a_calendar_with_ten_paired_events_marks_no_task_done(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _ten_paired_events(world)
    world.gtasks.user_list("My Tasks")
    world.config(RETIRING)
    assert world.cmd("auth") == 0  # consent again for the newly asked tasks scope (RUNBOOK)
    capsys.readouterr()
    assert world.cmd("retire-calendar", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "forget 10 calendar pairs" in out and 'delete the calendar "Atrium tasks"' in out
    assert world.calendar.deleted_calendars == [] and world.state().count() == 10
    assert world.cmd("retire-calendar", "--apply") == 0
    assert world.calendar.deleted_calendars == [CALENDAR_ID]
    assert world.calendar.live() == []  # the events went with the calendar
    state = world.state()
    assert state.count() == 0 and state.get("calendar_id") is None
    state.close()
    assert world.cmd("once") == 0  # the Google Tasks part runs; the calendar is never read
    world.config(BOTH_PARTS)  # even with the calendar part switched back on
    assert world.cmd("once") == cli.EXIT_STOPPED  # not linked: nothing to read
    assert world.statuses().count("done") == 0
    capsys.readouterr()
    assert world.cmd("status") == 0
    assert "calendar: not linked · retired 2026-12-12T10:00:00Z" in capsys.readouterr().out


def test_without_retiring_deleting_the_calendar_would_mark_every_task_done(world: World) -> None:
    """Why `retire-calendar` forgets the pairs first: a deleted paired event means done."""
    _ten_paired_events(world)
    world.calendar.delete_calendar(CALENDAR_ID)
    assert world.cmd("once") == 0
    assert world.statuses().count("done") == 10


def test_retire_is_refused_while_the_calendar_part_is_on(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _ten_paired_events(world)
    assert world.cmd("retire-calendar", "--dry-run") == 0
    assert "before --apply: set [calendar_tasks] enabled = false" in capsys.readouterr().out
    assert world.cmd("retire-calendar", "--apply") == cli.EXIT_ERROR
    assert world.calendar.deleted_calendars == [] and world.state().count() == 10


def test_a_failed_calendar_delete_is_tried_again_with_the_pairs_already_gone(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _ten_paired_events(world)
    world.config(RETIRING)
    world.calendar.auth_lost = True
    assert world.cmd("retire-calendar", "--apply") == cli.EXIT_ERROR
    assert world.state().count() == 0  # step one held
    world.calendar.auth_lost = False
    assert world.cmd("retire-calendar", "--apply") == 0
    assert world.calendar.deleted_calendars == [CALENDAR_ID]
    capsys.readouterr()
    assert world.cmd("retire-calendar", "--dry-run") == 0
    assert "nothing to retire" in capsys.readouterr().out
    assert world.statuses().count("done") == 0


def _google(text: str, extra: str) -> str:
    """`extra` lines in the [google] table."""
    client = 'client_file = "google-oauth-client.json"\n'
    return text.replace(client, client + extra)


def test_a_calendar_the_owner_made_is_unpaired_and_left_in_google(world: World) -> None:
    own = f'scope = "events"\ncalendar_id = "{CALENDAR_ID}"\n'
    world.config(_google(CONFIG, own))
    _ten_paired_events(world)
    world.config(_google(RETIRING, own))
    assert world.cmd("retire-calendar", "--apply") == 0
    assert world.calendar.deleted_calendars == [] and len(world.calendar.live()) == 10
    assert world.state().count() == 0


def test_after_retiring_the_calendar_scope_can_be_dropped(world: World) -> None:
    world.config(_google(RETIRING, 'scope = "none"\n'))
    linked(world)
    assert world.authorized[-1][1] == (SCOPE_TASKS,)
    world.config(_google(BOTH_PARTS, 'scope = "none"\n'))
    with pytest.raises(ConfigError, match='scope = "none"'):
        load(world.data)


def test_retire_needs_the_calendar_scope_to_delete_the_calendar(world: World) -> None:
    _ten_paired_events(world)
    world.config(_google(RETIRING, 'scope = "none"\n'))
    assert world.cmd("retire-calendar", "--apply") == cli.EXIT_ERROR
    assert world.state().count() == 10 and world.calendar.deleted_calendars == []


def test_import_tasks_plans_applies_and_undoes_from_the_command_line(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.config(RETIRING)
    inbox = world.gtasks.user_list("My Tasks")
    mine = world.gtasks.user_create(inbox, "Renew the passport")
    linked(world)
    world.apply("task.create", title="Book the dentist", status="ready", assignee="P-1")
    capsys.readouterr()
    assert world.cmd("import", "tasks", "--dry-run") == 0
    out = capsys.readouterr().out
    name = out.split("import plan ", 1)[1].split()[0]
    assert "Google → new Atrium tasks: 1" in out and "Atrium → new Google tasks: 1" in out
    assert world.gtasks.writes == [] and len(world.task_titles()) == 1
    assert world.cmd("import", "tasks", "--apply") == cli.EXIT_ERROR  # --plan is required
    assert world.cmd("import", "tasks", "--apply", "--plan", name) == 0
    assert sorted(world.task_titles()) == ["Book the dentist", "Renew the passport"]
    assert world.cmd("import", "tasks", "--apply", "--plan", name) == cli.EXIT_ERROR  # stale
    assert world.cmd("import", "tasks", "--undo", name) == 0
    assert [i["id"] for i in world.gtasks.items.values() if not i.get("deleted")] == [mine]


def test_import_tasks_needs_the_google_tasks_part(world: World) -> None:
    linked(world)
    assert world.cmd("import", "tasks", "--dry-run") == cli.EXIT_ERROR
    assert world.gtasks.writes == []


# --- unlink -------------------------------------------------------------------------------------


def test_unlink_forgets_the_pairing_and_keeps_the_calendar(world: World) -> None:
    linked(world)
    world.apply("task.create", title="Mend the fence", due="2026-12-20")
    assert world.cmd("once") == 0
    assert world.cmd("unlink") == 0
    assert len(world.calendar.live()) == 1  # the event stays in Google
    state = world.state()
    assert state.count() == 0 and state.get("calendar_id") is None
    state.close()
    assert world.secrets.values  # kept without --forget-secrets
    assert world.cmd("once") == cli.EXIT_STOPPED  # not linked any more
    assert world.cmd("unlink", "--forget-secrets") == 0
    assert world.secrets.values == {}


# --- secrets · config ---------------------------------------------------------------------------


def test_the_file_store_is_owner_only(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.set(ATRIUM_TOKEN, "value-one")
    store.set(GOOGLE_REFRESH_TOKEN, "value-two")
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700
    store.delete(ATRIUM_TOKEN)
    assert store.get(ATRIUM_TOKEN) is None and store.get(GOOGLE_REFRESH_TOKEN) == "value-two"
    assert isinstance(open_store(tmp_path, "file"), FileStore)


def test_the_keychain_store_names_each_entry_by_data_folder(tmp_path: Path) -> None:
    class FakeKeyring:
        def __init__(self) -> None:
            self.entries: dict[tuple[str, str], str] = {}

        def get_password(self, service_name: str, username: str) -> str | None:
            return self.entries.get((service_name, username))

        def set_password(self, service_name: str, username: str, password: str) -> None:
            self.entries[(service_name, username)] = password

        def delete_password(self, service_name: str, username: str) -> None:
            del self.entries[(service_name, username)]

    backend = FakeKeyring()
    store = KeyringStore(tmp_path, backend)
    store.set(ATRIUM_TOKEN, "value-one")
    assert backend.entries == {
        ("atrium-gcal-sync", f"{ATRIUM_TOKEN} ({tmp_path.resolve()})"): "value-one"
    }
    assert store.get(ATRIUM_TOKEN) == "value-one"
    store.delete(ATRIUM_TOKEN)
    assert store.get(ATRIUM_TOKEN) is None


def test_a_keychain_that_refuses_stops_the_bridge_cleanly(world: World, tmp_path: Path) -> None:
    class LockedKeyring:
        def get_password(self, service_name: str, username: str) -> str | None:
            raise RuntimeError("interaction not allowed")

        def set_password(self, service_name: str, username: str, password: str) -> None:
            raise RuntimeError("interaction not allowed")

        def delete_password(self, service_name: str, username: str) -> None:
            raise RuntimeError("interaction not allowed")

    store = KeyringStore(tmp_path, LockedKeyring())
    with pytest.raises(SecretUnavailable, match="keychain refused"):
        store.get(ATRIUM_TOKEN)
    tools = world.tools()
    tools.open_secrets = lambda _config: store
    assert cli.main(["--data", str(world.data), "run", "--max-cycles", "3"], tools) == 0
    state = world.state()
    assert "keychain refused" in (state.get("last_error") or "")
    state.close()


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ('scope = "events"\n', "set calendar_id"),
        ('scope = "calendar"\n', "scope must be one of"),
        ('scope = "events"\ncalendar_id = "primary"\n', 'calendar_id = "primary" is refused'),
    ],
)
def test_a_wrong_google_setting_is_refused(world: World, extra: str, message: str) -> None:
    (world.data / "config" / "gcal-sync.toml").write_text(CONFIG + extra, "utf-8")
    with pytest.raises(ConfigError, match=message):
        load(world.data)


def test_a_client_file_that_is_not_a_desktop_client_is_refused(tmp_path: Path) -> None:
    web = tmp_path / "client.json"
    web.write_text(json.dumps({"web": {"client_id": "x"}}), "utf-8")
    with pytest.raises(ConfigError, match="Desktop app"):
        client_ids(web)


def test_the_command_starts_without_the_google_libraries() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "integrations.gcal_sync", "--help"],
        capture_output=True,
        text=True,
        check=False,
        cwd=Path(__file__).resolve().parent.parent,
    )
    assert done.returncode == 0, done.stderr
    assert "gcal-sync" in done.stdout
    for command in ("auth", "once", "run", "status", "unlink", "import", "retire-calendar"):
        assert command in done.stdout


# --- a scope left out at consent turns off only its part (ADR-025 ⑧) ---------------------------

PART_OFF = "[to:Atrium admin] Google sync: a part is off (permission not granted)"


def _both_parts(world: World) -> None:
    world.config(BOTH_PARTS)
    world.gtasks.user_list("My Tasks")


def _status(world: World, capsys: pytest.CaptureFixture[str]) -> str:
    capsys.readouterr()
    assert world.cmd("status") == 0
    return capsys.readouterr().out


def test_without_the_tasks_scope_the_calendar_part_keeps_running(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _both_parts(world)
    world.granted = (SCOPE_APP_CREATED,)
    linked(world)
    assert "warning: the google tasks part is off" in capsys.readouterr().out
    world.apply("task.create", title="Book the dentist", due="2026-12-20", assignee="P-1")
    assert world.cmd("once") == 0
    assert [e["summary"] for e in world.calendar.live()] == ["[p2] Book the dentist"]
    assert world.gtasks.items == {} and world.gtasks.asked == []
    assert world.grants[-1].scopes == (SCOPE_APP_CREATED,)  # only what is held
    out = _status(world, capsys)
    assert f"not running: the google tasks part is off: Google did not grant {SCOPE_TASKS}" in out
    assert "gcal-sync auth" in out and "[google_tasks] enabled = false" in out
    assert "last error: none" in out
    assert world.cmd("once") == 0
    assert world.task_titles().count(PART_OFF) == 1  # one notice, not one per cycle
    assert STOP_TITLE not in world.task_titles()


def test_without_the_calendar_scope_google_tasks_keeps_running(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _both_parts(world)
    world.granted = (SCOPE_TASKS,)
    linked(world)
    assert world.calendar.created_calendars == []  # no calendar is made without its scope
    world.apply("task.create", title="Book the dentist", due="2026-12-20", assignee="P-1")
    assert world.cmd("once") == 0
    assert [i["title"] for i in world.gtasks.items.values()] == ["Book the dentist"]
    assert world.calendar.writes == []
    assert world.grants[-1].scopes == (SCOPE_TASKS,)
    out = _status(world, capsys)
    assert f"not running: the calendar part is off: Google did not grant {SCOPE_APP_CREATED}" in out
    assert world.task_titles().count(PART_OFF) == 1


def test_without_either_scope_the_bridge_stops_as_before(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _both_parts(world)
    world.granted = ()
    linked(world)
    assert world.cmd("once") == cli.EXIT_STOPPED
    assert world.cmd("run", "--max-cycles", "3") == 0 and world.sleeps == []
    assert world.task_titles() == [STOP_TITLE]
    assert world.calendar.writes == [] and world.gtasks.writes == []
    out = _status(world, capsys)
    assert "stopped: google-access" in out and SCOPE_TASKS in out and SCOPE_APP_CREATED in out


def test_a_scope_google_refuses_at_run_time_turns_off_only_that_part(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _both_parts(world)
    world.google_says_granted = False  # an older grant: the scopes were never recorded
    linked(world)
    world.gtasks.scope_missing = True
    world.apply("task.create", title="Book the dentist", due="2026-12-20", assignee="P-1")
    assert world.cmd("once") == 0
    assert [e["summary"] for e in world.calendar.live()] == ["[p2] Book the dentist"]
    assert world.task_titles().count(PART_OFF) == 1
    assert "not running: the google tasks part is off" in _status(world, capsys)
    world.calendar.scope_missing = True  # now the other part is refused too: a stop
    assert world.cmd("once") == cli.EXIT_STOPPED
    assert world.task_titles().count(STOP_TITLE) == 1


def test_auth_with_every_scope_ticked_turns_the_part_back_on(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _both_parts(world)
    world.granted = (SCOPE_APP_CREATED,)
    linked(world)
    assert world.cmd("once") == 0
    world.granted = None
    assert world.cmd("auth") == 0
    world.apply("task.create", title="Book the dentist", due="2026-12-20", assignee="P-1")
    assert world.cmd("once") == 0
    assert [i["title"] for i in world.gtasks.items.values()] == ["Book the dentist"]
    assert "not running" not in _status(world, capsys)


def test_import_tasks_without_the_tasks_scope_says_so(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _both_parts(world)
    world.granted = (SCOPE_APP_CREATED,)
    linked(world)
    assert world.cmd("import", "tasks", "--dry-run") == cli.EXIT_ERROR
    assert "did not grant the tasks scope" in capsys.readouterr().err
