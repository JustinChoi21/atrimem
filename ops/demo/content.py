"""The demo workspace's text — one TOML file per language (`en.toml` · `ko.toml`), same keys.

- `[workspace]`: company and owner names, the MCP instructions, and the words the seed adds itself
  (`contents` · `see` · `date` with `{m}` `{d}` `{w}`).
- `[people]`: `key = [name, title, memo]` — contacts; the e-mail address is the first name
  (the key when the name is not ASCII) at `example.com`.
- `[areas.<area>]`: a top page. `[<area>.<key>]`: a page of that area, under `under` or the top
  page. A page has `title` · `summary` · `kind` and `body`, a list of blocks: the first is the
  page as created, each later one a revision. `ticks` = how many `☐` become `☑`, one revision
  each. `see` = pages and tasks linked at the foot, `about` = people linked. `entries` (one every
  `entries_every` days) or `log` (lines drawn from a pattern) make a log page, newest line first;
  `closed` = the weekday (0 = Monday) that gets no line.
- `[tasks.<key>]`: `due` and `done` in days from the seeding day, `repeat` earlier ones every
  `every` days, `ai` = the AI client that made it.
- `[[recent]]`: a page change in the last 24 hours, `minutes` before the seeding moment.
- `age` = created that many days ago, `new` = created that many minutes ago.

Text may hold `{w:<page key>}` · `{t:<task key>}` (a link target) and `{d+3}` (a date).
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LANGUAGES = ("en", "ko")
# Pages made first, in this order, so they are W-1 to W-22. The memory map seats an area by its top
# page's id (atrium/app/web/map_layout.py `ranking`): with these numbers the areas light every lobe.
FIRST = (
    "personal", "orders", "inbox", "projects", "parents", "recipes", "partners", "sourdough",
    "levain", "order-rules", "suppliers", "regulars", "shop", "open-check", "close-check",
    "learning", "travel", "books", "packing", "staff-schedule", "allergy", "marketing",
)  # fmt: skip
FOLDER = Path(__file__).resolve().parent
Item = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Content:
    workspace: Item
    people: dict[str, list[str]]
    pages: dict[str, Item]  # parents before children; `parent` is a page key or None
    tasks: dict[str, Item]
    recent: list[Item]


def _pages(raw: Item) -> dict[str, Item]:
    pages: dict[str, Item] = {area: {**top, "parent": None} for area, top in raw["areas"].items()}
    for area in raw["areas"]:
        for key, page in raw[area].items():
            parent = page.get("under", area)
            if key in pages or parent not in pages:
                raise ValueError(f"page {key}: the key is taken or its parent comes later")
            pages[key] = {**page, "parent": parent}
    return pages


def load(language: str) -> Content:
    raw = tomllib.loads((FOLDER / f"{language}.toml").read_text(encoding="utf-8"))
    return Content(raw["workspace"], raw["people"], _pages(raw), raw["tasks"], raw["recent"])
