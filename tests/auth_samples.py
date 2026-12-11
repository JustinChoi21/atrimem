"""Synthetic sign-in workspace (REQ-001): two members on a migrated database, a movable clock.

Every name, address and password here is synthetic; passwords are built at run time.
"""

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from atrium.app.wiring import build_accounts
from atrium.core.auth import Accounts
from atrium.core.contracts.records import Command, Via
from atrium.core.registry import load_registry
from atrium.core.service import BootstrapMember, Service, bootstrap_members
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import migrate

DANA_EMAIL = "dana@example.com"
SAM_EMAIL = "sam@example.com"
START = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def synthetic_password(tag: str = "a") -> str:
    """A password that is only ever made here, for tests."""
    return f"synthetic-{tag}-" + "x" * 12


class Clock:
    def __init__(self, start: datetime = START) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


@dataclass
class AuthWorkspace:
    conn: sqlite3.Connection
    service: Service
    accounts: Accounts
    clock: Clock
    dana: str  # admin
    sam: str  # member

    def set_password(self, person_id: str, password: str) -> None:
        link = self.accounts.issue_link(person_id, by=self.dana)
        assert self.accounts.redeem_link(link.token, password) is not None

    def update_person(self, person_id: str, **args: object) -> None:
        self.service.apply(
            Command(
                cmd=f"test-{person_id}-{sorted(args)}-{self.clock.now.isoformat()}",
                action="person.update",
                actor=self.dana,
                via=Via.WEB,
                target=person_id,
                args=args,  # type: ignore[arg-type]
            )
        )

    def count(self, sql: str) -> int:
        return int(self.conn.execute(sql).fetchone()[0])


def auth_workspace(tmp_path: Path) -> Iterator[AuthWorkspace]:
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    migrate(conn, tmp_path / "backups")
    service = Service(conn, load_registry(), ["person"])
    dana, sam = bootstrap_members(
        service,
        [
            BootstrapMember("Dana Example", DANA_EMAIL, "admin"),
            BootstrapMember("Sam Example", SAM_EMAIL, "member"),
        ],
    )
    clock = Clock()
    yield AuthWorkspace(
        conn, service, build_accounts(service, clock), clock, dana.target, sam.target
    )
    conn.close()
