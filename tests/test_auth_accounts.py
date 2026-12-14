"""Sign-in, sessions and one-time links (ADR-006 ①③ · REQ-009 · REQ-081)."""

import asyncio
import threading
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from auth_samples import DANA_EMAIL, SAM_EMAIL, AuthWorkspace, auth_workspace, synthetic_password

from atrium.app.wiring import build_accounts
from atrium.core.auth import PasswordError, Purpose, SignInOutcome
from atrium.core.auth.accounts import MAX_EMAIL_LENGTH, MAX_PARALLEL_PASSWORD_CHECKS
from atrium.core.auth.passwords import verify_password
from atrium.core.auth.store import stamp
from atrium.core.auth.tokens import token_hash
from atrium.core.contracts.records import Command, Via
from atrium.core.store.housekeeping import prune_auth_rows

pytestmark = pytest.mark.integration
IP = "203.0.113.7"  # documentation range


@pytest.fixture
def ws(tmp_path: Path) -> Iterator[AuthWorkspace]:
    yield from auth_workspace(tmp_path)


def _signed_in(ws: AuthWorkspace, email: str = SAM_EMAIL, tag: str = "a") -> str:
    result = ws.accounts.sign_in(email, synthetic_password(tag), IP)
    assert result.outcome is SignInOutcome.OK and result.token is not None
    return result.token


# -- sign in -------------------------------------------------------------------------------------


def test_a_member_signs_in_with_email_in_any_case(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    result = ws.accounts.sign_in("  Sam@Example.com ", synthetic_password(), IP)
    assert result.outcome is SignInOutcome.OK
    assert result.member is not None and result.member.id == ws.sam


@pytest.mark.parametrize(
    ("email", "tag"),
    [(SAM_EMAIL, "wrong"), ("nobody@example.com", "a"), (DANA_EMAIL, "a")],
    ids=["wrong-password", "unknown-email", "no-password-yet"],
)
def test_every_refusal_is_the_same_answer(ws: AuthWorkspace, email: str, tag: str) -> None:
    ws.set_password(ws.sam, synthetic_password())
    result = ws.accounts.sign_in(email, synthetic_password(tag), IP)
    assert result.outcome is SignInOutcome.WRONG
    assert result.member is None and result.token is None


def test_a_contact_has_no_account(ws: AuthWorkspace) -> None:
    ws.service.apply(
        Command(
            cmd="contact-1",
            action="person.create",
            actor=ws.dana,
            via=Via.WEB,
            args={"name": "Casey Contact", "kind": "contact", "email": "casey@example.com"},
        )
    )
    assert ws.accounts.members.by_email("casey@example.com") is None


def test_the_password_is_stored_as_scrypt_only(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    stored = ws.conn.execute("SELECT password_hash FROM credentials").fetchone()[0]
    assert stored.startswith("scrypt$16384$8$1$")
    dump = "\n".join(ws.conn.iterdump())
    assert synthetic_password() not in dump


# -- attempt limit -------------------------------------------------------------------------------


def test_five_failures_lock_the_email_for_ten_minutes_for_the_failing_ip(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    for _ in range(5):
        assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password("x"), IP).outcome == "wrong"
    blocked = ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), IP)
    assert blocked.outcome is SignInOutcome.LIMITED and blocked.token is None
    ws.clock.advance(timedelta(minutes=10))
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), IP).outcome is SignInOutcome.OK


def test_a_locked_email_still_lets_the_owner_in_from_an_ip_without_failures(
    ws: AuthWorkspace,
) -> None:
    """Someone else's guesses must not lock the member out (issue #32)."""
    ws.set_password(ws.sam, synthetic_password())
    for n in range(5):  # spread over five addresses, so no IP is over its own limit
        ws.accounts.sign_in(SAM_EMAIL, synthetic_password("x"), f"203.0.113.{10 + n}")
    owner = ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), "198.51.100.1")
    assert owner.outcome is SignInOutcome.OK and owner.token is not None


def test_a_locked_email_refuses_every_ip_that_has_failed_recently(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    for n in range(5):
        ws.accounts.sign_in(SAM_EMAIL, synthetic_password("x"), f"203.0.113.{10 + n}")
    for n in range(5):  # even the right password, from any address that guessed
        right = ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), f"203.0.113.{10 + n}")
        assert right.outcome is SignInOutcome.LIMITED


def test_a_fresh_ip_gets_one_guess_at_a_locked_email(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    for _ in range(5):
        ws.accounts.sign_in(SAM_EMAIL, synthetic_password("x"), IP)
    fresh = "198.51.100.1"
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password("y"), fresh).outcome == "wrong"
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), fresh).outcome == "limited"


def test_a_locked_email_stays_locked_when_the_address_is_unknown(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    for _ in range(5):
        ws.accounts.sign_in(SAM_EMAIL, synthetic_password("x"), IP)
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), None).outcome == "limited"


def test_failure_records_older_than_the_window_are_swept(ws: AuthWorkspace) -> None:
    limiter = ws.accounts.limiter
    for n in range(50):  # one failure each: no key is ever looked at again
        ws.accounts.sign_in(f"guess{n}@example.com", synthetic_password(), f"203.0.113.{n}")
    assert limiter.tracked() == 150  # each email and IP for 10 minutes, each email for an hour
    ws.clock.advance(timedelta(minutes=61))
    ws.accounts.sign_in("late@example.com", synthetic_password(), "198.51.100.9")
    assert limiter.tracked() == 3  # only the newest email (twice) and IP


# -- account lock (issue #199) -------------------------------------------------------------------

ACCOUNT_LIMIT = 10  # failures per account in an hour


def _guess_from_fresh_addresses(ws: AuthWorkspace, count: int = ACCOUNT_LIMIT) -> None:
    """Wrong passwords for Sam, each from an address that has not failed before."""
    for n in range(count):
        outcome = ws.accounts.sign_in(SAM_EMAIL, synthetic_password("x"), f"203.0.113.{100 + n}")
        assert outcome.outcome is SignInOutcome.WRONG  # every guess was checked


def test_ten_failures_in_an_hour_lock_the_account_for_every_fresh_address(
    ws: AuthWorkspace,
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _guess_from_fresh_addresses(ws)
    blocked = ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), "198.51.100.1")
    assert blocked.outcome is SignInOutcome.LIMITED and blocked.token is None
    ws.clock.advance(timedelta(hours=1))
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), "198.51.100.1").outcome == "ok"


def test_below_ten_failures_a_fresh_address_still_gets_a_check(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _guess_from_fresh_addresses(ws, ACCOUNT_LIMIT - 1)
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), "198.51.100.1").outcome == "ok"


def test_the_account_lock_does_not_hold_a_browser_that_signed_in_before(
    ws: AuthWorkspace,
) -> None:
    """The guesser cannot shut the owner out: a known device is let through."""
    ws.set_password(ws.sam, synthetic_password())
    _guess_from_fresh_addresses(ws)
    owner = ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), "198.51.100.1", known_device=True)
    assert owner.outcome is SignInOutcome.OK and owner.token is not None


def test_a_known_device_still_meets_the_per_ip_limit(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    for n in range(5):
        ws.accounts.sign_in(f"guess{n}@example.com", synthetic_password(), IP)
    known = ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), IP, known_device=True)
    assert known.outcome is SignInOutcome.LIMITED


def test_refused_attempts_do_not_stretch_the_account_lock(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    _guess_from_fresh_addresses(ws)
    ws.clock.advance(timedelta(minutes=30))
    for n in range(20):  # the guesser keeps going; nothing is checked, nothing counts
        late = ws.accounts.sign_in(SAM_EMAIL, synthetic_password("y"), f"192.0.2.{n}")
        assert late.outcome is SignInOutcome.LIMITED
    ws.clock.advance(timedelta(minutes=30))
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), "198.51.100.1").outcome == "ok"


def test_the_account_lock_is_per_email(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    ws.set_password(ws.dana, synthetic_password("d"))
    _guess_from_fresh_addresses(ws)
    other = ws.accounts.sign_in(DANA_EMAIL, synthetic_password("d"), "198.51.100.1")
    assert other.outcome is SignInOutcome.OK


def test_the_async_sign_in_checks_the_password_off_the_event_loop(
    ws: AuthWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    threads: list[int] = []

    def recording(password: str, stored: str) -> bool:
        threads.append(threading.get_ident())
        return verify_password(password, stored)

    monkeypatch.setattr("atrium.core.auth.accounts.verify_password", recording)

    async def run() -> tuple[SignInOutcome, int]:
        result = await ws.accounts.sign_in_async(SAM_EMAIL, synthetic_password(), IP)
        return result.outcome, threading.get_ident()

    outcome, loop_thread = asyncio.run(run())
    assert outcome is SignInOutcome.OK
    assert threads and all(t != loop_thread for t in threads)


def test_an_email_past_254_characters_is_refused_without_a_check_or_a_limiter_key(
    ws: AuthWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-12 internal security audit C9: no scrypt check and no rate-limit key for it."""
    checks: list[str] = []
    keys: list[str] = []
    real_keys = ws.accounts.limiter.keys

    def checking(password: str, stored: str) -> bool:
        checks.append(password)
        return False

    def keying(email: str, ip: str | None) -> list[str]:
        keys.append(email)
        return real_keys(email, ip)

    monkeypatch.setattr("atrium.core.auth.accounts.verify_password", checking)
    monkeypatch.setattr(ws.accounts.limiter, "keys", keying)
    long_email = "a" * (MAX_EMAIL_LENGTH - len("@example.com") + 1) + "@example.com"
    assert len(long_email) == MAX_EMAIL_LENGTH + 1
    assert ws.accounts.sign_in(long_email, "x", IP).outcome is SignInOutcome.WRONG
    outcome = asyncio.run(ws.accounts.sign_in_async(long_email, "x", IP)).outcome
    assert outcome is SignInOutcome.WRONG
    assert checks == [] and keys == []


def test_parallel_sign_ins_run_at_most_the_cap_of_password_checks_at_once(
    ws: AuthWorkspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    running = 0
    most = 0
    guard = threading.Lock()

    def slow(password: str, stored: str) -> bool:
        nonlocal running, most
        with guard:
            running += 1
            most = max(most, running)
        threading.Event().wait(0.05)
        with guard:
            running -= 1
        return False

    monkeypatch.setattr("atrium.core.auth.accounts.verify_password", slow)

    async def run() -> None:
        tries = [
            ws.accounts.sign_in_async(f"user{n}@example.com", "wrong", f"203.0.113.{n}")
            for n in range(MAX_PARALLEL_PASSWORD_CHECKS * 4)
        ]
        await asyncio.gather(*tries)

    asyncio.run(run())
    assert most == MAX_PARALLEL_PASSWORD_CHECKS


def test_five_failures_from_one_ip_lock_that_ip_for_every_email(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    for n in range(5):
        ws.accounts.sign_in(f"guess{n}@example.com", synthetic_password(), IP)
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), IP).outcome == "limited"
    other_ip = ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), "198.51.100.1")
    assert other_ip.outcome is SignInOutcome.OK


def test_successful_sign_ins_do_not_count(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    for _ in range(8):
        _signed_in(ws)


# -- sessions ------------------------------------------------------------------------------------


def test_the_session_is_stored_as_a_sha256_of_the_cookie(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    token = _signed_in(ws)
    stored = ws.conn.execute("SELECT token_hash FROM sessions").fetchone()[0]
    assert stored == token_hash(token) and token not in "\n".join(ws.conn.iterdump())
    member = ws.accounts.session_member(token)
    assert member is not None and member.id == ws.sam


def test_a_session_expires_after_fourteen_idle_days(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    token = _signed_in(ws)
    ws.clock.advance(timedelta(days=13))
    assert ws.accounts.session_member(token) is not None  # use restarts the idle clock
    ws.clock.advance(timedelta(days=13))
    assert ws.accounts.session_member(token) is not None
    ws.clock.advance(timedelta(days=14))
    assert ws.accounts.session_member(token) is None


def test_a_session_ends_thirty_days_after_sign_in_however_much_it_is_used(
    ws: AuthWorkspace,
) -> None:
    ws.set_password(ws.sam, synthetic_password())
    token = _signed_in(ws)
    for _ in range(2):
        ws.clock.advance(timedelta(days=13))
        assert ws.accounts.session_member(token) is not None  # never idle
    ws.clock.advance(timedelta(days=3, hours=23))
    assert ws.accounts.session_member(token) is not None  # 29 days 23 hours
    ws.clock.advance(timedelta(hours=1))
    assert ws.accounts.session_member(token) is None


def test_the_session_lifetime_follows_the_setting(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    accounts = build_accounts(ws.service, ws.clock, timedelta(days=2))
    token = accounts.sign_in(SAM_EMAIL, synthetic_password(), IP).token
    assert token is not None
    ws.clock.advance(timedelta(days=1))
    assert accounts.session_member(token) is not None
    ws.clock.advance(timedelta(days=1))
    assert accounts.session_member(token) is None


def test_signing_out_ends_only_that_session(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    first, second = _signed_in(ws), _signed_in(ws)
    ws.accounts.sign_out(first)
    assert ws.accounts.session_member(first) is None
    assert ws.accounts.session_member(second) is not None


def test_an_unknown_cookie_is_no_session(ws: AuthWorkspace) -> None:
    assert ws.accounts.session_member("not-a-session") is None


def test_changing_the_password_ends_every_session(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    sessions = [_signed_in(ws), _signed_in(ws)]
    with pytest.raises(PasswordError) as refused:
        ws.accounts.change_password(ws.sam, synthetic_password("wrong"), synthetic_password("b"))
    assert refused.value.code == "wrong_current"
    assert all(ws.accounts.session_member(t) is not None for t in sessions)
    ws.accounts.change_password(ws.sam, synthetic_password(), synthetic_password("b"))
    assert all(ws.accounts.session_member(t) is None for t in sessions)
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), IP).outcome == "wrong"
    _signed_in(ws, tag="b")


# -- inactive members ----------------------------------------------------------------------------


def test_a_deactivated_member_is_refused_everywhere(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    token = _signed_in(ws)
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    ws.update_person(ws.sam, active=False)
    assert ws.accounts.session_member(token) is None
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), IP).outcome == "wrong"
    assert ws.accounts.open_link(link.token) is None
    with pytest.raises(ValueError, match="not an active"):
        ws.accounts.issue_link(ws.sam, by=ws.dana)


def test_a_retracted_member_is_refused(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    token = _signed_in(ws)
    ws.service.apply(
        Command(
            cmd="retract-sam",
            action="person.retract",
            actor=ws.dana,
            via=Via.WEB,
            target=ws.sam,
            args={"reason": "Synthetic test"},
        )
    )
    assert ws.accounts.session_member(token) is None
    assert ws.accounts.sign_in(SAM_EMAIL, synthetic_password(), IP).outcome == "wrong"


# -- one-time links ------------------------------------------------------------------------------


def test_the_first_link_is_an_invite_and_later_ones_are_resets(ws: AuthWorkspace) -> None:
    first = ws.accounts.issue_link(ws.sam, by=ws.dana)
    assert first.purpose is Purpose.INVITE
    assert first.expires_at == stamp(ws.clock.now + timedelta(hours=72))
    assert ws.accounts.redeem_link(first.token, synthetic_password()) is not None
    assert ws.accounts.issue_link(ws.sam, by=ws.dana).purpose is Purpose.RESET


def test_a_link_works_once(ws: AuthWorkspace) -> None:
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    assert ws.accounts.redeem_link(link.token, synthetic_password()) is not None
    assert ws.accounts.open_link(link.token) is None
    assert ws.accounts.redeem_link(link.token, synthetic_password("b")) is None
    _signed_in(ws)  # the first password stands


def test_a_link_expires_after_seventy_two_hours(ws: AuthWorkspace) -> None:
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    ws.clock.advance(timedelta(hours=71, minutes=59))
    assert ws.accounts.open_link(link.token) is not None
    ws.clock.advance(timedelta(minutes=1))
    assert ws.accounts.open_link(link.token) is None
    assert ws.accounts.redeem_link(link.token, synthetic_password()) is None


def test_a_newer_link_replaces_the_older_one(ws: AuthWorkspace) -> None:
    older = ws.accounts.issue_link(ws.sam, by=ws.dana)
    newer = ws.accounts.issue_link(ws.sam, by=ws.dana)
    assert ws.accounts.open_link(older.token) is None
    opened = ws.accounts.open_link(newer.token)
    assert opened is not None and opened.member.name == "Sam Example"


def test_a_link_is_stored_as_a_hash(ws: AuthWorkspace) -> None:
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    row = ws.conn.execute("SELECT token_hash, created_by FROM invites").fetchone()
    assert row == (token_hash(link.token), ws.dana)


def test_a_reset_link_ends_every_session(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    token = _signed_in(ws)
    reset = ws.accounts.issue_link(ws.sam, by=ws.dana)
    assert ws.accounts.redeem_link(reset.token, synthetic_password("b")) is not None
    assert ws.accounts.session_member(token) is None
    _signed_in(ws, tag="b")


def test_a_weak_password_leaves_the_link_usable(ws: AuthWorkspace) -> None:
    link = ws.accounts.issue_link(ws.sam, by=ws.dana)
    with pytest.raises(PasswordError) as refused:
        ws.accounts.redeem_link(link.token, "short")
    assert refused.value.code == "too_short"
    assert ws.accounts.open_link(link.token) is not None


# -- housekeeping --------------------------------------------------------------------------------


def test_housekeeping_removes_ended_sessions_and_links(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())  # one used link
    live, ended = _signed_in(ws), _signed_in(ws)
    ws.accounts.sign_out(ended)
    open_link = ws.accounts.issue_link(ws.dana, by=ws.dana)
    now = ws.clock.now
    removed = prune_auth_rows(ws.conn, idle_before=stamp(now - timedelta(days=14)), now=stamp(now))
    assert removed == 2
    assert ws.accounts.session_member(live) is not None
    assert ws.accounts.open_link(open_link.token) is not None


def test_housekeeping_removes_sessions_past_their_lifetime(ws: AuthWorkspace) -> None:
    ws.set_password(ws.sam, synthetic_password())
    old = _signed_in(ws)
    for _ in range(2):  # in use every ten days: never idle
        ws.clock.advance(timedelta(days=10))
        assert ws.accounts.session_member(old) is not None
    fresh = _signed_in(ws)
    ws.clock.advance(timedelta(days=11))
    now = ws.clock.now  # day 31: the first session is past 30 days, neither is idle
    removed = prune_auth_rows(
        ws.conn,
        idle_before=stamp(now - timedelta(days=14)),
        now=stamp(now),
        created_before=stamp(now - timedelta(days=30)),
    )
    assert removed == 2  # the old session and the used link
    assert ws.count("SELECT COUNT(*) FROM sessions") == 1
    assert ws.accounts.session_member(fresh) is not None
