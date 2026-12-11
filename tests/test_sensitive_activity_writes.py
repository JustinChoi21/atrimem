"""Activity and writes for a connection with sensitive read off (ADR-021 ⑧ · REQ-018 · #123).

For such a connection a commit that touches a sensitive item — an event on it, or a summary or event
value naming it — is not in Activity at all (`total` too), judged by the marks when it reads; one
commit asked for by its seq is `not_found` like a missing seq. Of the writes it may make only the
two the owner allowed (decision C): a page under a sensitive parent and an append to a sensitive
page. Their answers carry the id, the commit, the new ver and the link — nothing else — and the
item stays unreadable. Every other write to a sensitive item gets the very answer a missing id gets.
A connection with the switch on, the console and the CLI are unchanged. Synthetic data only.
"""

import json
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, ALL_TYPES, MEMBER, as_object, command, items, make_service

from atrium.app.mcp.tools import Caller, McpTools, response_text
from atrium.app.wiring import LOCALES_DIR
from atrium.core.contracts.records import AiConnection, Command, JsonValue, TokenScope, Via
from atrium.core.i18n import load_catalog
from atrium.core.service import RejectCode, Rejected, Service

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"
CATALOG = load_catalog(LOCALES_DIR)
ON = Caller(MEMBER, "Trusted AI", TokenScope.WRITE, AiConnection("pat-1", True))
OFF = Caller(MEMBER, "Other AI", TokenScope.WRITE, AiConnection("oauth-1", False))
MISSING = {"page": "W-999", "task": "T-999"}
SECRETS = ("Quillback", "vault", "ledger")  # words only the sensitive side holds
NOT_FOUND = '{"error": "not_found", "message": "That item does not exist."}'
MINIMAL = {"id", "commit", "ver", "url"}  # the answer to a write on an item it may not read
ALL = 100  # one Activity page holds every commit of the sample


def _text(key: str, params: Mapping[str, object] | None) -> str:
    return CATALOG.text("en", key, params)


@dataclass(frozen=True, slots=True)
class Sample:
    """A marked root with a page under it and a marked task with a note (the sensitive side, each
    with an external reference), a normal page and task, a contact, and links between them."""

    tools: McpTools
    root: str
    child: str
    secret_task: str
    normal: str
    normal_task: str
    contact: str
    child_ref: int

    @property
    def service(self) -> Service:
        return self.tools.service

    @property
    def hidden(self) -> tuple[str, ...]:
        return (self.root, self.child, self.secret_task)


def _apply(service: Service, action: str, **kwargs: Any) -> str:
    return service.apply(command(action, **kwargs)).target


def _page(service: Service, title: str, parent: str | None = None) -> str:
    fields: dict[str, JsonValue] = {
        "title": title,
        "summary": f"{title} summary",
        "body": f"{title} opening.\n\n## Plan\n\n{title} body line.\n",
    }
    if parent is not None:
        fields["parent"] = parent
    return _apply(service, "page.create", args=fields)


def _link(service: Service, from_id: str, to_id: str) -> None:
    _apply(service, "link.add", args={"from": from_id, "rel": "about", "to": to_id})


def _ref(service: Service, object_id: str, label: str) -> int:
    seq = service.apply(
        command("external_ref.add", object=object_id, url="https://example.com/x", label=label)
    ).seq
    commit = as_object(service.read(MEMBER, Via.WEB, "activity.get", {"seq": seq}))
    return int(commit["events"][0]["after"]["ref"])


@pytest.fixture
def sample(tmp_path: Path) -> Iterator[Sample]:
    service = make_service(tmp_path, enabled=(*ALL_TYPES, "page"))
    root = _page(service, "Quillback vault")
    child = _page(service, "Quillback ledger", root)
    _apply(service, "page.append", target=child, content="Quillback more lines")
    secret_task = _apply(service, "task.create", title="Quillback errand", description="Quillback")
    _apply(service, "task.add_note", target=secret_task, body="Quillback note text")
    _apply(service, "task.set_status", target=secret_task, status="in_progress")
    normal = _page(service, "Public plan")
    normal_task = _apply(service, "task.create", title="Public errand")
    contact = _apply(service, "person.create", name="Casey Contact", kind="contact")
    child_ref = _ref(service, child, "Quillback statement")
    _ref(service, secret_task, "Quillback receipt")
    _ref(service, normal, "Public site")
    for to_id in (root, secret_task, normal_task):
        _link(service, normal, to_id)  # visible target, the hidden end named in the summary
    _link(service, child, normal)
    _link(service, child, contact)  # a backlink on the contact from the sensitive side
    _apply(service, "page.revise", target=normal, title="Public plan, revised")
    for target in (root, secret_task):
        action = f"{'page' if target.startswith('W-') else 'task'}.set_sensitive"
        _apply(service, action, actor=ADMIN, target=target, sensitive=True)
    tools = McpTools(service, BASE_URL, _text)
    yield Sample(tools, root, child, secret_task, normal, normal_task, contact, child_ref)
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
    return re.search(rf"(?<![\w-]){re.escape(object_id)}(?!\d)", text) is not None


def leaks(sample: Sample, text: str, also: tuple[str, ...] = ()) -> list[str]:
    """Every sensitive id or word found in `text`."""
    words = [w for w in SECRETS if w.lower() in text.lower()]
    return words + [i for i in (*sample.hidden, *also) if named(text, i)]


def commit_count(sample: Sample) -> int:
    return int(sample.service.conn.execute("SELECT count(*) FROM commits").fetchone()[0])


# -- Activity --------------------------------------------------------------------------------------


def _console_commits(sample: Sample) -> list[dict[str, Any]]:
    return items(sample.service.read(MEMBER, Via.WEB, "activity.list", {"limit": ALL}))


def _values(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for part in value.values():
            yield from _values(part)
    elif isinstance(value, list):
        for part in value:
            yield from _values(part)


def touches(commit: Mapping[str, Any], hidden: tuple[str, ...]) -> bool:
    """Worked out here, apart from the SQL: an event on a hidden item, or a value naming one."""
    events = commit["events"]
    named_ids = {v.partition(".")[0] for v in _values([commit["summary"], events])}
    return any(e["target"] in hidden for e in events) or bool(named_ids & set(hidden))


def _activity(sample: Sample, caller: Caller, **args: JsonValue) -> dict[str, Any]:
    return as_object(sample.service.read(MEMBER, Via.MCP, "activity.list", args, caller.connection))


def test_activity_leaves_out_every_commit_touching_a_sensitive_item_and_counts_the_rest(
    sample: Sample,
) -> None:
    every = _console_commits(sample)
    expected = [c["seq"] for c in every if not touches(c, sample.hidden)]
    off = _activity(sample, OFF, limit=ALL)
    assert [c["seq"] for c in off["items"]] == expected
    assert off["total"] == len(expected) < len(every)
    # Links to a hidden item from a visible page (the hidden id only in the summary) go too.
    links = [c["summary"]["args"] for c in off["items"] if c["action"] == "link.add"]
    assert links == [{"target": sample.normal, "rel": "about", "to": sample.normal_task}]
    shown = ok(sample, OFF, "list_activity", limit=ALL)
    assert [c["seq"] for c in shown["items"]] == expected and shown["next_cursor"] is None


def test_activity_text_holds_no_sensitive_id_or_word(sample: Sample) -> None:
    detail = {"detail": True}  # the full commits: before/after of every event (#183)
    for args in (
        {},
        {"limit": ALL},
        {"target": sample.normal},
        {"via": "web"},
        detail,
        detail | {"target": sample.normal},
        detail | {"via": "web"},
    ):
        answer = call(sample, OFF, "list_activity", **args)
        assert not answer[0] and not leaks(sample, answer[1]), args
    on = call(sample, ON, "list_activity", limit=ALL)[1]
    assert set(leaks(sample, on)) == {*SECRETS, *sample.hidden}


def _detail_pages(sample: Sample, caller: Caller) -> str:
    """Every commit with `detail=true`, page by page (at most 20 a page — #183), as text."""
    texts: list[str] = []
    cursor: str | None = None
    while True:
        args: dict[str, Any] = {"detail": True} | ({} if cursor is None else {"cursor": cursor})
        refused, text = call(sample, caller, "list_activity", **args)
        assert not refused
        texts.append(text)
        cursor = json.loads(text)["next_cursor"]
        if cursor is None:
            return "\n".join(texts)


def test_activity_in_detail_holds_no_sensitive_id_or_word_on_any_page(sample: Sample) -> None:
    assert not leaks(sample, _detail_pages(sample, OFF))
    assert set(leaks(sample, _detail_pages(sample, ON))) == {*SECRETS, *sample.hidden}


def test_activity_pages_by_cursor_through_the_rest_without_holes(sample: Sample) -> None:
    expected = [c["seq"] for c in _activity(sample, OFF, limit=ALL)["items"]]
    seen: list[int] = []
    cursor: str | None = None
    while True:
        args: dict[str, Any] = {"limit": 2} | ({} if cursor is None else {"cursor": cursor})
        found = ok(sample, OFF, "list_activity", **args)
        seen += [c["seq"] for c in found["items"]]
        cursor = found["next_cursor"]
        if cursor is None:
            break
    assert seen == expected
    paged = _activity(sample, OFF, limit=2, cursor="2")
    assert paged["total"] == len(expected) and [c["seq"] for c in paged["items"]] == expected[2:4]


def test_activity_for_a_sensitive_target_is_like_a_missing_one(sample: Sample) -> None:
    for object_id in sample.hidden:
        hidden = call(sample, OFF, "list_activity", target=object_id)
        missing = call(sample, OFF, "list_activity", target=MISSING[type_of(object_id)])
        assert hidden == missing == (False, '{"items": [], "next_cursor": null}')
        assert _activity(sample, OFF, target=object_id)["total"] == 0
        assert _activity(sample, ON, target=object_id)["total"] > 0


def test_a_text_query_finds_no_sensitive_commit(sample: Sample) -> None:
    for word in (*SECRETS, *sample.hidden):
        assert _activity(sample, OFF, query=word)["items"] == [], word


def _commit(sample: Sample, seq: int, caller: Caller | None) -> JsonValue:
    connection = None if caller is None else caller.connection
    via = Via.WEB if caller is None else Via.MCP
    return sample.service.read(MEMBER, via, "activity.get", {"seq": seq}, connection)


def test_one_commit_touching_a_sensitive_item_is_not_found_like_a_missing_seq(
    sample: Sample,
) -> None:
    for commit in _console_commits(sample):
        seq = commit["seq"]
        if not touches(commit, sample.hidden):
            assert _commit(sample, seq, OFF) == commit
            continue
        with pytest.raises(Rejected) as hidden:
            _commit(sample, seq, OFF)
        with pytest.raises(Rejected) as missing:
            _commit(sample, 10**6, OFF)
        assert hidden.value.code is missing.value.code is RejectCode.NOT_FOUND
        assert hidden.value.errors == missing.value.errors and hidden.value.params == {"seq": seq}
        assert _commit(sample, seq, ON) == _commit(sample, seq, None) == commit


def test_activity_follows_the_marks_when_it_is_read(sample: Sample) -> None:
    before = _activity(sample, OFF, limit=ALL)["total"]
    _apply(
        sample.service,
        "task.set_sensitive",
        actor=ADMIN,
        target=sample.secret_task,
        sensitive=False,
    )
    after = _activity(sample, OFF, limit=ALL)
    assert after["total"] > before
    assert sample.secret_task in {c["events"][0]["target"] for c in after["items"]}


def test_the_switched_on_connection_and_the_console_see_every_commit(sample: Sample) -> None:
    console = as_object(sample.service.read(MEMBER, Via.WEB, "activity.list", {"limit": ALL}))
    assert _activity(sample, ON, limit=ALL) == console
    assert console["total"] == commit_count(sample)


# -- refused writes --------------------------------------------------------------------------------

Args = Callable[[Sample, str], dict[str, Any]]
# (tool, the arguments for an id, which ids it is tried with: "page" · "task" · "any")
REFUSED: list[tuple[str, Args, str]] = [
    ("update", lambda s, i: {"type": "page", "id": i, "fields": {"title": "New"}}, "page"),
    ("update", lambda s, i: {"type": "task", "id": i, "fields": {"title": "New"}}, "task"),
    ("update", lambda s, i: {"type": "page", "id": s.normal, "fields": {"parent": i}}, "page"),
    ("edit_page", lambda s, i: {"id": i, "base_ver": 1, "old": "opening", "new": "x"}, "page"),
    ("edit_page", lambda s, i: {"id": i, "base_ver": 1, "section": "Plan", "content": ""}, "page"),
    ("revise_page", lambda s, i: {"id": i, "body": "Replaced"}, "page"),
    ("revise_page", lambda s, i: {"id": i, "title": "New", "base_ver": 1}, "page"),
    ("revise_page", lambda s, i: {"id": s.normal, "parent": i}, "page"),
    ("link", lambda s, i: {"from": i, "rel": "about", "to": s.normal}, "any"),
    ("link", lambda s, i: {"from": s.normal, "rel": "about", "to": i}, "any"),
    ("link", lambda s, i: {"from": s.normal, "rel": "no_such_rel", "to": i}, "any"),
    ("unlink", lambda s, i: {"from": s.normal, "rel": "about", "to": i}, "any"),
    ("unlink", lambda s, i: {"from": i, "rel": "about", "to": s.normal}, "any"),
    ("add_external_ref", lambda s, i: {"object": i, "url": "https://example.com/y"}, "any"),
    ("remove_external_ref", lambda s, i: {"object": i, "ref": s.child_ref}, "any"),
    ("set_task_status", lambda s, i: {"id": i, "status": "done"}, "task"),
    ("set_task_status", lambda s, i: {"id": i, "status": "in_progress"}, "task"),
    ("assign_task", lambda s, i: {"id": i, "assignee": MEMBER}, "task"),
    ("assign_task", lambda s, i: {"id": i, "assignee": None}, "task"),
    ("add_task_note", lambda s, i: {"id": i, "body": "A note"}, "task"),
]


def _ids(sample: Sample, kind: str) -> list[str]:
    pages = [sample.root, sample.child]
    return {"page": pages, "task": [sample.secret_task], "any": [*pages, sample.secret_task]}[kind]


@pytest.mark.parametrize(("tool", "args", "kind"), REFUSED)
def test_every_other_write_on_a_sensitive_item_is_byte_identical_to_a_missing_id(
    sample: Sample, tool: str, args: Args, kind: str
) -> None:
    before = commit_count(sample)
    for object_id in _ids(sample, kind):
        hidden = call(sample, OFF, tool, **args(sample, object_id))
        missing = call(sample, OFF, tool, **args(sample, MISSING[type_of(object_id)]))
        assert hidden[0] and hidden == missing, (tool, object_id)
        assert '"error": "not_found"' in hidden[1] or '"code": "not_found"' in hidden[1]
    assert commit_count(sample) == before


def test_the_switched_on_connection_still_writes_sensitive_items(sample: Sample) -> None:
    task, page = sample.secret_task, sample.child
    ver = ok(sample, ON, "get", type="page", id=page)["ver"] + 1  # after the revise below
    writes: list[tuple[str, dict[str, Any]]] = [
        ("update", {"type": "task", "id": task, "fields": {"title": "Quillback renamed"}}),
        ("revise_page", {"id": page, "body": "Quillback rewritten"}),
        ("edit_page", {"id": page, "base_ver": ver, "old": "rewritten", "new": "edited"}),
        ("link", {"from": page, "rel": "about", "to": sample.normal_task}),
        ("unlink", {"from": page, "rel": "about", "to": sample.normal_task}),
        ("set_task_status", {"id": task, "status": "done"}),
        ("assign_task", {"id": task, "assignee": MEMBER}),
        ("add_task_note", {"id": task, "body": "Another note"}),
        ("add_external_ref", {"object": page, "url": "https://example.com/z"}),
        ("remove_external_ref", {"object": page, "ref": sample.child_ref}),
    ]
    for tool, args in writes:
        written = ok(sample, ON, tool, **args)
        assert set(written) == {*MINIMAL, "replayed", "undo"}, tool


def _service_refusal(sample: Sample, action: str, target: str, **args: JsonValue) -> Rejected:
    with pytest.raises(Rejected) as caught:
        sample.service.apply(
            Command(
                "c", action, MEMBER, Via.MCP, target=target, args=args, connection=OFF.connection
            )
        )
    return caught.value


@pytest.mark.parametrize(
    ("action", "args"),
    [
        ("page.retract", {"reason": "Old"}),
        ("page.restore", {}),
        ("page.purge", {"reason": "Old"}),
        ("task.retract", {"reason": "Old"}),
        ("task.restore", {}),
    ],
)
def test_retract_restore_and_purge_without_an_mcp_tool_refuse_the_same(
    sample: Sample, action: str, args: dict[str, JsonValue]
) -> None:
    kind = action.partition(".")[0]
    ids = [sample.root, sample.child] if kind == "page" else [sample.secret_task]
    for object_id in ids:
        hidden = _service_refusal(sample, action, object_id, **args)
        missing = _service_refusal(sample, action, MISSING[kind], **args)
        assert (hidden.code, hidden.errors) == (missing.code, missing.errors), action
        named = {k: object_id if v == MISSING[kind] else v for k, v in missing.params.items()}
        assert dict(hidden.params) == named


def test_a_key_used_on_a_sensitive_item_replays_as_not_found(sample: Sample) -> None:
    key = {"idempotency_key": "shared-key"}
    ok(sample, ON, "update", type="page", id=sample.child, fields={"title": "Quillback new"}, **key)
    again = call(sample, OFF, "update", type="page", id=sample.child, fields={"title": "x"}, **key)
    assert again[0] and '"error": "not_found"' in again[1] and not leaks(sample, again[1])


# -- the two writes it may make --------------------------------------------------------------------


def test_a_page_made_under_a_sensitive_parent_answers_minimally_and_stays_hidden(
    sample: Sample,
) -> None:
    for parent in (sample.root, sample.child):
        fields = {"title": "Quillback new page", "summary": "Quillback", "body": "Quillback"}
        made = ok(sample, OFF, "create", type="page", fields={**fields, "parent": parent})
        assert set(made) == MINIMAL and made["ver"] == 1
        assert made["url"] == f"{BASE_URL}/pages/{made['id']}"
        new = str(made["id"])
        assert set(leaks(sample, response_text(made), (new,))) <= {new}
        missing = call(sample, OFF, "get", type="page", id=MISSING["page"])
        assert call(sample, OFF, "get", type="page", id=new) == missing
        assert new not in {i["id"] for i in ok(sample, OFF, "list", type="page")["items"]}
        commits = ok(sample, OFF, "list_activity", limit=ALL)["items"]
        assert made["commit"] not in {c["seq"] for c in commits}
        shown = ok(sample, ON, "get", type="page", id=new)
        assert shown["fields"]["title"] == "Quillback new page"
        assert shown["fields"]["parent"] == parent


def test_an_append_to_a_sensitive_page_answers_minimally_without_base_ver(sample: Sample) -> None:
    for page in (sample.root, sample.child):
        ver = ok(sample, ON, "get", type="page", id=page)["ver"]
        added = ok(sample, OFF, "append_page", id=page, content="Quillback addendum")
        assert set(added) == MINIMAL and added == {
            "id": page,
            "commit": added["commit"],
            "ver": ver + 1,
            "url": f"{BASE_URL}/pages/{page}",
        }
        stale = ok(sample, OFF, "append_page", id=page, content="More", base_ver=1)
        assert set(stale) == MINIMAL and stale["ver"] == ver + 2  # a base_ver is not checked
        missing = call(sample, OFF, "get", type="page", id=MISSING["page"])
        assert call(sample, OFF, "get", type="page", id=page) == missing
        body = ok(sample, ON, "get", type="page", id=page)["fields"]["body"]
        assert body.endswith("Quillback addendum\n\nMore")
    conflict = call(sample, ON, "append_page", id=sample.root, content="x", base_ver=1)
    assert conflict[0] and '"error": "conflict"' in conflict[1]  # on: base_ver still counts


def test_an_append_to_a_missing_page_is_still_not_found(sample: Sample) -> None:
    missing = call(sample, OFF, "append_page", id=MISSING["page"], content="x")
    assert missing[0] and json.loads(missing[1])["error"] == "not_found"


def test_a_replayed_append_answers_minimally_again(sample: Sample) -> None:
    key = {"idempotency_key": "append-1"}
    first = ok(sample, OFF, "append_page", id=sample.child, content="Once", **key)
    again = ok(sample, OFF, "append_page", id=sample.child, content="Once", **key)
    assert again == first and set(again) == MINIMAL


def test_writes_on_visible_items_answer_in_full(sample: Sample) -> None:
    made = ok(sample, OFF, "create", type="page", fields={"title": "Open", "parent": sample.normal})
    added = ok(sample, OFF, "append_page", id=sample.normal, content="More")
    for written in (made, added):
        assert set(written) == {*MINIMAL, "replayed", "undo"}


def test_an_oversize_write_it_may_not_read_carries_no_size_warning(sample: Sample) -> None:
    """The size warning (#185) tells nothing the minimal answer does not: no length, no kind."""
    long = "Quillback " * 800  # 8,000 characters, over every kind's budget
    fields = {"title": "Quillback long", "body": long, "kind": "status"}
    made = ok(sample, OFF, "create", type="page", fields={**fields, "parent": sample.root})
    added = ok(sample, OFF, "append_page", id=sample.child, content=long)
    for written in (made, added):
        assert set(written) == MINIMAL
        own = str(written["id"])  # the minimal answer names its own target, nothing else
        assert set(leaks(sample, response_text(written), (own,))) <= {own}
    shown = ok(sample, ON, "append_page", id=sample.child, content="More")
    assert shown["size_warning"].endswith("/7,500 (unclassified)")
    open_page = ok(sample, OFF, "append_page", id=sample.normal, content=long)
    assert open_page["size_warning"].endswith("/7,500 (unclassified)")


# -- links the reads still had to drop (#122 test gaps) -------------------------------------------


def test_body_mentions_of_sensitive_items_are_dropped_for_the_switched_off_connection(
    sample: Sample,
) -> None:
    body = f"See {sample.child}, {sample.secret_task} and {sample.normal_task}."
    page = _apply(sample.service, "page.create", args={"title": "Mentions", "body": body})
    off = ok(sample, OFF, "get", type="page", id=page, include_links=True)
    mentions = [k["to"] for k in off["links"] if k["rel"] == "mentions"]
    assert mentions == [sample.normal_task] and off["links_total"] == 1
    slim = ok(sample, OFF, "get", type="page", id=page)  # without `include_links` (#184)
    assert "links" not in slim and slim["links_total"] == 1
    on = ok(sample, ON, "get", type="page", id=page, include_links=True)
    assert {k["to"] for k in on["links"]} == {sample.child, sample.secret_task, sample.normal_task}


def test_a_persons_backlinks_from_sensitive_pages_are_dropped(sample: Sample) -> None:
    off = ok(sample, OFF, "get", type="person", id=sample.contact, include_links=True)
    assert off["links"] == [] and off["links_total"] == 0
    assert ok(sample, OFF, "get", type="person", id=sample.contact)["links_total"] == 0
    on = ok(sample, ON, "get", type="person", id=sample.contact, include_links=True)
    assert [k["from"] for k in on["links"]] == [sample.child]


# -- review follow-ups ----------------------------------------------------------------------------


def test_activity_shows_exactly_the_hand_listed_commits(sample: Sample) -> None:
    """Written out by hand from the fixture, not worked out by a rule: the two members, the normal
    page, task and contact, the normal page's reference, its one link to a normal task and its
    rename. Everything else touches the root, the child or the secret task — by target, by a
    link's `to` (15 · 16), by a note or revision id, or by being the marking itself."""
    off = _activity(sample, OFF, limit=ALL)
    assert [c["seq"] for c in off["items"]] == [20, 17, 14, 11, 10, 9, 2, 1]
    assert off["total"] == 8
    assert [c["action"] for c in off["items"]] == [
        "page.revise",
        "link.add",
        "external_ref.add",
        "person.create",
        "task.create",
        "page.create",
        "person.create",
        "person.create",
    ]


def test_a_commit_naming_a_hidden_page_only_in_before_or_after_is_left_out(
    sample: Sample,
) -> None:
    moved = _page(sample.service, "Moved out", sample.child)  # `after.parent` names the child
    sample.service.apply(command("page.revise", actor=ADMIN, target=moved, parent=None))
    # The move's summary names no hidden id; only its event's `before.parent` does.
    assert ok(sample, OFF, "get", type="page", id=moved)["id"] == moved
    assert _activity(sample, OFF, target=moved)["items"] == []
    assert _activity(sample, ON, target=moved)["total"] == 2


@pytest.mark.parametrize("tool", ["append_page", "create"])
def test_a_hidden_task_id_where_a_page_goes_is_a_missing_id(sample: Sample, tool: str) -> None:
    def args(object_id: str) -> dict[str, Any]:
        if tool == "append_page":
            return {"id": object_id, "content": "x"}
        return {"type": "page", "fields": {"title": "x", "parent": object_id}}

    before = commit_count(sample)
    hidden = call(sample, OFF, tool, **args(sample.secret_task))
    assert hidden[0] and hidden == call(sample, OFF, tool, **args(MISSING["task"]))
    assert commit_count(sample) == before


def _append(sample: Sample, caller: Caller, page: str, key: str) -> tuple[bool, str]:
    return call(sample, caller, "append_page", id=page, content="Line", idempotency_key=key)


def test_a_replayed_append_key_answers_only_for_the_same_page(sample: Sample) -> None:
    ok(sample, ON, "append_page", id=sample.child, content="Quillback line", idempotency_key="log")
    for page in (sample.normal, sample.root, MISSING["page"]):  # visible · other hidden · missing
        before = commit_count(sample)
        again = _append(sample, OFF, page, "log")
        assert again == (True, NOT_FOUND), page
        assert commit_count(sample) == before
    same = json.loads(_append(sample, OFF, sample.child, "log")[1])
    assert set(same) == MINIMAL and same["id"] == sample.child
    # The other way: a key an off connection used on a visible page replays in full, as before.
    first = ok(sample, OFF, "append_page", id=sample.normal, content="Open", idempotency_key="open")
    assert (
        ok(sample, OFF, "append_page", id=sample.normal, content="Open", idempotency_key="open")[
            "replayed"
        ]
        is True
    )
    assert set(first) == {*MINIMAL, "replayed", "undo"}


def _create(sample: Sample, caller: Caller, parent: str | None, key: str) -> tuple[bool, str]:
    fields: dict[str, Any] = {"title": "Anything"} | ({} if parent is None else {"parent": parent})
    return call(sample, caller, "create", type="page", fields=fields, idempotency_key=key)


def test_a_replayed_create_key_answers_only_for_the_same_parent(sample: Sample) -> None:
    made = ok(
        sample,
        ON,
        "create",
        type="page",
        fields={"title": "Quillback new", "parent": sample.root},
        idempotency_key="new-page",
    )
    for parent in (None, sample.normal, sample.child, MISSING["page"]):
        before = commit_count(sample)
        assert _create(sample, OFF, parent, "new-page") == (True, NOT_FOUND), parent
        assert commit_count(sample) == before
    same = json.loads(_create(sample, OFF, sample.root, "new-page")[1])
    assert same == {k: made[k] for k in MINIMAL}
    # The other way: a page an off connection made under a hidden parent, replayed with the same
    # key on the switched-on connection, answers in full.
    blind = json.loads(_create(sample, OFF, sample.child, "blind")[1])
    assert set(blind) == MINIMAL
    seen = json.loads(_create(sample, ON, sample.child, "blind")[1])
    assert seen["id"] == blind["id"] and seen["replayed"] is True


def test_a_key_of_a_hidden_commit_is_not_found_for_any_other_write(sample: Sample) -> None:
    ok(
        sample,
        ON,
        "update",
        type="task",
        id=sample.secret_task,
        fields={"title": "Q"},
        idempotency_key="u",
    )
    for tool, args in (
        ("update", {"type": "task", "id": sample.normal_task, "fields": {"title": "z"}}),
        ("append_page", {"id": sample.normal, "content": "z"}),
    ):
        assert call(sample, OFF, tool, idempotency_key="u", **args) == (True, NOT_FOUND), tool
