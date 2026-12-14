"""MCP tools — the projection of the action catalog (ADR-010 ③ · ADR-013 ⑤ · SCREENS §11).

A tool exists only for a catalog action that names it, so a human-grade action never has one. The
common tools (`search` · `get` · `list` · `create` · `update`) take a `type` argument and run
`<type>.<verb>`; their input schemas come from the registry (`atrium/core/registry/mcp.py`). The
named tools (`describe_schema` · `list_activity` · `link` · `unlink` · `add_external_ref` ·
`remove_external_ref` · `list_external_refs` · the task tools · `revise_page`) map one to one onto
their catalog actions. Every call goes through `atrium/core/service` as the token's member with
`via=mcp`, the token name as `client`, the token's scope and its connection (`pat-<n>` ·
`oauth-<n>` with the sensitive read switch — ADR-021), so the write function checks grade, role and
scope again on every call (REQ-007).

With a `sizes` recorder (`[metrics] mcp_response_sizes` — #98) every answer of a known tool is
measured after it is made: its text as `response_text` gives it to the client, in UTF-8 bytes,
with the tool, the `id` argument when it is an object id, the caller's `client` name, whether the
answer was cut and whether it was a refusal. A call that ends in an unexpected error (not a
refusal) is recorded too, as an error without a size, and the error goes on up as before. The
arguments are kept in short only — names and short values, free text as its length
(`atrium/app/mcp/call_args.py` — #183); nothing of the answer is kept.

`get` leaves `links` out unless `include_links=true` and keeps their count, `links_total`; `tail`
reads the end of long text (`atrium/app/mcp/longtext.py` — #184).

A page write (`create` · `update` of a page, `revise_page` · `edit_page` · `append_page`) whose
resulting body is over its kind's size budget carries `size_warning` — `length/limit (kind)`, the
lint's own rule (`atrium/core/domain/lint.py` `size_over` — #185). The page is read back as the
caller, so a target the connection may not read gets no warning; the write is never refused.

`list_activity` answers with commits in summary (#183): `SUMMARY_COMMIT_FIELDS` and each event's
`type` · `target` · `ver`, without `before` / `after`. `detail=true` gives the commits exactly as
the core's `activity.list` does (the console's shape), at most `DETAIL_PAGE` at a time.

Write tools spend the calling connection's hourly write budget (`atrium/app/mcp/write_budget.py` —
2026-12-12 internal security audit C8); past it the call is refused (`too_many_writes`) unrun.

No MCP SDK import here — `atrium/app/mcp/server.py` is the only adapter file (ADR-010 ①).
"""

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import uuid4

from atrium.app.mcp.call_args import CallShape, call_args, call_shapes
from atrium.app.mcp.longtext import (
    cap_links,
    cut_long_text,
    links_count_only,
    markdown_fields,
    window_of,
    without_bodies,
)
from atrium.app.mcp.write_budget import WriteBudget, call_bytes
from atrium.core.contracts.ids import InvalidIdError, parse_entity_id
from atrium.core.contracts.metrics import McpResponseSize
from atrium.core.contracts.records import AiConnection, Command, JsonValue, TokenScope, Via
from atrium.core.domain.lint import size_over
from atrium.core.registry.mcp import TYPED_TOOLS, JsonSchema, typed_tool_schemas
from atrium.core.registry.model import TypeDef
from atrium.core.registry.registry import UnknownTypeError
from atrium.core.registry.validate import FieldError
from atrium.core.service import Applied, RejectCode, Rejected, Service

DEFAULT_PAGE = 20  # list tools: 20 by default, at most 100, then the cursor (ADR-010 ⑥)
MAX_PAGE = 100
DETAIL_PAGE = 20  # `list_activity` with `detail=true`: whole entity JSON per event (#183)
# Page writes whose answer says when the body is over its kind's size budget (#185).
SIZED_PAGE_ACTIONS = frozenset(
    {"page.create", "page.update", "page.revise", "page.edit", "page.append"}
)
SIZE_WARNING = "size_warning"
_log = logging.getLogger(__name__)
UNCLASSIFIED = "unclassified"  # a page without a kind (the lint report's "미분류")
# `list_activity`'s summary commit and event (#183) — the names the full commit uses.
SUMMARY_COMMIT_FIELDS = (
    "seq",
    "ts",
    "action",
    "actor",
    "via",
    "client",
    "undo_of",
    "undone_by",
    "summary",
)
SUMMARY_EVENT_FIELDS = ("type", "target", "ver")
REF_FILTERS = ("host", "ext_id_prefix", "ext_id", "url", "label", "object")  # list_external_refs
REF_EXACT = ("ext_id", "url")  # filters that name one reference: its objects up to the core's cap
REF_OBJECTS = 5  # objects per reference in a list_external_refs answer otherwise (#222)
MESSAGE_LOCALE = "en"  # tool descriptions and refusal sentences the AI reads

Text = Callable[[str, Mapping[str, object] | None], str]
SizeRecorder = Callable[[McpResponseSize], None]
CUT_MARKERS = ("truncated", "links_truncated")  # `get`'s cut text fields · cut links (longtext)
SENSITIVE_NOTE = "mcp.sensitive_note"  # the instructions' line on items a connection may not see

_KEY = {"idempotency_key": {"type": "string", "maxLength": 200}}
_ID = {"type": "string", "description": "an object id such as P-3"}
NAMED_TOOL_INPUTS: dict[str, JsonSchema] = {
    "describe_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    "list_activity": {
        "type": "object",
        "properties": {
            "actor": {"type": "string", "description": "P-n or S-n"},
            "via": {"type": "string", "enum": [v.value for v in Via]},
            "target": _ID,
            "since": {
                "type": "string",
                "description": "UTC ISO-8601 such as 2026-11-24T00:00:00Z — commits at or after it",
            },
            "until": {
                "type": "string",
                "description": "UTC ISO-8601 time — commits before it (exclusive)",
            },
            "detail": {
                "type": "boolean",
                "description": f"true: events with before/after in full (limit <= {DETAIL_PAGE})",
            },
            "exclude_client": {
                "type": "string",
                "maxLength": 200,
                "description": "leave out this connection's commits, e.g. a calendar sync bridge",
            },
            "cursor": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE},
        },
        "additionalProperties": False,
    },
    "link": {
        "type": "object",
        "properties": {"from": _ID, "rel": {"type": "string"}, "to": _ID} | _KEY,
        "required": ["from", "rel", "to"],
        "additionalProperties": False,
    },
    "add_external_ref": {
        "type": "object",
        "properties": {
            "object": _ID,
            "system": {"type": "string", "description": "S-n when the place is a known System"},
            "ext_id": {"type": "string", "maxLength": 200},
            "url": {"type": "string", "maxLength": 2000},
            "label": {"type": "string", "maxLength": 200},
        }
        | _KEY,
        "required": ["object"],
        "additionalProperties": False,
    },
    "remove_external_ref": {
        "type": "object",
        "properties": {"object": _ID, "ref": {"type": "integer", "minimum": 1}} | _KEY,
        "required": ["object", "ref"],
        "additionalProperties": False,
    },
    # #222 — the same filters as the console's `/links` (`external_ref.list`).
    "list_external_refs": {
        "type": "object",
        "properties": {
            "host": {"type": "string", "description": "a link's host such as drive.google.com"},
            "ext_id_prefix": {"type": "string", "description": "how ext_id starts: gdrive:"},
            "ext_id": {"type": "string", "description": "one ext_id, exactly"},
            "url": {"type": "string", "description": "one link, exactly"},
            "label": {"type": "string", "description": "a part of the label (case ignored)"},
            "object": _ID | {"description": "only references this object carries"},
            "cursor": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE},
        },
        "additionalProperties": False,
    },
}
NAMED_TOOL_INPUTS["unlink"] = NAMED_TOOL_INPUTS["link"]
_DAY = {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}
# A few days of events and open tasks (issue 244) — the core's `agenda.list` checks the window.
NAMED_TOOL_INPUTS["agenda"] = {
    "type": "object",
    "properties": {
        "from": _DAY | {"description": "first local day, YYYY-MM-DD (default today)"},
        "to": _DAY
        | {"description": "last local day, included (default from + 6; 31 days at most)"},
        "calendars": {"type": "array", "items": {"type": "string"}, "maxItems": 50},
        "include_tasks": {"type": "boolean", "description": "open tasks due then (default true)"},
    },
    "additionalProperties": False,
}
_TASK_ID = {"type": "string", "pattern": "^T-[1-9][0-9]*$", "description": "a task id such as T-42"}
_BASE_VER = {"base_ver": {"type": "integer", "minimum": 1}}
NAMED_TOOL_INPUTS |= {
    "set_task_status": {
        "type": "object",
        "properties": {
            "id": _TASK_ID,
            "status": {"type": "string", "enum": ["backlog", "ready", "in_progress", "done"]},
        }
        | _BASE_VER
        | _KEY,
        "required": ["id", "status"],
        "additionalProperties": False,
    },
    "assign_task": {
        "type": "object",
        "properties": {
            "id": _TASK_ID,
            "assignee": {
                "anyOf": [{"type": "string", "pattern": "^P-[1-9][0-9]*$"}, {"type": "null"}],
                "description": "a team member's id, or null to unassign",
            },
        }
        | _BASE_VER
        | _KEY,
        "required": ["id", "assignee"],
        "additionalProperties": False,
    },
    "add_task_note": {
        "type": "object",
        "properties": {
            "id": _TASK_ID,
            "body": {"type": "string", "minLength": 1, "maxLength": 5000},
        }
        | _KEY,
        "required": ["id", "body"],
        "additionalProperties": False,
    },
}
_PAGE_ID = {"type": "string", "pattern": "^W-[1-9][0-9]*$", "description": "a page id such as W-5"}
# A page's kind (atrium/core/registry/types/page.toml — #43); null clears it.
PAGE_KINDS = ("note", "guide", "policy", "reference", "goal", "log", "status")
REVISE_PAGE_FIELDS = ("title", "body", "kind", "summary", "parent")
CLEARABLE_PAGE_FIELDS = frozenset({"kind", "summary", "parent"})
NAMED_TOOL_INPUTS["revise_page"] = {
    "type": "object",
    "properties": {
        "id": _PAGE_ID,
        "title": {"type": "string", "minLength": 1, "maxLength": 200},
        "body": {
            "type": "string",
            "maxLength": 50000,
            "contentMediaType": "text/markdown",
            "description": "the whole new body (markdown) — it becomes the page's next revision",
        },
        "kind": {
            "anyOf": [{"type": "string", "enum": list(PAGE_KINDS)}, {"type": "null"}],
            "description": "what the page is for; null leaves it unclassified",
        },
        "summary": {
            "anyOf": [{"type": "string", "maxLength": 200}, {"type": "null"}],
            "description": 'one line on what the page holds; null or "" removes it',
        },
        "parent": {
            "anyOf": [_PAGE_ID, {"type": "null"}],
            "description": "the page this one sits under (W-n); null makes it a top-level page",
        },
    }
    | _BASE_VER
    | _KEY,
    "required": ["id"],
    "additionalProperties": False,
}
_CONTENT = {"type": "string", "maxLength": 50000, "contentMediaType": "text/markdown"}
NAMED_TOOL_INPUTS["edit_page"] = {
    "type": "object",
    "properties": {
        "id": _PAGE_ID,
        "section": {"type": "string", "minLength": 1, "description": "a heading's text (outline)"},
        "content": _CONTENT
        | {"description": "the whole new section, heading line included ('' removes it)"},
        "old": {"type": "string", "minLength": 1, "description": "text that appears exactly once"},
        "new": {"type": "string", "maxLength": 50000, "description": "what replaces `old`"},
    }
    | {"base_ver": {"type": "integer", "minimum": 1, "description": "the ver you read"}}
    | _KEY,
    "required": ["id", "base_ver"],
    "additionalProperties": False,
}
NAMED_TOOL_INPUTS["append_page"] = {
    "type": "object",
    "properties": {
        "id": _PAGE_ID,
        "content": _CONTENT | {"minLength": 1, "description": "added after a blank line"},
    }
    | _BASE_VER
    | _KEY,
    "required": ["id", "content"],
    "additionalProperties": False,
}
# The page tools that change part of a body pass on only these arguments, as sent (#54).
PART_PAGE_ARGS: dict[str, tuple[str, ...]] = {
    "edit_page": ("section", "content", "old", "new"),
    "append_page": ("content",),
}
# Named task tools: the argument that names the task, and the arguments passed on as `args`.
TASK_TOOL_ARGS: dict[str, tuple[str, ...]] = {
    "set_task_status": ("status",),
    "assign_task": ("assignee",),
    "add_task_note": ("body",),
}


@dataclass(frozen=True, slots=True)
class Caller:
    """Who is calling: the token's member, the token name (recorded as `client`), its scope and the
    connection it is (`pat-<n>` · `oauth-<n>`) with its sensitive read switch for this request
    (ADR-021) — every read, search and write passes the connection on to the service."""

    person_id: str
    client: str
    scope: TokenScope
    connection: AiConnection


@dataclass(frozen=True, slots=True)
class ToolDef:
    name: str
    description: str
    input_schema: JsonSchema
    read_only: bool
    actions: tuple[str, ...]  # the catalog actions this tool may run


@dataclass(frozen=True, slots=True)
class ToolResult:
    data: dict[str, JsonValue]
    error: bool = False


def server_instructions(configured: str, text: Text) -> str:
    """What the server tells an AI on connect: the workspace's `[mcp] instructions`, then one
    generic sentence that some items may not be visible on a connection (ADR-021 ⑧ · #122). It is
    the same for every connection, switch on or off, and names no item, so it reveals nothing."""
    return "\n\n".join(part for part in (configured, text(SENSITIVE_NOTE, None)) if part)


def response_text(data: Mapping[str, JsonValue]) -> str:
    """The answer's text as the client gets it (`atrium/app/mcp/server.py` sends this)."""
    return json.dumps(data, ensure_ascii=False)


def object_id_of(value: JsonValue) -> str | None:
    """`value` when it is an object id (`W-5`) — any other text is an argument value, never kept."""
    if not isinstance(value, str):
        return None
    try:
        parse_entity_id(value)
    except InvalidIdError:
        return None
    return value


def measured(
    tool: str,
    args: Mapping[str, JsonValue],
    caller: Caller,
    result: ToolResult | None,
    at: str,
    shape: CallShape | None = None,
) -> McpResponseSize:
    """One call's size row (#98) — the tool, an object id, the caller, numbers and, with the
    tool's `shape`, the arguments in short (`call_args` — #183). `result` None: the call ended in
    an unexpected error — an error row without a size."""
    target = object_id_of(args.get("id"))
    summary = None if shape is None else call_args(args, shape)
    if result is None:
        return McpResponseSize(at, tool, target, caller.client, None, False, False, summary)
    return McpResponseSize(
        at=at,
        tool=tool,
        target=target,
        client=caller.client,
        size=len(response_text(result.data).encode("utf-8")),
        truncated=any(bool(result.data.get(marker)) for marker in CUT_MARKERS),
        ok=not result.error,
        args=summary,
    )


def build_tools(service: Service, text: Text) -> dict[str, ToolDef]:
    """One tool per MCP tool name in the catalog — nothing else (REQ-007)."""
    typed = typed_tool_schemas(service.active)
    grouped: dict[str, list[str]] = {}
    for entry in service.catalog.values():
        if entry.mcp_tool is not None:
            grouped.setdefault(entry.mcp_tool, []).append(entry.id)
    tools: dict[str, ToolDef] = {}
    for name, actions in grouped.items():
        schema = typed.get(name) if name in TYPED_TOOLS else NAMED_TOOL_INPUTS.get(name)
        if schema is None:
            raise ValueError(f"MCP tool {name} has no input schema")
        writes = any(service.catalog[a].writes for a in actions)
        description = text(f"mcp.tools.{name}", None)
        tools[name] = ToolDef(name, description, schema, not writes, tuple(sorted(actions)))
    return tools


def _text_arg(args: Mapping[str, JsonValue], name: str, required: bool = True) -> str | None:
    value = args.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value:
        code = "required" if value is None else "not_text"
        raise Rejected(RejectCode.INVALID, (FieldError(name, code),))
    return value


def _int_arg(args: Mapping[str, JsonValue], name: str) -> int | None:
    value = args.get(name)
    if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
        raise Rejected(RejectCode.INVALID, (FieldError(name, "not_int"),))
    return value


def _bool_arg(args: Mapping[str, JsonValue], name: str) -> bool:
    value = args.get(name)
    if value is not None and not isinstance(value, bool):
        raise Rejected(RejectCode.INVALID, (FieldError(name, "not_bool"),))
    return value is True


def _commit_summary(commit: JsonValue) -> JsonValue:
    """One commit as `list_activity` gives it by default (#183): the full commit's own names,
    without `cmd` · `undo_of` · `undone_by` and without each event's `n` · `before` · `after`."""
    assert isinstance(commit, dict) and isinstance(commit["events"], list)
    events: list[JsonValue] = [
        {name: event[name] for name in SUMMARY_EVENT_FIELDS}
        for event in commit["events"]
        if isinstance(event, dict)
    ]
    return {name: commit[name] for name in SUMMARY_COMMIT_FIELDS} | {"events": events}


def _object_arg(args: Mapping[str, JsonValue], name: str) -> dict[str, JsonValue]:
    value = args.get(name)
    if not isinstance(value, dict):
        raise Rejected(RejectCode.INVALID, (FieldError(name, "required"),))
    return value


def _sort_args(args: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    """`list`'s `sort` and `descending` as the service takes them (#133) — `descending` only
    means something with a `sort`, so alone it is refused rather than quietly ignored."""
    sort = _text_arg(args, "sort", required=False)
    descending = args.get("descending")
    if descending is not None and not isinstance(descending, bool):
        raise Rejected(RejectCode.INVALID, (FieldError("descending", "not_bool"),))
    if sort is None:
        if descending:
            raise Rejected(RejectCode.INVALID, (FieldError("sort", "required"),))
        return {}
    return {"sort": sort, "descending": descending is True}


class McpTools:
    """The tool table and the calls behind it, bound to one workspace's service."""

    def __init__(
        self,
        service: Service,
        base_url: str,
        text: Text,
        sizes: SizeRecorder | None = None,
        budget: WriteBudget | None = None,
    ) -> None:
        self.service = service
        self.budget = WriteBudget() if budget is None else budget
        self.base_url = base_url.rstrip("/")
        self.text = text
        self.sizes = sizes  # `[metrics] mcp_response_sizes` (#98); None records nothing
        self.tools = build_tools(service, text)
        schemas = {name: tool.input_schema for name, tool in self.tools.items()}
        self.shapes = call_shapes(schemas, service.active)  # the size row's `args` (#183)
        self._runners: dict[str, Callable[[str, Mapping[str, JsonValue], Caller], JsonValue]] = {
            "search": self._search,
            "get": self._get,
            "list": self._list,
            "create": self._create,
            "update": self._update,
            "describe_schema": self._describe,
            "list_activity": self._activity,
            "agenda": self._agenda,
            "link": self._relation,
            "unlink": self._relation,
            "add_external_ref": self._relation,
            "remove_external_ref": self._relation,
            "list_external_refs": self._refs,
            "set_task_status": self._task,
            "assign_task": self._task,
            "add_task_note": self._task,
            "revise_page": self._revise_page,
            "edit_page": self._page_part,
            "append_page": self._page_part,
        }

    # -- calling ----------------------------------------------------------------------------------

    def call(self, name: str, args: Mapping[str, JsonValue], caller: Caller) -> ToolResult:
        """Run the tool; with a recorder, note the answer's size (a tool name only when known) —
        also when the call raises, which then goes on up unchanged."""
        result: ToolResult | None = None
        try:
            result = self._run(name, args, caller)
        finally:
            if self.sizes is not None and name in self.tools:
                shape = self.shapes[name]
                self.sizes(measured(name, args, caller, result, self.service.now(), shape))
        return result

    def _run(self, name: str, args: Mapping[str, JsonValue], caller: Caller) -> ToolResult:
        tool = self.tools.get(name)
        runner = self._runners.get(name)
        try:
            if tool is None or runner is None:
                raise Rejected(RejectCode.UNKNOWN_ACTION, params={"action": name})
            if not tool.read_only and not self.budget.take(caller.connection.key, call_bytes(args)):
                raise Rejected(RejectCode.TOO_MANY_WRITES)
            result = runner(name, args, caller)
        except Rejected as refused:
            return ToolResult(self._refusal(refused), error=True)
        return ToolResult(result if isinstance(result, dict) else {"result": result})

    def _refusal(self, refused: Rejected) -> dict[str, JsonValue]:
        fields: list[JsonValue] = [
            {
                "field": e.field,
                "code": e.code,
                "message": self.text(e.message_key, dict(e.params)),
            }
            for e in refused.errors
        ]
        found: dict[str, JsonValue] = {
            "error": refused.code.value,
            "message": self.text(refused.message_key, dict(refused.params)),
        }
        return found | ({"fields": fields} if fields else {})

    def action_for(self, tool: str, args: Mapping[str, JsonValue]) -> str:
        """The catalog action a call runs — refused unless this tool may run it (REQ-007)."""
        allowed = self.tools[tool].actions
        if tool not in TYPED_TOOLS:
            return allowed[0]
        type_name = _text_arg(args, "type")
        action = f"{type_name}.{TYPED_TOOLS[tool]}"
        if action in allowed:
            return action
        if action in self.service.catalog:
            raise Rejected(RejectCode.HUMAN_ONLY, params={"action": action})
        raise Rejected(RejectCode.INVALID, (FieldError("type", "not_in_values"),))

    # -- links back to the console ----------------------------------------------------------------

    def url(self, object_id: str) -> str | None:
        try:
            typedef = self.service.active.type_of(parse_entity_id(object_id))
        except (InvalidIdError, UnknownTypeError):
            return None
        return f"{self.base_url}/{typedef.route}/{object_id}"

    def _with_urls(self, page: JsonValue) -> JsonValue:
        if not isinstance(page, dict) or not isinstance(page.get("items"), list):
            return page
        items = page["items"]
        assert isinstance(items, list)
        linked: list[JsonValue] = [
            {**item, "url": self.url(str(item["id"]))} if isinstance(item, dict) else item
            for item in items
        ]
        return {**page, "items": linked}

    # -- reads ------------------------------------------------------------------------------------

    def _typedef(self, action: str) -> TypeDef:
        return self.service.active.get(action.partition(".")[0])

    def _read(self, caller: Caller, action: str, args: Mapping[str, JsonValue]) -> JsonValue:
        return self.service.read(caller.person_id, Via.MCP, action, args, caller.connection)

    def _page_args(self, args: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
        limit = _int_arg(args, "limit")
        page: dict[str, JsonValue] = {"limit": DEFAULT_PAGE if limit is None else limit}
        if args.get("cursor") is not None:
            page["cursor"] = args["cursor"]
        return page

    def _get(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        """One object; long text within TEXT_LIMIT, read on with `offset` · `section` or its end
        with `tail` (#53 · #184); links only with `include_links`, within LINK_LIMIT (#67 · #184)
        — otherwise just `links_total`."""
        object_id = _text_arg(args, "id")
        action = self.action_for(tool, args)
        typedef = self._typedef(action)
        window = window_of(args, typedef)
        include_links = _bool_arg(args, "include_links")
        found = self._read(caller, action, {"id": object_id})
        assert isinstance(found, dict) and object_id is not None
        answer = cap_links({**found, "url": self.url(object_id)}, str(found["id"]))
        if not include_links:
            answer = links_count_only(answer)
        return cut_long_text(answer, typedef, window)

    def _list(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        query: dict[str, JsonValue] = self._page_args(args)
        if args.get("filters") is not None:
            query["filters"] = args["filters"]
        if args.get("include_retracted") is True:
            query["include_retracted"] = True
        text = _text_arg(args, "query", required=False)
        if text is not None:
            query["query"] = text  # search matches only; an id lists that object first (#115)
        query |= _sort_args(args)
        action = self.action_for(tool, args)
        found = self._read(caller, action, query)
        return self._with_urls(without_bodies(found, markdown_fields(self._typedef(action))))

    def _search(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        query = _text_arg(args, "query")
        if args.get("type") is None:
            types = [a.partition(".")[0] for a in self.tools[tool].actions]
        else:
            types = [self.action_for(tool, args).partition(".")[0]]
        assert query is not None
        page = self._page_args(args)
        found = self.service.search(
            caller.person_id,
            Via.MCP,
            query,
            types,
            caller.connection,
            limit=page["limit"],
            cursor=page.get("cursor"),
        )
        return self._with_urls(found)

    def _describe(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        return self._read(caller, self.action_for(tool, args), {})

    def _refs(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        """External references with the objects that carry them (#222) — the filters as sent,
        paged like `list`. Objects carry no body; past `REF_OBJECTS` per reference they are cut
        (`object_count` keeps the number) unless `ext_id` or `url` names the one reference."""
        query: dict[str, JsonValue] = self._page_args(args)
        for name in REF_FILTERS:
            value = _text_arg(args, name, required=False)
            if value is not None:
                query[name] = value
        found = self._read(caller, self.action_for(tool, args), query)
        if any(name in query for name in REF_EXACT):
            return found
        assert isinstance(found, dict) and isinstance(found["items"], list)
        items: list[JsonValue] = [
            {**item, "objects": item["objects"][:REF_OBJECTS]}
            if isinstance(item, dict) and isinstance(item["objects"], list)
            else item
            for item in found["items"]
        ]
        return {**found, "items": items}

    def _agenda(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        """Events and open tasks of a few days, one line each (issue 244) — the core's answer."""
        return self._read(caller, self.action_for(tool, args), dict(args))

    def _activity(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        """Recent commits in summary, or with `detail=true` in full (#183); `since` · `until`
        bound the time as the core takes them."""
        detail = _bool_arg(args, "detail")
        query: dict[str, JsonValue] = {
            k: args[k]
            for k in ("actor", "via", "target", "since", "until", "exclude_client")
            if args.get(k) is not None
        }
        limit = _int_arg(args, "limit")
        query["limit"] = (DETAIL_PAGE if detail else DEFAULT_PAGE) if limit is None else limit
        if detail and limit is not None and limit > DETAIL_PAGE:
            raise Rejected(
                RejectCode.INVALID, (FieldError("limit", "too_many", {"max": DETAIL_PAGE}),)
            )
        cursor = args.get("cursor")
        if cursor is not None:
            if not isinstance(cursor, str) or not cursor.isdigit():
                raise Rejected(RejectCode.INVALID, (FieldError("cursor", "not_cursor"),))
            query["before"] = int(cursor)
        found = self._read(caller, self.action_for(tool, args), query)
        assert isinstance(found, dict) and isinstance(found["items"], list)
        before = found.get("next_before")
        items = found["items"] if detail else [_commit_summary(c) for c in found["items"]]
        return {"items": items, "next_cursor": None if before is None else str(before)}

    # -- writes -----------------------------------------------------------------------------------

    def _apply(
        self,
        caller: Caller,
        action: str,
        args: Mapping[str, JsonValue],
        payload: Mapping[str, JsonValue],
        target: str | None = None,
        base_ver: int | None = None,
        keep_null: bool = False,  # null is a value to send (assign_task's unassign)
    ) -> dict[str, JsonValue]:
        key = _text_arg(args, "idempotency_key", required=False)
        command = Command(
            cmd=f"mcp:{caller.person_id}:{key}" if key else uuid4().hex,
            action=action,
            actor=caller.person_id,
            via=Via.MCP,
            client=caller.client,
            target=target,
            base_ver=base_ver,
            args={k: v for k, v in payload.items() if keep_null or v is not None},
            scope=caller.scope,
            connection=caller.connection,
        )
        applied = self.service.apply(command)
        written = self._written(applied)
        if action in SIZED_PAGE_ACTIONS and not applied.hidden:
            warning = self._size_warning(caller, applied.target)
            if warning is not None:
                written[SIZE_WARNING] = warning
        return written

    def _size_warning(self, caller: Caller, page_id: str) -> str | None:
        """`length/limit (kind)` when the page's body is over its kind's budget, else None (#185).
        The write is already saved, so nothing here may turn it into an error (a client would retry
        it): a refused read (nothing the caller may see) gives no warning, and so does any other
        failure, logged by its type and the page id only — never the body."""
        try:
            return self._size_over_text(caller, page_id)
        except Rejected:
            return None
        except Exception as failed:  # advisory only, after a saved write
            _log.warning("size_warning skipped for %s: %s", page_id, type(failed).__name__)
            return None

    def _size_over_text(self, caller: Caller, page_id: str) -> str | None:
        """Read the page back as the caller (`page.get` — what it may see, nothing more)."""
        page = self._read(caller, "page.get", {"id": page_id})
        fields = page.get("fields") if isinstance(page, dict) else None
        body = fields.get("body") if isinstance(fields, dict) else None
        if not isinstance(fields, dict) or not isinstance(body, str):
            return None
        kind = fields.get("kind")
        over = size_over(body, kind if isinstance(kind, str) else None)
        if over is None:
            return None
        return f"{over.length:,}/{over.limit:,} ({over.kind or UNCLASSIFIED})"

    def _written(self, applied: Applied) -> dict[str, JsonValue]:
        """ADR-010 ④ — the object, the commit, the console link and where to undo it. For a target
        the connection may not read (owner's decision C — ADR-021 ⑧ · #123) only the id, the
        commit, the new ver and the link: nothing about the item or its commit beyond that."""
        written: dict[str, JsonValue] = {
            "id": applied.target,
            "commit": applied.seq,
            "ver": applied.ver,
            "url": self.url(applied.target),
        }
        if applied.hidden:
            return written
        return written | {
            "replayed": applied.replayed,
            "undo": self.text("mcp.undo_hint", {"seq": applied.seq}),
        }

    def _create(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        action = self.action_for(tool, args)
        return self._apply(caller, action, args, _object_arg(args, "fields"))

    def _update(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        action = self.action_for(tool, args)
        target = _text_arg(args, "id")
        fields = _object_arg(args, "fields")
        return self._apply(caller, action, args, fields, target, _int_arg(args, "base_ver"))

    def _task(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        """A named task tool — the task is the target; `assignee: null` unassigns."""
        target = _text_arg(args, "id")
        names = TASK_TOOL_ARGS[tool]
        payload = {name: args.get(name) for name in names}
        if "assignee" in names and "assignee" not in args:
            raise Rejected(RejectCode.INVALID, (FieldError("assignee", "required"),))
        action = self.action_for(tool, args)
        base_ver = _int_arg(args, "base_ver")
        return self._apply(caller, action, args, payload, target, base_ver, keep_null=True)

    def _revise_page(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        """A page's new title, body, kind, summary or parent — a body change is its next revision.

        Only the arguments sent are passed on. `kind`, `summary` and `parent` may be null, which
        clears them; a null title or body is left out, so it never wipes the body.
        """
        target = _text_arg(args, "id")
        payload = {
            name: args[name]
            for name in REVISE_PAGE_FIELDS
            if name in args and (args[name] is not None or name in CLEARABLE_PAGE_FIELDS)
        }
        action = self.action_for(tool, args)
        base_ver = _int_arg(args, "base_ver")
        return self._apply(caller, action, args, payload, target, base_ver, keep_null=True)

    def _page_part(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        """`edit_page` · `append_page` — the arguments sent, the page as the target (#54)."""
        target = _text_arg(args, "id")
        payload = {name: args[name] for name in PART_PAGE_ARGS[tool] if name in args}
        action = self.action_for(tool, args)
        base_ver = _int_arg(args, "base_ver")
        return self._apply(caller, action, args, payload, target, base_ver, keep_null=True)

    def _relation(self, tool: str, args: Mapping[str, JsonValue], caller: Caller) -> JsonValue:
        names = [n for n in NAMED_TOOL_INPUTS[tool]["properties"] if n != "idempotency_key"]
        payload = {name: args.get(name) for name in names}
        return self._apply(caller, self.action_for(tool, args), args, payload)
