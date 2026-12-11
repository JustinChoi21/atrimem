"""Bootstrap members → commits (ARCHITECTURE §8): `atrium init` adds the config's members once."""

import sqlite3
from pathlib import Path

import pytest
from service_samples import BOOTSTRAP, command, make_service

import atrium.cli.main as cli
from atrium.core.contracts.records import Via
from atrium.core.service import (
    BootstrapError,
    BootstrapMember,
    RejectCode,
    Rejected,
    bootstrap_members,
)

pytestmark = pytest.mark.integration


def test_first_admin_creates_itself_and_then_adds_the_others(tmp_path: Path) -> None:
    service = make_service(tmp_path, bootstrap=False)
    members = (BootstrapMember("Bo Member", "bo@example.com", "member"), *BOOTSTRAP[:1])
    applied = bootstrap_members(service, members)
    assert [a.target for a in applied] == ["P-1", "P-2"]
    rows = service.conn.execute(
        "SELECT c.actor, c.via, c.action, p.name, p.role FROM commits c "
        "JOIN commit_events e ON e.seq = c.seq JOIN persons p ON p.id = e.target ORDER BY c.seq"
    ).fetchall()
    assert rows == [
        ("P-1", "system", "person.create", "Alex Admin", "admin"),
        ("P-1", "system", "person.create", "Bo Member", "member"),
    ]


def test_bootstrap_does_nothing_once_members_exist(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    assert bootstrap_members(service, BOOTSTRAP) == []
    assert service.conn.execute("SELECT count(*) FROM commits").fetchone()[0] == 2


def test_bootstrap_needs_an_admin(tmp_path: Path) -> None:
    service = make_service(tmp_path, bootstrap=False)
    with pytest.raises(BootstrapError):
        bootstrap_members(service, [BootstrapMember("Bo Member", "bo@example.com", "member")])


@pytest.mark.parametrize(
    ("via", "role"),
    [(Via.WEB, "admin"), (Via.MCP, "admin"), (Via.SYSTEM, "member")],
)
def test_self_creation_is_only_for_the_first_admin_through_system(
    tmp_path: Path, via: Via, role: str
) -> None:
    service = make_service(tmp_path, bootstrap=False)
    with pytest.raises(Rejected) as caught:
        service.apply(
            command(
                "person.create",
                actor="P-1",
                via=via,
                name="Zed",
                kind="member",
                email="zed@example.com",
                role=role,
                active=True,
            )
        )
    assert caught.value.code in {RejectCode.UNKNOWN_ACTOR, RejectCode.HUMAN_ONLY}


def test_self_creation_is_refused_once_a_member_exists(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    with pytest.raises(Rejected) as caught:
        service.apply(
            command(
                "person.create",
                actor="P-3",
                via=Via.SYSTEM,
                name="Zed",
                kind="member",
                email="zed@example.com",
                role="admin",
                active=True,
            )
        )
    assert caught.value.code is RejectCode.UNKNOWN_ACTOR


def test_atrium_init_creates_bootstrap_members_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == cli.EXIT_OK
    assert "created member P-1 (commit #1)" in capsys.readouterr().out
    assert cli.main(["--data", str(data), "init"]) == cli.EXIT_OK
    assert "created member" not in capsys.readouterr().out
    conn = sqlite3.connect(data / "atrium.sqlite")
    try:
        assert conn.execute("SELECT id, email, role FROM persons").fetchall() == [
            ("P-1", "alex@example.com", "admin")
        ]
        assert conn.execute("SELECT count(*) FROM commits").fetchone()[0] == 1
    finally:
        conn.close()
