"""The values the bridge reduces a task, an event and a Google task to (ADR-024 ⑤ · ADR-025 ④)."""

from dataclasses import dataclass
from datetime import UTC, date, datetime

DONE = "done"
READY = "ready"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Values:
    """The synced fields of one pair: what both sides agreed on last (ADR-024 ⑧)."""

    title: str
    priority: str
    due: date
    status: str


@dataclass(frozen=True, slots=True)
class TaskView:
    """One Atrium task as the bridge's connection sees it (`get` / `list` over MCP)."""

    id: str
    ver: int
    title: str
    status: str
    priority: str
    assignee: str | None
    due: date | None
    updated_at: datetime
    url: str = ""
    retracted: bool = False
    sensitive: bool = False
    description: str = ""  # only in a `get` answer; `list` items carry no bodies
    list: str = ""  # the outside to-do list's name (ADR-025 ④)
    refs: tuple[tuple[int, str], ...] = ()  # (ref number, ext_id) of its external references
    notes: tuple[str, ...] = ()  # its progress notes' bodies (only in a `get` answer)

    def values(self) -> Values | None:
        """The synced fields, or None without a due date."""
        if self.due is None:
            return None
        return Values(self.title, self.priority, self.due, self.status)


@dataclass(frozen=True, slots=True)
class EventView:
    """One event of the dedicated calendar (Google `events.list` item)."""

    id: str
    summary: str
    day: date | None
    updated: datetime
    cancelled: bool = False
    timed: bool = False
    recurring: bool = False
    description: str = ""
    task_id: str | None = None  # the private extended property the bridge sets (ADR-024 ⑥)
    # Who made it and what kind it is (#276): only the account's own plain events become tasks —
    # an invitation, a Gmail-made event or a birthday is someone else's text.
    mine: bool = False  # Google `creator.self`
    event_type: str = "default"  # Google `eventType`


@dataclass(frozen=True, slots=True)
class EventDraft:
    """What to write to an event; None leaves a part as it is. A new `day` on a timed event moves
    its date and keeps its time and length (ADR-024 ⑤)."""

    summary: str | None = None
    day: date | None = None
    description: str | None = None
    task_id: str | None = None


@dataclass(frozen=True, slots=True)
class Pair:
    """A task and its event, with the values last synced."""

    task_id: str
    event_id: str
    synced: Values


@dataclass(frozen=True, slots=True)
class TaskValues:
    """The synced fields of a task ↔ Google task pair (ADR-025 ④ · REQ-034): what both sides
    agreed on last. `list` is the Google list's title; `description` is Atrium's full text."""

    title: str
    priority: str
    due: date | None
    done: bool
    description: str
    list: str


@dataclass(frozen=True, slots=True)
class GtaskPair:
    """A task and its Google task. `seen` is Google's `updated` the bridge last saw or wrote —
    an item that comes back with the same stamp is not a change. `readonly` marks a task assigned
    from Docs or Chat, which Google does not let the bridge edit. `noted` is a `list` value that
    names no Google list and was already reported in a note. `from_google` marks a task made
    from a Google task: it stays up while nobody holds it (ADR-025 ④)."""

    task_id: str
    gtask_id: str
    list_id: str
    synced: TaskValues
    seen: datetime
    readonly: bool = False
    noted: str = ""
    from_google: bool = False
