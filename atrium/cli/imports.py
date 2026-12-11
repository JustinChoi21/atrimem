"""`atrium import plan` — preview what importing a bundle would do; writes nothing (#81 · ADR-019).
`atrium import apply` — write it as one undoable commit (#82); a dry run unless `--yes`.

The bundle is a folder holding `manifest.json` and `pages/<key>.md` — the format is
`atrium/core/domain/import_bundle.py`. A name is looked up as the batch `imports/<name>/` in the
data folder first, then as a path. With `--recommendation f.json` the plan follows the structure the
user's AI recommended (`atrium.structure-recommendation/1`). The database is opened read-only
(`atrium/core/store/page_audit.py`), so the plan cannot change it; the counts come from
`atrium/core/domain/import_plan.py`, the rules applying (#82) follows.

The report names pages by key and sensitive values by kind only — never a body or a value. Every
key, link target and file name it prints goes through `shown`: a sensitive value is hidden by kind
and control or direction characters (a terminal escape) become `?`. Files are read up to a size
limit, as UTF-8 with or without a byte order mark, and never through a link out of the bundle.

`apply` shows the writes first — what `page.import` will do, split pages and their parts included
(atrium/core/domain/import_apply.py) — with the same report rules. It refuses, with no override, a
bundle that holds any sensitive value, writes more than `MAX_IMPORT_PAGES` pages, makes the tree too
deep or sets a parent retracted in Atrium. Without `--yes` nothing is written and it says to take a
backup first. With `--yes` it runs `page.import` through the write function as the acting admin
(`--by`, or the only active admin) via the CLI with the importer's client; the command's
idempotency key is the digest of the writes, so the same import sent twice is a replay. One
console Undo of that commit takes the whole import back.
"""

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

import atrium.cli.users as users
from atrium.app.wiring import Assembled, Platform, assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.domain.import_apply import (
    MAX_IMPORT_PAGES,
    PARENT_RETRACTED,
    REF_TOO_LONG,
    SENSITIVE,
    TOO_DEEP,
    TOO_MANY,
    ImportOps,
    build_ops,
)
from atrium.core.domain.import_bundle import (
    AMBIGUOUS,
    BODY_SUFFIX,
    BROKEN,
    IMPORT_CLIENT,
    MANIFEST_NAME,
    PAGES_DIR,
    BundleError,
    Issue,
    Manifest,
    Recommendation,
    nfc,
    parse_manifest,
    parse_recommendation,
    shown,
)
from atrium.core.domain.import_plan import (
    BODY_MAX_LENGTH,
    CHANGED_IN_ATRIUM,
    CREATE,
    LONG_BODY_LENGTH,
    SELF_TARGET,
    SKIPPED_TARGET,
    UNCHANGED,
    UPDATE,
    Plan,
)
from atrium.core.domain.page import MAX_PAGE_DEPTH
from atrium.core.service import RejectCode, Rejected
from atrium.core.service.import_writes import IMPORT_ACTION, existing_pages
from atrium.core.store.entities import peek_number
from atrium.core.store.page_audit import open_read_only

MAX_LISTED = 20  # items shown under one line of the report; the rest are counted
UTF8_MAX_BYTES = 4  # one character is at most four bytes in UTF-8
BODY_FILE_FACTOR = 10  # a body may be this many times the page limit — the plan says to split it
BODY_FILE_MAX_BYTES = BODY_MAX_LENGTH * BODY_FILE_FACTOR * UTF8_MAX_BYTES  # 2,000,000
JSON_FILE_MAX_BYTES = 32 * 1024 * 1024  # a manifest or a recommendation
TEXT_ENCODING = "utf-8-sig"  # UTF-8, with or without a byte order mark
PAGE_PREFIX = "W"
CMD_PREFIX = "import-"  # the idempotency key is `import-<digest of the writes>`


class ImportCommandError(ValueError):
    """The bundle or the recommendation cannot be read — the message says which and why."""


@dataclass(frozen=True, slots=True)
class Bundle:
    path: Path
    manifest: Manifest
    bodies: dict[str, str]
    unlisted: list[str]  # body files under pages/ that the manifest does not name
    data: JsonValue = None  # the manifest as read — what `page.import` checks again


@dataclass(slots=True)
class _Files:
    """The body files under `pages/`, by key (NFC — a file system may hand back another form)."""

    found: dict[str, Path] = field(default_factory=dict)
    doubled: set[str] = field(default_factory=set)  # keys two file names normalize to
    linked_dirs: list[str] = field(default_factory=list)  # folders that are links (not followed)


def bundle_folder(folder: DataFolder, name: str) -> Path:
    """Where the bundle `name` is: an absolute path as it is; otherwise the batch `imports/<name>`
    in the data folder first, then `name` relative to the current folder."""
    given = Path(name)
    candidates = [given] if given.is_absolute() else [folder.imports_dir / name, given]
    for candidate in candidates:
        if (candidate / MANIFEST_NAME).is_file():
            return candidate
    raise ImportCommandError(
        f"no bundle at {name} — expected a folder with {MANIFEST_NAME} "
        f"(a batch under {folder.imports_dir}, or a path)"
    )


def _limited(path: Path, limit: int) -> bytes | None:
    """The file's bytes — None when it is longer than `limit` (never read past it)."""
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    return None if len(data) > limit else data


def _json(path: Path, what: str) -> JsonValue:
    try:
        data = _limited(path, JSON_FILE_MAX_BYTES)
        if data is None:
            raise BundleError(what, [Issue(path.name, "too_large")])
        loaded: JsonValue = json.loads(data.decode(TEXT_ENCODING))
        return loaded
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ImportCommandError(f"cannot read {what} {path}: {type(exc).__name__}") from exc


def _index(pages: Path) -> _Files:
    files = _Files()
    for directory, folders, names in os.walk(pages):  # links to folders are not followed
        here = Path(directory)
        relative = here.relative_to(pages)
        files.linked_dirs += [
            nfc((relative / f).as_posix()) for f in folders if (here / f).is_symlink()
        ]
        for name in names:
            if not name.endswith(BODY_SUFFIX):
                continue
            key = nfc((relative / name).as_posix()[: -len(BODY_SUFFIX)])
            if key in files.found:
                files.doubled.add(key)
            files.found[key] = here / name
    return files


def _body_file(key: str, files: _Files, pages: Path) -> tuple[Path | None, str | None]:
    """The file that holds `key`'s body, or the problem that stops it from being read."""
    if key in files.doubled:
        return None, "body_ambiguous"
    path = files.found.get(key)
    if path is None:
        through_link = any(key.startswith(f"{folder}/") for folder in files.linked_dirs)
        return None, "body_outside_bundle" if through_link else "body_missing"
    if not path.resolve().is_relative_to(pages.resolve()) or not path.is_file():
        return None, "body_outside_bundle" if path.is_symlink() else "body_missing"
    return path, None


def _body(key: str, files: _Files, pages: Path, issues: list[Issue]) -> str:
    where = f"pages {shown(key)}"
    path, problem = _body_file(key, files, pages)
    data = None if path is None else _limited(path, BODY_FILE_MAX_BYTES)
    if path is not None and data is None:
        problem = "body_too_large"
    if problem is not None or data is None:
        issues.append(Issue(where, problem or "body_missing"))
        return ""
    try:
        return data.decode(TEXT_ENCODING)
    except UnicodeDecodeError:
        issues.append(Issue(where, "body_not_utf8"))
        return ""


def _folder_problems(root: Path) -> list[Issue]:
    """`pages/` and `manifest.json` must be the bundle's own — not links out of it."""
    issues: list[Issue] = []
    inside = root.resolve()
    pages, manifest = root / PAGES_DIR, root / MANIFEST_NAME
    if pages.is_symlink() or (pages.exists() and not pages.resolve().is_relative_to(inside)):
        issues.append(Issue(PAGES_DIR, "outside_bundle"))
    if manifest.is_symlink() and not manifest.resolve().is_relative_to(inside):
        issues.append(Issue(MANIFEST_NAME, "outside_bundle"))
    return issues


def read_bundle(root: Path) -> Bundle:
    """The checked manifest and every body; `BundleError` when either is not as the format asks."""
    problems = _folder_problems(root)
    if problems:
        raise BundleError("the bundle", problems)
    data = _json(root / MANIFEST_NAME, "the manifest")
    manifest = parse_manifest(data)
    pages = root / PAGES_DIR
    files = _index(pages) if pages.is_dir() else _Files()
    issues: list[Issue] = []
    bodies = {page.key: _body(page.key, files, pages, issues) for page in manifest.pages}
    if issues:
        raise BundleError("the bundle", issues)
    unlisted = sorted(key for key in files.found if key not in bodies)
    return Bundle(root, manifest, bodies, unlisted, data)


def read_recommendation(path: Path, manifest: Manifest) -> Recommendation:
    return parse_recommendation(_json(path, "the recommendation"), manifest)


def recommendation_data(path: Path) -> JsonValue:
    """The recommendation as read — `page.import` checks it again."""
    return _json(path, "the recommendation")


def plan_bundle(db: Path, bundle: Bundle, recommendation: Recommendation | None) -> Plan:
    """The plan against the database at `db`, opened read-only — as applying would see it (split
    pages included)."""
    return preview(db, bundle, recommendation).plan


# --- the report ---


def _listed(items: list[str]) -> list[str]:
    """Each item on its own line, through `shown` — keys and file names come from the bundle."""
    lines = [f"    {shown(item)}" for item in items[:MAX_LISTED]]
    if len(items) > MAX_LISTED:
        lines.append(f"    … and {len(items) - MAX_LISTED} more")
    return lines


def _row(label: str, items: list[str], note: str = "") -> list[str]:
    suffix = f"  ({note})" if note else ""
    return [f"  {label}: {len(items)}{suffix}", *_listed(items)]


def _pages_part(plan: Plan) -> list[str]:
    def named(action: str) -> list[str]:
        keys = plan.actions.get(action, [])
        return [f"{shown(k)} → {plan.atrium_ids[k]}" for k in keys if k in plan.atrium_ids]

    return [
        "pages",
        f"  create: {plan.count(CREATE)}",
        *_row("update", named(UPDATE)),
        *_row("unchanged", named(UNCHANGED)),
        *_row("changed in Atrium", named(CHANGED_IN_ATRIUM), "skipped — Atrium's edit is kept"),
        *_row("in Atrium but not in the bundle", plan.not_in_bundle, "left as they are"),
        *_row("skipped by the recommendation", plan.skipped),
    ]


def _content_part(plan: Plan) -> list[str]:
    problems = {
        kind: [f"{shown(p.key)} → {p.target}" for p in plan.link_problems if p.problem == kind]
        for kind in (BROKEN, AMBIGUOUS, SKIPPED_TARGET, SELF_TARGET)
    }
    sensitive = [f"{shown(key)}: {', '.join(kinds)}" for key, kinds in plan.sensitive]
    return [
        "size",
        *_row(
            f"over {BODY_MAX_LENGTH:,} characters",
            plan.split_needed,
            "split into child pages when applied",
        ),
        *_row(f"over {LONG_BODY_LENGTH:,} characters", plan.long, "report only"),
        "links",
        f"  resolved: {plan.links_resolved}",
        *_row("broken", problems[BROKEN], "become plain text"),
        *_row("ambiguous", problems[AMBIGUOUS], "become plain text"),
        *_row("to skipped pages", problems[SKIPPED_TARGET], "become plain text"),
        *_row("to the page they are in", problems[SELF_TARGET], "linked — check them"),
        "sensitive values",
        *_row("pages", sensitive, "kinds only, no text — applying refuses these"),
        "tree",
        f"  deepest level: {plan.deepest} (limit {MAX_PAGE_DEPTH})",
        *_row("over the limit", plan.too_deep),
    ]


def _other_part(plan: Plan, bundle: Bundle) -> list[str]:
    types = ", ".join(plan.types_enable) or "none"
    return [
        "checkboxes",
        f"  open: {plan.checkboxes_open} · done: {plan.checkboxes_done} "
        f"(tasks.from_checkboxes: {'yes' if plan.from_checkboxes else 'no'} — not applied yet)",
        "W-n / T-n text",
        f"  {plan.reference_pages} page(s), {plan.reference_count} reference(s) "
        "(applied, they link to Atrium's own W-n / T-n)",
        f"  escaped: {plan.escaped_count} in {plan.escaped_pages} page(s) "
        "(written W\\-n — plain text, no link)",
        "recommendation not applied yet",
        f"  types.enable: {types} · sidebar: {plan.sidebar_items} item(s)",
        *_row(f"files under {PAGES_DIR}/ not in the manifest", bundle.unlisted),
    ]


def report_lines(plan: Plan, bundle: Bundle, recommendation: Path | None) -> list[str]:
    manifest = bundle.manifest
    head = (
        f"import plan: {manifest.root_label} ({manifest.source_kind}) — {plan.pages} page(s) in "
        f"{bundle.path} · nothing was written"
    )
    used = f"recommendation: {recommendation}" if recommendation else "recommendation: none"
    return [head, used, *_pages_part(plan), *_content_part(plan), *_other_part(plan, bundle)]


def issue_lines(error: BundleError) -> list[str]:
    return [str(error), *(f"  {issue}" for issue in error.issues)]


# --- applying (#82) ---


def preview(db: Path, bundle: Bundle, recommendation: Recommendation | None) -> ImportOps:
    """The writes `page.import` would make now, against the database at `db` opened read-only."""
    conn = open_read_only(db)
    try:
        existing = existing_pages(conn, bundle.manifest.root_label)
        number = peek_number(conn, PAGE_PREFIX)
    finally:
        conn.close()
    return build_ops(bundle.manifest, bundle.bodies, existing, recommendation, number)


@dataclass(frozen=True, slots=True)
class Imported:
    seq: int
    replayed: bool


def apply_ops(
    assembled: Assembled,
    bundle: Bundle,
    recommendation: JsonValue,
    ops: ImportOps,
    by: str | None,
) -> Imported:
    """Run `page.import` for the writes `ops` holds, as the acting admin."""
    command = Command(
        cmd=f"{CMD_PREFIX}{ops.digest}",
        action=IMPORT_ACTION,
        actor=users.acting_admin(assembled, by),
        via=Via.CLI,
        client=IMPORT_CLIENT,
        args={
            "manifest": bundle.data,
            "bodies": dict(bundle.bodies),
            "recommendation": recommendation,
            "plan": ops.digest,
        },
    )
    applied = assembled.service.apply(command)
    return Imported(applied.seq, applied.replayed)


def _writes_part(ops: ImportOps) -> list[str]:
    def named(keys: list[str]) -> list[str]:
        return [f"{shown(k)} → {ids[k]}" for k in keys if k in ids]

    ids = {**ops.plan.atrium_ids, **{w.key: w.id for w in ops.writes}}
    updated = [w.key for w in ops.writes if w.action == UPDATE]
    split = [f"{shown(key)} → {parts} part(s)" for key, parts in ops.split]
    return [
        "writes",
        f"  create: {ops.count(CREATE)}",
        *_row("update", named(updated)),
        *_row("unchanged", named(list(ops.unchanged))),
        *_row("changed in Atrium", named(list(ops.changed_in_atrium)), "skipped — kept"),
        *_row("in Atrium but not in the bundle", list(ops.not_in_bundle), "left as they are"),
        *_row("skipped by the recommendation", ops.plan.skipped),
        *_row(f"over {BODY_MAX_LENGTH:,} characters", split, "split into child pages"),
        *_row("parts held back", list(ops.held), "their page was changed in Atrium"),
    ]


def _links_part(plan: Plan) -> list[str]:
    counts = {
        kind: sum(1 for p in plan.link_problems if p.problem == kind)
        for kind in (BROKEN, AMBIGUOUS, SKIPPED_TARGET)
    }
    return [
        "links",
        f"  resolved: {plan.links_resolved} · broken: {counts[BROKEN]} · ambiguous: "
        f"{counts[AMBIGUOUS]} · to skipped pages: {counts[SKIPPED_TARGET]} (become plain text — "
        "`atrium import plan` lists them)",
    ]


def _refused_part(ops: ImportOps) -> list[str]:
    refusals = ops.refusals()
    if not refusals:
        return []
    sensitive = [f"{shown(key)}: {', '.join(kinds)}" for key, kinds in ops.plan.sensitive]
    rows = {
        SENSITIVE: _row("sensitive values", sensitive, "kinds only, no text"),
        TOO_MANY: [
            f"  over {MAX_IMPORT_PAGES} pages: {len(ops.writes)} to write — apply it in batches"
        ],
        TOO_DEEP: _row(f"deeper than {MAX_PAGE_DEPTH} levels", list(ops.too_deep)),
        PARENT_RETRACTED: _row("new parent retracted in Atrium", list(ops.parent_retracted)),
        REF_TOO_LONG: _row("import reference too long", list(ops.ref_too_long)),
    }
    return [
        "refused — fix these first (there is no override)",
        *(line for code in refusals for line in rows[code]),
    ]


def apply_lines(ops: ImportOps, bundle: Bundle, recommendation: Path | None) -> list[str]:
    manifest = bundle.manifest
    head = (
        f"import apply: {manifest.root_label} ({manifest.source_kind}) — {ops.plan.pages} page(s) "
        f"in {bundle.path}"
    )
    used = f"recommendation: {recommendation}" if recommendation else "recommendation: none"
    lines = [head, used, *_writes_part(ops), *_links_part(ops.plan), *_refused_part(ops)]
    return lines


def _next_lines(ops: ImportOps, applying: bool) -> list[str]:
    if ops.refusals():
        return ["nothing was written"]
    if not ops.writes:
        return ["nothing to import: no page to create or update"]
    if not applying:
        return [
            "dry run — nothing was written",
            "take a backup first (`atrium backup`), then run it again with --yes",
        ]
    return []


def imported_lines(ops: ImportOps, imported: Imported) -> list[str]:
    if imported.replayed:
        return [f"already applied as commit #{imported.seq} — this same import was sent before"]
    created = ops.count(CREATE)
    return [
        f"imported: commit #{imported.seq} — {created} created, "
        f"{len(ops.writes) - created} updated",
        f"to take it all back, open commit #{imported.seq} in the console's Activity and Undo it",
    ]


def run_apply(
    folder: DataFolder, args: argparse.Namespace, platform: Platform | None = None
) -> bool:
    """`atrium import apply` — False when the bundle is not valid or the import is refused."""
    try:
        read = read_bundle(bundle_folder(folder, args.bundle))
        data = None if args.recommendation is None else recommendation_data(args.recommendation)
        chosen = None if data is None else parse_recommendation(data, read.manifest)
    except BundleError as invalid:
        for line in issue_lines(invalid):
            print(f"atrium import apply: {line}", file=sys.stderr)
        return False
    ops = preview(folder.db, read, chosen)
    for line in [*apply_lines(ops, read, args.recommendation), *_next_lines(ops, args.yes)]:
        print(line)
    if ops.refusals() or not args.yes or not ops.writes:
        return not ops.refusals()
    assembled = assemble(folder, platform=platform)
    try:
        imported = apply_ops(assembled, read, data, ops, args.by)
    except Rejected as refused:
        if refused.code is not RejectCode.CONFLICT:
            raise
        print("atrium import apply: Atrium changed since the plan — run it again", file=sys.stderr)
        return False
    finally:
        assembled.service.conn.close()
    for line in imported_lines(ops, imported):
        print(line)
    return True


def add_apply_parser(actions: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """`atrium import apply` — registered here so atrium/cli/main.py only names it."""
    apply = actions.add_parser(
        "apply", help="write an import bundle as one undoable commit (a dry run without --yes)"
    )
    apply.add_argument("bundle", help="the bundle folder, or a batch name under imports/")
    apply.add_argument(
        "--recommendation", type=Path, help="a structure recommendation (JSON) to follow"
    )
    apply.add_argument("--yes", action="store_true", help="write it (default: only show it)")
    apply.add_argument("--by", help="acting admin P-<n> (default: the only active admin)")


def run(folder: DataFolder, args: argparse.Namespace, platform: Platform | None = None) -> bool:
    """The `import` subcommands registered here (`apply`)."""
    return run_apply(folder, args, platform)
