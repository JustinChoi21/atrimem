"""`atrium user invite` · `user reset` — one-time links until the Users settings screen (I-14).

Atrium sends no mail (ADR-006 ①): the command prints the link and the admin passes it on. A new
member is created through the write function as the acting admin (`via=cli`), so the change log
shows who added them. The link is valid for 72 hours and once; a newer link replaces it.
"""

from dataclasses import dataclass
from uuid import uuid4

from atrium.app.wiring import Assembled
from atrium.core.auth import IssuedLink
from atrium.core.auth.accounts import normalize_email
from atrium.core.contracts.records import Command, Via

ADMIN = "admin"
ROLES = ("member", "admin")


class UserCommandError(ValueError):
    """The command cannot run as asked — the message says what to do instead."""


@dataclass(frozen=True, slots=True)
class LinkReport:
    person_id: str
    created_seq: int | None  # the commit that created the member, None for an existing one
    link: IssuedLink
    url: str


def _active_admins(assembled: Assembled) -> list[str]:
    admins = []
    for person_id in assembled.service.members():
        member = assembled.accounts.members.by_id(person_id)
        if member is not None and member.active and member.role == ADMIN:
            admins.append(member.id)
    return admins


def acting_admin(assembled: Assembled, by: str | None) -> str:
    """The admin the CLI acts as: `--by`, or the only active admin."""
    admins = _active_admins(assembled)
    if by is not None:
        if by not in admins:
            raise UserCommandError(f"--by {by} is not an active admin")
        return by
    if len(admins) != 1:
        found = ", ".join(admins) or "none"
        raise UserCommandError(f"choose the acting admin with --by (active admins: {found})")
    return admins[0]


def _link(assembled: Assembled, person_id: str, admin: str, created: int | None) -> LinkReport:
    link = assembled.accounts.issue_link(person_id, by=admin)
    base = assembled.console.settings.base_url.rstrip("/")
    return LinkReport(person_id, created, link, f"{base}/invite/{link.token}")


def invite(
    assembled: Assembled, email: str, name: str | None, role: str, by: str | None
) -> LinkReport:
    """A link to set the first password — creating the member first when the email is new."""
    email = normalize_email(email)
    admin = acting_admin(assembled, by)
    existing = assembled.accounts.members.by_email(email)
    if existing is not None:
        if assembled.accounts.has_password(existing.id):
            raise UserCommandError(f"{existing.id} already has a password — use `user reset`")
        if not existing.active:
            raise UserCommandError(f"{existing.id} is not active")
        return _link(assembled, existing.id, admin, None)
    if not name:
        raise UserCommandError("a new member needs --name")
    applied = assembled.service.apply(
        Command(
            cmd=uuid4().hex,
            action="person.create",
            actor=admin,
            via=Via.CLI,
            args={"name": name, "kind": "member", "email": email, "role": role, "active": True},
        )
    )
    return _link(assembled, applied.target, admin, applied.seq)


def reset(assembled: Assembled, email: str, by: str | None) -> LinkReport:
    """A link to choose a new password; the member's sessions end when it is used."""
    admin = acting_admin(assembled, by)
    member = assembled.accounts.members.by_email(normalize_email(email))
    if member is None:
        raise UserCommandError("no team member has this email — use `user invite`")
    if not member.active:
        raise UserCommandError(f"{member.id} is not active")
    return _link(assembled, member.id, admin, None)


def report_lines(report: LinkReport) -> list[str]:
    lines = []
    if report.created_seq is not None:
        lines.append(f"created member {report.person_id} (commit #{report.created_seq})")
    lines += [
        f"{report.link.purpose.value} link for {report.person_id}, "
        f"valid once until {report.link.expires_at}:",
        report.url,
        "Atrium sends no email — pass this link on yourself. It is shown only now.",
    ]
    return lines
