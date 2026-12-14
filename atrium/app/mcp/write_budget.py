"""A per-connection write budget for MCP (2026-12-12 internal security audit C8).

Every revision keeps the page's whole body, so one AI connection writing in a loop could grow the
database by gigabytes in hours. Each write tool call costs the UTF-8 bytes of its arguments as
JSON; within a sliding hour one connection (`pat-<n>` · `oauth-<n>`) may spend at most
`MAX_WRITE_BYTES_PER_HOUR` bytes and `MAX_WRITES_PER_HOUR` calls. A call past either is refused
before it runs; reads cost nothing. The budget lives in memory: a restart starts every connection
afresh, which a loop cannot use to go faster than one restart allows.
"""

import json
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping

from atrium.core.contracts.records import JsonValue

WINDOW_SECONDS = 60 * 60
MAX_WRITE_BYTES_PER_HOUR = 32 * 1024 * 1024  # about 650 full-size page revisions an hour
MAX_WRITES_PER_HOUR = 3_000  # a busy agent session writes a few hundred an hour


def call_bytes(args: Mapping[str, JsonValue]) -> int:
    """What a write costs: its arguments as compact JSON, in UTF-8 bytes."""
    text = json.dumps(args, ensure_ascii=False, separators=(",", ":"), default=str)
    return len(text.encode("utf-8"))


class WriteBudget:
    """Sliding-hour byte and call budgets, one per connection key."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        max_bytes: int = MAX_WRITE_BYTES_PER_HOUR,
        max_writes: int = MAX_WRITES_PER_HOUR,
        window: float = WINDOW_SECONDS,
    ) -> None:
        self._clock = clock
        self._max_bytes = max_bytes
        self._max_writes = max_writes
        self._window = window
        self._spent: dict[str, deque[tuple[float, int]]] = {}
        self._lock = threading.Lock()

    def take(self, key: str, size: int) -> bool:
        """Spend `size` bytes and one call for `key`; False (nothing spent) when either is over."""
        now = self._clock()
        with self._lock:
            spent = self._spent.setdefault(key, deque())
            while spent and spent[0][0] <= now - self._window:
                spent.popleft()
            used = sum(cost for _, cost in spent)
            if len(spent) >= self._max_writes or used + size > self._max_bytes:
                return False
            spent.append((now, size))
            return True
