"""`gcal-sync retire-calendar` — retire the dedicated calendar of ADR-024 (ADR-025 ⑨).

The order is the point. Deleting a paired event means "done" (ADR-024 ⑦), so the bridge first
forgets every calendar pair and the calendar's link and cursors — its own state only, no Atrium
or Google write — and only then deletes the calendar in Google. With no pair left and the
calendar part off, nothing that happens to the calendar's events can change a task.

A calendar named in `[google] calendar_id` was made by the owner, not the bridge: it is unpaired
and left in Google.
"""

from collections.abc import Callable
from dataclasses import dataclass

from integrations.gcal_sync.config import Config
from integrations.gcal_sync.google import Calendar
from integrations.gcal_sync.state import (
    CALENDAR_ID,
    CALENDAR_RETIRED_AT,
    RETIRING_CALENDAR,
    StateStore,
)


class RetireRefused(Exception):
    """The calendar cannot be retired yet — the message says what to change first."""


@dataclass(frozen=True, slots=True)
class RetirePlan:
    calendar_id: str | None  # the calendar linked now, or still to delete after an earlier apply
    bridge_made: bool  # False for a calendar named in calendar_id: it stays in Google
    task_ids: tuple[str, ...]  # the tasks whose calendar pairs are forgotten
    retired_at: str | None  # set once a retirement finished

    @property
    def nothing(self) -> bool:
        return self.calendar_id is None and not self.task_ids


def plan(config: Config, state: StateStore) -> RetirePlan:
    linked = state.get(CALENDAR_ID) or state.get(RETIRING_CALENDAR)
    return RetirePlan(
        calendar_id=linked,
        bridge_made=linked is not None and not config.calendar_id,
        task_ids=tuple(p.task_id for p in state.pairs()),
        retired_at=state.get(CALENDAR_RETIRED_AT),
    )


def blockers(config: Config, retire: RetirePlan) -> list[str]:
    """What has to change before an apply: the calendar part must be off (or the next cycle or
    `auth` would link a calendar again), and deleting needs the calendar scope."""
    found = []
    if config.calendar_tasks:
        found.append("set [calendar_tasks] enabled = false in gcal-sync.toml first")
    if retire.bridge_made and config.scope == "none":
        found.append(
            'deleting the calendar needs the calendar scope: set [google] scope = "app_created" '
            "and run `gcal-sync auth` again"
        )
    return found


def describe(config: Config, retire: RetirePlan) -> list[str]:
    if retire.nothing:
        when = f" (retired {retire.retired_at})" if retire.retired_at else ""
        return [f"nothing to retire: no calendar is linked and no calendar pair is left{when}"]
    ids = ", ".join(retire.task_ids) or "none"
    lines = [
        f"1. forget {len(retire.task_ids)} calendar pairs ({ids}) and the calendar's link and "
        "cursors — the bridge's state only; no Atrium task changes",
    ]
    if retire.bridge_made:
        lines.append(
            f'2. then delete the calendar "{config.calendar_name}" ({retire.calendar_id}) in '
            "Google, with its events"
        )
    elif retire.calendar_id:
        lines.append(
            f"2. leave the calendar {retire.calendar_id} in Google — you made it (calendar_id); "
            "delete it there yourself if you want"
        )
    return lines


def apply(
    config: Config, state: StateStore, calendar: Callable[[], Calendar], stamp: str
) -> RetirePlan:
    """Forget the pairs (one transaction), then delete the calendar. A delete that fails is
    tried again by the next apply: the calendar to delete is kept in the state until it is gone."""
    retire = plan(config, state)
    problems = blockers(config, retire)
    if problems:
        raise RetireRefused("; ".join(problems))
    if retire.nothing:
        return retire
    delete_later = retire.calendar_id if retire.bridge_made else None
    state.retire_calendar(delete_later)
    if delete_later:
        calendar().delete_calendar(delete_later)
        state.put(RETIRING_CALENDAR, None)
    state.put(CALENDAR_RETIRED_AT, stamp)
    return retire


def done(config: Config, retired: RetirePlan) -> list[str]:
    """What an apply did."""
    if retired.nothing:
        return describe(config, retired)
    lines = [f"forgot {len(retired.task_ids)} calendar pairs — no task changed"]
    if retired.bridge_made:
        lines.append(f'deleted the calendar "{config.calendar_name}" in Google')
    elif retired.calendar_id:
        lines.append(f"left the calendar {retired.calendar_id} in Google (you made it)")
    lines.append(
        'next: once nothing needs the calendar any more, set [google] scope = "none" and run '
        "`gcal-sync auth` to drop the calendar scope"
    )
    return lines
