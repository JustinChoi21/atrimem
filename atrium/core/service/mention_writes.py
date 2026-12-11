"""`page.fill_mentions` — draw every page's `mentions` from its body once (#66).

Every body write keeps `mentions` equal to the body in its own transaction (`mirror_links` ·
`mirror_text` in atrium/core/service/context.py). Pages written before the relation existed, and
pages that name an object created after them, are brought in step by this action: `atrium links
backfill-mentions` runs it as the acting admin (`via=system`). It goes over every page, retracted
ones included (their rows wait for a restore; reads hide them), and leaves one commit with a
`page.mentions_filled` event per page whose rows changed — `before`/`after` are the page's mention
targets. Nothing to change is `no_change` and no commit, so running it again gives the same rows.
It is human-grade and admin-only, and an undo refuses it (`not_undoable`).
"""

from collections.abc import Mapping
from dataclasses import dataclass

from atrium.core.contracts.records import JsonValue
from atrium.core.registry.model import Relation
from atrium.core.service.context import (
    StoreLookup,
    WriteContext,
    mentioned,
    mirror_text,
    summary,
    text_decided,
)
from atrium.core.service.errors import RejectCode, Rejected
from atrium.core.store import entities
from atrium.core.store.entities import Row

PAGE = "page"
FILLED = f"{PAGE}.mentions_filled"


def _text_relations(ctx: WriteContext) -> list[Relation]:
    return [r for r in ctx.active.get(PAGE).relations if r.from_text is not None]


@dataclass(frozen=True, slots=True)
class _Pending:
    relation: Relation
    row: Row
    live: set[str]
    wanted: set[str]


def _pending(ctx: WriteContext) -> list[_Pending]:
    """Each (text relation, page) whose live rows differ from what the page's text names."""
    page = ctx.active.get(PAGE)
    lookup = StoreLookup(ctx.conn, ctx.active)
    found: list[_Pending] = []
    for relation in _text_relations(ctx):
        for page_id in entities.find_ids(ctx.conn, page.table, {}):
            row = entities.fetch_entity(ctx.conn, page.table, page_id)
            if row is None:
                continue
            text = row.get(str(relation.from_text))
            wanted = mentioned(lookup, page_id, relation, text, ctx.home)
            live = text_decided(ctx.conn, ctx.active, page_id, relation)
            if wanted != live:
                found.append(_Pending(relation, row, live, wanted))
    return found


def _targets(ids: set[str]) -> dict[str, JsonValue]:
    return {"mentions": list(sorted(ids))}


def fill_mentions(ctx: WriteContext) -> None:
    """`page.fill_mentions` — every page's text relations made equal to its text, one commit."""
    ctx.authorize(ctx.entry.grade, ctx.entry.role)
    pending = _pending(ctx)
    if not pending:
        raise Rejected(RejectCode.NO_CHANGE)
    args: Mapping[str, JsonValue] = {
        "target": str(pending[0].row["id"]),
        "count": len(pending),
        "added": sum(len(p.wanted - p.live) for p in pending),
        "removed": sum(len(p.live - p.wanted) for p in pending),
    }
    seq = ctx.open_commit(summary(FILLED, **args))
    for item in pending:
        page_id, text = str(item.row["id"]), item.row.get(str(item.relation.from_text))
        mirror_text(ctx.conn, ctx.active, seq, page_id, item.relation, text, ctx.home)
        ctx.event(
            FILLED, page_id, int(str(item.row["ver"])), _targets(item.live), _targets(item.wanted)
        )


MENTION_HANDLERS = {"page.fill_mentions": fill_mentions}
