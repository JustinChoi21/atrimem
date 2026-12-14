"""Pure rules of the Google Tasks sync (ADR-025 ④ · REQ-034): which tasks go up, how a title
carries the priority, how a description becomes Google's notes and back, and how one pair's two
sides are merged (the rule of ADR-024 ⑧ over the task fields).
"""

from dataclasses import dataclass, fields, replace
from datetime import date, datetime

from atrium.core.domain.feed import is_agent_mail
from integrations.gcal_sync.google_tasks import GTask
from integrations.gcal_sync.mapping import UNTITLED, parse_summary
from integrations.gcal_sync.model import DONE, TaskValues, TaskView

DEFAULT_PRIORITY = "p2"  # no `[pN]` prefix in Google
DESCRIPTION_OUT = 8000  # the longest description that goes to Google whole
CLIPPED = "(full text in Atrium)"
FOOTER = "— Atrium {task_id} {url}"
FOOTER_START = "— Atrium T-"
NOTE_PREFIX = "Google Tasks sync: "
NOTE_MAX = 5000  # Atrium's longest progress note
SHOWN_MAX = 3000  # the longest losing value a note quotes
TASK_FIELDS = tuple(f.name for f in fields(TaskValues))


def goes_up(task: TaskView, member: str, paired: bool, from_google: bool = False) -> bool:
    """Whether `task` belongs in Google Tasks (ADR-025 ④). Sensitive, withdrawn and agent-mail
    tasks never do. A task not yet paired goes up when it is the member's and not done. A paired
    one stays while it is the member's — or, when it was made in Google, while nobody holds it;
    done is synced by checking it in Google."""
    if task.sensitive or task.retracted or is_agent_mail(task.title):
        return False
    if paired:
        return task.assignee == member or (task.assignee is None and from_google)
    return task.assignee == member and task.status != DONE


def gtask_title(title: str, priority: str) -> str:
    """A Google title: `[p1] Write the report`; `p2` has no prefix."""
    return title if priority in ("", DEFAULT_PRIORITY) else f"[{priority}] {title}"


def read_title(text: str) -> tuple[str, str]:
    """A Google title as (task title, priority); no prefix is `p2`."""
    title, priority = parse_summary(text)
    return title, priority or DEFAULT_PRIORITY


def clip(description: str) -> str:
    """The description as Google gets it: the start of a long one, marked."""
    if len(description) <= DESCRIPTION_OUT:
        return description
    return f"{description[:DESCRIPTION_OUT]}\n\n{CLIPPED}"


def notes_out(description: str, task_id: str, url: str) -> str:
    """Google's notes: the (clipped) description and a last line pointing to the Atrium task."""
    footer = FOOTER.format(task_id=task_id, url=url).rstrip()
    body = clip(description)
    return f"{body}\n\n{footer}" if body else footer


def notes_text(notes: str) -> str:
    """Google's notes without the bridge's last line."""
    head, _, last = notes.rstrip().rpartition("\n")
    if last.startswith(FOOTER_START):
        return head.rstrip()
    if not head and notes.lstrip().startswith(FOOTER_START):
        return ""
    return notes.rstrip()


def atrium_values(task: TaskView, default_list: str) -> TaskValues:
    """The synced fields as Atrium has them; an empty `list` is the default list."""
    done = task.status == DONE
    return TaskValues(
        task.title, task.priority, task.due, done, task.description, task.list or default_list
    )


@dataclass(frozen=True, slots=True)
class GoogleSide:
    """What the Google task says, read against the last synced values. `lost` is an edit of a
    clipped note: it may not replace the full description and becomes a note instead."""

    values: TaskValues
    lost: str = ""


def google_values(gtask: GTask, list_title: str, synced: TaskValues) -> GoogleSide:
    title, priority = read_title(gtask.title)
    text = notes_text(gtask.notes)
    description, lost = text, ""
    if text == clip(synced.description):
        description = synced.description
    elif len(synced.description) > DESCRIPTION_OUT:
        description, lost = synced.description, text
    values = TaskValues(title, priority, gtask.due, gtask.completed, description, list_title)
    return GoogleSide(values, lost)


def new_task_values(gtask: GTask, list_title: str) -> TaskValues:
    """A Google task with no pair, as the values of the task it becomes."""
    title, priority = read_title(gtask.title)
    description = notes_text(gtask.notes)
    done = gtask.completed
    return TaskValues(title or UNTITLED, priority, gtask.due, done, description, list_title)


# --- merge ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TaskMerge:
    """One pair's outcome: the values both sides end with, the fields Atrium and Google must
    change, and the losing values to keep as notes."""

    values: TaskValues
    to_atrium: tuple[str, ...]
    to_google: tuple[str, ...]
    notes: tuple[str, ...]


def shown(value: object) -> str:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "done" if value else "not done"
    if value is None:
        return "none"
    text = str(value)
    return text if len(text) <= SHOWN_MAX else text[:SHOWN_MAX] + "…"


def lost_note(field: str, value: object, loser: str, winner: str) -> str:
    note = (
        f'{NOTE_PREFIX}the {loser} {field} "{shown(value)}" was replaced by a later {winner}'
        " change."
    )
    return note[:NOTE_MAX]


def merge_task(
    synced: TaskValues,
    google: TaskValues,
    atrium: TaskValues,
    google_at: datetime,
    atrium_at: datetime,
) -> TaskMerge:
    """Field by field: a side that still has the synced value did not change it; when both changed
    a field to different values the later change wins (a tie goes to Atrium) and the other value
    becomes a note (ADR-024 ⑧)."""
    merged = synced
    notes: list[str] = []
    for name in TASK_FIELDS:
        old, from_google, from_atrium = (getattr(v, name) for v in (synced, google, atrium))
        value = from_atrium
        if from_google != old and from_atrium in (old, from_google):
            value = from_google
        elif from_google != old:
            google_wins = google_at > atrium_at
            value = from_google if google_wins else from_atrium
            loser = ("Atrium", from_atrium) if google_wins else ("Google Tasks", from_google)
            winner = "Google Tasks" if google_wins else "Atrium"
            notes.append(lost_note(name, loser[1], loser[0], winner))
        merged = replace(merged, **{name: value})
    to_atrium = tuple(n for n in TASK_FIELDS if getattr(merged, n) != getattr(atrium, n))
    to_google = tuple(n for n in TASK_FIELDS if getattr(merged, n) != getattr(google, n))
    return TaskMerge(merged, to_atrium, to_google, tuple(notes))


def google_only(synced: TaskValues, google: TaskValues, atrium: TaskValues) -> TaskMerge:
    """A read-only Google task (assigned from Docs or Chat): what Google changed comes in, what
    Atrium changed stays in Atrium."""
    moved = tuple(n for n in TASK_FIELDS if getattr(google, n) != getattr(synced, n))
    to_atrium = tuple(n for n in moved if getattr(google, n) != getattr(atrium, n))
    return TaskMerge(google, to_atrium, (), ())
