"""`gcal-sync import tasks` — the first, reviewed pairing of Atrium tasks and Google Tasks
(ADR-025 ⑦).

- `--dry-run` reads both sides and writes a plan file named by the hash of its content. It writes
  nothing to Atrium, Google or the bridge's state.
- `--apply --plan HASH` reads both sides again, rebuilds the plan with the choices the plan file
  holds and refuses unless the hash is the same: the hash, not the 20-change limit, is the check.
  It also refuses while an item is ambiguous. Every Google task it makes, and what it changed on
  the owner's own Google tasks, goes to a record beside the plan, written after each item.
- `--undo HASH` deletes the Google tasks that import made — no other Google task — puts back the
  title, notes and date of the owner's Google tasks it changed (when nobody edited them since) and
  forgets the pairs. Tasks it made in Atrium are left to the owner (Activity, Undo).

What is planned:
- An open Google task (completed, hidden and deleted ones are history) that no pair, no `gtasks:`
  reference and no released item holds: paired with the one open Atrium task of the same title —
  ignoring surrounding spaces, case and a `[pN]` prefix — whose date is the same or missing on
  one side, across lists; when exactly one task matches it and it matches no other Google task.
  Otherwise, with no match, it becomes a new task, as a sync cycle would make it (a subtask too:
  flat, with a note naming its parent). More than one match, or a match held by another person,
  is ambiguous: nothing is paired until `--pair GTASK=T-n` or `--new GTASK` settles it.
- A pair takes the list and the title from Google (the priority too when the Google title has a
  `[pN]` prefix) and the description from Atrium (Google's notes when Atrium has none); different
  Google notes are kept as a task note. The date is the one either side has.
- An Atrium task that goes up (the member's, not done, not sensitive, withdrawn or agent mail) and
  is in no pair becomes a new Google task, as a sync cycle would make it.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

from atrium.core.domain.feed import is_agent_mail
from integrations.gcal_sync.atrium_mcp import GTASKS_REF, TasksAtrium
from integrations.gcal_sync.engine import MAX_DESCRIPTION, MAX_TITLE
from integrations.gcal_sync.google_tasks import GoogleTasks, GTask, GTaskDraft, TaskList
from integrations.gcal_sync.mapping import parse_summary
from integrations.gcal_sync.model import DONE, GtaskPair, TaskValues, TaskView
from integrations.gcal_sync.state import StateStore
from integrations.gcal_sync.tasks_engine import (
    LIST_MAX,
    PAIRED_NOTE,
    TasksSettings,
    TasksSync,
    pick_default,
    view_of,
)
from integrations.gcal_sync.tasks_mapping import (
    DEFAULT_PRIORITY,
    NOTE_MAX,
    NOTE_PREFIX,
    goes_up,
    gtask_title,
    notes_text,
)

PLAN_VERSION = 1
IMPORTS_DIR = "imports"
HASH_LENGTH = 12
HASH_FORM = re.compile(r"^[0-9a-f]{12}$")
DIR_MODE, FILE_MODE = 0o700, 0o600
KEPT_NOTE = (
    NOTE_PREFIX + "the Google task's own notes at the import, replaced there by this task's"
    ' description: "{text}"'
)


class ImportRefused(Exception):
    """The import cannot go ahead as asked — the message says why and what to do."""


@dataclass(frozen=True, slots=True)
class Choices:
    """How the owner settled ambiguous items: pair a Google task with a task, or make it new."""

    pair: tuple[tuple[str, str], ...] = ()  # (Google task id, task id)
    new: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Snapshot:
    """What both sides hold that the import may touch, read once."""

    member: str
    lists: tuple[TaskList, ...]
    default: TaskList
    gtasks: tuple[GTask, ...]  # open Google tasks nothing holds yet
    tasks: tuple[TaskView, ...]  # open Atrium tasks that may sync and nothing holds yet
    titles: Mapping[str, str]  # every Google task id → its title (to name a subtask's parent)
    linked: tuple[int, int]  # open Google tasks · Atrium tasks already held (left to the sync)

    def list_title(self, list_id: str) -> str:
        return next(t.title for t in self.lists if t.id == list_id)


@dataclass(frozen=True, slots=True)
class Ambiguous:
    gtask_id: str
    candidates: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class Plan:
    snapshot: Snapshot
    choices: Choices
    create: tuple[str, ...]  # Google task ids → new tasks, parents first
    pair: tuple[tuple[str, str], ...]  # (Google task id, task id)
    upload: tuple[str, ...]  # task ids → new Google tasks
    ambiguous: tuple[Ambiguous, ...]


# --- reading -------------------------------------------------------------------------------------


def _open(gtask: GTask) -> bool:
    return not (gtask.completed or gtask.deleted or gtask.hidden)


def _may_sync(task: TaskView) -> bool:
    return not (
        task.sensitive or task.retracted or task.status == DONE or is_agent_mail(task.title)
    )


async def snapshot(
    google: GoogleTasks, atrium: TasksAtrium, state: StateStore, settings: TasksSettings
) -> Snapshot:
    lists = google.task_lists()
    default = pick_default(lists, settings.default_list)
    refs = await atrium.gtask_refs()
    pairs = state.gtask_pairs()
    held_google = {p.gtask_id for p in pairs} | set(refs) | set(state.released())
    held_tasks = {p.task_id for p in pairs} | set(refs.values())
    found = [g for task_list in lists for g in google.changed(task_list.id, None)]
    order = {t.id: n for n, t in enumerate(lists)}
    found.sort(key=lambda g: (g.parent is not None, order[g.list_id], g.id))
    unfinished = [t for t in await atrium.unfinished_tasks() if _may_sync(t)]
    open_google = [g for g in found if _open(g)]
    return Snapshot(
        member=settings.member,
        lists=tuple(lists),
        default=default,
        gtasks=tuple(g for g in open_google if g.id not in held_google),
        tasks=tuple(t for t in unfinished if t.id not in held_tasks),
        titles={g.id: g.title for g in found},
        linked=(
            sum(g.id in held_google for g in open_google),
            sum(t.id in held_tasks for t in unfinished),
        ),
    )


# --- planning ------------------------------------------------------------------------------------


def same_title(text: str) -> str:
    """A title as matching compares it: no `[pN]` prefix, no surrounding spaces, any case."""
    return parse_summary(text)[0].strip().casefold()


def _dates_agree(one: date | None, other: date | None) -> bool:
    return one is None or other is None or one == other


def _check_choices(snap: Snapshot, choices: Choices) -> None:
    gtask_ids, task_ids = {g.id for g in snap.gtasks}, {t.id for t in snap.tasks}
    chosen = [g for g, _ in choices.pair] + list(choices.new)
    for gtask_id in chosen:
        if gtask_id not in gtask_ids:
            raise ImportRefused(f"{gtask_id} is not an open Google task the import can take")
    if len(set(chosen)) != len(chosen):
        raise ImportRefused("a Google task was settled twice")
    paired = [t for _, t in choices.pair]
    for task_id in paired:
        if task_id not in task_ids:
            raise ImportRefused(f"{task_id} is not an open task the import can pair")
    if len(set(paired)) != len(paired):
        raise ImportRefused("a task was chosen for two Google tasks")


def _candidates(snap: Snapshot, choices: Choices) -> dict[str, list[TaskView]]:
    taken = {t for _, t in choices.pair}
    settled = {g for g, _ in choices.pair} | set(choices.new)
    tasks = [t for t in snap.tasks if t.id not in taken]
    return {
        g.id: [
            t
            for t in tasks
            if same_title(t.title) == same_title(g.title) and _dates_agree(t.due, g.due)
        ]
        for g in snap.gtasks
        if g.id not in settled
    }


def _sort_out(
    snap: Snapshot, found: dict[str, list[TaskView]]
) -> tuple[list[tuple[str, str]], list[Ambiguous]]:
    claims: dict[str, int] = {}
    for tasks in found.values():
        for t in tasks:
            claims[t.id] = claims.get(t.id, 0) + 1
    pairs: list[tuple[str, str]] = []
    unsure: list[Ambiguous] = []
    for gtask_id, tasks in found.items():
        ids = tuple(t.id for t in tasks)
        if len(tasks) > 1:
            unsure.append(Ambiguous(gtask_id, ids, f"{len(tasks)} open tasks match"))
        elif tasks and claims[tasks[0].id] > 1:
            reason = f"{ids[0]} matches {claims[ids[0]]} Google tasks"
            unsure.append(Ambiguous(gtask_id, ids, reason))
        elif tasks and tasks[0].assignee not in (None, snap.member):
            unsure.append(Ambiguous(gtask_id, ids, f"{ids[0]} is {tasks[0].assignee}'s"))
        elif tasks:
            pairs.append((gtask_id, ids[0]))
    return pairs, unsure


def build(snap: Snapshot, choices: Choices) -> Plan:
    """The plan for `snap` with the owner's `choices` — pure, so the same state gives the same
    plan and hash."""
    choices = Choices(tuple(sorted(choices.pair)), tuple(sorted(choices.new)))
    _check_choices(snap, choices)
    found = _candidates(snap, choices)
    pairs, unsure = _sort_out(snap, found)
    pairs = list(choices.pair) + pairs
    paired = {g for g, _ in pairs}
    held = {t for _, t in pairs} | {t for a in unsure for t in a.candidates}
    unsure_ids = {a.gtask_id for a in unsure}
    create = tuple(g.id for g in snap.gtasks if g.id not in paired and g.id not in unsure_ids)
    upload = tuple(
        t.id for t in snap.tasks if t.id not in held and goes_up(t, snap.member, paired=False)
    )
    return Plan(snap, choices, create, tuple(pairs), upload, tuple(unsure))


# --- the plan file -------------------------------------------------------------------------------


def _day(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _upload_list(snap: Snapshot, task: TaskView) -> str:
    titles = {t.title for t in snap.lists}
    return task.list if task.list in titles else snap.default.title


def plan_json(plan: Plan) -> dict[str, Any]:
    """The plan as the file holds it. Each item carries Google's `updated` or the task's `ver`, so
    any change on either side changes the hash."""
    snap = plan.snapshot
    google = {g.id: g for g in snap.gtasks}
    tasks = {t.id: t for t in snap.tasks}

    def gtask(gtask_id: str) -> dict[str, Any]:
        g = google[gtask_id]
        parent = snap.titles.get(g.parent, "") if g.parent else None
        return {
            "gtask": g.id,
            "list": snap.list_title(g.list_id),
            "title": g.title,
            "due": _day(g.due),
            "updated": g.updated.isoformat(),
            "parent": parent,
            "readonly": g.assigned,
        }

    def task(task_id: str) -> dict[str, Any]:
        t = tasks[task_id]
        return {"task": t.id, "ver": t.ver, "title": t.title, "due": _day(t.due)}

    return {
        "version": PLAN_VERSION,
        "member": snap.member,
        "default_list": snap.default.title,
        "choices": {"pair": dict(plan.choices.pair), "new": list(plan.choices.new)},
        "create": [gtask(g) for g in plan.create],
        "pair": [{"google": gtask(g), "atrium": task(t)} for g, t in plan.pair],
        "upload": [task(t) | {"list": _upload_list(snap, tasks[t])} for t in plan.upload],
        "ambiguous": [
            gtask(a.gtask_id) | {"candidates": [task(t) for t in a.candidates], "why": a.reason}
            for a in plan.ambiguous
        ],
        "linked": {"google": snap.linked[0], "atrium": snap.linked[1]},
    }


def digest(content: Mapping[str, Any]) -> str:
    text = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:HASH_LENGTH]


def _folder(bridge: Path) -> Path:
    folder = bridge / IMPORTS_DIR
    folder.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    return folder


def _path(bridge: Path, name: str, kind: str) -> Path:
    if not HASH_FORM.match(name):
        raise ImportRefused(f"{name!r} is not a plan hash ({HASH_LENGTH} hex characters)")
    return _folder(bridge) / f"{name}.{kind}.json"


def _write(path: Path, content: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    path.chmod(FILE_MODE)


def _read(path: Path, what: str) -> dict[str, Any]:
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ImportRefused(f"no {what} {path.name} in {path.parent}") from None
    except (OSError, ValueError) as exc:
        raise ImportRefused(f"cannot read {path}: {exc}") from exc
    if not isinstance(content, dict):
        raise ImportRefused(f"{path} is not a {what}")
    return content


def save_plan(bridge: Path, plan: Plan) -> tuple[str, Path]:
    """Write the plan file; its name is its hash."""
    content = plan_json(plan)
    name = digest(content)
    path = _path(bridge, name, "plan")
    _write(path, content)
    return name, path


def stored_choices(bridge: Path, name: str) -> Choices:
    choices = _read(_path(bridge, name, "plan"), "plan").get("choices") or {}
    pair = tuple(sorted((str(g), str(t)) for g, t in (choices.get("pair") or {}).items()))
    return Choices(pair, tuple(str(g) for g in choices.get("new") or []))


# --- the record ----------------------------------------------------------------------------------


@dataclass
class Record:
    """What one apply did, written after each item so an import that broke off can be undone."""

    plan: str
    created: list[dict[str, Any]] = field(default_factory=list)  # Google tasks → new tasks
    paired: list[dict[str, Any]] = field(default_factory=list)  # Google tasks ↔ existing tasks
    uploaded: list[dict[str, Any]] = field(default_factory=list)  # tasks → new Google tasks
    undone_at: str | None = None

    def save(self, bridge: Path) -> None:
        _write(_path(bridge, self.plan, "record"), asdict(self))


def load_record(bridge: Path, name: str) -> Record:
    content = _read(_path(bridge, name, "record"), "import record")
    return Record(
        plan=name,
        created=list(content.get("created") or []),
        paired=list(content.get("paired") or []),
        uploaded=list(content.get("uploaded") or []),
        undone_at=content.get("undone_at"),
    )


def _before(gtask: GTask) -> dict[str, Any]:
    """A Google task as it was before the import touched it."""
    return {
        "gtask": gtask.id,
        "title": gtask.title,
        "notes": gtask.notes,
        "due": _day(gtask.due),
    }


# --- a pair's values -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Matched:
    values: TaskValues  # what the pair keeps as synced
    edits: dict[str, str]  # the task's changes
    to_google: set[str]  # the Google task's changes
    kept: str  # a note with Google's own notes, when another description wins


def _edits(task: TaskView, target: TaskValues) -> dict[str, str]:
    edits = {}
    if task.title != target.title:
        edits["title"] = target.title
    if task.priority != target.priority:
        edits["priority"] = target.priority
    if task.due != target.due and target.due is not None:
        edits["due"] = target.due.isoformat()
    if task.description != target.description:
        edits["description"] = target.description
    if task.list != target.list:
        edits["list"] = target.list
    return edits


def matched(gtask: GTask, task: TaskView, list_title: str) -> Matched:
    """The two sides of a new pair brought together (module docstring)."""
    raw_title, prefix = parse_summary(gtask.title)
    title, google_notes = raw_title[:MAX_TITLE], notes_text(gtask.notes)
    target = TaskValues(
        title,
        prefix or task.priority or DEFAULT_PRIORITY,
        task.due or gtask.due,
        False,
        task.description if task.description.strip() else google_notes[:MAX_DESCRIPTION],
        list_title[:LIST_MAX],
    )
    if gtask.assigned:  # Google does not let the bridge edit it: it is synced as Google has it
        synced = replace(
            target, priority=prefix or DEFAULT_PRIORITY, due=gtask.due, description=google_notes
        )
        return Matched(synced, _edits(task, target), set(), "")
    kept = ""
    if google_notes.strip() and google_notes != target.description:
        kept = KEPT_NOTE.format(text=google_notes)[:NOTE_MAX]
    to_google = {"description"}
    to_google |= {"title"} if gtask_title(target.title, target.priority) != gtask.title else set()
    to_google |= {"due"} if target.due != gtask.due else set()
    return Matched(target, _edits(task, target), to_google, kept)


# --- applying ------------------------------------------------------------------------------------


@dataclass
class Importer:
    google: GoogleTasks
    atrium: TasksAtrium
    state: StateStore
    settings: TasksSettings
    bridge: Path  # the bridge's folder: the plan files and records live in `imports/`

    async def dry_run(self, choices: Choices) -> tuple[str, Path, Plan]:
        plan = build(await snapshot(self.google, self.atrium, self.state, self.settings), choices)
        name, path = save_plan(self.bridge, plan)
        return name, path, plan

    async def apply(self, name: str) -> Record:
        choices = stored_choices(self.bridge, name)
        plan = build(await snapshot(self.google, self.atrium, self.state, self.settings), choices)
        now = digest(plan_json(plan))
        if now != name:
            raise ImportRefused(
                f"plan {name} no longer matches Google Tasks and Atrium (it would be {now} now): "
                "run `import tasks --dry-run` again and review the new plan"
            )
        if plan.ambiguous:
            raise ImportRefused(
                f"{len(plan.ambiguous)} items are ambiguous: settle each with --pair or --new in "
                "a new dry run"
            )
        record = Record(name)
        record.save(self.bridge)
        await self._run(plan, record)
        return record

    async def _run(self, plan: Plan, record: Record) -> None:
        snap = plan.snapshot
        google = {g.id: g for g in snap.gtasks}
        sync = TasksSync(self.google, self.atrium, self.state, self.settings)
        view = view_of(list(snap.lists), snap.default)
        sync.prepare(view)
        for gtask_id, task_id in plan.pair:
            await self._pair(sync, google[gtask_id], task_id, snap, record)
        sync.prepare(view)  # the subtasks of paired tasks name them
        for gtask_id in plan.create:
            gtask = google[gtask_id]
            await sync.new_task_step(gtask).run()
            made = sync.created_from(gtask_id)
            record.created.append(_before(gtask) | {"task": made, "list_id": gtask.list_id})
            record.save(self.bridge)
        for task_id in plan.upload:
            await self._upload(sync, task_id, record)

    async def _task(self, task_id: str) -> TaskView:
        task = await self.atrium.get_task(task_id)
        if task is None:
            raise ImportRefused(f"{task_id} is no longer visible to the bridge")
        return task

    async def _pair(
        self, sync: TasksSync, gtask: GTask, task_id: str, snap: Snapshot, record: Record
    ) -> None:
        task = await self._task(task_id)
        list_title = snap.list_title(gtask.list_id)
        found = matched(gtask, task, list_title)
        if found.edits:
            await self.atrium.edit_task(task.id, found.edits, task.ver)
        if found.kept:
            await self.atrium.add_note(task.id, found.kept, f"gtasks-import-notes:{gtask.id}")
        await self.atrium.add_note(task.id, PAIRED_NOTE, f"gtasks-import-pair:{gtask.id}")
        label = list_title[:LIST_MAX]
        key = f"gtasks-import-ref:{gtask.id}"
        await self.atrium.add_ref(task.id, GTASKS_REF + gtask.id, gtask.web_link, label, key)
        record.paired.append(_before(gtask) | {"task": task.id, "list_id": gtask.list_id})
        record.save(self.bridge)
        pair = GtaskPair(task.id, gtask.id, gtask.list_id, found.values, gtask.updated)
        pair = replace(pair, readonly=gtask.assigned, from_google=True)
        if gtask.assigned:
            self.state.save_gtask(pair)
        else:
            await sync.push_step(pair, found.to_google, task).run()

    async def _upload(self, sync: TasksSync, task_id: str, record: Record) -> None:
        task = await self._task(task_id)
        for step in sync.upload_steps(task):
            await step.run()
        pair = self.state.gtask_pair(task_id)
        if pair is not None:
            item = {"task": task_id, "gtask": pair.gtask_id, "list_id": pair.list_id}
            record.uploaded.append(item)
            record.save(self.bridge)

    # --- undo -----------------------------------------------------------------------------

    async def undo(self, name: str, stamp: str) -> "Undone":
        record = load_record(self.bridge, name)
        now = {g.id: g for t in self.google.task_lists() for g in self.google.changed(t.id, None)}
        done = Undone()
        for item in record.uploaded:
            self.google.delete(item["list_id"], item["gtask"])
            done.deleted.append(item["gtask"])
            await self._unpair(item)
        for item in record.paired + record.created:
            self._restore(item, now.get(item["gtask"]), done)
            await self._unpair(item)
        done.made = [str(i["task"]) for i in record.created if i.get("task")]
        record.undone_at = stamp
        record.save(self.bridge)
        return done

    def _restore(self, item: Mapping[str, Any], gtask: GTask | None, done: "Undone") -> None:
        """Put back what the import changed on the owner's Google task — only when its `updated`
        is still the one the bridge left (nobody edited it since)."""
        pair = self.state.gtask_pair(str(item.get("task")))
        if gtask is None or gtask.deleted:
            return
        if pair is None or pair.gtask_id != gtask.id or pair.seen != gtask.updated:
            done.left.append(gtask.id)
            return
        due = date.fromisoformat(item["due"]) if item.get("due") else None
        draft = GTaskDraft(title=item["title"], notes=item["notes"], due=due)
        self.google.patch(gtask.list_id, gtask.id, replace(draft, clear_due=due is None))
        done.restored.append(gtask.id)

    async def _unpair(self, item: Mapping[str, Any]) -> None:
        task_id, gtask_id = item.get("task"), str(item["gtask"])
        if not task_id:
            return
        pair = self.state.gtask_pair(str(task_id))
        if pair is not None and pair.gtask_id == gtask_id:
            self.state.forget_gtask(str(task_id))
        task = await self.atrium.get_task(str(task_id))
        for ref, ext_id in task.refs if task else ():
            if ext_id == GTASKS_REF + gtask_id:
                await self.atrium.remove_ref(str(task_id), ref)


@dataclass
class Undone:
    deleted: list[str] = field(default_factory=list)  # Google tasks the import made, deleted
    restored: list[str] = field(default_factory=list)  # owner's Google tasks put back
    left: list[str] = field(default_factory=list)  # owner's Google tasks edited since: left
    made: list[str] = field(default_factory=list)  # tasks the import made in Atrium


# --- what the commands print ---------------------------------------------------------------------


def _quoted(item: Mapping[str, Any]) -> str:
    due = f" · {item['due']}" if item.get("due") else ""
    return f'"{item["title"]}"{due}'


def _lines(items: Iterable[str]) -> list[str]:
    return [f"    {line}" for line in items]


def describe(content: Mapping[str, Any]) -> list[str]:
    """The plan for a person to review."""
    create, pairs = content["create"], content["pair"]
    upload, unsure = content["upload"], content["ambiguous"]
    lines = [f"Google → new Atrium tasks: {len(create)}"]
    lines += _lines(
        f"+ {_quoted(i)} in {i['list']}"
        + (f' (subtask of "{i["parent"]}")' if i["parent"] is not None else "")
        for i in create
    )
    lines.append(f"pairs with existing Atrium tasks: {len(pairs)}")
    lines += _lines(
        f"= {_quoted(p['google'])} in {p['google']['list']} ↔ {p['atrium']['task']} "
        f"{_quoted(p['atrium'])}"
        for p in pairs
    )
    lines.append(f"Atrium → new Google tasks: {len(upload)}")
    lines += _lines(f"^ {i['task']} {_quoted(i)} → {i['list']}" for i in upload)
    lines.append(f"ambiguous (not paired): {len(unsure)}")
    lines += _lines(
        f"? {i['gtask']} {_quoted(i)} in {i['list']}: {i['why']} — "
        + ", ".join(f"{c['task']} {_quoted(c)}" for c in i["candidates"])
        for i in unsure
    )
    linked = content["linked"]
    lines.append(
        f"already paired (left to the sync): {linked['google']} Google · {linked['atrium']} Atrium"
    )
    return lines
