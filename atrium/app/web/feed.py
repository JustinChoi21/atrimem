"""`GET /feeds/<token>/tasks.ics` — the read-only task feed calendar apps subscribe to (ADR-023).

No Starlette here: `server.py` hands over the token from the address and turns a `FeedAnswer` into a
response. This file decides everything else.

- **Who.** Only the token in the address — no session, no Authorization header. It must be a live
  personal token of scope `feed` whose member is active. Anything else — unknown, revoked,
  expired, an inactive member's, or another scope's — is the same plain 404 with no
  `WWW-Authenticate`, so the answer never says which (ADR-023 ③). A pass marks the token used.
- **Limit.** `FEED_REQUESTS_PER_MINUTE` per token (`pat-<n>`), counted in memory (one process —
  ADR-007 ①); the next one gets 429 with `Retry-After` (ADR-023 ⑧).
- **What.** The owner's open tasks with a due date, read through `task.list` as the owner with the
  token as a connection whose sensitive reads are off — always, whatever its switch says — so a
  sensitive task is never read (ADR-023 ⑤). The token's stored filters pick the tasks and
  `atrium/core/domain/feed.py` makes the events; `atrium/core/domain/ics.py` writes the text.
- **Caching.** `Cache-Control: private, max-age=900` — no shared cache keeps it, and calendar apps
  ask less often (ADR-023 ⑧).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from atrium.core.auth.personal import PersonalToken, PersonalTokens
from atrium.core.auth.ratelimit import SlidingWindow
from atrium.core.contracts.records import AiConnection, JsonValue, TokenScope, Via
from atrium.core.domain.feed import FeedLinks, FeedTask, feed_events, feed_task
from atrium.core.domain.ics import calendar
from atrium.core.i18n import Catalog
from atrium.core.service import Rejected, Service
from atrium.core.service.search import MAX_LIMIT

FEED_REQUESTS_PER_MINUTE = 30
FEED_WINDOW = timedelta(minutes=1)
FEED_MAX_TASKS = 10 * MAX_LIMIT  # task rows one answer reads at most, before the filters
CACHE_CONTROL = "private, max-age=900"
CALENDAR_TYPE = "text/calendar; charset=utf-8"
PRODID = "-//AtriMem//Atrium task feed//EN"
MASKED_TITLE_KEY = "feed.masked_title"  # "Atrium task {id}" in the owner's language
FEED_KEYS = (MASKED_TITLE_KEY,)
LIST_ACTION = "task.list"
DONE_STATUS = "done"
OK, NOT_FOUND, TOO_MANY = 200, 404, 429
LIMIT_SECONDS = int(FEED_WINDOW.total_seconds())
Clock = Callable[[], datetime]


@dataclass(frozen=True, slots=True)
class FeedAnswer:
    status: int
    body: str
    headers: Mapping[str, str] = field(default_factory=dict)
    calendar: bool = False  # the body is iCalendar (else plain text)


NOT_FOUND_ANSWER = FeedAnswer(NOT_FOUND, "Not found", {"Cache-Control": "no-store"})
TOO_MANY_ANSWER = FeedAnswer(
    TOO_MANY,
    "Too many requests",
    {"Retry-After": str(LIMIT_SECONDS), "Cache-Control": "no-store"},
)


@dataclass(frozen=True, slots=True)
class FeedSettings:
    """What the events need from the config: the console's address (links and UIDs) and the
    company's language (masked titles, for an owner without their own)."""

    base_url: str
    default_locale: str

    @property
    def links(self) -> FeedLinks:
        return FeedLinks(self.base_url, urlsplit(self.base_url).hostname or "atrium")


class FeedDesk:
    """The feed endpoint's work, bound to the workspace's service and its token store."""

    def __init__(
        self,
        service: Service,
        tokens: PersonalTokens,
        catalog: Catalog,
        settings: FeedSettings,
        clock: Clock,
    ) -> None:
        self.service = service
        self.tokens = tokens
        self.catalog = catalog
        self.settings = settings
        self._recent = SlidingWindow(clock, FEED_WINDOW)

    def answer(self, token: str) -> FeedAnswer:
        """The feed of the `feed` token in the address — or the same 404 for any other token."""
        found = self.tokens.verify(token)
        if found is None or found.scope is not TokenScope.FEED or found.feed is None:
            return NOT_FOUND_ANSWER
        if self._recent.count(found.key) >= FEED_REQUESTS_PER_MINUTE:
            return TOO_MANY_ANSWER
        self._recent.add(found.key)
        try:
            tasks = self._tasks(found)
        except Rejected:  # the member cannot read tasks (any more): as if the token were unknown
            return NOT_FOUND_ANSWER
        return FeedAnswer(OK, self._calendar(found, tasks), {"Cache-Control": CACHE_CONTROL}, True)

    def _tasks(self, token: PersonalToken) -> list[FeedTask]:
        """The owner's open tasks with a due date (and the token's priorities), read with sensitive
        reads off; the domain applies the rest of the filters."""
        feed = token.feed
        filters: dict[str, JsonValue] = {"status": {"ne": DONE_STATUS}, "due": {"present": True}}
        if feed is not None and feed.priorities:
            filters["priority"] = list(feed.priorities)
        blind = AiConnection(token.key, sensitive_read=False)  # ADR-023 ⑤ — never sensitive
        found: list[FeedTask] = []
        while len(found) < FEED_MAX_TASKS:
            args: dict[str, JsonValue] = {"limit": MAX_LIMIT, "filters": filters}
            args |= {"sort": "due", "descending": False, "cursor": str(len(found))}
            page = self.service.read(token.person_id, Via.WEB, LIST_ACTION, args, blind)
            items = page.get("items") if isinstance(page, dict) else None
            listed = items if isinstance(items, list) else []
            rows = [feed_task(item) for item in listed if isinstance(item, dict)]
            found.extend(rows)
            if not rows or len(found) >= _total(page):
                break
        return found

    def _calendar(self, token: PersonalToken, tasks: list[FeedTask]) -> str:
        feed = token.feed
        if feed is None:
            raise ValueError(f"{token.key} is not a feed token")
        member = self.tokens.members.by_id(token.person_id)
        locale = (member.locale if member is not None else None) or self.settings.default_locale

        def masked(task_id: str) -> str:
            return self.catalog.text(locale, MASKED_TITLE_KEY, {"id": task_id})

        events = feed_events(tasks, token.person_id, feed, self.settings.links, masked)
        return calendar(events, PRODID, token.name)


def _total(page: JsonValue) -> int:
    total = page.get("total") if isinstance(page, dict) else None
    return int(total) if isinstance(total, int) else 0
