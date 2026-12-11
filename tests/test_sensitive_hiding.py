"""Sensitive items are missing for a connection with read off (ADR-021 ⑧ · REQ-018 · #122).

For such a connection a sensitive page or task cannot be told from one that does not exist: `get`
(with `section`, `offset`, `tail` or `include_links` too) and `page.history` give the very
`not_found` a missing id gets,
`list` and `search` leave them out inside the query (so `total`, cursors and ranks have no holes),
and links whose other end is sensitive are gone from `links` and `links_total` (a default `get`
gives only that count — #184). `describe_schema`
still names the field; every item such a connection sees has it false. A connection with the
switch on, the console and the CLI see everything as before. Synthetic data only.
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, ALL_TYPES, MEMBER, as_object, command, items, make_service

from atrium.app.mcp.tools import Caller, McpTools, response_text, server_instructions
from atrium.app.wiring import LOCALES_DIR
from atrium.core.contracts.records import AiConnection, JsonValue, TokenScope, Via
from atrium.core.i18n import load_catalog
from atrium.core.service import RejectCode, Rejected, Service

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"
CATALOG = load_catalog(LOCALES_DIR)
ON = Caller(MEMBER, "Trusted AI", TokenScope.WRITE, AiConnection("pat-1", True))
OFF = Caller(MEMBER, "Other AI", TokenScope.WRITE, AiConnection("oauth-1", False))
MISSING = {"page": "W-999", "task": "T-999"}
WORD = "Orchard"  # every object below holds it, so one search could find them all
SECTION = "Plan"  # every page body has this heading
NO_HITS = '{"items": [], "next_cursor": null}'
NOT_FOUND = '{"error": "not_found", "message": "That item does not exist."}'


def _text(key: str, params: Mapping[str, object] | None) -> str:
    return CATALOG.text("en", key, params)


@dataclass(frozen=True, slots=True)
class Sample:
    """A marked root with two levels below it and a marked task (the sensitive side), a normal
    page linking to all of them, a normal task, and the words only the sensitive side holds."""

    tools: McpTools
    root: str
    child: str
    grandchild: str
    secret_task: str
    normal: str
    normal_task: str
    secrets: tuple[str, ...]

    @property
    def service(self) -> Service:
        return self.tools.service

    @property
    def hidden(self) -> tuple[str, ...]:
        return (self.root, self.child, self.grandchild, self.secret_task)


def _page(service: Service, title: str, parent: str | None = None) -> str:
    fields: dict[str, JsonValue] = {
        "title": f"{WORD} {title}",
        "summary": f"{title} summary",
        "body": f"{WORD} {title} opening.\n\n## {SECTION}\n\n{title} body line.\n",
    }
    if parent is not None:
        fields["parent"] = parent
    return service.apply(command("page.create", args=fields)).target


def _link(service: Service, from_id: str, to_id: str) -> None:
    service.apply(command("link.add", args={"from": from_id, "rel": "about", "to": to_id}))


@pytest.fixture
def sample(tmp_path: Path) -> Iterator[Sample]:
    service = make_service(tmp_path, enabled=(*ALL_TYPES, "page"))
    root = _page(service, "Quillback vault")
    child = _page(service, "Quillback ledger", root)
    grandchild = _page(service, "Quillback receipts", child)
    secret_task = service.apply(
        command("task.create", title=f"{WORD} Quillback errand", description="Quillback steps")
    ).target
    service.apply(command("task.add_note", target=secret_task, body="Quillback note text"))
    normal = _page(service, "Public plan")
    normal_task = service.apply(command("task.create", title=f"{WORD} public errand")).target
    for to_id in (root, grandchild, secret_task, normal_task):
        _link(service, normal, to_id)
    _link(service, child, normal)  # a backlink from the sensitive side
    for target in (root, secret_task):
        action = f"{'page' if target.startswith('W-') else 'task'}.set_sensitive"
        service.apply(command(action, actor=ADMIN, target=target, sensitive=True))
    secrets = (
        "Quillback",  # in every sensitive title, summary, body, description and note
        "vault",
        "ledger",
        "receipts",
    )
    yield Sample(
        McpTools(service, BASE_URL, _text),
        root,
        child,
        grandchild,
        secret_task,
        normal,
        normal_task,
        secrets,
    )
    service.conn.close()


def call(sample: Sample, caller: Caller, tool: str, **args: Any) -> tuple[bool, str]:
    """Whether the call was refused, and the answer's text exactly as the client gets it."""
    result = sample.tools.call(tool, args, caller)
    return result.error, response_text(result.data)


def ok(sample: Sample, caller: Caller, tool: str, **args: Any) -> dict[str, Any]:
    result = sample.tools.call(tool, args, caller)
    assert not result.error, result.data
    return result.data


def type_of(object_id: str) -> str:
    return "page" if object_id.startswith("W-") else "task"


def named(text: str, object_id: str) -> bool:
    """Whether `text` holds `object_id` as a whole id (`W-1`, not part of `W-12`)."""
    return re.search(rf"(?<![\w-]){re.escape(object_id)}(?![\d.])", text) is not None


def leaks(sample: Sample, text: str) -> list[str]:
    """Every sensitive id or word found in `text`."""
    words = [w for w in sample.secrets if w.lower() in text.lower()]
    return words + [i for i in sample.hidden if named(text, i)]


# -- get · page history ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "window",
    [
        {},
        {"section": SECTION},
        {"section": "No such heading"},
        {"offset": 5},
        {"offset": 10**6},
        {"tail": 5},
        {"include_links": True},
        {"include_links": True, "tail": 5},
    ],
)
def test_get_of_a_sensitive_id_is_byte_identical_to_a_missing_id(
    sample: Sample, window: dict[str, Any]
) -> None:
    for object_id in sample.hidden:
        kind = type_of(object_id)
        for asked in ("page", "task"):  # the right type, and the other one
            hidden = call(sample, OFF, "get", type=asked, id=object_id, **window)
            missing = call(sample, OFF, "get", type=asked, id=MISSING[kind], **window)
            assert hidden == missing, (object_id, asked)
            if asked == "page" or "section" not in window:  # `section` is for pages only
                assert hidden == (True, NOT_FOUND), (object_id, asked)


@pytest.mark.parametrize(
    "window",
    [{"tail": 5, "offset": 0}, {"tail": 5, "section": SECTION}, {"tail": 0}, {"include_links": 1}],
)
def test_a_refused_get_argument_is_refused_alike_for_a_sensitive_and_a_missing_id(
    sample: Sample, window: dict[str, Any]
) -> None:
    """The arguments are checked before the object is looked up (#184): the same refusal."""
    for object_id in sample.hidden:
        kind = type_of(object_id)
        hidden = call(sample, OFF, "get", type=kind, id=object_id, **window)
        missing = call(sample, OFF, "get", type=kind, id=MISSING[kind], **window)
        assert hidden == missing and hidden[0] and '"invalid"' in hidden[1], (object_id, window)


def test_the_switched_on_connection_and_the_console_still_read_sensitive_items(
    sample: Sample,
) -> None:
    for object_id in sample.hidden:
        kind = type_of(object_id)
        assert ok(sample, ON, "get", type=kind, id=object_id)["id"] == object_id
        args: dict[str, JsonValue] = {"id": object_id}
        on = sample.service.read(MEMBER, Via.MCP, f"{kind}.get", args, ON.connection)
        console = sample.service.read(MEMBER, Via.WEB, f"{kind}.get", args)
        cli = sample.service.read(MEMBER, Via.CLI, f"{kind}.get", args)
        assert on == console == cli


def _refusal(sample: Sample, connection: AiConnection, args: dict[str, JsonValue]) -> Rejected:
    with pytest.raises(Rejected) as caught:
        sample.service.read(MEMBER, Via.MCP, "page.history", args, connection)
    return caught.value


def test_page_history_of_a_sensitive_page_is_not_found_like_a_missing_one(sample: Sample) -> None:
    for page in (sample.root, sample.child, sample.grandchild):
        for n in ({}, {"n": 1}):
            hidden = _refusal(sample, OFF.connection, {"id": page, **n})
            missing = _refusal(sample, OFF.connection, {"id": MISSING["page"], **n})
            assert hidden.code is missing.code is RejectCode.NOT_FOUND
            assert (hidden.errors, dict(hidden.params)) == (missing.errors, {"id": page})
        history = sample.service.read(MEMBER, Via.MCP, "page.history", {"id": page}, ON.connection)
        assert as_object(history)["id"] == page


def test_a_sensitive_task_and_its_notes_are_not_found(sample: Sample) -> None:
    hidden = call(sample, OFF, "get", type="task", id=sample.secret_task)
    assert hidden == call(sample, OFF, "get", type="task", id=MISSING["task"])
    notes = ok(sample, ON, "get", type="task", id=sample.secret_task)["notes"]
    assert [note["body"] for note in notes] == ["Quillback note text"]


# -- list ------------------------------------------------------------------------------------------


def _listed(sample: Sample, caller: Caller, **args: Any) -> tuple[list[str], int]:
    found = ok(sample, caller, "list", **args)
    return [str(item["id"]) for item in found["items"]], int(found["total"])


def test_list_leaves_sensitive_rows_out_of_the_items_and_the_total(sample: Sample) -> None:
    pages, total = _listed(sample, OFF, type="page")
    assert sorted(pages) == [sample.normal] and total == 1
    tasks, total = _listed(sample, OFF, type="task")
    assert tasks == [sample.normal_task] and total == 1
    everything, total = _listed(sample, ON, type="page")
    assert len(everything) == total == 4
    retracted_too, total = _listed(sample, OFF, type="page", include_retracted=True)
    assert retracted_too == [sample.normal] and total == 1


def test_list_pages_by_cursor_through_the_rest_without_holes(sample: Sample) -> None:
    extra = [_page(sample.service, f"Public extra {n}") for n in range(3)]
    expected = sorted([sample.normal, *extra])
    seen: list[str] = []
    cursor: str | None = None
    while True:
        args: dict[str, Any] = {"type": "page", "limit": 1}
        if cursor is not None:
            args["cursor"] = cursor
        found = ok(sample, OFF, "list", **args)
        seen += [str(item["id"]) for item in found["items"]]
        cursor = found["next_cursor"]
        assert len(found["items"]) == 1
        if cursor is None or len(seen) == len(expected):
            break
    assert sorted(seen) == expected
    last = ok(sample, OFF, "list", type="page", limit=1, cursor=str(len(expected)))
    assert last["items"] == [] and last["total"] == len(expected)


def test_a_sensitive_parent_filter_lists_like_a_missing_parent(sample: Sample) -> None:
    for parent in (sample.root, sample.child):
        hidden = call(sample, OFF, "list", type="page", filters={"parent": parent})
        missing = call(sample, OFF, "list", type="page", filters={"parent": MISSING["page"]})
        assert hidden == missing
        assert ok(sample, OFF, "list", type="page", filters={"parent": parent})["total"] == 0
    shown = ok(sample, ON, "list", type="page", filters={"parent": sample.root})
    assert [item["id"] for item in shown["items"]] == [sample.child]


def test_a_list_query_finds_only_what_the_connection_may_read(sample: Sample) -> None:
    for query in (WORD, "Quillback", sample.root, sample.secret_task):
        for kind in ("page", "task"):
            found = ok(sample, OFF, "list", type=kind, query=query)
            assert not leaks(sample, response_text(found)), (kind, query)


# -- search ----------------------------------------------------------------------------------------


def _hits(sample: Sample, caller: Caller, query: str, **args: Any) -> list[str]:
    return [str(hit["id"]) for hit in ok(sample, caller, "search", query=query, **args)["items"]]


def test_search_leaves_sensitive_hits_out_and_ranks_the_rest(sample: Sample) -> None:
    every = _hits(sample, ON, WORD)
    assert set(sample.hidden) <= set(every)
    rest = _hits(sample, OFF, WORD)
    assert rest == [i for i in every if i not in sample.hidden]
    assert rest and set(rest) == {sample.normal, sample.normal_task}
    paged = _hits(sample, OFF, WORD, limit=1) + _hits(sample, OFF, WORD, limit=1, cursor="1")
    assert paged == rest
    assert _hits(sample, OFF, WORD, limit=1, cursor="2") == []


def test_search_for_a_sensitive_word_or_id_finds_nothing(sample: Sample) -> None:
    for query in ("Quillback", "vault", sample.root, sample.child, sample.secret_task):
        assert call(sample, OFF, "search", query=query) == (False, NO_HITS), query
    for object_id in sample.hidden:  # an id query names nothing, as a missing id does
        missing = call(sample, OFF, "search", query=MISSING[type_of(object_id)])
        assert call(sample, OFF, "search", query=object_id) == missing == (False, NO_HITS)
    assert _hits(sample, ON, sample.root)[0] == sample.root


def test_service_search_takes_types_by_keyword(sample: Sample) -> None:
    by_keyword = sample.service.search(
        MEMBER, Via.MCP, WORD, types=["task"], connection=OFF.connection, limit=5
    )
    assert [hit["id"] for hit in items(by_keyword)] == [sample.normal_task]


# -- links -----------------------------------------------------------------------------------------


def test_links_to_and_from_sensitive_items_are_dropped_and_not_counted(sample: Sample) -> None:
    shown = ok(sample, OFF, "get", type="page", id=sample.normal, include_links=True)
    assert [(k["from"], k["to"]) for k in shown["links"]] == [(sample.normal, sample.normal_task)]
    assert shown["links_total"] == 1 and shown["links_truncated"] is False
    everything = ok(sample, ON, "get", type="page", id=sample.normal)
    assert everything["links_total"] == 5  # four out, one back from the sensitive child
    task = ok(sample, OFF, "get", type="task", id=sample.normal_task, include_links=True)
    assert [(k["from"], k["to"]) for k in task["links"]] == [(sample.normal, sample.normal_task)]


def test_the_default_get_counts_links_as_include_links_does_for_each_connection(
    sample: Sample,
) -> None:
    """`links_total` without `include_links` (#184) is the very count the links give — so it says
    nothing more about sensitive items than the switched-off connection's links already do."""
    for caller, expected in ((OFF, 1), (ON, 5)):
        for kind, object_id in (("page", sample.normal), ("task", sample.normal_task)):
            slim = ok(sample, caller, "get", type=kind, id=object_id)
            full = ok(sample, caller, "get", type=kind, id=object_id, include_links=True)
            assert "links" not in slim and slim["links_total"] == full["links_total"]
            assert slim == {k: v for k, v in full.items() if k not in ("links", "links_truncated")}
        assert ok(sample, caller, "get", type="page", id=sample.normal)["links_total"] == expected


# -- schema · instructions -------------------------------------------------------------------------


def test_describe_schema_names_the_field_and_every_visible_item_has_it_false(
    sample: Sample,
) -> None:
    schema = response_text(ok(sample, OFF, "describe_schema"))
    assert schema == response_text(ok(sample, ON, "describe_schema"))
    assert '"name": "sensitive"' in schema
    for kind in ("page", "task"):
        for item in ok(sample, OFF, "list", type=kind)["items"]:
            assert item["fields"]["sensitive"] is False
            got = ok(sample, OFF, "get", type=kind, id=item["id"])
            assert got["fields"]["sensitive"] is False


def test_the_instructions_carry_one_generic_sentence_for_every_connection(sample: Sample) -> None:
    configured = "This is a synthetic brain."
    said = server_instructions(configured, _text)
    note = said.removeprefix(f"{configured}\n\n")
    assert note != said and note.count(".") == 1 and "console" in note
    assert server_instructions("", _text) == note
    assert not leaks(sample, said) and re.search(r"\b[WT]-\d", said) is None


# -- the whole answer ------------------------------------------------------------------------------


def _every_read(sample: Sample) -> list[tuple[str, dict[str, Any]]]:
    """Every read tool call an AI could make about the sample (activity is #123)."""
    calls: list[tuple[str, dict[str, Any]]] = [("describe_schema", {})]
    queries = [WORD, *sample.secrets, *sample.hidden, sample.normal, "body line"]
    for query in queries:
        calls.append(("search", {"query": query}))
        for kind in ("page", "task"):
            calls.append(("search", {"query": query, "type": kind}))
            calls.append(("list", {"type": kind, "query": query, "include_retracted": True}))
    for kind in ("page", "task"):
        calls.append(("list", {"type": kind, "include_retracted": True}))
        calls.append(("list", {"type": kind, "sort": "updated_at", "descending": True}))
    for object_id in (*sample.hidden, sample.normal, sample.normal_task):
        for window in (
            {},
            {"offset": 3},
            {"section": SECTION},
            {"tail": 5},
            {"include_links": True},
            {"include_links": True, "section": SECTION},
        ):
            calls.append(("get", {"type": type_of(object_id), "id": object_id, **window}))
    calls.append(("list", {"type": "page", "filters": {"parent": sample.root}}))
    calls.append(("get", {"type": "person", "id": MEMBER}))
    return calls


def test_no_answer_to_the_switched_off_connection_holds_a_sensitive_id_or_word(
    sample: Sample,
) -> None:
    answers = [call(sample, OFF, tool, **args)[1] for tool, args in _every_read(sample)]
    found = {i: leaks(sample, text) for i, text in enumerate(answers) if leaks(sample, text)}
    assert found == {}
    # The same calls over the switched-on connection do show them — the search above can see.
    shown = " ".join(call(sample, ON, tool, **args)[1] for tool, args in _every_read(sample))
    assert set(leaks(sample, shown)) == {*sample.secrets, *sample.hidden}


def test_the_console_and_a_switched_on_connection_list_the_same(sample: Sample) -> None:
    for kind in ("page", "task"):
        console = as_object(sample.service.read(MEMBER, Via.WEB, f"{kind}.list", {}))
        on = sample.service.read(MEMBER, Via.MCP, f"{kind}.list", {}, ON.connection)
        assert console == as_object(on)
    console_hits = sample.service.search(MEMBER, Via.WEB, WORD)
    assert console_hits == sample.service.search(MEMBER, Via.MCP, WORD, None, ON.connection)
