"""`external_ref.list` — every external reference with the objects that carry it (#221).

References are grouped by host; the same `ext_id` (however its link is written) or, without one,
the same link is one reference. Filters combine, `hosts` counts what the other filters keep, paging
is bounded, and retracted objects, removed rows and items hidden from the call are left out.
Synthetic names and links only.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from service_samples import ADMIN, ALL_TYPES, MEMBER, as_object, command, make_service

from atrium.core.contracts.records import AiConnection, ExternalRef, JsonValue, Via
from atrium.core.domain.external_refs import RefFilter, group, host_of, ref_key
from atrium.core.service import RejectCode, Rejected, Service, ref_reads

pytestmark = pytest.mark.integration
DRIVE = "https://drive.google.com/drive/folders/"
CODE = "https://code.example.com/sample/repo"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    found = make_service(tmp_path, enabled=(*ALL_TYPES, "page", "task"))
    yield found
    found.conn.close()


def _page(service: Service, title: str) -> str:
    return service.apply(command("page.create", title=title, body="Body")).target


def _task(service: Service, title: str) -> str:
    return service.apply(command("task.create", title=title)).target


def _ref(service: Service, target: str, **ref: JsonValue) -> None:
    service.apply(command("external_ref.add", args={"object": target, **ref}))


def _list(service: Service, via: Via = Via.WEB, **args: Any) -> dict[str, Any]:
    connection = args.pop("connection", None)
    found = service.read(MEMBER, via, "external_ref.list", args, connection=connection)
    return as_object(found)


def _ids(item: dict[str, Any]) -> list[str]:
    return [o["id"] for o in item["objects"]]


@pytest.fixture
def linked(service: Service) -> dict[str, str]:
    """A plan page and a task on one Drive folder (two ways of writing its link), a notes page on
    another folder, the plan on a repository, and a task with an id and no link."""
    ids = {
        "plan": _page(service, "Garden plan"),
        "notes": _page(service, "Kitchen notes"),
        "errand": _task(service, "Buy seed trays"),
        "ticket": _task(service, "File the form"),
    }
    folder = {"ext_id": "gdrive:abc", "label": "workspace/garden"}
    _ref(service, ids["plan"], url=DRIVE + "abc", **folder)
    _ref(service, ids["errand"], url="https://drive.google.com/drive/u/0/folders/abc", **folder)
    _ref(service, ids["notes"], url=DRIVE + "xyz", ext_id="gdrive:xyz", label="workspace/kitchen")
    _ref(service, ids["plan"], url=CODE, label="Sample repo")
    _ref(service, ids["ticket"], ext_id="FORM-7", label="Paper form")
    return ids


# -- shape and grouping ----------------------------------------------------------------------------


def test_references_are_grouped_by_host_with_the_objects_that_carry_them(
    service: Service, linked: dict[str, str]
) -> None:
    found = _list(service)
    assert set(found) == {"items", "total", "next_cursor", "hosts"}
    assert [(i["host"], i["label"]) for i in found["items"]] == [
        ("code.example.com", "Sample repo"),
        ("drive.google.com", "workspace/garden"),
        ("drive.google.com", "workspace/kitchen"),
        ("", "Paper form"),  # no link: last
    ]
    garden = found["items"][1]
    assert garden["url"] == DRIVE + "abc" and garden["ext_id"] == "gdrive:abc"
    assert _ids(garden) == [linked["plan"], linked["errand"]] and garden["object_count"] == 2
    assert garden["objects"][0] == {
        "id": linked["plan"],
        "type": "page",
        "title": "Garden plan",
        "sensitive": False,
    }
    assert garden["objects"][1]["type"] == "task"
    assert found["total"] == 4 and found["next_cursor"] is None
    assert found["hosts"] == [
        {"host": "code.example.com", "count": 1},
        {"host": "drive.google.com", "count": 2},
        {"host": "", "count": 1},
    ]


def test_the_same_link_without_an_id_is_one_reference(service: Service) -> None:
    first, second = _page(service, "First"), _page(service, "Second")
    _ref(service, first, url=CODE, label="Repo")
    _ref(service, second, url=CODE)
    (item,) = _list(service)["items"]
    assert _ids(item) == [first, second] and item["label"] == "Repo"


def test_grouping_is_pure_and_names_hosts_in_lower_case() -> None:
    rows = [
        ExternalRef("W-1", 1, url="https://Drive.Google.com/a", ext_id="gdrive:a"),
        ExternalRef("W-2", 2, url="https://drive.google.com/b", ext_id="gdrive:a", label="A"),
        ExternalRef("W-1", 3, url="https://drive.google.com/b", ext_id="gdrive:a"),
    ]
    (ref,) = group(rows)
    assert ref.key == ref_key(None, "gdrive:a", None) and ref.objects == ("W-1", "W-2")
    assert ref.host == "drive.google.com" and ref.label == "A"
    assert host_of(None) == "" and host_of("not a link") == "" and host_of("http://[::1") == ""
    assert RefFilter(host="DRIVE.google.com").keeps(ref)


# -- filters ---------------------------------------------------------------------------------------


def test_host_label_and_prefix_filters_combine(service: Service, linked: dict[str, str]) -> None:
    def labels(**args: Any) -> list[str]:
        return [i["label"] for i in _list(service, **args)["items"]]

    assert labels(host="drive.google.com") == ["workspace/garden", "workspace/kitchen"]
    assert labels(host="DRIVE.GOOGLE.COM", label="KITCHEN") == ["workspace/kitchen"]
    assert labels(ext_id_prefix="gdrive:") == ["workspace/garden", "workspace/kitchen"]
    assert labels(ext_id_prefix="gdrive:", label="garden") == ["workspace/garden"]
    assert labels(host="code.example.com", ext_id_prefix="gdrive:") == []
    assert labels(label="  ") == labels()  # blank is no filter


def test_hosts_count_what_the_other_filters_keep(service: Service, linked: dict[str, str]) -> None:
    found = _list(service, label="workspace", host="code.example.com")
    assert found["items"] == [] and found["total"] == 0
    assert found["hosts"] == [{"host": "drive.google.com", "count": 2}]


def test_exact_id_link_and_object_find_one_reference(
    service: Service, linked: dict[str, str]
) -> None:
    by_id = _list(service, ext_id="gdrive:abc")["items"]
    by_url = _list(service, url="https://drive.google.com/drive/u/0/folders/abc")["items"]
    assert [i["label"] for i in by_id] == [i["label"] for i in by_url] == ["workspace/garden"]
    assert _list(service, ext_id="gdrive:ab")["items"] == []  # exact, not a prefix
    on_plan = _list(service, object=linked["plan"])["items"]
    assert [i["label"] for i in on_plan] == ["Sample repo", "workspace/garden"]


@pytest.mark.parametrize(
    "args",
    [{"host": 3}, {"object": ["W-1"]}, {"limit": 0}, {"limit": 101}, {"cursor": "x"}],
)
def test_bad_arguments_are_refused(service: Service, args: dict[str, Any]) -> None:
    with pytest.raises(Rejected) as refused:
        _list(service, **args)
    assert refused.value.code is RejectCode.INVALID


# -- what is left out ------------------------------------------------------------------------------


def test_retracted_objects_and_removed_rows_are_left_out(
    service: Service, linked: dict[str, str]
) -> None:
    service.apply(command("task.retract", target=linked["errand"], reason="Duplicate"))
    service.apply(command("external_ref.remove", object=linked["plan"], ref=4))
    found = _list(service)
    assert [i["label"] for i in found["items"]] == [
        "workspace/garden",
        "workspace/kitchen",
        "Paper form",
    ]
    assert _ids(found["items"][0]) == [linked["plan"]]


def test_a_connection_without_sensitive_read_finds_nothing_on_sensitive_items(
    service: Service, linked: dict[str, str]
) -> None:
    service.apply(command("page.set_sensitive", actor=ADMIN, target=linked["plan"], sensitive=True))
    mine = _list(service)  # a person's path: everything, marked
    garden = mine["items"][1]
    assert [o["sensitive"] for o in garden["objects"]] == [True, False]
    blind = _list(service, Via.MCP, connection=AiConnection("pat-1", False))
    assert [i["label"] for i in blind["items"]] == [
        "workspace/garden",
        "workspace/kitchen",
        "Paper form",
    ]
    assert _ids(blind["items"][0]) == [linked["errand"]]
    assert blind["total"] == 3 and {"host": "code.example.com", "count": 1} not in blind["hosts"]
    assert (
        _list(service, Via.MCP, object=linked["plan"], connection=AiConnection("pat-1", False))[
            "items"
        ]
        == []
    )
    allowed = _list(service, Via.MCP, connection=AiConnection("pat-2", True))
    assert allowed["total"] == 4


# -- size ------------------------------------------------------------------------------------------


def test_pages_and_object_lists_are_bounded(service: Service) -> None:
    pages = [_page(service, f"Page {n:02d}") for n in range(ref_reads.MAX_OBJECTS + 2)]
    for n, page in enumerate(pages):
        _ref(service, page, url=CODE)
        _ref(service, page, url=f"https://docs.example.com/d/{n:02d}", label=f"Doc {n:02d}")
    first = _list(service, limit=10)
    assert len(first["items"]) == 10 and first["total"] == len(pages) + 1
    shared = first["items"][0]
    assert len(shared["objects"]) == ref_reads.MAX_OBJECTS
    assert shared["object_count"] == len(pages)
    rest = _list(service, limit=100, cursor=first["next_cursor"])
    assert len(rest["items"]) == len(pages) + 1 - 10 and rest["next_cursor"] is None
    labels = [i["label"] for i in first["items"][1:]] + [i["label"] for i in rest["items"]]
    assert labels == [f"Doc {n:02d}" for n in range(len(pages))]
