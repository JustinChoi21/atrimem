"""A member who leaves loses every credential for good, and a reset link ends the old password's
connections (ADR-006 ③ ⑥ · Amendment 2026-12-13 · 2026-12-12 internal security audit C5).

Deactivating or retracting a member (Undo does not reverse member changes) revokes their sessions,
open links, personal tokens, OAuth connections and unused OAuth codes in the same commit, so
turning the member back on brings none of them back. Synthetic data only."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from auth_samples import SAM_EMAIL, AuthWorkspace, auth_workspace, synthetic_password

from atrium.app.wiring import build_tokens
from atrium.core.auth.store import stamp
from atrium.core.contracts.records import Command, TokenScope, Via

pytestmark = pytest.mark.integration
IP = "203.0.113.7"  # documentation range
CLIENT = "synthetic-client"


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[AuthWorkspace]:
    yield from auth_workspace(tmp_path)


def _credentials(ws: AuthWorkspace, person_id: str) -> dict[str, str]:
    """A session, an open reset link, a personal token, an OAuth grant and an unused OAuth code."""
    ws.set_password(person_id, synthetic_password())
    email = SAM_EMAIL if person_id == ws.sam else "dana@example.com"
    session = ws.accounts.sign_in(email, synthetic_password(), IP).token
    assert session is not None
    link = ws.accounts.issue_link(person_id, by=ws.dana).token
    token = build_tokens(ws.service, ws.clock).create(person_id, "Synthetic", TokenScope.WRITE)
    now = stamp(ws.clock())
    ws.conn.execute(
        "INSERT OR IGNORE INTO oauth_clients (client_id, client_name, metadata, created_at) "
        "VALUES (?, 'Synthetic', '{}', ?)",
        (CLIENT, now),
    )
    ws.conn.execute(
        "INSERT INTO oauth_grants (client_id, person_id, scope, created_at) "
        "VALUES (?, ?, 'read', ?)",
        (CLIENT, person_id, now),
    )
    ws.conn.execute(
        "INSERT INTO oauth_codes (code_hash, client_id, person_id, scope, detail, created_at, "
        "expires_at) VALUES (?, ?, ?, 'read', '{}', ?, ?)",
        (f"code-{person_id}", CLIENT, person_id, now, "9999-01-01T00:00:00Z"),
    )
    return {"session": session, "link": link, "token": token.token}


def _live(ws: AuthWorkspace, person_id: str) -> dict[str, int]:
    """How many of each credential of `person_id` are still unrevoked (codes: unused)."""
    queries = {
        "sessions": "SELECT count(*) FROM sessions WHERE person_id = ? AND revoked_at IS NULL",
        "links": "SELECT count(*) FROM invites WHERE person_id = ? AND used_at IS NULL "
        "AND revoked_at IS NULL",
        "tokens": "SELECT count(*) FROM personal_tokens WHERE person_id = ? AND revoked_at IS NULL",
        "grants": "SELECT count(*) FROM oauth_grants WHERE person_id = ? AND revoked_at IS NULL",
        "codes": "SELECT count(*) FROM oauth_codes WHERE person_id = ? AND used_at IS NULL",
    }
    return {
        name: int(ws.conn.execute(sql, (person_id,)).fetchone()[0]) for name, sql in queries.items()
    }


NONE_LIVE = {"sessions": 0, "links": 0, "tokens": 0, "grants": 0, "codes": 0}
ALL_LIVE = {"sessions": 1, "links": 1, "tokens": 1, "grants": 1, "codes": 1}


def _nothing_works(ws: AuthWorkspace, made: dict[str, str]) -> None:
    assert ws.accounts.session_member(made["session"]) is None
    assert ws.accounts.open_link(made["link"]) is None
    assert build_tokens(ws.service, ws.clock).verify(made["token"]) is None


def test_deactivation_revokes_everything_and_reactivation_brings_nothing_back(
    ws: AuthWorkspace,
) -> None:
    made = _credentials(ws, ws.sam)
    assert _live(ws, ws.sam) == ALL_LIVE
    ws.update_person(ws.sam, active=False)
    assert _live(ws, ws.sam) == NONE_LIVE
    ws.update_person(ws.sam, active=True)
    assert _live(ws, ws.sam) == NONE_LIVE
    _nothing_works(ws, made)


def test_retraction_and_restore_do_the_same(ws: AuthWorkspace) -> None:
    made = _credentials(ws, ws.sam)
    for action, args in (("person.retract", {"reason": "Synthetic"}), ("person.restore", {})):
        ws.service.apply(
            Command(
                cmd=f"{action}-sam",
                action=action,
                actor=ws.dana,
                via=Via.WEB,
                target=ws.sam,
                args=args,
            )
        )
    assert _live(ws, ws.sam) == NONE_LIVE
    _nothing_works(ws, made)


def test_other_members_and_other_edits_keep_their_credentials(ws: AuthWorkspace) -> None:
    _credentials(ws, ws.dana)
    _credentials(ws, ws.sam)
    ws.update_person(ws.sam, name="Sam Renamed")
    assert _live(ws, ws.sam) == ALL_LIVE
    ws.update_person(ws.sam, active=False)
    assert _live(ws, ws.dana) == ALL_LIVE


def test_a_reset_link_ends_the_old_passwords_tokens_and_connections(ws: AuthWorkspace) -> None:
    made = _credentials(ws, ws.sam)
    reset = ws.accounts.issue_link(ws.sam, by=ws.dana)
    assert ws.accounts.redeem_link(reset.token, synthetic_password("b")) is not None
    assert _live(ws, ws.sam) == NONE_LIVE
    assert build_tokens(ws.service, ws.clock).verify(made["token"]) is None


def test_a_voluntary_password_change_keeps_tokens_and_connections(ws: AuthWorkspace) -> None:
    _credentials(ws, ws.sam)
    ws.accounts.change_password(ws.sam, synthetic_password(), synthetic_password("b"))
    assert _live(ws, ws.sam) == {**ALL_LIVE, "sessions": 0, "links": 0}
