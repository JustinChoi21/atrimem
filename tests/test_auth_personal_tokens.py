"""Personal access tokens (ADR-006 ④⑥⑦ · REQ-009 · REQ-007) and `atrium token` on synthetic data."""

import re
import shutil
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from auth_samples import DANA_EMAIL, SAM_EMAIL, AuthWorkspace, Clock, auth_workspace

import atrium.cli.main as cli
from atrium.app.wiring import assemble, build_tokens
from atrium.core.auth.personal import TOKEN_PREFIX, PersonalTokens, TokenError
from atrium.core.auth.store import stamp
from atrium.core.auth.tokens import token_hash
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import TokenScope
from atrium.core.registry import load_registry
from atrium.core.service import BootstrapMember, Service, bootstrap_members
from atrium.core.store.connection import open_db
from atrium.core.store.housekeeping import prune_auth_rows
from atrium.core.store.migrate import MIGRATIONS_DIR, migrate, schema_version

pytestmark = pytest.mark.integration


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[AuthWorkspace]:
    yield from auth_workspace(tmp_path)


def tokens_of(ws: AuthWorkspace) -> PersonalTokens:
    return build_tokens(ws.service, ws.clock)


def test_the_table_keeps_only_the_hash_and_the_token_is_shown_once(ws: AuthWorkspace) -> None:
    issued = tokens_of(ws).create(ws.sam, "Claude Code laptop", TokenScope.WRITE)
    assert issued.token.startswith(TOKEN_PREFIX)
    stored = ws.conn.execute("SELECT * FROM personal_tokens").fetchone()
    assert issued.token not in [str(v) for v in stored]
    assert ws.count(
        f"SELECT count(*) FROM personal_tokens WHERE token_hash = '{token_hash(issued.token)}'"
    ) == 1  # fmt: skip


def test_verify_returns_the_member_scope_and_name_and_marks_it_used(ws: AuthWorkspace) -> None:
    tokens = tokens_of(ws)
    issued = tokens.create(ws.sam, "Reader", TokenScope.READ, timedelta(days=30))
    found = tokens.verify(issued.token)
    assert found is not None
    assert (found.person_id, found.name, found.scope) == (ws.sam, "Reader", TokenScope.READ)
    assert tokens.listed(ws.sam)[0].last_used_at == stamp(ws.clock.now)
    assert tokens.verify(issued.token + "x") is None


def test_a_token_stops_at_expiry_revocation_or_deactivation(ws: AuthWorkspace) -> None:
    tokens = tokens_of(ws)
    expiring = tokens.create(ws.sam, "Expiring", TokenScope.WRITE, timedelta(days=1))
    revoked = tokens.create(ws.sam, "Revoked", TokenScope.WRITE)
    lasting = tokens.create(ws.sam, "Lasting", TokenScope.WRITE)
    assert tokens.revoke(revoked.record.id) and not tokens.revoke(revoked.record.id)
    ws.clock.advance(timedelta(days=2))
    assert tokens.verify(expiring.token) is None
    assert tokens.verify(revoked.token) is None
    assert tokens.verify(lasting.token) is not None
    ws.update_person(ws.sam, active=False)
    assert tokens.verify(lasting.token) is None


def test_only_active_members_get_tokens_and_names_and_expiry_are_bounded(ws: AuthWorkspace) -> None:
    tokens = tokens_of(ws)
    with pytest.raises(TokenError):
        tokens.create("P-99", "Nobody", TokenScope.READ)
    with pytest.raises(TokenError):
        tokens.create(ws.sam, "  ", TokenScope.READ)
    with pytest.raises(TokenError):
        tokens.create(ws.sam, "Forever", TokenScope.READ, timedelta(days=4000))


def test_a_new_token_expires_in_ninety_days_unless_told_otherwise(ws: AuthWorkspace) -> None:
    """Issue #199: a token always expires."""
    tokens = tokens_of(ws)
    issued = tokens.create(ws.sam, "Default", TokenScope.READ)
    assert issued.record.expires_at == stamp(ws.clock.now + timedelta(days=90))
    ws.clock.advance(timedelta(days=89))
    assert tokens.verify(issued.token) is not None
    ws.clock.advance(timedelta(days=1))
    assert tokens.verify(issued.token) is None


def test_a_token_issued_without_expiry_before_the_change_keeps_working(ws: AuthWorkspace) -> None:
    """Live connections must not drop when the new rule ships: the old row is left as it is."""
    tokens = tokens_of(ws)
    issued = tokens.create(ws.sam, "Older laptop", TokenScope.WRITE)
    ws.conn.execute(
        "UPDATE personal_tokens SET expires_at = NULL WHERE id = ?", (issued.record.id,)
    )
    ws.clock.advance(timedelta(days=1000))
    assert tokens.verify(issued.token) is not None
    assert [t.expires_at for t in tokens.listed()] == [None]


def test_housekeeping_removes_revoked_and_expired_tokens(ws: AuthWorkspace) -> None:
    tokens = tokens_of(ws)
    tokens.create(ws.sam, "Expiring", TokenScope.READ, timedelta(days=1))
    tokens.revoke(tokens.create(ws.sam, "Revoked", TokenScope.READ).record.id)
    live = tokens.create(ws.sam, "Live", TokenScope.READ)
    ws.clock.advance(timedelta(days=2))
    now = ws.clock.now
    assert (
        prune_auth_rows(ws.conn, idle_before=stamp(now - timedelta(days=14)), now=stamp(now)) == 2
    )
    assert [t.name for t in tokens.listed()] == ["Live"]
    assert tokens.verify(live.token) is not None


# -- the CLI ---------------------------------------------------------------------------------------

_TOKEN_LINE = re.compile(rf"^{TOKEN_PREFIX}[A-Za-z0-9_-]+$", re.MULTILINE)


def test_token_create_list_and_revoke_through_the_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == 0
    capsys.readouterr()
    args = ["--data", str(data), "token"]
    create = ["create", "alex@example.com", "--name", "Claude Code test", "--scope", "write"]
    assert cli.main([*args, *create]) == 0
    out = capsys.readouterr().out
    shown = _TOKEN_LINE.search(out)
    assert shown is not None and "https://atrium.example.com/mcp" in out
    assert cli.main([*args, "list"]) == 0
    listed = capsys.readouterr().out
    assert "Claude Code test" in listed and shown[0] not in listed
    assert cli.main([*args, "revoke", "1"]) == 0
    assert cli.main([*args, "revoke", "1"]) == 1  # already revoked
    assembled = assemble(DataFolder(data))
    try:
        assert assembled.tokens.verify(shown[0]) is None
    finally:
        assembled.service.conn.close()


def test_token_create_refuses_no_expiry_and_says_what_to_give(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == 0
    capsys.readouterr()
    create = ["create", "alex@example.com", "--name", "Forever", "--scope", "read", "--no-expiry"]
    assert cli.main(["--data", str(data), "token", *create]) == 1
    err = capsys.readouterr().err
    assert "always expires" in err and "--expires-in-days" in err
    assembled = assemble(DataFolder(data))
    try:
        assert assembled.tokens.listed() == []
    finally:
        assembled.service.conn.close()


def test_token_create_refuses_an_unknown_member(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == 0
    create = ["create", "nobody@example.com", "--name", "X", "--scope", "read"]
    assert cli.main(["--data", str(data), "token", *create]) == 1
    assert "no team member" in capsys.readouterr().err


def test_a_token_id_is_never_reused_after_pruning(ws: AuthWorkspace) -> None:
    tokens = tokens_of(ws)
    first = tokens.create(ws.sam, "Old laptop", TokenScope.WRITE).record.id
    tokens.revoke(first)
    now = ws.clock.now
    prune_auth_rows(ws.conn, idle_before=stamp(now - timedelta(days=14)), now=stamp(now))
    assert tokens.listed() == []
    second = tokens.create(ws.sam, "New laptop", TokenScope.WRITE)
    assert second.record.id > first  # a stale `token revoke <n>` hits nothing
    assert not tokens.revoke(first)
    assert tokens.verify(second.token) is not None


REUSABLE_IDS_VERSION = 7  # the last schema whose `personal_tokens.id` could be handed out again
SEARCH_SUMMARY_MIGRATION = "0013_search_summary.sql"


def test_a_data_folder_from_before_keeps_its_tokens_and_stops_reusing_ids(tmp_path: Path) -> None:
    older = tmp_path / "older-migrations"
    older.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql"))[:REUSABLE_IDS_VERSION]:
        shutil.copy(path, older)
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    try:
        migrate(conn, tmp_path / "backups", older)
        assert schema_version(conn) == REUSABLE_IDS_VERSION
        # Today's write function fills the search index's `summary` column (#108): give the old
        # database that index shape — migration 0013 makes the index again anyway.
        conn.executescript((MIGRATIONS_DIR / SEARCH_SUMMARY_MIGRATION).read_text(encoding="utf-8"))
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
        revoked = tokens.create(sam.target, "Revoked", TokenScope.READ)
        newest = tokens.create(sam.target, "Newest", TokenScope.READ, timedelta(days=30))
        tokens.revoke(revoked.record.id)

        result = migrate(conn, tmp_path / "backups")
        assert result.snapshot is not None and result.from_version == REUSABLE_IDS_VERSION

        listed = [(t.id, t.name, t.revoked_at is None) for t in tokens.listed()]
        assert listed == [
            (newest.record.id, "Newest", True),
            (revoked.record.id, "Revoked", False),
            (kept.record.id, "Kept", True),
        ]
        assert tokens.verify(kept.token) is not None and tokens.verify(newest.token) is not None
        assert tokens.verify(revoked.token) is None
        tokens.revoke(newest.record.id)
        prune_auth_rows(conn, idle_before=stamp(clock.now), now=stamp(clock.now))
        after = tokens.create(sam.target, "After", TokenScope.READ)
        assert after.record.id > newest.record.id
    finally:
        conn.close()
