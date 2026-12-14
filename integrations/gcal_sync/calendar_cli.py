"""The calendar reader's commands (ADR-025 ③ · issue 246): `gcal-sync calendars` and
`gcal-sync import calendar --dry-run` / `--apply --plan HASH`.

- `calendars` lists every calendar Google shows the account — name, access, whether the reader
  takes it (`[calendar] include` / `exclude`, subscribed ones such as public holidays left out)
  and how many events it holds in the last `PAST_DAYS` and the next `FUTURE_DAYS` days (a
  recurring series counts once). The owner checks the decision-3 table against this list at
  rollout (RUNBOOK §6.31).
- `import calendar --dry-run` plans the first read of every chosen calendar and prints the copies
  per calendar and the plan's hash; nothing is written, no cursor moves.
- `--apply --plan HASH` plans again and refuses when the hash differs (something changed since the
  dry run); otherwise it writes the plan without the per-cycle limits — the owner saw the numbers.

An excluded calendar is never read, so not one of its events reaches Atrium.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from integrations.gcal_sync.calendar_engine import (
    FUTURE_DAYS,
    PAST_DAYS,
    CalendarReader,
    EventsAtrium,
    ReadPlan,
)
from integrations.gcal_sync.config import Config
from integrations.gcal_sync.google_calendars import CalendarInfo, CalendarSource, GoogleJson
from integrations.gcal_sync.state import StateStore
from integrations.gcal_sync.tasks_import import ImportRefused

PROG = "gcal-sync"


def reader(
    config: Config,
    source: CalendarSource,
    atrium: EventsAtrium | None,
    state: StateStore,
    clock: Callable[[], datetime],
) -> CalendarReader:
    """The reader over the calendars the config chooses (`atrium` None: plan only)."""

    def chosen(calendar: CalendarInfo) -> bool:
        return config.reads(calendar.key, calendar.name, calendar.subscribed)

    return CalendarReader(source, atrium or _NoWrites(), state, clock, chosen)


class _NoWrites:
    async def create_event(self, fields: object, key: str) -> tuple[str, int]:
        raise ImportRefused("a dry run writes nothing")

    async def update_event(self, event_id: str, fields: object, base_ver: int) -> int:
        raise ImportRefused("a dry run writes nothing")


def _when(item: GoogleJson) -> datetime | None:
    start = item.get("start") or {}
    text = start.get("dateTime") or start.get("date")
    if not text:
        return None
    moment = datetime.fromisoformat(str(text))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _counts(source: CalendarSource, key: str, now: datetime) -> tuple[int, int]:
    since = now - timedelta(days=PAST_DAYS)
    until = now + timedelta(days=FUTURE_DAYS)
    stamp = since.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
    items, _ = source.events(key, None, stamp)
    moments = [m for m in map(_when, items) if m is not None and since <= m <= until]
    return sum(m < now for m in moments), sum(m >= now for m in moments)


def calendars_lines(config: Config, source: CalendarSource, now: datetime) -> list[str]:
    lines = [f"calendars (events in the last {PAST_DAYS} · next {FUTURE_DAYS} days):"]
    for calendar in source.calendars():
        taken = config.reads(calendar.key, calendar.name, calendar.subscribed)
        if taken:
            past, future = _counts(source, calendar.key, now)
            counted = f"{past} past · {future} ahead"
        else:
            counted = "not read"
        why = "subscribed" if calendar.subscribed else "excluded"
        mark = "read" if taken else why
        lines.append(
            f"- {calendar.name} [{calendar.access}] {mark} — {counted} — id {calendar.key}"
        )
    return lines


def plan_lines(plan: ReadPlan) -> list[str]:
    lines = [f"calendar import plan {plan.digest()} (nothing was written):"]
    for name, kinds in sorted(plan.counts().items()):
        shown = " · ".join(f"{kind} {n}" for kind, n in sorted(kinds.items()))
        lines.append(f"- {name}: {shown}")
    if not plan.writes:
        lines.append("- nothing to copy")
    lines.append(f"apply with: {PROG} import calendar --apply --plan {plan.digest()}")
    return lines


def checked(plan: ReadPlan, wanted: str | None) -> ReadPlan:
    if not wanted:
        raise ImportRefused("--apply needs --plan HASH (from the dry run)")
    if plan.digest() != wanted:
        raise ImportRefused(
            f"the calendars changed since plan {wanted} (now {plan.digest()}): run the dry run "
            "again and check the numbers"
        )
    return plan
