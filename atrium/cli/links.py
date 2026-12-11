"""`atrium links backfill-mentions` — draw every page's `mentions` from its body once (#66).

Body writes keep `mentions` in step on their own; this fills pages written before the relation
existed, and pages that name an object created after them. It runs `page.fill_mentions` through the
write function as the acting admin (`--by`, or the only active admin — as `atrium user`) with
`via=system`: one commit with a `page.mentions_filled` event per page that changed. Running it again
changes nothing and leaves no commit (`nothing to fill`).
"""

import json
from dataclasses import dataclass
from uuid import uuid4

import atrium.cli.users as users
from atrium.app.wiring import Assembled
from atrium.core.contracts.records import Command, Via
from atrium.core.service import RejectCode, Rejected
from atrium.core.store.changelog import get_commit

FILL_ACTION = "page.fill_mentions"


@dataclass(frozen=True, slots=True)
class Filled:
    seq: int | None  # None: every page already in step
    pages: int = 0
    added: int = 0
    removed: int = 0


def backfill_mentions(assembled: Assembled, by: str | None) -> Filled:
    """Run `page.fill_mentions` once; what it changed."""
    admin = users.acting_admin(assembled, by)
    command = Command(cmd=uuid4().hex, action=FILL_ACTION, actor=admin, via=Via.SYSTEM)
    try:
        seq = assembled.service.apply(command).seq
    except Rejected as refused:
        if refused.code is not RejectCode.NO_CHANGE:
            raise
        return Filled(None)
    commit = get_commit(assembled.service.conn, seq)
    args = {} if commit is None else json.loads(commit.summary).get("args", {})
    return Filled(seq, int(args["count"]), int(args["added"]), int(args["removed"]))


def report_lines(filled: Filled) -> list[str]:
    if filled.seq is None:
        return ["nothing to fill: every page's mentions match its body"]
    return [
        f"filled the mentions of {filled.pages} page(s): {filled.added} added, "
        f"{filled.removed} removed (commit #{filled.seq})"
    ]
