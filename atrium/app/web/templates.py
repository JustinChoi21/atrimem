"""The console's Jinja2 environment — the only file that imports jinja2 (ARCHITECTURE §9).

Templates call `t("<key>", name=...)` for every UI string (ADR-008 ①); the page's locale is bound in
the render context, so a template never picks a language itself. `|markdown` draws a page body;
`|doc_markdown(folder)` a project document (issue #49). `static_url('app.css')` is the only way a
template links a static file: it adds the file's content version (`assets.py` · issue 137).
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, pass_context, select_autoescape
from jinja2.filters import do_mark_safe
from jinja2.runtime import Context

from atrium.app.web.assets import StaticAssets, static_assets
from atrium.app.web.docs import render_doc
from atrium.app.web.entity_display import Phrase
from atrium.app.web.markdown import render as render_markdown
from atrium.core.i18n import DEFAULT_LOCALE, Catalog

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
LOCALE_VAR = "locale"


def _known(key: str, known: frozenset[str]) -> bool:
    return key in known or f"{key}.other" in known


class Renderer:
    """`reference_paths` (`W` → `/pages` …) lets `|markdown` link bare references (#66); `home`
    (Atrium's own origin) keeps its absolute URLs internal (#67); `assets` versions the static
    links (issue 137) — the server serves the same `StaticAssets`. `extra` are extensions'
    template folders, searched after the core's (issue 148 — a name in two refuses the start)."""

    def __init__(
        self,
        catalog: Catalog,
        directory: Path = TEMPLATES_DIR,
        reference_paths: Mapping[str, str] | None = None,
        home: str | None = None,
        assets: StaticAssets | None = None,
        extra: Sequence[Path] = (),
    ) -> None:
        self.catalog = catalog
        self.assets = assets if assets is not None else static_assets()
        self.env = Environment(
            loader=FileSystemLoader([directory, *extra]),
            autoescape=select_autoescape(default=True, default_for_string=True),
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
        )

        @pass_context
        def t(context: Context, key: str, **params: object) -> str:
            return catalog.text(context.get(LOCALE_VAR, DEFAULT_LOCALE), key, params)

        known = catalog.keys(DEFAULT_LOCALE)

        @pass_context
        def say(context: Context, phrase: Phrase) -> str:
            """A `Phrase` in the page's locale — its first key the catalog knows."""
            locale = context.get(LOCALE_VAR, DEFAULT_LOCALE)
            key = next((k for k in phrase.keys if _known(k, known)), phrase.keys[-1])
            params = dict(phrase.params)
            for name, keys in phrase.keyed.items():
                params[name] = ", ".join(catalog.text(locale, k) for k in keys)
            return catalog.text(locale, key, params)

        self.env.globals["t"] = t
        self.env.globals["say"] = say
        self.env.globals["static_url"] = self.assets.url
        # Page bodies (SCR-077): atrium/app/web/markdown.py escapes everything it does not turn into
        # tags.
        paths = dict(reference_paths or {})
        self.env.filters["markdown"] = lambda text: do_mark_safe(
            render_markdown(str(text or ""), paths, home)
        )
        # Project docs (SCR-095): the same escaping, plus pipe tables and doc-folder links.
        self.env.filters["doc_markdown"] = lambda text, folder: do_mark_safe(
            render_doc(str(text or ""), str(folder))
        )

    def render(self, name: str, context: Mapping[str, Any]) -> str:
        return self.env.get_template(name).render(context)
