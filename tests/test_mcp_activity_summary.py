"""MCP `list_activity` — summary first, detail on request, a time window (#183 · SCREENS §11).

- by default a commit is `seq · ts · action · actor · via · client · summary` and its events'
  `type · target · ver` — no `before` / `after`, so 100 commits of page revisions stay small
- `detail=true` gives the commits exactly as the core serializer does (the console's shape), at
  most `DETAIL_PAGE` at a time
- `since` / `until` bound the commits' time as the core takes them (`until` exclusive)
- the console's `activity.list` keeps the full shape

Synthetic data only.
"""

from pathlib import Path
from typing import Any

from service_samples import command
from test_mcp_page_tools import make_tools
from test_mcp_tools import WRITER, ok

from atrium.app.mcp.tools import (
    DETAIL_PAGE,
    MAX_PAGE,
    SUMMARY_COMMIT_FIELDS,
    SUMMARY_EVENT_FIELDS,
    McpTools,
    response_text,
)
from atrium.core.contracts.records import Via
from atrium.core.service.reads import _commit_json
from atrium.core.store import changelog

SUMMARY_BUDGET = 50 * 1024  # bytes for 100 summary commits (#183 AC)
PAGES = 10
REVISIONS = 9  # per page, after its create: 10 * (1 + 9) = 100 commits
BODY = "합성 위키 본문 문단입니다. 회의 메모와 결정 기록을 길게 적어 둡니다. " * 60  # ≈ 2,300 chars


def _pages_with_revisions(tools: McpTools) -> list[str]:
    made: list[str] = []
    for p in range(PAGES):
        fields = {"title": f"합성 페이지 {p} — 분기 결산 절차", "body": BODY}
        page_id = str(ok(tools, "create", type="page", fields=fields)["id"])
        for r in range(REVISIONS):
            ok(tools, "revise_page", id=page_id, body=f"{BODY}\n\n개정 {r}")
        made.append(page_id)
    return made


def _full_commits(tools: McpTools, seqs: list[int]) -> list[Any]:
    """The commits as the core serializer gives them (the shape before #183)."""
    found = [changelog.get_commit(tools.service.conn, seq) for seq in seqs]
    return [_commit_json(c) for c in found if c is not None]


def test_a_summary_commit_has_its_own_fields_and_no_before_or_after(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = str(ok(tools, "create", type="page", fields={"title": "합성", "body": BODY})["id"])
    ok(tools, "revise_page", id=page_id, body=BODY + " 개정")
    items = ok(tools, "list_activity", target=page_id)["items"]
    assert [c["action"] for c in items] == ["page.revise", "page.create"]
    full = _full_commits(tools, [c["seq"] for c in items])
    for summary, whole in zip(items, full, strict=True):
        assert list(summary) == [*SUMMARY_COMMIT_FIELDS, "events"]
        assert {k: summary[k] for k in SUMMARY_COMMIT_FIELDS} == {
            k: whole[k] for k in SUMMARY_COMMIT_FIELDS
        }
        assert summary["events"] == [
            {k: e[k] for k in SUMMARY_EVENT_FIELDS} for e in whole["events"]
        ]
        assert all(set(e) == set(SUMMARY_EVENT_FIELDS) for e in summary["events"])
    assert BODY[:20] not in response_text({"items": items})


def test_a_summary_shows_which_commit_undid_which(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    made = ok(tools, "create", type="organization", fields={"name": "Example Co"})
    undo = tools.service.apply(command("commit.undo", seq=made["commit"]))
    items = ok(tools, "list_activity", limit=2)["items"]
    assert [(c["seq"], c["undo_of"], c["undone_by"]) for c in items] == [
        (undo.seq, made["commit"], None),
        (made["commit"], None, undo.seq),
    ]


def test_a_hundred_summary_commits_of_page_revisions_fit_in_fifty_kilobytes(
    tmp_path: Path,
) -> None:
    tools = make_tools(tmp_path)
    pages = _pages_with_revisions(tools)
    answer = ok(tools, "list_activity", limit=MAX_PAGE)
    items = answer["items"]
    assert len(items) == MAX_PAGE and answer["next_cursor"] is not None
    assert {c["action"] for c in items} == {"page.create", "page.revise"}
    assert {e["target"] for c in items for e in c["events"]} >= set(pages)
    size = len(response_text(answer).encode("utf-8"))
    assert size <= SUMMARY_BUDGET
    full: dict[str, Any] = {
        "items": _full_commits(tools, [c["seq"] for c in items]),
        "next_cursor": "1",
    }
    assert len(response_text(full).encode("utf-8")) > 10 * size  # what the summary leaves out


def test_detail_gives_exactly_the_old_commit_shape(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    _pages_with_revisions(tools)
    ok(tools, "create", type="organization", fields={"name": "Example Co"})
    answer = ok(tools, "list_activity", detail=True)
    items = answer["items"]
    assert len(items) == DETAIL_PAGE
    assert items == _full_commits(tools, [c["seq"] for c in items])
    assert items[1]["events"][0]["after"]["body"].startswith(BODY[:20])
    older = ok(tools, "list_activity", detail=True, limit=5, cursor=answer["next_cursor"])
    assert [c["seq"] for c in older["items"]] == [c["seq"] - DETAIL_PAGE for c in items[:5]]
    plain = ok(tools, "list_activity", detail=False)
    assert all("before" not in e for c in plain["items"] for e in c["events"])


def test_detail_is_capped_at_twenty_and_says_so(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    ok(tools, "list_activity", detail=True, limit=DETAIL_PAGE)
    result = tools.call("list_activity", {"detail": True, "limit": DETAIL_PAGE + 1}, WRITER)
    refusal: dict[str, Any] = result.data
    assert result.error and refusal["error"] == "invalid"
    assert refusal["fields"] == [
        {"field": "limit", "code": "too_many", "message": "validation.too_many {'max': 20}"}
    ]
    assert not tools.call("list_activity", {"limit": MAX_PAGE}, WRITER).error  # summary: 100
    bad = tools.call("list_activity", {"detail": "yes"}, WRITER)
    not_bool: dict[str, Any] = bad.data
    assert bad.error and not_bool["fields"][0]["code"] == "not_bool"
    schema = tools.tools["list_activity"].input_schema["properties"]
    assert (
        schema["detail"]["type"] == "boolean"
        and str(DETAIL_PAGE) in schema["detail"]["description"]
    )


def test_since_and_until_bound_the_commits_time(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    for n in range(6):
        ok(tools, "create", type="organization", fields={"name": f"Example {n}"})
    every = ok(tools, "list_activity", limit=MAX_PAGE)["items"]
    times = sorted(c["ts"] for c in every)
    since, until = times[2], times[5]
    window = ok(tools, "list_activity", since=since, until=until, limit=MAX_PAGE)["items"]
    assert [c["ts"] for c in window] == sorted(
        (t for t in times if since <= t < until), reverse=True
    )
    assert len(window) == 3
    after = ok(tools, "list_activity", since=times[-1])["items"]
    assert [c["ts"] for c in after] == [times[-1]]
    assert ok(tools, "list_activity", until=times[0])["items"] == []
    detailed = ok(tools, "list_activity", since=since, until=until, detail=True)["items"]
    assert [c["seq"] for c in detailed] == [c["seq"] for c in window]
    bad = tools.call("list_activity", {"since": 20261124}, WRITER)
    not_text: dict[str, Any] = bad.data
    assert bad.error and not_text["fields"][0] == {
        "field": "since",
        "code": "not_text",
        "message": "validation.not_text",
    }


def test_the_console_activity_keeps_the_full_commit(tmp_path: Path) -> None:
    """The console reads `activity.list` through the service, not the MCP projection."""
    tools = make_tools(tmp_path)
    _pages_with_revisions(tools)
    found: Any = tools.service.read(WRITER.person_id, Via.WEB, "activity.list", {"limit": 5})
    assert isinstance(found, dict) and isinstance(found["items"], list)
    assert found["items"] == _full_commits(tools, [c["seq"] for c in found["items"]])
    event = found["items"][0]["events"][0]
    assert {"n", "before", "after"} <= set(event) and event["after"] is not None
