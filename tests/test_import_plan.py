"""The import preview (#81 · ADR-019 · REQ-109) — pure: a synthetic bundle against synthetic Atrium
pages. Every page and value is made up (REQ-001); token-shaped samples are built at run time."""

from atrium.core.domain.import_bundle import (
    BUNDLE_FORMAT,
    IMPORT_CLIENT,
    RECOMMENDATION_FORMAT,
    KeyIndex,
    Manifest,
    import_ref_id,
    parse_manifest,
    parse_recommendation,
)
from atrium.core.domain.import_plan import (
    BODY_MAX_LENGTH,
    CHANGED_IN_ATRIUM,
    CREATE,
    LONG_BODY_LENGTH,
    SELF_TARGET,
    UNCHANGED,
    UPDATE,
    ExistingPage,
    build_plan,
    render_body,
)

ROOT = "sample-wiki"
SECRET = "s" + "k-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"


def bundle(*pages: dict[str, object]) -> Manifest:
    return parse_manifest(
        {
            "format": BUNDLE_FORMAT,
            "source": {"kind": "markdown", "root_label": ROOT},
            "pages": list(pages),
        }
    )


def page(key: str, parent: str | None = None, **fields: object) -> dict[str, object]:
    return {"key": key, "title": key, "origin": f"{key}.md", "parent": parent, **fields}


def existing(
    page_id: str, key: str, body: str, client: str | None = IMPORT_CLIENT, **fields: object
) -> ExistingPage:
    values: dict[str, object] = {"title": key, "kind": None, "summary": None, "parent": None}
    values.update(fields)
    return ExistingPage(
        id=page_id,
        ext_id=import_ref_id(ROOT, f"{key}.md"),
        body=body,
        retracted=bool(values.pop("retracted", False)),
        last_client=client,
        **values,  # type: ignore[arg-type]
    )


def test_a_fresh_atrium_creates_every_page() -> None:
    manifest = bundle(page("Home"), page("Notes", "Home"))
    plan = build_plan(manifest, {"Home": "hi", "Notes": "n"})
    assert plan.actions == {CREATE: ["Home", "Notes"]}
    assert (plan.pages, plan.deepest, plan.not_in_bundle) == (2, 2, [])


def test_matched_pages_are_unchanged_updated_or_left_when_edited_in_atrium() -> None:
    manifest = bundle(page("Same"), page("Moved"), page("Edited"), page("Gone"), page("New"))
    bodies = {"Same": "a", "Moved": "b", "Edited": "c", "Gone": "d", "New": "e"}
    atrium = [
        existing("W-1", "Same", "a"),
        existing("W-2", "Moved", "old b"),
        existing("W-3", "Edited", "c", client=None),  # changed in the console after the import
        existing("W-4", "Gone", "d", retracted=True),
        existing("W-9", "Dropped", "x"),  # its origin is no longer in the bundle
    ]
    plan = build_plan(manifest, bodies, atrium)
    assert plan.actions[UNCHANGED] == ["Same"]
    assert plan.actions[UPDATE] == ["Moved"]
    assert plan.actions[CHANGED_IN_ATRIUM] == ["Edited", "Gone"]
    assert plan.actions[CREATE] == ["New"]
    assert plan.not_in_bundle == ["W-9"]
    assert plan.atrium_ids["Same"] == "W-1"


def test_a_new_parent_or_kind_is_an_update() -> None:
    manifest = bundle(page("Home"), page("Notes", "Home", kind="note"))
    atrium = [existing("W-1", "Home", "h"), existing("W-2", "Notes", "n", kind="note")]
    plan = build_plan(manifest, {"Home": "h", "Notes": "n"}, atrium)
    assert plan.actions == {UNCHANGED: ["Home"], UPDATE: ["Notes"]}  # parent W-1, was top level


def test_bodies_compare_with_links_rendered_to_atrium_ids() -> None:
    manifest = bundle(page("Home"), page("Notes"))
    body = "See [notes](atrium-import:Notes).\n"
    atrium = [existing("W-1", "Home", "See [notes](/pages/W-2).\n"), existing("W-2", "Notes", "")]
    plan = build_plan(manifest, {"Home": body, "Notes": ""}, atrium)
    assert plan.actions == {UNCHANGED: ["Home", "Notes"]}


def test_render_body_links_known_pages_and_flattens_the_rest() -> None:
    keys = KeyIndex.of(["Home", "Notes", "Archive/Old", "A/Dup", "B/Dup"])
    body = (
        "[n](atrium-import:Notes) [x](atrium-import:Nowhere) [d](atrium-import:Dup)\r\n"
        "```\n[n](atrium-import:Notes)\n```\n[o](atrium-import:Old)"
    )
    rendered = render_body(body, keys, {"Notes": "W-2", "Archive/Old": "W-3"})
    assert rendered == (
        "[n](/pages/W-2) x d\r\n```\n[n](atrium-import:Notes)\n```\n[o](/pages/W-3)"
    )
    assert render_body("[n](atrium-import:Notes)", keys, {}) is None  # Notes has no id yet
    skipped = render_body("[n](atrium-import:Notes)", keys, {}, frozenset({"Notes"}))
    assert skipped == "n"


def test_links_are_counted_and_problems_named() -> None:
    manifest = bundle(page("Home"), page("A/Dup"), page("B/Dup"), page("Scratch"))
    body = (
        "[a](atrium-import:A/Dup) [d](atrium-import:Dup) [m](atrium-import:Missing) "
        "[s](atrium-import:Scratch)\n```\n[m](atrium-import:Missing)\n```\n"
    )
    rec = parse_recommendation(
        {"format": RECOMMENDATION_FORMAT, "pages": {"map": [{"key": "Scratch", "skip": True}]}},
        manifest,
    )
    plan = build_plan(manifest, {"Home": body, "A/Dup": "", "B/Dup": "", "Scratch": ""}, (), rec)
    assert plan.links_resolved == 1
    found = {(p.target, p.problem) for p in plan.link_problems}
    assert found == {("Dup", "ambiguous"), ("Missing", "broken"), ("Scratch", "skipped")}
    assert plan.skipped == ["Scratch"] and CREATE in plan.actions
    assert "Scratch" not in plan.actions[CREATE]


def test_a_link_to_the_page_it_is_in_is_resolved_and_listed() -> None:
    manifest = bundle(page("Home"), page("A/Plan", "Home"))
    body = (
        "[me](atrium-import:Home) [a heading](atrium-import:Home#Top) [p](atrium-import:A/Plan)\n"
    )
    plan = build_plan(manifest, {"Home": body, "A/Plan": ""})
    assert plan.links_resolved == 3  # still linked when applied
    assert [(p.key, p.target, p.problem) for p in plan.link_problems] == [
        ("Home", "Home", SELF_TARGET)
    ]


def test_sizes_checkboxes_and_reference_text_are_reported() -> None:
    manifest = bundle(page("Big"), page("Long"), page("Tasks"))
    bodies = {
        "Big": "x" * (BODY_MAX_LENGTH + 1),
        "Long": "y" * (LONG_BODY_LENGTH + 1),
        "Tasks": "- [ ] one\n  - [x] two\n* [ ] three\n```\n- [ ] code\n```\nSee W-3 and T-12.\n",
    }
    plan = build_plan(manifest, bodies)
    assert (plan.split_needed, plan.long) == (["Big"], ["Long"])
    assert (plan.checkboxes_open, plan.checkboxes_done) == (2, 1)
    assert (plan.reference_pages, plan.reference_count) == (1, 2)


def test_sensitive_values_are_named_by_kind_never_by_text() -> None:
    manifest = bundle(page("Keys", summary="nothing here"), page("Clean"))
    bodies = {"Keys": f"token {SECRET}\npassword: hunter2!x\n", "Clean": "fine"}
    plan = build_plan(manifest, bodies)
    assert plan.sensitive == [("Keys", ("password", "secret_token"))]
    assert SECRET not in repr(plan) and "hunter2" not in repr(plan)


def test_identity_numbers_are_named_by_kind_in_the_plan() -> None:
    manifest = bundle(page("People"), page("Trips"), page("Orders"))
    bodies = {
        "People": "주민등록번호: 211231-4000000\n",
        "Trips": "여권번호 M00000000\n",
        "Orders": "Order A12345678 on 2026-11-24, call 010-1234-5678\n",
    }
    plan = build_plan(manifest, bodies)
    assert plan.sensitive == [
        ("People", ("resident_registration_number",)),
        ("Trips", ("passport_number",)),
    ]
    assert "4000000" not in repr(plan) and "M00000000" not in repr(plan)


def test_credential_pairs_and_product_keys_are_named_by_kind_in_the_plan() -> None:
    manifest = bundle(page("Work"), page("Software"), page("Notes"))
    bodies = {
        "Work": "Example Portal Login ID: jdoe / Sample#2026\nEXAMPLE\\jdoe / Fake!pass9\n",
        "Software": "Product Key: ABCDE-12345-FGHIJ-67890-KLMNO\n",
        "Notes": "ID / PW는 Bitwarden에 · src/app / tests · 2026/11/25 · 3 / 4\n",
    }
    plan = build_plan(manifest, bodies)
    assert plan.sensitive == [("Work", ("credential_pair",)), ("Software", ("product_key",))]
    assert "Sample#2026" not in repr(plan) and "ABCDE" not in repr(plan)


def test_a_recommendation_reaches_into_the_tree_and_the_unapplied_parts() -> None:
    manifest = bundle(page("Home"), page("Notes", "Home"))
    rec = parse_recommendation(
        {
            "format": RECOMMENDATION_FORMAT,
            "types": {"enable": ["task"]},
            "sidebar": [{"title": "Notes", "key": "Notes"}],
            "pages": {"map": [{"key": "Notes", "parent": None}]},
            "tasks": {"from_checkboxes": True},
        },
        manifest,
    )
    plan = build_plan(manifest, {"Home": "", "Notes": ""}, (), rec)
    assert plan.deepest == 1
    assert (plan.types_enable, plan.sidebar_items, plan.from_checkboxes) == (("task",), 1, True)


def test_pages_deeper_than_the_tree_allows_are_named() -> None:
    chain = [page("p0")] + [page(f"p{i}", f"p{i - 1}") for i in range(1, 8)]
    plan = build_plan(bundle(*chain), {f"p{i}": "" for i in range(8)})
    assert plan.deepest == 8 and plan.too_deep == ["p6", "p7"]


def test_link_targets_in_a_plan_are_printable_and_hide_sensitive_values() -> None:
    manifest = bundle(page("Home"))
    body = (
        f"[k](atrium-import:{SECRET}) [p](atrium-import:password=Hunter2!) "
        "[e](atrium-import:%1b[2Jgone)\n"
    )
    plan = build_plan(manifest, {"Home": body})
    targets = sorted(p.target for p in plan.link_problems)
    assert targets == ["?[2Jgone", "[redacted:password]", "[redacted:secret_token]"]
    assert SECRET not in repr(plan) and "Hunter2" not in repr(plan)
