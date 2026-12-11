"""The "큰 응답" summary for `atrium lint` (#98) — which MCP tools and objects make answers large.

Deterministic, over the rows `atrium/core/store/response_sizes.py` keeps, in the order they were
written: only rows within `WINDOW` before `now` count. Per tool: calls, median and largest size
(calls that ended without an answer count as calls but have no size); then the `TOP` largest
answers, largest first — a tie goes to the later call (later `at`, then written later). With no row
in the window there is nothing to report.
"""

import statistics
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from atrium.core.contracts.metrics import McpResponseSize

WINDOW = timedelta(days=7)
TOP = 10


@dataclass(frozen=True, slots=True)
class ToolSizes:
    tool: str
    calls: int
    median: float | None  # bytes; None when no call of this tool had an answer
    largest: int | None


@dataclass(frozen=True, slots=True)
class SizeSummary:
    total: int  # rows within the window
    tools: list[ToolSizes]  # largest answer first, then by tool name
    top: list[McpResponseSize]  # at most TOP, largest first


def stamp(moment: datetime) -> str:
    """UTC ISO-8601 with `Z`, as the rows keep it — so text order is time order."""
    return moment.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def window_start(now: datetime) -> str:
    return stamp(now - WINDOW)


def _tool_sizes(tool: str, rows: Sequence[McpResponseSize]) -> ToolSizes:
    sizes = [row.size for row in rows if row.size is not None]
    if not sizes:
        return ToolSizes(tool, len(rows), None, None)
    return ToolSizes(tool, len(rows), statistics.median(sizes), max(sizes))


def _per_tool(rows: Sequence[McpResponseSize]) -> list[ToolSizes]:
    by_tool: dict[str, list[McpResponseSize]] = defaultdict(list)
    for row in rows:
        by_tool[row.tool].append(row)
    found = [_tool_sizes(tool, held) for tool, held in by_tool.items()]
    return sorted(found, key=lambda t: (t.largest is None, -(t.largest or 0), t.tool))


def _largest(rows: Sequence[McpResponseSize]) -> list[McpResponseSize]:
    """Largest first; a tie goes to the later `at`, then to the row written later."""
    answered = [(position, row) for position, row in enumerate(rows) if row.size is not None]
    ranked = sorted(answered, key=lambda p: (p[1].size or 0, p[1].at, p[0]), reverse=True)
    return [row for _, row in ranked[:TOP]]


def summarize(rows: Sequence[McpResponseSize], now: datetime) -> SizeSummary | None:
    """The summary of the rows (in the order they were written) within `WINDOW` before `now`, or
    None when there are none."""
    since = window_start(now)
    recent = [row for row in rows if row.at >= since]
    if not recent:
        return None
    return SizeSummary(len(recent), _per_tool(recent), _largest(recent))
