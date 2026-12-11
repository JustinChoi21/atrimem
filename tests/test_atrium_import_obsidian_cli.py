"""`atrium import survey · convert · todo --from obsidian` on a synthetic vault (#83 · ADR-019).

The vault is `tests/obsidian_samples.py` — made up (REQ-001); no real wiki is read. The bundle
`convert` writes must pass `atrium import plan` as it is.
"""

import json
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from obsidian_samples import AREAS, NOTES, SECRET, WORD, snapshot, write_vault

import atrium.cli.import_obsidian as obsidian
import atrium.cli.main as cli
from atrium.app.web.markdown import render
from atrium.app.wiring import assemble
from atrium.cli.imports import read_bundle
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, Via
from atrium.core.domain.import_bundle import BUNDLE_FORMAT, RECOMMENDATION_FORMAT, parse_manifest
from atrium.core.domain.import_plan import build_plan
from atrium.core.store import relations

pytestmark = pytest.mark.integration
LABEL = "sample-wiki"


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    return write_vault(tmp_path / "vault")


@pytest.fixture
def bundle(tmp_path: Path, vault: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    out = tmp_path / "bundle"
    args = ["--data", str(tmp_path / "data"), "import", "convert", "--from", "obsidian"]
    assert cli.main([*args, str(vault), "--out", str(out), "--label", LABEL]) == 0
    capsys.readouterr()
    return out


def manifest_pages(bundle: Path) -> dict[str, dict[str, object]]:
    data = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    return {page["key"]: page for page in data["pages"]}


def body(bundle: Path, key: str) -> str:
    return (bundle / "pages" / f"{key}.md").read_text(encoding="utf-8")


# --- survey ---


def test_survey_prints_the_structure(
    tmp_path: Path, vault: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        cli.main(
            ["--data", str(tmp_path / "data"), "import", "survey", "--from", "obsidian", str(vault)]
        )
        == 0
    )
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("import survey: ")
    assert lines[0].endswith(
        "(obsidian) — 14 note(s) in 10 folder(s) · nothing was written, no note text is shown"
    )
    assert lines[1:13] == [
        "folders (notes directly inside)",
        "  (top)  3",
        "    Archive/  0",
        "      2025/  1",
        "    Areas/  0",
        "      Health/  1",
        "        Running/  1",
        "    Projects/  1",
        "      Alpha/  2",
        "      Beta/  2",
        "    Reference/  2",
        "    Resources/  1",
    ]
    report = "\n".join(lines)
    for expected in (
        "other files: 1 (.png 1)",
        "  up to 1,000: 13 · up to 7,500: 0 · up to 50,000: 0 · over 50,000: 1",
        "  over 50,000 (split before applying): 1\n    Reference/Big",
        "  notes with it: 7 · unreadable: 1\n    Resources/Broken front",
        "  keys: title 5 · ",
        "  wiki links: 16 (embeds: 2)",
        "  to notes: 12 · broken: 1 · ambiguous: 1 · to other files: 1 · in-page: 1",
        "  open: 2 · done: 1",
        "  folders with overview.md: 4 · file names used by more than one note: 2",
    ):
        assert expected in report


def test_survey_shows_no_note_text_and_writes_nothing(
    tmp_path: Path, vault: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = snapshot(vault)
    data = tmp_path / "data"
    assert (
        cli.main(["--data", str(data), "import", "survey", "--from", "obsidian", str(vault)]) == 0
    )
    captured = capsys.readouterr()
    assert WORD not in captured.out + captured.err
    assert SECRET not in captured.out
    assert "Sample Owner" not in captured.out  # a front matter value
    assert snapshot(vault) == before
    assert not data.exists()  # no data folder, no database


def test_hidden_folders_and_links_are_not_read(
    tmp_path: Path, vault: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = write_vault(tmp_path / "outside", {"Elsewhere.md": f"{WORD}\n"})
    (vault / "Linked").symlink_to(outside, target_is_directory=True)
    (vault / "Linked note.md").symlink_to(outside / "Elsewhere.md")
    found = obsidian.survey(obsidian.read_vault(vault))
    assert found.notes == 14
    assert found.not_read == [("Linked", "link"), ("Linked note.md", "link")]
    assert not any(path.startswith((".obsidian", ".trash")) for path in found.folders)


# --- convert ---


def test_the_bundle_passes_the_format_and_the_plan(
    tmp_path: Path, bundle: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    read = read_bundle(bundle)
    assert read.manifest.source_kind == "obsidian"
    assert read.manifest.root_label == LABEL
    assert read.unlisted == []
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == 0
    capsys.readouterr()
    assert cli.main(["--data", str(data), "import", "plan", str(bundle)]) == 0
    report = capsys.readouterr().out
    assert "  create: 20" in report
    assert "  resolved: 13\n  broken: 0" in report
    assert "    Reference/Big" in report  # over 50,000 — split before applying
    assert "    Projects/Beta/notes: secret_token" in report
    assert "  open: 2 · done: 1" in report


def test_the_tree_is_root_areas_folders_notes(bundle: Path) -> None:
    pages = manifest_pages(bundle)
    root = pages["index"]
    assert (root["title"], root["parent"], root["origin"]) == ("Sample Wiki", None, ".")
    for area in AREAS:
        assert pages[area]["parent"] == "index"
        assert body(bundle, area) == ""  # an area page has no body
    assert pages["Projects/Alpha"]["parent"] == "Projects"
    assert pages["Projects/Alpha/plan"]["parent"] == "Projects/Alpha"
    assert pages["Areas/Health/Running"]["parent"] == "Areas/Health"
    assert pages["log"]["parent"] == "index"
    assert pages["log"]["origin"] == "log.md"
    assert "overview" not in pages and "Projects/Alpha/overview" not in pages
    # an area's overview is a page under the area — the area page itself stays empty
    assert pages["Projects/overview"]["parent"] == "Projects"
    assert pages["Projects/overview"]["title"] == "Overview"
    assert next(iter(pages)) == "index"  # every page comes after the page above it
    seen: set[str] = set()
    for key, page in pages.items():
        assert page["parent"] is None or page["parent"] in seen
        seen.add(key)


def test_a_folder_overview_is_the_folder_page_body(bundle: Path) -> None:
    pages = manifest_pages(bundle)
    assert body(bundle, "Projects/Alpha").startswith("Alpha is a made-up project.")
    assert pages["Projects/Alpha"]["title"] == "Alpha Project"
    # Overviews titled "Overview" take the folder's name, so several of them do not all read alike
    assert pages["Projects/Beta"]["title"] == "Beta"
    assert pages["Projects"]["title"] == "Projects"
    assert body(bundle, "Areas/Health/Running") == "Running logs live here.\n"
    assert "category" not in body(bundle, "Projects/overview")


def test_the_top_index_and_overview_are_the_root_body(bundle: Path) -> None:
    root = body(bundle, "index")
    assert root.startswith(
        "# Sample Wiki\n\nStart at [the projects](atrium-import:Projects/overview)"
    )
    assert "How this sample is laid out: one folder per area." in root
    assert root.index("Start at") < root.index("How this sample")


def test_links_follow_the_resolution_order(bundle: Path) -> None:
    plan = body(bundle, "Projects/Alpha/plan")
    assert "Back to [overview](atrium-import:Projects/Alpha) (same folder)" in plan
    assert "[Beta risks](atrium-import:Projects/Beta#Risks)" in plan
    assert "| [terms](atrium-import:Reference/Glossary) |" in plan
    assert "[Beta/notes#Risks](atrium-import:Projects/Beta/notes#Risks)" in plan  # an embed
    assert "Embeds: ![[diagram.png]]" in plan  # a file — kept as text
    assert "A broken one: [[Missing note]]. An ambiguous one: [[notes]]." in plan
    assert "`[[not a link]]`" in plan and "```\n[[inside a fence]]\n```" in plan
    assert "[Alpha/overview](atrium-import:Projects/Alpha)" in body(bundle, "Projects/overview")
    assert "[Terms](atrium-import:Reference/Glossary)" in body(bundle, "Archive/2025/Old note")
    assert "[Alpha Plan](atrium-import:Projects/Alpha/plan)" in body(bundle, "Reference/Glossary")


def test_front_matter_is_mapped(bundle: Path) -> None:
    page = manifest_pages(bundle)["Projects/Alpha/plan"]
    assert page["title"] == "Alpha: the plan"
    assert page["sources"] == ["https://example.com/alpha", "Sample interview notes"]
    assert page["meta"] == {
        "created": "2026-01-05",
        "updated": "2026-02-01",
        "status": "draft",
        "tags": ["planning", "#sample"],
        "aliases": ["Alpha Plan", "A-plan"],
    }
    assert "kind" not in page and "summary" not in page  # the user's AI fills these
    text = body(bundle, "Projects/Alpha/plan")
    assert text.endswith(
        "## Source metadata\n\n"
        "- created: 2026-01-05\n"
        "- updated: 2026-02-01\n"
        "- status: draft\n"
        "- tags: planning, #sample\n"
        "- aliases: Alpha Plan, A-plan\n"
        "- related: [Beta/notes](atrium-import:Projects/Beta/notes), [[Missing related]]\n"
        "- owner: Sample Owner\n"
    )
    assert "category" not in text and "example.com" not in text and "title:" not in text


def test_checkboxes_are_kept_as_written(bundle: Path) -> None:
    text = body(bundle, "Projects/Alpha/plan")
    assert "- [ ] write the outline\n- [x] pick a name\n  * [ ] nested step\n" in text


def test_unreadable_front_matter_stays_in_the_body(bundle: Path) -> None:
    assert body(bundle, "Resources/Broken front") == NOTES["Resources/Broken front.md"]
    assert manifest_pages(bundle)["Resources/Broken front"]["title"] == "Broken front"


def test_the_convert_report_names_what_to_fix(
    tmp_path: Path, vault: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = snapshot(vault)
    out = tmp_path / "bundle"
    args = ["--data", str(tmp_path / "data"), "import", "convert", "--from", "obsidian"]
    assert cli.main([*args, str(vault), "--out", str(out)]) == 0
    report = capsys.readouterr().out
    assert "20 page(s): 1 root · 10 folder(s) · 9 note(s) · the vault was not changed" in report
    assert "  root label: vault · source: obsidian" in report  # from the folder's name
    assert "  converted: 13 · to other files: 1 · in-page: 1 (both kept as text)" in report
    assert (
        "  broken: 2  (kept as [[…]] text)\n"
        "    Projects/Alpha/plan → Missing note\n"
        "    Projects/Alpha/plan → Missing related\n"
        "  ambiguous: 1  (kept — write the folder path)\n"
        "    Projects/Alpha/plan → notes\n"
    ) in report
    assert "  over 50,000 characters: 1  (split before applying)\n    Reference/Big\n" in report
    assert "  unreadable: 1  (kept in the body as it was)\n    Resources/Broken front\n" in report
    assert "checkboxes kept in the bodies: 3" in report
    assert WORD not in report and SECRET not in report
    assert snapshot(vault) == before


def test_a_page_over_the_limit_is_converted_whole(bundle: Path) -> None:
    assert len(body(bundle, "Reference/Big")) > 50_000
    assert (
        "split_of" not in manifest_pages(bundle)["Reference/Big"]
    )  # splitting is the apply step's


def test_names_that_would_be_one_page_are_renamed(tmp_path: Path) -> None:
    vault = write_vault(
        tmp_path / "vault",
        {"Projects.md": "a note beside the folder\n", "Projects/one.md": "one\n"},
    )
    converted = obsidian.convert(obsidian.read_vault(vault), LABEL)
    keys = [page.key for page in parse_manifest(converted.manifest).pages]
    assert keys == ["index", "Projects", "Projects (2)", "Projects/one"]
    assert converted.report.renamed == ["Projects.md → Projects (2)"]
    assert converted.bodies["Projects (2)"] == "a note beside the folder\n"


def test_a_path_too_long_for_its_reference_is_left_out(tmp_path: Path) -> None:
    long_name = "n" * 190
    vault = write_vault(
        tmp_path / "vault", {f"{long_name}.md": "x\n", "Kept.md": f"[[{long_name}]]\n"}
    )
    converted = obsidian.convert(obsidian.read_vault(vault), LABEL)
    parse_manifest(converted.manifest)
    assert converted.report.left_out == [f"{long_name}.md (path_too_long)"]
    assert [p.status for p in converted.report.links.problems] == ["left_out"]


def test_convert_refuses_a_folder_that_is_not_empty_or_inside_the_vault(
    tmp_path: Path, vault: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taken = tmp_path / "taken"
    taken.mkdir()
    (taken / "old.txt").write_text("x", encoding="utf-8")
    args = ["--data", str(tmp_path / "data"), "import", "convert", "--from", "obsidian", str(vault)]
    assert cli.main([*args, "--out", str(taken)]) == 1
    assert "is not an empty folder" in capsys.readouterr().err
    before = snapshot(vault)
    assert cli.main([*args, "--out", str(vault / "bundle")]) == 1
    assert "must not hold one another" in capsys.readouterr().err
    assert snapshot(vault) == before


def test_a_vault_name_that_cannot_be_a_label_asks_for_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    vault = write_vault(tmp_path / "위키", {"a.md": "x\n"})
    args = ["--data", str(tmp_path / "data"), "import", "convert", "--from", "obsidian", str(vault)]
    assert cli.main([*args, "--out", str(tmp_path / "out")]) == 1
    assert "give one with --label" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


# --- todo ---


def todo(
    tmp_path: Path, bundle: Path, capsys: pytest.CaptureFixture[str], *extra: str
) -> dict[str, Any]:
    data = ["--data", str(tmp_path / "data")]
    assert cli.main([*data, "import", "todo", str(bundle), *extra]) == 0
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    return document


def test_todo_lists_the_pages_without_kind_or_summary(
    tmp_path: Path, bundle: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = todo(tmp_path, bundle, capsys)
    assert document["format"] == "atrium.import-todo/1"
    assert document["source"] == {"kind": "obsidian", "root_label": LABEL}
    assert document["fill"]["format"] == RECOMMENDATION_FORMAT
    assert document["fill"]["field"] == "pages.map"
    assert "note" in document["fill"]["kinds"]
    assert document["excerpt_length"] == 600
    pages = {page["key"]: page for page in document["pages"]}
    assert len(pages) == 20
    alpha = pages["Projects/Alpha"]
    assert set(alpha) == {"key", "title", "parent", "missing", "length", "excerpt"}
    assert alpha["title"] == "Alpha Project"
    assert alpha["parent"] == "Projects"
    assert alpha["missing"] == ["kind", "summary"]
    assert alpha["excerpt"].startswith("Alpha is a made-up project.")
    assert len(pages["Reference/Big"]["excerpt"]) == 600
    assert pages["Reference/Big"]["length"] > 50_000


def test_todo_hides_sensitive_values_in_the_excerpt(
    tmp_path: Path, bundle: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = todo(tmp_path, bundle, capsys)
    notes = next(page for page in document["pages"] if page["key"] == "Projects/Beta/notes")
    assert notes["excerpt"] == "[redacted:secret_token]"
    assert SECRET not in json.dumps(document)


def test_todo_leaves_out_what_the_recommendation_fills(
    tmp_path: Path, bundle: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recommendation = tmp_path / "recommendation.json"
    entries = [
        {"key": "Projects/Alpha", "kind": "note", "summary": "A made-up project."},
        {"key": "log", "kind": "log"},
        {"key": "Resources/Broken front", "skip": True},
    ]
    recommendation.write_text(
        json.dumps({"format": RECOMMENDATION_FORMAT, "pages": {"map": entries}}), encoding="utf-8"
    )
    document = todo(tmp_path, bundle, capsys, "--recommendation", str(recommendation))
    pages = {page["key"]: page for page in document["pages"]}
    assert "Projects/Alpha" not in pages and "Resources/Broken front" not in pages
    assert pages["log"]["missing"] == ["summary"]
    assert len(pages) == 18


def test_todo_on_an_invalid_bundle_lists_the_problems(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "manifest.json").write_text(json.dumps({"format": BUNDLE_FORMAT}), encoding="utf-8")
    assert cli.main(["--data", str(tmp_path / "data"), "import", "todo", str(broken)]) == 1
    assert "atrium import todo:   source: not_object" in capsys.readouterr().err


def test_excerpt_cuts_after_hiding() -> None:
    line = f"key {SECRET} " + "x" * 700
    assert obsidian.excerpt(line) == "[redacted:secret_token]"
    assert obsidian.excerpt("a‮b\n" + "y" * 700) == "a?b\n" + "y" * 596


def test_index_and_overview_are_found_whatever_their_case(tmp_path: Path) -> None:
    notes = {"Index.md": "top\n", "A/B/Overview.md": "folder body\n", "A/B/c.md": "c\n"}
    converted = obsidian.convert(obsidian.read_vault(write_vault(tmp_path / "v", notes)), LABEL)
    assert converted.bodies == {"index": "top\n", "A": "", "A/B": "folder body\n", "A/B/c": "c\n"}


# --- review fixes (#85) ---

KEY_BLOCK = "-----BEGIN RSA " + "PRIVATE KEY-----"  # built in pieces — no key block in the source
KEY_LINES = "\n".join(["QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVphYmNkZWZnaGlqa2xtbm9w"] * 4)
MULTI_LINE = {
    "Keys.md": f"Server notes\n{KEY_BLOCK}\n{KEY_LINES}\n-----END RSA " + "PRIVATE KEY-----\n",
    "Login.md": "Sign in with\npassword:\n  hunter2-SuperSecret!\n",
    "Plain.md": "Nothing sensitive here.\n",
}


def test_todo_hides_a_page_whenever_the_plan_finds_a_sensitive_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    vault = write_vault(tmp_path / "vault", MULTI_LINE)
    out = tmp_path / "bundle"
    obsidian.write_bundle(out, vault, obsidian.convert(obsidian.read_vault(vault), LABEL))
    read = read_bundle(out)
    flagged = dict(build_plan(read.manifest, read.bodies).sensitive)
    assert set(flagged) == {"Keys", "Login"}
    document = todo(tmp_path, out, capsys)
    excerpts = {page["key"]: page["excerpt"] for page in document["pages"]}
    for key, kinds in flagged.items():
        assert excerpts[key] == f"[redacted:{','.join(kinds)}]"
    assert excerpts["Plain"] == "Nothing sensitive here.\n"
    shown_text = json.dumps(document)
    assert "QUJDREVG" not in shown_text and "hunter2" not in shown_text


def test_names_with_spaces_around_them_become_keys_the_manifest_reads_alike(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = {"foo .md": "see [[bar]]\n", " bar.md": "b\n", "Area /x.md": "x\n"}
    vault = write_vault(tmp_path / "vault", notes)
    out = tmp_path / "bundle"
    converted = obsidian.convert(obsidian.read_vault(vault), LABEL)
    obsidian.write_bundle(out, vault, converted)
    pages = manifest_pages(out)
    assert set(pages) == {"index", "Area", "Area/x", "bar", "foo"}
    assert pages["Area/x"]["origin"] == "Area /x.md"  # the file's own path stays the origin
    assert pages["bar"]["origin"] == "bar.md"
    assert body(out, "foo") == "see [bar](atrium-import:bar)\n"
    assert read_bundle(out).unlisted == []
    data = tmp_path / "data"
    assert cli.main(["--data", str(data), "init"]) == 0
    capsys.readouterr()
    assert cli.main(["--data", str(data), "import", "plan", str(out)]) == 0
    assert "  create: 5" in capsys.readouterr().out


def test_the_converter_refuses_a_manifest_that_would_be_read_otherwise() -> None:
    entries = [{"key": "a", "title": "A ", "parent": None, "origin": "a.md"}]
    manifest = {"format": BUNDLE_FORMAT, "source": {"kind": "obsidian", "root_label": LABEL}}
    with pytest.raises(obsidian.ObsidianError, match="would not be read as written"):
        obsidian._check_round_trip(entries, {**manifest, "pages": entries})


def test_empty_folders_in_a_chain_are_folded_into_the_one_below(tmp_path: Path) -> None:
    notes = {"Projects/Old/2024/q1/note.md": "n\n", "Projects/keep.md": "k\n", "Solo/a/b.md": "x\n"}
    converted = obsidian.convert(obsidian.read_vault(write_vault(tmp_path / "v", notes)), LABEL)
    pages = {page.key: page for page in parse_manifest(converted.manifest).pages}
    assert "Projects/Old" not in pages and "Projects/Old/2024" not in pages
    q1 = pages["Projects/Old/2024/q1"]
    assert (q1.title, q1.parent) == ("Old / 2024 / q1", "Projects")
    assert pages["Projects/Old/2024/q1/note"].parent == "Projects/Old/2024/q1"
    assert pages["Solo"].parent == "index"  # an area is never folded
    assert converted.report.folded == ["Projects/Old", "Projects/Old/2024"]


def test_a_tree_still_too_deep_is_reported(tmp_path: Path) -> None:
    folders = ["A/b", "A/b/c", "A/b/c/d", "A/b/c/d/e", "A/b/c/d/e/f"]
    vault = write_vault(tmp_path / "v", {f"{folder}/n.md": "n\n" for folder in folders})
    converted = obsidian.convert(obsidian.read_vault(vault), LABEL)
    assert converted.report.folded == []
    assert converted.report.deepest == 8
    assert converted.report.too_deep == ["A/b/c/d/e/f", "A/b/c/d/e/f/n", "A/b/c/d/e/n"]
    report = "\n".join(obsidian.convert_lines(vault, tmp_path / "out", converted))
    assert "  deepest level: 8 (limit 6)\n  over the limit: 3" in report


def test_related_links_written_without_quotes_are_links(tmp_path: Path) -> None:
    notes = {
        "a.md": "---\nrelated: [[bom]], [[Glossary|g, h]]\n---\nA\n",
        "bom.md": "b\n",
        "Reference/Glossary.md": "g\n",
    }
    converted = obsidian.convert(obsidian.read_vault(write_vault(tmp_path / "v", notes)), LABEL)
    assert converted.bodies["a"].endswith(
        "- related: [bom](atrium-import:bom), [g, h](atrium-import:Reference/Glossary)\n"
    )


def test_markdown_links_to_notes_are_converted_in_the_bundle(tmp_path: Path) -> None:
    notes = {
        "Projects/a.md": "[p](plan.md) · [s](sub/deep.md#Top) · [u](https://example.com/x.md)\n",
        "Projects/plan.md": "p\n",
        "Projects/sub/deep.md": "d\n",
    }
    converted = obsidian.convert(obsidian.read_vault(write_vault(tmp_path / "v", notes)), LABEL)
    assert converted.bodies["Projects/a"] == (
        "[p](atrium-import:Projects/plan) · [s](atrium-import:Projects/sub/deep#Top) · "
        "[u](https://example.com/x.md)\n"
    )
    assert (converted.report.links.markdown, converted.report.links.markdown_resolved) == (2, 2)


def test_an_out_folder_that_is_a_broken_link_is_refused(
    tmp_path: Path, vault: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    out.symlink_to(tmp_path / "missing", target_is_directory=True)
    args = ["--data", str(tmp_path / "data"), "import", "convert", "--from", "obsidian", str(vault)]
    assert cli.main([*args, "--out", str(out)]) == 1
    assert (
        capsys.readouterr()
        .err.strip()
        .endswith("is a link — give the folder itself (a new or empty one)")
    )
    assert not (tmp_path / "missing").exists()


# --- end to end with apply (#82) ---


def live_pages(data: Path) -> dict[str, int]:
    """Every page's title and whether it is retracted."""
    assembled = assemble(DataFolder(data))
    try:
        rows = assembled.service.conn.execute("SELECT title, retracted FROM pages").fetchall()
        return {str(title): int(retracted) for title, retracted in rows}
    finally:
        assembled.service.conn.close()


def undo(data: Path, seq: int) -> None:
    assembled = assemble(DataFolder(data))
    try:
        undo_cmd = Command(uuid4().hex, "commit.undo", "P-1", Via.WEB, args={"seq": seq})
        assembled.service.apply(undo_cmd)
    finally:
        assembled.service.conn.close()


def test_survey_convert_todo_plan_apply_and_undo_end_to_end(
    tmp_path: Path, vault: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    before = snapshot(vault)

    def run(*args: str) -> int:
        return cli.main(["--data", str(data), *args])

    assert run("init") == 0
    assert run("import", "survey", "--from", "obsidian", str(vault)) == 0
    batch = data / "imports" / "sample"
    assert run("import", "convert", "--from", "obsidian", str(vault), "--out", str(batch)) == 0
    capsys.readouterr()
    # the user's AI reads the fill list and writes the recommendation; the page holding a
    # sensitive value is skipped — applying would refuse the bundle otherwise
    assert run("import", "todo", "sample") == 0
    listed = json.loads(capsys.readouterr().out)["pages"]
    secret_page = "Projects/Beta/notes"
    entries: list[dict[str, object]] = [
        {"key": page["key"], "kind": "note", "summary": f"Sample page {number}."}
        for number, page in enumerate(listed)
        if page["key"] != secret_page
    ]
    entries.append({"key": secret_page, "skip": True})
    recommendation = tmp_path / "recommendation.json"
    recommendation.write_text(
        json.dumps({"format": RECOMMENDATION_FORMAT, "pages": {"map": entries}}), encoding="utf-8"
    )
    chosen = ("--recommendation", str(recommendation))
    assert run("import", "todo", "sample", *chosen) == 0
    assert json.loads(capsys.readouterr().out)["pages"] == []  # nothing left to fill
    assert run("import", "plan", "sample", *chosen) == 0
    report = capsys.readouterr().out
    assert "  create: 19" in report and "sensitive values\n  pages: 0" in report
    assert run("import", "apply", "sample", *chosen, "--yes") == 0
    applied = re.search(r"imported: commit #(\d+) — (\d+) created", capsys.readouterr().out)
    assert applied is not None and int(applied[2]) >= 19  # the big page adds its parts
    pages = live_pages(data)
    assert pages["Sample Wiki"] == 0 and pages["Alpha: the plan"] == 0
    undo(data, int(applied[1]))
    after = live_pages(data)
    assert after.keys() == pages.keys()
    assert {title for title, retracted in after.items() if not retracted} == set()  # all retracted
    assert snapshot(vault) == before  # the vault was never written


# --- W-n / T-n text from the source (#101) ---

TAX_NOTE = "Form W-2 and W-9\n"
# Enough pages that W-2 and W-9 exist once applied — a mention needs its target.
TAX_VAULT = {
    "index.md": "Synthetic root\n",
    **{f"Notes/n{number}.md": f"note {number}\n" for number in range(1, 9)},
    "Taxes/forms.md": TAX_NOTE,
}
TAX_BATCH = "tax"
REFERENCE_PATHS = {"W": "/pages", "T": "/tasks"}


def import_tax_vault(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], *flags: str
) -> tuple[Path, str, str]:
    """Convert (with `flags`), plan and apply the synthetic tax vault — (data folder, the convert
    report, the plan report)."""
    data = tmp_path / "data"
    vault = write_vault(tmp_path / "vault", TAX_VAULT)
    batch = data / "imports" / TAX_BATCH

    def run(*args: str) -> str:
        assert cli.main(["--data", str(data), *args]) == 0
        return capsys.readouterr().out

    run("init")
    converted = run(
        "import", "convert", "--from", "obsidian", str(vault), "--out", str(batch), *flags
    )
    plan = run("import", "plan", TAX_BATCH)
    assert "imported: commit #" in run("import", "apply", TAX_BATCH, "--yes")
    return data, converted, plan


def forms_page(data: Path) -> tuple[str, set[str]]:
    """The applied forms note: its body and its live mentions."""
    assembled = assemble(DataFolder(data))
    try:
        conn = assembled.service.conn
        row = conn.execute("SELECT id, body FROM pages WHERE body LIKE 'Form W%'").fetchone()
        return str(row[1]), relations.live_targets(conn, str(row[0]), "mentions")
    finally:
        assembled.service.conn.close()


def test_source_text_that_looks_like_an_id_imports_as_plain_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data, converted, plan = import_tax_vault(tmp_path, capsys)
    assert "W-n / T-n text escaped: 2 in 1 page(s)" in converted
    assert "  0 page(s), 0 reference(s)" in plan and "  escaped: 2 in 1 page(s)" in plan
    assert body(data / "imports" / TAX_BATCH, "Taxes/forms") == "Form W\\-2 and W\\-9\n"
    text, mentions = forms_page(data)
    assert mentions == set()  # not the unrelated W-2 and W-9 of this Atrium
    assert render(text, REFERENCE_PATHS) == "<p>Form W-2 and W-9</p>"


def test_keep_ids_leaves_the_ids_a_vault_means_as_references(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data, converted, plan = import_tax_vault(tmp_path, capsys, "--keep-ids")
    assert "W-n / T-n text kept as references: 2 in 1 page(s)" in converted
    assert "  1 page(s), 2 reference(s)" in plan and "  escaped: 0 in 0 page(s)" in plan
    assert body(data / "imports" / TAX_BATCH, "Taxes/forms") == TAX_NOTE
    text, mentions = forms_page(data)
    assert mentions == {"W-2", "W-9"}
    shown = render(text, REFERENCE_PATHS)
    assert 'href="/pages/W-2"' in shown and 'href="/pages/W-9"' in shown


def test_a_link_to_a_note_named_like_an_id_is_not_counted_as_id_text(tmp_path: Path) -> None:
    notes = {"Taxes/W-2 form.md": "the form\n", "Taxes/summary.md": "see [[W-2 form]]\n"}
    converted = obsidian.convert(obsidian.read_vault(write_vault(tmp_path / "v", notes)), LABEL)
    linked = converted.bodies["Taxes/summary"]
    assert linked == "see [W-2 form](atrium-import:Taxes/W-2%20form)\n"  # the link is kept
    assert converted.report.ids == 0
    plan = build_plan(parse_manifest(converted.manifest), converted.bodies)
    assert plan.reference_count == 0  # applied, the link names the new page, not W-2


# --- a link written with the vault's name in front (#110) ---

VAULT_NAME = "My Vault"
VAULT_LABEL = "My-Vault"  # the root label made from the vault's name
FOLDER_KEY = "works/area/b c"  # `works/area` holds no note and is folded into it
FOLDER_TITLE = "area / b c"
FOLDER_LINK = "atrium-import:works/area/b%20c"
PREFIXED_VAULT = {
    "index.md": (
        f"Synthetic root. [[{VAULT_NAME}/{FOLDER_KEY}/overview|prefixed]] · "
        f"[[{FOLDER_KEY}/overview|plain]]\n"
    ),
    "overview.md": "The root overview. Back to [[overview]].\n",
    f"{FOLDER_KEY}/overview.md": "Synthetic folder body.\n",
    f"{FOLDER_KEY}/plan.md": "A plan.\n",
    "works/other/overview.md": "Another folder.\n",
}


def test_a_link_with_the_vault_name_finds_the_folder_page_not_the_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    vault = write_vault(tmp_path / VAULT_NAME, PREFIXED_VAULT)
    data, out = tmp_path / "data", tmp_path / "data" / "imports" / "prefixed"
    convert = ["--data", str(data), "import", "convert", "--from", "obsidian", str(vault)]
    assert cli.main(["--data", str(data), "init"]) == 0
    assert cli.main([*convert, "--out", str(out)]) == 0
    report = capsys.readouterr().out
    assert body(out, "index") == (
        f"Synthetic root. [prefixed]({FOLDER_LINK}) · [plain]({FOLDER_LINK})\n\n"
        "The root overview. Back to [overview](atrium-import:index).\n"
    )
    assert body(out, FOLDER_KEY) == "Synthetic folder body.\n"
    # the root overview is part of the root page — its `[[overview]]` is the one self-link
    listed = "  to the page they are in: 1  (converted — check them)\n    index → overview\n"
    assert listed in report
    assert cli.main(["--data", str(data), "import", "plan", "prefixed"]) == 0
    plan = capsys.readouterr().out
    assert "  to the page they are in: 1  (linked — check them)\n    index → index\n" in plan


def page_by_title(data: Path, title: str) -> tuple[str, str]:
    """(id, body) of the live page titled `title`."""
    assembled = assemble(DataFolder(data))
    try:
        query = "SELECT id, body FROM pages WHERE title = ? AND retracted = 0"
        row = assembled.service.conn.execute(query, (title,)).fetchone()
        return str(row[0]), str(row[1])
    finally:
        assembled.service.conn.close()


def test_reconverting_updates_a_wrong_link_on_a_page_not_edited_in_atrium(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "data"
    vault = write_vault(tmp_path / VAULT_NAME, PREFIXED_VAULT)

    def run(*args: str) -> str:
        assert cli.main(["--data", str(data), *args]) == 0
        return capsys.readouterr().out

    def convert(batch: str) -> Path:
        out = data / "imports" / batch
        run("import", "convert", "--from", "obsidian", str(vault), "--out", str(out))
        return out

    run("init")
    first = convert("first")
    # what the converter wrote before #110: the prefixed link named the root page itself
    good, bad = f"[prefixed]({FOLDER_LINK})", "[prefixed](atrium-import:index)"
    (first / "pages" / "index.md").write_text(body(first, "index").replace(good, bad), "utf-8")
    run("import", "apply", "first", "--yes")
    root_id, root_body = page_by_title(data, VAULT_LABEL)
    folder_id, _ = page_by_title(data, FOLDER_TITLE)
    assert f"[prefixed](/pages/{root_id})" in root_body

    convert("second")  # the same vault, converted again by the fixed converter
    assert f"  update: 1\n    index → {root_id}\n" in run("import", "plan", "second")
    run("import", "apply", "second", "--yes")
    _, root_body = page_by_title(data, VAULT_LABEL)
    assert f"[prefixed](/pages/{folder_id})" in root_body
    assert f"[plain](/pages/{folder_id})" in root_body
