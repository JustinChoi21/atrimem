"""Which part of the bridge needs which Google scope, and which parts are off because the owner's
consent left their scope out (ADR-025 ⑧).

Google's consent screen lets the owner untick a newly requested scope. Then only the part that
needs it turns off; the other parts keep running, and `status` names the missing scope. Two ways
to learn a scope is missing:

- `auth` records the scopes Google actually granted (`GRANTED_SCOPES`); a part whose scope is not
  among them does not run, and the refresh asks only for what was granted (asking for more makes
  Google refuse the whole refresh).
- A call Google refuses for a missing scope (HTTP 403 `insufficientPermissions` —
  `GoogleScopeMissing`) turns that part off until the next `auth` (`PARTS_OFF`).

With every part that is on turned off, the bridge stops as before (a `GoogleAuthLost` stop).
"""

from dataclasses import dataclass

from integrations.gcal_sync.config import READ_SCOPES, SCOPES, Config
from integrations.gcal_sync.google_session import SCOPE_TASKS
from integrations.gcal_sync.state import StateStore

PART_CALENDAR = "calendar"
PART_TASKS = "google tasks"
PART_READER = "calendar reading"  # every calendar into Atrium event copies (issue 246)
SWITCHES = {
    PART_CALENDAR: "[calendar_tasks]",
    PART_TASKS: "[google_tasks]",
    PART_READER: "[calendar]",
}
GRANTED_SCOPES = "granted_scopes"  # space-separated, as Google lists them; absent = not known
PARTS_OFF = "parts_off"  # parts Google refused for a missing scope, "|"-separated
PARTS_NOTICE = "parts_off_notice"  # the parts a "part off" notice task was already left for
SEPARATOR = "|"


@dataclass(frozen=True, slots=True)
class PartOff:
    part: str
    missing: tuple[str, ...]

    def reason(self) -> str:
        return f"the {self.part} part is off: Google did not grant {', '.join(self.missing)}"

    def fix(self) -> str:
        return (
            f"run `gcal-sync auth` and tick that permission, or set {SWITCHES[self.part]} "
            "enabled = false"
        )


def needed(config: Config) -> dict[str, tuple[str, ...]]:
    """The parts that are switched on and the scopes each one needs."""
    parts: dict[str, tuple[str, ...]] = {}
    calendar = SCOPES[config.scope]
    if config.calendar_tasks and calendar:
        parts[PART_CALENDAR] = (calendar,)
    if config.google_tasks:
        parts[PART_TASKS] = (SCOPE_TASKS,)
    if config.calendar_read:
        parts[PART_READER] = READ_SCOPES
    return parts


def granted(state: StateStore) -> frozenset[str] | None:
    text = state.get(GRANTED_SCOPES)
    return None if text is None else frozenset(text.split())


def remember_grant(state: StateStore, scopes: tuple[str, ...] | None) -> None:
    """After `auth`: what Google granted, and every part gets a fresh start."""
    state.put(GRANTED_SCOPES, None if scopes is None else " ".join(scopes))
    for key in (PARTS_OFF, PARTS_NOTICE):
        state.put(key, None)


def grant_scopes(config: Config, state: StateStore) -> tuple[str, ...]:
    """The scopes to ask a token refresh for: the configured ones Google granted."""
    allowed = granted(state)
    return tuple(s for s in config.scopes if allowed is None or s in allowed)


def parts_off(config: Config, state: StateStore) -> list[PartOff]:
    """The parts that are on but cannot run for a missing scope, in a fixed order."""
    allowed = granted(state)
    refused = set(filter(None, (state.get(PARTS_OFF) or "").split(SEPARATOR)))
    off: list[PartOff] = []
    for part, scopes in needed(config).items():
        missing = tuple(s for s in scopes if allowed is not None and s not in allowed)
        if missing or part in refused:
            off.append(PartOff(part, missing or scopes))
    return off


def turn_off(state: StateStore, part: str) -> None:
    """Google refused `part` for a missing scope: keep it off until the next `auth`."""
    refused = set(filter(None, (state.get(PARTS_OFF) or "").split(SEPARATOR))) | {part}
    state.put(PARTS_OFF, SEPARATOR.join(sorted(refused)))


def is_off(config: Config, state: StateStore, part: str) -> bool:
    return any(off.part == part for off in parts_off(config, state))
