"""The common screens follow the registry (REQ-016 · REQ-027) and every console POST is a catalog
action (ADR-003 ⑥).

- defining one more (synthetic) type gives it list · new · detail · edit with no web code
- every POST in the route ledger names a catalog action, or is listed as not touching company data
- each entity POST runs exactly the action its route declares
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from registry_samples import ORGANIZATION_SQL, registry_with_organization
from service_samples import (
    ADMIN,
    ALL_TYPES,
    BOOTSTRAP,
    StepClock,
    as_object,
    command,
    make_service,
)
from starlette.testclient import TestClient
from test_web_entity_screens import post
from web_samples import DANA, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.routes import NOT_DATA_POSTS, ROUTES, TYPE_ROUTES
from atrium.app.wiring import build_console
from atrium.core.contracts.records import Command, Via
from atrium.core.i18n import Catalog
from atrium.core.service import Applied, Service, bootstrap_members
from atrium.core.store.connection import open_db
from atrium.core.store.migrate import migrate

pytestmark = pytest.mark.integration


def _console_client(service: Service, catalog: Catalog) -> TestClient:
    routes = {t.name: f"/{t.route}" for t in service.active.types}
    console = build_console(
        synthetic_settings(type_routes=routes),
        catalog,
        cookie_auth({DANA.id: DANA}),
        service=service,
    )
    client = TestClient(console.app(), base_url="https://atrium.example.com")
    client.cookies.set(SESSION_COOKIE, DANA.id)
    return client


@pytest.fixture
def org_service(tmp_path: Path) -> Iterator[Service]:
    """Person plus a synthetic Organization with every widget kind and a status field."""
    conn = open_db(tmp_path / "atrium.sqlite", any_thread=True)
    migrate(conn, tmp_path / "backups")
    conn.executescript(ORGANIZATION_SQL)
    service = Service(conn, registry_with_organization(tmp_path), ["organization"], StepClock())
    bootstrap_members(service, BOOTSTRAP)
    yield service
    conn.close()


def test_one_more_type_gets_list_new_detail_and_edit_screens(
    org_service: Service, catalog: Catalog
) -> None:
    client = _console_client(org_service, catalog)
    listing = client.get("/orgs")
    assert listing.status_code == 200
    # The core sidebar has no entry for company types (#148) — an extension's `MenuItem` adds one.
    assert 'href="/orgs"' not in listing.text.split("<main", 1)[0]
    form = client.get("/orgs/new").text
    for name, widget in (
        ("name", 'type="text"'),
        ("founded_on", 'type="date"'),
        ("next_call_at", 'type="datetime-local"'),
        ("headcount", 'type="number"'),
    ):
        assert f'name="{name}" value=""' in form and widget in form, name
    assert '<select id="f-relationship" name="relationship"' in form
    assert f'<option value="{ADMIN}">Alex Admin</option>' in form  # the `owner` reference
    created = post(
        client,
        "/orgs/new",
        {
            "name": "Example Works",
            "relationship": "client",
            "founded_on": "2020-02-03",
            "next_call_at": "2026-11-20T15:30",
            "headcount": "12",
            "owner": ADMIN,
        },
    )
    assert created.status_code == 303
    detail = client.get(created.headers["location"]).text
    assert "Example Works" in detail and "2020-02-03" in detail and ">12<" in detail
    assert 'class="badge badge-accent"' in detail  # status_field → badge
    assert f'href="/people/{ADMIN}"' in detail  # the reference links to its object
    org_id = created.headers["location"].split("?")[0].rsplit("/", 1)[1]
    found = as_object(org_service.read(ADMIN, Via.WEB, "organization.get", {"id": org_id}))
    assert found["fields"]["next_call_at"] == "2026-11-20T15:30:00Z"
    edit = client.get(f"/orgs/{org_id}/edit").text
    assert 'name="next_call_at" value="2026-11-20T15:30"' in edit
    assert 'name="headcount" value="12"' in edit


def test_a_switched_off_type_has_no_screens(tmp_path: Path, catalog: Catalog) -> None:
    service = make_service(tmp_path, enabled=(), any_thread=True)
    client = _console_client(service, catalog)
    assert client.get("/orgs").status_code == 404
    assert 'href="/orgs"' not in client.get("/people").text
    service.conn.close()


def test_every_post_route_is_a_catalog_action_or_declared_as_not_data(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=(*ALL_TYPES, "page", "event"))
    try:
        for spec in ROUTES:
            if "POST" not in spec.methods or spec.path == "/mcp":
                continue
            if spec.action is None:
                assert spec.name in NOT_DATA_POSTS, spec.name
                continue
            assert spec.name not in NOT_DATA_POSTS, spec.name
            for type_name in service.active.names():
                action = spec.action.format(type=type_name)
                assert action in service.catalog, action
                assert service.catalog[action].writes, action
    finally:
        service.conn.close()
    assert set(NOT_DATA_POSTS) == {
        s.name for s in ROUTES if "POST" in s.methods and not s.action and s.path != "/mcp"
    }


class RecordingService(Service):
    """A service that remembers the actions the console asked it to apply."""

    applied: list[str]

    def apply(self, command: Command) -> Applied:
        self.applied.append(command.action)
        return super().apply(command)


def test_each_entity_post_runs_the_action_its_route_declares(
    tmp_path: Path, catalog: Catalog
) -> None:
    base = make_service(tmp_path, any_thread=True)
    service = RecordingService(base.conn, base.registry, ("organization", "system"), StepClock())
    service.applied = []
    client = _console_client(service, catalog)
    person = service.apply(command("person.create", name="Uma Contact", kind="contact")).target
    company = service.apply(command("organization.create", name="Example Co")).target
    service.apply(command("external_ref.add", object=person, ext_id="X-1"))
    ref = str(service.conn.execute("SELECT id FROM external_refs").fetchone()[0])
    service.applied.clear()
    link = {"rel": "works_at", "dir": "out", "other": company}
    posts = {
        "entity_new": ("/people/new", {"name": "Vic Contact", "kind": "contact"}),
        "entity_edit": (f"/people/{person}/edit", {"name": "Uma B", "kind": "contact"}),
        "entity_link_add": (f"/people/{person}/links/add", link),
        "entity_link_remove": (f"/people/{person}/links/remove", link),
        "entity_ref_add": (f"/people/{person}/refs/add", {"url": "https://example.com/u"}),
        "entity_ref_remove": (f"/people/{person}/refs/remove", {"ref": ref}),
        "entity_retract": (f"/people/{person}/retract", {"reason": "Test"}),
        "entity_restore": (f"/people/{person}/restore", {}),
    }
    assert set(posts) == {s.name for s in TYPE_ROUTES if "POST" in s.methods}
    for spec in TYPE_ROUTES:
        if spec.name not in posts or spec.action is None:
            continue
        path, data = posts[spec.name]
        response = post(client, path, data)
        assert response.status_code == 303, (spec.name, response.text[-400:])
        assert service.applied[-1] == spec.action.format(type="person"), spec.name
    assert len(service.applied) == len(posts)
    base.conn.close()
