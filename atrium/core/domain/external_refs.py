"""External references read as one list (`external_ref.list` — #221) — pure functions.

A reference is one thing outside Atrium that objects point at. Rows with an `ext_id` are the same
reference when their System and `ext_id` are the same (a Drive folder `gdrive:<id>`, however its
link is written); a row without one is its `url`. `group` folds the live rows into references, each
with the objects that carry it (oldest row first, each object once), its first link and its first
label. `host_of` names a link's host (`drive.google.com`), empty when there is no link or no host.
`RefFilter` is what a caller narrows the list by; every condition it holds must match.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

from atrium.core.contracts.records import ExternalRef

BY_ID, BY_URL = "id", "url"
RefKey = tuple[str, str, str]  # (BY_ID, system id or "", ext_id) · (BY_URL, "", url)


def ref_key(system_id: str | None, ext_id: str | None, url: str | None) -> RefKey:
    """Which reference a row (or an answer's item) is."""
    if ext_id:
        return (BY_ID, system_id or "", ext_id)
    return (BY_URL, "", url or "")


def host_of(url: str | None) -> str:
    """The link's host in lower case — "" without a link, or for one with no host."""
    if not url:
        return ""
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return ""
    return host or ""


@dataclass(frozen=True, slots=True)
class Reference:
    key: RefKey
    system_id: str | None
    ext_id: str | None
    url: str | None  # the first row's link that has one
    label: str | None  # the first row's label that has one
    host: str
    urls: tuple[str, ...]  # every link of its rows, each once
    labels: tuple[str, ...]  # every label of its rows, each once
    objects: tuple[str, ...]  # the objects that carry it, oldest row first, each once

    @property
    def name(self) -> str:
        """What a list sorts it by: its label, else its link, else its `ext_id`."""
        return self.label or self.url or self.ext_id or ""


def _reference(key: RefKey, rows: list[ExternalRef]) -> Reference:
    urls = tuple(dict.fromkeys(r.url for r in rows if r.url))
    labels = tuple(dict.fromkeys(r.label for r in rows if r.label))
    first = rows[0]
    url = urls[0] if urls else None
    return Reference(
        key=key,
        system_id=first.system_id,
        ext_id=first.ext_id or None,
        url=url,
        label=labels[0] if labels else None,
        host=host_of(url),
        urls=urls,
        labels=labels,
        objects=tuple(dict.fromkeys(r.object_id for r in rows)),
    )


def group(rows: Iterable[ExternalRef]) -> list[Reference]:
    """`rows` (oldest first) folded into references, in list order: by host — references without
    a link last — then by name (case ignored), then by key."""
    found: dict[RefKey, list[ExternalRef]] = {}
    for row in rows:
        found.setdefault(ref_key(row.system_id, row.ext_id, row.url), []).append(row)
    references = [_reference(key, kept) for key, kept in found.items()]
    return sorted(references, key=lambda r: (r.host == "", r.host, r.name.casefold(), r.key))


@dataclass(frozen=True, slots=True)
class RefFilter:
    host: str | None = None  # the link's host, case ignored
    label: str | None = None  # a part of any of its labels, case ignored
    ext_id_prefix: str | None = None  # how its `ext_id` starts (`gdrive:`)
    ext_id: str | None = None  # its `ext_id`, exactly
    url: str | None = None  # one of its links, exactly
    object_id: str | None = None  # an object that carries it

    def keeps(self, ref: Reference, *, by_host: bool = True) -> bool:
        """Whether `ref` matches every condition — the host only when `by_host`."""
        checks = (
            not by_host or self.host is None or ref.host == self.host.casefold(),
            self.label is None or any(self.label.casefold() in t.casefold() for t in ref.labels),
            self.ext_id_prefix is None or (ref.ext_id or "").startswith(self.ext_id_prefix),
            self.ext_id is None or ref.ext_id == self.ext_id,
            self.url is None or self.url in ref.urls,
            self.object_id is None or self.object_id in ref.objects,
        )
        return all(checks)
