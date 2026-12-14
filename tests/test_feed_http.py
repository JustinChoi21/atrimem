"""The read-only task feed `GET /feeds/<token>/tasks.ics` over HTTP (ADR-023 · REQ-010) — the `feed`
token in the address and no other door, the same 404 for every token that does not work, the
stored filters, sensitive tasks never shown, masked titles, the per-minute limit and the cache
header. Synthetic data only.

The app is assembled the way `atrium serve` does (`atrium.app.wiring.assemble`) on a synthetic data
folder.
"""

import logging
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import httpx2
import pytest
from auth_samples import Clock
from starlette.testclient import TestClient

from atrium.app.web.feed import CACHE_CONTROL, FEED_REQUESTS_PER_MINUTE
from atrium.app.web.security import CSRF_COOKIE
from atrium.app.web.server import RedactLinkTokens
from atrium.app.wiring import Assembled, assemble
from atrium.cli.main import main
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import (
    Command,
    FeedAgentMail,
    FeedAssignee,
    FeedFilter,
    JsonValue,
    TokenScope,
    Via,
)
from atrium.core.domain.ics import unfold

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"  # the example config's server.base_url
ADMIN = "P-1"  # the example config's bootstrap admin
JSON_RPC = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _apply(assembled: Assembled, action: str, **args: JsonValue) -> str:
    target = args.pop("target", None)
    command = Command(
        cmd=uuid4().hex,
        action=action,
        actor=ADMIN,
        via=Via.CLI,
        target=target if isinstance(target, str) else None,
        args=args,
    )
    return assembled.service.apply(command).target


def task(
    assembled: Assembled, title: str, due: str | None = "2026-12-20", **more: JsonValue
) -> str:
    fields: dict[str, JsonValue] = {"title": title, "priority": "p2", **more}
    if due is not None:
        fields["due"] = due
    return _apply(assembled, "task.create", **fields)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def assembled(tmp_path: Path, clock: Clock) -> Iterator[Assembled]:
    assert main(["--data", str(tmp_path), "init"]) == 0
    built = assemble(DataFolder(tmp_path), clock)
    yield built
    built.service.conn.close()


@pytest.fixture
def client(assembled: Assembled) -> Iterator[TestClient]:
    with TestClient(assembled.console.app(), base_url=BASE_URL) as test_client:
        yield test_client


def feed_token(
    assembled: Assembled, feed: FeedFilter | None = None, person: str = ADMIN, name: str = "Mine"
) -> str:
    return assembled.tokens.create(
        person, name, TokenScope.FEED, timedelta(days=1), feed or FeedFilter()
    ).token


def fetch(client: TestClient, token: str) -> httpx2.Response:
    return client.get(f"/feeds/{token}/tasks.ics")


def summaries(response: httpx2.Response) -> list[str]:
    assert response.status_code == 200, response.text
    return [
        line.removeprefix("SUMMARY:")
        for line in unfold(response.text)
        if line.startswith("SUMMARY")
    ]


# -- the door -------------------------------------------------------------------------------------


def test_a_feed_token_gets_its_open_tasks_with_a_due_date_as_a_calendar(
    client: TestClient, assembled: Assembled
) -> None:
    first = task(assembled, "Renew the sample permit", "2026-12-20", priority="p1")
    task(assembled, "No date yet", None)
    response = fetch(client, feed_token(assembled))
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/calendar; charset=utf-8"
    assert response.headers["cache-control"] == CACHE_CONTROL
    assert CSRF_COOKIE not in response.cookies  # a client, not a browser
    lines = unfold(response.text)
    assert response.text.endswith("END:VCALENDAR\r\n") and lines[0] == "BEGIN:VCALENDAR"
    assert "X-WR-CALNAME:Mine" in lines
    assert f"UID:{first}@atrium.example.com" in lines
    assert "DTSTART;VALUE=DATE:20261220" in lines and "DTEND;VALUE=DATE:20261221" in lines
    assert "SUMMARY:[p1] Renew the sample permit" in lines and "PRIORITY:1" in lines
    assert f"URL:{BASE_URL}/tasks/{first}" in lines
    assert f"DESCRIPTION:{BASE_URL}/tasks/{first}" in lines
    assert summaries(response) == ["[p1] Renew the sample permit"]


def test_head_answers_like_get(client: TestClient, assembled: Assembled) -> None:
    token = feed_token(assembled)
    response = client.head(f"/feeds/{token}/tasks.ics")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/calendar; charset=utf-8"


def _unknown_tokens(assembled: Assembled) -> dict[str, str]:
    tokens = assembled.tokens
    revoked = tokens.create(ADMIN, "Old", TokenScope.FEED, timedelta(days=1), FeedFilter())
    tokens.revoke(revoked.record.id)
    expired = tokens.create(ADMIN, "Late", TokenScope.FEED, timedelta(days=1), FeedFilter())
    assembled.service.conn.execute(
        "UPDATE personal_tokens SET expires_at = '2000-01-01T00:00:00Z' WHERE id = ?",
        (expired.record.id,),
    )
    return {
        "unknown": "atr_pat_" + "x" * 43,
        "revoked": revoked.token,
        "expired": expired.token,
        "read": tokens.create(ADMIN, "Laptop", TokenScope.READ).token,
        "write": tokens.create(ADMIN, "Agent", TokenScope.WRITE).token,
        "capture": tokens.create(ADMIN, "Phone", TokenScope.CAPTURE).token,
    }


def test_every_token_that_does_not_open_the_feed_gets_the_same_404(
    client: TestClient, assembled: Assembled
) -> None:
    task(assembled, "Something due")
    answers = {name: fetch(client, t) for name, t in _unknown_tokens(assembled).items()}
    for name, response in answers.items():
        assert response.status_code == 404, name
        assert "www-authenticate" not in response.headers, name
        assert response.text == "Not found", name
        assert response.headers["cache-control"] == "no-store", name


def test_a_deactivated_member_s_feed_stops_at_once(
    client: TestClient, assembled: Assembled
) -> None:
    member = _apply(
        assembled, "person.create", name="Bo Member", kind="member", role="member", active=True
    )
    token = feed_token(assembled, person=member)
    assert fetch(client, token).status_code == 200
    _apply(assembled, "person.update", target=member, active=False)
    assert fetch(client, token).status_code == 404


def test_a_feed_token_cannot_reach_mcp_or_capture(tmp_path: Path, clock: Clock) -> None:
    assert main(["--data", str(tmp_path), "init"]) == 0
    folder = DataFolder(tmp_path)
    config = folder.config_file.read_text(encoding="utf-8")
    folder.config_file.write_text(config.replace("\n[capture]\n", '\n[capture]\ninbox = "W-1"\n'))
    built = assemble(folder, clock)
    try:
        assert _apply(built, "page.create", title="Inbox", body="") == "W-1"
        headers = {"Authorization": f"Bearer {feed_token(built)}"}
        capture_token = built.tokens.create(ADMIN, "Phone", TokenScope.CAPTURE).token
        rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        with TestClient(built.console.app(), base_url=BASE_URL) as client:
            mcp = client.post("/mcp", json=rpc, headers={**JSON_RPC, **headers})
            capture = client.post("/capture", json={"text": "a note"}, headers=headers)
            saved = client.post(
                "/capture",
                json={"text": "a note"},
                headers={"Authorization": f"Bearer {capture_token}"},
            )
    finally:
        built.service.conn.close()
    assert (mcp.status_code, capture.status_code, saved.status_code) == (401, 401, 201)
    assert "www-authenticate" in mcp.headers and "www-authenticate" in capture.headers


def test_a_malformed_token_in_the_address_gets_the_same_404(
    client: TestClient, assembled: Assembled
) -> None:
    assert client.get("/feeds/not-a-token/tasks.ics").status_code == 404


def test_the_access_log_never_holds_the_feed_token() -> None:
    token = "atr_pat_" + "A1b2" * 10
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1", "GET", f"/feeds/{token}/tasks.ics", "1.1", 200),
        None,
    )
    RedactLinkTokens().filter(record)
    assert isinstance(record.args, tuple)
    assert record.args[2] == "/feeds/[redacted]/tasks.ics"


# -- what the feed shows --------------------------------------------------------------------------


def test_sensitive_tasks_never_appear_even_with_the_switch_set_in_the_database(
    client: TestClient, assembled: Assembled
) -> None:
    secret = task(assembled, "Sample sensitive errand")
    task(assembled, "Plain errand")
    _apply(assembled, "task.set_sensitive", target=secret, sensitive=True)
    token = feed_token(assembled)
    assembled.service.conn.execute("UPDATE personal_tokens SET sensitive_read = 1")
    assert summaries(fetch(client, token)) == ["[p2] Plain errand"]


def test_a_feed_token_has_no_sensitive_read_switch(assembled: Assembled) -> None:
    issued = assembled.tokens.create(ADMIN, "Mine", TokenScope.FEED, timedelta(days=1))
    assert issued.record.feed == FeedFilter()  # the defaults when none are given
    connections = assembled.service.connections
    assert connections is not None
    assert connections.switch_of(issued.record.key) is None
    assert connections.set_switch(issued.record.key, "on") is None


def test_masked_titles_say_only_the_task_id_in_the_owner_s_language(
    client: TestClient, assembled: Assembled
) -> None:
    found = task(assembled, "Sample private title", priority="p3")
    response = fetch(client, feed_token(assembled, FeedFilter(mask_titles=True)))
    assert summaries(response) == [f"[p3] Atrium task {found}"]
    assert "Sample private title" not in response.text and "PRIORITY:9" in unfold(response.text)
    _apply(assembled, "person.set_locale", target=ADMIN, locale="ko")
    korean = fetch(client, feed_token(assembled, FeedFilter(mask_titles=True), name="Masked"))
    assert summaries(korean) == [f"[p3] Atrium 할 일 {found}"]


def test_agent_mail_is_left_out_by_default_and_can_be_the_whole_feed(
    client: TestClient, assembled: Assembled
) -> None:
    task(assembled, "[to:agent-a] Sample hand-over")
    task(assembled, "Sample errand")
    assert summaries(fetch(client, feed_token(assembled))) == ["[p2] Sample errand"]
    only = feed_token(assembled, FeedFilter(agent_mail=FeedAgentMail.ONLY), name="Mail")
    assert summaries(fetch(client, only)) == ["[p2] [to:agent-a] Sample hand-over"]


def test_the_assignee_and_priority_filters_come_from_the_token(
    client: TestClient, assembled: Assembled
) -> None:
    other = _apply(
        assembled, "person.create", name="Bo Member", kind="member", role="member", active=True
    )
    task(assembled, "Mine", "2026-12-20", assignee=ADMIN, priority="p1")
    task(assembled, "Nobody's", "2026-12-21", priority="p3")
    task(assembled, "Bo's", "2026-12-22", assignee=other, priority="p1")
    assert summaries(fetch(client, feed_token(assembled))) == ["[p1] Mine", "[p3] Nobody's"]
    me = feed_token(assembled, FeedFilter(assignee=FeedAssignee.ME), name="Me")
    assert summaries(fetch(client, me)) == ["[p1] Mine"]
    urgent = FeedFilter(assignee=FeedAssignee.ANYONE, priorities=("p1",))
    assert summaries(fetch(client, feed_token(assembled, urgent, name="Urgent"))) == [
        "[p1] Mine",
        "[p1] Bo's",
    ]


def test_the_address_cannot_widen_the_filters(client: TestClient, assembled: Assembled) -> None:
    task(assembled, "[to:agent-a] Sample hand-over")
    token = feed_token(assembled)
    widened = client.get(f"/feeds/{token}/tasks.ics?agent_mail=include&assignee=anyone")
    assert summaries(widened) == []


def test_a_done_or_retracted_task_drops_out_of_the_next_answer(
    client: TestClient, assembled: Assembled
) -> None:
    done = task(assembled, "Finish the sample report")
    gone = task(assembled, "Sample dropped plan")
    token = feed_token(assembled)
    assert len(summaries(fetch(client, token))) == 2
    _apply(assembled, "task.set_status", target=done, status="done")
    _apply(assembled, "task.retract", target=gone, reason="no longer needed")
    assert summaries(fetch(client, token)) == []


def test_a_changed_task_keeps_its_uid(client: TestClient, assembled: Assembled) -> None:
    found = task(assembled, "Sample first title")
    token = feed_token(assembled)
    before = [line for line in unfold(fetch(client, token).text) if line.startswith("UID")]
    _apply(assembled, "task.update", target=found, title="Sample second title", due="2026-12-24")
    after = unfold(fetch(client, token).text)
    assert [line for line in after if line.startswith("UID")] == before
    assert "DTSTART;VALUE=DATE:20261224" in after


# -- the limit ------------------------------------------------------------------------------------


def test_the_31st_request_in_a_minute_gets_429_and_the_next_minute_is_fresh(
    client: TestClient, assembled: Assembled, clock: Clock
) -> None:
    token = feed_token(assembled)
    for _ in range(FEED_REQUESTS_PER_MINUTE):
        assert fetch(client, token).status_code == 200
    refused = fetch(client, token)
    assert refused.status_code == 429 and refused.headers["retry-after"] == "60"
    other = feed_token(assembled, name="Other")
    assert fetch(client, other).status_code == 200  # counted per token
    clock.advance(timedelta(minutes=1))
    assert fetch(client, token).status_code == 200


# -- the CLI --------------------------------------------------------------------------------------


def test_token_create_with_the_feed_scope_prints_the_subscription_address(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = ["--data", str(tmp_path)]
    assert main([*data, "init"]) == 0
    capsys.readouterr()
    create = [*data, "token", "create", "P-1", "--name", "Phone calendar", "--scope", "feed"]
    assert main([*create, "--priority", "p2,p1", "--mask-titles"]) == 0
    out = capsys.readouterr().out
    assert "feed · " in out and "me_or_none · p1,p2 · agent mail exclude · titles masked" in out
    address = next(line for line in out.splitlines() if "/feeds/" in line)
    assert address.startswith(f"{BASE_URL}/feeds/atr_pat_") and address.endswith("/tasks.ics")
    assert main([*data, "token", "list"]) == 0
    assert "feed (me_or_none · p1,p2" in capsys.readouterr().out


@pytest.mark.parametrize(
    "extra",
    [["--scope", "read", "--mask-titles"], ["--scope", "feed", "--priority", "p9"]],
    ids=["filters on another scope", "unknown priority"],
)
def test_token_create_refuses_feed_filters_it_cannot_keep(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    data = ["--data", str(tmp_path)]
    assert main([*data, "init"]) == 0
    assert main([*data, "token", "create", "P-1", "--name", "Cal", *extra]) != 0
    assert "--" in capsys.readouterr().err
