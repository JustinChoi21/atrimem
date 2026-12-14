"""Ending every way a member signs in — sessions, open invite and reset links, personal access
tokens (every scope), OAuth connections and their unused authorization codes (ADR-006 ③ ⑥ ·
Amendment 2026-12-13).

Run in the transaction of the write that makes the member inactive (deactivation or retraction),
so a failed write revokes nothing and a later reactivation brings nothing back: the member signs in
again and makes new tokens and connections. The auth tables live in the
same `atrium.sqlite` (ADR-006 ⑦); `atrium/core/auth/` reads and writes them otherwise.
"""

import sqlite3

_REVOKE = (
    "UPDATE sessions SET revoked_at = ? WHERE person_id = ? AND revoked_at IS NULL",
    "UPDATE invites SET revoked_at = ? "
    "WHERE person_id = ? AND used_at IS NULL AND revoked_at IS NULL",
    "UPDATE personal_tokens SET revoked_at = ? WHERE person_id = ? AND revoked_at IS NULL",
    "UPDATE oauth_grants SET revoked_at = ? WHERE person_id = ? AND revoked_at IS NULL",
    # An unused code would open a new grant; spent, it opens nothing (a replay of a code that
    # never opened a grant revokes nothing either).
    "UPDATE oauth_codes SET used_at = ? WHERE person_id = ? AND used_at IS NULL",
)


def revoke_member_access(conn: sqlite3.Connection, person_id: str, now: str) -> None:
    """Revoke every session, link, token, connection and pending code of `person_id` at `now`."""
    for statement in _REVOKE:
        conn.execute(statement, (now, person_id))
