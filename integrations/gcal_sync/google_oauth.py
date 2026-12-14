"""The installed-app OAuth flow for `gcal-sync auth` — opens the browser, the owner signs in and
allows access, and Google hands back a refresh token (ADR-024 ③ ⑩). The only file that imports
`google-auth-oauthlib` (optional extra `gcal`); imported lazily."""

import os
from pathlib import Path

from integrations.gcal_sync.google_session import Consent

# Without it, oauthlib raises when the owner unticks a scope; the bridge wants the narrower grant
# and turns off only the part that needed the missing scope (ADR-025 ⑧).
RELAX_SCOPE = "OAUTHLIB_RELAX_TOKEN_SCOPE"


def browser_authorize(client_file: Path, scopes: tuple[str, ...]) -> Consent:
    """Run the flow on a loopback port and return the refresh token with the scopes granted.
    `prompt=consent` with offline access makes Google issue a refresh token even when the app was
    allowed before."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    os.environ.setdefault(RELAX_SCOPE, "1")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_file), scopes=list(scopes))
    credentials = flow.run_local_server(
        host="localhost", port=0, open_browser=True, access_type="offline", prompt="consent"
    )
    token = getattr(credentials, "refresh_token", None)
    if not token:
        raise RuntimeError("Google returned no refresh token — run auth again")
    granted = getattr(credentials, "granted_scopes", None)
    if isinstance(granted, str):
        granted = granted.split()
    return Consent(str(token), tuple(granted) if granted is not None else None)
