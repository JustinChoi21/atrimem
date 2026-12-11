"""Synthetic console fixtures (REQ-001): two members, settings and a cookie authenticator.

Sign-in arrives with I-05; until then a test signs in by setting `SESSION_COOKIE` to a member id.
"""

from collections.abc import Callable, Mapping

from atrium.app.web.server import ConsoleSettings
from atrium.app.web.viewer import Viewer

DANA = Viewer(id="P-1", name="Dana Example", role="admin")
SAM = Viewer(id="P-2", name="Sam Example", role="member", locale="ko")
SESSION_COOKIE = "test_session"


def synthetic_settings(**changes: object) -> ConsoleSettings:
    base: dict[str, object] = {
        "company_name": "Example Co",
        "base_url": "https://atrium.example.com",
        "default_locale": "en",
        "version": "0.0.0-test",
        "type_routes": {"person": "/people", "task": "/tasks"},
    }
    return ConsoleSettings(**(base | changes))  # type: ignore[arg-type]


def cookie_auth(viewers: Mapping[str, Viewer]) -> Callable[[Mapping[str, str]], Viewer | None]:
    def auth(cookies: Mapping[str, str]) -> Viewer | None:
        return viewers.get(cookies.get(SESSION_COOKIE, ""))

    return auth
