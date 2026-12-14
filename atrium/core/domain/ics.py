"""iCalendar (RFC 5545) for the read-only task feed (ADR-023 ④) — a pure function, no I/O.

`calendar` writes one `VCALENDAR` of all-day `VEVENT`s: `DTSTART;VALUE=DATE` is the day and
`DTEND;VALUE=DATE` the next day (RFC 5545 §3.6.1 — the end is exclusive). Every content line ends in
CRLF and is folded at 75 octets: the rest goes on continuation lines that start with one space, a
UTF-8 character is never split (§3.1). TEXT values are escaped (§3.3.11): backslash, `;`, `,` and
line breaks; other control characters are dropped, since TEXT may not hold them. `URL` is a URI, not
TEXT, so it is written as it is — a value with a line break is refused.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

CRLF = "\r\n"
MAX_LINE_OCTETS = 75  # without the CRLF (RFC 5545 §3.1)
CONTINUATION = " "
DATE_FORMAT = "%Y%m%d"
STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
VERSION = "2.0"
CALSCALE = "GREGORIAN"
METHOD = "PUBLISH"
ONE_DAY = timedelta(days=1)
MAX_PRIORITY = 9  # RFC 5545 §3.8.1.9: 1 highest · 9 lowest · 0 undefined
_TAB = "\t"
_TEXT_ESCAPES = {"\\": "\\\\", ";": "\\;", ",": "\\,", "\n": "\\n"}


class IcsError(ValueError):
    """A value that cannot be written as asked — the message says which."""


@dataclass(frozen=True, slots=True)
class AllDayEvent:
    """One all-day event. `stamp` is when its source last changed (written in UTC); `priority` is
    RFC 5545's 1 (highest) to 9 (lowest), or None to leave it out."""

    uid: str
    day: date
    summary: str
    stamp: datetime
    url: str | None = None
    description: str | None = None
    priority: int | None = None


def escape_text(value: str) -> str:
    """A TEXT value (§3.3.11): `\\` `;` `,` escaped, every line break as `\\n`, and control
    characters other than tab left out."""
    joined = value.replace("\r\n", "\n").replace("\r", "\n")
    kept = (c for c in joined if c == "\n" or c == _TAB or (ord(c) >= 0x20 and ord(c) != 0x7F))
    return "".join(_TEXT_ESCAPES.get(c, c) for c in kept)


def fold(line: str) -> str:
    """One content line folded at `MAX_LINE_OCTETS` octets, each physical line ending in CRLF. A
    continuation line starts with a space, which counts towards its 75 octets."""
    pieces: list[str] = []
    current: list[str] = []
    size, limit = 0, MAX_LINE_OCTETS
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > limit:
            pieces.append("".join(current))
            current, size, limit = [], 0, MAX_LINE_OCTETS - len(CONTINUATION)
        current.append(char)
        size += width
    pieces.append("".join(current))
    return CRLF.join(pieces[:1] + [CONTINUATION + piece for piece in pieces[1:]]) + CRLF


def _uri(value: str) -> str:
    if any(c in value for c in "\r\n"):
        raise IcsError("a URI value cannot hold a line break")
    return value


def utc_stamp(moment: datetime) -> str:
    """A DATE-TIME in UTC (`20261212T093000Z`); a naive moment is taken as UTC already."""
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone(UTC).strftime(STAMP_FORMAT)


def event_lines(event: AllDayEvent) -> list[str]:
    """The event's content lines, unfolded, in a fixed order."""
    if event.priority is not None and not 0 <= event.priority <= MAX_PRIORITY:
        raise IcsError(f"PRIORITY is 0 to {MAX_PRIORITY}")
    lines = [
        "BEGIN:VEVENT",
        f"UID:{escape_text(event.uid)}",
        f"DTSTAMP:{utc_stamp(event.stamp)}",
        f"DTSTART;VALUE=DATE:{event.day.strftime(DATE_FORMAT)}",
        f"DTEND;VALUE=DATE:{(event.day + ONE_DAY).strftime(DATE_FORMAT)}",
        f"SUMMARY:{escape_text(event.summary)}",
    ]
    if event.priority is not None:
        lines.append(f"PRIORITY:{event.priority}")
    if event.url is not None:
        lines.append(f"URL:{_uri(event.url)}")
    if event.description is not None:
        lines.append(f"DESCRIPTION:{escape_text(event.description)}")
    lines.append("TRANSP:TRANSPARENT")  # a due date does not make anyone busy
    lines.append("END:VEVENT")
    return lines


def calendar(events: Iterable[AllDayEvent], prodid: str, name: str | None = None) -> str:
    """The whole `VCALENDAR` as text: CRLF line ends, every line folded. `name` becomes
    `X-WR-CALNAME`, the name calendar apps show for a subscription."""
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        f"VERSION:{VERSION}",
        f"PRODID:{escape_text(prodid)}",
        f"CALSCALE:{CALSCALE}",
        f"METHOD:{METHOD}",
    ]
    if name:
        lines.append(f"X-WR-CALNAME:{escape_text(name)}")
    for event in events:
        lines.extend(event_lines(event))
    lines.append("END:VCALENDAR")
    return "".join(fold(line) for line in lines)


def unfold(text: str) -> Sequence[str]:
    """The content lines of `text` with folding undone — for reading a feed back (tests, checks)."""
    return text.replace(CRLF + CONTINUATION, "").split(CRLF)[:-1]
