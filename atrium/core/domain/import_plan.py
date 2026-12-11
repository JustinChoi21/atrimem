"""What an import would do — the preview behind `atrium import plan` (ADR-019 · REQ-109 · #81).

Pure: it takes a checked manifest (`atrium/core/domain/import_bundle.py`), the bodies, an optional
recommendation and the pages already in Atrium that carry this source's import reference, and
returns a `Plan`. Nothing is written; the same rules are what applying (#82) follows.

A page of the bundle is matched to an Atrium page by its external reference
(`import_ref_id(root_label, origin)`). Then:

- no match → **create**
- the Atrium page is retracted, or it no longer holds what an import (a commit of the importer's
  client, `IMPORT_CLIENT`) left it with → **changed in Atrium**: skipped, so an import never
  overwrites an edit (`edited_in_atrium` — an undo back to an earlier import is not an edit)
- the rendered body, title, kind, summary and parent are what Atrium holds → **unchanged**
- otherwise → **update**

An Atrium page with this source's reference whose origin is no longer in the bundle is reported
**not in the bundle** and left as it is. Sensitive values are reported by page and kind only
(`find_sensitive` — REQ-008); the text never appears in a plan.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from atrium.core.domain.boundary import find_sensitive
from atrium.core.domain.import_bundle import (
    IMPORT_CLIENT,
    LINK,
    PART_MARK,
    RESOLVED,
    BundlePage,
    KeyIndex,
    Manifest,
    PlannedPage,
    Recommendation,
    import_ref_id,
    levels,
    link_target,
    nfc,
    parents_of,
    planned_pages,
    resolve_link,
    shown,
    too_deep,
)
from atrium.core.domain.lint import DEFAULT_SIZE_LIMIT
from atrium.core.domain.references import escaped_count, reference_number, references
from atrium.core.domain.sections import fence_lines

BODY_MAX_LENGTH = 50_000  # the page body's max_length (atrium/core/registry/types/page.toml)
LONG_BODY_LENGTH = DEFAULT_SIZE_LIMIT  # the recording rule's page size (7,500) — reported only
CREATE, UPDATE, UNCHANGED, CHANGED_IN_ATRIUM = "create", "update", "unchanged", "changed_in_atrium"
SKIPPED_TARGET = "skipped"
SELF_TARGET = "self"  # resolved, but to the page the link is in — listed, still linked (#110)
_CHECKBOX_OPEN = ("- [ ] ", "* [ ] ", "+ [ ] ")
_CHECKBOX_DONE = ("- [x] ", "* [x] ", "+ [x] ", "- [X] ", "* [X] ", "+ [X] ")
# One line with its line break — the line rule of atrium/core/domain/sections.py, so it pairs with
# `fence_lines` line for line.
_RAW_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")


PageState = tuple[str | None, str | None, str | None, str | None, str | None]


@dataclass(frozen=True, slots=True)
class ExistingPage:
    """An Atrium page that carries an import reference of this source (`ext_id`)."""

    id: str
    ext_id: str
    title: str
    body: str
    kind: str | None
    summary: str | None
    parent: str | None
    retracted: bool
    last_client: str | None  # the client of its newest change (None: a person in the console)
    # Every (title, body, kind, summary, parent) an import left the page with (#82): the page is
    # as an import left it when its current values are one of them. Empty: judge by `last_client`.
    imported: tuple[PageState, ...] = ()

    @property
    def state(self) -> "PageState":
        return (self.title, self.body, self.kind, self.summary, self.parent)


@dataclass(frozen=True, slots=True)
class LinkProblem:
    key: str  # the page whose body holds the link
    target: str  # the key the link names, as `shown` prints it
    problem: str  # `broken` · `ambiguous` · `skipped` · `self` (resolved — listed only)


@dataclass(slots=True)
class Plan:
    pages: int = 0  # pages in the bundle
    actions: dict[str, list[str]] = field(default_factory=dict)  # create · update · … → keys
    atrium_ids: dict[str, str] = field(default_factory=dict)  # key → W-<n> of a matched page
    not_in_bundle: list[str] = field(default_factory=list)  # W-<n>
    skipped: list[str] = field(default_factory=list)  # keys the recommendation skips
    split_needed: list[str] = field(default_factory=list)  # over BODY_MAX_LENGTH
    long: list[str] = field(default_factory=list)  # over LONG_BODY_LENGTH, under the max
    links_resolved: int = 0
    link_problems: list[LinkProblem] = field(default_factory=list)
    sensitive: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)  # key, kinds
    deepest: int = 0
    too_deep: list[str] = field(default_factory=list)
    checkboxes_open: int = 0
    checkboxes_done: int = 0
    reference_pages: int = 0  # pages whose body has `W-<n>` · `T-<n>` text
    reference_count: int = 0
    escaped_pages: int = 0  # pages whose body has escaped `W\-<n>` · `T\-<n>` text (#101)
    escaped_count: int = 0
    types_enable: tuple[str, ...] = ()
    sidebar_items: int = 0
    from_checkboxes: bool = False

    def count(self, action: str) -> int:
        return len(self.actions.get(action, []))


def _replace_links(
    line: str, keys: KeyIndex, skip: frozenset[str], page_ids: Mapping[str, str]
) -> str | None:
    """`line` with its placeholders replaced — None when one names a page without an id yet."""
    waiting: list[str] = []

    def replace(match: re.Match[str]) -> str:
        text = match[0][1 : match[0].index("](")]
        status, key = resolve_link(link_target(match["target"]), keys)
        if status != RESOLVED or key is None or key in skip:
            return text
        if key not in page_ids:
            waiting.append(key)
            return match[0]
        return f"[{text}](/pages/{page_ids[key]})"

    replaced = LINK.sub(replace, line)
    return None if waiting else replaced


def render_body(
    body: str,
    keys: KeyIndex,
    page_ids: Mapping[str, str],
    skip: frozenset[str] = frozenset(),
) -> str | None:
    """The body as Atrium would hold it (NFC, line breaks kept): a placeholder that names a page
    becomes a link to `/pages/W-<n>`, a broken, ambiguous or skipped one its plain text. None when a
    named page has no id yet (it is still to be created). Fenced code is left as it is."""
    text = nfc(body)
    parts: list[str] = []
    for raw, (_, in_fence) in zip(_RAW_LINE.findall(text), fence_lines(text), strict=True):
        rendered = raw if in_fence else _replace_links(raw, keys, skip, page_ids)
        if rendered is None:
            return None
        parts.append(rendered)
    return "".join(parts)


def _prose_lines(body: str) -> list[str]:
    return [line for line, in_fence in fence_lines(body) if not in_fence]


def _check_links(plan: Plan, key: str, body: str, keys: KeyIndex, skip: frozenset[str]) -> None:
    """Count the body's placeholders. A problem keeps the target as `shown` prints it — a target
    can hold anything, a sensitive value or a terminal escape (`%1b`) included. A link to the page
    it is in (not to a heading of it) counts as resolved and is listed too (`self`) — almost
    always a mistake (#110)."""
    for line in _prose_lines(body):
        for match in LINK.finditer(line):
            target = link_target(match["target"])
            status, found = resolve_link(target, keys)
            if status == RESOLVED and found in skip:
                plan.link_problems.append(LinkProblem(key, shown(target), SKIPPED_TARGET))
            elif status == RESOLVED:
                plan.links_resolved += 1
                if found == key and "#" not in match["target"]:
                    plan.link_problems.append(LinkProblem(key, shown(target), SELF_TARGET))
            else:
                plan.link_problems.append(LinkProblem(key, shown(target), status))


def _count_checkboxes(plan: Plan, body: str) -> None:
    for line in _prose_lines(body):
        stripped = line.lstrip()
        if stripped.startswith(_CHECKBOX_OPEN):
            plan.checkboxes_open += 1
        elif stripped.startswith(_CHECKBOX_DONE):
            plan.checkboxes_done += 1


def _page_texts(page: BundlePage, body: str) -> list[str]:
    meta = page.meta
    fixed = [page.title, page.origin, page.summary, meta.created, meta.updated, meta.status]
    return [body, *[t for t in fixed if t], *page.sources, *meta.tags, *meta.aliases]


def _scan_bodies(
    plan: Plan,
    manifest: Manifest,
    bodies: Mapping[str, str],
    recommendation: Recommendation | None,
) -> None:
    skip = recommendation.skip if recommendation else frozenset()
    overrides = recommendation.overrides if recommendation else {}
    keys = KeyIndex.of(manifest.keys())
    for page in manifest.pages:
        if page.key in skip:
            continue
        body = bodies.get(page.key, "")
        if len(body) > BODY_MAX_LENGTH:
            plan.split_needed.append(page.key)
        elif len(body) > LONG_BODY_LENGTH:
            plan.long.append(page.key)
        # The recommendation's title and summary too — they are what applying writes (#82).
        given = [text for text in overrides.get(page.key, {}).values() if text]
        texts = [*_page_texts(page, body), *given]
        kinds = {f.kind.value for text in texts for f in find_sensitive(text)}
        if kinds:
            plan.sensitive.append((page.key, tuple(sorted(kinds))))
        _check_links(plan, page.key, body, keys, skip)
        _count_checkboxes(plan, body)
        _count_references(plan, body)


def _count_references(plan: Plan, body: str) -> None:
    """The `W-<n>` · `T-<n>` text a body links to once applied, and the escaped text it leaves
    plain (#101). A placeholder link names a page of the bundle — applied, its target is that
    page's new id — so neither its target nor its text counts."""
    found = references(LINK.sub(" ", body))
    if found:
        plan.reference_pages += 1
        plan.reference_count += len(found)
    escaped = escaped_count(body)
    if escaped:
        plan.escaped_pages += 1
        plan.escaped_count += escaped


def edited_in_atrium(existing: ExistingPage, importer: str = IMPORT_CLIENT) -> bool:
    """Whether Atrium changed the page after an import — then an import leaves it alone. A
    retracted page is; otherwise the page is not when it holds what some import left it with
    (title, body, kind, summary and parent — an undo back to an earlier import counts as not
    changed, #82). Without that history, its newest change must be the importer's."""
    if existing.retracted:
        return True
    if existing.imported:
        return existing.state not in existing.imported
    return existing.last_client != importer


def page_action(
    page: PlannedPage,
    existing: ExistingPage,
    rendered: str | None,
    parent_id: str | None,
    importer: str,
) -> str:
    """`changed_in_atrium` · `unchanged` · `update` for a planned page that `existing` matches —
    the one rule the plan and applying (atrium/core/domain/import_apply.py) both follow."""
    if edited_in_atrium(existing, importer):
        return CHANGED_IN_ATRIUM
    same = (
        rendered == existing.body
        and page.title == existing.title
        and page.kind == existing.kind
        and page.summary == existing.summary
        and parent_id == existing.parent
    )
    return UNCHANGED if same else UPDATE


def _whole_ref(ext_id: str) -> str:
    """The reference of the page a part (`…#part-<n>` — #82) was split from; others as they are."""
    head, mark, number = ext_id.rpartition(PART_MARK)
    return head if mark and number.isdigit() else ext_id


def _classify(
    plan: Plan,
    manifest: Manifest,
    planned: Sequence[PlannedPage],
    bodies: Mapping[str, str],
    existing: Sequence[ExistingPage],
    recommendation: Recommendation | None,
    importer: str,
) -> None:
    by_ref = {page.ext_id: page for page in existing}
    matched = {
        page.key: by_ref[ref]
        for page in planned
        if (ref := import_ref_id(manifest.root_label, page.origin)) in by_ref
    }
    plan.atrium_ids = {key: page.id for key, page in matched.items()}
    skip = recommendation.skip if recommendation else frozenset()
    keys = KeyIndex.of(manifest.keys())
    for page in planned:
        found = matched.get(page.key)
        if found is None:
            action = CREATE
        else:
            parent_id = None if page.parent is None else plan.atrium_ids.get(page.parent, "")
            rendered = render_body(bodies.get(page.key, ""), keys, plan.atrium_ids, skip)
            action = page_action(page, found, rendered, parent_id, importer)
        plan.actions.setdefault(action, []).append(page.key)
    in_bundle = {import_ref_id(manifest.root_label, page.origin) for page in manifest.pages}
    missing = (p.id for p in existing if _whole_ref(p.ext_id) not in in_bundle)
    plan.not_in_bundle = sorted(missing, key=reference_number)


def build_plan(
    manifest: Manifest,
    bodies: Mapping[str, str],
    existing: Sequence[ExistingPage] = (),
    recommendation: Recommendation | None = None,
    importer: str = IMPORT_CLIENT,
) -> Plan:
    """The preview of importing `manifest` into an Atrium that holds `existing`."""
    skip = recommendation.skip if recommendation else frozenset()
    planned = planned_pages(manifest, recommendation)
    plan = Plan(pages=len(manifest.pages), skipped=sorted(skip))
    _classify(plan, manifest, planned, bodies, existing, recommendation, importer)
    _scan_bodies(plan, manifest, bodies, recommendation)
    parents = parents_of(planned)
    plan.deepest = max(levels(parents).values(), default=0)
    plan.too_deep = too_deep(parents)
    if recommendation is not None:
        plan.types_enable = recommendation.types_enable
        plan.sidebar_items = len(recommendation.sidebar)
        plan.from_checkboxes = recommendation.from_checkboxes
    return plan
