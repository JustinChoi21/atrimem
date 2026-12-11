"""Console screen specs (SCR-100 · 101 · 102) come from the registry; a new type gets screens."""

from pathlib import Path

from registry_samples import registry_with_organization

from atrium.core.registry import load_registry
from atrium.core.registry.keys import ui_keys
from atrium.core.registry.screens import FieldView, all_screens, screens_for


def test_person_screens_follow_the_definition() -> None:
    screens = screens_for(load_registry(), "person")
    assert screens.list.path == "/people"
    assert screens.detail.path == "/people/{id}"
    assert screens.form.new_path == "/people/new"
    assert [c.name for c in screens.list.columns] == ["name", "kind", "title", "email"]
    kind = screens.list.filters[0]
    assert kind.widget == "select"
    assert [o.value for o in kind.options] == ["member", "contact"]
    assert kind.options[0].label_key == "types.person.values.kind.member"
    assert screens.list.sort == "name" and screens.list.page_size == 50
    assert screens.detail.title_field == "name"
    form = {f.name: f for f in screens.form.fields}
    assert form["memo"].widget == "textarea"
    assert form["role"].when is not None and form["role"].when.values == ("member",)


def test_a_second_type_gets_screens_and_relation_panels(tmp_path: Path) -> None:
    registry = registry_with_organization(tmp_path).active(["organization"])
    assert [s.type_name for s in all_screens(registry)] == ["organization", "person", "task"]
    org = screens_for(registry, "organization")
    assert org.list.path == "/orgs"
    assert org.detail.badge_field == "relationship"
    assert {(p.rel, p.direction, p.types) for p in org.detail.relations} == {
        ("works_at", "in", ("person",)),
        ("owed_to", "in", ("task",)),
    }
    person = screens_for(registry, "person")
    assert {(p.rel, p.direction) for p in person.detail.relations} == {
        ("works_at", "out"),
        ("owed_to", "in"),
    }
    owner = next(f for f in org.form.fields if f.name == "owner")
    assert (owner.widget, owner.ref_types) == ("ref_search", ("person",))


def test_relation_panels_drop_switched_off_types(tmp_path: Path) -> None:
    registry = registry_with_organization(tmp_path).active([])
    # Only always-on Tasks may point at a Person (`owed_to`); Organization is off.
    assert {(p.rel, p.direction) for p in screens_for(registry, "person").detail.relations} == {
        ("owed_to", "in")
    }
    task = screens_for(registry, "task")
    assert {(p.rel, p.types) for p in task.detail.relations} == {("owed_to", ("person",))}


def test_every_label_a_screen_names_is_a_known_ui_key(tmp_path: Path) -> None:
    registry = registry_with_organization(tmp_path)
    keys = ui_keys(registry)
    for screens in all_screens(registry):
        views: list[FieldView] = [*screens.list.columns, *screens.form.fields]
        assert screens.title_key in keys
        for view in views:
            assert view.label_key in keys
            assert all(option.label_key in keys for option in view.options)
        assert all(panel.label_key in keys for panel in screens.detail.relations)
