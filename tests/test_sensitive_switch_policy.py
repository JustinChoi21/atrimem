"""No CLI command and no AI changes a connection's sensitive read switch (ADR-021 · REQ-018 · #121).

Only an admin in the console turns the switch (#124). A local AI with a shell could otherwise run
`atrium …` to let itself read, so the operations CLI holds nothing that reaches the switch: no
`atrium/cli/` or `ops/` file names the setter, the columns or the values, and no command or option
is about it. Over MCP there is no tool for the switch or for marking — the marking actions and the
console's switch action `connection.set_sensitive_read` are human and toolless.
"""

import argparse
from pathlib import Path

from service_samples import ALL_TYPES, make_service

import atrium.cli.main as cli
from atrium.core.domain.actions import NAMED_ACTIONS
from atrium.core.registry import Grade

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_DIRS = (REPO_ROOT / "atrium" / "cli", REPO_ROOT / "ops")  # the CLI and its old entry shim
# What reaching the switch takes: the setters, the columns, the values and their module.
SWITCH_TOKENS = (
    "set_sensitive_read",
    "sensitive_read =",
    "sensitive_read_until",
    "SensitiveRead",
    "atrium.core.auth.sensitive_read",
)
# Where the switch may be written: the two stores. The console's Settings > Connections (#124) turns
# it through `connection.set_sensitive_read`, which calls them (atrium/app/connections.py).
SWITCH_WRITERS = {"atrium/core/auth/personal.py", "atrium/core/auth/oauth.py"}
TOKEN_COMMANDS = {"create", "list", "revoke"}  # `atrium token` — connections, as before ADR-021


def _python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    found: dict[str, argparse.ArgumentParser] = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            found.update(action.choices)
    return found


def _every_parser(
    parser: argparse.ArgumentParser, path: str = "atrium"
) -> list[tuple[str, argparse.ArgumentParser]]:
    found = [(path, parser)]
    for name, child in _subparsers(parser).items():
        found += _every_parser(child, f"{path} {name}")
    return found


def test_no_ops_file_reaches_the_switch() -> None:
    offending = [
        f"{path.relative_to(REPO_ROOT)}: {token}"
        for folder in CLI_DIRS
        for path in _python_files(folder)
        for token in SWITCH_TOKENS
        if token in path.read_text(encoding="utf-8")
    ]
    assert offending == []


def test_no_cli_command_or_option_is_about_the_switch() -> None:
    parsers = _every_parser(cli._parser())
    names = [
        f"{path} {option}"
        for path, parser in parsers
        for action in parser._actions
        for option in action.option_strings
    ] + [path for path, _ in parsers]
    assert [n for n in names if "sensitive-read" in n or "sensitive_read" in n] == []
    token = dict(parsers)["atrium token"]
    assert set(_subparsers(token)) == TOKEN_COMMANDS


def test_only_the_two_stores_write_the_switch_columns() -> None:
    writers = {
        str(path.relative_to(REPO_ROOT))
        for folder in ("atrium", "ops")
        for path in _python_files(REPO_ROOT / folder)
        if "SET sensitive_read" in path.read_text(encoding="utf-8")
    }
    assert writers == SWITCH_WRITERS


def test_no_mcp_tool_marks_or_switches(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=(*ALL_TYPES, "page"))
    marking = [a for a in NAMED_ACTIONS if "sensitive" in a.id]
    assert {a.id for a in marking} == {
        "page.set_sensitive",
        "task.set_sensitive",
        "event.set_sensitive",
        "event.set_sensitive_calendars",
        "connection.set_sensitive_read",
    }
    assert all(a.grade is Grade.HUMAN and a.mcp_tool is None for a in marking)
    tools = {e.mcp_tool for e in service.catalog.values() if e.mcp_tool is not None}
    assert [t for t in tools if "sensitive" in t] == []
