"""Who is looking at the console — the signed-in member the screens are drawn for."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

ADMIN = "admin"
THEMES = ("light", "dark")
DEFAULT_THEME = "light"  # the core default (ADR-007 ④); `[console] theme` may change it
THEME_PREF = "ui.theme"  # the member's own choice, kept in `user_prefs` (issue 165)


@dataclass(frozen=True, slots=True)
class Viewer:
    id: str  # the member's Person id (`P-n`)
    name: str
    role: str  # "admin" | "member"
    locale: str | None = None  # profile preference; None = company default
    theme: str = DEFAULT_THEME
    # The CSRF token bound to this viewer's session (ADR-006 ③). None for a viewer without a
    # server-side session; forms then fall back to the double-submit cookie.
    csrf: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN


# Reads the request's cookies and returns the signed-in member, or None. The wiring passes the
# server-side session lookup (`atrium/app/web/sessions.py`); with `nobody` every non-public route is
# 401.
Authenticator = Callable[[Mapping[str, str]], Viewer | None]


def choose_theme(chosen: str | None, install_default: str = DEFAULT_THEME) -> str:
    """The member's own theme → the install default → light. A stored value that is not a theme
    (left by a later version, or by hand) counts as no choice."""
    for theme in (chosen, install_default):
        if theme in THEMES:
            return str(theme)
    return DEFAULT_THEME


def nobody(_cookies: Mapping[str, str]) -> Viewer | None:
    return None
