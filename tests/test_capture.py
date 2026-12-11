"""Quick capture without the HTTP layer (ADR-022 · REQ-113 · #133): what a note becomes, the
`[capture]` config, the `capture` scope in the write function and on the CLI, migration 0015, and
MCP `list` with `sort` + `descending`. Synthetic data only."""

import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from auth_samples import DANA_EMAIL, SAM_EMAIL, Clock
from service_samples import (
    ALL_TYPES,
    BOOTSTRAP,
    MEMBER,
    command,
    items,
    make_service,
    open_workspace,
    sample_registry,
)
from test_mcp_page_tools import make_tools
from test_mcp_tools import ok, refused

import atrium.cli.main as cli
from atrium.app.wiring import build_tokens
from atrium.core.auth.sensitive_read import SensitiveRead
from atrium.core.auth.store import stamp
from atrium.core.config.loader import ConfigError, parse_config
from atrium.core.contracts.records import Command, JsonValue, TokenScope, Via
from atrium.core.domain.capture import (
    SUMMARY_CHARS,
    TITLE_CHARS,
    Note,
    after_paragraph,
    note_page,
    note_problem,
)
from atrium.core.registry import load_registry
from atrium.core.service import BootstrapMember, RejectCode, Rejected, Service, bootstrap_members
from atrium.core.store.connection import open_db
from atrium.core.store.housekeeping import prune_auth_rows
from atrium.core.store.migrate import MIGRATIONS_DIR, migrate, schema_version

MINIMAL = {"company": {"name": "Example Co"}, "server": {"base_url": "http://localhost:8000"}}
PREFIX, FOOTER = "[Note] ", "Captured: shortcut · 2026-11-25 09:00 -06:00"
BEFORE_CAPTURE_SCOPE = 14  # the last schema whose personal tokens could only be read or write

# -- what a note becomes -------------------------------------------------------------------------


def test_the_title_and_summary_come_from_the_first_line_that_is_not_blank() -> None:
    line = "A" * (SUMMARY_CHARS + 50)
    made = note_page(Note(f"\n   \n  {line}  \nsecond line"), PREFIX, FOOTER)
    assert made.title == PREFIX + "A" * TITLE_CHARS
    assert made.summary == "A" * SUMMARY_CHARS


def test_the_body_keeps_the_note_as_sent_then_the_link_then_the_footer() -> None:
    note = Note("Buy milk\n  - and bread  ", "https://example.com/list")
    made = note_page(note, PREFIX, FOOTER)
    assert made.body == "Buy milk\n  - and bread  \n\nhttps://example.com/list\n\n" + FOOTER
    assert note_page(Note("Buy milk\n"), PREFIX, FOOTER).body == "Buy milk\n\n" + FOOTER
    assert after_paragraph("ends with a blank line\n\n", "x") == "ends with a blank line\n\nx"


def test_a_first_line_of_only_invisible_characters_falls_through_to_the_next() -> None:
    made = note_page(Note("\u200b\ufeff \u200b\n\ufeffReal first line\u200b\nmore"), PREFIX, FOOTER)
    assert made.title == PREFIX + "Real first line"
    assert made.summary == "Real first line"
    assert note_problem(Note("\u200b\n\ufeff \u2060")) == "text"


@pytest.mark.parametrize(
    ("note", "field"),
    [
        (Note(" \n\t"), "text"),
        (Note("ok", url="ftp://example.com/file"), "url"),
        (Note("ok", url="https://example.com/" + "a" * 2000), "url"),
        (Note("ok", source="two words"), "source"),
        (Note("ok", url="https://example.com/a?b=c", source="share"), None),
    ],
)
def test_a_note_needs_text_an_http_link_and_a_short_source(note: Note, field: str | None) -> None:
    assert note_problem(note) == field


# -- the config ----------------------------------------------------------------------------------


def test_the_inbox_is_unset_by_default_and_read_when_set() -> None:
    assert parse_config(MINIMAL).capture.inbox is None
    raw = {**MINIMAL, "types": {"enabled": ["page"]}, "capture": {"inbox": "W-80"}}
    assert parse_config(raw).capture.inbox == "W-80"


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        ({"types": {"enabled": ["page"]}, "capture": {"inbox": "T-3"}}, "capture.inbox"),
        ({"types": {"enabled": []}, "capture": {"inbox": "W-3"}}, "needs the page type"),
        ({"types": {"enabled": ["page"]}, "capture": {"inbox": "W-3", "x": 1}}, "capture.x"),
    ],
)
def test_a_bad_inbox_setting_stops_the_start(raw: dict[str, object], fragment: str) -> None:
    with pytest.raises(ConfigError) as caught:
        parse_config({**MINIMAL, **raw})
    assert any(fragment in problem for problem in caught.value.problems)


# -- the scope in the write function -------------------------------------------------------------


def _scoped(base: Command, scope: TokenScope) -> Command:
    return Command(base.cmd, base.action, base.actor, base.via, args=base.args, scope=scope)


def test_a_capture_scope_makes_pages_and_nothing_else(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=("person", "task", "page"))
    page = command("page.create", title="Inbox note")
    assert service.apply(_scoped(page, TokenScope.CAPTURE)).target.startswith("W-")
    task = command("task.create", title="Not through capture")
    with pytest.raises(Rejected) as caught:
        service.apply(_scoped(task, TokenScope.CAPTURE))
    assert caught.value.code is RejectCode.OUT_OF_SCOPE
    assert service.apply(_scoped(task, TokenScope.WRITE)).target.startswith("T-")


def test_token_create_with_the_capture_scope_names_the_capture_endpoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == 0
    capsys.readouterr()
    create = ["token", "create", "alex@example.com", "--name", "Phone", "--scope", "capture"]
    assert cli.main(["--data", str(data), *create]) == 0
    out = capsys.readouterr().out
    assert "Phone · capture" in out and re.search(r"atr_pat_\S+", out)
    assert "Capture endpoint: POST https://atrium.example.com/capture" in out
    assert "/mcp" not in out


# -- migration 0015 ------------------------------------------------------------------------------


def test_migration_0015_keeps_tokens_switches_and_ids_and_allows_the_capture_scope(
    tmp_path: Path,
) -> None:
    older = tmp_path / "older-migrations"
    older.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql"))[:BEFORE_CAPTURE_SCOPE]:
        shutil.copy(path, older)
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    try:
        migrate(conn, tmp_path / "backups", older)
        service = Service(conn, load_registry(), ["person"])
        _, sam = bootstrap_members(
            service,
            [
                BootstrapMember("Dana Example", DANA_EMAIL, "admin"),
                BootstrapMember("Sam Example", SAM_EMAIL, "member"),
            ],
        )
        clock = Clock()
        tokens = build_tokens(service, clock)
        kept = tokens.create(sam.target, "Kept", TokenScope.WRITE)
        tokens.set_sensitive_read(kept.record.id, SensitiveRead.ON)
        newest = tokens.create(sam.target, "Newest", TokenScope.READ, timedelta(days=1))
        tokens.revoke(newest.record.id)
        prune_auth_rows(conn, idle_before=stamp(clock.now), now=stamp(clock.now))

        assert migrate(conn, tmp_path / "backups").from_version == BEFORE_CAPTURE_SCOPE
        assert schema_version(conn) > BEFORE_CAPTURE_SCOPE
        found = tokens.verify(kept.token)
        assert found is not None and found.sensitive_read is SensitiveRead.ON
        phone = tokens.create(sam.target, "Phone", TokenScope.CAPTURE)
        assert phone.record.id > newest.record.id  # the pruned id is not handed out again
        verified = tokens.verify(phone.token)
        assert verified is not None and verified.scope is TokenScope.CAPTURE
    finally:
        conn.close()


# -- MCP `list` with `sort` + `descending` -------------------------------------------------------


def test_mcp_list_returns_the_inbox_children_newest_first(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    inbox = ok(tools, "create", type="page", fields={"title": "Inbox", "body": ""})["id"]
    made = [
        ok(tools, "create", type="page", fields={"title": t, "body": t, "parent": inbox})["id"]
        for t in ("Zebra first", "Apple second", "Mango third")
    ]
    query: dict[str, Any] = {"type": "page", "filters": {"parent": inbox}}
    newest = ok(tools, "list", **query, sort="created_at", descending=True)
    assert [i["id"] for i in newest["items"]] == made[::-1]
    oldest = ok(tools, "list", **query, sort="created_at")
    assert [i["id"] for i in oldest["items"]] == made
    since = ok(tools, "list", type="page", filters={"parent": inbox, "created_at": {"gt": "2000"}})
    assert since["total"] == len(made)


def test_mcp_list_refuses_descending_alone_and_an_unknown_sort(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    assert refused(tools, "list", type="page", descending=True) == "invalid"
    assert refused(tools, "list", type="page", sort="body") == "invalid"
    assert refused(tools, "list", type="page", sort="title", descending="yes") == "invalid"
    schema = tools.tools["list"].input_schema["properties"]
    assert schema["sort"]["type"] == "string" and schema["descending"]["type"] == "boolean"
    described = ok(tools, "describe_schema")["types"]
    page = next(t for t in described if t["type"] == "page")
    assert page["list_sort"] == ["title", "kind", "summary", "created_at", "updated_at"]


def test_a_member_actor_is_needed_even_with_the_capture_scope(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=("person", "task", "page"))
    stranger = command("page.create", actor="P-99", title="From nobody")
    with pytest.raises(Rejected) as caught:
        service.apply(_scoped(stranger, TokenScope.CAPTURE))
    assert caught.value.code is RejectCode.UNKNOWN_ACTOR


def test_pages_made_in_the_same_second_still_list_newest_first(tmp_path: Path) -> None:
    second = datetime(2026, 11, 25, 9, 0, tzinfo=UTC)
    service = Service(
        open_workspace(tmp_path), sample_registry(tmp_path), ALL_TYPES, clock=lambda: second
    )
    bootstrap_members(service, BOOTSTRAP)
    made = [
        service.apply(command("organization.create", name=f"Org {n:02d}")).target
        for n in range(1, 12)  # past O-9, so text order (O-10 before O-2) would show
    ]
    args: dict[str, JsonValue] = {"sort": "created_at", "descending": True, "limit": 20}
    found = service.read(MEMBER, Via.WEB, "organization.list", args)
    assert [i["id"] for i in items(found)] == made[::-1]
    args["descending"] = False
    assert [
        i["id"] for i in items(service.read(MEMBER, Via.WEB, "organization.list", args))
    ] == made
