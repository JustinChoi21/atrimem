"""Page tree rules (ARCHITECTURE §4.3 · ADR-013 ③ Amendment 2026-11-23 · #65).

A page may sit under one parent page (`parent`, mirrored as the relation `child_of`). The tree stays
a tree and stays shallow:

- a page cannot be its own parent, nor sit under one of its own descendants (`cycle`)
- the parent must exist (`not_found`) and must not be retracted (`parent_retracted`) — a page whose
  parent is retracted later keeps it; only a new choice is checked
- no page ends up deeper than `MAX_PAGE_DEPTH` levels, a top-level page being level 1 (`too_deep`):
  the parent's level plus the height of the moved page's own subtree

Undo does not run the type rules, so it calls `tree_errors` itself for a `parent` it writes back
(atrium/core/service/undo.py): cycle and depth only — a retracted parent may come back, as it could
stay.

Sensitivity follows the tree (ADR-021 · #121): a page is sensitive when it or any page above it is
marked, retracted pages included (`is_sensitive`). The same rule over the whole table is the
recursive query in atrium/core/store/sensitive.py; this one answers for one page on any tree a
lookup shows — the tree as stored, or as a move or an undo would leave it.
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol

from atrium.core.contracts.records import JsonValue
from atrium.core.registry.validate import FieldError

if TYPE_CHECKING:
    from atrium.core.domain.rules import Change

PAGE = "page"
PARENT = "parent"
SENSITIVE = "sensitive"
MAX_PAGE_DEPTH = 6  # a top-level page is level 1
CODES = ("cycle", "parent_retracted", "too_deep")


class _Lookup(Protocol):
    def ids_where(self, type_name: str, equals: Mapping[str, JsonValue]) -> list[str]: ...

    def fetch(self, type_name: str, entity_id: str) -> Mapping[str, object] | None: ...


def ancestors(page_id: str, lookup: _Lookup) -> list[str]:
    """The page's parent, its parent's parent, … up to a top-level page (nearest first).

    Stops at a page seen twice or past `MAX_PAGE_DEPTH` levels, so a damaged tree cannot loop.
    """
    found: list[str] = []
    row = lookup.fetch(PAGE, page_id)
    while row is not None and isinstance(row.get(PARENT), str) and len(found) <= MAX_PAGE_DEPTH:
        parent = str(row[PARENT])
        if parent == page_id or parent in found:
            break
        found.append(parent)
        row = lookup.fetch(PAGE, parent)
    return found


def is_sensitive(page_id: str, lookup: _Lookup) -> bool:
    """Whether the page, as `lookup` shows it, is marked or sits under a marked page."""
    for found in (page_id, *ancestors(page_id, lookup)):
        row = lookup.fetch(PAGE, found)
        if row is not None and bool(row.get(SENSITIVE)):
            return True
    return False


def move_changes_sensitivity(page_id: str, parent: JsonValue, lookup: _Lookup) -> bool:
    """Whether putting the page under `parent` (None: top level) makes it sensitive or not
    sensitive any more. Only the moved page needs checking: the pages under it follow it."""
    row = lookup.fetch(PAGE, page_id)
    own = row is not None and bool(row.get(SENSITIVE))
    after = own or (isinstance(parent, str) and is_sensitive(parent, lookup))
    return is_sensitive(page_id, lookup) != after


def subtree_height(page_id: str, lookup: _Lookup) -> int:
    """Levels from the page down to its deepest descendant — 1 for a page without children."""
    level, frontier, seen = 1, [page_id], {page_id}
    while level <= MAX_PAGE_DEPTH:
        children = [
            c for p in frontier for c in lookup.ids_where(PAGE, {PARENT: p}) if c not in seen
        ]
        if not children:
            return level
        seen.update(children)
        frontier, level = children, level + 1
    return level


def tree_errors(page_id: str | None, parent: JsonValue, lookup: _Lookup) -> list[FieldError]:
    """`cycle` or `too_deep` when `parent` would break the tree for `page_id` (None on create)."""
    if not isinstance(parent, str):
        return []
    above = ancestors(parent, lookup)
    if page_id is not None and (parent == page_id or page_id in above):
        return [FieldError(PARENT, "cycle")]
    height = 1 if page_id is None else subtree_height(page_id, lookup)
    if len(above) + 1 + height > MAX_PAGE_DEPTH:
        return [FieldError(PARENT, "too_deep", {"max": MAX_PAGE_DEPTH})]
    return []


def parent_errors(page_id: str | None, parent: JsonValue, lookup: _Lookup) -> list[FieldError]:
    """Every reason `parent` cannot be chosen for `page_id` — the full rule for a new choice."""
    if not isinstance(parent, str):
        return []
    if parent == page_id:
        return [FieldError(PARENT, "cycle")]
    row = lookup.fetch(PAGE, parent)
    if row is None:
        return [FieldError(PARENT, "not_found", {"id": parent})]
    if row.get("retracted"):
        return [FieldError(PARENT, "parent_retracted", {"id": parent})]
    return tree_errors(page_id, parent, lookup)


def check(change: "Change", lookup: _Lookup) -> list[FieldError]:
    current, merged = change.current, change.merged
    if current is not None and current.get(PARENT) == merged.get(PARENT):
        return []
    return parent_errors(change.entity_id, merged.get(PARENT), lookup)
