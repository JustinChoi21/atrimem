"""The sensitive read switch of one connection (ADR-021 · REQ-018 · #121).

A connection is one personal access token (`pat-<n>`) or one OAuth grant (`oauth-<n>`). Its switch
has three values, kept in two columns (migration 0014):

- off — `sensitive_read = 0`, `sensitive_read_until` NULL (the default, for new and old rows)
- on for one hour — `1`, the moment it ends
- on — `1`, NULL

The end is checked against the clock every time a request's token is verified, so an hour that has
passed reads as off from the next request on — nothing has to clear it. Only an admin in the console
changes the switch (#124): no CLI command and no MCP tool does
(tests/test_sensitive_switch_policy.py).
"""

from datetime import datetime, timedelta
from enum import StrEnum

from atrium.core.auth.store import stamp

ONE_HOUR = timedelta(hours=1)
PAT_KEY = "pat-{id}"
OAUTH_KEY = "oauth-{id}"


class SensitiveRead(StrEnum):
    OFF = "off"
    HOUR = "hour"  # on until `sensitive_read_until`
    ON = "on"


def stored_value(flag: object, until: object, now: datetime) -> SensitiveRead:
    """The switch as it stands at `now`, from the two stored columns."""
    if not flag:
        return SensitiveRead.OFF
    if until is None:
        return SensitiveRead.ON
    return SensitiveRead.HOUR if str(until) > stamp(now) else SensitiveRead.OFF


def hour_end(flag: object, until: object, now: datetime) -> str | None:
    """When an hour that is on at `now` ends; None for off and on."""
    on_for_hour = stored_value(flag, until, now) is SensitiveRead.HOUR
    return str(until) if on_for_hour else None


def columns_for(value: SensitiveRead, now: datetime) -> tuple[int, str | None]:
    """The two columns that hold `value` set at `now`."""
    if value is SensitiveRead.OFF:
        return 0, None
    return 1, (stamp(now + ONE_HOUR) if value is SensitiveRead.HOUR else None)
