"""The sidebar (SCREENS §2 · REQ-020) — fixed order and groups, computed on the server.

An item shows only when its screen is built (its path is a console route) and, for a type's screen,
the type is switched on. A group is not a link: it shows when any child shows and is open only when
it holds the active item. Admin-only items are hidden from members. When two items hold the page,
the one with the longer path is active (`/tasks/calendar` is Calendar, not Tasks).

Extensions add entries (`MenuItem` — issue 148, `with_extension_items`): into a core group at its
end, or as new groups and rows after the core's content groups (before Activity). The same rules
apply.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace

from atrium.app.web.viewer import Viewer
from atrium.core.contracts.extension import MenuItem


@dataclass(frozen=True, slots=True)
class NavEntry:
    key: str  # i18n `nav.<key>` and the icon name (an extension's: its label key — a dot icon)
    path: str | None = None  # fixed path; None when it is the route of `type_name`
    type_name: str | None = None
    admin_only: bool = False
    section: str | None = None  # the item is active under this path too (Docs: all of `/docs`)
    label: str | None = None  # the catalog key of the label when it is not `nav.<key>`

    @property
    def label_key(self) -> str:
        return self.label or f"nav.{self.key}"


@dataclass(frozen=True, slots=True)
class NavGroup:
    key: str  # i18n `nav.group.<key>`
    children: tuple[NavEntry, ...]


SIDEBAR: tuple[NavEntry | NavGroup, ...] = (
    NavEntry("home", "/"),
    NavEntry("map", "/map"),
    NavEntry("review", "/review"),
    NavGroup(
        "work",
        (
            NavEntry("tasks", type_name="task"),
            NavEntry("calendar", "/tasks/calendar"),  # SCR-013 — Tasks' due-date calendar
            NavEntry("meetings", type_name="meeting"),
            NavEntry("decisions", type_name="decision"),
        ),
    ),
    NavGroup(
        "knowledge",
        (
            NavEntry("people", type_name="person"),
            NavEntry("facts", type_name="fact"),
            NavEntry("pages", type_name="page"),
            NavEntry("systems", type_name="system"),
            NavEntry("links", "/links"),
        ),
    ),
    NavEntry("activity", "/activity"),
    NavEntry("docs", "/docs/index", section="/docs"),
    NavGroup(
        "settings",
        (
            NavEntry("profile", "/settings/profile"),
            NavEntry("connections", "/settings/connections"),
            NavEntry("users", "/settings/users", admin_only=True),
            NavEntry("company", "/settings/company", admin_only=True),
            NavEntry("system", "/settings/system", admin_only=True),
            NavEntry("skins", "/settings/skins", admin_only=True),
        ),
    ),
)
Sidebar = tuple[NavEntry | NavGroup, ...]
CONTENT_END = "activity"  # extension groups and rows go right before this row


def _entry(item: MenuItem) -> NavEntry:
    return NavEntry(
        item.label_key,
        item.path or None,
        item.type_name,
        item.admin_only,
        label=item.label_key,
    )


def with_extension_items(items: Sequence[MenuItem], sidebar: Sidebar = SIDEBAR) -> Sidebar:
    """`sidebar` with the extensions' entries: a core group's at its end; the rest — new groups
    (in the order first named) and rows of their own — before Activity."""
    core_groups = {node.key for node in sidebar if isinstance(node, NavGroup)}
    joined: dict[str, list[NavEntry]] = {}
    rows: list[NavEntry | str] = []  # a row of its own, or the key of a new group
    for item in items:
        if item.group in core_groups:
            joined.setdefault(item.group, []).append(_entry(item))
        elif item.group:
            if item.group not in joined:
                rows.append(item.group)
            joined.setdefault(item.group, []).append(_entry(item))
        else:
            rows.append(_entry(item))
    added = [NavGroup(row, tuple(joined[row])) if isinstance(row, str) else row for row in rows]
    merged: list[NavEntry | NavGroup] = []
    for node in sidebar:
        if isinstance(node, NavEntry) and node.key == CONTENT_END:
            merged.extend(added)
        elif isinstance(node, NavGroup) and node.key in joined:
            node = NavGroup(node.key, (*node.children, *joined[node.key]))
        merged.append(node)
    return tuple(merged)


@dataclass(frozen=True, slots=True)
class NavItem:
    key: str
    path: str
    active: bool
    badge: int | None = None
    label: str | None = None  # catalog key of the label; `nav.<key>` when None

    @property
    def label_key(self) -> str:
        return self.label or f"nav.{self.key}"


@dataclass(frozen=True, slots=True)
class NavSection:
    """A top-level row: a single item (`group` is None) or a group with its visible items."""

    group: str | None
    items: tuple[NavItem, ...]
    open: bool


@dataclass(frozen=True, slots=True)
class NavContext:
    type_routes: Mapping[str, str]  # switched-on type → "/<route>"
    screens: Collection[str]  # console paths that have a screen
    badges: Mapping[str, int] | None = None  # e.g. {"review": 3}
    sidebar: Sidebar = SIDEBAR  # the core's, or with the extensions' entries


def _path(entry: NavEntry, ctx: NavContext) -> str | None:
    if entry.type_name is not None:
        return ctx.type_routes.get(entry.type_name)
    return entry.path


def _visible(entry: NavEntry, path: str | None, ctx: NavContext, viewer: Viewer) -> bool:
    if path is None or path not in ctx.screens:
        return False
    if entry.admin_only:
        return viewer.is_admin
    return True


def is_active(item_path: str, current: str) -> bool:
    """URL hierarchy = menu hierarchy: `/people/P-3/edit` is under People; `/` is only itself."""
    if item_path == "/":
        return current == "/"
    return current == item_path or current.startswith(item_path.rstrip("/") + "/")


def _items(
    entries: tuple[NavEntry, ...], ctx: NavContext, viewer: Viewer, current: str
) -> tuple[NavItem, ...]:
    badges = ctx.badges or {}
    items: list[NavItem] = []
    for entry in entries:
        path = _path(entry, ctx)
        if path is not None and _visible(entry, path, ctx, viewer):
            active = is_active(entry.section or path, current)
            items.append(NavItem(entry.key, path, active, badges.get(entry.key), entry.label))
    return tuple(items)


def _most_specific(sections: list[NavSection]) -> list[NavSection]:
    """When two items hold the page (Tasks and Calendar on `/tasks/calendar`), only the one with
    the longest path stays active."""
    active = [i.path for s in sections for i in s.items if i.active]
    if len(active) < 2:
        return sections
    best = max(active, key=len)
    kept: list[NavSection] = []
    for section in sections:
        items = tuple(replace(i, active=i.active and i.path == best) for i in section.items)
        kept.append(replace(section, items=items))
    return kept


def build_sidebar(ctx: NavContext, viewer: Viewer, current: str) -> tuple[NavSection, ...]:
    """The rows the sidebar draws for `viewer` on the page at path `current`."""
    sections: list[NavSection] = []
    for node in ctx.sidebar:
        if isinstance(node, NavEntry):
            items = _items((node,), ctx, viewer, current)
            if items:
                sections.append(NavSection(None, items, open=False))
            continue
        items = _items(node.children, ctx, viewer, current)
        if items:
            sections.append(NavSection(node.key, items, open=any(i.active for i in items)))
    return tuple(_most_specific(sections))


def page_title_key(sections: tuple[NavSection, ...]) -> str | None:
    """The label key of the active item — the mobile top bar shows it."""
    for section in sections:
        for item in section.items:
            if item.active:
                return item.label_key
    return None
