"""The writes of an import, built ahead of applying (#82 · atrium/core/domain/import_apply.py).
Pure — every page is synthetic (REQ-001)."""

from dataclasses import replace

from import_samples import PAGES, PARENTS, manifest_data

from atrium.core.domain.import_apply import (
    MAX_IMPORT_PAGES,
    PARENT_RETRACTED,
    REF_TOO_LONG,
    SENSITIVE,
    TOO_DEEP,
    TOO_MANY,
    build_ops,
)
from atrium.core.domain.import_bundle import IMPORT_CLIENT, Manifest, import_ref_id, parse_manifest
from atrium.core.domain.import_plan import CREATE, UPDATE, ExistingPage
from atrium.core.domain.page import MAX_PAGE_DEPTH

ROOT = "sample-wiki"
SECRET = "s" + "k-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"


def _manifest(pages: dict[str, str] = PAGES, parents: dict[str, str] = PARENTS) -> Manifest:
    return parse_manifest(manifest_data(pages, parents))


def _existing(key: str, page_id: str, body: str, **changed: object) -> ExistingPage:
    page = ExistingPage(
        id=page_id,
        ext_id=import_ref_id(ROOT, f"{key}.md"),
        title=key.rsplit("/", 1)[-1],
        body=body,
        kind=None,
        summary=None,
        parent=None,
        retracted=False,
        last_client=IMPORT_CLIENT,
    )
    return replace(page, **changed)  # type: ignore[arg-type]


def test_new_pages_get_the_next_numbers_parents_first() -> None:
    ops = build_ops(_manifest(), PAGES, next_number=40)
    assert [(w.key, w.id, w.action) for w in ops.writes] == [
        ("Home", "W-40", CREATE),
        ("Notes", "W-41", CREATE),
        ("Clients", "W-42", CREATE),
        ("Clients/Example Co", "W-43", CREATE),
    ]
    assert ops.writes[0].body.startswith("Start here. See [Clients](/pages/W-42)")
    assert ops.refusals() == []


def test_the_digest_names_the_writes() -> None:
    manifest = _manifest()
    first = build_ops(manifest, PAGES, next_number=1)
    assert build_ops(manifest, PAGES, next_number=1).digest == first.digest
    assert build_ops(manifest, PAGES, next_number=2).digest != first.digest
    changed = {**PAGES, "Notes": "Other notes.\n"}
    assert build_ops(manifest, changed, next_number=1).digest != first.digest


def test_a_matched_page_keeps_its_id_and_is_updated_only_when_it_differs() -> None:
    home = _existing("Home", "W-7", "old\n")
    notes = _existing("Notes", "W-8", "Loose notes.\n")
    ops = build_ops(_manifest(), PAGES, [home, notes], next_number=9)
    assert [(w.key, w.id, w.action) for w in ops.writes] == [
        ("Home", "W-7", UPDATE),
        ("Clients", "W-9", CREATE),
        ("Clients/Example Co", "W-10", CREATE),
    ]
    assert ops.unchanged == ("Notes",)


def test_a_page_changed_in_atrium_is_skipped_but_still_linked_to() -> None:
    home = _existing("Home", "W-7", "old\n", last_client=None)
    ops = build_ops(_manifest(), PAGES, [home], next_number=9)
    assert ops.changed_in_atrium == ("Home",)
    assert "Home" not in {w.key for w in ops.writes}
    example = next(w for w in ops.writes if w.key == "Clients/Example Co")
    assert "[home](/pages/W-7)" in example.body


def test_a_sensitive_value_refuses_the_import() -> None:
    pages = {**PAGES, "Notes": f"key {SECRET}\n"}
    assert SENSITIVE in build_ops(_manifest(pages), pages).refusals()


def test_more_than_the_limit_of_pages_is_refused() -> None:
    pages = {f"Page {n}": "text\n" for n in range(MAX_IMPORT_PAGES + 1)}
    ops = build_ops(_manifest(pages, {}), pages)
    assert ops.refusals() == [TOO_MANY]


def test_a_split_that_passes_the_depth_limit_is_refused() -> None:
    keys = [f"L{n}" for n in range(1, MAX_PAGE_DEPTH + 1)]
    pages = {key: "text\n" for key in keys}
    pages[keys[-1]] = "## A\n\n" + "word " * 6_000 + "\n## B\n\n" + "word " * 6_000
    parents = dict(zip(keys[1:], keys, strict=False))
    ops = build_ops(_manifest(pages, parents), pages)
    assert ops.refusals() == [TOO_DEEP]
    assert ops.too_deep == (f"{keys[-1]}#part-1", f"{keys[-1]}#part-2")


def test_a_new_parent_retracted_in_atrium_is_refused() -> None:
    clients = _existing("Clients", "W-5", "Index.\n", retracted=True)
    ops = build_ops(_manifest(), PAGES, [clients], next_number=6)
    assert ops.refusals() == [PARENT_RETRACTED]
    assert ops.parent_retracted == ("Clients/Example Co",)


def test_a_part_whose_reference_would_be_too_long_is_refused() -> None:
    key = "n" * 175  # its own reference fits in 200 characters, a part's does not
    pages = {key: "## A\n\n" + "word " * 6_000 + "\n## B\n\n" + "word " * 6_000}
    ops = build_ops(_manifest(pages, {}), pages)
    assert ops.refusals() == [REF_TOO_LONG]
