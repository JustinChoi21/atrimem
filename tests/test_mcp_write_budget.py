"""A per-connection write budget for MCP (2026-12-12 internal security audit C8) — synthetic.

Each write tool call costs its argument bytes; past the hourly byte or call budget a connection's
writes are refused (`too_many_writes`) without running, while reads and other connections go on.
"""

from pathlib import Path
from typing import Any

from service_samples import MEMBER, counts
from test_mcp_tools import make_tools, ok, refused

from atrium.app.mcp.tools import Caller
from atrium.app.mcp.write_budget import WINDOW_SECONDS, WriteBudget, call_bytes
from atrium.core.contracts.records import AiConnection, TokenScope

OTHER = Caller(MEMBER, "Other connection", TokenScope.WRITE, AiConnection("oauth-7", False))


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def _org(name: str) -> dict[str, Any]:
    return {"type": "organization", "fields": {"name": name}}


def test_past_the_call_budget_a_write_is_refused_unrun_and_reads_go_on(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    tools.budget = WriteBudget(Clock(), max_writes=2)
    ok(tools, "create", **_org("First Co"))
    ok(tools, "create", **_org("Second Co"))
    before = counts(tools.service)
    assert refused(tools, "create", **_org("Third Co")) == "too_many_writes"
    assert counts(tools.service) == before
    assert ok(tools, "search", query="Co")["items"]
    assert ok(tools, "create", OTHER, **_org("Other Co"))["id"]


def test_past_the_byte_budget_a_write_is_refused(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    small = _org("Small Co")
    tools.budget = WriteBudget(Clock(), max_bytes=call_bytes(small) + 10)
    ok(tools, "create", **small)
    assert refused(tools, "create", **_org("Next Co")) == "too_many_writes"


def test_the_window_slides(tmp_path: Path) -> None:
    clock = Clock()
    tools = make_tools(tmp_path)
    tools.budget = WriteBudget(clock, max_writes=1)
    ok(tools, "create", **_org("First Co"))
    clock.now += WINDOW_SECONDS - 1
    assert refused(tools, "create", **_org("Second Co")) == "too_many_writes"
    clock.now += 1
    ok(tools, "create", **_org("Second Co"))


def test_a_refused_write_spends_nothing() -> None:
    budget = WriteBudget(Clock(), max_bytes=100)
    assert not budget.take("pat-1", 101)
    assert budget.take("pat-1", 100)
