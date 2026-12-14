"""Reading every calendar from the command line (issue 246 · ADR-025 ③ ⑧): `gcal-sync calendars`,
`import calendar --dry-run` → `--apply --plan HASH`, `[calendar] include` / `exclude`, the two read
scopes at `auth`, and the reader in the normal cycle. Fake Google, a real Atrium data folder over
MCP. Synthetic names only."""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from gcal_calendar_fakes import FakeCalendars, timed
from test_gcal_sync_cli import CLIENT, World

from atrium.app.wiring import assemble
from atrium.cli.main import main as atrium_main
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import TokenScope
from integrations.gcal_sync import cli
from integrations.gcal_sync.config import READ_SCOPES
from integrations.gcal_sync.google_calendars import PUBLIC_DOMAIN
from integrations.gcal_sync.google_session import Grant

pytestmark = pytest.mark.integration
WORK = "work@example.com"
FAMILY = "family@example.com"
OLD = "old@example.com"
HOLIDAYS = "en.usa#holiday" + PUBLIC_DOMAIN  # the shape of a calendar Google publishes
READING = """
[calendar]
enabled = true
exclude = ["Old project (synthetic)"]

[atrium]
url = "https://atrium.example.com/mcp"
member = "P-1"

[google]
client_file = "google-oauth-client.json"
scope = "none"
"""


@dataclass
class ReadingWorld(World):
    google: FakeCalendars = field(default_factory=FakeCalendars)

    def tools(self) -> cli.Tools:
        found = super().tools()
        found.calendars = self._calendars
        return found

    def _calendars(self, grant: Grant) -> FakeCalendars:
        self.grants.append(grant)
        return self.google

    def copies(self) -> list[tuple[str, str]]:
        built = assemble(DataFolder(self.data))
        try:
            rows = built.service.conn.execute(
                "SELECT calendar, title FROM events ORDER BY calendar, title"
            ).fetchall()
            return [(str(r[0]), str(r[1])) for r in rows]
        finally:
            built.service.conn.close()


@pytest.fixture
def world(tmp_path: Path) -> Iterator[ReadingWorld]:
    data = tmp_path / "data"
    assert atrium_main(["--data", str(data), "init"]) == 0
    built = assemble(DataFolder(data))
    made = built.tokens.create("P-1", "Google sync", TokenScope.WRITE)
    built.service.conn.close()
    settings = data / "config" / "atrium.toml"
    text = settings.read_text("utf-8")
    settings.write_text(
        text.replace("[mirror]\n", f'[mirror]\nconnection = "{made.record.key}"\n', 1).replace(
            'enabled = ["page"]', 'enabled = ["page", "event"]', 1
        ),
        "utf-8",
    )
    (data / "config" / "gcal-sync.toml").write_text(READING, encoding="utf-8")
    (data / "config" / "google-oauth-client.json").write_text(json.dumps(CLIENT), "utf-8")
    found = ReadingWorld(data, made.token)
    for key, name in (
        (WORK, "Work (synthetic)"),
        (FAMILY, "Family (synthetic)"),
        (OLD, "Old project (synthetic)"),
        (HOLIDAYS, "Holidays"),
    ):
        found.google.add_calendar(key, name)
    found.google.put(WORK, "w1", summary="Design review", **timed("2026-12-15T10:00:00"))
    found.google.put(WORK, "w0", summary="Retro", **timed("2026-11-20T10:00:00"))
    found.google.put(FAMILY, "f1", summary="School concert", **timed("2026-12-18T18:00:00"))
    found.google.put(OLD, "o1", summary="Old meeting", **timed("2026-12-16T10:00:00"))
    found.google.put(HOLIDAYS, "h1", summary="Holiday", **timed("2026-12-25T00:00:00"))
    yield found


def authed(world: ReadingWorld) -> None:
    world.typed.append(world.token)
    assert world.cmd("auth") == 0


def test_auth_asks_for_the_two_read_scopes(world: ReadingWorld) -> None:
    authed(world)
    assert set(READ_SCOPES) <= set(world.authorized[-1][1])


def test_calendars_lists_each_with_whether_it_is_read(
    world: ReadingWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    authed(world)
    capsys.readouterr()
    assert world.cmd("calendars") == 0
    out = capsys.readouterr().out
    assert "- Work (synthetic) [owner] read — 1 past · 1 ahead" in out
    assert "- Old project (synthetic) [owner] excluded — not read" in out
    assert "- Holidays [owner] subscribed — not read" in out


def test_dry_run_then_apply_by_hash_and_an_excluded_calendar_sends_nothing(
    world: ReadingWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    authed(world)
    capsys.readouterr()
    assert world.cmd("import", "calendar", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "- Work (synthetic): created 2" in out and "- Family (synthetic): created 1" in out
    assert "Old project" not in out and "Holidays" not in out
    assert world.copies() == []  # nothing written
    digest = out.split("calendar import plan ", 1)[1].split()[0]
    assert world.cmd("import", "calendar", "--apply", "--plan", "000000000000") == 1
    assert world.copies() == []
    assert world.cmd("import", "calendar", "--apply", "--plan", digest) == 0
    assert world.copies() == [
        ("Family (synthetic)", "School concert"),
        ("Work (synthetic)", "Design review"),
        ("Work (synthetic)", "Retro"),
    ]
    world.google.put(WORK, "w2", summary="Planning", **timed("2026-12-17T09:00:00"))
    assert world.cmd("once") == 0  # the normal cycle carries on from the import's cursors
    assert ("Work (synthetic)", "Planning") in world.copies()
    assert all(name != "Old project (synthetic)" for name, _ in world.copies())
    capsys.readouterr()
    assert world.cmd("status") == 0
    assert "calendar reading part: on · event copies: 4" in capsys.readouterr().out


def test_without_the_read_scopes_the_reading_part_is_off_and_says_so(
    world: ReadingWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    world.granted = ()
    authed(world)
    out = capsys.readouterr().out
    assert "calendar reading part is off" in out
    assert world.cmd("calendars") == 1
    assert "reading calendars needs" in capsys.readouterr().err


def test_include_takes_only_the_named_calendars_and_can_name_a_subscribed_one(
    world: ReadingWorld, capsys: pytest.CaptureFixture[str]
) -> None:
    world.config(
        READING.replace(
            'exclude = ["Old project (synthetic)"]', f'include = ["{WORK}", "Holidays"]'
        )
    )
    authed(world)
    capsys.readouterr()
    assert world.cmd("import", "calendar", "--dry-run") == 0
    out = capsys.readouterr().out
    assert "- Work (synthetic): created 2" in out and "- Holidays: created 1" in out
    assert "Family" not in out and "Old project" not in out
