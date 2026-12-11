"""Sign-in attempt limit (ADR-006 ①): 5 failed attempts per email and per IP in 10 minutes, and
10 per account in an hour.

Kept in memory — the console is one process with one worker (ADR-007 ①), so every attempt passes
through here; a restart clears the counts. Only failures count, so signing in and out does not
lock anyone out.

An IP over the limit is refused for every email, even with the right password, until the window
moves on. An email over the limit is refused only from IPs that have failed in the window (on any
email) or when the IP is unknown: guesses spread over many addresses must not lock the member out
(issue #32). An address with no failures still gets one check — a wrong guess from it is a failure,
so it is refused next time.

An account with 10 failures in the last hour, from any mix of addresses, is refused everywhere — a
fresh address no longer buys another guess (issue #199). The one exception is a browser that has
signed in to that account before (`known_device` — the console's signed device cookie): the owner
keeps a way in while someone else guesses, so the lock never shuts them out for as long as the
guessing goes on. Refused attempts are not failures, so the lock lifts within an hour of the last
counted failure; a steady guesser gets at most 10 tries an hour at one account.

`SlidingWindow` is the counter underneath; dynamic client registration (`atrium/app/mcp/server.py`)
uses it too. Keys untouched for a whole window are swept, so the table stays as small as the last
window's traffic.
"""

from collections import deque
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta

ATTEMPT_LIMIT = 5
ATTEMPT_WINDOW = timedelta(minutes=10)
ACCOUNT_LIMIT = 10  # failures per account, from any addresses (issue #199)
ACCOUNT_WINDOW = timedelta(hours=1)
EMAIL_KEY = "email:"
IP_KEY = "ip:"


class SlidingWindow:
    """Events per key in the last `window`, swept of stale keys at most once per window."""

    def __init__(self, clock: Callable[[], datetime], window: timedelta) -> None:
        self._clock = clock
        self._window = window
        self._events: dict[str, deque[datetime]] = {}
        self._swept_at = clock()

    def _recent(self, key: str, now: datetime) -> int:
        times = self._events.get(key)
        if times is None:
            return 0
        while times and now - times[0] >= self._window:
            times.popleft()
        if not times:
            del self._events[key]
        return len(times)

    def _sweep(self, now: datetime) -> None:
        if now - self._swept_at < self._window:
            return
        self._swept_at = now
        for key in list(self._events):
            self._recent(key, now)

    def count(self, key: str) -> int:
        now = self._clock()
        self._sweep(now)
        return self._recent(key, now)

    def add(self, key: str) -> None:
        now = self._clock()
        self._sweep(now)
        self._recent(key, now)
        self._events.setdefault(key, deque()).append(now)

    def tracked(self) -> int:
        """How many keys are held."""
        return len(self._events)


class AttemptLimiter:
    def __init__(
        self,
        clock: Callable[[], datetime],
        limit: int = ATTEMPT_LIMIT,
        window: timedelta = ATTEMPT_WINDOW,
        account_limit: int = ACCOUNT_LIMIT,
        account_window: timedelta = ACCOUNT_WINDOW,
    ) -> None:
        self._limit = limit
        self._failures = SlidingWindow(clock, window)
        self._account_limit = account_limit
        self._account = SlidingWindow(clock, account_window)

    @staticmethod
    def keys(email: str, ip: str | None) -> list[str]:
        keys = [EMAIL_KEY + email]
        if ip:
            keys.append(IP_KEY + ip)
        return keys

    def blocked(self, keys: Iterable[str], known_device: bool = False) -> bool:
        """Whether to refuse without checking the password. `known_device`: the request comes from
        a browser that has signed in to this account before — it is not held by the account lock."""
        keys = list(keys)
        if not known_device and self._account_locked(keys):
            return True
        counts = {key: self._failures.count(key) for key in keys}
        ip_failures = next((n for key, n in counts.items() if key.startswith(IP_KEY)), None)
        if ip_failures is not None and ip_failures >= self._limit:
            return True
        email_locked = any(
            n >= self._limit for key, n in counts.items() if key.startswith(EMAIL_KEY)
        )
        # a locked email still lets an address with a clean record try (issue #32)
        return email_locked and (ip_failures is None or ip_failures > 0)

    def _account_locked(self, keys: list[str]) -> bool:
        emails = (key for key in keys if key.startswith(EMAIL_KEY))
        return any(self._account.count(key) >= self._account_limit for key in emails)

    def fail(self, keys: Iterable[str]) -> None:
        for key in keys:
            self._failures.add(key)
            if key.startswith(EMAIL_KEY):
                self._account.add(key)

    def tracked(self) -> int:
        return self._failures.tracked() + self._account.tracked()
