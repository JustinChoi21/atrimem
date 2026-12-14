"""Entity, command, commit and relation records (ADR-002 · ADR-003 · ARCHITECTURE §4).

These are the shapes every layer passes around. Type-specific fields live in `fields`; the type
registry (ADR-013 ①) decides which keys a type has. Values are JSON-compatible so they can be
stored in change-log events as they are.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol, TypeAlias

JsonValue: TypeAlias = bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"] | None


class Via(StrEnum):
    """The path a change came through."""

    WEB = "web"
    MCP = "mcp"
    CLI = "cli"
    SYSTEM = "system"


class TokenScope(StrEnum):
    """The most a token lets its holder's AI do (ADR-006 ④ · REQ-007) — never beyond the role.

    `capture` is a personal token's only (ADR-022 · REQ-113): it saves a note through `POST
    /capture` and nothing else — no read, no MCP. `feed` is a personal token's only too (ADR-023):
    it opens the read-only task feed `GET /feeds/<token>/tasks.ics` and nothing else — no MCP, no
    capture, no write. OAuth grants are `read` or `write`."""

    READ = "read"
    WRITE = "write"
    CAPTURE = "capture"
    FEED = "feed"


class FeedAssignee(StrEnum):
    """Whose tasks a feed shows (ADR-023 ⑥): the token owner's or nobody's (the default), the
    owner's only, or anyone's the owner can see."""

    ME_OR_NONE = "me_or_none"
    ME = "me"
    ANYONE = "anyone"


class FeedAgentMail(StrEnum):
    """Tasks whose title starts with `[to:` — messages between agents (ADR-023 ⑥): left out (the
    default), shown with the rest, or the only ones shown."""

    EXCLUDE = "exclude"
    INCLUDE = "include"
    ONLY = "only"


@dataclass(frozen=True, slots=True)
class FeedFilter:
    """A `feed` token's filters, stored on its row when it is issued — the address cannot change
    them (ADR-023 ⑥ ⑦). `priorities` empty = every priority; `mask_titles` shows each event as
    "Atrium task T-<n>" only."""

    assignee: FeedAssignee = FeedAssignee.ME_OR_NONE
    priorities: tuple[str, ...] = ()
    agent_mail: FeedAgentMail = FeedAgentMail.EXCLUDE
    mask_titles: bool = False


@dataclass(frozen=True, slots=True)
class AiConnection:
    """The AI connection a call came through (ADR-021 · REQ-018): a personal access token
    (`pat-<n>`) or an OAuth grant (`oauth-<n>`), and whether its sensitive read switch is on for
    this request. Console sessions and the CLI are people, not connections — they carry none and
    always read."""

    key: str
    sensitive_read: bool


@dataclass(frozen=True, slots=True)
class ConnectionSwitch:
    """One live connection's sensitive read switch as `connection.set_sensitive_read` sees it
    (ADR-021 ⑥ · #124): `value` is `off` · `hour` · `on`, `until` the end of an hour that is on."""

    key: str  # `pat-<n>` · `oauth-<n>`
    name: str  # the token's name or the OAuth client's — data, not translated
    value: str
    until: str | None = None


class ConnectionSwitches(Protocol):
    """Where the switches are kept (the token and OAuth stores, joined in atrium/app/wiring.py).
    Only
    `connection.set_sensitive_read` — human, admin, console only — calls `set_switch`."""

    def switch_of(self, key: str) -> ConnectionSwitch | None:
        """The live connection's switch now; None when no live connection has this key."""
        ...

    def set_switch(self, key: str, value: str) -> ConnectionSwitch | None:
        """Set it and return it as it now stands; None when no live connection has this key."""
        ...


@dataclass(frozen=True, slots=True)
class Entity:
    """One entity row — the common columns plus the type's own fields."""

    id: str
    ver: int
    created_at: str  # UTC ISO-8601 with `Z`
    created_by: str  # P-<n> or S-<n>
    created_via: Via
    updated_at: str
    retracted: bool = False
    retracted_reason: str | None = None
    fields: Mapping[str, JsonValue] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Command:
    """What a client asks the write function to do (ADR-003 ①). `cmd` is the idempotency key."""

    cmd: str
    action: str
    actor: str
    via: Via
    client: str | None = None
    target: str | None = None
    base_ver: int | None = None
    args: Mapping[str, JsonValue] = field(default_factory=dict)
    scope: TokenScope | None = None  # the token's ceiling on the MCP path; None = no token
    connection: AiConnection | None = None  # the MCP path's connection; None = a person's path


@dataclass(frozen=True, slots=True)
class CommitEvent:
    """One change inside a commit — `commit_events` row."""

    seq: int
    n: int
    type: str  # `<type>.<past participle>`, e.g. task.status_changed
    target: str
    ver: int  # the target's ver after this event
    before: Mapping[str, JsonValue] | None  # None when the event creates the target
    after: Mapping[str, JsonValue] | None


@dataclass(frozen=True, slots=True)
class Commit:
    """The result of one command — `commits` row plus its events."""

    seq: int
    ts: str
    cmd: str
    action: str
    actor: str
    via: Via
    summary: str  # Activity message key + args (JSON)
    client: str | None = None
    undo_of: int | None = None
    events: tuple[CommitEvent, ...] = ()
    undone_by: int | None = None  # the later commit that undid this one, if any


@dataclass(frozen=True, slots=True)
class Link:
    """A typed relation between two objects — `links` row."""

    from_id: str
    rel: str
    to_id: str
    created_seq: int


@dataclass(frozen=True, slots=True)
class ExternalRef:
    """What an object corresponds to in an outside system — `external_refs` row.

    `system_id` is None when the other side is not a registered System (e.g. a personal brain).
    Never holds secrets or tokens (REQ-008).
    """

    object_id: str
    created_seq: int
    system_id: str | None = None
    ext_id: str | None = None
    url: str | None = None
    label: str | None = None
