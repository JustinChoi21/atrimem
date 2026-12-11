"""Field validators generated from a type definition (ADR-013 ① · ARCHITECTURE §5.1 step 4).

`build_validator(typedef)` turns each field definition into a check that normalizes the value
(NFC text, trimmed one-line strings, lower-case email, UTC `Z` datetimes) or names what is wrong.
Errors carry an i18n message key (`validation.<code>`) and its arguments — never English text.
Rules that need other rows (unique email, state transitions) belong to atrium/core/domain and the
store.
"""

import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, date, datetime

from atrium.core.contracts.ids import InvalidIdError, parse_entity_id
from atrium.core.contracts.records import JsonValue
from atrium.core.registry.model import TYPE_PREFIXES, FieldDef, FieldKind, TypeDef

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_DATE_LENGTH = len("2026-11-18")


@dataclass(frozen=True, slots=True)
class FieldError:
    field: str
    code: str  # required · not_applicable · unknown_field · too_long · not_text · …
    params: Mapping[str, JsonValue] = dataclass_field(default_factory=dict)

    @property
    def message_key(self) -> str:
        return f"validation.{self.code}"


@dataclass(frozen=True, slots=True)
class Validated:
    values: dict[str, JsonValue]  # normalized; for an update, only the changed fields
    errors: tuple[FieldError, ...]

    @property
    def ok(self) -> bool:
        return not self.errors


# A check returns (normalized value, None) or (None, (code, params)).
Check = Callable[[JsonValue], tuple[JsonValue, tuple[str, dict[str, JsonValue]] | None]]
_Failure = tuple[str, dict[str, JsonValue]]


def _fail(code: str, **params: JsonValue) -> tuple[JsonValue, _Failure]:
    return None, (code, dict(params))


def _text(spec: FieldDef, one_line: bool) -> Check:
    def check(value: JsonValue) -> tuple[JsonValue, _Failure | None]:
        if not isinstance(value, str):
            return _fail("not_text")
        text = unicodedata.normalize("NFC", value)
        if one_line:
            text = text.strip()
            if "\n" in text or "\r" in text:
                return _fail("one_line")
        if spec.max_length is not None and len(text) > spec.max_length:
            return _fail("too_long", max=spec.max_length)
        return text, None

    return check


def _email(spec: FieldDef) -> Check:
    as_text = _text(spec, one_line=True)

    def check(value: JsonValue) -> tuple[JsonValue, _Failure | None]:
        text, failure = as_text(value)
        if failure is not None or not isinstance(text, str):
            return text, failure
        lowered = text.lower()
        return (lowered, None) if _EMAIL.fullmatch(lowered) else _fail("not_email")

    return check


def _enum(spec: FieldDef) -> Check:
    def check(value: JsonValue) -> tuple[JsonValue, _Failure | None]:
        if isinstance(value, str) and value in spec.values:
            return value, None
        return _fail("not_in_values", values=list(spec.values))

    return check


def _bool(_: FieldDef) -> Check:
    def check(value: JsonValue) -> tuple[JsonValue, _Failure | None]:
        return (value, None) if isinstance(value, bool) else _fail("not_bool")

    return check


def _int(_: FieldDef) -> Check:
    def check(value: JsonValue) -> tuple[JsonValue, _Failure | None]:
        ok = isinstance(value, int) and not isinstance(value, bool)
        return (value, None) if ok else _fail("not_int")

    return check


def _date(_: FieldDef) -> Check:
    def check(value: JsonValue) -> tuple[JsonValue, _Failure | None]:
        if not isinstance(value, str) or len(value) != _DATE_LENGTH:
            return _fail("not_date")
        try:
            return date.fromisoformat(value).isoformat(), None
        except ValueError:
            return _fail("not_date")

    return check


def _datetime(_: FieldDef) -> Check:
    def check(value: JsonValue) -> tuple[JsonValue, _Failure | None]:
        if not isinstance(value, str):
            return _fail("not_datetime")
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return _fail("not_datetime")
        if parsed.tzinfo is None:
            return _fail("datetime_needs_offset")
        utc = parsed.astimezone(UTC).replace(tzinfo=None)
        return utc.isoformat(timespec="seconds") + "Z", None

    return check


def _ref(spec: FieldDef) -> Check:
    prefixes = {TYPE_PREFIXES[name] for name in spec.to}

    def check(value: JsonValue) -> tuple[JsonValue, _Failure | None]:
        try:
            entity = parse_entity_id(value) if isinstance(value, str) else None
        except InvalidIdError:
            entity = None
        if entity is None or entity.prefix not in prefixes:
            return _fail("not_ref", types=list(spec.to))
        return str(entity), None

    return check


_CHECKS: dict[FieldKind, Callable[[FieldDef], Check]] = {
    FieldKind.STR: lambda spec: _text(spec, one_line=True),
    FieldKind.MARKDOWN: lambda spec: _text(spec, one_line=False),
    FieldKind.EMAIL: _email,
    FieldKind.ENUM: _enum,
    FieldKind.BOOL: _bool,
    FieldKind.INT: _int,
    FieldKind.DATE: _date,
    FieldKind.DATETIME: _datetime,
    FieldKind.REF: _ref,
}


def _is_empty(value: JsonValue) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


class Validator:
    """Checks create and update arguments for one type."""

    def __init__(self, typedef: TypeDef) -> None:
        self.typedef = typedef
        self._checks = {spec.name: _CHECKS[spec.kind](spec) for spec in typedef.fields}

    def _normalize(
        self, given: Mapping[str, JsonValue]
    ) -> tuple[dict[str, JsonValue], list[FieldError]]:
        values: dict[str, JsonValue] = {}
        errors: list[FieldError] = []
        for name, value in given.items():
            if name not in self._checks:
                errors.append(FieldError(name, "unknown_field"))
            elif _is_empty(value):
                values[name] = None
            else:
                normalized, failure = self._checks[name](value)
                if failure is None:
                    values[name] = normalized
                else:
                    errors.append(FieldError(name, failure[0], failure[1]))
        return values, errors

    def _record_errors(self, record: Mapping[str, JsonValue]) -> list[FieldError]:
        """Required and applicability rules, judged on the whole record after the change."""
        errors: list[FieldError] = []
        for spec in self.typedef.fields:
            value = record.get(spec.name)
            applies = spec.when is None or spec.when.holds(record)
            if not applies and value is not None and spec.when is not None:
                when: dict[str, JsonValue] = {
                    "field": spec.when.field,
                    "values": list(spec.when.values),
                }
                errors.append(FieldError(spec.name, "not_applicable", when))
            elif applies and spec.required and value is None:
                errors.append(FieldError(spec.name, "required"))
        return errors

    def create(self, args: Mapping[str, JsonValue]) -> Validated:
        values, errors = self._normalize(args)
        for spec in self.typedef.fields:
            if values.get(spec.name) is None and spec.default is not None:
                values[spec.name] = spec.default
        known = {k: v for k, v in values.items() if k in self._checks}
        failed = {e.field for e in errors}
        errors += [e for e in self._record_errors(known) if e.field not in failed]
        return Validated(known, tuple(errors))

    def update(
        self, current: Mapping[str, JsonValue], changes: Mapping[str, JsonValue]
    ) -> Validated:
        values, errors = self._normalize(changes)
        for spec in self.typedef.fields:
            if spec.name in values and values[spec.name] is None and spec.default is not None:
                values[spec.name] = spec.default
        merged = {**current, **values}
        failed = {e.field for e in errors}
        errors += [e for e in self._record_errors(merged) if e.field not in failed]
        return Validated(values, tuple(errors))


def build_validator(typedef: TypeDef) -> Validator:
    return Validator(typedef)
