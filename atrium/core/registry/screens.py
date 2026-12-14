"""Console screen specs derived from the registry (SCREENS §4 — SCR-100 · 101 · 102 · §5 SCR-013).

A spec says what a common screen shows; atrium/app/web renders it. Labels are i18n keys (`keys.py`).
Pass a registry narrowed to the workspace's types, so relation panels offer only switched-on types.
"""

from dataclasses import dataclass

from atrium.core.registry.keys import (
    field_label,
    relation_in_label,
    relation_label,
    type_label,
    value_label,
)
from atrium.core.registry.model import Condition, FieldDef, FieldKind, TypeDef
from atrium.core.registry.registry import Registry

PAGE_SIZE = 50  # SCREENS §1 — list pages
CALENDAR_SEGMENT = "calendar"  # SCR-013 lives at `/<type route>/calendar`
CALENDAR_FILTERS = ("assignee", "status", "priority")  # the list filters the calendar takes

_WIDGETS: dict[FieldKind, str] = {
    FieldKind.STR: "text",
    FieldKind.MARKDOWN: "textarea",
    FieldKind.EMAIL: "email",
    FieldKind.ENUM: "select",
    FieldKind.BOOL: "checkbox",
    FieldKind.INT: "number",
    FieldKind.DATE: "date",
    FieldKind.DATETIME: "datetime",
    FieldKind.REF: "ref_search",
}


@dataclass(frozen=True, slots=True)
class Option:
    value: str
    label_key: str


@dataclass(frozen=True, slots=True)
class FieldView:
    """One field as a column, a detail row, a filter or a form input."""

    name: str
    label_key: str
    kind: FieldKind
    widget: str
    required: bool
    max_length: int | None
    options: tuple[Option, ...]  # enum values, in definition order
    ref_types: tuple[str, ...]  # switched-on types a ref may point at
    when: Condition | None  # show only when this holds for the record


@dataclass(frozen=True, slots=True)
class ListScreen:
    path: str
    title_key: str
    columns: tuple[FieldView, ...]
    filters: tuple[FieldView, ...]
    sort: str
    descending: bool
    page_size: int = PAGE_SIZE


@dataclass(frozen=True, slots=True)
class RelationPanel:
    rel: str
    label_key: str
    direction: str  # "out" — this object points at them · "in" — they point at this object
    types: tuple[str, ...]  # the other end's types


@dataclass(frozen=True, slots=True)
class DetailScreen:
    path: str  # with `{id}`
    title_field: str
    badge_field: str | None
    fields: tuple[FieldView, ...]
    relations: tuple[RelationPanel, ...]
    external_refs: bool = True


@dataclass(frozen=True, slots=True)
class FormScreen:
    new_path: str
    edit_path: str  # with `{id}`
    fields: tuple[FieldView, ...]


@dataclass(frozen=True, slots=True)
class TypeScreens:
    type_name: str
    title_key: str
    list: ListScreen
    detail: DetailScreen
    form: FormScreen


@dataclass(frozen=True, slots=True)
class CalendarScreen:
    """A due-date calendar over one date field of a type (SCR-013 — Tasks' `due`)."""

    path: str
    title_key: str
    date_field: str
    filters: tuple[FieldView, ...]  # in `CALENDAR_FILTERS` order, those the list also offers


def _view(registry: Registry, typedef: TypeDef, spec: FieldDef) -> FieldView:
    options = tuple(Option(v, value_label(typedef.name, spec.name, v)) for v in spec.values)
    on = set(registry.names())
    return FieldView(
        name=spec.name,
        label_key=field_label(typedef.name, spec.name),
        kind=spec.kind,
        widget=_WIDGETS[spec.kind],
        required=spec.required,
        max_length=spec.max_length,
        options=options,
        ref_types=tuple(t for t in spec.to if t in on),
        when=spec.when,
    )


def _relation_panels(registry: Registry, typedef: TypeDef) -> tuple[RelationPanel, ...]:
    """Outgoing panels, then incoming ones. A relation drawn from a text (`mentions` — #66) has
    only its incoming panel: the text itself shows what it names."""
    panels = [
        RelationPanel(r.rel, relation_label(r.rel), "out", r.to)
        for r in registry.relations(typedef.name)
        if r.from_text is None
    ]
    incoming: dict[str, list[str]] = {}
    for from_type, rel in registry.incoming(typedef.name):
        incoming.setdefault(rel, []).append(from_type)
    panels += [
        RelationPanel(rel, relation_in_label(rel), "in", tuple(types))
        for rel, types in incoming.items()
    ]
    return tuple(panels)


def screens_for(registry: Registry, type_name: str) -> TypeScreens:
    """The three common screens of one switched-on type."""
    typedef = registry.get(type_name)
    views = {spec.name: _view(registry, typedef, spec) for spec in typedef.fields}
    base = f"/{typedef.route}"
    listing = ListScreen(
        path=base,
        title_key=type_label(typedef.name, plural=True),
        columns=tuple(views[name] for name in typedef.listing.columns),
        filters=tuple(views[name] for name in typedef.listing.filters),
        sort=typedef.listing.sort,
        descending=typedef.listing.descending,
    )
    detail = DetailScreen(
        path=f"{base}/{{id}}",
        title_field=typedef.title_field,
        badge_field=typedef.status_field,
        fields=tuple(views.values()),
        relations=_relation_panels(registry, typedef),
    )
    # Managed fields (Task `source`) are shown, never typed in; a reference whose target types are
    # all switched off has nothing to choose (Task `project` until Projects are on).
    editable = tuple(
        views[spec.name]
        for spec in typedef.fields
        if not spec.managed and (spec.kind is not FieldKind.REF or views[spec.name].ref_types)
    )
    form = FormScreen(f"{base}/new", f"{base}/{{id}}/edit", editable)
    return TypeScreens(typedef.name, listing.title_key, listing, detail, form)


def all_screens(registry: Registry) -> tuple[TypeScreens, ...]:
    return tuple(screens_for(registry, name) for name in registry.names())


def calendar_screen(registry: Registry, type_name: str, date_field: str) -> CalendarScreen:
    """The calendar of `type_name` by `date_field` — a date field, or ValueError."""
    typedef = registry.get(type_name)
    spec = typedef.field(date_field)
    if spec.kind is not FieldKind.DATE:
        raise ValueError(f"{type_name}.{date_field} is not a date field")
    filters = tuple(
        _view(registry, typedef, typedef.field(name))
        for name in CALENDAR_FILTERS
        if name in typedef.listing.filters
    )
    path = f"/{typedef.route}/{CALENDAR_SEGMENT}"
    return CalendarScreen(path, f"{typedef.route}.calendar.title", date_field, filters)
