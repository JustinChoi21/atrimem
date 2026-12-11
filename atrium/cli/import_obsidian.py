"""`atrium import survey · convert · todo` — an Obsidian vault into an import bundle (#83).

The steps before `atrium import plan` (`atrium/cli/imports.py`), all outside the database:

- `survey --from obsidian <vault>` prints the vault's structure only — the folder tree and note
  counts, sizes, front matter keys, link and checkbox counts. It writes nothing and prints no note
  text; the paths it names go through `shown`.
- `convert --from obsidian <vault> --out <bundle>` writes a bundle (`atrium.import/1`) and leaves
  the vault as it was. The tree: one root page; under it a page for every folder that holds notes
  (the area folders first, then their sub-folders) and a page for every note. An area page (a top
  folder) has no body — its `overview.md` is a page under it. A sub-folder's `overview.md` is that
  folder's page body (titles may repeat); a sub-folder without one is a page with no body. The top
  `index.md` and `overview.md` are the root's body; `log.md` and the other top notes are pages
  under the root. Front matter: `title` → the title, `category`
  is dropped, `sources` → the page's sources (external references "Source"), the file's place →
  its origin ("Imported from"); everything else (created · updated · status · tags · aliases ·
  related · …) is listed under `## Source metadata` at the end of the body, `related` as links.
  Wiki links become the bundle's placeholders (`atrium/cli/obsidian_text.py`); a broken or ambiguous
  link stays `[[…]]` text and is reported. Checkboxes stay in the body as written. Bare `W-n` ·
  `T-n` text (`Form W-2`) is the source's, not Atrium's: it is escaped to `W\\-2` — plain text that
  neither links nor mentions (`atrium/core/domain/references.py`) — and counted in the report; with
  `--keep-ids` (a vault that really names Atrium objects) it is counted and kept (#101).
- `todo <bundle>` prints, as JSON, the pages that still have no kind or summary with the first
  600 characters of each body — the user's AI reads it and writes `pages.map` of a structure
  recommendation. Fill it before applying: one Undo takes the whole import back only then.

Every key, path, link target and title these print goes through `shown` (ADR-019 ⑧): a line
holding a sensitive value is printed as `[redacted:<kind>]`, a control or direction character as
`?`. An excerpt is hidden whole when its page holds a sensitive value anywhere (`excerpt`).
Files are read up to the bundle's body limit, as UTF-8 with or without a byte order mark, never
through a link, and folders and files whose names start with `.` are not read.
"""

import argparse
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import atrium.cli.obsidian_text as text
from atrium.cli.imports import (
    BODY_FILE_MAX_BYTES,
    MAX_LISTED,
    TEXT_ENCODING,
    Bundle,
    ImportCommandError,
    bundle_folder,
    issue_lines,
    read_bundle,
    read_recommendation,
)
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.domain.boundary import find_sensitive
from atrium.core.domain.import_bundle import (
    BUNDLE_FORMAT,
    EXT_ID_MAX_LENGTH,
    MANIFEST_NAME,
    META_TEXT_MAX_LENGTH,
    PAGE_KINDS,
    RECOMMENDATION_FORMAT,
    SUMMARY_MAX_LENGTH,
    TITLE_MAX_LENGTH,
    BundleError,
    Recommendation,
    body_path,
    import_ref_id,
    key_problem,
    levels,
    nfc,
    parse_manifest,
    planned_pages,
    shown,
    too_deep,
)
from atrium.core.domain.import_plan import BODY_MAX_LENGTH, LONG_BODY_LENGTH
from atrium.core.domain.page import MAX_PAGE_DEPTH
from atrium.core.domain.references import escape_references
from atrium.core.domain.sections import fence_lines

SOURCES = ("obsidian",)
COMMANDS = ("survey", "convert", "todo")
SOURCE_KIND = "obsidian"
ROOT_KEY = "index"  # the root page's key — the top `index.md` is its body
ROOT_ORIGIN = "."  # the root page stands for the vault's top folder
ROOT_NOTES = ("index", "overview")  # top notes that are the root's body, in this order
FOLDER_NOTE = "overview"
SOURCE_METADATA = "## Source metadata"
TITLE_KEY, SOURCES_KEY, RELATED_KEY, ALIASES_KEY = "title", "sources", "related", "aliases"
DROPPED_KEYS = frozenset({"category"})
META_TEXT_KEYS = ("created", "updated", "status")
META_LIST_KEYS = ("tags", "aliases")
SOURCE_MAX_LENGTH = EXT_ID_MAX_LENGTH * 10  # what the manifest takes for one source
EXCERPT_LENGTH = 600
TODO_FORMAT = "atrium.import-todo/1"
SHORT_NOTE = 1_000  # survey's smallest size band (characters)
MAX_TREE_LINES = 300
RENAME_START = 2  # the first suffix a doubled key gets: `Projects (2)`
JSON_INDENT = 2
LEFT_OUT_BAD_NAME, LEFT_OUT_TOO_LONG = "bad_name", "path_too_long"
NOT_READ_LINK, NOT_READ_LARGE, NOT_READ_ENCODING = "link", "too_large", "not_utf8"
LABEL_MAX_LENGTH = 40  # the manifest's root label rule (atrium/core/domain/import_bundle.py)
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
_LABEL_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
_CHECKBOX = re.compile(r"\s*[-*+] \[(?P<mark>[ xX])\] ")
_SPACES = re.compile(r"[\x00-\x1f\x7f\s]+")


class ObsidianError(ValueError):
    """The vault or the output folder cannot be used — the message says why."""


# --- reading the vault ---


@dataclass(frozen=True, slots=True)
class Note:
    path: str  # relative POSIX path without `.md`, NFC — `Projects/Alpha/plan`
    origin: str  # the file's relative path — `Projects/Alpha/plan.md` (spaces around it dropped)
    text: str  # line breaks as `\n`

    @property
    def folder(self) -> str:
        return text.folder_of(self.path)

    @property
    def name(self) -> str:
        return text.name_of(self.path)


@dataclass(slots=True)
class Vault:
    root: Path
    notes: list[Note] = field(default_factory=list)
    files: list[str] = field(default_factory=list)  # files that are not notes
    not_read: list[tuple[str, str]] = field(default_factory=list)  # (path, why)


def _named(note: Note, name: str) -> bool:
    """Whether the note's file is `name.md`, case ignored (`Overview.md` is an overview too)."""
    return note.name.casefold() == name


def _hidden(name: str) -> bool:
    return name.startswith(".")


def _read_note(path: Path, relative: str, vault: Vault) -> None:
    with path.open("rb") as handle:
        data = handle.read(BODY_FILE_MAX_BYTES + 1)
    if len(data) > BODY_FILE_MAX_BYTES:
        vault.not_read.append((relative, NOT_READ_LARGE))
        return
    try:
        decoded = data.decode(TEXT_ENCODING)
    except UnicodeDecodeError:
        vault.not_read.append((relative, NOT_READ_ENCODING))
        return
    lines = decoded.replace("\r\n", "\n").replace("\r", "\n")
    path_key = note_path(relative[: -len(text.NOTE_SUFFIX)])
    vault.notes.append(Note(path_key, relative.strip(), lines))


def note_path(relative: str) -> str:
    """A note's path as a key: each folder and file name without the spaces around it, as the
    manifest reads a key (`Area /x ` → `Area/x`). The file's own path stays its origin."""
    return "/".join(part.strip() for part in relative.split("/"))


def _read_file(path: Path, relative: str, vault: Vault) -> None:
    if path.is_symlink():
        vault.not_read.append((relative, NOT_READ_LINK))
    elif not path.is_file():
        return
    elif relative.casefold().endswith(text.NOTE_SUFFIX):
        _read_note(path, relative, vault)
    else:
        vault.files.append(relative)


def read_vault(root: Path) -> Vault:
    """Every note under `root` (links are not followed, hidden names are skipped)."""
    if not root.is_dir():
        raise ObsidianError(f"no vault at {root} — expected a folder of notes")
    vault = Vault(root)
    for directory, folders, names in os.walk(root):
        here = Path(directory)
        relative = here.relative_to(root)
        kept = []
        for name in sorted(folders):
            if _hidden(name):
                continue
            if (here / name).is_symlink():
                vault.not_read.append((nfc((relative / name).as_posix()), NOT_READ_LINK))
            else:
                kept.append(name)
        folders[:] = kept
        for name in sorted(names):
            if not _hidden(name):
                _read_file(here / name, nfc((relative / name).as_posix()), vault)
    vault.notes.sort(key=lambda note: note.path)
    return vault


@dataclass(frozen=True, slots=True)
class Parsed:
    note: Note
    front: Mapping[str, text.FrontValue]
    body: str  # after the front matter — the whole text when it is unreadable
    has_front: bool
    unreadable: bool


def parse_note(note: Note) -> Parsed:
    block, rest = text.split_front_matter(note.text)
    if block is None:
        return Parsed(note, {}, note.text, False, False)
    values = text.parse_front_matter(block)
    if values is None:
        return Parsed(note, {}, note.text, True, True)
    return Parsed(note, values, rest, True, False)


def _front(parsed: Parsed, name: str) -> text.FrontValue | None:
    """A front matter value by its key, case ignored."""
    for key, value in parsed.front.items():
        if key.casefold() == name:
            return value
    return None


def note_index(vault: Vault, parsed: Sequence[Parsed]) -> text.NoteIndex:
    aliases = {p.note.path: text.as_list(_front(p, ALIASES_KEY)) for p in parsed}
    return text.NoteIndex.of(aliases, vault.files, vault.root.resolve().name)


def folders_of(notes: Sequence[Note]) -> list[str]:
    """Every folder that holds a note, directly or below — the top folder (`""`) left out."""
    found: set[str] = set()
    for note in notes:
        parts = note.path.split("/")[:-1]
        found.update("/".join(parts[: end + 1]) for end in range(len(parts)))
    return sorted(found)


def prose_lines(body: str) -> list[str]:
    return [line for line, in_fence in fence_lines(body) if not in_fence]


# --- survey ---


@dataclass(slots=True)
class Survey:
    notes: int = 0
    folders: dict[str, int] = field(default_factory=dict)  # folder → notes directly in it
    files: Counter[str] = field(default_factory=Counter)  # extension → count
    not_read: list[tuple[str, str]] = field(default_factory=list)
    sizes: list[int] = field(default_factory=list)
    over_max: list[str] = field(default_factory=list)
    with_front: int = 0
    unreadable: list[str] = field(default_factory=list)
    keys: Counter[str] = field(default_factory=Counter)
    links: text.LinkCount = field(default_factory=text.LinkCount)
    checkboxes: Counter[str] = field(default_factory=Counter)  # open · done
    overviews: int = 0
    shared_names: int = 0


def _count_note(found: Survey, parsed: Parsed, index: text.NoteIndex) -> None:
    note = parsed.note
    found.sizes.append(len(note.text))
    if len(note.text) > BODY_MAX_LENGTH:
        found.over_max.append(note.path)
    found.with_front += int(parsed.has_front)
    if parsed.unreadable:
        found.unreadable.append(note.path)
    found.keys.update(key.casefold() for key in parsed.front)
    context = text.LinkContext(note.path, note.folder, index, lambda path: path, found.links)
    text.rewrite_links(parsed.body, context)  # counted, the text is not kept
    for line in prose_lines(parsed.body):
        checkbox = _CHECKBOX.match(line)
        if checkbox is not None:
            found.checkboxes["open" if checkbox["mark"] == " " else "done"] += 1


def survey(vault: Vault) -> Survey:
    """The vault's structure in numbers — no note text is kept."""
    parsed = [parse_note(note) for note in vault.notes]
    index = note_index(vault, parsed)
    found = Survey(notes=len(vault.notes), not_read=sorted(vault.not_read))
    found.folders = {folder: 0 for folder in ["", *folders_of(vault.notes)]}
    for item in parsed:
        found.folders[item.note.folder] += 1
        _count_note(found, item, index)
    found.files = Counter(Path(name).suffix.casefold() or "(none)" for name in vault.files)
    found.overviews = sum(1 for note in vault.notes if _named(note, FOLDER_NOTE) and note.folder)
    names = Counter(note.name.casefold() for note in vault.notes)
    found.shared_names = sum(1 for count in names.values() if count > 1)
    return found


def _listed(items: Sequence[str]) -> list[str]:
    lines = [f"    {shown(item)}" for item in items[:MAX_LISTED]]
    if len(items) > MAX_LISTED:
        lines.append(f"    … and {len(items) - MAX_LISTED} more")
    return lines


def _tree(folders: Mapping[str, int]) -> list[str]:
    lines = []
    for folder, count in sorted(folders.items()):
        depth = folder.count("/") + 1 if folder else 0
        name = f"{text.name_of(folder)}/" if folder else "(top)"
        lines.append(f"  {'  ' * depth}{shown(name)}  {count}")
    if len(lines) > MAX_TREE_LINES:
        return [*lines[:MAX_TREE_LINES], f"  … and {len(lines) - MAX_TREE_LINES} more"]
    return lines


def _bands(sizes: Sequence[int]) -> str:
    edges = (SHORT_NOTE, LONG_BODY_LENGTH, BODY_MAX_LENGTH)
    counts = [0] * (len(edges) + 1)
    for size in sizes:
        counts[sum(1 for edge in edges if size > edge)] += 1
    return (
        f"  up to {edges[0]:,}: {counts[0]} · up to {edges[1]:,}: {counts[1]} · "
        f"up to {edges[2]:,}: {counts[2]} · over {edges[2]:,}: {counts[3]}"
    )


def _survey_links(found: Survey) -> list[str]:
    links = found.links
    return [
        "links",
        f"  wiki links: {links.links} (embeds: {links.embeds})",
        f"  to notes: {links.resolved} · broken: {len(links.of(text.BROKEN))} · "
        f"ambiguous: {len(links.of(text.AMBIGUOUS))} · to other files: {links.files} · "
        f"in-page: {links.in_page} · to the note they are in: {len(links.of(text.SELF))}",
        f"  markdown links to .md files: {links.markdown} (to notes: {links.markdown_resolved} · "
        f"not found: {links.markdown - links.markdown_resolved})",
    ]


def survey_lines(vault: Vault, found: Survey) -> list[str]:
    keys = " · ".join(f"{shown(key)} {count}" for key, count in found.keys.most_common())
    files = ", ".join(f"{ext} {count}" for ext, count in sorted(found.files.items()))
    not_read = [f"{path} ({why})" for path, why in found.not_read]
    return [
        f"import survey: {vault.root} ({SOURCE_KIND}) — {found.notes} note(s) in "
        f"{len(found.folders) - 1} folder(s) · nothing was written, no note text is shown",
        "folders (notes directly inside)",
        *_tree(found.folders),
        f"other files: {sum(found.files.values())}" + (f" ({files})" if files else ""),
        f"not read: {len(not_read)} (links are not followed; too large or not UTF-8)",
        *_listed(not_read),
        "sizes (characters)",
        _bands(found.sizes),
        f"  largest: {max(found.sizes, default=0):,}",
        f"  over {BODY_MAX_LENGTH:,} (split before applying): {len(found.over_max)}",
        *_listed(found.over_max),
        "front matter",
        f"  notes with it: {found.with_front} · unreadable: {len(found.unreadable)}",
        *_listed(found.unreadable),
        f"  keys: {keys or 'none'}",
        *_survey_links(found),
        "checkboxes",
        f"  open: {found.checkboxes['open']} · done: {found.checkboxes['done']}",
        "names",
        f"  folders with {FOLDER_NOTE}.md: {found.overviews} · "
        f"file names used by more than one note: {found.shared_names}",
    ]


# --- convert: which pages, under which keys ---


ROOT, FOLDER, NOTE_PAGE = "root", "folder", "note"


@dataclass(slots=True)
class Slot:
    """One page to be: the root, a folder or a note, and the notes its body comes from."""

    path: str  # vault path: "" for the root, a folder's path, a note's path
    role: str
    origin: str
    parent: str | None  # the vault path of the page above
    sources: list[Parsed] = field(default_factory=list)
    key: str = ""
    name: str = ""  # a folder's title when it has none: its name, after any folded into it


@dataclass(slots=True)
class ConvertReport:
    pages: Counter[str] = field(default_factory=Counter)  # root · folder · note
    links: text.LinkCount = field(default_factory=text.LinkCount)
    over_max: list[str] = field(default_factory=list)
    long: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    meta_dropped: list[str] = field(default_factory=list)  # "key: field"
    renamed: list[str] = field(default_factory=list)  # "origin → key"
    left_out: list[str] = field(default_factory=list)  # "origin (why)"
    not_read: list[str] = field(default_factory=list)
    folded: list[str] = field(default_factory=list)  # folders folded into the one below
    deepest: int = 0
    too_deep: list[str] = field(default_factory=list)  # keys deeper than the page tree allows
    checkboxes: int = 0
    keep_ids: bool = False  # `--keep-ids`: `W-n` · `T-n` text stays references (#101)
    ids: int = 0  # bare `W-n` · `T-n` in the bodies — escaped unless `keep_ids`
    id_pages: int = 0


def foldable(notes: Sequence[Note]) -> set[str]:
    """Sub-folders that hold no note of their own and just one folder: each is folded into the
    folder below it (`Old/2024/q1` with notes only in `q1` is one page "Old / 2024 / q1"), so a
    chain of empty folders does not use up the tree's levels. Area folders are never folded."""
    folders = folders_of(notes)
    with_notes = {note.folder for note in notes}
    children = Counter(text.folder_of(path) for path in folders if "/" in path)
    return {
        path for path in folders if "/" in path and path not in with_notes and children[path] == 1
    }


def _folder_slot(path: str, folded: set[str]) -> Slot:
    names = [text.name_of(path)]
    above = text.folder_of(path)
    while above in folded:
        names.insert(0, text.name_of(above))
        above = text.folder_of(above)
    slot = Slot(path, FOLDER, path, text.folder_of(path) if "/" in path else "")
    slot.name = " / ".join(names)
    return slot


def _slots(parsed: Sequence[Parsed], folded: set[str]) -> list[Slot]:
    """Root first, then folders, then notes — each after the page above it."""
    root = Slot("", ROOT, ROOT_ORIGIN, None)
    folders = {
        path: _folder_slot(path, folded)
        for path in folders_of([p.note for p in parsed])
        if path not in folded
    }
    notes: list[Slot] = []
    top = [p for p in parsed if not p.note.folder]
    root.sources = [p for name in ROOT_NOTES for p in top if _named(p.note, name)]
    for item in parsed:
        note = item.note
        if not note.folder and any(_named(note, name) for name in ROOT_NOTES):
            continue
        if "/" in note.folder and _named(note, FOLDER_NOTE):  # not an area's: areas stay empty
            folders[note.folder].sources = [item]
            continue
        notes.append(Slot(note.path, NOTE_PAGE, note.origin, note.folder, [item]))
    return [root, *folders.values(), *notes]


def _assign_keys(slots: Sequence[Slot], label: str, report: ConvertReport) -> list[Slot]:
    """Each kept slot's key: its path (the root `index`); a key another one already holds, case
    ignored, gets ` (2)`, ` (3)` …. A path that cannot be a key, or whose reference would be too
    long, is left out."""
    taken: set[str] = set()
    kept: list[Slot] = []
    for slot in slots:
        base = ROOT_KEY if slot.role == ROOT else slot.path
        key, number = base, RENAME_START
        while key.casefold() in taken:
            key, number = f"{base} ({number})", number + 1
        why = LEFT_OUT_BAD_NAME if key_problem(key) else None
        if len(import_ref_id(label, slot.origin)) > EXT_ID_MAX_LENGTH:
            why = LEFT_OUT_TOO_LONG
        if why is not None:
            report.left_out.append(f"{slot.origin} ({why})")
            continue
        if key != base:
            report.renamed.append(f"{slot.origin} → {key}")
        slot.key = key
        taken.add(key.casefold())
        kept.append(slot)
    return kept


def _parent_key(slot: Slot, keys: Mapping[str, str]) -> str | None:
    """The key of the nearest kept page above — a left-out folder's pages move up."""
    current = slot.parent
    while current is not None:
        if current in keys:
            return keys[current]
        current = None if not current else (text.folder_of(current) if "/" in current else "")
    return None


# --- convert: one page's fields ---


def _one_line(value: str, limit: int) -> str:
    return _SPACES.sub(" ", value).strip()[:limit].strip()


def _title(slot: Slot, label: str) -> str:
    for parsed in slot.sources:
        title = text.as_text(_front(parsed, TITLE_KEY))
        if not title:
            continue
        if slot.role != NOTE_PAGE and title.casefold() == FOLDER_NOTE:
            continue  # an overview titled "Overview" — the folder's name says more
        cleaned = _one_line(title, TITLE_MAX_LENGTH)
        if cleaned:
            return cleaned
    name = label if slot.role == ROOT else slot.name or text.name_of(slot.path)
    return _one_line(name, TITLE_MAX_LENGTH) or slot.key


def _merged_front(slot: Slot) -> dict[str, text.FrontValue]:
    """The front matter of the slot's notes — the first note wins a key, sources add up."""
    merged: dict[str, text.FrontValue] = {}
    sources: list[str] = []
    for parsed in slot.sources:
        for key, value in parsed.front.items():
            folded = key.casefold()
            if folded == SOURCES_KEY:
                sources += text.as_list(value, split=False)
            elif folded not in {k.casefold() for k in merged}:
                merged[key] = value
    if sources:
        merged[SOURCES_KEY] = tuple(dict.fromkeys(sources))
    return merged


def _related_items(value: text.FrontValue) -> list[str]:
    """`related` as wiki links: written ones as they are (`[[a]], [[b|c, d]]` — commas inside a link
    do not split it), a bare name `a` as `[[a]]`."""
    items: list[str] = []
    for item in value if isinstance(value, tuple) else (value,):
        links = [match[0] for match in text.WIKILINK.finditer(item)]
        items += links or [f"[[{name}]]" for name in text.as_list(item)]
    return items


def _related(value: text.FrontValue, context: text.LinkContext) -> str:
    items = _related_items(value)
    return ", ".join(text.rewrite_line(item, context) for item in items)


def _metadata(front: Mapping[str, text.FrontValue], context: text.LinkContext) -> str:
    lines = []
    for key, value in front.items():
        folded = key.casefold()
        if folded in {TITLE_KEY, SOURCES_KEY} or folded in DROPPED_KEYS:
            continue
        shown_value = (
            _related(value, context) if folded == RELATED_KEY else text.as_text(value) or ""
        )
        lines.append(f"- {_one_line(key, META_TEXT_MAX_LENGTH)}: {shown_value}")
    return f"{SOURCE_METADATA}\n\n" + "\n".join(lines) + "\n" if lines else ""


def _meta(
    front: Mapping[str, text.FrontValue], key: str, report: ConvertReport
) -> dict[str, object]:
    """The manifest's `meta` — a value it cannot hold is left in Source metadata only."""
    folded = {name.casefold(): value for name, value in front.items()}
    meta: dict[str, object] = {}
    for name in META_TEXT_KEYS:
        value = text.as_text(folded.get(name))
        if value and len(_one_line(value, META_TEXT_MAX_LENGTH + 1)) <= META_TEXT_MAX_LENGTH:
            meta[name] = _one_line(value, META_TEXT_MAX_LENGTH)
        elif value:
            report.meta_dropped.append(f"{key}: {name}")
    for name in META_LIST_KEYS:
        items = [
            _one_line(item, META_TEXT_MAX_LENGTH + 1) for item in text.as_list(folded.get(name))
        ]
        fitting = [item for item in items if item and len(item) <= META_TEXT_MAX_LENGTH]
        if len(fitting) < len(items):
            report.meta_dropped.append(f"{key}: {name}")
        if fitting:
            meta[name] = fitting
    return meta


def _sources(front: Mapping[str, text.FrontValue]) -> list[str]:
    found = [_one_line(item, SOURCE_MAX_LENGTH) for item in text.as_list(front.get(SOURCES_KEY))]
    return [item for item in found if item]


@dataclass(frozen=True, slots=True)
class Converter:
    """What every page's conversion shares: the vault's index and the note → key map."""

    label: str
    index: text.NoteIndex
    key_of_note: Mapping[str, str]
    report: ConvertReport

    def context(self, slot: Slot, folder: str) -> text.LinkContext:
        return text.LinkContext(
            slot.key, folder, self.index, self.key_of_note.get, self.report.links
        )

    def body(self, slot: Slot, front: Mapping[str, text.FrontValue]) -> str:
        parts = [
            text.rewrite_links(p.body, self.context(slot, p.note.folder)).strip("\n")
            for p in slot.sources
        ]
        context = self.context(slot, slot.sources[0].note.folder if slot.sources else "")
        parts.append(_metadata(front, context).strip("\n"))
        body = "\n\n".join(part for part in parts if part)
        return self.plain_ids(f"{body}\n" if body else "")

    def plain_ids(self, body: str) -> str:
        """`body` with its bare `W-n` · `T-n` escaped (`W\\-2`) so Atrium neither links nor
        mentions them — a source's `Form W-2` is not Atrium's W-2 (#101). `--keep-ids` counts
        them and leaves them as references."""
        escaped, found = escape_references(body)
        self.report.ids += found
        self.report.id_pages += int(found > 0)
        return body if self.report.keep_ids else escaped


def _page(
    slot: Slot, keys: Mapping[str, str], converter: Converter
) -> tuple[dict[str, object], str]:
    report = converter.report
    front = _merged_front(slot)
    body = converter.body(slot, front)
    report.unreadable += [slot.key for p in slot.sources if p.unreadable][:1]
    if len(body) > BODY_MAX_LENGTH:
        report.over_max.append(slot.key)
    elif len(body) > LONG_BODY_LENGTH:
        report.long.append(slot.key)
    report.checkboxes += sum(1 for line in prose_lines(body) if _CHECKBOX.match(line))
    entry: dict[str, object] = {
        "key": slot.key,
        "title": _title(slot, converter.label),
        "parent": _parent_key(slot, keys),
        "origin": slot.origin,
    }
    sources = _sources(front)
    meta = _meta(front, slot.key, report)
    entry.update({"sources": sources} if sources else {})
    entry.update({"meta": meta} if meta else {})
    report.pages[slot.role] += 1
    return entry, body


@dataclass(frozen=True, slots=True)
class Converted:
    label: str
    manifest: dict[str, object]
    bodies: dict[str, str]
    report: ConvertReport


def root_label(vault: Path, given: str | None) -> str:
    """`--label`, else the vault folder's name with other characters as `-`."""
    if given is None:
        label = _LABEL_UNSAFE.sub("-", vault.resolve().name).strip("-._")[:LABEL_MAX_LENGTH]
    else:
        label = given
    if not _LABEL.fullmatch(label):
        raise ObsidianError(
            "the root label must be 1 to 40 letters, digits, '.', '_' or '-' and start with a "
            "letter or digit — give one with --label"
        )
    return label


def convert(vault: Vault, label: str, keep_ids: bool = False) -> Converted:
    """The bundle for `vault` — checked against the format before it is returned. Bare `W-n` ·
    `T-n` text is escaped to plain text unless `keep_ids` (#101)."""
    not_read = [f"{path} ({why})" for path, why in sorted(vault.not_read)]
    report = ConvertReport(not_read=not_read, keep_ids=keep_ids)
    parsed = [parse_note(note) for note in vault.notes]
    folded = foldable(vault.notes)
    report.folded = sorted(folded)
    slots = _assign_keys(_slots(parsed, folded), label, report)
    keys = {slot.path: slot.key for slot in slots}
    key_of_note = {p.note.path: slot.key for slot in slots for p in slot.sources}
    converter = Converter(label, note_index(vault, parsed), key_of_note, report)
    entries, bodies = [], {}
    for slot in slots:
        entry, body = _page(slot, keys, converter)
        entries.append(entry)
        bodies[slot.key] = body
    manifest: dict[str, object] = {
        "format": BUNDLE_FORMAT,
        "source": {"kind": SOURCE_KIND, "root_label": label},
        "pages": entries,
    }
    _check_round_trip(entries, manifest)
    parents = {str(entry["key"]): _optional(entry["parent"]) for entry in entries}
    report.deepest = max(levels(parents).values(), default=0)
    report.too_deep = too_deep(parents)
    return Converted(label, manifest, bodies, report)


def _optional(value: object) -> str | None:
    return None if value is None else str(value)


def _check_round_trip(entries: Sequence[Mapping[str, object]], manifest: object) -> None:
    """The manifest as `parse_manifest` reads it must name every page as written — a key, parent,
    origin or title it would read otherwise (spaces around it, another normal form) would make the
    bundle's body files and links miss. Either failure is a converter bug: nothing is written."""
    read = parse_manifest(manifest)
    for entry, page in zip(entries, read.pages, strict=True):
        written = (entry["key"], entry["parent"], entry["origin"], entry["title"])
        if written != (page.key, page.parent, page.origin, page.title):
            raise ObsidianError(f"page {shown(page.key)} would not be read as written")


def _inside(path: Path, other: Path) -> bool:
    return path == other or path.is_relative_to(other)


def write_bundle(out: Path, vault: Path, converted: Converted) -> None:
    """Write the bundle into `out` — a new or empty folder outside the vault."""
    target, source = out.resolve(), vault.resolve()
    if _inside(target, source) or _inside(source, target):
        raise ObsidianError(f"{out} and the vault must not hold one another")
    if out.is_symlink():
        raise ObsidianError(f"{out} is a link — give the folder itself (a new or empty one)")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ObsidianError(f"{out} is not an empty folder — choose a new one")
    out.mkdir(parents=True, exist_ok=True)
    for key, body in converted.bodies.items():
        path = out / body_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")
    manifest = json.dumps(converted.manifest, ensure_ascii=False, indent=JSON_INDENT)
    (out / MANIFEST_NAME).write_text(f"{manifest}\n", encoding="utf-8", newline="\n")


def _link_rows(report: ConvertReport, status: str) -> list[str]:
    return [f"{p.page} → {p.target}" for p in report.links.of(status)]


def _row(label: str, items: Sequence[str], note: str = "") -> list[str]:
    suffix = f"  ({note})" if note else ""
    return [f"  {label}: {len(items)}{suffix}", *_listed(items)]


def convert_lines(vault: Path, out: Path, converted: Converted) -> list[str]:
    report = converted.report
    links, pages = report.links, report.pages
    return [
        f"import convert: {vault} → {out} — {sum(pages.values())} page(s): {pages[ROOT]} root · "
        f"{pages[FOLDER]} folder(s) · {pages[NOTE_PAGE]} note(s) · the vault was not changed",
        f"  root label: {converted.label} · source: {SOURCE_KIND}",
        "links",
        f"  converted: {links.resolved} · to other files: {links.files} · in-page: "
        f"{links.in_page} (both kept as text)",
        f"  markdown links to notes: {links.markdown} (converted: {links.markdown_resolved} · "
        f"kept as they are: {links.markdown - links.markdown_resolved})",
        *_row("broken", _link_rows(report, text.BROKEN), "kept as [[…]] text"),
        *_row("ambiguous", _link_rows(report, text.AMBIGUOUS), "kept — write the folder path"),
        *_row("to notes left out", _link_rows(report, text.LEFT_OUT), "kept as [[…]] text"),
        *_row("to the page they are in", _link_rows(report, text.SELF), "converted — check them"),
        "size",
        *_row(f"over {BODY_MAX_LENGTH:,} characters", report.over_max, "split before applying"),
        *_row(f"over {LONG_BODY_LENGTH:,} characters", report.long, "report only"),
        "front matter",
        *_row("unreadable", report.unreadable, "kept in the body as it was"),
        *_row("values left in Source metadata only", report.meta_dropped, "too long"),
        "names",
        *_row("renamed", report.renamed, "two names would be one page"),
        *_row("left out", report.left_out),
        *_row("not read", report.not_read),
        *_row("folders folded into the one below", report.folded, "they held no note of their own"),
        "tree",
        f"  deepest level: {report.deepest} (limit {MAX_PAGE_DEPTH})",
        *_row("over the limit", report.too_deep, "move them up in the vault or the recommendation"),
        f"checkboxes kept in the bodies: {report.checkboxes}",
        _ids_line(report),
        f"next: atrium import todo {out} · atrium import plan {out}",
    ]


def _ids_line(report: ConvertReport) -> str:
    counted = f"{report.ids} in {report.id_pages} page(s)"
    if report.keep_ids:
        return f"W-n / T-n text kept as references: {counted} (--keep-ids — they link in Atrium)"
    return f"W-n / T-n text escaped: {counted} (plain text in Atrium — --keep-ids keeps them)"


# --- todo ---


def excerpt(body: str, length: int = EXCERPT_LENGTH) -> str:
    """The first `length` characters of `body`. A body with a sensitive value anywhere — the page
    `atrium import plan` names under "sensitive values" — shows `[redacted:<kinds>]` only, so a
    value over several lines (a key block, `password:` and the value below it) never leaks; other
    bodies have each control or direction character as `?`."""
    kinds = [finding.kind.value for finding in find_sensitive(body)]
    if kinds:
        return f"[redacted:{','.join(kinds)}]"
    return "\n".join(shown(line) for line in body[:length].split("\n"))


def todo_document(bundle: Bundle, recommendation: Recommendation | None) -> dict[str, object]:
    """The pages still without a kind or a summary — skipped ones and filled ones left out."""
    pages = []
    for page in planned_pages(bundle.manifest, recommendation):
        missing = [
            name for name, value in (("kind", page.kind), ("summary", page.summary)) if not value
        ]
        if not missing:
            continue
        body = bundle.bodies.get(page.key, "")
        pages.append(
            {
                "key": shown(page.key),
                "title": shown(page.title),
                "parent": None if page.parent is None else shown(page.parent),
                "missing": missing,
                "length": len(body),
                "excerpt": excerpt(body),
            }
        )
    return {
        "format": TODO_FORMAT,
        "source": {"kind": bundle.manifest.source_kind, "root_label": bundle.manifest.root_label},
        "fill": {
            "format": RECOMMENDATION_FORMAT,
            "field": "pages.map",
            "kinds": list(PAGE_KINDS),
            "summary_max_length": SUMMARY_MAX_LENGTH,
            "check": "atrium import plan <bundle> --recommendation <file>",
            "when": "before applying — one Undo takes the whole import back only then",
        },
        "excerpt_length": EXCERPT_LENGTH,
        "pages": pages,
    }


# --- the command line (registered by atrium/cli/main.py) ---


def add_parsers(actions: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    survey_cmd = actions.add_parser("survey", help="structure of a source in numbers (reads only)")
    survey_cmd.add_argument("--from", dest="source", choices=SOURCES, required=True)
    survey_cmd.add_argument("vault", type=Path, help="the vault folder")
    convert_cmd = actions.add_parser("convert", help="turn a source into an import bundle")
    convert_cmd.add_argument("--from", dest="source", choices=SOURCES, required=True)
    convert_cmd.add_argument("vault", type=Path, help="the vault folder (left as it is)")
    convert_cmd.add_argument("--out", type=Path, required=True, help="a new or empty folder")
    convert_cmd.add_argument("--label", help="the root label (default: from the vault's name)")
    convert_cmd.add_argument(
        "--keep-ids",
        action="store_true",
        help="keep W-n / T-n text as references to Atrium objects (default: escape it as text)",
    )
    todo_cmd = actions.add_parser("todo", help="pages without kind or summary, as JSON")
    todo_cmd.add_argument("bundle", help="the bundle folder, or a batch name under imports/")
    todo_cmd.add_argument("--recommendation", type=Path, help="leave out what it already fills")


def _lines(folder: DataFolder, args: argparse.Namespace) -> list[str]:
    command = args.import_command
    if command == "survey":
        vault = read_vault(args.vault)
        return survey_lines(vault, survey(vault))
    if command == "convert":
        vault = read_vault(args.vault)
        converted = convert(vault, root_label(args.vault, args.label), args.keep_ids)
        write_bundle(args.out, args.vault, converted)
        return convert_lines(args.vault, args.out, converted)
    bundle = read_bundle(bundle_folder(folder, args.bundle))
    chosen = None
    if args.recommendation is not None:
        chosen = read_recommendation(args.recommendation, bundle.manifest)
    document = todo_document(bundle, chosen)
    return [json.dumps(document, ensure_ascii=False, indent=JSON_INDENT)]


def run(folder: DataFolder, args: argparse.Namespace) -> bool:
    """Run `import survey · convert · todo`; False with the reason on stderr when it cannot."""
    try:
        lines = _lines(folder, args)
    except BundleError as invalid:
        for line in issue_lines(invalid):
            print(f"atrium import {args.import_command}: {line}", file=sys.stderr)
        return False
    except (ObsidianError, ImportCommandError) as exc:
        print(f"atrium import {args.import_command}: {exc}", file=sys.stderr)
        return False
    for line in lines:
        print(line)
    return True
