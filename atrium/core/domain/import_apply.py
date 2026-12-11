"""Applying an import bundle — the pages to write, in order, with their ids chosen ahead (#82 ·
ADR-019 Amendment 2026-11-23).

Pure: `build_ops` takes what `build_plan` takes (atrium/core/domain/import_plan.py) and the next
page number, and returns the writes — with the plan, whose page actions it settles for split pages
(a page and its parts are judged together), so `atrium import plan` reports what applying does. The
write function's `page.import` (atrium/core/service/import_writes.py) and the dry run of `atrium
import apply` (atrium/cli/imports.py) build them from the same inputs, so the dry run shows what
applying does, and `digest` names that exact list of writes — it is the command's idempotency key:
the same writes again are a replay, never a second import.

- Pages are written parents first (level by level, manifest order within a level). A page that is
  created gets the id `W-<n>` it will have — numbers are handed out in that order — so every link
  placeholder is rendered before anything is written.
- A body over `BODY_MAX_LENGTH` is split (atrium/core/domain/import_split.py): the page keeps its
preamble
  and a list of its parts, and each part becomes a child page with its own import reference
  (`<origin>#part-<n>`), found again on the next import like any page.
- A page is created, updated, left unchanged or skipped as changed in Atrium by the plan's rule
  (`page_action`). The parts of a split page changed in Atrium are held back with it (`held`).
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace

from atrium.core.contracts.records import JsonValue
from atrium.core.domain.import_bundle import (
    BUNDLE_FORMAT,
    EXT_ID_MAX_LENGTH,
    IMPORT_CLIENT,
    PART_MARK,
    TITLE_MAX_LENGTH,
    KeyIndex,
    Manifest,
    PlannedPage,
    Recommendation,
    import_ref_id,
    levels,
    nfc,
    planned_pages,
    too_deep,
)
from atrium.core.domain.import_plan import (
    CHANGED_IN_ATRIUM,
    CREATE,
    UNCHANGED,
    UPDATE,
    ExistingPage,
    Plan,
    build_plan,
    edited_in_atrium,
    page_action,
    render_body,
)
from atrium.core.domain.import_split import needs_split, part_title, split_body
from atrium.core.domain.references import reference_number

MAX_IMPORT_PAGES = 500  # pages one import may write; a bigger bundle is applied in batches
PAGE_PREFIX = "W"
# Why an import is refused before anything is written (atrium/cli/imports.py prints them).
SENSITIVE, TOO_MANY, TOO_DEEP = "sensitive", "too_many", "too_deep"
PARENT_RETRACTED, REF_TOO_LONG = "parent_retracted", "ref_too_long"


@dataclass(frozen=True, slots=True)
class PageWrite:
    """One page to create or update — `parent` is an Atrium id."""

    key: str
    id: str
    action: str  # CREATE · UPDATE
    ext_id: str
    title: str
    body: str
    kind: str | None
    summary: str | None
    parent: str | None

    def fields(self) -> dict[str, JsonValue]:
        return {
            "title": self.title,
            "body": self.body,
            "kind": self.kind,
            "summary": self.summary,
            "parent": self.parent,
        }


@dataclass(frozen=True, slots=True)
class ImportOps:
    source: str  # the bundle's root label
    plan: Plan
    writes: tuple[PageWrite, ...]
    unchanged: tuple[str, ...]  # keys
    changed_in_atrium: tuple[str, ...]  # keys
    not_in_bundle: tuple[str, ...]  # W-<n> of earlier imported pages no entry matches (parts too)
    held: tuple[str, ...]  # parts not written because their page was changed in Atrium
    split: tuple[tuple[str, int], ...]  # key, number of parts
    too_deep: tuple[str, ...]
    parent_retracted: tuple[str, ...]  # keys whose new parent is retracted in Atrium
    ref_too_long: tuple[str, ...]  # keys whose import reference would pass EXT_ID_MAX_LENGTH
    digest: str

    def count(self, action: str) -> int:
        return sum(1 for write in self.writes if write.action == action)

    def refusals(self) -> list[str]:
        """Why this import may not be applied — empty when it may."""
        found = {
            SENSITIVE: bool(self.plan.sensitive),
            TOO_MANY: len(self.writes) > MAX_IMPORT_PAGES,
            TOO_DEEP: bool(self.too_deep),
            PARENT_RETRACTED: bool(self.parent_retracted),
            REF_TOO_LONG: bool(self.ref_too_long),
        }
        return [code for code, refused in found.items() if refused]


@dataclass(frozen=True, slots=True)
class _Entry:
    """A page to place: a planned page, or one part of a split page (`parts` on the split one)."""

    key: str
    origin: str
    title: str
    kind: str | None
    summary: str | None
    parent: str | None  # a key
    text: str  # the body before rendering — a split page's preamble
    parts: tuple[str, ...] = ()  # the keys of a split page's parts


def _split_entries(page: PlannedPage, body: str) -> list[_Entry]:
    cut = split_body(body)
    parts = [
        _Entry(
            key=f"{page.key}{PART_MARK}{n}",
            origin=f"{page.origin}{PART_MARK}{n}",
            title=part_title(page.title, text, n, TITLE_MAX_LENGTH),
            kind=page.kind,
            summary=None,
            parent=page.key,
            text=text,
        )
        for n, text in enumerate(cut.parts, start=1)
    ]
    keys = tuple(part.key for part in parts)
    head = _Entry(
        page.key, page.origin, page.title, page.kind, page.summary, page.parent, cut.head, keys
    )
    return [head, *parts]


def _entries(planned: Sequence[PlannedPage], bodies: Mapping[str, str]) -> list[_Entry]:
    """Every page to place, parents before their children (a stable order: level, then bundle)."""
    found: list[_Entry] = []
    for page in planned:
        body = nfc(bodies.get(page.key, ""))
        if needs_split(body):
            found += _split_entries(page, body)
        else:
            found.append(
                _Entry(
                    page.key, page.origin, page.title, page.kind, page.summary, page.parent, body
                )
            )
    level = levels({entry.key: entry.parent for entry in found})
    return sorted(found, key=lambda entry: level[entry.key])


def _hold_parts(
    entries: Sequence[_Entry], root: str, by_ref: Mapping[str, ExistingPage], importer: str
) -> tuple[list[_Entry], list[str]]:
    """Entries without the parts of a split page changed in Atrium (edited or retracted): that
    page is skipped, so its parts are too — written under it they would repeat its text."""
    kept: list[_Entry] = []
    held: list[str] = []
    for entry in entries:
        found = by_ref.get(import_ref_id(root, entry.origin))
        if entry.parts and found is not None and edited_in_atrium(found, importer):
            held += entry.parts
            entry = replace(entry, parts=())
        if entry.key not in held:
            kept.append(entry)
    return kept, held


def _ids(
    entries: Sequence[_Entry], root: str, by_ref: Mapping[str, ExistingPage], next_number: int
) -> dict[str, str]:
    """Each entry's Atrium id: the page it matches, else the id it will be created with."""
    ids: dict[str, str] = {}
    number = next_number
    for entry in entries:
        found = by_ref.get(import_ref_id(root, entry.origin))
        if found is not None:
            ids[entry.key] = found.id
        else:
            ids[entry.key] = f"{PAGE_PREFIX}-{number}"
            number += 1
    return ids


def _escaped(title: str) -> str:
    return title.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _body(
    entry: _Entry,
    keys: KeyIndex,
    ids: Mapping[str, str],
    skip: frozenset[str],
    titles: Mapping[str, str],
) -> str:
    rendered = render_body(entry.text, keys, ids, skip)
    if rendered is None:  # every key has an id by now
        raise ValueError(f"a link of {entry.key} names a page without an id")
    if not entry.parts:
        return rendered
    listing = "".join(f"- [{_escaped(titles[k])}](/pages/{ids[k]})\n" for k in entry.parts)
    return f"{rendered.rstrip()}\n\n{listing}" if rendered.strip() else listing


@dataclass(slots=True)
class _Sorted:
    writes: list[PageWrite]
    unchanged: list[str]
    changed: list[str]


def _write_of(entry: _Entry, ext_id: str, page_id: str, body: str, parent: str | None) -> PageWrite:
    return PageWrite(
        entry.key, page_id, CREATE, ext_id, entry.title, body, entry.kind, entry.summary, parent
    )


def _sort(
    manifest: Manifest,
    entries: Sequence[_Entry],
    ids: Mapping[str, str],
    bodies: Mapping[str, str],
    by_ref: Mapping[str, ExistingPage],
    importer: str,
) -> _Sorted:
    """Each entry as a create, an update, unchanged or changed in Atrium."""
    found = _Sorted([], [], [])
    for entry in entries:
        ext_id = import_ref_id(manifest.root_label, entry.origin)
        parent = None if entry.parent is None else ids[entry.parent]
        write = _write_of(entry, ext_id, ids[entry.key], bodies[entry.key], parent)
        existing = by_ref.get(ext_id)
        if existing is None:
            found.writes.append(write)
            continue
        planned = PlannedPage(
            entry.key, entry.title, entry.origin, entry.parent, entry.kind, entry.summary
        )
        action = page_action(planned, existing, write.body, parent, importer)
        if action == UPDATE:
            found.writes.append(PageWrite(**{**asdict(write), "action": UPDATE}))
        else:
            (found.unchanged if action == UNCHANGED else found.changed).append(entry.key)
    return found


def _parent_retracted(writes: Sequence[PageWrite], existing: Sequence[ExistingPage]) -> list[str]:
    """Writes that would set a parent retracted in Atrium — the tree refuses a new retracted
    parent (atrium/core/domain/page.py)."""
    retracted = {page.id for page in existing if page.retracted}
    before = {page.id: page.parent for page in existing}
    return [
        w.key
        for w in writes
        if w.parent in retracted and (w.action == CREATE or before.get(w.id) != w.parent)
    ]


def _settle_splits(plan: Plan, entries: Sequence[_Entry], found: _Sorted) -> None:
    """A split page's action in `plan`, as applying sees it: the page and its parts together —
    changed in Atrium or created as the page itself is, else updated when any of them is."""
    actions = {write.key: write.action for write in found.writes}
    for entry in (e for e in entries if e.parts):
        if entry.key in found.changed:
            action = CHANGED_IN_ATRIUM
        elif actions.get(entry.key) == CREATE:
            action = CREATE
        elif any(key in actions for key in (entry.key, *entry.parts)):
            action = UPDATE
        else:
            action = UNCHANGED
        for keys in plan.actions.values():
            if entry.key in keys:
                keys.remove(entry.key)
        plan.actions.setdefault(action, []).append(entry.key)


def _not_in_bundle(
    root: str, entries: Sequence[_Entry], existing: Sequence[ExistingPage]
) -> list[str]:
    placed = {import_ref_id(root, entry.origin) for entry in entries}
    return sorted((p.id for p in existing if p.ext_id not in placed), key=reference_number)


def _digest(root: str, writes: Sequence[PageWrite]) -> str:
    payload = {"format": BUNDLE_FORMAT, "source": root, "writes": [asdict(w) for w in writes]}
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_ops(
    manifest: Manifest,
    bodies: Mapping[str, str],
    existing: Sequence[ExistingPage] = (),
    recommendation: Recommendation | None = None,
    next_number: int = 1,
    importer: str = IMPORT_CLIENT,
) -> ImportOps:
    """The writes that import `manifest` into an Atrium holding `existing`, whose next page number
    is `next_number`."""
    plan = build_plan(manifest, bodies, existing, recommendation, importer)
    skip = recommendation.skip if recommendation else frozenset()
    by_ref = {page.ext_id: page for page in existing}
    placed = _entries(planned_pages(manifest, recommendation), bodies)
    entries, held = _hold_parts(placed, manifest.root_label, by_ref, importer)
    ids = _ids(entries, manifest.root_label, by_ref, next_number)
    keys = KeyIndex.of(manifest.keys())
    titles = {entry.key: entry.title for entry in entries}
    rendered = {entry.key: _body(entry, keys, ids, skip, titles) for entry in entries}
    found = _sort(manifest, entries, ids, rendered, by_ref, importer)
    _settle_splits(plan, entries, found)
    plan.not_in_bundle = _not_in_bundle(manifest.root_label, placed, existing)
    long_refs = [w.key for w in found.writes if len(w.ext_id) > EXT_ID_MAX_LENGTH]
    return ImportOps(
        source=manifest.root_label,
        plan=plan,
        writes=tuple(found.writes),
        unchanged=tuple(found.unchanged),
        changed_in_atrium=tuple(found.changed),
        not_in_bundle=tuple(plan.not_in_bundle),
        held=tuple(held),
        split=tuple((e.key, len(e.parts)) for e in entries if e.parts),
        too_deep=tuple(too_deep({entry.key: entry.parent for entry in entries})),
        parent_retracted=tuple(_parent_retracted(found.writes, existing)),
        ref_too_long=tuple(long_refs),
        digest=_digest(manifest.root_label, found.writes),
    )
