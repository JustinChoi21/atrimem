"""The demo workspace seed (#190): what it fills, that it repeats, and what it refuses."""

import re
import sqlite3
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from atrium.app.web.map_layout import layout
from atrium.app.wiring import Assembled, assemble
from atrium.cli.main import main as atrium
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Via
from ops.demo.content import FIRST, LANGUAGES, load
from ops.demo.plan import AGENT_COMMITS, DAYS, Planner
from ops.demo.seed import OWNER_EMAIL, main

NOW = datetime(2026, 1, 15, 14, 0, tzinfo=UTC)  # Thursday 08:00 in Chicago
TODAY = "2026-01-15"
DAY_AGO = "2026-01-14T14:00:00Z"
RECORDS = ("persons", "pages", "page_revisions", "tasks", "task_notes", "links", "commits",
           "commit_events", "user_prefs")  # fmt: skip

pytestmark = pytest.mark.integration


def run(root: Path, *options: str) -> int:
    return main([str(root), "--now", NOW.isoformat(), *options])


def records(root: Path) -> dict[str, list[tuple[object, ...]]]:
    conn = sqlite3.connect(DataFolder(root).db)
    try:
        return {t: sorted(conn.execute(f"SELECT * FROM {t}"), key=repr) for t in RECORDS}
    finally:
        conn.close()


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture(scope="module", params=LANGUAGES)
def seeded(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    root: Path = tmp_path_factory.mktemp("demo") / request.param
    assert run(root, "--lang", request.param) == 0
    return root


@pytest.fixture
def opened(seeded: Path) -> Iterator[Assembled]:
    found = assemble(DataFolder(seeded), clock=lambda: NOW)
    found.service._clock = lambda: NOW
    yield found
    found.service.conn.close()


def number(opened: Assembled, sql: str) -> int:
    return int(opened.service.conn.execute(sql).fetchone()[0])


def test_the_workspace_has_the_planned_size(opened: Assembled) -> None:
    assert 140 <= number(opened, "SELECT count(*) FROM pages") <= 160
    assert 55 <= number(opened, "SELECT count(*) FROM tasks") <= 65
    assert number(opened, "SELECT count(*) FROM persons") == 20
    assert 570 <= number(opened, "SELECT count(*) FROM page_revisions") <= 630
    assert number(opened, "SELECT count(*) FROM commits WHERE via = 'mcp'") == AGENT_COMMITS


def test_records_run_in_order_over_the_last_90_days(opened: Assembled) -> None:
    times = [row[0] for row in opened.service.conn.execute("SELECT ts FROM commits ORDER BY seq")]
    assert times == sorted(times)
    assert times[0] == (NOW - timedelta(days=DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert DAY_AGO < times[-1] < "2026-01-15T14:00:00Z"


def test_today_shows_due_tasks_agent_changes_and_recent_pages(opened: Assembled) -> None:
    viewer = opened.accounts.members.by_email(OWNER_EMAIL)
    assert viewer is not None
    read = opened.service.read
    due = read(viewer.id, Via.WEB, "task.list", {"filters": {"due": TODAY, "status": ["ready"]}})
    late = read(viewer.id, Via.WEB, "task.list", {"filters": {"due": {"lte": "2026-01-14"},
                "status": ["ready", "in_progress"]}})  # fmt: skip
    assert isinstance(due, dict) and due["total"] == 4
    assert isinstance(late, dict) and late["total"] == 1
    clients = number(
        opened,
        f"SELECT count(DISTINCT client) FROM commits WHERE via = 'mcp' AND ts >= '{DAY_AGO}'",
    )
    assert clients == 4
    assert number(opened, f"SELECT count(*) FROM pages WHERE updated_at >= '{DAY_AGO}'") >= 20


def test_the_map_lights_every_region_and_shows_agents_in_most_areas(opened: Assembled) -> None:
    found = opened.service.read("P-1", Via.WEB, "graph.overview", {})
    assert isinstance(found, dict)
    nodes = found["nodes"]
    assert isinstance(nodes, list)
    touched = {n["area"] for n in nodes if isinstance(n, dict) and n["agent_at"]}
    assert len(touched) >= 8
    ringed = [n for n in nodes if isinstance(n, dict) and n["agent_at"]]
    assert 15 <= len(ringed) <= 30  # the map rings these; more looks cluttered
    drawn = layout(found, NOW)
    assert set(drawn["region"]) == set(range(len(drawn["regions"])))
    assert len(drawn["links"]) >= 50


def test_new_items_are_spread_over_the_90_days_for_the_replay(opened: Assembled) -> None:
    made: list[datetime] = []
    for table in ("pages", "tasks", "persons"):
        rows = opened.service.conn.execute(f"SELECT created_at FROM {table}")
        made += [datetime.fromisoformat(row[0]) for row in rows]
    tenths = Counter(min((NOW - at).days // 9, 9) for at in made)
    days = Counter((NOW - at).days for at in made)
    even = len(made) / 10
    assert all(even * 0.5 <= tenths[n] <= even * 1.7 for n in range(10)), tenths
    assert max(days.values()) <= 10


def test_private_pages_are_sensitive_and_made_by_the_owner(opened: Assembled) -> None:
    conn = opened.service.conn
    drawer = conn.execute("SELECT id FROM pages WHERE sensitive = 1").fetchall()
    assert len(drawer) == 1
    under = [r[0] for r in conn.execute("SELECT id FROM pages WHERE parent = ?", drawer[0])]
    assert len(under) == 4
    marks = ", ".join("?" * len(under))
    by_agents = conn.execute(
        "SELECT count(*) FROM commits c JOIN commit_events e ON e.seq = c.seq "
        f"WHERE c.via = 'mcp' AND e.target IN ({marks})",
        under,
    ).fetchone()
    assert by_agents == (0,)


def test_addresses_are_example_com_and_every_reference_is_filled_in(seeded: Path) -> None:
    text = repr(records(seeded))
    assert set(re.findall(r"@([\w.-]+\w)", text)) == {"example.com"}
    assert not re.search(r"\{[wtd][:+-]", text)


def test_quick_notes_go_to_the_inbox_page(seeded: Path) -> None:
    config = DataFolder(seeded).config_file.read_text(encoding="utf-8")
    assert f'inbox = "W-{FIRST.index("inbox") + 1}"' in config


def test_the_same_moment_and_seed_value_give_the_same_records(tmp_path: Path) -> None:
    for name, value in (("a", "7"), ("b", "7"), ("c", "8")):
        assert run(tmp_path / name, "--seed", value) == 0
    assert records(tmp_path / "a") == records(tmp_path / "b")
    assert records(tmp_path / "a") != records(tmp_path / "c")


@pytest.mark.parametrize("language", LANGUAGES)
def test_any_hour_and_season_gives_a_plan_that_stays_in_the_past(language: str) -> None:
    zone = ZoneInfo("America/Chicago")
    for n in range(40):
        now = NOW + timedelta(days=9 * n, hours=5 * n, minutes=13 * n)
        steps = Planner(load(language), now, zone, n).run()
        assert steps[-1].at < now
        made = [s.key for s in steps if s.action == "page.create"]
        assert tuple(made[: len(FIRST)]) == FIRST


def test_a_folder_just_made_by_init_is_filled_and_keeps_its_config(tmp_path: Path) -> None:
    root = tmp_path / "data"
    assert atrium(["--data", str(root), "init"], extensions=()) == 0
    config = DataFolder(root).config_file.read_bytes()
    assert run(root, "--timezone", "UTC") == 1  # its config decides
    assert run(root) == 0
    assert DataFolder(root).config_file.read_bytes() == config
    assert len(records(root)["pages"]) > 100


def test_a_folder_in_use_is_refused_and_left_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "data"
    assert atrium(["--data", str(root), "init"], extensions=()) == 0
    invite = ["user", "invite", "bo@example.com", "--name", "Bo Member"]
    assert atrium(["--data", str(root), *invite], extensions=()) == 0
    before = records(root)
    assert run(root) == 1
    assert "already holds a workspace (2 persons, 2 commits)" in capsys.readouterr().err
    assert records(root) == before


@pytest.mark.parametrize("action", ["page.create", "task.create"])
def test_one_page_or_task_is_enough_to_refuse(tmp_path: Path, action: str) -> None:
    from service_samples import command

    root = tmp_path / "data"
    assert atrium(["--data", str(root), "init"], extensions=()) == 0
    found = assemble(DataFolder(root))
    found.service.apply(command(action, actor="P-1", title="Mine"))
    found.service.conn.close()
    before = records(root)
    assert run(root) == 1
    assert records(root) == before


@pytest.mark.parametrize("connection", ["token", "oauth client"])
def test_a_folder_with_an_ai_connection_is_refused(
    tmp_path: Path, connection: str, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "data"
    assert atrium(["--data", str(root), "init"], extensions=()) == 0
    if connection == "token":
        create = ["token", "create", "P-1", "--name", "Laptop", "--scope", "read"]
        assert atrium(["--data", str(root), *create], extensions=()) == 0
    else:
        found = assemble(DataFolder(root))
        found.oauth.register_client("client-1", "Web app", "{}")
        found.service.conn.close()
    assert len(records(root)["commits"]) == 1  # neither leaves a commit
    before = records(root)
    assert run(root) == 1
    assert "already holds a workspace" in capsys.readouterr().err
    assert records(root) == before


def test_a_damaged_database_is_refused_in_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "data"
    assert atrium(["--data", str(root), "init"], extensions=()) == 0
    DataFolder(root).db.write_bytes(b"not a database" * 400)
    capsys.readouterr()
    assert run(root) == 1
    error = capsys.readouterr().err
    assert "cannot be read" in error and error.count("\n") == 1


def test_a_folder_that_is_not_atriums_is_refused_and_left_alone(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("mine", encoding="utf-8")
    assert run(tmp_path) == 1
    assert files(tmp_path) == {"notes.txt": b"mine"}


def test_the_target_folder_is_required_and_the_default_is_never_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    default = tmp_path / "default"
    monkeypatch.setenv("ATRIUM_DATA", str(default))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        main([])
    assert run(tmp_path / "named") == 0
    assert not default.exists() and not (tmp_path / "data").exists()


def test_a_backup_restores_into_another_folder(tmp_path: Path) -> None:
    source, target = tmp_path / "source", tmp_path / "target"
    assert run(source) == 0
    assert atrium(["--data", str(source), "backup"], extensions=()) == 0
    (archive,) = (source / "backups").glob("atrium-*.tar.gz")
    assert atrium(["--data", str(target), "init"], extensions=()) == 0
    assert atrium(["--data", str(target), "restore", str(archive), "--force"], extensions=()) == 0
    assert records(target) == records(source)
