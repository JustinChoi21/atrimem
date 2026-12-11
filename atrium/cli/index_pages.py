"""`atrium index` — area index pages from the page tree (#94). No AI.

`[index] areas` in the config names each area: its parent page and the page its index goes into
(`{ parent = "W-n", page = "W-m" }` — the numbers are settings, never code). The index itself is
`atrium/core/domain/area_index.py`. Without `--write` this module opens the database read-only and
prints, per area, how many pages the index lists (and how many lack a summary) and whether the page
holds it already, then the bodies. With `--write` it saves each index whose content changed as that
page's next revision — `page.revise` through the write function as the acting admin (`--by`, or the
only active admin — as `atrium user`) with `via=system`: one commit per changed page, in Activity
and undoable there like any revision. A page that holds the same index (only the time in its marker
line differs) is left as it is: no commit.

Sensitive pages (ADR-021 · #125): an index page that is not itself sensitive — every connection
reads it — leaves them out, lines and counts alike; an index page that is sensitive (marked, or
under a marked page) lists them. The printed head counts what the page would list.

Every configured page must exist and not be retracted; otherwise nothing is written and every
problem is named. An index page is overwritten only while it holds an index (`is_generated`: empty,
or the marker line in its head) — a page people wrote, which a config typo may point at, stops the
run before any write and is named. `--adopt W-m` lets one such page become an index, once; the
weekly agent never passes it. The config loader already refuses an area whose index page is its
own parent, two areas sharing one index page, and an index page that is the `[lint] map_page`;
`configured_pages` lets `install.sh` refuse a `--lint-page` that is an index page.

Registered here (`add_parser` · `run`) so `atrium/cli/main.py` only names it.
"""

import argparse
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import atrium.cli.users as users
from atrium.app.extensions import ExtensionError
from atrium.app.wiring import (
    Assembled,
    Platform,
    assemble,
    discover_extensions,
    prepare,
    read_config,
)
from atrium.core.config.loader import ConfigError
from atrium.core.config.schema import IndexArea
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, Via
from atrium.core.domain.area_index import (
    AreaIndex,
    TreePage,
    build_index,
    is_generated,
    same_content,
)
from atrium.core.domain.lint import DEFAULT_SIZE_LIMIT
from atrium.core.service import RejectCode, Rejected
from atrium.core.store.page_audit import live_pages, open_read_only, retracted_by_id
from atrium.core.store.page_revisions import latest_revision
from atrium.core.store.sensitive import sensitive_ids

COMMAND = "index"
PAGES_TABLE = "pages"
_PAGE_ID = re.compile(r"W-[1-9][0-9]*")


class IndexCommandError(ValueError):
    """`atrium index` cannot run as configured — the message says what to fix."""


@dataclass(frozen=True, slots=True)
class Planned:
    area: IndexArea
    index: AreaIndex
    current: str  # the index page's body now
    changed: bool
    hand_written: bool = False  # the page holds what people wrote and was not adopted


@dataclass(frozen=True, slots=True)
class Written:
    planned: Planned
    revision: str | None = None  # W-m.rN when saved
    seq: int | None = None  # None: the page already held it


def _problems(areas: Sequence[IndexArea], states: dict[str, bool]) -> list[str]:
    """Each configured page that is missing or retracted."""
    found: list[str] = []
    for area in areas:
        for role, page_id in (("parent", area.parent), ("page", area.page)):
            if page_id not in states:
                found.append(f"[index] areas: {role} {page_id} is not a page")
            elif states[page_id]:
                found.append(f"[index] areas: {role} {page_id} is retracted")
    return found


def adopted(areas: Sequence[IndexArea], adopt: str | None) -> str | None:
    """`--adopt`'s page, which must be one area's index page."""
    if adopt is None:
        return None
    if not _PAGE_ID.fullmatch(adopt) or adopt not in {area.page for area in areas}:
        raise IndexCommandError(f"--adopt {adopt} is not an index page in [index] areas")
    return adopt


def plan(
    conn: sqlite3.Connection, areas: Sequence[IndexArea], now: datetime, adopt: str | None = None
) -> list[Planned]:
    """Every area's index, whether its page holds it already, and whether the page may be
    overwritten; refused when a configured page is missing or retracted."""
    problems = _problems(areas, retracted_by_id(conn, PAGES_TABLE))
    if problems:
        raise IndexCommandError("\n".join(problems))
    rows = {row.id: row for row in live_pages(conn)}
    pages = {r.id: TreePage(r.id, r.title, r.kind, r.summary, r.parent) for r in rows.values()}
    sensitive = sensitive_ids(conn)
    planned = []
    for area in areas:
        hidden = frozenset() if area.page in sensitive else sensitive
        index = build_index(pages[area.parent], pages.values(), area.page, now, hidden)
        body = rows[area.page].body
        guarded = not is_generated(body) and area.page != adopt
        planned.append(Planned(area, index, body, not same_content(body, index.body), guarded))
    return planned


def _guard_lines(planned: Sequence[Planned]) -> list[str]:
    return [
        f"{item.area.page} holds a page people wrote, not an index — check [index] areas, or "
        f"replace it once with `atrium index --write --adopt {item.area.page}`"
        for item in planned
        if item.hand_written
    ]


def write(assembled: Assembled, planned: Sequence[Planned], by: str | None) -> list[Written]:
    """Save each changed index as its page's next revision (`via=system`), one commit each —
    nothing at all while any index page holds what people wrote."""
    guarded = _guard_lines(planned)
    if guarded:
        raise IndexCommandError("\n".join(guarded))
    admin = users.acting_admin(assembled, by)
    written = []
    for item in planned:
        if not item.changed:
            written.append(Written(item))
            continue
        command = Command(
            cmd=uuid4().hex,
            action="page.revise",
            actor=admin,
            via=Via.SYSTEM,
            target=item.area.page,
            args={"body": item.index.body},
        )
        try:
            seq = assembled.service.apply(command).seq
        except Rejected as refused:
            if refused.code is not RejectCode.NO_CHANGE:
                raise
            written.append(Written(item))
            continue
        revision = latest_revision(assembled.service.conn, item.area.page)
        written.append(Written(item, revision.id if revision is not None else None, seq))
    return written


def _head(item: Planned) -> str:
    index, size = item.index, len(item.index.body)
    line = (
        f"{item.area.page} (index of {item.area.parent}): {index.listed} page(s), "
        f"{index.without_summary} without a summary, {size:,} chars"
    )
    if size > DEFAULT_SIZE_LIMIT:
        line += f" (over {DEFAULT_SIZE_LIMIT:,} — consider splitting the area)"
    return line


def report_lines(planned: Sequence[Planned]) -> list[str]:
    """Without `--write`: one line per area, then each generated body."""
    lines = [f"{_head(item)} — {_state(item)}" for item in planned]
    for item in planned:
        lines += ["", f"--- {item.area.page} ---", item.index.body.rstrip("\n")]
    return lines


def _state(item: Planned) -> str:
    if item.hand_written:
        return f"refused: a page people wrote (--adopt {item.area.page} to replace it)"
    return "would change" if item.changed else "up to date"


def written_lines(written: Sequence[Written]) -> list[str]:
    lines = []
    for item in written:
        if item.seq is None:
            lines.append(f"{_head(item.planned)} — unchanged")
        else:
            lines.append(f"{_head(item.planned)} — saved as {item.revision} (commit #{item.seq})")
    return lines


def _now() -> datetime:
    return datetime.now(UTC)


def run(folder: DataFolder, args: argparse.Namespace, platform: Platform | None = None) -> bool:
    """`atrium index [--write] [--adopt W-m] [--by P-n]`; False when an index page holds what
    people wrote (the report still prints)."""
    platform = prepare() if platform is None else platform
    areas = read_config(folder.config_file, platform).index.areas
    if not areas:
        print('no areas: add [index] areas = [{ parent = "W-n", page = "W-m" }] to the config')
        return True
    adopt = adopted(areas, args.adopt)
    if not args.write:
        conn = open_read_only(folder.db)
        try:
            planned = plan(conn, areas, _now(), adopt)
        finally:
            conn.close()
        lines = report_lines(planned)
    else:
        assembled = assemble(folder, platform=platform)
        try:
            planned = plan(assembled.service.conn, areas, _now(), adopt)
            lines = written_lines(write(assembled, planned, args.by))
        finally:
            assembled.service.conn.close()
    for line in lines:
        print(line)
    return not any(item.hand_written for item in planned)


def configured_pages(config_file: Path) -> list[str]:
    """The index pages `[index] areas` names — none without a config file (`install.sh`)."""
    if not config_file.is_file():
        return []
    try:
        platform = prepare(discover_extensions())  # an extension's config sections are known
        return [area.page for area in read_config(config_file, platform).index.areas]
    except (ConfigError, ExtensionError):
        return []  # the server refuses that config at start, with every problem named


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    index = commands.add_parser(
        COMMAND, help="area index pages from the page tree (reads only unless --write)"
    )
    index.add_argument(
        "--write", action="store_true", help="save each changed index as its page's next revision"
    )
    index.add_argument(
        "--adopt",
        metavar="W-m",
        help="let this one index page replace what people wrote there (once, by hand)",
    )
    index.add_argument(
        "--by", help="acting admin P-<n> for --write (default: the only active admin)"
    )
