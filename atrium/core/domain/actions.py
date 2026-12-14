"""Named actions — the part of the action catalog that is not a common action (ADR-003 ③ · §6).

Common actions (`<type>.list` · `get` · `search` · `create` · `update` · `retract` · `restore` ·
`purge`) come from the type registry with their grades. The actions here are declared once, in
code, with their grade, required role and MCP tool. `atrium/core/service/catalog.py` merges both
into the action catalog.

`needs` names the types an action works on: the action joins the catalog only while all of them are
defined and switched on. Each issue that defines a type adds that type's named actions here
(ARCHITECTURE §6 — `task.set_status` with Tasks, `meeting.record_outcome` with Meetings, …).

The grade of the relation actions is `write` at most: the write function raises it to the higher of
the two ends' `update` grades for the actual records (a member Person makes it human).
"""

from dataclasses import dataclass

from atrium.core.registry.model import Grade, Role


@dataclass(frozen=True, slots=True)
class NamedAction:
    id: str
    grade: Grade
    role: Role
    mcp_tool: str | None  # None = no MCP tool (console and CLI only)
    writes: bool  # True when it changes company data and leaves a commit
    needs: tuple[str, ...] = ()


NAMED_ACTIONS: tuple[NamedAction, ...] = (
    NamedAction("schema.describe", Grade.READ, Role.MEMBER, "describe_schema", writes=False),
    NamedAction("activity.list", Grade.READ, Role.MEMBER, "list_activity", writes=False),
    # A few days of events and open tasks in one short answer (ADR-025 · REQ-035 · issue 244).
    NamedAction("agenda.list", Grade.READ, Role.MEMBER, "agenda", writes=False, needs=("event",)),
    # One commit with its events — the console's commit detail (SCR-051); no MCP tool.
    NamedAction("activity.get", Grade.READ, Role.MEMBER, None, writes=False),
    # Every live page, task and person with its area and the links between them, capped — the
    # console's memory map (#159). No MCP tool: a whole-store answer is too large per agent call.
    NamedAction("graph.overview", Grade.READ, Role.MEMBER, None, writes=False),
    # Every external reference with the objects that carry it — the console's `/links`, its
    # reverse lookup on detail screens (#221) and the agents' "what links to this folder" (#222).
    NamedAction("external_ref.list", Grade.READ, Role.MEMBER, "list_external_refs", writes=False),
    NamedAction("link.add", Grade.WRITE, Role.MEMBER, "link", writes=True),
    NamedAction("link.remove", Grade.WRITE, Role.MEMBER, "unlink", writes=True),
    NamedAction("external_ref.add", Grade.WRITE, Role.MEMBER, "add_external_ref", writes=True),
    NamedAction(
        "external_ref.remove", Grade.WRITE, Role.MEMBER, "remove_external_ref", writes=True
    ),
    # Tasks (I-10 · SCREENS §5): one task, or a bulk list of tasks as one commit.
    NamedAction("task.set_status", Grade.WRITE, Role.MEMBER, "set_task_status", True, ("task",)),
    NamedAction("task.assign", Grade.WRITE, Role.MEMBER, "assign_task", True, ("task",)),
    NamedAction("task.add_note", Grade.WRITE, Role.MEMBER, "add_task_note", True, ("task",)),
    # Retracting a note is a person's call (ARCHITECTURE §6) — the author's, or an admin's.
    NamedAction("task.retract_note", Grade.HUMAN, Role.MEMBER, None, True, ("task",)),
    # Pages (I-21 · REQ-106): a new title and/or body; every body change is a revision. The history
    # (every revision, one with its body) is a console read with no MCP tool.
    NamedAction("page.revise", Grade.WRITE, Role.MEMBER, "revise_page", True, ("page",)),
    # Part of the body (#54): one section or one exact string (`base_ver` required), or an append.
    NamedAction("page.edit", Grade.WRITE, Role.MEMBER, "edit_page", True, ("page",)),
    NamedAction("page.append", Grade.WRITE, Role.MEMBER, "append_page", True, ("page",)),
    NamedAction("page.history", Grade.READ, Role.MEMBER, None, False, ("page",)),
    # Draw every page's `mentions` from its body once (#66) — `atrium links backfill-mentions`.
    NamedAction("page.fill_mentions", Grade.HUMAN, Role.ADMIN, None, True, ("page",)),
    # Apply an import bundle as one commit (#82 · ADR-019) — `atrium import apply`. Write grade so
    # one console Undo takes the whole import back; admin-only, and no MCP tool.
    NamedAction("page.import", Grade.WRITE, Role.ADMIN, None, True, ("page",)),
    # Sensitive marking (ADR-021 · #121): only an admin, never an AI — no MCP tool.
    NamedAction("page.set_sensitive", Grade.HUMAN, Role.ADMIN, None, True, ("page",)),
    NamedAction("task.set_sensitive", Grade.HUMAN, Role.ADMIN, None, True, ("task",)),
    NamedAction("event.set_sensitive", Grade.HUMAN, Role.ADMIN, None, True, ("event",)),
    # The calendars whose events are all sensitive (ADR-025 ⑥ · #243): the same — an admin only.
    NamedAction("event.set_sensitive_calendars", Grade.HUMAN, Role.ADMIN, None, True, ("event",)),
    # A connection's sensitive read switch (ADR-021 ⑥ · #124): an admin in the console only — no
    # MCP tool and no CLI command (tests/test_sensitive_switch_policy.py).
    NamedAction("connection.set_sensitive_read", Grade.HUMAN, Role.ADMIN, None, writes=True),
    # A member's own language (#170): the sidebar switch, any member, only their own `locale` —
    # human, so no MCP tool (atrium/core/service/locale_writes.py).
    NamedAction("person.set_locale", Grade.HUMAN, Role.MEMBER, None, True, ("person",)),
    # Undo (ARCHITECTURE §5.3): console only. Members undo their own commits (and their AI's);
    # anyone else's needs an admin — the write function decides per commit.
    NamedAction("commit.undo", Grade.HUMAN, Role.MEMBER, None, writes=True),
)
