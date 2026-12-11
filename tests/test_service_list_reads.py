"""`<type>.list` for the console (SCR-100): column sort, in-list search and the total count."""

from pathlib import Path

import pytest
from service_samples import MEMBER, as_object, command, items, make_service

from atrium.core.contracts.records import Via
from atrium.core.service import RejectCode, Rejected, Service

pytestmark = pytest.mark.integration


def _names(result: object) -> list[str]:
    return [item["fields"]["name"] for item in items(result)]  # type: ignore[arg-type]


def _service(tmp_path: Path) -> Service:
    service = make_service(tmp_path)
    for name in ("Bravo Co", "Alpha 상사", "Charlie Co"):
        service.apply(command("organization.create", name=name))
    return service


def test_list_sorts_by_a_list_column_and_reports_the_total(tmp_path: Path) -> None:
    service = _service(tmp_path)
    found = service.read(
        MEMBER, Via.WEB, "organization.list", {"sort": "name", "descending": True, "limit": 2}
    )
    assert _names(found) == ["Charlie Co", "Bravo Co"]
    assert as_object(found)["total"] == 3 and as_object(found)["next_cursor"] == "2"


def test_list_query_narrows_like_search_and_counts_only_matches(tmp_path: Path) -> None:
    service = _service(tmp_path)
    found = service.read(MEMBER, Via.WEB, "organization.list", {"query": "상사"})
    assert _names(found) == ["Alpha 상사"] and as_object(found)["total"] == 1
    none = service.read(MEMBER, Via.WEB, "organization.list", {"query": "Zulu"})
    assert _names(none) == [] and as_object(none)["total"] == 0


def test_list_refuses_a_sort_that_is_not_a_list_column(tmp_path: Path) -> None:
    service = _service(tmp_path)
    with pytest.raises(Rejected) as refused:
        service.read(MEMBER, Via.WEB, "organization.list", {"sort": "memo"})
    assert refused.value.code is RejectCode.INVALID
