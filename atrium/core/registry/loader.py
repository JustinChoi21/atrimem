"""Loading type definition files (ADR-013 ① · ARCHITECTURE §4.3).

Each `types/<name>.toml` has these tables:

- `[type]`: `name` · `prefix` · `table` · `route` · `always_on` · `title_field` · `status_field` ·
  `mirror` (a copy of an outside system: only the `[mirror] connection` writes its managed fields —
  ADR-025 ③)
- `[[fields]]`: `name` · `kind` (see `FieldKind`) · `required` · `max_length` · `values` (enum) ·
  `to` and `link` (ref) · `default` (text and enum; `false` for a bool) · `when = { field, in }` ·
  `managed` (set by the write function, never by a client)
- `[[relations]]`: `rel` · `to` — allowed `links` rows from this type · `from_text` (a markdown
  field the relation is drawn from — its `W-<n>` · `T-<n>` references; #66)
- `[search]`: `title` · `body` · `summary` (optional, #108) — the fields that fill the search
  index's `title`, `body` and `summary` columns
- `[list]`: `columns` · `filters` · `sort` · `descending` · `then` (tie-breakers; `-name` sorts
  descending) · `hide = { field, in }` (rows a list leaves out unless that field is filtered)
- `[actions.<common action>]`: `grade` · `role` · `escalate = [{ when, grade, role }]`

The loader checks every file and reports every problem as `<file>: <where>: <why>` before giving up,
so one run shows all mistakes. Names in `to` may be any of the thirteen planned types; a type that
is not defined yet is simply not offered until it is.
"""

import re
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from atrium.core.registry.model import (
    ALWAYS_HUMAN_ACTIONS,
    COMMON_ACTIONS,
    COMMON_COLUMNS,
    ORDERABLE_COMMON,
    TYPE_PREFIXES,
    ActionRule,
    Condition,
    Escalation,
    FieldDef,
    FieldKind,
    Grade,
    ListSpec,
    Relation,
    Role,
    SearchSpec,
    TypeDef,
)
from atrium.core.registry.registry import Registry

TYPES_DIR = Path(__file__).resolve().parent / "types"
_NAME = re.compile(r"[a-z][a-z0-9_]*")
_TEXT_KINDS = frozenset({FieldKind.STR, FieldKind.MARKDOWN, FieldKind.EMAIL})
_SECTIONS = frozenset({"type", "fields", "relations", "search", "list", "actions"})
_SEARCH_KEYS = frozenset({"title", "body", "summary"})
_TYPE_KEYS = frozenset({"name", "prefix", "table", "route", "title_field"})
_OPTIONAL_TYPE_KEYS = frozenset({"always_on", "status_field", "mirror"})
_FIELD_KEYS = frozenset(
    {"name", "kind", "required", "max_length", "values", "to", "link", "default", "when", "managed"}
)
_ACTION_KEYS = frozenset({"grade", "role", "escalate"})


class RegistryError(ValueError):
    """One or more type definition files are wrong. `problems` lists every one of them."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("type registry is invalid:\n" + "\n".join(f"  {p}" for p in problems))
        self.problems = problems


class _Problems:
    """Collects problems for one file instead of stopping at the first."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.items: list[str] = []

    def add(self, where: str, why: str) -> None:
        self.items.append(f"{self.source}: {where}: {why}")


def _str(raw: Mapping[str, Any], key: str, where: str, problems: _Problems) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        problems.add(f"{where}.{key}", "must be a non-empty string")
        return ""
    return value


def _names(raw: Mapping[str, Any], key: str, where: str, problems: _Problems) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        problems.add(f"{where}.{key}", "must be a list of non-empty strings")
        return ()
    if len(set(value)) != len(value):
        problems.add(f"{where}.{key}", "has duplicates")
    return tuple(value)


def _unknown_keys(
    raw: Mapping[str, Any], allowed: frozenset[str], where: str, p: _Problems
) -> None:
    for key in sorted(set(raw) - allowed):
        p.add(f"{where}.{key}", "unknown key")


def _condition(raw: Any, where: str, problems: _Problems) -> Condition | None:
    if not isinstance(raw, dict) or set(raw) != {"field", "in"}:
        problems.add(where, "must be { field = ..., in = [...] }")
        return None
    values = _names(raw, "in", where, problems)
    if not values:
        problems.add(f"{where}.in", "must name at least one value")
    return Condition(_str(raw, "field", where, problems), values)


def _kind(raw: Mapping[str, Any], where: str, problems: _Problems) -> FieldKind | None:
    try:
        return FieldKind(str(raw.get("kind")))
    except ValueError:
        choices = ", ".join(k.value for k in FieldKind)
        problems.add(f"{where}.kind", f"must be one of {choices}")
        return None


def _field(raw: Any, where: str, problems: _Problems) -> FieldDef | None:
    if not isinstance(raw, dict):
        problems.add(where, "must be a table")
        return None
    _unknown_keys(raw, _FIELD_KEYS, where, problems)
    name, kind = _str(raw, "name", where, problems), _kind(raw, where, problems)
    if name and (not _NAME.fullmatch(name) or name in COMMON_COLUMNS):
        problems.add(f"{where}.name", f"{name!r} is not a usable field name")
    max_length = raw.get("max_length")
    if max_length is not None and (not isinstance(max_length, int) or max_length < 1):
        problems.add(f"{where}.max_length", "must be a positive integer")
    when = _condition(raw["when"], f"{where}.when", problems) if "when" in raw else None
    if kind is None or not name:
        return None
    field = FieldDef(
        name=name,
        kind=kind,
        required=bool(raw.get("required", False)),
        max_length=max_length if isinstance(max_length, int) else None,
        values=_names(raw, "values", where, problems),
        to=_names(raw, "to", where, problems),
        link=raw.get("link"),
        default=raw.get("default"),
        when=when,
        managed=raw.get("managed", False) is True,
    )
    _check_field_shape(field, where, problems)
    return field


def _check_field_shape(field: FieldDef, where: str, problems: _Problems) -> None:
    if (field.kind is FieldKind.ENUM) != bool(field.values):
        problems.add(f"{where}.values", "enum fields need values; other kinds take none")
    if (field.kind is FieldKind.REF) != bool(field.to):
        problems.add(f"{where}.to", "ref fields need `to`; other kinds take none")
    if field.link is not None and field.kind is not FieldKind.REF:
        problems.add(f"{where}.link", "only ref fields mirror a relation")
    if field.kind in _TEXT_KINDS and field.max_length is None:
        problems.add(f"{where}.max_length", "text fields need a length limit")
    if field.kind not in _TEXT_KINDS and field.max_length is not None:
        problems.add(f"{where}.max_length", "only text fields take a length limit")
    for target in field.to:
        if target not in TYPE_PREFIXES:
            problems.add(f"{where}.to", f"unknown type {target!r}")
    if field.default is not None and field.kind not in _TEXT_KINDS | {
        FieldKind.ENUM,
        FieldKind.BOOL,
    }:
        problems.add(f"{where}.default", "only text, enum and bool fields take a default")
    elif field.kind is FieldKind.BOOL and field.default not in (None, False):
        problems.add(f"{where}.default", "a bool field's default must be false")
    elif (
        field.kind is not FieldKind.BOOL
        and field.default is not None
        and not isinstance(field.default, str)
    ):
        problems.add(f"{where}.default", "must be a string")
    elif field.values and field.default is not None and field.default not in field.values:
        problems.add(f"{where}.default", f"{field.default!r} is not one of the values")


def _relation(raw: Any, where: str, problems: _Problems) -> Relation | None:
    if not isinstance(raw, dict) or not {"rel", "to"} <= set(raw) <= {"rel", "to", "from_text"}:
        problems.add(where, "must be { rel = ..., to = [...] } with an optional from_text")
        return None
    rel, to = _str(raw, "rel", where, problems), _names(raw, "to", where, problems)
    from_text = raw.get("from_text")
    if from_text is not None and not isinstance(from_text, str):
        problems.add(f"{where}.from_text", "must be a field name")
        from_text = None
    if rel and not _NAME.fullmatch(rel):
        problems.add(f"{where}.rel", f"{rel!r} is not a usable relation name")
    for target in to:
        if target not in TYPE_PREFIXES:
            problems.add(f"{where}.to", f"unknown type {target!r}")
    if not to:
        problems.add(f"{where}.to", "must name at least one type")
    return Relation(rel, to, from_text)


def _grade(raw: Mapping[str, Any], where: str, problems: _Problems) -> Grade:
    try:
        return Grade(str(raw.get("grade")))
    except ValueError:
        problems.add(f"{where}.grade", "must be read, write or human")
        return Grade.HUMAN


def _role(raw: Mapping[str, Any], where: str, problems: _Problems) -> Role:
    try:
        return Role(raw.get("role", Role.MEMBER.value))
    except ValueError:
        problems.add(f"{where}.role", "must be member or admin")
        return Role.ADMIN


def _escalation(raw: Any, where: str, problems: _Problems) -> Escalation | None:
    if not isinstance(raw, dict) or not {"when", "grade"} <= set(raw) <= {"when", "grade", "role"}:
        problems.add(where, "must be { when = {...}, grade = ..., role = ... }")
        return None
    when = _condition(raw["when"], f"{where}.when", problems)
    grade, role = _grade(raw, where, problems), _role(raw, where, problems)
    return Escalation(when, grade, role) if when is not None else None


def _action(raw: Any, where: str, problems: _Problems) -> ActionRule:
    if not isinstance(raw, dict):
        problems.add(where, "must be a table")
        return ActionRule(Grade.HUMAN, Role.ADMIN)
    _unknown_keys(raw, _ACTION_KEYS, where, problems)
    escalate = raw.get("escalate", [])
    if not isinstance(escalate, list):
        problems.add(f"{where}.escalate", "must be a list")
        escalate = []
    found = [
        _escalation(item, f"{where}.escalate[{i}]", problems) for i, item in enumerate(escalate)
    ]
    rule = ActionRule(
        _grade(raw, where, problems),
        _role(raw, where, problems),
        tuple(e for e in found if e is not None),
    )
    return rule


def _actions(raw: Any, problems: _Problems) -> dict[str, ActionRule]:
    if not isinstance(raw, dict):
        problems.add("actions", "must be a table of the common actions")
        return {}
    for name in sorted(set(raw) - set(COMMON_ACTIONS)):
        problems.add(
            f"actions.{name}", "not a common action — named actions live in atrium/core/domain"
        )
    actions: dict[str, ActionRule] = {}
    for name in COMMON_ACTIONS:
        if name not in raw:
            problems.add(f"actions.{name}", "missing — every type declares every common action")
            continue
        actions[name] = _action(raw[name], f"actions.{name}", problems)
    for name in ALWAYS_HUMAN_ACTIONS & set(actions):
        if actions[name].grade is not Grade.HUMAN:
            problems.add(f"actions.{name}.grade", "must be human for every type (REQ-007)")
    return actions


def _header(raw: Any, problems: _Problems) -> dict[str, Any]:
    if not isinstance(raw, dict):
        problems.add("type", "missing [type] table")
        return {}
    _unknown_keys(raw, _TYPE_KEYS | _OPTIONAL_TYPE_KEYS, "type", problems)
    header: dict[str, Any] = {key: _str(raw, key, "type", problems) for key in sorted(_TYPE_KEYS)}
    header["status_field"] = (
        _str(raw, "status_field", "type", problems) if "status_field" in raw else None
    )
    always_on = raw.get("always_on", False)
    if not isinstance(always_on, bool):
        problems.add("type.always_on", "must be true or false")
    header["always_on"] = always_on is True
    mirror = raw.get("mirror", False)
    if not isinstance(mirror, bool):
        problems.add("type.mirror", "must be true or false")
    header["mirror"] = mirror is True
    name, prefix = header["name"], header["prefix"]
    if name and name not in TYPE_PREFIXES:
        problems.add("type.name", f"{name!r} is not one of the thirteen types (ADR-013 ③)")
    elif name and prefix != TYPE_PREFIXES[name].value:
        problems.add("type.prefix", f"{name} uses prefix {TYPE_PREFIXES[name].value!r}")
    return header


def _search(raw: Any, problems: _Problems) -> SearchSpec:
    if not isinstance(raw, dict) or not {"title", "body"} <= set(raw) <= _SEARCH_KEYS:
        problems.add("search", "must be { title = <field>, body = [<fields>], summary = <field> }")
        return SearchSpec("", ())
    return SearchSpec(
        _str(raw, "title", "search", problems),
        _names(raw, "body", "search", problems),
        _str(raw, "summary", "search", problems) if "summary" in raw else None,
    )


def _listing(raw: Any, problems: _Problems) -> ListSpec:
    if not isinstance(raw, dict):
        problems.add("list", "missing [list] table")
        return ListSpec((), (), "")
    allowed = frozenset({"columns", "filters", "sort", "descending", "then", "hide"})
    _unknown_keys(raw, allowed, "list", problems)
    then = _names(raw, "then", "list", problems)
    hide = _condition(raw["hide"], "list.hide", problems) if "hide" in raw else None
    return ListSpec(
        columns=_names(raw, "columns", "list", problems),
        filters=_names(raw, "filters", "list", problems),
        sort=_str(raw, "sort", "list", problems),
        descending=raw.get("descending", False) is True,
        then=tuple((name.removeprefix("-"), name.startswith("-")) for name in then),
        hide=hide,
    )


def _items(raw: Any, section: str, problems: _Problems) -> list[Any]:
    if not isinstance(raw, list):
        problems.add(section, f"must be an array of tables ([[{section}]])")
        return []
    return raw


def parse_type(raw: Mapping[str, Any], source: str) -> tuple[TypeDef | None, list[str]]:
    """Build one type from a parsed TOML document. Returns the type (or None) and its problems."""
    problems = _Problems(source)
    for section in sorted(set(raw) - _SECTIONS):
        problems.add(section, "unknown section")
    header = _header(raw.get("type"), problems)
    raw_fields = _items(raw.get("fields", []), "fields", problems)
    fields = [_field(item, f"fields[{i}]", problems) for i, item in enumerate(raw_fields)]
    raw_relations = _items(raw.get("relations", []), "relations", problems)
    relations = [
        _relation(item, f"relations[{i}]", problems) for i, item in enumerate(raw_relations)
    ]
    typedef = TypeDef(
        name=header.get("name", ""),
        prefix=TYPE_PREFIXES.get(header.get("name", ""), TYPE_PREFIXES["person"]),
        table=header.get("table", ""),
        route=header.get("route", ""),
        always_on=header.get("always_on", False),
        mirror=header.get("mirror", False),
        title_field=header.get("title_field", ""),
        status_field=header.get("status_field"),
        fields=tuple(f for f in fields if f is not None),
        relations=tuple(r for r in relations if r is not None),
        search=_search(raw.get("search"), problems),
        listing=_listing(raw.get("list"), problems),
        actions=_actions(raw.get("actions"), problems),
    )
    _cross_check(typedef, problems)
    return (None if problems.items else typedef), problems.items


def _cross_check(typedef: TypeDef, problems: _Problems) -> None:
    """References inside one file: fields named by other sections must exist and fit."""
    names = typedef.field_names()
    if len(set(names)) != len(names):
        problems.add("fields", "duplicate field names")
    status = typedef.status_field
    if status and (status not in names or typedef.field(status).kind is not FieldKind.ENUM):
        problems.add("type.status_field", f"must name an enum field, not {status!r}")
    known = set(names)
    refs = [("type.title_field", typedef.title_field), ("search.title", typedef.search.title)]
    refs += [("search.body", n) for n in typedef.search.body]
    refs.append(("search.summary", typedef.search.summary or ""))
    refs += [("list.columns", n) for n in typedef.listing.columns]
    refs += [("list.filters", n) for n in typedef.listing.filters]
    refs.append(("list.sort", typedef.listing.sort))
    for where, name in refs:
        if name and name not in known:
            problems.add(where, f"no field named {name!r}")
    for name, _ in typedef.listing.then:
        if name not in known and name not in ORDERABLE_COMMON:
            problems.add("list.then", f"no field or common time column named {name!r}")
    _check_conditions(typedef, problems)
    _check_links(typedef, problems)
    rels = [r.rel for r in typedef.relations]
    if len(set(rels)) != len(rels):
        problems.add("relations", "a relation is declared twice — list all targets in one `to`")


def _check_conditions(typedef: TypeDef, problems: _Problems) -> None:
    conditions = [(f"fields.{f.name}.when", f.when) for f in typedef.fields if f.when]
    if typedef.listing.hide is not None:
        conditions.append(("list.hide", typedef.listing.hide))
        if len(typedef.listing.hide.values) != 1:
            problems.add("list.hide", "must name exactly one value")
        if typedef.listing.hide.field not in typedef.listing.filters:
            problems.add("list.hide", "must test a list filter, so a caller can ask for those rows")
    for action, rule in typedef.actions.items():
        conditions += [(f"actions.{action}.escalate", e.when) for e in rule.escalations]
    for where, condition in conditions:
        if condition is None or not condition.field:
            continue
        if condition.field not in typedef.field_names():
            problems.add(where, f"no field named {condition.field!r}")
            continue
        target = typedef.field(condition.field)
        if target.kind is not FieldKind.ENUM or not set(condition.values) <= set(target.values):
            problems.add(where, f"must test values of the enum field {condition.field!r}")


def _check_links(typedef: TypeDef, problems: _Problems) -> None:
    by_rel = {r.rel: r for r in typedef.relations}
    for field in typedef.fields:
        if field.link is None:
            continue
        relation = by_rel.get(field.link)
        if relation is None or not set(field.to) <= set(relation.to):
            problems.add(
                f"fields.{field.name}.link", f"needs a relation {field.link!r} covering `to`"
            )
        elif relation.from_text is not None:
            problems.add(f"fields.{field.name}.link", f"{field.link!r} is drawn from text")
    markdown = {f.name for f in typedef.fields if f.kind is FieldKind.MARKDOWN}
    for index, relation in enumerate(typedef.relations):
        if relation.from_text is not None and relation.from_text not in markdown:
            problems.add(
                f"relations[{index}].from_text", f"no markdown field named {relation.from_text!r}"
            )


def _load_folder(directory: Path, label: str) -> tuple[list[TypeDef], list[str]]:
    """Every `*.toml` in one folder; problems are `<label><file>: <where>: <why>`."""
    types: list[TypeDef] = []
    problems: list[str] = []
    for path in sorted(directory.glob("*.toml")):
        source = f"{label}{path.name}"
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            problems.append(f"{source}: cannot read: {exc}")
            continue
        typedef, found = parse_type(raw, source)
        problems.extend(found)
        if typedef is not None and path.stem != typedef.name:
            problems.append(f"{source}: type.name: file must be named {typedef.name}.toml")
        elif typedef is not None:
            types.append(typedef)
    return types, problems


def load_registry(
    directory: Path = TYPES_DIR, extensions: Sequence[tuple[str, Path]] = ()
) -> Registry:
    """Load every `*.toml` in `directory` (the core's types), then in each extension's folder
    (`(extension name, folder)` — #146). An extension may define only reserved types (ADR-013 ③)
    that neither the core nor another extension defines. Raises `RegistryError` listing every
    problem found."""
    types, problems = _load_folder(directory, "")
    owner = dict.fromkeys((t.name for t in types), "the core")
    for name, folder in extensions:
        if not folder.is_dir():
            problems.append(f"extension {name!r}: types_dir {folder} is not a folder")
            continue
        found, more = _load_folder(folder, f"extension {name!r}: ")
        problems.extend(more)
        for typedef in found:
            if typedef.name in owner:
                problems.append(
                    f"extension {name!r}: type {typedef.name!r} is already defined by "
                    f"{owner[typedef.name]} — an extension may define only reserved types "
                    "nothing else defines"
                )
                continue
            owner[typedef.name] = f"extension {name!r}"
            types.append(typedef)
    problems.extend(_registry_problems(types))
    if problems:
        raise RegistryError(problems)
    return Registry(tuple(types))


def _registry_problems(types: list[TypeDef]) -> list[str]:
    problems: list[str] = []
    for attribute in ("table", "route"):
        values = [getattr(t, attribute) for t in types]
        for value in sorted({v for v in values if values.count(v) > 1}):
            users = ", ".join(t.name for t in types if getattr(t, attribute) == value)
            problems.append(
                f"registry: {attribute} {value!r} is used by more than one type ({users})"
            )
    if not types:
        problems.append("registry: no type definitions found")
    return problems
