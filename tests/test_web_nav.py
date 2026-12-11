"""Sidebar model (SCREENS §2 · REQ-020): fixed order, built screens only, state from the server —
and the entries extensions add (#148)."""

from atrium.app.web.nav import (
    NavContext,
    build_sidebar,
    is_active,
    page_title_key,
    with_extension_items,
)
from atrium.app.web.viewer import Viewer
from atrium.core.contracts.extension import MenuItem

ADMIN = Viewer(id="P-1", name="Dana Example", role="admin")
MEMBER = Viewer(id="P-2", name="Sam Example", role="member")
ALL_ROUTES = {
    "task": "/tasks", "meeting": "/meetings", "decision": "/decisions", "project": "/projects",
    "organization": "/orgs", "engagement": "/engagements", "business_line": "/business",
    "finance": "/finance", "person": "/people", "fact": "/facts", "page": "/pages",
    "system": "/systems",
}  # fmt: skip
FIXED = {
    "/", "/review", "/activity", "/settings/profile", "/settings/connections", "/settings/users",
    "/settings/company", "/settings/system", "/settings/skins",
}  # fmt: skip
EVERY_SCREEN = FIXED | set(ALL_ROUTES.values())


def _rows(
    ctx: NavContext, viewer: Viewer = ADMIN, current: str = "/"
) -> list[tuple[str | None, list[str]]]:
    return [(s.group, [i.key for i in s.items]) for s in build_sidebar(ctx, viewer, current)]


def test_everything_built_and_on_follows_the_fixed_order_and_groups() -> None:
    rows = _rows(NavContext(ALL_ROUTES, EVERY_SCREEN))
    assert rows == [
        (None, ["home"]),
        (None, ["review"]),
        ("work", ["tasks", "meetings", "decisions"]),
        ("knowledge", ["people", "facts", "pages", "systems"]),
        (None, ["activity"]),
        ("settings", ["profile", "connections", "users", "company", "system", "skins"]),
    ]


def test_screens_not_built_yet_do_not_appear_and_empty_groups_vanish() -> None:
    rows = _rows(NavContext(ALL_ROUTES, {"/", "/people"}))
    assert rows == [(None, ["home"]), ("knowledge", ["people"])]


def test_switched_off_types_disappear_with_their_group() -> None:
    routes = {"person": "/people", "task": "/tasks"}
    rows = _rows(NavContext(routes, EVERY_SCREEN))
    assert [g for g, _ in rows] == [None, None, "work", "knowledge", None, "settings"]
    assert ("work", ["tasks"]) in rows
    assert _rows(NavContext({"person": "/people"}, EVERY_SCREEN))[2] == ("knowledge", ["people"])


def test_an_install_with_pages_only_keeps_its_sidebar() -> None:
    """No extension, `[types] enabled = ["page"]`: the rows are what they were before #148."""
    routes = {"person": "/people", "task": "/tasks", "page": "/pages"}
    assert _rows(NavContext(routes, FIXED | set(routes.values()))) == [
        (None, ["home"]),
        (None, ["review"]),
        ("work", ["tasks"]),
        ("knowledge", ["people", "pages"]),
        (None, ["activity"]),
        ("settings", ["profile", "connections", "users", "company", "system", "skins"]),
    ]


def test_company_types_have_no_core_entry() -> None:
    """Organizations · Business lines · Engagements · Projects · Finance left the core (#148)."""
    keys = {k for _, row in _rows(NavContext(ALL_ROUTES, EVERY_SCREEN)) for k in row}
    assert not keys & {"organizations", "business_lines", "engagements", "projects", "finance"}


def test_members_do_not_see_admin_settings() -> None:
    member = dict(_rows(NavContext(ALL_ROUTES, EVERY_SCREEN), MEMBER)[2:])
    assert member["settings"] == ["profile", "connections"]


def test_a_group_opens_only_when_it_holds_the_active_item() -> None:
    sections = build_sidebar(NavContext(ALL_ROUTES, EVERY_SCREEN), ADMIN, "/people/P-3/edit")
    opened = {s.group: s.open for s in sections if s.group}
    assert opened == {"work": False, "knowledge": True, "settings": False}
    active = [i.key for s in sections for i in s.items if i.active]
    assert active == ["people"]
    assert page_title_key(sections) == "nav.people"


def test_home_is_active_only_on_the_root() -> None:
    assert is_active("/", "/")
    assert not is_active("/", "/people")
    assert is_active("/tasks", "/tasks")
    assert not is_active("/tasks", "/tasks-archive")


def test_the_review_badge_shows_its_count() -> None:
    ctx = NavContext(ALL_ROUTES, EVERY_SCREEN, badges={"review": 3})
    review = build_sidebar(ctx, ADMIN, "/")[1].items[0]
    assert (review.key, review.badge) == ("review", 3)


# -- extension entries (#148) ----------------------------------------------------------------------

ITEMS = (
    MenuItem("crm.nav.board", "/crm/board", group="work"),
    MenuItem("crm.nav.home", "/crm"),
    MenuItem("crm.nav.orgs", type_name="organization", group="business"),
    MenuItem("crm.nav.money", "/crm/money", group="business", admin_only=True),
    MenuItem("crm.nav.missing", "/crm/missing", group="business"),
)
CRM_SCREENS = EVERY_SCREEN | {"/crm/board", "/crm", "/crm/money"}


def _crm(viewer: Viewer = ADMIN, current: str = "/") -> list[tuple[str | None, list[str]]]:
    ctx = NavContext(ALL_ROUTES, CRM_SCREENS, sidebar=with_extension_items(ITEMS))
    return _rows(ctx, viewer, current)


def test_extension_entries_join_a_core_group_or_come_before_activity() -> None:
    assert _crm() == [
        (None, ["home"]),
        (None, ["review"]),
        ("work", ["tasks", "meetings", "decisions", "crm.nav.board"]),
        ("knowledge", ["people", "facts", "pages", "systems"]),
        (None, ["crm.nav.home"]),
        ("business", ["crm.nav.orgs", "crm.nav.money"]),  # no screen at /crm/missing
        (None, ["activity"]),
        ("settings", ["profile", "connections", "users", "company", "system", "skins"]),
    ]


def test_extension_entries_follow_the_same_rules() -> None:
    member = dict(_crm(MEMBER)[2:])
    assert member["business"] == ["crm.nav.orgs"]  # admin only
    no_orgs = NavContext(
        {"person": "/people"}, CRM_SCREENS, sidebar=with_extension_items(ITEMS)
    )  # the type is off
    assert dict(_rows(no_orgs)[2:]).get("business") == ["crm.nav.money"]
    sections = build_sidebar(
        NavContext(ALL_ROUTES, CRM_SCREENS, sidebar=with_extension_items(ITEMS)), ADMIN, "/orgs/O-1"
    )
    active = [(i.key, i.label_key) for s in sections for i in s.items if i.active]
    assert active == [("crm.nav.orgs", "crm.nav.orgs")]
    assert page_title_key(sections) == "crm.nav.orgs"
    assert {s.group: s.open for s in sections if s.group}["business"] is True


def test_without_extension_entries_the_sidebar_is_the_cores() -> None:
    assert with_extension_items(()) == NavContext({}, ()).sidebar
