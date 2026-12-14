"""Settings > Connections (SCR-061 · issue 124) — AI connections and their sensitive read switch.

A member sees their own connections; an admin sees everyone's, with the owner, and is the only one
who gets the switch (ADR-021 ⑥): off · on for one hour (the end time shown) · on. A switch change is
the catalog action `connection.set_sensitive_read` — human, admin, console only — so it is a commit
in Activity and the service checks the role again; the next MCP request of that connection reads the
new value (the token check reads it every time). Making and revoking tokens stays in the CLI
(`atrium token`); revoked connections are not listed. A task feed token (scope `feed` — ADR-023) is
listed with its stored filters and last use; it has no switch, because the feed never carries
sensitive tasks.
"""

from dataclasses import dataclass
from urllib.parse import quote
from uuid import uuid4

from atrium.app.connections import ConnectionRow, Connections
from atrium.app.web.entity_display import Shown, relative_time, utc_minute
from atrium.app.web.entity_pages import EntityPages, Outcome, Redirect, Render, Request, form_cmd
from atrium.app.web.entity_pages import status_of as refusal_status
from atrium.app.web.routes import CONNECTIONS_PATH
from atrium.core.contracts.records import Command, FeedFilter, Via
from atrium.core.service import Rejected, Service
from atrium.core.store.sensitive import sensitive_calendars

SWITCH_ACTION = "connection.set_sensitive_read"
CALENDARS_ACTION = "event.set_sensitive_calendars"
SWITCH_VALUES = ("off", "hour", "on")
NOTICES = ("switched", "calendars")


@dataclass(frozen=True, slots=True)
class ConnectionView:
    key: str
    kind: str  # `pat` · `oauth` — `connections.kind.<kind>`
    name: str
    owner: Shown | None  # admins only — a member sees only their own
    scope: str  # `read` · `write` — `connections.scope.<scope>`
    created: Shown
    last_used: Shown | None
    expired: bool
    switch: str  # `off` · `hour` · `on`
    until: str | None
    can_switch: bool
    feed: dict[str, str] | None = None  # a feed token's filters (ADR-023) — catalog key parts


def feed_view(feed: FeedFilter | None) -> dict[str, str] | None:
    """A feed token's filters as Connections shows them: each a `connections.feed.*` key part;
    `priorities` the chosen ones (`p1, p2`), empty for all."""
    if feed is None:
        return None
    return {
        "assignee": feed.assignee.value,
        "priorities": ", ".join(feed.priorities),
        "agent_mail": feed.agent_mail.value,
        "titles": "masked" if feed.mask_titles else "shown",
    }


class ConnectionPages:
    def __init__(self, service: Service, connections: Connections, entities: EntityPages) -> None:
        self.service = service
        self.connections = connections
        self.entities = entities

    def _view(self, request: Request, row: ConnectionRow) -> ConnectionView:
        viewer, now = request.viewer, self.service.now()
        used = row.last_used_at
        return ConnectionView(
            key=row.key,
            kind=row.kind,
            name=row.name,
            owner=self.entities.title(viewer, row.person_id) if viewer.is_admin else None,
            scope=row.scope.value,
            created=relative_time(row.created_at, now),
            last_used=None if used is None else relative_time(used, now),
            expired=row.expired,
            switch=row.switch.value,
            until=utc_minute(row.until),
            can_switch=viewer.is_admin and row.switchable,
            feed=feed_view(row.feed),
        )

    def page(self, request: Request, refused: Rejected | None = None, status: int = 200) -> Render:
        viewer = request.viewer
        rows = self.connections.rows(None if viewer.is_admin else viewer.id)
        notice = request.query.get("notice")
        context = {
            "connections": [self._view(request, row) for row in rows],
            "values": SWITCH_VALUES,
            "is_admin": viewer.is_admin,
            "refused": refused,
            "notice": notice if notice in NOTICES else None,
            "new_cmd": uuid4().hex,
            # Shown only where events exist (ADR-025 ⑥ · issue 243); only an admin changes the list.
            "calendars": self._calendars(),
        }
        return Render("settings_connections.html", context, status)

    def _calendars(self) -> tuple[str, ...] | None:
        if CALENDARS_ACTION not in self.service.catalog:
            return None
        return sensitive_calendars(self.service.conn)

    def set_calendars(self, request: Request) -> Outcome:
        """POST: the sensitive calendars, one name per line."""
        lines = request.form.get("calendars", "").splitlines()
        command = Command(
            cmd=form_cmd(request.form),
            action=request.action or CALENDARS_ACTION,
            actor=request.viewer.id,
            via=Via.WEB,
            args={"calendars": [line.strip() for line in lines if line.strip()]},
        )
        try:
            self.service.apply(command)
        except Rejected as refused:
            return self.page(request, refused, refusal_status(refused))
        return Redirect(f"{CONNECTIONS_PATH}?notice=calendars#sensitive-calendars")

    def set_switch(self, request: Request) -> Outcome:
        """POST: one connection's switch to the value of the button pressed."""
        key = request.path.get("key", "")
        command = Command(
            cmd=form_cmd(request.form),
            action=request.action or SWITCH_ACTION,
            actor=request.viewer.id,
            via=Via.WEB,
            target=key,
            args={"value": request.form.get("value", "")},
        )
        try:
            self.service.apply(command)
        except Rejected as refused:
            return self.page(request, refused, refusal_status(refused))
        return Redirect(f"{CONNECTIONS_PATH}?notice=switched#{quote(key)}")
