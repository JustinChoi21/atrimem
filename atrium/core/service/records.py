"""Converting between stored rows and records, and what an object puts in the search index."""

from collections.abc import Mapping
from typing import Any

from atrium.core.contracts.records import Entity, JsonValue, Via
from atrium.core.domain.references import shown_references
from atrium.core.registry.model import FieldKind, TypeDef
from atrium.core.service.search import normalize
from atrium.core.store.search_index import IndexRow

TEXT_KINDS = frozenset({FieldKind.STR, FieldKind.MARKDOWN})


def fields_of(typedef: TypeDef, row: Mapping[str, Any]) -> dict[str, JsonValue]:
    """The type's own fields of a stored row, booleans as `bool`."""
    values: dict[str, JsonValue] = {}
    for spec in typedef.fields:
        value = row.get(spec.name)
        is_bool = spec.kind is FieldKind.BOOL and value is not None
        values[spec.name] = bool(value) if is_bool else value
    return values


def entity_of(typedef: TypeDef, row: Mapping[str, Any]) -> Entity:
    return Entity(
        id=str(row["id"]),
        ver=int(row["ver"]),
        created_at=str(row["created_at"]),
        created_by=str(row["created_by"]),
        created_via=Via(str(row["created_via"])),
        updated_at=str(row["updated_at"]),
        retracted=bool(row["retracted"]),
        retracted_reason=row["retracted_reason"],
        fields=fields_of(typedef, row),
    )


def entity_json(entity: Entity) -> dict[str, JsonValue]:
    return {
        "id": entity.id,
        "ver": entity.ver,
        "created_at": entity.created_at,
        "created_by": entity.created_by,
        "created_via": entity.created_via.value,
        "updated_at": entity.updated_at,
        "retracted": entity.retracted,
        "retracted_reason": entity.retracted_reason,
        "fields": dict(entity.fields),
    }


def _text(value: JsonValue) -> str:
    return "" if value is None else normalize(str(value))


def _shown(typedef: TypeDef, name: str, text: str) -> str:
    """A markdown field's text as the page shows it — an escaped `W\\-2` as `W-2` (#101), so
    search finds what the reader sees. Other fields are shown as written."""
    markdown = any(f.name == name and f.kind is FieldKind.MARKDOWN for f in typedef.fields)
    return shown_references(text) if markdown else text


def index_row(
    typedef: TypeDef, entity_id: str, updated_at: str, values: Mapping[str, JsonValue]
) -> IndexRow:
    """The object's search index row: the registry's title, summary and body fields, NFC
    (ADR-014 ②), markdown as it shows (`_shown`). The only place index rows are built — writes,
    undo and the rebuild after a schema change (`search_rebuild`) all use it."""
    spec = typedef.search
    texts = ((name, _text(values.get(name))) for name in spec.body)
    body = "\n".join(_shown(typedef, name, t) for name, t in texts if t)
    field = spec.summary
    summary = "" if field is None else _shown(typedef, field, _text(values.get(field)))
    return IndexRow(
        type=typedef.name,
        id=entity_id,
        updated_at=updated_at,
        title=_text(values.get(spec.title)),
        summary=summary,
        body=body,
    )


def blank_index_row(typedef: TypeDef, entity_id: str, updated_at: str) -> IndexRow:
    """The index row of a retracted object — empty, so search never finds it."""
    return IndexRow(typedef.name, entity_id, updated_at, title="", summary="", body="")


def text_values(typedef: TypeDef, values: Mapping[str, JsonValue]) -> dict[str, str]:
    """The free-text values among `values` — what the boundary check reads (REQ-008)."""
    return {
        spec.name: value
        for spec in typedef.fields
        if spec.kind in TEXT_KINDS and isinstance(value := values.get(spec.name), str)
    }
