"""The console catalogs (ADR-008 ④): en holds every key used, ko holds exactly en's keys.

Keys used are found three ways: literal `t("…")` calls in templates and app code, the registry's
`ui_keys` plus the write function's `message_keys`, and the keys templates build from tables
(sidebar entries, error statuses, help screens).
"""

import re
from pathlib import Path

from atrium.app.web.activity_pages import (
    COLUMNS,
    FILTERS,
    NOTICES,
    PATHS,
    PERIODS,
    SUMMARY_KEYS,
)
from atrium.app.web.capture import CAPTURE_KEYS
from atrium.app.web.connection_pages import NOTICES as CONNECTION_NOTICES
from atrium.app.web.connection_pages import SWITCH_VALUES
from atrium.app.web.feed import FEED_KEYS
from atrium.app.web.nav import SIDEBAR, NavGroup
from atrium.app.web.page_pages import NOTICES as PAGE_NOTICES
from atrium.app.web.server import ERROR_STATUSES
from atrium.app.web.task_calendar import MONTH_KEYS, WEEKDAY_KEYS
from atrium.app.web.task_pages import NOTICES as TASK_NOTICES
from atrium.app.web.today_pages import NOTE_PROBLEMS, WELCOME_TYPES
from atrium.core.contracts.records import FeedAgentMail, FeedAssignee, TokenScope
from atrium.core.i18n import Catalog
from atrium.core.registry import load_registry
from atrium.core.registry.keys import ui_keys
from atrium.core.registry.screens import calendar_screen
from atrium.core.service.errors import message_keys

WEB = Path(__file__).resolve().parent.parent / "atrium" / "app" / "web"
_LITERAL_T = re.compile(r"""\bt\(\s*(['"])(?P<key>[a-z0-9_.]+)\1\s*[,)]""")
# Screens with a "?" (REQ-025) — add a screen when its page_head gets one.
HELP_SCREENS = (
    "home",
    "entity_list",
    "entity_detail",
    "entity_form",
    "activity",
    "activity_commit",
    "review",
    "task_list",
    "task_calendar",
    "page_list",
    "page_history",
    "links",
    "docs",
    "connections",
    "map",
)
HELP_LINES = ("line1", "line2", "line3")


def _literal_keys() -> set[str]:
    keys: set[str] = set()
    for path in [*WEB.rglob("*.html"), *WEB.rglob("*.py")]:
        keys |= {m["key"] for m in _LITERAL_T.finditer(path.read_text(encoding="utf-8"))}
    return keys


def _table_keys() -> set[str]:
    keys: set[str] = set()
    for node in SIDEBAR:
        if isinstance(node, NavGroup):
            keys.add(f"nav.group.{node.key}")
            keys |= {child.label_key for child in node.children}
        else:
            keys.add(f"nav.{node.key}")
    for status in ERROR_STATUSES:
        keys |= {f"errors.{status}.title", f"errors.{status}.body"}
    keys |= {f"help.{screen}.{line}" for screen in HELP_SCREENS for line in HELP_LINES}
    keys |= set(SUMMARY_KEYS)
    keys |= {f"activity.path.{p}" for p in PATHS} | {f"activity.period.{p}" for p in PERIODS}
    keys |= {f"activity.col.{c}" for c in COLUMNS} | {f"activity.filter.{f}" for f in FILTERS}
    keys |= {f"activity.notice.{n}" for n in NOTICES}
    keys |= {f"tasks.notice.{n}" for n in TASK_NOTICES}
    keys |= {f"pages.notice.{n}" for n in PAGE_NOTICES}
    # Sensitive marks and Settings > Connections (#124) — built from the type, value or kind.
    keys |= {f"sensitive.{s}_{t}" for s in ("marked", "not_marked") for t in ("page", "task")}
    keys |= {f"sensitive.move_{d}" for d in ("into", "out_of")} | {"sensitive.badge"}
    keys |= {f"connections.{p}.{v}" for p in ("option", "state") for v in SWITCH_VALUES}
    keys |= {f"connections.kind.{k}" for k in ("pat", "oauth")}
    keys |= {f"connections.scope.{s}" for s in TokenScope}
    keys |= set(CAPTURE_KEYS)  # the words `POST /capture` writes into a page (ADR-022)
    # The task feed (ADR-023): its masked title, and a feed token's filters on Connections.
    keys |= set(FEED_KEYS) | {"connections.state.never"}
    keys |= {f"connections.feed.assignee.{a}" for a in FeedAssignee}
    keys |= {f"connections.feed.agent_mail.{m}" for m in FeedAgentMail}
    keys |= {f"connections.feed.titles.{t}" for t in ("shown", "masked")}
    keys |= {f"connections.notice.{n}" for n in CONNECTION_NOTICES}
    keys |= {f"connections.event.{f}" for f in ("sensitive_read", "until")}
    keys |= {"sensitive.mark", "sensitive.unmark", "connections.expired"}
    # Today (SCR-001 · #158): a refused no-JS note and the Welcome steps.
    keys |= {f"today.note.problem.{p}" for p in NOTE_PROBLEMS}
    keys |= {f"today.welcome.{n}" for n in (*WELCOME_TYPES, "connect")}
    # Tasks' calendar (SCR-013 · issue 220): its title, weekday heads and month names.
    keys |= {calendar_screen(load_registry(), "task", "due").title_key}
    keys |= set(WEEKDAY_KEYS) | set(MONTH_KEYS)
    return keys


def _present(key: str, available: frozenset[str]) -> bool:
    plural = {f"{key}.one", f"{key}.other"}
    return key in available or plural <= available


def test_the_literal_key_scan_sees_template_calls() -> None:
    assert {"list.search", "errors.home", "nav.collapse"} <= _literal_keys()


def test_every_used_key_is_in_english(catalog: Catalog) -> None:
    en = catalog.keys("en")
    used = _literal_keys() | _table_keys() | ui_keys(load_registry()) | message_keys()
    missing = sorted(k for k in used if not _present(k, en))
    assert missing == [], missing


def test_korean_has_no_key_english_lacks(catalog: Catalog) -> None:
    assert sorted(catalog.keys("ko") - catalog.keys("en")) == []


def test_korean_is_complete_for_the_first_release(catalog: Catalog) -> None:
    missing = sorted(catalog.keys("en") - catalog.keys("ko"))
    assert missing == [], f"{len(missing)} keys fall back to English: {missing}"


def test_plural_keys_have_both_forms(catalog: Catalog) -> None:
    for locale in ("en", "ko"):
        keys = catalog.keys(locale)
        stems = {k.rsplit(".", 1)[0] for k in keys if k.endswith((".one", ".other"))}
        assert all({f"{s}.one", f"{s}.other"} <= keys for s in stems), locale


def test_placeholders_match_between_languages(catalog: Catalog) -> None:
    names = re.compile(r"\{(\w+)\}")
    for key in catalog.keys("ko"):
        en = set(names.findall(catalog.messages["en"][key]))
        ko = set(names.findall(catalog.messages["ko"][key]))
        assert en == ko, key
