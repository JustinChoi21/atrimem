"""One cycle of the Google Tasks sync (ADR-025 ④ · REQ-034).

Atrium tasks ↔ every list of the owner's Google Tasks, both ways. Like the calendar cycle
(`engine.py`) it reads both sides, plans every write, stops before writing anything when the plan
would change more than `limit` tasks, then writes and moves the cursors on — a cycle that breaks
off is read again, and the last synced values make the replay harmless (ADR-024 ⑧).

1. Google: each list's tasks changed since its cursor (`updatedMin` with a 2-minute overlap — no
   `syncToken` in Tasks), minus those whose `updated` the bridge already saw. Once a day every task
   of every list, so a paired task missing from Google is reported.
2. Atrium: the tasks named by `list_activity` since the cursor (every open task of the member on
   the first run), the tasks paired with what changed in Google, and the pairs of a renamed list.
3. Per task: no pair → a new Google task when it goes up; deleted in Google → task `done`, but
   only on Google's explicit `deleted` item — a task or list merely missing from a listing is
   reported and left as it is, and a list Google confirms gone lets its pairs go (ADR-025 ④);
   marked sensitive (or no longer visible) → the pair is let go and Google is left alone; out of the
   filter → the Google task is deleted; otherwise the field merge. New Google tasks become tasks.
4. Each pair is also an external reference on the task (`gtasks:<id>`): with the state file lost,
   the bridge pairs again instead of making a second task on either side.
"""

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial

from integrations.gcal_sync.atrium_mcp import (
    GTASKS_REF,
    AtriumError,
    Cursor,
    FieldValue,
    TasksAtrium,
)
from integrations.gcal_sync.engine import (
    CHANGE_LIMIT,
    CONFLICT,
    MAX_DESCRIPTION,
    MAX_TITLE,
    STATE_ONLY,
    NotLinked,
    Report,
    SafetyStop,
    Step,
)
from integrations.gcal_sync.google import GoogleNotFound
from integrations.gcal_sync.google_tasks import GoogleTasks, GTask, GTaskDraft, TaskList, skip_seen
from integrations.gcal_sync.model import DONE, READY, GtaskPair, TaskValues, TaskView
from integrations.gcal_sync.state import (
    GTASKS_ACTIVITY_SEQ,
    GTASKS_ACTIVITY_TS,
    GTASKS_FULL_AT,
    ListMark,
    StateStore,
)
from integrations.gcal_sync.tasks_mapping import (
    NOTE_MAX,
    NOTE_PREFIX,
    TASK_FIELDS,
    TaskMerge,
    atrium_values,
    clip,
    goes_up,
    google_only,
    google_values,
    gtask_title,
    merge_task,
    new_task_values,
    notes_out,
    notes_text,
)

_log = logging.getLogger(__name__)
FULL_CHECK = timedelta(days=1)
LIST_MAX = 100  # Atrium's `list` field
CLEARED = ""  # an empty value clears a field in Atrium's `update` (null leaves it as it is)
NEW_TASK_NOTE = "Created from Google Tasks."
PAIRED_NOTE = NOTE_PREFIX + "paired with an existing Google task by `gcal-sync import tasks`."
FROM_GOOGLE_NOTES = (NEW_TASK_NOTE, PAIRED_NOTE)  # a task whose Google task came first
DELETED_NOTE = NOTE_PREFIX + "deleted in Google Tasks, marked done."
SUBTASK_NOTE = NOTE_PREFIX + "subtask of {parent} in Google Tasks."
NO_LIST_NOTE = (
    NOTE_PREFIX + 'there is no Google Tasks list "{name}", so the task stays in "{kept}" there.'
    " Make the list in Google Tasks (the bridge never makes lists) or pick another."
)
LOST_NOTES_NOTE = (
    NOTE_PREFIX + "this edit of the shortened notes in Google Tasks was not applied, because the"
    ' description is longer than Google shows: "{text}"'
)
UNSYNCED_NOTE = (
    NOTE_PREFIX + 'the Google Tasks change "{title}" was not applied because the task no longer'
    " syncs."
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class TasksSettings:
    member: str  # whose tasks go up and who gets the tasks made in Google (P-n)
    default_list: str = ""  # the Google list for a task without `list`; "" = Google's first list
    limit: int = CHANGE_LIMIT
    now: Callable[[], datetime] = _utcnow


@dataclass(slots=True)
class GoogleView:
    """What one cycle read from Google."""

    lists: dict[str, TaskList]
    marks: dict[str, ListMark]
    fresh: list[GTask]
    listed: set[str] | None  # every Google task id, on a full check
    renamed: set[str]
    default: TaskList
    titles: dict[str, str] = field(default_factory=dict)  # list title → list id
    absent_lists: set[str] = field(default_factory=set)  # paired lists missing from this listing
    gone_lists: set[str] = field(default_factory=set)  # paired lists Google says are deleted

    def title_of(self, list_id: str) -> str:
        return self.lists[list_id].title


def _clean(text: str) -> str:
    return text.replace("\n", " ").strip()


def pick_default(lists: list[TaskList], wanted: str) -> TaskList:
    """The Google list for a task without `list`: `wanted` by title, or Google's first list."""
    if not lists:
        raise NotLinked("Google Tasks has no task list")
    for task_list in lists:
        if not wanted or task_list.title == wanted:
            return task_list
    raise NotLinked(f'no Google Tasks list "{wanted}" ([google_tasks] default_list)')


def view_of(lists: list[TaskList], default: TaskList) -> GoogleView:
    """A view of the lists alone — for steps run outside a cycle (`tasks_import.py`)."""
    titles: dict[str, str] = {}
    for task_list in lists:
        titles.setdefault(task_list.title, task_list.id)
    return GoogleView({t.id: t for t in lists}, {}, [], None, set(), default, titles)


def _newest(tasks: Iterable[GTask], before: datetime | None) -> datetime | None:
    stamps = [t.updated for t in tasks] + ([before] if before else [])
    return max(stamps) if stamps else None


class TasksSync:
    """The cycle over the owner's Google Tasks, one Atrium connection and one state file."""

    def __init__(
        self, google: GoogleTasks, atrium: TasksAtrium, state: StateStore, settings: TasksSettings
    ) -> None:
        self.google = google
        self.atrium = atrium
        self.state = state
        self.settings = settings
        self.report = Report()
        self._pairs: dict[str, GtaskPair] = {}
        self._adopted: set[str] = set()
        self._created: dict[str, str] = {}  # Google task id → task made from it this cycle
        self._view: GoogleView | None = None

    @property
    def view(self) -> GoogleView:
        assert self._view is not None
        return self._view

    async def run_cycle(self, force: bool = False) -> Report:
        """Read, plan, check the limit (unless `force`), write, move the cursors."""
        self.report = Report()
        full = self._full_check_due()
        self._view = self._pull_google(full)
        changed, cursor = await self._pull_atrium()
        steps = await self._plan(changed)
        touched = {s.key for s in steps if s.kind != STATE_ONLY}
        if len(touched) > self.settings.limit and not force:
            raise SafetyStop(len(touched), self.settings.limit)
        for step in steps:
            await self._run(step)
        self.state.save_gtask_lists(self.view.marks)
        self.state.put(GTASKS_ACTIVITY_TS, cursor.ts)
        self.state.put(GTASKS_ACTIVITY_SEQ, str(cursor.seq))
        if full:
            self.state.put(GTASKS_FULL_AT, self.settings.now().isoformat())
        return self.report

    async def _run(self, step: Step) -> None:
        try:
            await step.run()
        except AtriumError as exc:
            if exc.code == CONFLICT:
                raise  # the task moved on under us — read it again next cycle
            _log.warning("%s %s refused by Atrium: %s", step.kind, step.key, exc)
            self.report.errors.append(f"{step.kind} {step.key}: {exc}")
            return
        except GoogleNotFound as exc:
            _log.warning("%s %s: the Google task is gone: %s", step.kind, step.key, exc)
            self.report.errors.append(f"{step.kind} {step.key}: {exc}")
            return
        if step.kind != STATE_ONLY:
            self.report.count(step.kind)

    # --- steps run by `gcal-sync import tasks` ---------------------------------------------

    def prepare(self, view: GoogleView) -> None:
        """Set up for steps run outside a cycle: the Google view and the pairs as stored now."""
        self._view = view
        self._pairs = {p.task_id: p for p in self.state.gtask_pairs()}
        self._adopted, self._created = set(), {}

    def new_task_step(self, gtask: GTask) -> Step:
        """A new task from an unpaired Google task, as a cycle makes it."""
        return self._new_task(gtask)

    def created_from(self, gtask_id: str) -> str | None:
        """The task `new_task_step` made from `gtask_id`."""
        return self._created.get(gtask_id)

    def upload_steps(self, task: TaskView) -> list[Step]:
        """A new Google task for an unpaired task that goes up, as a cycle makes it."""
        return self._upload(task)

    def push_step(self, pair: GtaskPair, names: set[str], task: TaskView) -> Step:
        """Write `names` of `pair.synced` to Google and keep the pair with Google's answer."""
        return self._push(pair, names, task)

    # --- reading ----------------------------------------------------------------------------

    def _full_check_due(self) -> bool:
        last = self.state.get(GTASKS_FULL_AT)
        return last is None or self.settings.now() - datetime.fromisoformat(last) >= FULL_CHECK

    def _pull_google(self, full: bool) -> GoogleView:
        found = self.google.task_lists()
        default = pick_default(found, self.settings.default_list)
        known = self.state.gtask_lists()
        pairs = self.state.gtask_pairs()
        marks: dict[str, ListMark] = {}
        items: list[GTask] = []
        listed: set[str] | None = set() if full else None
        for task_list in found:
            mark = known.get(task_list.id)
            since = None if full or mark is None else mark.since
            got = self.google.changed(task_list.id, since)
            items.extend(got)
            if listed is not None:
                listed |= {t.id for t in got}
            before = mark.since if mark else None
            marks[task_list.id] = ListMark(task_list.title, _newest(got, before))
        lists = {t.id: t for t in found}
        renamed = {k for k, m in known.items() if k in lists and m.title != lists[k].title}
        absent, gone = self._missing_lists({p.list_id for p in pairs} - set(lists))
        marks |= {k: m for k, m in known.items() if k in absent}  # keep the cursor for next time
        seen = {p.gtask_id: p.seen for p in pairs}
        titles: dict[str, str] = {}
        for task_list in found:
            titles.setdefault(task_list.title, task_list.id)
        fresh = skip_seen(items, seen)
        return GoogleView(lists, marks, fresh, listed, renamed, default, titles, absent, gone)

    def _missing_lists(self, missing: set[str]) -> tuple[set[str], set[str]]:
        """Paired lists the listing left out, split by asking Google for each one: (absent from
        this answer only, deleted). Only a 404 for the list itself counts as deleted."""
        absent: set[str] = set()
        gone: set[str] = set()
        for list_id in sorted(missing):
            try:
                self.google.task_list(list_id)
            except GoogleNotFound:
                gone.add(list_id)
                continue
            absent.add(list_id)
        return absent, gone

    async def _pull_atrium(self) -> tuple[set[str], Cursor]:
        """The changed task ids since the cursor; every open task of the member on the first run."""
        ts, seq = self.state.get(GTASKS_ACTIVITY_TS), self.state.get(GTASKS_ACTIVITY_SEQ)
        if ts is None or seq is None:
            head = await self.atrium.head()
            return {t.id for t in await self.atrium.member_tasks(self.settings.member)}, head
        return await self.atrium.changed_tasks(Cursor(ts, int(seq)))

    # --- planning ---------------------------------------------------------------------------

    async def _plan(self, changed: set[str]) -> list[Step]:
        self._pairs = {p.task_id: p for p in self.state.gtask_pairs()}
        self._adopted, self._created = set(), {}
        steps, by_task = await self._plan_google()
        self._report_missing(by_task)
        examine = set(by_task) | changed
        examine |= {p.task_id for p in self._pairs.values() if p.list_id in self.view.renamed}
        examine |= {p.task_id for p in self._pairs.values() if p.list_id in self.view.gone_lists}
        if self.view.listed is not None:
            examine |= set(self._pairs)
        for task_id in sorted(examine, key=_id_order):
            task = await self.atrium.get_task(task_id)
            steps.extend(self._task_steps(task_id, by_task.get(task_id), task))
        return steps

    def _report_missing(self, by_task: dict[str, GTask]) -> None:
        """Report the pairs Google left out of this cycle's listing. Absence is never a delete
        (ADR-025 ④): a listing can be cut short, and a list can drop out of one answer, so the
        task is left as it is. Only Google's `deleted` item completes a task."""
        listed, view = self.view.listed, self.view
        for pair in sorted(self._pairs.values(), key=lambda p: _id_order(p.task_id)):
            if pair.task_id in by_task:
                continue
            if pair.list_id in view.gone_lists:
                why = f"Google Tasks list {pair.list_id} is deleted; pair let go, task left as is"
            elif pair.list_id in view.absent_lists:
                why = f"Google Tasks list {pair.list_id} is missing from the listing; left as is"
            elif listed is not None and pair.gtask_id not in listed:
                why = f"Google task {pair.gtask_id} is missing from the full listing; left as is"
            else:
                continue
            _log.warning("%s: %s", pair.task_id, why)
            self.report.skipped.append(f"{pair.task_id}: {why}")

    async def _plan_google(self) -> tuple[list[Step], dict[str, GTask]]:
        """Steps for Google tasks with no pair, and the paired Google tasks by task id."""
        steps: list[Step] = []
        by_task: dict[str, GTask] = {}
        paired = {p.gtask_id: p.task_id for p in self._pairs.values()}
        released = self.state.released()
        refs: dict[str, str] | None = None
        for gtask in sorted(self.view.fresh, key=lambda t: t.parent is not None):
            if gtask.id in paired:
                by_task[paired[gtask.id]] = gtask
            elif gtask.id in released:
                if gtask.deleted:
                    steps.append(self._state(gtask.id, partial(self.state.unrelease, gtask.id)))
            else:
                refs = await self.atrium.gtask_refs() if refs is None else refs
                steps.extend(self._unpaired(gtask, refs.get(gtask.id), by_task))
        return steps, by_task

    def _unpaired(self, gtask: GTask, owner: str | None, by_task: dict[str, GTask]) -> list[Step]:
        if owner is not None and owner not in self._pairs:
            return [self._adopt(gtask, owner, by_task)]
        if owner is not None:
            _log.warning("Google task %s is a second copy of %s; left alone", gtask.id, owner)
            self.report.skipped.append(f"second Google task {gtask.id} of {owner}")
            return []
        if gtask.deleted or gtask.completed or gtask.hidden:
            return []  # history, not a new task
        return [self._new_task(gtask)]

    def _adopt(self, gtask: GTask, task_id: str, by_task: dict[str, GTask]) -> Step:
        """A Google task the bridge paired before its state was lost: pair it again from the
        task's `gtasks:` reference instead of making a second task."""
        values = new_task_values(gtask, self.view.title_of(gtask.list_id))
        pair = GtaskPair(task_id, gtask.id, gtask.list_id, values, gtask.updated, gtask.assigned)
        self._pairs[task_id] = pair
        self._adopted.add(task_id)
        by_task[task_id] = gtask
        return self._state(task_id, lambda: self.state.save_gtask(pair))

    def _task_steps(self, task_id: str, gtask: GTask | None, task: TaskView | None) -> list[Step]:
        pair = self._pairs.get(task_id)
        member = self.settings.member
        if pair is None:
            return self._upload(task) if task and goes_up(task, member, paired=False) else []
        if gtask is None and pair.list_id in self.view.gone_lists:
            return [self._release(pair)]  # the list is deleted: let go, never `done`
        if gtask is None and pair.list_id not in self.view.lists:
            return []  # the list is missing from this answer only: wait for the next cycle
        if gtask is not None and gtask.deleted:
            return self._google_deleted(pair, task)
        if task is None or task.sensitive:
            return [self._release(pair)]
        if not pair.from_google and any(n in task.notes for n in FROM_GOOGLE_NOTES):
            pair = replace(pair, from_google=True)  # paired again after the state was lost
            self._pairs[task_id] = pair
        if not goes_up(task, member, paired=True, from_google=pair.from_google):
            return self._leave(pair, gtask, task)
        return self._merge(pair, gtask, task)

    # --- the per-task outcomes --------------------------------------------------------------

    def _google_deleted(self, pair: GtaskPair, task: TaskView | None) -> list[Step]:
        """Google returned the task as `deleted`: the task becomes `done` (never withdrawn —
        REQ-033) and the pair is dropped; reopening the task uploads it again."""
        steps: list[Step] = []
        live = task is not None and not task.retracted and not task.sensitive
        if task is not None and live and task.status != DONE:
            steps.append(self._mark_done(task, pair))
        steps.append(self._state(pair.task_id, lambda: self.state.forget_gtask(pair.task_id)))
        if task is not None and live:
            steps.extend(self._drop_refs(task, {pair.gtask_id}))
        return steps

    def _release(self, pair: GtaskPair) -> Step:
        """Marked sensitive (or no longer visible to the bridge): let the pair go, leave the
        Google task as it is (ADR-025 ④)."""
        return self._state(pair.task_id, lambda: self.state.release(pair.gtask_id, pair.list_id))

    def _leave(self, pair: GtaskPair, gtask: GTask | None, task: TaskView) -> list[Step]:
        """Out of the filter (handed to someone else, withdrawn, made agent mail): delete the
        Google task — unless Google does not let the bridge edit it — and drop the pair. A
        Google edit made in the same minute is kept as a note while the task is visible."""
        steps = [self._delete_gtask(pair)]
        if not task.retracted:
            steps.extend(self._drop_refs(task, {pair.gtask_id}))
            if gtask is not None and gtask.updated != pair.seen:
                body = UNSYNCED_NOTE.format(title=_clean(gtask.title))[:NOTE_MAX]
                key = f"gtasks-unsynced:{gtask.id}:{gtask.updated.isoformat()}"
                steps.append(self._note(task.id, body, key))
        return steps

    def _merge(self, pair: GtaskPair, gtask: GTask | None, task: TaskView) -> list[Step]:
        list_title = self.view.title_of(gtask.list_id if gtask else pair.list_id)
        synced = self._synced(pair, gtask, task)
        side = google_values(gtask, list_title, synced) if gtask else None
        google = side.values if side else replace(synced, list=list_title)
        atrium = atrium_values(task, self.view.default.title)
        steps: list[Step] = []
        noted = ""
        if atrium.list != synced.list and atrium.list not in self.view.titles:
            noted = task.list
            if pair.noted != task.list:
                steps.append(self._no_list_note(task, synced.list))
            atrium = replace(atrium, list=synced.list)
        merge = self._decide(pair, synced, google, atrium, gtask, task)
        if side and side.lost:
            steps.append(self._lost_notes_note(task, side.lost, gtask))
        steps.extend(self._apply(pair, merge, task, gtask, noted, bool(side and side.lost)))
        return steps

    def _synced(self, pair: GtaskPair, gtask: GTask | None, task: TaskView) -> TaskValues:
        """The pair's last synced values. A pair made again from a reference has Google's notes
        as its description; when they are the task's clipped description, the task's text."""
        synced = pair.synced
        adopted = pair.task_id in self._adopted and gtask is not None
        if adopted and gtask is not None and notes_text(gtask.notes) == clip(task.description):
            synced = replace(synced, description=task.description)
        return synced

    def _decide(
        self,
        pair: GtaskPair,
        synced: TaskValues,
        google: TaskValues,
        atrium: TaskValues,
        gtask: GTask | None,
        task: TaskView,
    ) -> TaskMerge:
        if pair.readonly:
            return google_only(synced, google, atrium)
        google_at = gtask.updated if gtask else pair.seen
        return merge_task(synced, google, atrium, google_at, task.updated_at)

    def _apply(
        self,
        pair: GtaskPair,
        merge: TaskMerge,
        task: TaskView,
        gtask: GTask | None,
        noted: str,
        rewrite_notes: bool,
    ) -> list[Step]:
        steps: list[Step] = []
        edits = {n: _field(merge.values, n) for n in merge.to_atrium if n != "done"}
        if edits:
            steps.append(self._edit_task(task, edits))
        if "done" in merge.to_atrium:
            steps.append(self._set_status(task, DONE if merge.values.done else READY, gtask))
        for n, note in enumerate(merge.notes):
            steps.append(self._note(task.id, note, f"gtasks-conflict:{task.id}:{task.ver}:{n}"))
        to_google = set(merge.to_google) | ({"description"} if rewrite_notes else set())
        list_id = gtask.list_id if gtask else pair.list_id
        seen = gtask.updated if gtask else pair.seen
        new_pair = replace(pair, list_id=list_id, synced=merge.values, seen=seen, noted=noted)
        if to_google and not pair.readonly:
            steps.append(self._push(new_pair, to_google, task))
        elif new_pair != pair:
            steps.append(self._state(task.id, lambda: self.state.save_gtask(new_pair)))
        return steps

    def _upload(self, task: TaskView) -> list[Step]:
        """A task that goes up and has no pair: back to the Google task it had before it was
        marked sensitive, or a new Google task at the top of its list."""
        released = self.state.released()
        for _, ext_id in task.refs:
            gtask_id = ext_id.removeprefix(GTASKS_REF)
            known = ext_id.startswith(GTASKS_REF) and gtask_id in released
            if known and released[gtask_id] in self.view.lists:
                return [self._repair(task, gtask_id, released[gtask_id])]
        steps: list[Step] = []
        target = self.view.titles.get(task.list) if task.list else self.view.default.id
        if target is None:
            steps.append(self._no_list_note(task, self.view.default.title))
        steps.append(self._insert(task, target or self.view.default.id))
        return steps

    # --- steps ------------------------------------------------------------------------------

    def _state(self, key: str, change: Callable[[], None]) -> Step:
        async def run() -> None:
            change()

        return Step(key, STATE_ONLY, run)

    def _new_task(self, gtask: GTask) -> Step:
        list_title = self.view.title_of(gtask.list_id)
        values = new_task_values(gtask, list_title)

        async def run() -> None:
            key = f"gtasks:{gtask.id}"
            task_id = await self.atrium.create_task(self._new_fields(values), key)
            self._created[gtask.id] = task_id
            await self.atrium.add_note(task_id, NEW_TASK_NOTE, f"gtasks-note:{gtask.id}")
            if gtask.parent:
                parent = self._parent_of(gtask.parent)
                body = SUBTASK_NOTE.format(parent=parent)
                await self.atrium.add_note(task_id, body, f"gtasks-subtask:{gtask.id}")
            task = await self.atrium.get_task(task_id)
            url = task.url if task else ""
            await self.atrium.add_ref(
                task_id,
                GTASKS_REF + gtask.id,
                gtask.web_link,
                list_title[:LIST_MAX],
                f"gtasks-ref:{gtask.id}",
            )
            seen = gtask.updated
            synced = replace(values, description=values.description[:MAX_DESCRIPTION])
            if not gtask.assigned:
                notes = notes_out(synced.description, task_id, url)
                seen = self.google.patch(gtask.list_id, gtask.id, GTaskDraft(notes=notes)).updated
            pair = GtaskPair(task_id, gtask.id, gtask.list_id, synced, seen, gtask.assigned)
            self.state.save_gtask(replace(pair, from_google=True))

        return Step(f"gtask:{gtask.id}", "task_created", run)

    def _new_fields(self, values: TaskValues) -> dict[str, str]:
        fields = {
            "title": values.title[:MAX_TITLE],
            "status": READY,
            "assignee": self.settings.member,
            "priority": values.priority,
            "list": values.list[:LIST_MAX],
        }
        if values.due:
            fields["due"] = values.due.isoformat()
        if values.description.strip():
            fields["description"] = values.description[:MAX_DESCRIPTION]
        return fields

    def _parent_of(self, gtask_id: str) -> str:
        if gtask_id in self._created:
            return self._created[gtask_id]
        for pair in self._pairs.values():
            if pair.gtask_id == gtask_id:
                return pair.task_id
        return "another task"

    def _insert(self, task: TaskView, list_id: str) -> Step:
        title = self.view.title_of(list_id)
        values = replace(atrium_values(task, title), list=title)
        noted = task.list if task.list and task.list != title else ""

        async def run() -> None:
            draft = GTaskDraft(
                title=gtask_title(values.title, values.priority),
                notes=notes_out(values.description, task.id, task.url),
                due=values.due,
            )
            made = self.google.insert(list_id, draft)
            pair = GtaskPair(task.id, made.id, list_id, values, made.updated, noted=noted)
            self.state.save_gtask(pair)
            await self._replace_refs(task, made, title)

        return Step(task.id, "gtask_created", run)

    async def _replace_refs(self, task: TaskView, made: GTask, label: str) -> None:
        """One `gtasks:` reference on the task, for `made`, labelled with its list's name."""
        for ref, ext_id in task.refs:
            if ext_id.startswith(GTASKS_REF):
                await self.atrium.remove_ref(task.id, ref)
        key = f"gtasks-ref:{made.id}:{label}"
        await self.atrium.add_ref(task.id, GTASKS_REF + made.id, made.web_link, label, key)

    def _repair(self, task: TaskView, gtask_id: str, list_id: str) -> Step:
        """Pair a task again with the Google task it left when it was marked sensitive: Atrium's
        values overwrite it. When Google no longer has it the pair is dropped again and the next
        cycle uploads a new one."""
        values = atrium_values(task, self.view.title_of(list_id))
        if values.list not in self.view.titles:
            values = replace(values, list=self.view.title_of(list_id))
        pair = GtaskPair(task.id, gtask_id, list_id, values, datetime.min.replace(tzinfo=UTC))
        return self._push(pair, set(TASK_FIELDS), task, kind="gtask_repaired")

    def _push(
        self, pair: GtaskPair, names: set[str], task: TaskView, kind: str = "gtask_updated"
    ) -> Step:
        """Write `names` of `pair.synced` to the Google task, moving it first when the list
        changed, and keep the pair with what Google answered."""
        values = pair.synced
        target = self.view.titles.get(values.list, pair.list_id)
        draft = _draft(values, names, task)

        async def run() -> None:
            moved: GTask | None = None
            list_id, seen = pair.list_id, pair.seen
            try:
                if "list" in names and target != pair.list_id:
                    moved = self.google.move(list_id, pair.gtask_id, target)
                    list_id, seen = target, moved.updated
                if draft != GTaskDraft():
                    seen = self.google.patch(list_id, pair.gtask_id, draft).updated
            except GoogleNotFound:
                self.state.forget_gtask(pair.task_id)
                self.state.unrelease(pair.gtask_id)
                raise
            self.state.save_gtask(replace(pair, list_id=list_id, seen=seen))
            if moved is not None:
                await self._replace_refs(task, moved, values.list)

        return Step(pair.task_id, kind, run)

    def _delete_gtask(self, pair: GtaskPair) -> Step:
        async def run() -> None:
            if not pair.readonly:
                self.google.delete(pair.list_id, pair.gtask_id)
            self.state.forget_gtask(pair.task_id)

        return Step(pair.task_id, "gtask_deleted", run)

    def _drop_refs(self, task: TaskView, gtask_ids: set[str]) -> list[Step]:
        refs = [r for r, ext in task.refs if ext.removeprefix(GTASKS_REF) in gtask_ids]

        async def run() -> None:
            for ref in refs:
                await self.atrium.remove_ref(task.id, ref)

        return [Step(task.id, "ref_removed", run)] if refs else []

    def _edit_task(self, task: TaskView, fields: dict[str, FieldValue]) -> Step:
        async def run() -> None:
            await self.atrium.edit_task(task.id, fields, task.ver)

        return Step(task.id, "task_updated", run)

    def _set_status(self, task: TaskView, status: str, gtask: GTask | None) -> Step:
        stamp = gtask.updated.isoformat() if gtask else str(task.ver)

        async def run() -> None:
            await self.atrium.set_status(task.id, status, f"gtasks-status:{task.id}:{stamp}")

        return Step(task.id, "task_done" if status == DONE else "task_reopened", run)

    def _mark_done(self, task: TaskView, pair: GtaskPair) -> Step:
        async def run() -> None:
            await self.atrium.set_status(task.id, DONE, f"gtasks-done:{pair.gtask_id}")
            await self.atrium.add_note(task.id, DELETED_NOTE, f"gtasks-done-note:{pair.gtask_id}")

        return Step(task.id, "task_done", run)

    def _note(self, task_id: str, body: str, key: str) -> Step:
        async def run() -> None:
            await self.atrium.add_note(task_id, body, key)

        return Step(task_id, "note_added", run)

    def _no_list_note(self, task: TaskView, kept: str) -> Step:
        body = NO_LIST_NOTE.format(name=task.list, kept=kept)[:NOTE_MAX]
        return self._note(task.id, body, f"gtasks-nolist:{task.id}:{task.list}")

    def _lost_notes_note(self, task: TaskView, text: str, gtask: GTask | None) -> Step:
        body = LOST_NOTES_NOTE.format(text=text)
        if len(body) > NOTE_MAX:
            body = body[: NOTE_MAX - 2] + '…"'
        stamp = gtask.updated.isoformat() if gtask else ""
        return self._note(task.id, body, f"gtasks-lost-notes:{task.id}:{stamp}")


def _field(values: TaskValues, name: str) -> FieldValue:
    """One synced value as Atrium's `update` takes it."""
    value = getattr(values, name)
    if name == "due":
        return value.isoformat() if value else CLEARED
    return str(value)


def _draft(values: TaskValues, names: set[str], task: TaskView) -> GTaskDraft:
    """The Google write for the changed `names` (the list is a move, not part of the draft)."""
    retitle = bool({"title", "priority"} & names)
    return GTaskDraft(
        title=gtask_title(values.title, values.priority) if retitle else None,
        notes=notes_out(values.description, task.id, task.url) if "description" in names else None,
        completed=values.done if "done" in names else None,
        due=values.due if "due" in names else None,
        clear_due="due" in names and values.due is None,
    )


def _id_order(task_id: str) -> int:
    number = task_id.partition("-")[2]
    return int(number) if number.isdigit() else 0
