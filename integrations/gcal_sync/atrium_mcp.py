"""The Atrium side as the engine sees it, reached only over MCP with a bearer token (ADR-024 ①②).

`Atrium` is the small interface the engine talks to; `McpAtrium` implements it with the MCP Python
SDK's Streamable HTTP client. The bridge never imports Atrium's store, service or app and never
opens its database — the token's member, scope and sensitive read switch decide what it sees and
may write, as for any other MCP client.
"""

import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Any, Protocol

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from integrations.gcal_sync.model import DONE, EPOCH, TaskView

PAGE = 100  # the MCP list tools' largest page
TASK_ID = re.compile(r"^T-[1-9][0-9]*$")
REFUSED_STATUSES = (401, 403)
TIMEOUT = httpx2.Timeout(30.0, read=60.0)
START = "1970-01-01T00:00:00Z"
OPEN_WITH_DUE = {"due": {"present": True}, "status": {"ne": DONE}}
GTASKS_REF = "gtasks:"  # ext_id prefix of a task's Google task (ADR-025 ④)
NO_CHANGE = "no_change"
FieldValue = str | None


class AtriumError(Exception):
    """Atrium refused one call (`not_found`, `conflict`, `invalid`, …)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class AtriumUnavailable(Exception):
    """Atrium could not be reached or refused the token — try again later."""


class AtriumRefused(AtriumUnavailable):
    """Atrium answered 401/403: the token is wrong, revoked or expired — retrying will not help."""


@dataclass(frozen=True, slots=True)
class Cursor:
    """Where the bridge stopped reading Atrium's activity: the last commit's time and number."""

    ts: str = START
    seq: int = 0


class Atrium(Protocol):
    async def head(self) -> Cursor: ...

    async def changed_tasks(self, after: Cursor) -> tuple[set[str], Cursor]: ...

    async def open_tasks(self) -> list[TaskView]: ...

    async def get_task(self, task_id: str) -> TaskView | None: ...

    async def create_task(self, fields: Mapping[str, str], key: str) -> str: ...

    async def update_task(self, task_id: str, fields: Mapping[str, str], base_ver: int) -> None: ...

    async def set_status(self, task_id: str, status: str, key: str) -> None: ...

    async def add_note(self, task_id: str, body: str, key: str) -> None: ...


class TasksAtrium(Atrium, Protocol):
    """What the Google Tasks sync needs on top (ADR-025 ④)."""

    async def member_tasks(self, member: str) -> list[TaskView]: ...

    async def gtask_refs(self) -> dict[str, str]: ...

    async def unfinished_tasks(self) -> list[TaskView]: ...

    async def edit_task(
        self, task_id: str, fields: Mapping[str, FieldValue], base_ver: int
    ) -> None: ...

    async def add_ref(self, task_id: str, ext_id: str, url: str, label: str, key: str) -> None: ...

    async def remove_ref(self, task_id: str, ref: int) -> None: ...


def _moment(value: Any) -> datetime:
    try:
        return datetime.fromisoformat(str(value).removesuffix("Z")).replace(tzinfo=UTC)
    except ValueError:
        return EPOCH


def task_view(row: Mapping[str, Any]) -> TaskView:
    """A `get` answer or a `list` item as a `TaskView`."""
    fields = row.get("fields") or {}
    due = fields.get("due")
    return TaskView(
        id=str(row["id"]),
        ver=int(row.get("ver") or 1),
        title=str(fields.get("title") or ""),
        status=str(fields.get("status") or ""),
        priority=str(fields.get("priority") or ""),
        assignee=fields.get("assignee") or None,
        due=date.fromisoformat(due) if due else None,
        updated_at=_moment(row.get("updated_at")),
        url=str(row.get("url") or ""),
        retracted=row.get("retracted") is True,
        sensitive=fields.get("sensitive") is True,
        description=str(fields.get("description") or ""),
        list=str(fields.get("list") or ""),
        refs=tuple(
            (int(r["ref"]), str(r.get("ext_id") or "")) for r in row.get("external_refs") or []
        ),
        notes=tuple(
            str(n.get("body") or "") for n in row.get("notes") or [] if not n.get("retracted")
        ),
    )


def _targets(item: Mapping[str, Any]) -> set[str]:
    return {
        str(e.get("target"))
        for e in item.get("events") or []
        if TASK_ID.match(str(e.get("target")))
    }


def _next_offset(answer: Mapping[str, Any]) -> int | None:
    """Where the next window of a cut description starts; None once it was read to the end."""
    if "description" not in (answer.get("truncated") or []):
        return None
    following = ((answer.get("ranges") or {}).get("description") or {}).get("next_offset")
    return int(following) if following is not None else None


class McpAtrium:
    """`Atrium` over an open MCP client session."""

    def __init__(self, client: Client) -> None:
        self._client = client

    async def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        try:
            result = await self._client.call_tool(tool, arguments)
        except (MCPError, httpx2.HTTPError) as exc:
            raise AtriumUnavailable(f"{tool}: {exc}") from exc
        data = dict(result.structured_content or {})
        if result.is_error:
            raise AtriumError(str(data.get("error", "error")), str(data.get("message", "")))
        return data

    async def head(self) -> Cursor:
        items = (await self.call("list_activity", limit=1)).get("items") or []
        return Cursor(str(items[0]["ts"]), int(items[0]["seq"])) if items else Cursor()

    async def changed_tasks(self, after: Cursor) -> tuple[set[str], Cursor]:
        changed: set[str] = set()
        newest = after
        cursor: str | None = None
        while True:
            page = await self.call(
                "list_activity",
                since=after.ts,
                limit=PAGE,
                **({"cursor": cursor} if cursor else {}),
            )
            for item in page.get("items") or []:
                if int(item["seq"]) <= after.seq:
                    continue
                changed |= _targets(item)
                if int(item["seq"]) > newest.seq:
                    newest = Cursor(str(item["ts"]), int(item["seq"]))
            cursor = page.get("next_cursor")
            if not cursor:
                return changed, newest

    async def open_tasks(self) -> list[TaskView]:
        tasks: list[TaskView] = []
        cursor: str | None = None
        while True:
            extra = {"cursor": cursor} if cursor else {}
            page = await self.call("list", type="task", filters=OPEN_WITH_DUE, limit=PAGE, **extra)
            tasks.extend(task_view(row) for row in page.get("items") or [])
            cursor = page.get("next_cursor")
            if not cursor:
                return tasks

    async def member_tasks(self, member: str) -> list[TaskView]:
        """Every open task assigned to `member` (list items: no description)."""
        return await self._open({"assignee": member, "status": {"ne": DONE}})

    async def unfinished_tasks(self) -> list[TaskView]:
        """Every task the connection sees that is not done, whoever holds it (list items: no
        description) — what `import tasks` matches Google tasks against."""
        return await self._open({"status": {"ne": DONE}})

    async def _open(self, filters: Mapping[str, Any]) -> list[TaskView]:
        tasks: list[TaskView] = []
        cursor: str | None = None
        while True:
            extra = {"cursor": cursor} if cursor else {}
            page = await self.call("list", type="task", filters=filters, limit=PAGE, **extra)
            tasks.extend(task_view(row) for row in page.get("items") or [])
            cursor = page.get("next_cursor")
            if not cursor:
                return tasks

    async def gtask_refs(self) -> dict[str, str]:
        """Google task id → the task that carries its `gtasks:` reference (the pair's record in
        Atrium, read when the bridge's state is lost)."""
        found: dict[str, str] = {}
        cursor: str | None = None
        while True:
            extra = {"cursor": cursor} if cursor else {}
            page = await self.call(
                "list_external_refs", ext_id_prefix=GTASKS_REF, limit=PAGE, **extra
            )
            for item in page.get("items") or []:
                ext_id, objects = str(item.get("ext_id") or ""), item.get("objects") or []
                if ext_id.startswith(GTASKS_REF) and objects:
                    found[ext_id.removeprefix(GTASKS_REF)] = str(objects[0]["id"])
            cursor = page.get("next_cursor")
            if not cursor:
                return found

    async def edit_task(
        self, task_id: str, fields: Mapping[str, FieldValue], base_ver: int
    ) -> None:
        """`update`; a change that is already there is not an error."""
        try:
            await self.call(
                "update", type="task", id=task_id, fields=dict(fields), base_ver=base_ver
            )
        except AtriumError as exc:
            if exc.code != NO_CHANGE:
                raise

    async def add_ref(self, task_id: str, ext_id: str, url: str, label: str, key: str) -> None:
        arguments = {"object": task_id, "ext_id": ext_id, "idempotency_key": key}
        arguments |= {k: v for k, v in (("url", url), ("label", label)) if v}
        try:
            await self.call("add_external_ref", **arguments)
        except AtriumError as exc:
            if exc.code != NO_CHANGE:
                raise

    async def remove_ref(self, task_id: str, ref: int) -> None:
        try:
            await self.call("remove_external_ref", object=task_id, ref=ref)
        except AtriumError as exc:
            if exc.code != "not_found":
                raise

    async def get_task(self, task_id: str) -> TaskView | None:
        """The task with its whole description (`get` cuts long text; the rest is read in
        windows), or None when the connection cannot see it."""
        try:
            answer = await self.call("get", type="task", id=task_id)
            description = str((answer.get("fields") or {}).get("description") or "")
            following = _next_offset(answer)
            while following is not None:
                more = await self.call("get", type="task", id=task_id, offset=following)
                description += str((more.get("fields") or {}).get("description") or "")
                following = _next_offset(more)
        except AtriumError as exc:
            if exc.code == "not_found":
                return None
            raise
        return replace(task_view(answer), description=description)

    async def create_task(self, fields: Mapping[str, str], key: str) -> str:
        answer = await self.call("create", type="task", fields=dict(fields), idempotency_key=key)
        return str(answer["id"])

    async def update_task(self, task_id: str, fields: Mapping[str, str], base_ver: int) -> None:
        await self.call("update", type="task", id=task_id, fields=dict(fields), base_ver=base_ver)

    async def set_status(self, task_id: str, status: str, key: str) -> None:
        await self.call("set_task_status", id=task_id, status=status, idempotency_key=key)

    async def add_note(self, task_id: str, body: str, key: str) -> None:
        await self.call("add_task_note", id=task_id, body=body, idempotency_key=key)

    async def create_event(self, fields: Mapping[str, Any], key: str) -> tuple[str, int]:
        """A new event copy (issue 245) — the `[mirror]` connection sets its managed fields."""
        answer = await self.call("create", type="event", fields=dict(fields), idempotency_key=key)
        return str(answer["id"]), int(answer["ver"])

    async def update_event(self, event_id: str, fields: Mapping[str, Any], base_ver: int) -> int:
        answer = await self.call(
            "update", type="event", id=event_id, fields=dict(fields), base_ver=base_ver
        )
        return int(answer["ver"])


@asynccontextmanager
async def connect(
    url: str, token: str, transport: httpx2.AsyncBaseTransport | None = None
) -> AsyncIterator[McpAtrium]:
    """An MCP session to Atrium's `/mcp` with the bridge's bearer token. `transport` lets the
    tests put a real Atrium app in process instead of the network."""
    headers = {"Authorization": f"Bearer {token}"}
    refused: list[int] = []

    async def note_refusal(response: httpx2.Response) -> None:
        if response.status_code in REFUSED_STATUSES:
            refused.append(response.status_code)

    hooks = {"response": [note_refusal]}
    try:
        async with (
            httpx2.AsyncClient(
                headers=headers, timeout=TIMEOUT, transport=transport, event_hooks=hooks
            ) as http,
            Client(streamable_http_client(url, http_client=http)) as client,
        ):
            yield McpAtrium(client)
    except BaseExceptionGroup as group:  # the SDK's task groups wrap what the body raised
        raise _refusal(refused) or _leaf(group) from None
    except (MCPError, httpx2.HTTPError, OSError) as exc:
        raise _refusal(refused) or AtriumUnavailable(f"{url}: {exc}") from exc


def _refusal(statuses: list[int]) -> "AtriumRefused | None":
    if not statuses:
        return None
    return AtriumRefused(
        f"Atrium refused the bridge's token (HTTP {statuses[-1]}) — it was revoked, expired or "
        "lacks write scope: make a new one and run `gcal-sync auth --new-atrium-token`"
    )


def _leaf(group: BaseExceptionGroup[BaseException]) -> BaseException:
    """The one exception inside nested single-member groups; the group itself otherwise. A
    transport failure becomes `AtriumUnavailable`."""
    found: BaseException = group
    while isinstance(found, BaseExceptionGroup) and len(found.exceptions) == 1:
        found = found.exceptions[0]
    if isinstance(found, MCPError | httpx2.HTTPError | OSError):
        return AtriumUnavailable(str(found))
    return found
