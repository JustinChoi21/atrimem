"""First members from the config's `[[bootstrap.users]]` — through the write function (§8).

`atrium init` calls this once the schema is ready. It does nothing when any member exists, so a
second `init` never adds people again; afterwards members are database data. The first admin
creates itself (actor = its own new id, via `system`) — the one write without an existing actor;
every other bootstrap member is created by that admin. Each member is one commit, so the change log
shows who was added at install time.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from atrium.core.contracts.records import Command, Via
from atrium.core.service.service import Applied, Service

ADMIN = "admin"
BOOTSTRAP_CMD_PREFIX = "bootstrap:"


@dataclass(frozen=True, slots=True)
class BootstrapMember:
    name: str
    email: str
    role: str  # admin | member


class BootstrapError(ValueError):
    """The bootstrap list cannot produce a first admin."""


def _command(member: BootstrapMember, actor: str) -> Command:
    return Command(
        cmd=f"{BOOTSTRAP_CMD_PREFIX}{member.email}",
        action="person.create",
        actor=actor,
        via=Via.SYSTEM,
        args={
            "name": member.name,
            "kind": "member",
            "email": member.email,
            "role": member.role,
            "active": True,
        },
    )


def bootstrap_members(service: Service, members: Sequence[BootstrapMember]) -> list[Applied]:
    """Create the bootstrap members unless the workspace already has members."""
    if not members or service.members():
        return []
    ordered = sorted(members, key=lambda m: m.role != ADMIN)  # admins first, order kept
    if ordered[0].role != ADMIN:
        raise BootstrapError("bootstrap.users needs at least one admin")
    first = service.apply(_command(ordered[0], service.next_id("person")))
    return [first, *(service.apply(_command(m, first.target)) for m in ordered[1:])]
