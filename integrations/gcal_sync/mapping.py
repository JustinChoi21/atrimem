"""Pure rules of the bridge (ADR-024 ④ ⑤ ⑧): which tasks go out, how a title carries the priority,
and how one pair's two sides are merged.

The outgoing filter is the feed's default (ADR-023 ⑥), taken from the feed's own pure function so
that the subscribed feed and the bridge always agree on what a calendar shows.
"""

import re
from dataclasses import dataclass, replace
from datetime import date, datetime

from atrium.core.contracts.records import FeedFilter
from atrium.core.domain.feed import FeedTask, shown
from integrations.gcal_sync.model import EventView, TaskView, Values

PRIORITIES = ("p1", "p2", "p3")
UNTITLED = "Untitled"
SYNC_FIELDS = ("title", "priority", "due")
_PREFIX = re.compile(r"^\s*\[(p[1-3])\]\s*", re.IGNORECASE)
NOTE_PREFIX = "Google Calendar sync: "
EVENT_NOTE = "Only the title, priority and date sync with Atrium; edit the rest there."


def goes_out(task: TaskView, member: str) -> bool:
    """Whether `task` belongs on the dedicated calendar of `member` (ADR-024 ④)."""
    if task.sensitive or task.retracted:
        return False
    row = FeedTask(
        id=task.id,
        title=task.title,
        status=task.status,
        priority=task.priority,
        assignee=task.assignee,
        due=task.due,
        updated_at=task.updated_at,
        retracted=task.retracted,
    )
    return shown(row, member, FeedFilter())


def summary_of(title: str, priority: str) -> str:
    """An event title: `[p1] Write the report`."""
    return f"[{priority}] {title}" if priority else title


def parse_summary(summary: str) -> tuple[str, str | None]:
    """An event title as (task title, priority); the priority is None without a `[pN]` prefix."""
    match = _PREFIX.match(summary)
    if match is None:
        return summary.strip() or UNTITLED, None
    title = summary[match.end() :].strip()
    return title or UNTITLED, match.group(1).lower()


def event_values(event: EventView, synced: Values) -> Values:
    """What the event says, read against the last synced values: no prefix keeps the priority."""
    title, priority = parse_summary(event.summary)
    return Values(title, priority or synced.priority, event.day or synced.due, synced.status)


def event_description(task_url: str) -> str:
    """The description of an event the bridge makes: the console address and one line on what
    syncs (ADR-024 ⑤)."""
    return f"{task_url}\n\n{EVENT_NOTE}" if task_url else EVENT_NOTE


@dataclass(frozen=True, slots=True)
class Merge:
    """One pair's outcome: the values both sides end with, what Atrium must change, whether the
    event must be rewritten, and the losing values to keep as notes (ADR-024 ⑧)."""

    values: Values
    to_atrium: dict[str, str]
    to_google: bool
    notes: tuple[str, ...]


def _shown(field: str, value: object) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)


def _lost_note(field: str, value: object, loser: str, winner: str) -> str:
    return (
        f'{NOTE_PREFIX}the {loser} {field} "{_shown(field, value)}" was replaced by a later '
        f"{winner} change."
    )


def merge(
    synced: Values,
    google: Values,
    atrium: Values,
    google_at: datetime,
    atrium_at: datetime,
) -> Merge:
    """Merge field by field. A side that still has the synced value did not change it; when both
    changed a field to different values the later change wins (a tie goes to Atrium) and the
    other value becomes a note."""
    merged = synced
    notes: list[str] = []
    for field in SYNC_FIELDS:
        old, from_google, from_atrium = (getattr(v, field) for v in (synced, google, atrium))
        value = from_atrium
        if from_google != old and from_atrium in (old, from_google):
            value = from_google
        elif from_google != old:
            google_wins = google_at > atrium_at
            value = from_google if google_wins else from_atrium
            loser = ("Atrium", from_atrium) if google_wins else ("Google Calendar", from_google)
            winner = "Google Calendar" if google_wins else "Atrium"
            notes.append(_lost_note(field, loser[1], loser[0], winner))
        merged = replace(merged, **{field: value})
    to_atrium = {
        f: _shown(f, getattr(merged, f))
        for f in SYNC_FIELDS
        if getattr(merged, f) != getattr(atrium, f)
    }
    to_google = any(getattr(merged, f) != getattr(google, f) for f in SYNC_FIELDS)
    return Merge(replace(merged, status=atrium.status), to_atrium, to_google, tuple(notes))
