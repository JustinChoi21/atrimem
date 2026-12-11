"""MCP and Pages — `revise_page`, `create` · `update` · `get` on pages and Korean `search`
(SCREENS §11 · REQ-106 · REQ-028·029). Synthetic data only.

`revise_page` runs `page.revise` as the token's member with `via=mcp`; a new body is the page's
next revision. `create` · `update` · `revise_page` take a page's `kind` and `summary`, `get` and
`search` show them and `list` filters by kind (#43). `search` finds Korean words in the latest
body — with a particle, two letters, one letter — and stops finding a word once a revision removes
it. A `read` token writes nothing.
"""

from pathlib import Path

from page_samples import (
    NEW_WORD,
    OLD_WORD,
    ONE_LETTER_WORD,
    PARTICLE_WORD,
    TWO_LETTER_WORD,
    WIKI_BODY_V1,
    WIKI_BODY_V2,
    WIKI_TITLE,
)
from service_samples import ALL_TYPES, BOOTSTRAP, StepClock, open_workspace, sample_registry
from test_mcp_tools import BASE_URL, READER, WRITER, _text, ok, refused

from atrium.app.mcp.longtext import TEXT_LIMIT
from atrium.app.mcp.tools import MESSAGE_LOCALE, PAGE_KINDS, McpTools
from atrium.core.i18n import Catalog
from atrium.core.service import Service, bootstrap_members


def make_tools(tmp_path: Path) -> McpTools:
    conn = open_workspace(tmp_path / "ws")
    service = Service(conn, sample_registry(tmp_path), (*ALL_TYPES, "page"), clock=StepClock())
    bootstrap_members(service, BOOTSTRAP)
    return McpTools(service, BASE_URL, _text)


def _page(tools: McpTools) -> str:
    made = ok(tools, "create", type="page", fields={"title": WIKI_TITLE, "body": WIKI_BODY_V1})
    return str(made["id"])


def _found(tools: McpTools, query: str) -> set[str]:
    return {str(i["id"]) for i in ok(tools, "search", query=query)["items"]}


def test_revise_page_has_its_schema_and_runs_page_revise(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    tool = tools.tools["revise_page"]
    assert (tool.actions, tool.read_only) == (("page.revise",), False)
    assert tool.input_schema["required"] == ["id"]
    assert set(tool.input_schema["properties"]) == {
        "id",
        "title",
        "body",
        "kind",
        "summary",
        "parent",
        "base_ver",
        "idempotency_key",
    }


def test_a_revision_over_mcp_is_the_next_revision_with_the_client_name(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    written = ok(tools, "revise_page", id=page_id, body=WIKI_BODY_V2, base_ver=1)
    assert (written["id"], written["ver"]) == (page_id, 2)
    assert written["url"] == f"{BASE_URL}/pages/{page_id}"
    found = ok(tools, "get", type="page", id=page_id)
    assert found["revision"]["revision"] == f"{page_id}.r2"
    assert (found["revision"]["via"], found["revision"]["client"]) == ("mcp", WRITER.client)
    assert found["revision_count"] == 2


def test_get_cuts_a_long_body_but_search_reads_all_of_it(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    found = ok(tools, "get", type="page", id=page_id)
    assert len(WIKI_BODY_V1) > TEXT_LIMIT and found["truncated"] == ["body"]
    assert PARTICLE_WORD not in found["fields"]["body"]  # past the cut …
    assert _found(tools, PARTICLE_WORD) == {page_id}  # … and still found


def test_korean_search_over_mcp_finds_particles_short_words_and_only_the_latest_body(
    tmp_path: Path,
) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    other = ok(
        tools, "create", type="page", fields={"title": "회의 진행", "body": "안건을 줄인다."}
    )
    for query in (PARTICLE_WORD, TWO_LETTER_WORD, ONE_LETTER_WORD, OLD_WORD):
        assert _found(tools, query) == {page_id}, query
    assert _found(tools, "안건") == {other["id"]}
    ok(tools, "revise_page", id=page_id, body=WIKI_BODY_V2)
    assert _found(tools, OLD_WORD) == set()
    assert _found(tools, NEW_WORD) == {page_id}
    typed = ok(tools, "search", query=NEW_WORD, type="page")
    assert [i["id"] for i in typed["items"]] == [page_id]


def test_the_common_update_tool_also_leaves_a_revision(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    ok(tools, "update", type="page", id=page_id, fields={"body": WIKI_BODY_V2})
    assert ok(tools, "get", type="page", id=page_id)["revision_count"] == 2


def test_revise_page_refuses_a_stale_version_a_read_token_and_a_task_id(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    ok(tools, "revise_page", id=page_id, body=WIKI_BODY_V2)
    assert refused(tools, "revise_page", id=page_id, body="옛 본문", base_ver=1) == "conflict"
    assert refused(tools, "revise_page", READER, id=page_id, body="읽기 전용") == "out_of_scope"
    task_id = ok(tools, "create", type="task", fields={"title": "Sample"})["id"]
    assert refused(tools, "revise_page", id=task_id, body="x") == "invalid"
    assert ok(tools, "get", type="page", id=page_id)["revision_count"] == 2


def test_retracting_a_page_has_no_tool(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    assert "page.retract" not in {a for t in tools.tools.values() for a in t.actions}
    assert "page.history" not in {a for t in tools.tools.values() for a in t.actions}


# -- kind and summary (#43) ------------------------------------------------------------------------

SUMMARY = "새 고객을 받을 때 따라 하는 순서"


def test_create_takes_kind_and_summary_and_get_shows_them(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    fields = {"title": WIKI_TITLE, "body": "본문", "kind": "guide", "summary": SUMMARY}
    page_id = ok(tools, "create", type="page", fields=fields)["id"]
    shown = ok(tools, "get", type="page", id=page_id)["fields"]
    assert (shown["kind"], shown["summary"]) == ("guide", SUMMARY)


def test_create_and_update_schemas_offer_the_seven_kinds_and_a_short_summary(
    tmp_path: Path,
) -> None:
    tools = make_tools(tmp_path)
    described = ok(tools, "describe_schema")
    page_type = next(t for t in described["types"] if t["type"] == "page")
    for schema in (page_type["create_input"], page_type["update_input"]):
        kind = schema["properties"]["kind"]["anyOf"][0]
        summary = schema["properties"]["summary"]["anyOf"][0]
        assert kind["enum"] == list(PAGE_KINDS)
        assert summary["maxLength"] == 200
    assert page_type["create_input"]["required"] == ["title"]
    assert page_type["list_filters"] == ["kind", "parent"]


def test_revise_page_offers_the_same_kinds_as_the_registry(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    registry_kinds = tools.service.active.get("page").field("kind").values
    schema = tools.tools["revise_page"].input_schema["properties"]["kind"]["anyOf"][0]
    assert tuple(schema["enum"]) == registry_kinds == PAGE_KINDS


def test_revise_page_sets_kind_and_summary_and_null_clears_them(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    ok(tools, "revise_page", id=page_id, kind="status", summary=SUMMARY, base_ver=1)
    shown = ok(tools, "get", type="page", id=page_id)
    assert (shown["fields"]["kind"], shown["fields"]["summary"]) == ("status", SUMMARY)
    assert shown["revision_count"] == 1
    ok(tools, "revise_page", id=page_id, kind=None, summary=None)
    cleared = ok(tools, "get", type="page", id=page_id)
    assert (cleared["fields"]["kind"], cleared["fields"]["summary"]) == (None, None)
    assert cleared["revision_count"] == 1  # the body was not touched


def test_revise_page_ignores_a_null_body(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    ok(tools, "revise_page", id=page_id, body=None, kind="note")
    assert ok(tools, "get", type="page", id=page_id)["revision_count"] == 1


def test_update_takes_kind_and_summary(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    ok(tools, "update", type="page", id=page_id, fields={"kind": "log", "summary": SUMMARY})
    shown = ok(tools, "get", type="page", id=page_id)["fields"]
    assert (shown["kind"], shown["summary"]) == ("log", SUMMARY)


def test_a_kind_outside_the_seven_is_refused_over_mcp(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    assert refused(tools, "revise_page", id=page_id, kind="memo") == "invalid"
    long_summary = {"title": "x", "summary": "가" * 201}
    assert refused(tools, "create", type="page", fields=long_summary) == "invalid"


def test_search_results_carry_kind_and_summary(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    page_id = _page(tools)
    ok(tools, "revise_page", id=page_id, kind="guide", summary=SUMMARY)
    hit = next(i for i in ok(tools, "search", query="따라 하는")["items"] if i["id"] == page_id)
    assert (hit["type"], hit["kind"], hit["summary"]) == ("page", "guide", SUMMARY)


def test_list_filters_pages_by_kind(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    guide, plain = _page(tools), _page(tools)
    ok(tools, "revise_page", id=guide, kind="guide")
    by_kind = ok(tools, "list", type="page", filters={"kind": "guide"})["items"]
    unclassified = ok(tools, "list", type="page", filters={"kind": None})["items"]
    assert [i["id"] for i in by_kind] == [guide]
    assert [i["id"] for i in unclassified] == [plain]
    assert by_kind[0]["fields"]["kind"] == "guide"


def test_tool_descriptions_ask_for_kind_and_summary(catalog: Catalog) -> None:
    for tool in ("create", "revise_page"):
        text = catalog.text(MESSAGE_LOCALE, f"mcp.tools.{tool}")
        assert "`kind`" in text and "`summary`" in text, tool
    assert "Set `kind` and `summary` when creating a page" in catalog.text(
        MESSAGE_LOCALE, "mcp.tools.create"
    )


# -- an id as the query (#115) ---------------------------------------------------------------------


def _named_and_mention(tools: McpTools) -> tuple[str, str]:
    named = ok(tools, "create", type="page", fields={"title": "Kickoff", "body": "Agenda."})["id"]
    body = f"We agreed on {named} today."
    mention = ok(tools, "create", type="page", fields={"title": "Notes", "body": body})["id"]
    return str(named), str(mention)


def test_list_and_search_with_a_page_id_return_that_page_first(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    named, mention = _named_and_mention(tools)
    listed = ok(tools, "list", type="page", query=named.lower())["items"]
    searched = ok(tools, "search", query=f" {named} ")["items"]
    assert [i["id"] for i in listed] == [named, mention]
    assert [i["id"] for i in searched] == [named, mention]
    assert "body" not in listed[0]["fields"]  # list items still leave the long text out


def test_list_and_search_with_a_task_id_return_that_task_first(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    named = str(ok(tools, "create", type="task", fields={"title": "Send the quote"})["id"])
    title = f"Follow up on {named}"
    mention = str(ok(tools, "create", type="task", fields={"title": title})["id"])
    listed = ok(tools, "list", type="task", query=named)["items"]
    searched = ok(tools, "search", type="task", query=named)["items"]
    assert [i["id"] for i in listed] == [named, mention]
    assert [i["id"] for i in searched] == [named, mention]


def test_list_takes_an_optional_query_and_search_still_requires_one(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    list_schema = tools.tools["list"].input_schema
    search_schema = tools.tools["search"].input_schema
    assert "query" in list_schema["properties"] and "query" not in list_schema["required"]
    assert "query" in search_schema["required"]
    assert refused(tools, "list", type="page", query="") == "invalid"
