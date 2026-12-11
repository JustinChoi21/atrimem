"""Import bundle `atrium.import/1` and structure recommendation `atrium.structure-recommendation/1`
(ADR-019 · REQ-109 · #81). Stdlib only: this module checks shapes and never reads a file.

A bundle is a folder (`imports/<batch>/` in the data folder, by convention) holding `manifest.json`
and one body file per page at `pages/<key>.md`. The manifest:

    {"format": "atrium.import/1",
     "source": {"kind": "markdown", "root_label": "notes"},
     "pages": [{"key": "Projects/Alpha", "title": "Alpha", "parent": "Projects",
                "kind": "note", "summary": "…", "origin": "Projects/Alpha.md",
                "sources": ["…"], "meta": {"created": "…", "updated": "…", "status": "…",
                                          "tags": ["…"], "aliases": ["…"]},
                "split_of": "Projects/Alpha-long"}]}

`key` is the page's path in the source without its extension (POSIX separators); `parent` is another
key or null; `origin` is what the page is called in the source — together with `root_label` it makes
the page's external reference (`import_ref_id`), which is how a later import finds it again. A body
links to another page of the bundle with a placeholder `[text](atrium-import:<key>)` — the key
percent-encoded (`%20` for a space); applying turns it into `/pages/W-<n>`. `link_target` and
`resolve_link` are the one rule for reading placeholders.

A recommendation is data the user's AI writes after surveying the bundle — the server makes none
(REQ-002). Only `pages.map` changes a plan (`planned_pages`); `types.enable`, `sidebar` and
`tasks.from_checkboxes` are checked and reported, not applied yet.

Every problem is an `Issue` naming where it is and a code; no value is repeated in it, so the report
never echoes a body or a sensitive value.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from urllib.parse import unquote

from atrium.core.domain.boundary import find_sensitive
from atrium.core.domain.page import MAX_PAGE_DEPTH

BUNDLE_FORMAT = "atrium.import/1"
RECOMMENDATION_FORMAT = "atrium.structure-recommendation/1"
BUNDLE_FAMILY = "atrium.import/"
RECOMMENDATION_FAMILY = "atrium.structure-recommendation/"
MANIFEST_NAME = "manifest.json"
PAGES_DIR = "pages"
BODY_SUFFIX = ".md"
LINK_SCHEME = "atrium-import:"
IMPORT_REF_PREFIX = "import:"
# A page split on import (#82) leaves parts whose origin is the page's own with this and a number.
PART_MARK = "#part-"
# The MCP-style client name an import's commands carry: a page whose newest change has another
# client was changed in Atrium after it was imported, and a later import leaves it alone.
IMPORT_CLIENT = "atrium-import"
# These follow the page type (atrium/core/registry/types/page.toml) and the external reference
# action (atrium/core/service/relation_writes.py); tests/test_import_bundle.py fails when they drift
# apart.
PAGE_KINDS = ("note", "guide", "policy", "reference", "goal", "log", "status")
TITLE_MAX_LENGTH = 200
SUMMARY_MAX_LENGTH = 200
EXT_ID_MAX_LENGTH = 200
KEY_MAX_LENGTH = 300
META_TEXT_MAX_LENGTH = 200
_ROOT_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# What a terminal or a reader could be fooled by: C0 and C1 controls (ESC starts a terminal escape)
# and the bidirectional marks and overrides that reorder what is shown.
_UNPRINTABLE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_RESERVED_SEGMENTS = frozenset({"", ".", ".."})

_MANIFEST_FIELDS = frozenset({"format", "source", "pages"})
_SOURCE_FIELDS = frozenset({"kind", "root_label"})
_PAGE_FIELDS = frozenset(
    {"key", "title", "parent", "kind", "summary", "origin", "sources", "meta", "split_of"}
)
_META_TEXT_FIELDS = ("created", "updated", "status")
_META_LIST_FIELDS = ("tags", "aliases")
_META_FIELDS = frozenset(_META_TEXT_FIELDS + _META_LIST_FIELDS)
_RECOMMENDATION_FIELDS = frozenset({"format", "types", "sidebar", "pages", "tasks"})
_TYPES_FIELDS = frozenset({"enable"})
_SIDEBAR_FIELDS = frozenset({"title", "key"})
_REC_PAGES_FIELDS = frozenset({"map"})
_MAP_FIELDS = frozenset({"key", "parent", "title", "kind", "summary", "skip"})
_TASKS_FIELDS = frozenset({"from_checkboxes"})


@dataclass(frozen=True, slots=True)
class Issue:
    """One problem: where it is (`pages[2] Projects/Alpha.parent`) and a code (`not_found`)."""

    where: str
    code: str

    def __str__(self) -> str:
        return f"{self.where}: {self.code}"


class BundleError(ValueError):
    """The manifest or the recommendation does not follow its format — `issues` say where."""

    def __init__(self, what: str, issues: Sequence[Issue]) -> None:
        super().__init__(f"{what} is not valid ({len(issues)} problem(s))")
        self.issues = tuple(issues)


@dataclass(frozen=True, slots=True)
class PageMeta:
    created: str | None = None
    updated: str | None = None
    status: str | None = None
    tags: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BundlePage:
    key: str
    title: str
    origin: str
    parent: str | None = None
    kind: str | None = None
    summary: str | None = None
    sources: tuple[str, ...] = ()
    meta: PageMeta = field(default_factory=PageMeta)
    split_of: str | None = None


@dataclass(frozen=True, slots=True)
class Manifest:
    source_kind: str
    root_label: str
    pages: tuple[BundlePage, ...]

    def keys(self) -> list[str]:
        return [page.key for page in self.pages]


@dataclass(frozen=True, slots=True)
class SidebarItem:
    title: str
    key: str


@dataclass(frozen=True, slots=True)
class Recommendation:
    """A checked recommendation. `overrides` maps a key to the fields it sets (`parent` may be None
    — "top level"); `skip` holds the keys not to import."""

    types_enable: tuple[str, ...] = ()
    sidebar: tuple[SidebarItem, ...] = ()
    overrides: Mapping[str, Mapping[str, str | None]] = field(default_factory=dict)
    skip: frozenset[str] = frozenset()
    from_checkboxes: bool = False


@dataclass(frozen=True, slots=True)
class PlannedPage:
    """A page as it would be written: the manifest's fields with the recommendation's changes."""

    key: str
    title: str
    origin: str
    parent: str | None
    kind: str | None
    summary: str | None


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def import_ref_id(root_label: str, origin: str) -> str:
    """The external reference id (`ext_id`) an imported page carries — `import:<root>/<origin>`."""
    return f"{IMPORT_REF_PREFIX}{root_label}/{nfc(origin)}"


def shown(text: str) -> str:
    """`text` as a report or an `Issue` may print it: hidden as `[redacted:<kind>]` when it holds a
    sensitive value (REQ-008), otherwise with every control or direction character as `?`."""
    kinds = [finding.kind.value for finding in find_sensitive(text)]
    if kinds:
        return f"[redacted:{','.join(kinds)}]"
    return _UNPRINTABLE.sub("?", text)


def _at(where: str, key: str) -> str:
    return f"{where} {shown(key)}"


def body_path(key: str) -> str:
    """The body file of `key`, relative to the bundle folder."""
    return f"{PAGES_DIR}/{key}{BODY_SUFFIX}"


def key_problem(key: str) -> str | None:
    """Why `key` cannot name a page — None when it can (a relative POSIX path inside `pages/`)."""
    if not key or len(key) > KEY_MAX_LENGTH:
        return "bad_length"
    if _CONTROL.search(key) or "\\" in key:
        return "bad_character"
    if any(part in _RESERVED_SEGMENTS for part in key.split("/")):
        return "bad_path"
    return None


# --- small readers: each appends an Issue and returns None when the value is not as asked ---


def _unknown(value: Mapping[str, object], allowed: frozenset[str], where: str) -> list[Issue]:
    return [Issue(f"{where}.{name}", "unknown_field") for name in sorted(set(value) - allowed)]


def _object(value: object, where: str, issues: list[Issue]) -> Mapping[str, object] | None:
    if not isinstance(value, dict):
        issues.append(Issue(where, "not_object"))
        return None
    return value


def _text(value: object, where: str, issues: list[Issue], limit: int, required: bool) -> str | None:
    if value is None:
        if required:
            issues.append(Issue(where, "required"))
        return None
    if not isinstance(value, str):
        issues.append(Issue(where, "not_text"))
        return None
    text = nfc(value).strip()
    if required and not text:
        issues.append(Issue(where, "required"))
        return None
    if len(text) > limit:
        issues.append(Issue(where, "too_long"))
        return None
    if "\n" in text or "\r" in text:
        issues.append(Issue(where, "one_line"))
        return None
    return text or None


def _texts(value: object, where: str, issues: list[Issue], limit: int) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        issues.append(Issue(where, "not_list"))
        return ()
    found = [_text(item, f"{where}[{i}]", issues, limit, True) for i, item in enumerate(value)]
    return tuple(text for text in found if text is not None)


def _format(data: Mapping[str, object], expected: str, family: str, issues: list[Issue]) -> bool:
    value = data.get("format")
    if value == expected:
        return True
    known = isinstance(value, str) and value.startswith(family)
    issues.append(Issue("format", "unsupported_version" if known else "unknown_format"))
    return False


# --- manifest ---


def _key(value: object, where: str, issues: list[Issue]) -> str | None:
    key = _text(value, where, issues, KEY_MAX_LENGTH, True)
    if key is None:
        return None
    problem = key_problem(key)
    if problem is not None:
        issues.append(Issue(where, problem))
        return None
    return key


def _meta(value: object, where: str, issues: list[Issue]) -> PageMeta:
    if value is None:
        return PageMeta()
    data = _object(value, where, issues)
    if data is None:
        return PageMeta()
    issues.extend(_unknown(data, _META_FIELDS, where))
    texts = {
        name: _text(data.get(name), f"{where}.{name}", issues, META_TEXT_MAX_LENGTH, False)
        for name in _META_TEXT_FIELDS
    }
    lists = {
        name: _texts(data.get(name), f"{where}.{name}", issues, META_TEXT_MAX_LENGTH)
        for name in _META_LIST_FIELDS
    }
    return PageMeta(texts["created"], texts["updated"], texts["status"], **lists)


def _kind(value: object, where: str, issues: list[Issue]) -> str | None:
    if value is None:
        return None
    if value not in PAGE_KINDS:
        issues.append(Issue(where, "unknown_kind"))
        return None
    return str(value)


def _page(value: object, where: str, issues: list[Issue]) -> BundlePage | None:
    data = _object(value, where, issues)
    if data is None:
        return None
    key = _key(data.get("key"), f"{where}.key", issues)
    if key is not None:
        where = _at(where, key)
    issues.extend(_unknown(data, _PAGE_FIELDS, where))
    title = _text(data.get("title"), f"{where}.title", issues, TITLE_MAX_LENGTH, True)
    origin = _text(data.get("origin"), f"{where}.origin", issues, EXT_ID_MAX_LENGTH, True)
    parent, split_of = (
        None if data.get(name) is None else _key(data[name], f"{where}.{name}", issues)
        for name in ("parent", "split_of")
    )
    page = BundlePage(
        key=key or "",
        title=title or "",
        origin=origin or "",
        parent=parent,
        kind=_kind(data.get("kind"), f"{where}.kind", issues),
        summary=_text(data.get("summary"), f"{where}.summary", issues, SUMMARY_MAX_LENGTH, False),
        sources=_texts(data.get("sources"), f"{where}.sources", issues, EXT_ID_MAX_LENGTH * 10),
        meta=_meta(data.get("meta"), f"{where}.meta", issues),
        split_of=split_of,
    )
    return page if key and title and origin else None


def _source(value: object, issues: list[Issue]) -> tuple[str, str] | None:
    data = _object(value, "source", issues)
    if data is None:
        return None
    issues.extend(_unknown(data, _SOURCE_FIELDS, "source"))
    kind = _text(data.get("kind"), "source.kind", issues, META_TEXT_MAX_LENGTH, True)
    label = _text(data.get("root_label"), "source.root_label", issues, KEY_MAX_LENGTH, True)
    if label is not None and not _ROOT_LABEL.fullmatch(label):
        issues.append(Issue("source.root_label", "bad_label"))
        return None
    return None if kind is None or label is None else (kind, label)


def _repeats(
    pages: Sequence[BundlePage], field: str, value: Callable[[BundlePage], str]
) -> list[Issue]:
    """`duplicate` for a value seen before; `key_collision` for a key that differs from an earlier
    one only in case — a file system that ignores case would hold one file for both."""
    exact: set[str] = set()
    folded: set[str] = set()
    issues: list[Issue] = []
    for page in pages:
        text = value(page)
        if text in exact:
            issues.append(Issue(f"{_at('pages', page.key)}.{field}", "duplicate"))
        elif field == "key" and text.casefold() in folded:
            issues.append(Issue(f"{_at('pages', page.key)}.{field}", "key_collision"))
        exact.add(text)
        folded.add(text.casefold())
    return issues


def _without_self(links: Mapping[str, str | None]) -> dict[str, str | None]:
    return {key: (None if target == key else target) for key, target in links.items()}


def _cross_checks(root_label: str, pages: Sequence[BundlePage]) -> list[Issue]:
    """What one page cannot see alone: repeated keys and origins, dangling and circular parents and
    split chains."""
    issues = _repeats(pages, "key", lambda p: p.key) + _repeats(pages, "origin", lambda p: p.origin)
    keys = {page.key for page in pages}
    for page in pages:
        where = _at("pages", page.key)
        if len(import_ref_id(root_label, page.origin)) > EXT_ID_MAX_LENGTH:
            issues.append(Issue(f"{where}.origin", "too_long"))
        for name, target in (("parent", page.parent), ("split_of", page.split_of)):
            if target == page.key:
                issues.append(Issue(f"{where}.{name}", "self"))
            elif target is not None and target not in keys:
                issues.append(Issue(f"{where}.{name}", "not_found"))
    for name, links in (("parent", parents_of(pages)), ("split_of", splits_of(pages))):
        found = cycle_keys(_without_self(links))
        issues += [Issue(f"{_at('pages', key)}.{name}", "cycle") for key in found]
    return issues


def parse_manifest(data: object) -> Manifest:
    """The checked manifest; `BundleError` listing every problem when it is not valid."""
    issues: list[Issue] = []
    top = _object(data, "manifest", issues)
    if top is None or not _format(top, BUNDLE_FORMAT, BUNDLE_FAMILY, issues):
        raise BundleError("the manifest", issues)
    issues.extend(_unknown(top, _MANIFEST_FIELDS, "manifest"))
    source = _source(top.get("source"), issues)
    raw_pages = top.get("pages")
    if not isinstance(raw_pages, list):
        issues.append(Issue("pages", "not_list"))
        raw_pages = []
    found = [_page(value, f"pages[{i}]", issues) for i, value in enumerate(raw_pages)]
    pages = tuple(page for page in found if page is not None)
    if source is not None:
        issues += _cross_checks(source[1], pages)
    if issues or source is None:
        raise BundleError("the manifest", issues)
    return Manifest(source_kind=source[0], root_label=source[1], pages=pages)


# --- tree ---


def parents_of(pages: Sequence[BundlePage | PlannedPage]) -> dict[str, str | None]:
    return {page.key: page.parent for page in pages}


def splits_of(pages: Sequence[BundlePage]) -> dict[str, str | None]:
    return {page.key: page.split_of for page in pages}


def cycle_keys(parents: Mapping[str, str | None]) -> list[str]:
    """The keys that sit on a circle of parents, in key order — each key is walked once."""
    on_cycle: set[str] = set()
    walked: set[str] = set()
    for start in parents:
        position: dict[str, int] = {}  # key → its place on the path walked from `start`
        path: list[str] = []
        current: str | None = start
        while current is not None and current in parents and current not in walked:
            if current in position:
                on_cycle.update(path[position[current] :])
                break
            position[current] = len(path)
            path.append(current)
            current = parents[current]
        walked.update(path)
    return sorted(on_cycle)


def levels(parents: Mapping[str, str | None]) -> dict[str, int]:
    """Each key's level — a top-level page is 1 (as `atrium/core/domain/page.py` counts). Call it on
    a tree without cycles; a parent outside `parents` counts as top level."""
    found: dict[str, int] = {}
    for start in parents:
        chain: list[str] = []
        current: str | None = start
        while current is not None and current in parents and current not in found:
            chain.append(current)
            current = parents[current]
        base = found.get(current, 0) if current is not None else 0
        for offset, key in enumerate(reversed(chain), start=1):
            found[key] = base + offset
    return found


def too_deep(parents: Mapping[str, str | None]) -> list[str]:
    """Keys deeper than the page tree allows (`MAX_PAGE_DEPTH`), in key order."""
    return sorted(key for key, level in levels(parents).items() if level > MAX_PAGE_DEPTH)


# --- links ---

LINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(" + re.escape(LINK_SCHEME) + r"(?P<target>[^)\s]*)\)")
RESOLVED, AMBIGUOUS, BROKEN = "resolved", "ambiguous", "broken"


def link_target(encoded: str) -> str:
    """The key a placeholder names: percent-decoded, without a `#heading` part."""
    return nfc(unquote(encoded.split("#", 1)[0]))


def _basename(key: str) -> str:
    return key.rsplit("/", 1)[-1].casefold()


@dataclass(frozen=True, slots=True)
class KeyIndex:
    """The bundle's keys, indexed once for `resolve_link` — by key and by last segment."""

    keys: frozenset[str]
    by_name: Mapping[str, tuple[str, ...]]

    @classmethod
    def of(cls, keys: Iterable[str]) -> "KeyIndex":
        listed = list(keys)
        by_name: dict[str, list[str]] = {}
        for key in listed:
            by_name.setdefault(_basename(key), []).append(key)
        return cls(frozenset(listed), {name: tuple(found) for name, found in by_name.items()})


def resolve_link(target: str, index: KeyIndex) -> tuple[str, str | None]:
    """(`resolved`, key) · (`ambiguous`, None) · (`broken`, None) for a placeholder's target.

    A target that is a key names that page. Otherwise its last segment is matched against every
    key's last segment, ignoring case (a wiki link by name): one match names that page, more are
    ambiguous, none is broken.
    """
    if target in index.keys:
        return RESOLVED, target
    name = _basename(target)
    matches = index.by_name.get(name, ()) if name else ()
    if len(matches) == 1:
        return RESOLVED, matches[0]
    return (AMBIGUOUS if matches else BROKEN), None


# --- recommendation ---


def _sidebar(value: object, keys: set[str], issues: list[Issue]) -> tuple[SidebarItem, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        issues.append(Issue("sidebar", "not_list"))
        return ()
    items: list[SidebarItem] = []
    for i, raw in enumerate(value):
        data = _object(raw, f"sidebar[{i}]", issues)
        if data is None:
            continue
        issues.extend(_unknown(data, _SIDEBAR_FIELDS, f"sidebar[{i}]"))
        title = _text(data.get("title"), f"sidebar[{i}].title", issues, TITLE_MAX_LENGTH, True)
        key = _text(data.get("key"), f"sidebar[{i}].key", issues, KEY_MAX_LENGTH, True)
        if key is not None and key not in keys:
            issues.append(Issue(f"sidebar[{i}].key", "not_found"))
        elif title is not None and key is not None:
            items.append(SidebarItem(title, key))
    return tuple(items)


def _types(value: object, issues: list[Issue]) -> tuple[str, ...]:
    data = None if value is None else _object(value, "types", issues)
    if data is None:
        return ()
    issues.extend(_unknown(data, _TYPES_FIELDS, "types"))
    return _texts(data.get("enable"), "types.enable", issues, META_TEXT_MAX_LENGTH)


def _tasks(value: object, issues: list[Issue]) -> bool:
    data = None if value is None else _object(value, "tasks", issues)
    if data is None:
        return False
    issues.extend(_unknown(data, _TASKS_FIELDS, "tasks"))
    flag = data.get("from_checkboxes", False)
    if not isinstance(flag, bool):
        issues.append(Issue("tasks.from_checkboxes", "not_boolean"))
        return False
    return flag


def _override(data: Mapping[str, object], where: str, issues: list[Issue]) -> dict[str, str | None]:
    """The fields one `pages.map` entry sets — present means "set", `parent: null` = top level."""
    found: dict[str, str | None] = {}
    if "parent" in data:
        raw = data["parent"]
        found["parent"] = None if raw is None else _key(raw, f"{where}.parent", issues)
    if "title" in data:
        found["title"] = _text(data["title"], f"{where}.title", issues, TITLE_MAX_LENGTH, True)
    if "kind" in data:
        found["kind"] = _kind(data["kind"], f"{where}.kind", issues)
    if "summary" in data:
        limit = SUMMARY_MAX_LENGTH
        found["summary"] = _text(data["summary"], f"{where}.summary", issues, limit, False)
    return found


def _page_map(
    value: object, keys: set[str], issues: list[Issue]
) -> tuple[dict[str, dict[str, str | None]], set[str]]:
    data = None if value is None else _object(value, "pages", issues)
    if data is None:
        return {}, set()
    issues.extend(_unknown(data, _REC_PAGES_FIELDS, "pages"))
    entries = data.get("map", [])
    if not isinstance(entries, list):
        issues.append(Issue("pages.map", "not_list"))
        return {}, set()
    overrides: dict[str, dict[str, str | None]] = {}
    skip: set[str] = set()
    for i, raw in enumerate(entries):
        entry = _object(raw, f"pages.map[{i}]", issues)
        key = None if entry is None else _key(entry.get("key"), f"pages.map[{i}].key", issues)
        if entry is None or key is None:
            continue
        where = _at(f"pages.map[{i}]", key)
        issues.extend(_unknown(entry, _MAP_FIELDS, where))
        if key not in keys or key in overrides:
            issues.append(Issue(f"{where}.key", "not_found" if key not in keys else "duplicate"))
            continue
        overrides[key] = _override(entry, where, issues)
        flag = entry.get("skip", False)
        if not isinstance(flag, bool):
            issues.append(Issue(f"{where}.skip", "not_boolean"))
        elif flag:
            skip.add(key)
    return overrides, skip


def _plan_checks(manifest: Manifest, recommendation: Recommendation) -> list[Issue]:
    """The tree the recommendation would make: parents that exist, are imported and do not loop."""
    keys = set(manifest.keys())
    issues: list[Issue] = []
    planned = planned_pages(manifest, recommendation)
    for page in planned:
        if page.parent is None:
            continue
        where = f"{_at('pages.map', page.key)}.parent"
        if page.parent == page.key:
            issues.append(Issue(where, "self"))
        elif page.parent not in keys:
            issues.append(Issue(where, "not_found"))
        elif page.parent in recommendation.skip:
            issues.append(Issue(where, "parent_skipped"))
    if not issues:
        found = cycle_keys(parents_of(planned))
        issues += [Issue(f"{_at('pages.map', key)}.parent", "cycle") for key in found]
    return issues


def parse_recommendation(data: object, manifest: Manifest) -> Recommendation:
    """The checked recommendation for `manifest`; `BundleError` listing every problem otherwise."""
    issues: list[Issue] = []
    top = _object(data, "recommendation", issues)
    if top is None or not _format(top, RECOMMENDATION_FORMAT, RECOMMENDATION_FAMILY, issues):
        raise BundleError("the recommendation", issues)
    issues.extend(_unknown(top, _RECOMMENDATION_FIELDS, "recommendation"))
    keys = set(manifest.keys())
    overrides, skip = _page_map(top.get("pages"), keys, issues)
    recommendation = Recommendation(
        types_enable=_types(top.get("types"), issues),
        sidebar=_sidebar(top.get("sidebar"), keys, issues),
        overrides=overrides,
        skip=frozenset(skip),
        from_checkboxes=_tasks(top.get("tasks"), issues),
    )
    if not issues:
        issues = _plan_checks(manifest, recommendation)
    if issues:
        raise BundleError("the recommendation", issues)
    return recommendation


def planned_pages(
    manifest: Manifest, recommendation: Recommendation | None = None
) -> list[PlannedPage]:
    """The pages to write, in manifest order: skipped ones left out, overrides applied."""
    chosen = recommendation or Recommendation()
    planned: list[PlannedPage] = []
    for page in manifest.pages:
        if page.key in chosen.skip:
            continue
        values: dict[str, str | None] = {
            "parent": page.parent,
            "title": page.title,
            "kind": page.kind,
            "summary": page.summary,
        }
        values.update(chosen.overrides.get(page.key, {}))
        title = values["title"] or page.title
        planned.append(
            PlannedPage(
                page.key, title, page.origin, values["parent"], values["kind"], values["summary"]
            )
        )
    return planned
