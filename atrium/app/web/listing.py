"""The shared list query and view model behind the list macro (SCREENS §1 · REQ-023).

Screens parse the query string into `ListQuery`, run their read, and hand `ListView` to the
`list_query` macro. Every link the macro draws (filter chip remove, sort header, page) is built
here, so a list keeps its other parameters when one changes.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlencode

from atrium.core.registry.screens import PAGE_SIZE

SEARCH = "q"
SORT = "sort"
DESCENDING = "desc"
PAGE = "page"
RETRACTED = "retracted"
_RESERVED = (SEARCH, SORT, DESCENDING, PAGE, RETRACTED)
MAX_QUERY_LENGTH = 200


@dataclass(frozen=True, slots=True)
class ListQuery:
    search: str = ""
    sort: str | None = None
    descending: bool = False
    page: int = 1
    include_retracted: bool = False
    filters: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, params: Mapping[str, str], filter_names: Sequence[str]) -> "ListQuery":
        """Read the query string; unknown filters are ignored, a bad page falls back to 1."""
        try:
            page = max(1, int(params.get(PAGE, "1")))
        except ValueError:
            page = 1
        return cls(
            search=params.get(SEARCH, "").strip()[:MAX_QUERY_LENGTH],
            sort=params.get(SORT) or None,
            descending=params.get(DESCENDING) == "1",
            page=page,
            include_retracted=params.get(RETRACTED) == "1",
            filters={n: params[n] for n in filter_names if params.get(n) and n not in _RESERVED},
        )

    def params(self) -> dict[str, str]:
        """The query back as parameters (defaults left out, so URLs stay short)."""
        out: dict[str, str] = {}
        if self.search:
            out[SEARCH] = self.search
        out |= dict(self.filters)
        if self.sort:
            out[SORT] = self.sort
        if self.descending:
            out[DESCENDING] = "1"
        if self.include_retracted:
            out[RETRACTED] = "1"
        if self.page > 1:
            out[PAGE] = str(self.page)
        return out

    def ordered(self, default: tuple[str, bool] | None = None) -> tuple[str | None, bool]:
        """The column and direction the rows are read in: the `sort` asked for, else the screen's
        `default` — but never under a search, which reads by rank without a `sort`
        (issues 111 · 154)."""
        if self.sort or self.search or default is None:
            return self.sort, self.descending
        return default

    def url(self, path: str, **changes: Any) -> str:
        query = urlencode(replace(self, **changes).params())
        return f"{path}?{query}" if query else path


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    label_key: str
    sortable: bool = True


@dataclass(frozen=True, slots=True)
class FilterOption:
    value: str
    label_key: str
    text: str | None = None  # data shown as written (an object's title) instead of `label_key`


@dataclass(frozen=True, slots=True)
class Filter:
    name: str
    label_key: str
    options: tuple[FilterOption, ...]


@dataclass(frozen=True, slots=True)
class Chip:
    label_key: str
    value_key: str
    remove_url: str
    value_text: str | None = None  # data shown as written instead of `value_key`


@dataclass(frozen=True, slots=True)
class SortLink:
    column: Column
    url: str
    current: bool
    descending: bool


@dataclass(frozen=True, slots=True)
class ListView:
    path: str
    query: ListQuery
    columns: tuple[Column, ...]
    filters: tuple[Filter, ...]
    total: int
    page_size: int = PAGE_SIZE
    # Query parameters that are not filters but must survive every link — Tasks' `view=board`.
    sticky: tuple[str, ...] = ()
    # The (column, descending) a screen reads in when the query names no sort and no search —
    # Pages' newest first (issue 154). It stays out of the URLs, so links keep opening on it.
    default_sort: tuple[str, bool] | None = None

    @property
    def kept(self) -> dict[str, str]:
        """The sticky parameters as they are now (the filter form carries them hidden)."""
        return {k: v for k, v in self.query.filters.items() if k in self.sticky}

    @property
    def pages(self) -> int:
        return max(1, -(-self.total // self.page_size))

    def chips(self) -> tuple[Chip, ...]:
        """Active filters, each with a link that drops it (and goes back to page 1)."""
        chips: list[Chip] = []
        for spec in self.filters:
            value = self.query.filters.get(spec.name)
            if value is None:
                continue
            options = {o.value: o for o in spec.options}
            rest = {k: v for k, v in self.query.filters.items() if k != spec.name}
            url = self.query.url(self.path, filters=rest, page=1)
            option = options.get(value)
            if option is None:
                chips.append(Chip(spec.label_key, value, url))
            else:
                chips.append(Chip(spec.label_key, option.label_key, url, option.text))
        return tuple(chips)

    def clear_url(self) -> str:
        return self.query.url(self.path, filters=self.kept, search="", page=1)

    def sort_links(self) -> tuple[SortLink, ...]:
        """Header links: a column sorts ascending; the current ascending one flips to descending
        and the current descending one (a `default_sort` too) to ascending."""
        sort, descending = self.query.ordered(self.default_sort)
        links: list[SortLink] = []
        for column in self.columns:
            current = sort == column.name
            flip = current and not descending
            url = self.query.url(self.path, sort=column.name, descending=flip, page=1)
            links.append(SortLink(column, url, current, current and descending))
        return tuple(links)

    def page_url(self, page: int) -> str:
        return self.query.url(self.path, page=page)

    def retracted_url(self) -> str:
        return self.query.url(self.path, include_retracted=not self.query.include_retracted, page=1)

    @property
    def filtered(self) -> bool:
        return bool(set(self.query.filters) - set(self.sticky) or self.query.search)
