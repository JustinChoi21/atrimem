"""Import bundle and structure recommendation formats (#81 · ADR-019 · REQ-109) — pure checks.

Every manifest here is made up (REQ-001): a synthetic wiki of a few pages about Example Co.
"""

import copy
import time
from pathlib import Path
from typing import Any

import pytest

from atrium.core.domain.import_bundle import (
    AMBIGUOUS,
    BROKEN,
    BUNDLE_FORMAT,
    EXT_ID_MAX_LENGTH,
    PAGE_KINDS,
    RECOMMENDATION_FORMAT,
    RESOLVED,
    SUMMARY_MAX_LENGTH,
    TITLE_MAX_LENGTH,
    BundleError,
    KeyIndex,
    Manifest,
    body_path,
    cycle_keys,
    import_ref_id,
    key_problem,
    levels,
    link_target,
    parse_manifest,
    parse_recommendation,
    planned_pages,
    resolve_link,
    shown,
    too_deep,
)
from atrium.core.domain.page import MAX_PAGE_DEPTH
from atrium.core.registry import load_registry
from atrium.core.service import relation_writes


def manifest_data() -> dict[str, Any]:
    return {
        "format": BUNDLE_FORMAT,
        "source": {"kind": "markdown", "root_label": "sample-wiki"},
        "pages": [
            {"key": "Home", "title": "Home", "origin": "Home.md"},
            {"key": "Clients", "title": "Clients", "parent": "Home", "origin": "Clients.md"},
            {
                "key": "Clients/Example Co",
                "title": "Example Co",
                "parent": "Clients",
                "origin": "Clients/Example Co.md",
                "kind": "reference",
                "summary": "Notes on a sample client",
                "sources": ["Clients/Example Co.md"],
                "meta": {"created": "2026-01-02", "tags": ["client"], "aliases": ["ExCo"]},
            },
            {"key": "Scratch", "title": "Scratch", "origin": "Scratch.md"},
        ],
    }


def manifest() -> Manifest:
    return parse_manifest(manifest_data())


def problems(data: object) -> set[str]:
    with pytest.raises(BundleError) as caught:
        parse_manifest(data)
    return {str(issue) for issue in caught.value.issues}


def rec_problems(data: object) -> set[str]:
    with pytest.raises(BundleError) as caught:
        parse_recommendation(data, manifest())
    return {str(issue) for issue in caught.value.issues}


def test_a_valid_manifest_reads_into_pages() -> None:
    read = manifest()
    assert (read.source_kind, read.root_label) == ("markdown", "sample-wiki")
    assert read.keys() == ["Home", "Clients", "Clients/Example Co", "Scratch"]
    client = read.pages[2]
    assert (client.parent, client.kind, client.meta.tags) == ("Clients", "reference", ("client",))
    assert body_path(client.key) == "pages/Clients/Example Co.md"


def test_formats_are_checked_by_name_and_version() -> None:
    later = {**manifest_data(), "format": "atrium.import/2"}
    assert problems(later) == {"format: unsupported_version"}
    assert problems({**manifest_data(), "format": "other/1"}) == {"format: unknown_format"}
    assert problems([]) == {"manifest: not_object"}


def test_unknown_fields_are_refused_at_every_level() -> None:
    data = manifest_data()
    data["extra"] = 1
    data["source"]["url"] = "x"
    data["pages"][0]["color"] = "blue"
    data["pages"][2]["meta"]["mood"] = "fine"
    assert problems(data) == {
        "manifest.extra: unknown_field",
        "source.url: unknown_field",
        "pages[0] Home.color: unknown_field",
        "pages[2] Clients/Example Co.meta.mood: unknown_field",
    }


def test_parents_must_exist_and_not_loop() -> None:
    data = manifest_data()
    data["pages"][0]["parent"] = "Clients/Example Co"  # Home → Example Co → Clients → Home
    data["pages"][3]["parent"] = "Nowhere"
    found = problems(data)
    assert "pages Scratch.parent: not_found" in found
    assert {f"pages {k}.parent: cycle" for k in ("Clients", "Clients/Example Co", "Home")} <= found
    looped = manifest_data()
    looped["pages"][3]["parent"] = "Scratch"
    assert problems(looped) == {"pages Scratch.parent: self"}


def test_keys_and_origins_are_unique_and_keys_stay_inside_pages() -> None:
    data = manifest_data()
    data["pages"][3]["key"] = "Home"
    data["pages"][1]["origin"] = "Home.md"
    assert problems(data) == {"pages Home.key: duplicate", "pages Clients.origin: duplicate"}
    for bad in ("../secrets", "/abs", "a//b", "a/./b", "a\\b", "tab\there"):
        assert key_problem(bad) is not None, bad
    assert key_problem("Clients/Example Co") is None


def test_page_fields_follow_the_page_type() -> None:
    data = manifest_data()
    data["pages"][0]["kind"] = "diary"
    data["pages"][1]["title"] = "x" * (TITLE_MAX_LENGTH + 1)
    data["pages"][3]["summary"] = "two\nlines"
    data["source"]["root_label"] = "has space"
    assert problems(data) == {
        "pages[0] Home.kind: unknown_kind",
        "pages[1] Clients.title: too_long",
        "pages[3] Scratch.summary: one_line",
        "source.root_label: bad_label",
    }


def test_an_origin_too_long_for_its_reference_is_refused() -> None:
    data = manifest_data()
    room = EXT_ID_MAX_LENGTH - len(import_ref_id("sample-wiki", ""))
    data["pages"][3]["origin"] = "o" * (room + 1)
    assert problems(data) == {"pages Scratch.origin: too_long"}
    data["pages"][3]["origin"] = "o" * room
    assert parse_manifest(data).pages[3].origin == "o" * room


def test_the_constants_follow_the_page_type_and_the_reference_action() -> None:
    page = load_registry().get("page")
    fields = {f.name: f for f in page.fields}
    assert tuple(fields["kind"].values or ()) == PAGE_KINDS
    assert fields["title"].max_length == TITLE_MAX_LENGTH
    assert fields["summary"].max_length == SUMMARY_MAX_LENGTH
    assert relation_writes.EXT_ID_MAX_LENGTH == EXT_ID_MAX_LENGTH


def test_links_resolve_by_key_then_by_name() -> None:
    keys = KeyIndex.of(["Home", "Clients/Example Co", "Archive/Example Co", "Clients/Beta"])
    assert resolve_link("Home", keys) == (RESOLVED, "Home")
    assert resolve_link("beta", keys) == (RESOLVED, "Clients/Beta")
    assert resolve_link("Example Co", keys) == (AMBIGUOUS, None)
    assert resolve_link("Missing", keys) == (BROKEN, None)
    assert link_target("Clients/Example%20Co#Contacts") == "Clients/Example Co"


def test_levels_count_from_the_top_and_find_pages_too_deep() -> None:
    chain = {f"p{i}": (f"p{i - 1}" if i else None) for i in range(MAX_PAGE_DEPTH + 1)}
    assert levels(chain)["p0"] == 1
    assert levels(chain)[f"p{MAX_PAGE_DEPTH}"] == MAX_PAGE_DEPTH + 1
    assert too_deep(chain) == [f"p{MAX_PAGE_DEPTH}"]
    assert cycle_keys({"a": "b", "b": "a", "c": "a"}) == ["a", "b"]


def recommendation_data() -> dict[str, Any]:
    return {
        "format": RECOMMENDATION_FORMAT,
        "types": {"enable": ["task"]},
        "sidebar": [{"title": "Clients", "key": "Clients"}],
        "pages": {
            "map": [
                {"key": "Clients", "parent": None, "kind": "guide", "title": "Our clients"},
                {"key": "Scratch", "skip": True},
            ]
        },
        "tasks": {"from_checkboxes": True},
    }


def test_a_recommendation_changes_only_the_pages_it_names() -> None:
    read = parse_recommendation(recommendation_data(), manifest())
    assert read.skip == frozenset({"Scratch"}) and read.from_checkboxes
    assert read.types_enable == ("task",) and len(read.sidebar) == 1
    planned = {p.key: p for p in planned_pages(manifest(), read)}
    assert "Scratch" not in planned
    assert (planned["Clients"].parent, planned["Clients"].kind) == (None, "guide")
    assert planned["Clients"].title == "Our clients"
    assert planned["Clients/Example Co"].parent == "Clients"  # not named: as in the manifest


def test_a_recommendation_is_checked_against_the_bundle() -> None:
    data = recommendation_data()
    data["pages"]["map"].append({"key": "Nowhere", "skip": True})
    data["pages"]["map"].append({"key": "Home", "skip": "yes", "colour": 1})
    data["sidebar"].append({"title": "Gone", "key": "Missing"})
    data["tasks"]["from_checkboxes"] = "sometimes"
    assert rec_problems(data) == {
        "pages.map[2] Nowhere.key: not_found",
        "pages.map[3] Home.colour: unknown_field",
        "pages.map[3] Home.skip: not_boolean",
        "sidebar[1].key: not_found",
        "tasks.from_checkboxes: not_boolean",
    }
    later = {**recommendation_data(), "format": "atrium.structure-recommendation/9"}
    assert rec_problems(later) == {"format: unsupported_version"}


def test_a_recommendation_cannot_break_the_tree() -> None:
    skipped_parent = copy.deepcopy(recommendation_data())
    skipped_parent["pages"]["map"] = [{"key": "Clients", "skip": True}]
    assert rec_problems(skipped_parent) == {"pages.map Clients/Example Co.parent: parent_skipped"}
    looped = copy.deepcopy(recommendation_data())
    looped["pages"]["map"] = [{"key": "Home", "parent": "Clients/Example Co"}]
    assert "pages.map Home.parent: cycle" in rec_problems(looped)


def test_this_module_reads_no_files() -> None:
    source = (Path(__file__).parent.parent / "atrium/core/domain/import_bundle.py").read_text(
        "utf-8"
    )
    assert "open(" not in source and "read_text" not in source


SECRET = "s" + "k-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"


def test_shown_hides_sensitive_values_and_control_characters() -> None:
    assert shown(f"Keys/{SECRET}") == "[redacted:secret_token]"
    assert shown("password=Hunter2!") == "[redacted:password]"
    assert shown("Daily/\x1b[31mred\u202e") == "Daily/?[31mred?"
    assert shown("Clients/Example Co") == "Clients/Example Co"


def test_issues_never_print_a_sensitive_key() -> None:
    data = manifest_data()
    data["pages"].append({"key": f"Keys/{SECRET}", "title": "Keys", "origin": "k.md"})
    data["pages"].append({"key": f"Keys/{SECRET}", "title": "Again", "origin": "k2.md"})
    found = problems(data)
    assert found == {"pages [redacted:secret_token].key: duplicate"}
    assert SECRET not in repr(found)


def test_keys_that_differ_only_in_case_collide() -> None:
    data = manifest_data()
    data["pages"].append({"key": "home", "title": "home", "origin": "home-2.md"})
    assert problems(data) == {"pages home.key: key_collision"}


def test_split_chains_cannot_loop() -> None:
    data = manifest_data()
    data["pages"][3]["split_of"] = "Home"
    data["pages"][0]["split_of"] = "Scratch"
    assert problems(data) == {"pages Home.split_of: cycle", "pages Scratch.split_of: cycle"}


def test_long_parent_chains_are_checked_in_linear_time() -> None:
    count = 10_000
    pages = [
        {
            "key": f"p{i}",
            "title": f"p{i}",
            "origin": f"p{i}.md",
            "parent": f"p{i - 1}" if i else None,
        }
        for i in range(count)
    ]
    data = {**manifest_data(), "pages": pages}
    started = time.perf_counter()
    read = parse_manifest(data)
    ring = {f"r{i}": f"r{(i + 1) % count}" for i in range(count)}
    assert len(cycle_keys(ring)) == count
    assert len(too_deep({p.key: p.parent for p in read.pages})) == count - MAX_PAGE_DEPTH
    assert time.perf_counter() - started < 1.0
