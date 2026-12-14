"""`POST /capture` — a note or a link saved straight into the inbox page (ADR-022 · REQ-113).

No Starlette here: `server.py` takes the request apart (who is calling, the fields sent) and turns a
`CaptureAnswer` into a JSON response. This file decides everything else.

- **Who.** A personal access token of scope `capture` in `Authorization: Bearer` (a phone
  shortcut), or a signed-in member whose request carries the CSRF token (the web screen). A `read`
  or `write` token is refused here (403) just as a `capture` token is refused at `/mcp` (401) —
  each door takes its own tokens; a `feed` token (ADR-023) gets the 401 of an unknown token. The
  token is a connection (`pat-<n>` — ADR-021), so a note under a sensitive inbox is the same blind
  write as an MCP page under a sensitive parent (decision C).
- **What.** `text` (required), `url` and `source` (optional), as JSON or form fields. The page is
  `atrium/core/domain/capture.py`'s: a child of `[capture] inbox`, kind `note`, made by
  `page.create` through the write function, so the boundary check (REQ-008), the change log and the
  search index apply as on every other path. A secret is refused with 422 and the kinds found;
  nothing is stored and the text is not sent back.
- **Retries.** `Idempotency-Key` (or the field `key`) becomes the command id
  `capture:<member>:<key>`: the same key again answers the first page and makes nothing new.
- **Limit.** `CAPTURES_PER_MINUTE` per token or per session, counted in memory (one process —
  ADR-007 ①); the next one gets 429. The console's 1 MiB body ceiling stays (server.py).
- **Answer.** Only the page id and its console link — also for a sensitive inbox, where the caller
  may not read the page it made.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from atrium.core.auth.personal import PersonalTokens
from atrium.core.auth.ratelimit import SlidingWindow
from atrium.core.auth.sensitive_read import SensitiveRead
from atrium.core.auth.tokens import token_hash
from atrium.core.contracts.records import AiConnection, Command, JsonValue, TokenScope, Via
from atrium.core.domain.boundary import SensitiveKind
from atrium.core.domain.capture import KEY_MAX_LENGTH, Note, note_page, note_problem
from atrium.core.i18n import Catalog
from atrium.core.service import Applied, RejectCode, Rejected, Service

CAPTURES_PER_MINUTE = 30
CAPTURE_WINDOW = timedelta(minutes=1)
ACTION = "page.create"
NOTE_KIND = "note"
KEY_PREFIX = "capture:"
SESSION_KEY = "session:"
TOKEN_SOURCE = "api"  # the footer's source when a device names none
WEB_SOURCE = "web"  # … and when the web screen names none
# Catalog keys of the words the server writes into the page (the capturing member's language).
TITLE_PREFIX_KEY = "capture.title_prefix"
FOOTER_KEY = "capture.footer"
CAPTURE_KEYS = (TITLE_PREFIX_KEY, FOOTER_KEY)
TIME_FORMAT = "%Y-%m-%d %H:%M"
CREATED, REPLAYED = 201, 200
BAD_REQUEST, UNAUTHORIZED, FORBIDDEN = 400, 401, 403
CONFLICT, UNPROCESSABLE, TOO_MANY = 409, 422, 429
SENSITIVE_CODE = "sensitive"
CALLER_REFUSALS = frozenset(
    {RejectCode.OUT_OF_SCOPE, RejectCode.FORBIDDEN, RejectCode.UNKNOWN_ACTOR}
)
NOTE_FIELDS = ("text", "url", "source", "key")
# The kinds a 422 may name — the screen (SCR-096) carries each one's words (`boundary.<kind>`).
SCREEN_SECRET_KINDS = tuple(kind.value for kind in SensitiveKind)
Clock = Callable[[], datetime]


@dataclass(frozen=True, slots=True)
class CaptureAnswer:
    status: int
    body: dict[str, JsonValue]
    headers: Mapping[str, str] = field(default_factory=dict)


def refusal(status: int, error: str, **extra: JsonValue) -> CaptureAnswer:
    return CaptureAnswer(status, {"error": error, **extra})


UNAUTHORIZED_ANSWER = CaptureAnswer(
    UNAUTHORIZED, {"error": "unauthorized"}, {"WWW-Authenticate": 'Bearer realm="capture"'}
)
LIMIT_SECONDS = int(CAPTURE_WINDOW.total_seconds())
TOO_MANY_ANSWER = CaptureAnswer(
    TOO_MANY, {"error": "too_many_requests"}, {"Retry-After": str(LIMIT_SECONDS)}
)


@dataclass(frozen=True, slots=True)
class Capturer:
    """Who captures: the member, what the per-minute limit counts (`pat-<n>` · a session), the
    language of the words the server adds, and — for a token — its name, scope and connection."""

    person_id: str
    limit_key: str
    locale: str | None
    source: str  # the footer's source when the request names none
    client: str | None = None
    scope: TokenScope | None = None
    connection: AiConnection | None = None


@dataclass(frozen=True, slots=True)
class Submission:
    note: Note
    key: str | None  # the idempotency key, None = a fresh command id


def _value(fields: Mapping[str, object], name: str) -> str | None:
    """A sent text value, None when absent or empty. Raises ValueError when it is not text."""
    value = fields.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(name)
    return value


def read_submission(fields: Mapping[str, object], key_header: str | None) -> Submission | str:
    """The note and key in the sent fields, or the name of the first field that is wrong."""
    try:
        text, url, source, key = (_value(fields, name) for name in NOTE_FIELDS)
    except ValueError as wrong:
        return str(wrong)
    note = Note(text or "", url, source)
    problem = note_problem(note)
    if problem is not None:
        return problem
    chosen = key_header or key
    if chosen is not None and (not chosen.strip() or len(chosen) > KEY_MAX_LENGTH):
        return "key"
    return Submission(note, chosen)


def refused_answer(refused: Rejected) -> CaptureAnswer:
    """A refusal of the write function as the device sees it — never the text it sent."""
    if refused.code is RejectCode.INVALID:
        found = {str(e.params.get("kind")) for e in refused.errors if e.code == SENSITIVE_CODE}
        if found:
            kinds: list[JsonValue] = list(sorted(found))
            return refusal(UNPROCESSABLE, "secret_found", kinds=kinds)
        fields: list[JsonValue] = [{"field": e.field, "code": e.code} for e in refused.errors]
        return refusal(UNPROCESSABLE, "invalid", fields=fields)
    status = FORBIDDEN if refused.code in CALLER_REFUSALS else CONFLICT
    return refusal(status, refused.code.value)


@dataclass(frozen=True, slots=True)
class CaptureSettings:
    """What the answer and the footer need from the config: the console's address, the company's
    language (for a member without their own) and its time zone."""

    base_url: str
    default_locale: str
    zone: ZoneInfo


class CaptureDesk:
    """The capture endpoint's work, bound to the workspace's service and its inbox page."""

    def __init__(
        self,
        service: Service,
        tokens: PersonalTokens,
        catalog: Catalog,
        inbox: str,
        settings: CaptureSettings,
        clock: Clock,
    ) -> None:
        self.service = service
        self.tokens = tokens
        self.catalog = catalog
        self.inbox = inbox
        self.settings = settings
        self._clock = clock
        self._recent = SlidingWindow(clock, CAPTURE_WINDOW)

    # -- who ------------------------------------------------------------------------------------

    def bearer(self, token: str) -> Capturer | CaptureAnswer:
        """The member a `capture` token belongs to; 401 for no live token or a `feed` token (it
        opens only the task feed — ADR-023 ②), 403 for another scope."""
        found = self.tokens.verify(token)
        if found is None or found.scope is TokenScope.FEED:
            return UNAUTHORIZED_ANSWER
        if found.scope is not TokenScope.CAPTURE:
            return refusal(FORBIDDEN, "insufficient_scope")
        member = self.tokens.members.by_id(found.person_id)
        return Capturer(
            person_id=found.person_id,
            limit_key=found.key,
            locale=member.locale if member is not None else None,
            source=TOKEN_SOURCE,
            client=found.name,
            scope=TokenScope.CAPTURE,
            connection=AiConnection(found.key, found.sensitive_read is not SensitiveRead.OFF),
        )

    @staticmethod
    def member(person_id: str, locale: str | None, session: str | None) -> Capturer:
        """A signed-in member on the web screen — a person's path, with no connection. The limit
        counts the session (its cookie's hash), or the member when there is no cookie."""
        counted = SESSION_KEY + token_hash(session or person_id)
        return Capturer(person_id, counted, locale, WEB_SOURCE)

    # -- the capture ----------------------------------------------------------------------------

    def capture(
        self, who: Capturer, fields: Mapping[str, object], key_header: str | None
    ) -> CaptureAnswer:
        if self._recent.count(who.limit_key) >= CAPTURES_PER_MINUTE:
            return TOO_MANY_ANSWER
        self._recent.add(who.limit_key)
        submitted = read_submission(fields, key_header)
        if isinstance(submitted, str):
            return refusal(BAD_REQUEST, "invalid", field=submitted)
        try:
            applied = self.service.apply(self._command(who, submitted))
        except Rejected as refused:
            return refused_answer(refused)
        return self._saved(applied)

    def _command(self, who: Capturer, submitted: Submission) -> Command:
        note = submitted.note
        locale = who.locale or self.settings.default_locale
        footer = self.catalog.text(
            locale, FOOTER_KEY, {"source": note.source or who.source, "at": self._stamp()}
        )
        page = note_page(note, self.catalog.text(locale, TITLE_PREFIX_KEY), footer)
        key = submitted.key
        return Command(
            cmd=f"{KEY_PREFIX}{who.person_id}:{key}" if key else uuid4().hex,
            action=ACTION,
            actor=who.person_id,
            via=Via.WEB,
            client=who.client,
            args={
                "title": page.title,
                "summary": page.summary,
                "body": page.body,
                "kind": NOTE_KIND,
                "parent": self.inbox,
            },
            scope=who.scope,
            connection=who.connection,
        )

    def _stamp(self) -> str:
        """Now in the company time zone, with its offset: `2026-11-25 14:03 +09:00`."""
        local = self._clock().astimezone(UTC).astimezone(self.settings.zone)
        offset = local.strftime("%z")
        return f"{local.strftime(TIME_FORMAT)} {offset[:3]}:{offset[3:]}"

    def _saved(self, applied: Applied) -> CaptureAnswer:
        route = self.service.active.get("page").route
        url = f"{self.settings.base_url.rstrip('/')}/{route}/{applied.target}"
        status = REPLAYED if applied.replayed else CREATED
        return CaptureAnswer(status, {"id": applied.target, "url": url})
