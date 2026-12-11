"""Measurement records — what Atrium notes about its own use, never workspace data (#98)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class McpResponseSize:
    """One MCP tool call's answer size. No answer content is ever kept, and of the arguments only
    their names and short values (`args` — #183): free text is kept as its length only."""

    at: str  # UTC ISO-8601 with `Z`
    tool: str
    target: str | None  # the object id the call named with `id`, when it named one
    client: str  # the token or OAuth client name — the `client` commits record
    size: int | None  # the answer's text, UTF-8 bytes; None when the call ended without one
    truncated: bool  # the answer was cut (`truncated` fields or `links_truncated`)
    ok: bool  # False when the tool answered with a refusal or ended without an answer
    # The call's arguments in short (`atrium/app/mcp/call_args.py` — #183); None for rows written
    # before 0017 or by a caller that does not summarize them.
    args: str | None = None
