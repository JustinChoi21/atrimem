"""The Google Tasks sync cycle against a fake Google Tasks and a real Atrium (ADR-025 ④ · REQ-034).

Atrium is the real app on a synthetic data folder, reached through the bridge's own MCP client over
an in-process ASGI transport; the bridge's token has the sensitive read switch on, as ADR-025 ⑥
sets it. Nothing touches the network.
"""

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
from integrations.gcal_sync.atrium_mcp import connect
from integrations.gcal_sync.engine import Report, SafetyStop
from integrations.gcal_sync.google import GoogleAuthLost
from integrations.gcal_sync.google_tasks import GTaskDraft
from integrations.gcal_sync.state import GTASKS_ACTIVITY_SEQ, GTASKS_FULL_AT, StateStore
from integrations.gcal_sync.tasks_engine import (
    DELETED_NOTE,
    NEW_TASK_NOTE,
    TasksSettings,
    TasksSync,
)
from integrations.gcal_sync.tasks_mapping import CLIPPED

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"
OWNER = "P-1"
DUE = "2026-12-20"
INBOX = "Inbox"  # the default list: Google's first


@dataclass
class Bridge:
    assembled: Assembled
    app: Starlette
    google: FakeTasks
    state: StateStore
    token: str
    inbox: str
    work: str
    clock: datetime

    async def cycle(self, force: bool = False, limit: int = 20) -> Report:
        transport = httpx2.ASGITransport(app=self.app)
        async with connect(f"{BASE_URL}/mcp", self.token, transport) as atrium:
            settings = TasksSettings(OWNER, limit=limit, now=lambda: self.clock)
            return await TasksSync(self.google, atrium, self.state, settings).run_cycle(force)

    def play(self, story: Callable[[], Awaitable[None]]) -> None:
        async def inside() -> None:
            async with self.app.router.lifespan_context(self.app):
                await story()

        anyio.run(inside)

    def later(self, minutes: int = 1) -> None:
        """Time passes on both clocks the bridge reads."""
        self.google.tick(timedelta(minutes=minutes))
        self.clock += timedelta(minutes=minutes)

    # --- a person in the console ------------------------------------------------------------

    def apply(self, action: str, target: str | None = None, **args: JsonValue) -> str:
        command = Command(uuid4().hex, action, OWNER, Via.WEB, target=target, args=args)
        return self.assembled.service.apply(command).target

    def task(self, title: str, **more: JsonValue) -> str:
        fields: dict[str, JsonValue] = {"title": title, "status": "ready", "assignee": OWNER}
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

    def refs(self, task_id: str) -> list[tuple[str, str]]:
        return [(str(r["ext_id"]), str(r["label"])) for r in self.get(task_id)["external_refs"]]

    def tasks(self) -> list[str]:
        rows = self.assembled.service.conn.execute("SELECT id FROM tasks ORDER BY id").fetchall()
        return [str(r[0]) for r in rows]

    def member(self, name: str) -> str:
        args: dict[str, JsonValue] = {"name": name, "kind": "member", "role": "member"}
        return self.apply("person.create", None, **args | {"active": True})

    # --- Google -----------------------------------------------------------------------------

    def live(self) -> list[dict[str, Any]]:
        return [i for i in self.google.items.values() if not i.get("deleted")]

    def gtask_of(self, task_id: str) -> dict[str, Any]:
        (found,) = [i for i in self.live() if f"— Atrium {task_id} " in i.get("notes", "")]
        return found

    def inserts(self) -> int:
        return sum(1 for op, _ in self.google.writes if op == "insert")


@pytest.fixture
def bridge(tmp_path: Path) -> Iterator[Bridge]:
    data = tmp_path / "data"
    assert main(["--data", str(data), "init"]) == 0
    assembled = assemble(DataFolder(data))
    issued = assembled.tokens.create(OWNER, "Google sync", TokenScope.WRITE)
    assembled.tokens.set_sensitive_read(issued.record.id, SensitiveRead.ON)
    now = datetime.now(UTC)
    google = FakeTasks(now)
    inbox, work = google.user_list(INBOX), google.user_list("Work")
    state = StateStore(tmp_path / "bridge" / "state.sqlite")
    app = assembled.console.app()
    yield Bridge(assembled, app, google, state, issued.token, inbox, work, now)
    state.close()
    assembled.service.conn.close()


# --- Google → Atrium ----------------------------------------------------------------------------


def test_a_new_google_task_becomes_a_ready_task_in_its_list(bridge: Bridge) -> None:
    async def story() -> None:
        gid = bridge.google.user_create(
            bridge.work, "[p1] Renew the passport", due=date(2026, 12, 18), notes="Bring photos"
        )
        report = await bridge.cycle()
        assert report.counts == {"task_created": 1}
        (task_id,) = bridge.tasks()
        fields = bridge.fields(task_id)
        assert (fields["title"], fields["priority"], fields["due"]) == (
            "Renew the passport",
            "p1",
            "2026-12-18",
        )
        assert (fields["status"], fields["assignee"], fields["list"]) == ("ready", OWNER, "Work")
        assert fields["description"] == "Bring photos"
        assert bridge.notes(task_id) == [NEW_TASK_NOTE]
        assert bridge.refs(task_id) == [(f"gtasks:{gid}", "Work")]
        notes = bridge.google.items[gid]["notes"]
        assert notes == f"Bring photos\n\n— Atrium {task_id} {BASE_URL}/tasks/{task_id}"
        bridge.later()
        assert (await bridge.cycle()).counts == {}  # the footer comes back as an echo

    bridge.play(story)
    assert len(bridge.tasks()) == 1


def test_checking_and_unchecking_in_google_finish_and_reopen_the_task(bridge: Bridge) -> None:
    async def story() -> None:
        gid = bridge.google.user_create(bridge.inbox, "Buy stamps")
        await bridge.cycle()
        (task_id,) = bridge.tasks()
        bridge.later()
        bridge.google.user_edit(gid, GTaskDraft(completed=True))
        assert (await bridge.cycle()).counts == {"task_done": 1}
        assert bridge.fields(task_id)["status"] == "done"
        bridge.later()
        bridge.google.user_edit(gid, GTaskDraft(completed=False))
        assert (await bridge.cycle()).counts == {"task_reopened": 1}
        assert bridge.fields(task_id)["status"] == "ready"

    bridge.play(story)


def test_google_edits_of_title_date_and_notes_reach_the_task(bridge: Bridge) -> None:
    async def story() -> None:
        gid = bridge.google.user_create(bridge.inbox, "[p3] Water plants", due=date(2026, 12, 18))
        await bridge.cycle()
        (task_id,) = bridge.tasks()
        assert bridge.fields(task_id)["priority"] == "p3"
        bridge.later()
        footer = bridge.google.items[gid]["notes"]
        edit = GTaskDraft(
            title="Water all plants", due=date(2026, 12, 19), notes=f"Twice\n\n{footer}"
        )
        bridge.google.user_edit(gid, edit)
        assert (await bridge.cycle()).counts == {"task_updated": 1}
        fields = bridge.fields(task_id)
        assert (fields["title"], fields["priority"], fields["due"]) == (
            "Water all plants",
            "p2",  # the prefix was removed in Google
            "2026-12-19",
        )
        assert fields["description"] == "Twice"
        bridge.later()
        bridge.google.user_edit(gid, GTaskDraft(clear_due=True))
        await bridge.cycle()
        assert bridge.fields(task_id)["due"] is None

    bridge.play(story)


def test_moving_a_google_task_to_another_list_changes_the_list_field(bridge: Bridge) -> None:
    async def story() -> None:
        gid = bridge.google.user_create(bridge.inbox, "File the receipts")
        await bridge.cycle()
        (task_id,) = bridge.tasks()
        bridge.later()
        bridge.google.move(bridge.inbox, gid, bridge.work)
        bridge.google.writes.clear()
        assert (await bridge.cycle()).counts == {"task_updated": 1}
        assert bridge.fields(task_id)["list"] == "Work"
        assert bridge.google.writes == []

    bridge.play(story)


def test_renaming_a_google_list_renames_the_list_of_its_tasks(bridge: Bridge) -> None:
    task_id = bridge.task("Quarterly plan", list="Work")

    async def story() -> None:
        await bridge.cycle()
        bridge.later()
        bridge.google.user_rename_list(bridge.work, "Office")
        assert (await bridge.cycle()).counts == {"task_updated": 1}

    bridge.play(story)
    assert bridge.fields(task_id)["list"] == "Office"


def test_deleting_in_google_marks_the_task_done_and_reopening_uploads_it_again(
    bridge: Bridge,
) -> None:
    task_id = bridge.task("Return the books")

    async def story() -> None:
        await bridge.cycle()
        first = bridge.gtask_of(task_id)["id"]
        bridge.later()
        bridge.google.user_delete(first)
        assert (await bridge.cycle()).counts == {"task_done": 1, "ref_removed": 1}
        assert bridge.fields(task_id)["status"] == "done"
        assert bridge.notes(task_id) == [DELETED_NOTE]
        assert not bridge.get(task_id)["retracted"]  # the bridge never withdraws (REQ-033)
        assert bridge.refs(task_id) == []
        bridge.later()
        assert (await bridge.cycle()).counts == {}
        bridge.apply("task.set_status", task_id, status="ready")
        bridge.later()
        assert (await bridge.cycle()).counts == {"gtask_created": 1}
        assert bridge.gtask_of(task_id)["id"] != first

    bridge.play(story)


def test_a_google_subtask_becomes_its_own_task_with_a_note(bridge: Bridge) -> None:
    async def story() -> None:
        parent = bridge.google.user_create(bridge.inbox, "Move house")
        bridge.google.user_create(bridge.inbox, "Pack books", parent=parent)
        await bridge.cycle()

    bridge.play(story)
    parent_id, child_id = bridge.tasks()
    assert bridge.fields(child_id)["title"] == "Pack books"
    assert f"subtask of {parent_id} in Google Tasks" in bridge.notes(child_id)[-1]


def test_finished_and_deleted_google_tasks_are_not_imported(bridge: Bridge) -> None:
    done = bridge.google.user_create(bridge.inbox, "Old errand")
    bridge.google.user_edit(done, GTaskDraft(completed=True))
    gone = bridge.google.user_create(bridge.inbox, "Never mind")
    bridge.google.user_delete(gone)

    async def story() -> None:
        assert (await bridge.cycle()).counts == {}

    bridge.play(story)
    assert bridge.tasks() == []


# --- Atrium → Google ----------------------------------------------------------------------------


def test_an_owner_task_goes_to_the_default_list_with_its_fields(bridge: Bridge) -> None:
    task_id = bridge.task("Write the report", priority="p1", due=DUE, description="Two pages")

    async def story() -> None:
        assert (await bridge.cycle()).counts == {"gtask_created": 1}

    bridge.play(story)
    item = bridge.gtask_of(task_id)
    assert bridge.google.where[item["id"]] == bridge.inbox
    assert item["title"] == "[p1] Write the report"
    assert item["due"].startswith(DUE)
    assert item["notes"] == f"Two pages\n\n— Atrium {task_id} {BASE_URL}/tasks/{task_id}"
    assert bridge.refs(task_id) == [(f"gtasks:{item['id']}", INBOX)]


def test_a_task_without_a_due_date_goes_up_too(bridge: Bridge) -> None:
    task_id = bridge.task("Someday: learn to juggle", list="Work")

    async def story() -> None:
        await bridge.cycle()

    bridge.play(story)
    item = bridge.gtask_of(task_id)
    assert "due" not in item and bridge.google.where[item["id"]] == bridge.work


def test_a_list_google_does_not_have_is_reported_once_and_not_made(bridge: Bridge) -> None:
    task_id = bridge.task("Call the vet", list="Pets")

    async def story() -> None:
        await bridge.cycle()
        bridge.apply("task.update", task_id, title="Call the vet today")
        bridge.later()
        await bridge.cycle()

    bridge.play(story)
    assert len(bridge.google.lists) == 2  # the bridge never makes lists
    assert bridge.google.where[bridge.gtask_of(task_id)["id"]] == bridge.inbox
    (note,) = bridge.notes(task_id)
    assert '"Pets"' in note and '"Inbox"' in note
    assert bridge.fields(task_id)["list"] == "Pets"  # left as the person wrote it


def test_atrium_edits_and_a_new_list_reach_google(bridge: Bridge) -> None:
    task_id = bridge.task("Draft", due=DUE)

    async def story() -> None:
        await bridge.cycle()
        bridge.apply("task.update", task_id, title="Final draft", priority="p3", list="Work")
        bridge.apply("task.update", task_id, due=None)
        bridge.later()
        assert (await bridge.cycle()).counts == {"gtask_updated": 1}

    bridge.play(story)
    item = bridge.gtask_of(task_id)
    assert item["title"] == "[p3] Final draft" and "due" not in item
    assert bridge.google.where[item["id"]] == bridge.work
    assert bridge.refs(task_id) == [(f"gtasks:{item['id']}", "Work")]


def test_finishing_in_atrium_checks_the_google_task_and_reopening_unchecks_it(
    bridge: Bridge,
) -> None:
    task_id = bridge.task("Pay rent")

    async def story() -> None:
        await bridge.cycle()
        bridge.apply("task.set_status", task_id, status="done")
        bridge.later()
        assert (await bridge.cycle()).counts == {"gtask_updated": 1}
        assert bridge.gtask_of(task_id)["status"] == "completed"
        bridge.apply("task.set_status", task_id, status="in_progress")
        bridge.later()
        await bridge.cycle()
        assert bridge.gtask_of(task_id)["status"] == "needsAction"

    bridge.play(story)


def test_handing_a_task_to_someone_else_deletes_its_google_task(bridge: Bridge) -> None:
    other = bridge.member("Bo Member")
    task_id = bridge.task("Review the lease")

    async def story() -> None:
        await bridge.cycle()
        bridge.apply("task.assign", task_id, assignee=other)
        bridge.later()
        report = await bridge.cycle()
        assert report.counts == {"gtask_deleted": 1, "ref_removed": 1}

    bridge.play(story)
    assert bridge.live() == []
    assert bridge.fields(task_id)["status"] == "ready"
    assert bridge.state.gtask_count() == 0


def test_withdrawing_a_task_deletes_its_google_task(bridge: Bridge) -> None:
    task_id = bridge.task("Duplicate errand")

    async def story() -> None:
        await bridge.cycle()
        bridge.apply("task.retract", task_id, reason="duplicate")
        bridge.later()
        assert (await bridge.cycle()).counts == {"gtask_deleted": 1}

    bridge.play(story)
    assert bridge.live() == []


def test_marking_a_task_sensitive_leaves_google_alone(bridge: Bridge) -> None:
    task_id = bridge.task("Errand that turns private")

    async def story() -> None:
        await bridge.cycle()
        gid = bridge.gtask_of(task_id)["id"]
        writes = list(bridge.google.writes)
        bridge.apply("task.set_sensitive", task_id, sensitive=True)
        bridge.later()
        assert (await bridge.cycle()).counts == {}
        assert bridge.google.writes == writes
        assert bridge.state.gtask_count() == 0
        bridge.later()
        bridge.google.user_edit(gid, GTaskDraft(title="Edited in Google"))
        assert (await bridge.cycle()).counts == {}  # not a new task
        assert bridge.tasks() == [task_id]
        bridge.apply("task.set_sensitive", task_id, sensitive=False)
        bridge.later()
        assert (await bridge.cycle()).counts == {"gtask_repaired": 1}
        assert bridge.inserts() == 1  # paired with the same Google task again
        assert bridge.google.items[gid]["title"] == "Errand that turns private"

    bridge.play(story)


def test_only_the_owners_tasks_go_up(bridge: Bridge) -> None:
    other = bridge.member("Bo Member")
    mine = bridge.task("Mine")
    bridge.task("Nobody's", assignee=None)
    bridge.task("Someone else's", assignee=other)
    bridge.task("[to:Agent] A message between agents")
    bridge.task("Already finished", status="done")
    secret = bridge.task("Sealed errand")
    bridge.apply("task.set_sensitive", secret, sensitive=True)
    withdrawn = bridge.task("Withdrawn")
    bridge.apply("task.retract", withdrawn, reason="duplicate")

    async def story() -> None:
        assert (await bridge.cycle()).counts == {"gtask_created": 1}

    bridge.play(story)
    (item,) = bridge.live()
    assert item["title"] == "Mine" and f"— Atrium {mine} " in item["notes"]


# --- echo, conflicts, long text -----------------------------------------------------------------


def test_the_bridges_own_writes_do_not_echo(bridge: Bridge) -> None:
    task_id = bridge.task("Ship the parcel", due=DUE)

    async def story() -> None:
        await bridge.cycle()
        gid = bridge.gtask_of(task_id)["id"]
        bridge.later()
        bridge.google.user_edit(gid, GTaskDraft(title="Ship the parcel early"))
        bridge.apply("task.update", task_id, due="2026-12-19")
        await bridge.cycle()
        writes = len(bridge.google.writes)
        for _ in range(2):
            bridge.later()
            assert (await bridge.cycle()).counts == {}
        assert len(bridge.google.writes) == writes

    bridge.play(story)
    assert bridge.fields(task_id)["title"] == "Ship the parcel early"
    assert bridge.gtask_of(task_id)["due"].startswith("2026-12-19")


def test_a_later_google_change_wins_and_the_atrium_value_becomes_a_note(bridge: Bridge) -> None:
    task_id = bridge.task("Plan the trip")

    async def story() -> None:
        await bridge.cycle()
        gid = bridge.gtask_of(task_id)["id"]
        bridge.apply("task.update", task_id, title="Plan the trip (Atrium)")
        bridge.later(60)
        bridge.google.user_edit(gid, GTaskDraft(title="Plan the trip (Google)"))
        await bridge.cycle()

    bridge.play(story)
    assert bridge.fields(task_id)["title"] == "Plan the trip (Google)"
    (note,) = bridge.notes(task_id)
    assert '"Plan the trip (Atrium)"' in note and "later Google Tasks change" in note


def test_a_long_description_goes_up_clipped_and_a_google_edit_of_it_is_kept_as_a_note(
    bridge: Bridge,
) -> None:
    long = "x" * 9000
    task_id = bridge.task("Long brief", description=long)

    async def story() -> None:
        await bridge.cycle()
        item = bridge.gtask_of(task_id)
        assert CLIPPED in item["notes"] and len(item["notes"]) < 8192
        bridge.later()
        bridge.google.user_edit(item["id"], GTaskDraft(notes="short now"))
        await bridge.cycle()

    bridge.play(story)
    assert bridge.fields(task_id)["description"] == long
    (note,) = bridge.notes(task_id)
    assert '"short now"' in note
    assert CLIPPED in bridge.gtask_of(task_id)["notes"]  # Google has the clipped text again


# --- safety and recovery ------------------------------------------------------------------------


def test_more_than_twenty_changes_in_one_cycle_stops_before_writing(bridge: Bridge) -> None:
    for n in range(21):
        bridge.task(f"Errand {n}")

    async def story() -> None:
        with pytest.raises(SafetyStop, match="21 tasks"):
            await bridge.cycle()
        assert bridge.google.writes == []
        assert bridge.state.get(GTASKS_ACTIVITY_SEQ) is None
        assert (await bridge.cycle(force=True)).counts == {"gtask_created": 21}

    bridge.play(story)


def test_losing_the_state_file_makes_no_duplicates(bridge: Bridge, tmp_path: Path) -> None:
    mine = bridge.task("Fix the gate", due=DUE)

    async def story() -> None:
        bridge.google.user_create(bridge.work, "Buy paint")
        await bridge.cycle()
        assert len(bridge.tasks()) == 2 and len(bridge.live()) == 2
        bridge.state.close()
        (tmp_path / "bridge" / "state.sqlite").unlink()
        bridge.state = StateStore(tmp_path / "bridge" / "state.sqlite")
        bridge.later()
        await bridge.cycle()
        bridge.later()
        assert (await bridge.cycle()).counts == {}

    bridge.play(story)
    assert len(bridge.tasks()) == 2
    assert len(bridge.live()) == 2 and bridge.inserts() == 1
    assert bridge.state.gtask_count() == 2
    assert bridge.fields(mine)["title"] == "Fix the gate"


def test_a_google_task_missing_from_the_daily_full_check_is_reported_and_left_alone(
    bridge: Bridge,
) -> None:
    task_id = bridge.task("Renew the licence")

    async def story() -> None:
        await bridge.cycle()
        gid = bridge.gtask_of(task_id)["id"]
        del bridge.google.items[gid]  # gone without a trace (no `deleted` item to see)
        bridge.later()
        assert (await bridge.cycle()).counts == {}
        bridge.later(24 * 60)
        report = await bridge.cycle()
        assert report.counts == {}
        assert report.skipped == [
            f"{task_id}: Google task {gid} is missing from the full listing; left as is"
        ]

    bridge.play(story)
    assert bridge.fields(task_id)["status"] == "ready"
    assert bridge.state.gtask_count() == 1


# --- absence is never a delete (only Google's `deleted` item completes a task) ------------------


def _three(bridge: Bridge, **more: JsonValue) -> list[str]:
    return [bridge.task(f"Errand {n}", **more) for n in range(3)]


def _statuses(bridge: Bridge, task_ids: list[str]) -> list[str]:
    return [bridge.fields(t)["status"] for t in task_ids]


def test_a_cut_off_full_listing_completes_no_task(bridge: Bridge) -> None:
    task_ids = _three(bridge)

    async def story() -> None:
        await bridge.cycle()
        bridge.google.withheld |= {bridge.gtask_of(t)["id"] for t in task_ids[1:]}
        bridge.later()
        assert (await bridge.cycle()).counts == {}
        bridge.later(24 * 60)
        report = await bridge.cycle()
        assert report.counts == {} and len(report.skipped) == 2
        bridge.google.withheld.clear()
        bridge.later()
        assert (await bridge.cycle()).counts == {}

    bridge.play(story)
    assert _statuses(bridge, task_ids) == ["ready"] * 3
    assert bridge.state.gtask_count() == 3


def test_a_list_missing_from_one_answer_completes_no_task(bridge: Bridge) -> None:
    task_ids = _three(bridge, list="Work")

    async def story() -> None:
        await bridge.cycle()
        bridge.google.unlisted.add(bridge.work)
        bridge.apply("task.update", task_ids[0], title="Errand 0, edited while the list is away")
        bridge.later(24 * 60)
        report = await bridge.cycle()
        assert report.counts == {} and len(report.skipped) == 3
        assert all("missing from the listing" in line for line in report.skipped)
        bridge.google.unlisted.clear()
        bridge.later()
        assert (await bridge.cycle()).counts == {}  # the Atrium edit went by with the cursor

    bridge.play(story)
    assert _statuses(bridge, task_ids) == ["ready"] * 3
    assert bridge.state.gtask_count() == 3
    assert bridge.state.gtask_lists()[bridge.work].since is not None  # its cursor is kept


def test_a_list_deleted_in_google_lets_its_pairs_go_without_completing_them(
    bridge: Bridge,
) -> None:
    task_ids = _three(bridge, list="Work")

    async def story() -> None:
        await bridge.cycle()
        gids = {bridge.gtask_of(t)["id"] for t in task_ids}
        bridge.google.user_delete_list(bridge.work)
        bridge.later()
        report = await bridge.cycle()
        assert report.counts == {} and len(report.skipped) == 3
        assert all("is deleted; pair let go" in line for line in report.skipped)
        assert set(bridge.state.released()) == gids
        bridge.later()
        assert (await bridge.cycle()) == Report()
        bridge.apply("task.update", task_ids[0], title="Errand 0 again")
        bridge.later()
        assert (await bridge.cycle()).counts.get("gtask_created") == 1  # goes up anew

    bridge.play(story)
    assert _statuses(bridge, task_ids) == ["ready"] * 3
    assert bridge.state.gtask_count() == 1


def test_one_of_three_deleted_in_google_completes_exactly_that_one(bridge: Bridge) -> None:
    task_ids = _three(bridge)

    async def story() -> None:
        await bridge.cycle()
        bridge.later()
        bridge.google.user_delete(bridge.gtask_of(task_ids[1])["id"])
        bridge.later(24 * 60)
        assert (await bridge.cycle()).counts == {"task_done": 1, "ref_removed": 1}

    bridge.play(story)
    assert _statuses(bridge, task_ids) == ["ready", "done", "ready"]


def test_a_failed_cycle_and_its_retry_complete_the_deleted_task_once(bridge: Bridge) -> None:
    task_ids = _three(bridge)

    async def story() -> None:
        await bridge.cycle()
        bridge.later()
        bridge.google.user_delete(bridge.gtask_of(task_ids[0])["id"])
        bridge.google.withheld.add(bridge.gtask_of(task_ids[1])["id"])
        bridge.later(24 * 60)
        with pytest.raises(SafetyStop):
            await bridge.cycle(limit=0)
        bridge.google.auth_lost = True
        with pytest.raises(GoogleAuthLost):
            await bridge.cycle()
        bridge.google.auth_lost = False
        assert (await bridge.cycle()).counts == {"task_done": 1, "ref_removed": 1}
        bridge.later()
        assert (await bridge.cycle()).counts == {}
        bridge.later(24 * 60)
        assert (await bridge.cycle()).counts == {}

    bridge.play(story)
    assert _statuses(bridge, task_ids) == ["done", "ready", "ready"]


def test_listing_everything_again_from_scratch_completes_no_task(bridge: Bridge) -> None:
    task_ids = _three(bridge)

    async def story() -> None:
        await bridge.cycle()
        bridge.state.save_gtask_lists({})  # every list cursor lost
        bridge.state.put(GTASKS_FULL_AT, (bridge.clock - timedelta(days=2)).isoformat())
        bridge.google.withheld.add(bridge.gtask_of(task_ids[2])["id"])
        bridge.later()
        report = await bridge.cycle()
        assert report.counts == {} and len(report.skipped) == 1
        assert all(since is None for _, since in bridge.google.asked[-2:])
        bridge.google.withheld.clear()
        bridge.state.save_gtask_lists({})
        bridge.state.put(GTASKS_FULL_AT, (bridge.clock - timedelta(days=2)).isoformat())
        bridge.later()
        assert (await bridge.cycle()) == Report()

    bridge.play(story)
    assert _statuses(bridge, task_ids) == ["ready"] * 3


def test_a_google_task_assigned_from_docs_is_read_only(bridge: Bridge) -> None:
    async def story() -> None:
        gid = bridge.google.user_create(bridge.inbox, "Reply to the comment")
        bridge.google.items[gid]["assignmentInfo"] = {"surfaceType": "DOCUMENT"}
        await bridge.cycle()
        (task_id,) = bridge.tasks()
        assert bridge.google.writes == []
        bridge.apply("task.update", task_id, title="Reply to the comment today")
        bridge.later()
        await bridge.cycle()
        assert bridge.google.writes == []
        bridge.google.user_edit(gid, GTaskDraft(due=date(2026, 12, 22)))
        bridge.later()
        await bridge.cycle()
        assert bridge.fields(task_id)["due"] == "2026-12-22"
        assert bridge.fields(task_id)["title"] == "Reply to the comment today"

    bridge.play(story)


def test_without_the_sensitive_read_switch_a_hidden_task_still_leaves_google_alone(
    bridge: Bridge,
) -> None:
    bridge.token = bridge.assembled.tokens.create(OWNER, "No switch", TokenScope.WRITE).token
    task_id = bridge.task("Errand that turns private")

    async def story() -> None:
        await bridge.cycle()
        bridge.apply("task.set_sensitive", task_id, sensitive=True)
        bridge.later(24 * 60)  # the daily full check looks at every pair
        assert (await bridge.cycle()).counts == {}

    bridge.play(story)
    assert len(bridge.live()) == 1 and bridge.state.gtask_count() == 0


def test_a_task_made_in_google_stays_up_when_nobody_holds_it(bridge: Bridge) -> None:
    async def story() -> None:
        gid = bridge.google.user_create(bridge.inbox, "Order firewood")
        await bridge.cycle()
        (task_id,) = bridge.tasks()
        bridge.apply("task.update", task_id, assignee=None)
        bridge.later()
        assert (await bridge.cycle()).counts == {}
        assert gid in {i["id"] for i in bridge.live()}

    bridge.play(story)


def test_an_atrium_task_that_loses_its_assignee_leaves_google(bridge: Bridge) -> None:
    task_id = bridge.task("Agent work after all")

    async def story() -> None:
        await bridge.cycle()
        bridge.apply("task.update", task_id, assignee=None)
        bridge.later()
        assert (await bridge.cycle()).counts == {"gtask_deleted": 1, "ref_removed": 1}

    bridge.play(story)
    assert bridge.live() == []


def test_after_a_lost_state_a_task_made_in_google_is_still_known_as_such(
    bridge: Bridge, tmp_path: Path
) -> None:
    async def story() -> None:
        gid = bridge.google.user_create(bridge.inbox, "Order firewood")
        await bridge.cycle()
        (task_id,) = bridge.tasks()
        bridge.state.close()
        (tmp_path / "bridge" / "state.sqlite").unlink()
        bridge.state = StateStore(tmp_path / "bridge" / "state.sqlite")
        bridge.later()
        await bridge.cycle()
        bridge.apply("task.update", task_id, assignee=None)
        bridge.later()
        assert (await bridge.cycle()).counts == {}
        assert gid in {i["id"] for i in bridge.live()}

    bridge.play(story)
