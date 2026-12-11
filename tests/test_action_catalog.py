"""The action catalog (ADR-003 ③ · ARCHITECTURE §6 · REQ-006 · REQ-007).

- common actions (registry) and named actions (`atrium/core/domain/actions.py`) merge into one
catalog
- every catalog action has a handler, and human actions have no MCP tool
- every catalog write action leaves exactly one commit with at least one event
"""

from collections.abc import Callable
from pathlib import Path

import pytest
from import_samples import import_command
from service_samples import ADMIN, ALL_TYPES, MEMBER, command, make_service, sample_registry

from atrium.app.connections import Connections
from atrium.app.wiring import build_oauth, build_tokens, utc_now
from atrium.core.contracts.records import Command, JsonValue, TokenScope, Via
from atrium.core.domain.actions import NAMED_ACTIONS
from atrium.core.registry import COMMON_ACTIONS, Grade, load_registry
from atrium.core.service import Service, build_catalog

# Every type the tests define, Pages (I-21) included — Page is not always on.
WITH_PAGES = (*ALL_TYPES, "page")
# Write actions whose implementation belongs to a later issue — refused with `not_available`.
PENDING_WRITES = {"purge": "I-23 — atrium/core/store/purge.py (ADR-004)"}


def test_catalog_holds_every_common_action_of_every_type_and_the_named_actions(
    tmp_path: Path,
) -> None:
    registry = sample_registry(tmp_path)
    catalog = build_catalog(registry)
    common = {f"{t}.{verb}" for t in registry.names() for verb in COMMON_ACTIONS}
    named = {action.id for action in NAMED_ACTIONS}
    assert set(catalog) == common | named
    assert not common & named


def test_switched_off_types_leave_the_catalog(tmp_path: Path) -> None:
    catalog = build_catalog(sample_registry(tmp_path).active([]))
    assert {entry.type_name for entry in catalog.values()} == {"person", "task", None}


def test_human_actions_have_no_mcp_tool_and_mcp_tools_are_unique() -> None:
    catalog = build_catalog(load_registry())
    assert all(e.mcp_tool is None for e in catalog.values() if e.grade is Grade.HUMAN)
    named_tools = [e.mcp_tool for e in catalog.values() if e.verb is None and e.mcp_tool]
    assert len(named_tools) == len(set(named_tools))
    person = {e.verb: e.mcp_tool for e in catalog.values() if e.type_name == "person"}
    assert person == {
        "list": "list",
        "get": "get",
        "search": "search",
        "create": "create",
        "update": "update",
        "retract": None,
        "restore": None,
        "purge": None,
    }


def test_every_catalog_action_has_a_handler(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=WITH_PAGES)
    assert [action for action in service.catalog if not service.handles(action)] == []


# -- every write leaves a commit -------------------------------------------------------------------

Scenario = Callable[[Service], Command]


def _org(service: Service, name: str = "Example Co") -> str:
    return service.apply(command("organization.create", name=name)).target


def _contact(service: Service) -> str:
    return service.apply(command("person.create", name="Uma Contact", kind="contact")).target


def _retracted(service: Service, type_name: str, create_args: dict[str, JsonValue]) -> str:
    target = service.apply(command(f"{type_name}.create", args=create_args)).target
    service.apply(command(f"{type_name}.retract", target=target, reason="Test"))
    return target


def _linked(service: Service) -> dict[str, str]:
    ends = {"from": _contact(service), "rel": "works_at", "to": _org(service)}
    service.apply(command("link.add", args=ends))
    return ends


def _ref_removal(service: Service) -> Command:
    org = _org(service)
    service.apply(command("external_ref.add", object=org, ext_id="X-1"))
    ref = service.conn.execute("SELECT id FROM external_refs").fetchone()[0]
    return command("external_ref.remove", object=org, ref=ref)


def _task(service: Service) -> str:
    return service.apply(command("task.create", title="Sample task")).target


def _note_retraction(service: Service) -> Command:
    task = _task(service)
    service.apply(command("task.add_note", target=task, body="First note"))
    return command("task.retract_note", target=task, note=f"{task}.1", reason="Typo")


def _switch_on(service: Service) -> Command:
    """A personal token of the admin's, its switch joined to the service as `assemble` does."""
    tokens = build_tokens(service)
    service.connections = Connections(tokens, build_oauth(service), utc_now)
    issued = tokens.create(ADMIN, "Synthetic client", TokenScope.READ)
    return command(
        "connection.set_sensitive_read", actor=ADMIN, target=issued.record.key, value="on"
    )


_TITLE_FIELD = {"person": "name", "task": "title", "page": "title"}


def _page(service: Service) -> str:
    return service.apply(command("page.create", title="Sample page", body="First body")).target


def _mentions_behind(service: Service) -> Command:
    """A page that names a page created after it — its mentions wait for the backfill (#66)."""
    service.apply(command("page.create", title="Earlier", body="See W-2."))
    _page(service)
    return command("page.fill_mentions", actor=ADMIN, via=Via.SYSTEM)


def _scenario(action: str) -> Scenario:
    """A command that must succeed for `action`, set up on a fresh workspace."""
    type_name, _, verb = action.partition(".")
    named: dict[str, Scenario] = {
        "link.add": lambda s: command(
            "link.add", args={"from": _contact(s), "rel": "works_at", "to": _org(s)}
        ),
        "link.remove": lambda s: command("link.remove", args=_linked(s)),
        "external_ref.add": lambda s: command("external_ref.add", object=_org(s), ext_id="X-1"),
        "external_ref.remove": _ref_removal,
        "task.set_status": lambda s: command("task.set_status", target=_task(s), status="ready"),
        "task.assign": lambda s: command("task.assign", target=_task(s), assignee=MEMBER),
        "task.add_note": lambda s: command("task.add_note", target=_task(s), body="Progress"),
        "task.retract_note": _note_retraction,
        "page.revise": lambda s: command("page.revise", target=_page(s), body="Second body"),
        "page.edit": lambda s: command(
            "page.edit", target=_page(s), base_ver=1, old="First", new="Second"
        ),
        "page.append": lambda s: command("page.append", target=_page(s), content="More"),
        "page.fill_mentions": _mentions_behind,
        "page.set_sensitive": lambda s: command(
            "page.set_sensitive", actor=ADMIN, target=_page(s), sensitive=True
        ),
        "task.set_sensitive": lambda s: command(
            "task.set_sensitive", actor=ADMIN, target=_task(s), sensitive=True
        ),
        "page.import": import_command,
        "connection.set_sensitive_read": _switch_on,
        "person.set_locale": lambda s: command("person.set_locale", target=MEMBER, locale="ko"),
        "commit.undo": lambda s: command(
            "commit.undo", args={"seq": s.apply(command("organization.create", name="Undo")).seq}
        ),
    }
    if action in named:
        return named[action]
    title = _TITLE_FIELD.get(type_name, "name")
    create_args: dict[str, JsonValue] = (
        {"name": "Vic Contact", "kind": "contact"} if type_name == "person" else {title: "Sample"}
    )
    if verb == "create":
        return lambda s: command(action, args=create_args)
    if verb == "update":
        return lambda s: command(
            action,
            target=s.apply(command(f"{type_name}.create", args=create_args)).target,
            args={title: "Renamed"},
        )
    if verb == "retract":
        return lambda s: command(
            action,
            target=s.apply(command(f"{type_name}.create", args=create_args)).target,
            reason="Duplicate",
        )
    if verb == "restore":
        return lambda s: command(action, actor=ADMIN, target=_retracted(s, type_name, create_args))
    raise AssertionError(f"no scenario for {action}")


def _write_actions(tmp_path: Path) -> list[str]:
    service = make_service(tmp_path, enabled=WITH_PAGES)
    return sorted(
        action
        for action, entry in service.catalog.items()
        if entry.writes and entry.verb not in PENDING_WRITES
    )


@pytest.mark.integration
def test_pending_writes_are_only_the_listed_ones(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=WITH_PAGES)
    pending = {e.verb for e in service.catalog.values() if e.writes and e.verb in PENDING_WRITES}
    assert pending == set(PENDING_WRITES)


@pytest.mark.integration
def test_every_catalog_write_action_leaves_one_commit(tmp_path: Path) -> None:
    actions = _write_actions(tmp_path / "catalog")
    assert len(actions) >= 4 * 3 + 4  # 4 common writes for 3 types + relations
    for index, action in enumerate(actions):
        service = make_service(tmp_path / f"w{index}", enabled=WITH_PAGES)
        cmd = _scenario(action)(service)
        commits = service.conn.execute("SELECT count(*) FROM commits").fetchone()[0]
        applied = service.apply(cmd)
        after = service.conn.execute("SELECT count(*) FROM commits").fetchone()[0]
        assert after == commits + 1, action
        row = service.conn.execute(
            "SELECT action, actor, via FROM commits WHERE seq = ?", (applied.seq,)
        ).fetchone()
        assert row == (action, cmd.actor, cmd.via.value), action
        events = service.conn.execute(
            "SELECT count(*) FROM commit_events WHERE seq = ?", (applied.seq,)
        ).fetchone()[0]
        assert events >= 1, action


@pytest.mark.integration
def test_read_actions_leave_no_commit(tmp_path: Path) -> None:
    service = make_service(tmp_path, enabled=WITH_PAGES)
    org, page = _org(service), _page(service)
    before = service.conn.execute("SELECT count(*) FROM commits").fetchone()[0]
    reads: dict[str, dict[str, JsonValue]] = {
        "person.list": {},
        "person.get": {"id": MEMBER},
        "organization.search": {"query": "Example"},
        "organization.get": {"id": org},
        "schema.describe": {},
        "activity.list": {"limit": 5},
        "page.history": {"id": page},
    }
    for action, args in reads.items():
        service.read(MEMBER, Via.MCP, action, args)
    assert service.conn.execute("SELECT count(*) FROM commits").fetchone()[0] == before
