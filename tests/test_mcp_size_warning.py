"""MCP page writes say when a body is over its kind's size budget — `size_warning` (#185).

`create` · `update` of a page, `revise_page`, `edit_page` and `append_page` answer as before; when
the page's body after the write is longer than its kind allows, the answer also carries
`size_warning`: `length/limit (kind)`. The budgets and the length (characters, not bytes) are the
lint's own (`atrium/core/domain/lint.py` `size_over`), so a page the write warns about is the page
the weekly report lists. The write is never refused. Synthetic data only.
"""

import logging
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from test_mcp_page_tools import make_tools
from test_mcp_tools import ok

from atrium.app.mcp.tools import PAGE_KINDS, SIZE_WARNING, UNCLASSIFIED, McpTools
from atrium.core.contracts.records import Via
from atrium.core.domain.lint import DEFAULT_SIZE_LIMIT, SIZE_LIMITS, size_limit, size_over

# Every kind the page type has, and no kind at all (None) — each with the budget the lint gives it.
KINDS: tuple[str | None, ...] = (*PAGE_KINDS, None)
WRITE_TOOLS = ("create", "update", "revise_page", "edit_page", "append_page")
SEPARATOR = "\n\n"  # append_page puts one blank line before what it adds


def _label(kind: str | None) -> str:
    return kind or UNCLASSIFIED


def _warning(length: int, kind: str | None) -> str:
    return f"{length:,}/{size_limit(kind):,} ({_label(kind)})"


def _new_page(tools: McpTools, kind: str | None, body: str = "x") -> dict[str, object]:
    fields: dict[str, object] = {"title": "Sized page", "body": body}
    if kind is not None:
        fields["kind"] = kind
    return ok(tools, "create", type="page", fields=fields)


def _write(tools: McpTools, tool: str, kind: str | None, body: str) -> dict[str, object]:
    """Leave the page of `kind` with exactly `body`, through `tool`."""
    if tool == "create":
        return _new_page(tools, kind, body)
    if tool == "append_page":
        start = body[: -len(SEPARATOR) - 1]  # append adds the separator and the last character
        page = _new_page(tools, kind, start)
        return ok(tools, tool, id=page["id"], content=body[-1])
    page = _new_page(tools, kind)
    page_id, ver = page["id"], page["ver"]
    if tool == "update":
        return ok(tools, tool, type="page", id=page_id, fields={"body": body}, base_ver=ver)
    if tool == "revise_page":
        return ok(tools, tool, id=page_id, body=body, base_ver=ver)
    return ok(tools, tool, id=page_id, old="x", new=body, base_ver=ver)


def _body(length: int) -> str:
    """`length` characters that `_write` can build through every tool (the separator included)."""
    return "a" * (length - len(SEPARATOR) - 1) + SEPARATOR + "b"


@pytest.mark.parametrize("tool", WRITE_TOOLS)
@pytest.mark.parametrize("kind", KINDS)
def test_a_body_at_its_kinds_budget_gets_no_warning(
    tmp_path: Path, tool: str, kind: str | None
) -> None:
    tools = make_tools(tmp_path)
    written = _write(tools, tool, kind, _body(size_limit(kind)))
    assert SIZE_WARNING not in written


@pytest.mark.parametrize("tool", WRITE_TOOLS)
@pytest.mark.parametrize("kind", KINDS)
def test_a_body_over_its_kinds_budget_is_saved_with_a_warning(
    tmp_path: Path, tool: str, kind: str | None
) -> None:
    tools = make_tools(tmp_path)
    length = size_limit(kind) + 1
    written = _write(tools, tool, kind, _body(length))
    assert written[SIZE_WARNING] == _warning(length, kind)
    saved = ok(tools, "get", type="page", id=written["id"], tail=1)
    assert saved["ver"] == written["ver"]  # never blocked: the write is the page's latest


def test_the_warning_reads_like_the_issue_example(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    written = _new_page(tools, "status", "s" * 3485)
    assert written[SIZE_WARNING] == "3,485/3,000 (status)"


def test_the_budgets_are_the_lints_own(tmp_path: Path) -> None:
    """One table: the write warns exactly where the lint's `size` check would list the page."""
    assert dict(SIZE_LIMITS) == {"status": 3000, "policy": 5000, "guide": 5000}
    assert DEFAULT_SIZE_LIMIT == 7500
    tools = make_tools(tmp_path)
    for kind in KINDS:
        for length in (size_limit(kind), size_limit(kind) + 1):
            written = _new_page(tools, kind, "w" * length)
            over = size_over("w" * length, kind)
            expected = None if over is None else _warning(over.length, kind)
            assert written.get(SIZE_WARNING) == expected, (kind, length)


def test_length_is_counted_in_characters_like_the_lint(tmp_path: Path) -> None:
    """Hangul and an emoji are one character each, not their UTF-8 bytes."""
    tools = make_tools(tmp_path)
    within = _new_page(tools, "status", "가" * 2999 + "🙂")
    assert SIZE_WARNING not in within
    over = _new_page(tools, "status", "가" * 3000 + "🙂")
    assert over[SIZE_WARNING] == "3,001/3,000 (status)"


def test_a_kind_change_alone_can_bring_the_warning_and_take_it_away(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page = _new_page(tools, "note", "n" * 4000)
    assert SIZE_WARNING not in page
    status = ok(tools, "revise_page", id=page["id"], kind="status", base_ver=page["ver"])
    assert status[SIZE_WARNING] == "4,000/3,000 (status)"
    back = ok(tools, "revise_page", id=page["id"], kind=None, base_ver=status["ver"])
    assert SIZE_WARNING not in back  # unclassified: 7,500


def test_a_title_change_on_an_oversize_page_still_says_so(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page = _new_page(tools, "policy", "p" * 5001)
    renamed = ok(tools, "revise_page", id=page["id"], title="Renamed", base_ver=page["ver"])
    assert renamed[SIZE_WARNING] == "5,001/5,000 (policy)"


def test_writes_to_other_types_never_carry_a_warning(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    long_task = {"title": "Long task", "description": "t" * 7600}
    task = ok(tools, "create", type="task", fields=long_task)
    assert SIZE_WARNING not in task
    page = _new_page(tools, "status", "s" * 3001)
    linked = ok(tools, "link", **{"from": page["id"], "rel": "about", "to": task["id"]})
    assert SIZE_WARNING not in linked


def test_a_failing_read_back_leaves_the_saved_write_its_normal_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The write is saved before the size is read; an unexpected error there (a locked database,
    say) drops the warning only — no error answer that would invite a duplicate retry."""
    tools = make_tools(tmp_path)
    page = _new_page(tools, "status", "s" * 3001)
    service = tools.service
    real_read = service.read

    def failing_read(actor: str, via: Via, action: str, *args: Any, **kwargs: Any) -> Any:
        if action == "page.get":
            raise sqlite3.OperationalError("database is locked")
        return real_read(actor, via, action, *args, **kwargs)

    monkeypatch.setattr(service, "read", failing_read)
    secret = "Unrepeatable body text " * 200
    with caplog.at_level(logging.WARNING, logger="atrium.app.mcp.tools"):
        written = ok(tools, "revise_page", id=page["id"], body=secret, base_ver=page["ver"])
    assert set(written) == {"id", "commit", "ver", "url", "replayed", "undo"}
    assert written["ver"] == int(str(page["ver"])) + 1
    assert "OperationalError" in caplog.text and str(page["id"]) in caplog.text
    assert "Unrepeatable" not in caplog.text  # never the body
    monkeypatch.undo()
    saved = ok(tools, "get", type="page", id=page["id"], tail=30)
    assert saved["ver"] == written["ver"]
