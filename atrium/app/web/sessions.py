"""The console's authenticator: session cookie → signed-in member (ADR-006 ③ · ARCHITECTURE §7).

`atrium/core/auth` checks the session (hash lookup · idle 14 days · active member); this file turns
the member into the `Viewer` the screens are drawn for, with the CSRF token bound to the session
and the member's theme: their own choice (`user_prefs` `ui.theme`), else the install's
`[console] theme`, else light (issue 165).
"""

from collections.abc import Callable, Mapping

from atrium.app.web.security import SESSION_COOKIE, session_csrf
from atrium.app.web.viewer import DEFAULT_THEME, THEME_PREF, Viewer, choose_theme
from atrium.core.auth import Accounts

# (person id, key) → the member's stored value — `Service.user_pref` (`user_prefs`, REQ-074).
PrefReader = Callable[[str, str], str | None]


class SessionAuth:
    def __init__(
        self,
        accounts: Accounts,
        key: bytes,
        theme: str = DEFAULT_THEME,
        prefs: PrefReader | None = None,
    ) -> None:
        self.accounts = accounts
        self._key = key
        self._theme = theme  # `[console] theme` — the install default (issue 165)
        self._prefs = prefs

    def __call__(self, cookies: Mapping[str, str]) -> Viewer | None:
        token = cookies.get(SESSION_COOKIE)
        if not token:
            return None
        member = self.accounts.session_member(token)
        if member is None:
            return None
        return Viewer(
            id=member.id,
            name=member.name,
            role=member.role,
            locale=member.locale,
            theme=choose_theme(self._own_theme(member.id), self._theme),
            csrf=session_csrf(self._key, token),
        )

    def _own_theme(self, person_id: str) -> str | None:
        return None if self._prefs is None else self._prefs(person_id, THEME_PREF)
