"""`gcal-sync import tasks` against a fake Google Tasks and a real Atrium (ADR-025 ⑦).

The first pairing of Atrium tasks with the owner's Google Tasks: a dry run that writes nothing, an
apply that refuses a plan which no longer matches, no duplicates on either side, and an undo that
deletes only the Google tasks the import made. Atrium is the real app on a synthetic data folder,
reached through the bridge's own MCP client in process; nothing touches the network.
"""

import json
import stat
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import httpx2
import pytest
from gtasks_fakes import FakeTasks
from starlette.applications import Starlette

from atrium.app.wiring import Assembled, assemble
from atrium.cli.main import main
from atrium.core.auth.sensitive_read import SensitiveRead
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, TokenScope, Via
from integrations.gcal_sync.atrium_mcp import McpAtrium, connect
from integrations.gcal_sync.engine import Report
from integrations.gcal_sync.google_tasks import GTaskDraft
from integrations.gcal_sync.state import StateStore
from integrations.gcal_sync.tasks_engine import (
    NEW_TASK_NOTE,
    PAIRED_NOTE,
    TasksSettings,
    TasksSync,
)
from integrations.gcal_sync.tasks_import import Choices, Importer, ImportRefused, Plan, Record

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"
OWNER = "P-1"
NO_CHOICES = Choices()


@dataclass
class World:
    assembled: Assembled
    app: Starlette
    google: FakeTasks
    state: StateStore
    token: str
    folder: Path
    inbox: str
    book: str
    clock: datetime

    def settings(self) -> TasksSettings:
        return TasksSettings(OWNER, now=lambda: self.clock)

    def play(self, story: Callable[[McpAtrium], Awaitable[None]]) -> None:
        async def inside() -> None:
            async with self.app.router.lifespan_context(self.app):
                transport = httpx2.ASGITransport(app=self.app)
                async with connect(f"{BASE_URL}/mcp", self.token, transport) as atrium:
                    await story(atrium)

        anyio.run(inside)

    def importer(self, atrium: McpAtrium) -> Importer:
        return Importer(self.google, atrium, self.state, self.settings(), self.folder)

    async def dry_run(self, atrium: McpAtrium, choices: Choices = NO_CHOICES) -> tuple[str, Plan]:
        name, _, plan = await self.importer(atrium).dry_run(choices)
        return name, plan

    async def cycle(self, atrium: McpAtrium) -> Report:
        return await TasksSync(self.google, atrium, self.state, self.settings()).run_cycle()

    def later(self, minutes: int = 1) -> None:
        self.google.tick(timedelta(minutes=minutes))
        self.clock += timedelta(minutes=minutes)

    # --- Atrium as a person sees it ---------------------------------------------------------

    def apply(self, action: str, target: str | None = None, **args: JsonValue) -> str:
        command = Command(uuid4().hex, action, OWNER, Via.WEB, target=target, args=args)
        return self.assembled.service.apply(command).target

    def task(self, title: str, **more: JsonValue) -> str:
        fields: dict[str, JsonValue] = {"title": title, "status": "ready"}
        return self.apply("task.create", None, **(fields | more))

    def get(self, task_id: str) -> dict[str, Any]:
        found = self.assembled.service.read(OWNER, Via.CLI, "task.get", {"id": task_id})
        assert isinstance(found, dict)
        return found

    def fields(self, task_id: str) -> dict[str, Any]:
        fields: dict[str, Any] = self.get(task_id)["fields"]
        return fields

    def notes(self, task_id: str) -> list[str]:
        return [str(n["body"]) for n in self.get(task_id)["notes"]]

    def refs(self, task_id: str) -> list[str]:
        return [str(r["ext_id"]) for r in self.get(task_id)["external_refs"]]

    def tasks(self) -> list[str]:
        rows = self.assembled.service.conn.execute("SELECT id FROM tasks ORDER BY id").fetchall()
        return [str(r[0]) for r in rows]

    def commits(self) -> int:
        row = self.assembled.service.conn.execute("SELECT COUNT(*) FROM commits").fetchone()
        return int(row[0])

    def person(self, name: str) -> str:
        args: dict[str, JsonValue] = {"name": name, "kind": "member", "role": "member"}
        return self.apply("person.create", None, **args | {"active": True})

    # --- Google -----------------------------------------------------------------------------

    def live(self) -> list[dict[str, Any]]:
        return [i for i in self.google.items.values() if not i.get("deleted")]

    def titles(self) -> list[str]:
        return sorted(str(i["title"]) for i in self.live())


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    data = tmp_path / "data"
    assert main(["--data", str(data), "init"]) == 0
    assembled = assemble(DataFolder(data))
    issued = assembled.tokens.create(OWNER, "Google sync", TokenScope.WRITE)
    assembled.tokens.set_sensitive_read(issued.record.id, SensitiveRead.ON)
    now = datetime.now(UTC)
    google = FakeTasks(now)
    inbox, book = google.user_list("My Tasks"), google.user_list("Book")
    folder = tmp_path / "bridge"
    state = StateStore(folder / "state.sqlite")
    app = assembled.console.app()
    yield World(assembled, app, google, state, issued.token, folder, inbox, book, now)
    state.close()
    assembled.service.conn.close()


# --- the dry run --------------------------------------------------------------------------------


def test_the_dry_run_writes_nothing_and_names_its_plan_by_hash(world: World) -> None:
    world.google.user_create(world.book, "Draft chapter 3")
    world.task("Book the dentist", assignee=OWNER)
    before = world.commits()

    async def story(atrium: McpAtrium) -> None:
        name, plan = await world.dry_run(atrium)
        assert (len(plan.create), len(plan.upload), plan.pair, plan.ambiguous) == (1, 1, (), ())
        again, _ = await world.dry_run(atrium)
        assert again == name  # the same state gives the same plan and hash
        path = world.folder / "imports" / f"{name}.plan.json"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        content = json.loads(path.read_text(encoding="utf-8"))
        assert [i["title"] for i in content["create"]] == ["Draft chapter 3"]

    world.play(story)
    assert world.google.writes == []
    assert world.commits() == before
    assert world.state.gtask_count() == 0 and world.state.gtask_lists() == {}
    assert len(world.tasks()) == 1


def test_open_tasks_come_in_and_completed_ones_stay_history(world: World) -> None:
    world.google.user_create(world.inbox, "Renew the passport", due=date(2026, 12, 18))
    old = world.google.user_create(world.inbox, "Pay last year's tax")
    world.google.user_edit(old, GTaskDraft(completed=True))
    gone = world.google.user_create(world.book, "An abandoned idea")
    world.google.user_delete(gone)

    async def story(atrium: McpAtrium) -> None:
        name, plan = await world.dry_run(atrium)
        assert len(plan.create) == 1
        await world.importer(atrium).apply(name)

    world.play(story)
    (task_id,) = world.tasks()
    fields = world.fields(task_id)
    assert (fields["title"], fields["due"], fields["list"]) == (
        "Renew the passport",
        "2026-12-18",
        "My Tasks",
    )
    assert fields["assignee"] == OWNER
    assert world.notes(task_id) == [NEW_TASK_NOTE]


# --- matching -----------------------------------------------------------------------------------


def test_the_same_title_pairs_across_lists_and_brings_the_two_sides_together(
    world: World,
) -> None:
    gid = world.google.user_create(world.book, "[p1]  Review chapter 7 ", notes="ask the editor")
    task_id = world.task(
        "review CHAPTER 7", due="2026-12-20", description="Check the timeline", assignee=OWNER
    )

    async def story(atrium: McpAtrium) -> None:
        name, plan = await world.dry_run(atrium)
        assert plan.pair == ((gid, task_id),) and plan.create == () and plan.upload == ()
        record = await world.importer(atrium).apply(name)
        assert [i["gtask"] for i in record.paired] == [gid]
        world.later()
        assert (await world.cycle(atrium)).counts == {}  # nothing left to sync

    world.play(story)
    fields = world.fields(task_id)
    assert (fields["title"], fields["priority"], fields["list"]) == (
        "Review chapter 7",
        "p1",
        "Book",
    )
    assert (fields["due"], fields["description"]) == ("2026-12-20", "Check the timeline")
    notes = world.notes(task_id)
    assert PAIRED_NOTE in notes
    assert any('"ask the editor"' in n for n in notes)  # Google's own notes are kept
    item = world.google.items[gid]
    assert item["title"] == "[p1] Review chapter 7"
    assert item["due"].startswith("2026-12-20")
    assert item["notes"].startswith("Check the timeline\n\n— Atrium " + task_id)
    assert world.refs(task_id) == [f"gtasks:{gid}"]
    assert len(world.tasks()) == 1 and len(world.live()) == 1  # no duplicate on either side


def test_different_dates_do_not_pair(world: World) -> None:
    world.google.user_create(world.inbox, "Call the bank", due=date(2026, 12, 18))
    world.task("Call the bank", due="2026-12-21", assignee=OWNER)

    async def story(atrium: McpAtrium) -> None:
        _, plan = await world.dry_run(atrium)
        assert (len(plan.create), len(plan.upload), plan.pair) == (1, 1, ())

    world.play(story)


def test_two_matches_are_ambiguous_and_block_the_apply_until_settled(world: World) -> None:
    gid = world.google.user_create(world.inbox, "Water plants")
    first = world.task("Water plants", assignee=OWNER)
    world.task("water plants ")

    async def story(atrium: McpAtrium) -> None:
        name, plan = await world.dry_run(atrium)
        ((unsure),) = plan.ambiguous
        assert unsure.gtask_id == gid and len(unsure.candidates) == 2
        assert plan.upload == ()  # a candidate is not uploaded while it is unsure
        with pytest.raises(ImportRefused, match="ambiguous"):
            await world.importer(atrium).apply(name)
        settled, plan = await world.dry_run(atrium, Choices(pair=((gid, first),)))
        assert plan.ambiguous == () and plan.pair == ((gid, first),)
        await world.importer(atrium).apply(settled)

    world.play(story)
    assert world.state.gtask_pair(first) is not None
    assert world.google.writes.count(("insert", gid)) == 0
    assert len(world.live()) == 1


def test_one_task_matching_two_google_tasks_is_ambiguous_and_new_settles_it(
    world: World,
) -> None:
    one = world.google.user_create(world.inbox, "Buy stamps")
    two = world.google.user_create(world.book, "Buy stamps")
    task_id = world.task("Buy stamps", assignee=OWNER)

    async def story(atrium: McpAtrium) -> None:
        _, plan = await world.dry_run(atrium)
        assert {a.gtask_id for a in plan.ambiguous} == {one, two}
        _, plan = await world.dry_run(atrium, Choices(pair=((one, task_id),), new=(two,)))
        assert plan.pair == ((one, task_id),) and plan.create == (two,)

    world.play(story)


def test_a_match_held_by_someone_else_is_left_to_the_owner(world: World) -> None:
    other = world.person("Helper")
    world.google.user_create(world.inbox, "Fix the gate")
    world.task("Fix the gate", assignee=other)

    async def story(atrium: McpAtrium) -> None:
        _, plan = await world.dry_run(atrium)
        ((unsure),) = plan.ambiguous
        assert other in unsure.reason

    world.play(story)


def test_a_bad_choice_is_refused(world: World) -> None:
    gid = world.google.user_create(world.inbox, "Plan the trip")

    async def story(atrium: McpAtrium) -> None:
        with pytest.raises(ImportRefused, match="T-99"):
            await world.dry_run(atrium, Choices(pair=((gid, "T-99"),)))
        with pytest.raises(ImportRefused, match="nope"):
            await world.dry_run(atrium, Choices(new=("nope",)))

    world.play(story)


def test_a_paired_task_nobody_holds_keeps_its_google_task(world: World) -> None:
    gid = world.google.user_create(world.inbox, "Sort the photos")
    task_id = world.task("Sort the photos")  # no assignee

    async def story(atrium: McpAtrium) -> None:
        name, _ = await world.dry_run(atrium)
        await world.importer(atrium).apply(name)
        world.later()
        await world.cycle(atrium)
        world.state.forget_gtask(task_id)  # even with the state lost
        world.later()
        await world.cycle(atrium)

    world.play(story)
    assert not world.google.items[gid].get("deleted")
    assert world.state.gtask_pair(task_id) is not None


# --- subtasks · uploads -------------------------------------------------------------------------


def test_subtasks_come_in_flat_with_a_note_naming_their_parent(world: World) -> None:
    parent = world.google.user_create(world.book, "Write chapter 8")
    world.google.user_create(world.book, "Outline", parent=parent)

    async def story(atrium: McpAtrium) -> None:
        name, plan = await world.dry_run(atrium)
        assert plan.create[0] == parent  # the parent first
        await world.importer(atrium).apply(name)

    world.play(story)
    first, second = world.tasks()
    assert world.fields(second)["title"] == "Outline"
    assert any(f"subtask of {first}" in n for n in world.notes(second))


def test_the_owners_unmatched_tasks_go_up_and_others_stay(world: World) -> None:
    mine = world.task("Book the dentist", assignee=OWNER)
    world.task("An agent's chore")
    private = world.task("Private matter", assignee=OWNER)
    world.apply("task.set_sensitive", private, sensitive=True)
    world.task("[to:Atrium admin] a message", assignee=OWNER)

    async def story(atrium: McpAtrium) -> None:
        name, plan = await world.dry_run(atrium)
        assert plan.upload == (mine,)
        record = await world.importer(atrium).apply(name)
        assert [i["task"] for i in record.uploaded] == [mine]

    world.play(story)
    assert world.titles() == ["Book the dentist"]
    assert world.google.where[world.live()[0]["id"]] == world.inbox


# --- the hash -----------------------------------------------------------------------------------


def test_apply_refuses_a_plan_that_no_longer_matches(world: World) -> None:
    gid = world.google.user_create(world.inbox, "Renew the passport")
    task_id = world.task("Book the dentist", assignee=OWNER)

    async def story(atrium: McpAtrium) -> None:
        name, _ = await world.dry_run(atrium)
        world.later()
        world.google.user_edit(gid, GTaskDraft(title="Renew both passports"))
        with pytest.raises(ImportRefused, match="no longer matches"):
            await world.importer(atrium).apply(name)
        name, _ = await world.dry_run(atrium)
        world.apply("task.update", task_id, title="Book the dentist again")
        with pytest.raises(ImportRefused, match="no longer matches"):
            await world.importer(atrium).apply(name)
        with pytest.raises(ImportRefused, match="no plan"):
            await world.importer(atrium).apply("0123456789ab")
        with pytest.raises(ImportRefused, match="not a plan hash"):
            await world.importer(atrium).apply("../state")

    world.play(story)
    assert world.google.writes == []
    assert world.state.gtask_count() == 0


def test_a_second_import_finds_nothing_left_to_do(world: World) -> None:
    world.google.user_create(world.inbox, "Renew the passport")
    world.google.user_create(world.book, "Review chapter 7")
    world.task("Review chapter 7", assignee=OWNER)
    world.task("Book the dentist", assignee=OWNER)

    async def story(atrium: McpAtrium) -> None:
        name, _ = await world.dry_run(atrium)
        await world.importer(atrium).apply(name)
        _, plan = await world.dry_run(atrium)
        assert (plan.create, plan.pair, plan.upload, plan.ambiguous) == ((), (), (), ())
        assert plan.snapshot.linked == (3, 3)
        world.later()
        assert (await world.cycle(atrium)).counts == {}

    world.play(story)
    assert len(world.tasks()) == 3 and len(world.live()) == 3


# --- undo ---------------------------------------------------------------------------------------


def test_undo_deletes_only_the_google_tasks_the_import_made(world: World) -> None:
    own = world.google.user_create(world.inbox, "Renew the passport", notes="photos")
    matched = world.google.user_create(world.book, "Review chapter 7", notes="editor")
    untouched = world.google.user_create(world.book, "Old idea")
    world.google.user_edit(untouched, GTaskDraft(completed=True))
    paired = world.task("Review chapter 7", assignee=OWNER, priority="p1", description="Plot")
    uploaded = world.task("Book the dentist", assignee=OWNER)
    original = {g: dict(world.google.items[g]) for g in (own, matched)}

    async def story(atrium: McpAtrium) -> None:
        name, _ = await world.dry_run(atrium)
        record: Record = await world.importer(atrium).apply(name)
        done = await world.importer(atrium).undo(name, "2026-12-14T10:00:00Z")
        assert len(done.deleted) == 1 and set(done.restored) == {own, matched}
        assert done.made == [str(record.created[0]["task"])]

    world.play(story)
    assert {i["id"] for i in world.live()} == {own, matched, untouched}
    for gid in (own, matched):
        for key in ("title", "notes"):
            assert world.google.items[gid][key] == original[gid][key]
    assert world.state.gtask_count() == 0
    assert world.refs(paired) == [] and world.refs(uploaded) == []
    deletes = [g for op, g in world.google.writes if op == "delete"]
    assert len(deletes) == 1 and deletes[0] not in (own, matched, untouched)


def test_undo_leaves_a_google_task_edited_since_the_import(world: World) -> None:
    gid = world.google.user_create(world.inbox, "Renew the passport")

    async def story(atrium: McpAtrium) -> None:
        name, _ = await world.dry_run(atrium)
        await world.importer(atrium).apply(name)
        world.later()
        world.google.user_edit(gid, GTaskDraft(title="Renew both passports"))
        done = await world.importer(atrium).undo(name, "2026-12-14T10:00:00Z")
        assert done.left == [gid] and done.deleted == []

    world.play(story)
    assert world.google.items[gid]["title"] == "Renew both passports"
