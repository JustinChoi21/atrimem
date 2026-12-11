"""`atrium user invite` · `user reset` on a synthetic data folder (REQ-081 · ADR-006 ①)."""

import re
from pathlib import Path

import pytest
from auth_samples import synthetic_password

import atrium.cli.main as cli
from atrium.app.wiring import assemble
from atrium.core.auth import Purpose
from atrium.core.contracts.datafolder import DataFolder

pytestmark = pytest.mark.integration
NEW_EMAIL = "riley@example.com"
_LINK = re.compile(r"https://atrium\.example\.com/invite/(?P<token>[A-Za-z0-9_-]+)")


@pytest.fixture
def data(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    assert cli.main(["--data", str(folder), "init"]) == 0
    return folder


def _run(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), "user", *args])


def _token(out: str) -> str:
    found = _LINK.search(out)
    assert found is not None, out
    return found["token"]


def test_invite_creates_the_member_through_the_write_function_and_prints_a_link(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert _run(data, "invite", NEW_EMAIL, "--name", "Riley Example") == 0
    out = capsys.readouterr().out
    assert re.search(r"created member P-\d+ \(commit #\d+\)", out)
    assert "invite link for" in out and "sends no email" in out
    token = _token(out)
    assembled = assemble(DataFolder(data))
    try:
        member = assembled.accounts.members.by_email(NEW_EMAIL)
        assert member is not None and member.role == "member" and member.active
        actor, via = assembled.service.conn.execute(
            "SELECT actor, via FROM commits ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        assert (actor, via) == ("P-1", "cli")
        opened = assembled.accounts.open_link(token)
        assert opened is not None and opened.purpose is Purpose.INVITE
        assert assembled.accounts.redeem_link(token, synthetic_password()) is not None
        assert assembled.accounts.sign_in(NEW_EMAIL, synthetic_password(), None).outcome == "ok"
    finally:
        assembled.service.conn.close()


def test_invite_reissues_a_link_for_a_member_without_a_password(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(data, "invite", "Alex@Example.com") == 0
    out = capsys.readouterr().out
    assert "created member" not in out and "invite link for P-1" in out


def test_invite_refuses_a_member_who_has_a_password(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(data, "invite", "alex@example.com") == 0
    token = _token(capsys.readouterr().out)
    assembled = assemble(DataFolder(data))
    try:
        assembled.accounts.redeem_link(token, synthetic_password())
    finally:
        assembled.service.conn.close()
    assert _run(data, "invite", "alex@example.com") == cli.EXIT_FAILED
    assert "use `user reset`" in capsys.readouterr().err
    assert _run(data, "reset", "alex@example.com") == 0
    assert "reset link for P-1" in capsys.readouterr().out


def test_invite_of_a_new_email_needs_a_name(data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(data, "invite", NEW_EMAIL) == cli.EXIT_FAILED
    assert "needs --name" in capsys.readouterr().err


def test_reset_of_an_unknown_email_is_refused(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(data, "reset", NEW_EMAIL) == cli.EXIT_FAILED
    assert "no team member has this email" in capsys.readouterr().err


def test_by_must_name_an_active_admin(data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(data, "invite", NEW_EMAIL, "--name", "Riley Example", "--by", "P-9") == 1
    assert "--by P-9 is not an active admin" in capsys.readouterr().err
