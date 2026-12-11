"""The new · edit form of a type (SCR-102) — inputs from the registry spec, submissions to args.

A browser sends every value as text. `parse_submission` turns it into the JSON values the write
function validates (numbers, booleans, UTC times); the registry validator stays the only judge of
what is valid. A field whose `when` condition does not hold for the submitted record is sent empty,
so switching Person `kind` from member to contact clears the member-only fields instead of failing.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from atrium.core.contracts.records import JsonValue
from atrium.core.registry.model import FieldKind, TypeDef
from atrium.core.registry.screens import FieldView
from atrium.core.registry.validate import FieldError

CHECKED = "1"
# `<input type="datetime-local">` sends minutes without a zone; the console takes it as UTC.
_LOCAL_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?")
_STORED_DATETIME = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(:\d{2})?Z")


@dataclass(frozen=True, slots=True)
class Choice:
    value: str
    key: str | None = None  # an enum value's label key
    text: str | None = None  # an object's title (data)


@dataclass(frozen=True, slots=True)
class FormInput:
    view: FieldView
    value: str  # what the input shows
    checked: bool  # checkboxes
    error: FieldError | None
    choices: tuple[Choice, ...]  # selects: enum values or reference candidates


def _as_text(kind: FieldKind, value: JsonValue) -> str:
    if value is None:
        return ""
    if kind is FieldKind.DATETIME:
        match = _STORED_DATETIME.fullmatch(str(value))
        return match.group(1) if match else str(value)
    return str(value)


def _parse_value(kind: FieldKind, raw: str | None) -> JsonValue:
    if kind is FieldKind.BOOL:
        return raw == CHECKED
    if raw is None or not raw.strip():
        return None
    if kind is FieldKind.INT:
        try:
            return int(raw.strip())
        except ValueError:
            return raw  # the validator names it (`not_int`)
    if kind is FieldKind.DATETIME and _LOCAL_DATETIME.fullmatch(raw.strip()):
        return raw.strip() + "Z"
    return raw


def parse_submission(
    typedef: TypeDef, form: Mapping[str, str], shown: Sequence[FieldView] | None = None
) -> dict[str, JsonValue]:
    """Every field the form shows (`shown` — default all), typed; fields that do not apply are None.

    Fields the form does not show — managed ones (Task `source`) and references with nothing to
    choose — are never sent, so saving the form leaves them as they are.
    """
    names = {v.name for v in shown} if shown is not None else None
    editable = [
        spec
        for spec in typedef.fields
        if not spec.managed and (names is None or spec.name in names)
    ]
    values = {spec.name: _parse_value(spec.kind, form.get(spec.name)) for spec in editable}
    for spec in editable:
        if spec.when is not None and not spec.when.holds(values):
            values[spec.name] = None
    return values


def submitted_text(typedef: TypeDef, form: Mapping[str, str]) -> dict[str, JsonValue]:
    """The raw submission kept for redrawing the form (SCREENS §1 — input is never lost)."""
    kept: dict[str, JsonValue] = {}
    for spec in typedef.fields:
        raw = form.get(spec.name)
        kept[spec.name] = (raw == CHECKED) if spec.kind is FieldKind.BOOL else raw
    return kept


def form_inputs(
    fields: Sequence[FieldView],
    values: Mapping[str, JsonValue],
    errors: Sequence[FieldError],
    ref_choices: Mapping[str, tuple[Choice, ...]],
) -> tuple[FormInput, ...]:
    """One input per field in registry order, with its value, its error and its choices."""
    by_field = {e.field: e for e in errors}
    inputs: list[FormInput] = []
    for view in fields:
        value = values.get(view.name)
        if view.kind is FieldKind.ENUM:
            choices = tuple(Choice(o.value, key=o.label_key) for o in view.options)
        else:
            choices = ref_choices.get(view.name, ())
        inputs.append(
            FormInput(
                view=view,
                value=_as_text(view.kind, value),
                checked=value is True,
                error=by_field.get(view.name),
                choices=choices,
            )
        )
    return tuple(inputs)
