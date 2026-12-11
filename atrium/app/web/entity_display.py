"""How stored values look on the console's common screens (SCREENS §1 · §4).

A `Shown` is one value ready for the template: either data (`text` — never translated, ADR-008 ⑥)
or a catalog key with parameters (`key`), optionally a link, a hover title or a `<time>` stamp.
Times are relative ("3h ago") with the absolute UTC time on hover (SCREENS §1 시각).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

from atrium.core.contracts.records import JsonValue
from atrium.core.registry.keys import value_label
from atrium.core.registry.model import FieldDef, FieldKind, TypeDef

MINUTE = 60
HOUR = 60 * MINUTE
DAY = 24 * HOUR
RELATIVE_DAYS = 30  # older than this shows the date instead of "n days ago"
ABSOLUTE_FORMAT = "%Y-%m-%d %H:%M UTC"


@dataclass(frozen=True, slots=True)
class Shown:
    text: str | None = None  # data, shown as written
    key: str | None = None  # an i18n key, with `params`
    params: Mapping[str, object] = field(default_factory=dict)
    href: str | None = None
    title: str | None = None  # hover text
    stamp: str | None = None  # ISO time for `<time datetime>`
    multiline: bool = False

    @property
    def empty(self) -> bool:
        return self.text is None and self.key is None


EMPTY = Shown()


@dataclass(frozen=True, slots=True)
class Phrase:
    """A sentence for the template's `say()`: the first of `keys` the catalog has, filled with
    `params` (data, as written) and `keyed` (each a list of catalog keys whose texts are joined
    with ", " — field names, type names). Lets a summary fall back to a generic key.
    """

    keys: tuple[str, ...]
    params: Mapping[str, object] = field(default_factory=dict)
    keyed: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


def parse_utc(stamp: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def utc_minute(stamp: str | None) -> str | None:
    """`2026-11-25 14:05 UTC` — a moment to the minute; the viewer has no time zone yet (I-14)."""
    moment = None if stamp is None else parse_utc(stamp)
    return None if moment is None else moment.strftime("%Y-%m-%d %H:%M UTC")


def relative_time(stamp: str, now: str) -> Shown:
    """`time.*` key for how long ago `stamp` was, with the absolute UTC time on hover."""
    moment, current = parse_utc(stamp), parse_utc(now)
    if moment is None or current is None:
        return Shown(text=stamp)
    absolute = moment.strftime(ABSOLUTE_FORMAT)
    seconds = max(0, int((current - moment).total_seconds()))
    if seconds < MINUTE:
        key, params = "time.just_now", {}
    elif seconds < HOUR:
        key, params = "time.minutes_ago", {"count": seconds // MINUTE}
    elif seconds < DAY:
        key, params = "time.hours_ago", {"count": seconds // HOUR}
    elif seconds < RELATIVE_DAYS * DAY:
        key, params = "time.days_ago", {"count": seconds // DAY}
    else:
        return Shown(text=moment.date().isoformat(), title=absolute, stamp=stamp)
    return Shown(key=key, params=params, title=absolute, stamp=stamp)


def field_value(
    typedef: TypeDef,
    spec: FieldDef,
    value: JsonValue,
    refs: Mapping[str, tuple[str, str | None]],
    now: str,
) -> Shown:
    """One field's value for a list cell or a detail row."""
    if value is None or value == "":
        return EMPTY
    if spec.kind is FieldKind.ENUM:
        return Shown(key=value_label(typedef.name, spec.name, str(value)))
    if spec.kind is FieldKind.BOOL:
        return Shown(key="common.yes" if value else "common.no")
    if spec.kind is FieldKind.DATETIME:
        return relative_time(str(value), now)
    if spec.kind is FieldKind.REF:
        title, href = refs.get(str(value), (str(value), None))
        return Shown(text=title, href=href, title=str(value))
    return Shown(text=str(value), multiline=spec.kind is FieldKind.MARKDOWN)
