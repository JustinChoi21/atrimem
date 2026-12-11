"""Extension screens (ADR-017 ⑦ C4 · issue 148) — what an extension route's endpoint gets and gives.

An extension route is a session route of the ledger (`routes.ledger`): `server.py` checks sign-in
first, then hands the endpoint a `ScreenRequest` — the contract's narrow `RouteRequest`, never the
Starlette request or the service itself. The endpoint answers with what `render` · `redirect` ·
`not_found` gave; `server.py` draws it like a type screen's outcome (ADR-007 ③).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from atrium.app.web.entity_pages import Outcome, Redirect, Render
from atrium.app.web.nav import SIDEBAR, Sidebar
from atrium.app.web.routes import RouteSpec
from atrium.app.web.viewer import Viewer
from atrium.core.contracts.extension import RouteRequest
from atrium.core.contracts.records import JsonValue, Via
from atrium.core.service import Service

Endpoint = Callable[[RouteRequest], object]


@dataclass(frozen=True, slots=True)
class ExtensionScreens:
    """What the installed extensions add to the console: template folders (after the core's), the
    sidebar with their entries, and their routes with each one's endpoint by route name."""

    templates: tuple[Path, ...] = ()
    sidebar: Sidebar = SIDEBAR
    routes: tuple[RouteSpec, ...] = ()
    endpoints: Mapping[str, Endpoint] = field(default_factory=dict)


class NoService(LookupError):
    """`read` on a console assembled without the service — there is nothing to read."""


class ScreenRequest:
    """One signed-in request as an extension endpoint sees it (`RouteRequest`)."""

    def __init__(
        self,
        viewer: Viewer,
        locale: str,
        path_params: Mapping[str, str],
        query: Mapping[str, str],
        service: Service | None,
    ) -> None:
        self._viewer = viewer
        self._locale = locale
        self._path_params = dict(path_params)
        self._query = dict(query)
        self._service = service

    @property
    def viewer_id(self) -> str:
        return self._viewer.id

    @property
    def viewer_is_admin(self) -> bool:
        return self._viewer.is_admin

    @property
    def locale(self) -> str:
        return self._locale

    @property
    def path_params(self) -> Mapping[str, str]:
        return self._path_params

    @property
    def query(self) -> Mapping[str, str]:
        return self._query

    def read(self, action: str, args: Mapping[str, object] | None = None) -> object:
        """A read action as the viewer (`via=web`); the service's refusal (`Rejected`) ends the
        request with 404 in `server.py`."""
        if self._service is None:
            raise NoService(action)
        values = cast(Mapping[str, JsonValue], dict(args or {}))
        result: object = self._service.read(self._viewer.id, Via.WEB, action, values)
        return result

    def render(self, template: str, **context: object) -> object:
        return Render(template, cast(dict[str, Any], dict(context)))

    def redirect(self, path: str) -> object:
        """Only a path on this site: anything else goes home."""
        local = path.startswith("/") and not path.startswith("//")
        return Redirect(path if local else "/")

    def not_found(self) -> object:
        return None


def outcome(answer: object) -> Outcome:
    """The endpoint's answer as the console's outcome — only what `ScreenRequest` made."""
    if answer is None or isinstance(answer, Render | Redirect):
        return answer
    raise TypeError(f"an extension endpoint returned {type(answer).__name__}, not a screen answer")
