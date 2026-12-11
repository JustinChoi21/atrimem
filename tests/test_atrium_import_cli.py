"""`atrium import plan` on a synthetic data folder and bundle (#81 · ADR-019 · REQ-109).

The plan opens the database read-only: no commit, no byte changes. Every page here is made up
(REQ-001) — no real wiki is read. Pages an earlier import left are made the way applying (#82)
will: through the write function with the importer's client and an `import:` external reference.
"""

import hashlib
import json
import unicodedata
from pathlib import Path
from uuid import uuid4

import pytest

import atrium.cli.imports as imports
import atrium.cli.main as cli
from atrium.app.wiring import assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, JsonValue, Via
from atrium.core.domain.import_bundle import (
    BUNDLE_FORMAT,
    IMPORT_CLIENT,
    MANIFEST_NAME,
    RECOMMENDATION_FORMAT,
    body_path,
    import_ref_id,
)

pytestmark = pytest.mark.integration
ADMIN = "P-1"
ROOT = "sample-wiki"
SECRET = "s" + "k-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
PAGES = {
    "Home": "Start here. See [Clients](atrium-import:Clients).\n- [ ] call Example Co\n",
    "Clients": "Index: [Example Co](atrium-import:Example%20Co) · [gone](atrium-import:Gone).\n",
    "Clients/Example Co": f"Sample client. Old key {SECRET}\n",
    "Scratch": "temporary\n",
}
PARENTS = {"Clients": "Home", "Clients/Example Co": "Clients"}


@pytest.fixture
def data(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    assert cli.main(["--data", str(folder), "init"]) == 0
    return folder


def write_bundle(root: Path, pages: dict[str, str] = PAGES) -> Path:
    entries = [
        {
            "key": key,
            "title": key.rsplit("/", 1)[-1],
            "origin": f"{key}.md",
            "parent": PARENTS.get(key),
        }
        for key in pages
    ]
    manifest = {
        "format": BUNDLE_FORMAT,
        "source": {"kind": "markdown", "root_label": ROOT},
        "pages": entries,
    }
    for key, body in pages.items():
        path = root / body_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    (root / MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    return root


def digest(folder: Path) -> str:
    """The database and its write-ahead log — what holds data. A read-only open may create an empty
    log and the shared-memory index (`-shm`) beside a closed database; neither holds data."""
    files = sorted(p for p in folder.glob("atrium.sqlite*") if not p.name.endswith("-shm"))
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()


def commits(data: Path) -> int:
    assembled = assemble(DataFolder(data))
    try:
        return int(assembled.service.conn.execute("SELECT count(*) FROM commits").fetchone()[0])
    finally:
        assembled.service.conn.close()


def apply(
    data: Path,
    action: str,
    via: Via,
    client: str | None,
    target: str | None = None,
    **args: JsonValue,
) -> str:
    assembled = assemble(DataFolder(data))
    command = Command(uuid4().hex, action, ADMIN, via, client=client, target=target, args=args)
    try:
        return assembled.service.apply(command).target
    finally:
        assembled.service.conn.close()


def imported(data: Path, key: str, body: str) -> str:
    """A page as an earlier import would have left it."""
    page = apply(
        data, "page.create", Via.CLI, IMPORT_CLIENT, title=key.rsplit("/", 1)[-1], body=body
    )
    ref = import_ref_id(ROOT, f"{key}.md")
    apply(data, "external_ref.add", Via.CLI, IMPORT_CLIENT, object=page, ext_id=ref)
    return page


def run(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), "import", "plan", *args])


def test_plan_reports_and_writes_nothing(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    count = commits(data)
    before = digest(data)
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith(f"import plan: {ROOT} (markdown) — 4 page(s)")
    assert "nothing was written" in out.splitlines()[0]
    assert "  create: 4" in out and "  resolved: 2" in out
    assert "  broken: 1  (become plain text)\n    Clients → Gone" in out
    assert "    Clients/Example Co: secret_token" in out
    assert SECRET not in out
    assert "  open: 1 · done: 0" in out and "deepest level: 3 (limit 6)" in out
    assert digest(data) == before
    assert commits(data) == count


def test_a_batch_name_is_looked_up_under_imports(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_bundle(DataFolder(data).imports_dir / "batch-1")
    assert run(data, "batch-1") == cli.EXIT_OK
    assert "batch-1" in capsys.readouterr().out
    assert run(data, "batch-2") == cli.EXIT_FAILED
    assert "no bundle at batch-2" in capsys.readouterr().err


def test_an_earlier_import_is_matched_by_its_reference(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    same = imported(data, "Scratch", "temporary\n")
    edited = imported(data, "Home", "Start here.\n")
    apply(data, "page.update", Via.WEB, None, target=edited, body="Edited in Atrium.\n")
    dropped = imported(data, "Old", "no longer in the source\n")
    count = commits(data)
    capsys.readouterr()
    assert run(data, str(write_bundle(tmp_path / "bundle"))) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "  create: 2" in out
    assert f"  unchanged: 1\n    Scratch → {same}" in out
    assert f"  changed in Atrium: 1  (skipped — Atrium's edit is kept)\n    Home → {edited}" in out
    assert f"  in Atrium but not in the bundle: 1  (left as they are)\n    {dropped}" in out
    assert commits(data) == count


def test_a_recommendation_shapes_the_plan(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    rec = tmp_path / "rec.json"
    rec.write_text(
        json.dumps(
            {
                "format": RECOMMENDATION_FORMAT,
                "types": {"enable": ["task"]},
                "pages": {"map": [{"key": "Scratch", "skip": True}]},
            }
        ),
        encoding="utf-8",
    )
    capsys.readouterr()
    assert run(data, str(bundle), "--recommendation", str(rec)) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "  create: 3" in out and "  skipped by the recommendation: 1\n    Scratch" in out
    assert "  types.enable: task · sidebar: 0 item(s)" in out


def test_an_invalid_bundle_lists_every_problem(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    (bundle / body_path("Scratch")).rename(tmp_path / "moved.md")
    manifest = json.loads((bundle / MANIFEST_NAME).read_text("utf-8"))
    manifest["pages"][0]["parent"] = "Clients/Example Co"
    (bundle / "extra").mkdir()
    (bundle / MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_FAILED
    err = capsys.readouterr().err
    assert "the manifest is not valid" in err and "pages Home.parent: cycle" in err
    manifest["pages"][0]["parent"] = None
    (bundle / MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    assert run(data, str(bundle)) == cli.EXIT_FAILED
    assert "pages Scratch: body_missing" in capsys.readouterr().err


def test_a_body_outside_the_bundle_is_refused(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    outside = tmp_path / "outside.md"
    outside.write_text("not part of the bundle", encoding="utf-8")
    target = bundle / body_path("Scratch")
    target.replace(tmp_path / "scratch-was.md")
    target.symlink_to(outside)
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_FAILED
    assert "pages Scratch: body_outside_bundle" in capsys.readouterr().err


def test_the_report_hides_sensitive_link_targets_and_escapes(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pages = {
        "Home": f"[k](atrium-import:{SECRET}) [p](atrium-import:password=Hunter2!) "
        "[e](atrium-import:%1b[2Jgone)\n",
        f"Keys/{SECRET}Z": "[x](atrium-import:Nowhere)\n",  # a key that holds a token
    }
    bundle = write_bundle(tmp_path / "bundle", pages)
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert SECRET not in out and "Hunter2" not in out and "\x1b" not in out
    assert "    Home → [redacted:secret_token]" in out
    assert "    Home → [redacted:password]" in out
    assert "    Home → ?[2Jgone" in out
    assert "    [redacted:secret_token] → Nowhere" in out


def test_the_report_lists_identity_numbers_under_sensitive_values(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pages = {
        "Home": "주민등록번호: 211231-4000000 · 여권번호 M00000000\n",
        "Scratch": "Order A12345678 on 2026-11-24, call 010-1234-5678\n",
    }
    bundle = write_bundle(tmp_path / "bundle", pages)
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "sensitive values\n  pages: 1  (kinds only" in out
    assert "    Home: passport_number, resident_registration_number\n" in out
    assert "4000000" not in out and "M00000000" not in out


def test_the_report_lists_credential_pairs_and_product_keys_under_sensitive_values(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pages = {
        "Work": "jdoe@example.com / abc****12! (jdoe)\nProduct ID: 00000-00000-00000-AA000\n",
        "Scratch": "아이디/비밀번호 확인 필요 · 2026/11/25 · src/app / tests\n",
    }
    bundle = write_bundle(tmp_path / "bundle", pages)
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "sensitive values\n  pages: 1  (kinds only" in out
    assert "    Work: credential_pair, product_key\n" in out
    assert "abc****12!" not in out and "AA000" not in out


def test_a_pages_folder_that_is_a_link_is_refused(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    elsewhere = write_bundle(tmp_path / "elsewhere")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / MANIFEST_NAME).write_bytes((elsewhere / MANIFEST_NAME).read_bytes())
    (bundle / "pages").symlink_to(elsewhere / "pages", target_is_directory=True)
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_FAILED
    assert "pages: outside_bundle" in capsys.readouterr().err


def test_bodies_are_found_whatever_normal_form_the_file_name_has(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = unicodedata.normalize("NFC", "회의록")
    bundle = write_bundle(tmp_path / "bundle", {"Home": "hi\n"})
    manifest = json.loads((bundle / MANIFEST_NAME).read_text("utf-8"))
    manifest["pages"].append({"key": key, "title": key, "origin": f"{key}.md"})
    (bundle / MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    decomposed = unicodedata.normalize("NFD", key)
    (bundle / "pages" / f"{decomposed}.md").write_text("notes\n", encoding="utf-8")
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "  create: 2" in out and "not in the manifest: 0" in out


def test_a_byte_order_mark_is_read_as_utf8(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    for path in (bundle / MANIFEST_NAME, bundle / body_path("Home")):
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_OK
    assert "  create: 4" in capsys.readouterr().out


def test_files_over_the_size_limit_are_reported_not_read(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    monkeypatch.setattr(imports, "BODY_FILE_MAX_BYTES", 20)
    capsys.readouterr()
    assert run(data, str(bundle)) == cli.EXIT_FAILED
    err = capsys.readouterr().err
    assert "pages Home: body_too_large" in err and "pages Scratch: body_too_large" not in err
    monkeypatch.setattr(imports, "JSON_FILE_MAX_BYTES", 100)
    assert run(data, str(bundle)) == cli.EXIT_FAILED
    assert "manifest.json: too_large" in capsys.readouterr().err


def test_a_batch_under_imports_comes_before_a_relative_path(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    write_bundle(DataFolder(data).imports_dir / "batch", {"Home": "hi\n"})
    write_bundle(tmp_path / "batch")
    monkeypatch.chdir(tmp_path)
    capsys.readouterr()
    assert run(data, "batch") == cli.EXIT_OK
    assert " — 1 page(s) in " in capsys.readouterr().out
    assert run(data, str(tmp_path / "batch")) == cli.EXIT_OK
    assert " — 4 page(s) in " in capsys.readouterr().out


# --- atrium import apply (#82) ---

CLEAN = {key: body for key, body in PAGES.items() if key != "Clients/Example Co"}


def run_apply(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), "import", "apply", *args])


def pages_by_title(data: Path) -> dict[str, tuple[str, int]]:
    assembled = assemble(DataFolder(data))
    try:
        rows = assembled.service.conn.execute("SELECT title, id, retracted FROM pages")
        return {str(t): (str(i), int(r)) for t, i, r in rows}
    finally:
        assembled.service.conn.close()


def test_apply_without_yes_is_a_dry_run(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = write_bundle(tmp_path / "bundle", CLEAN)
    before = digest(data)
    capsys.readouterr()
    assert run_apply(data, str(bundle)) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith(f"import apply: {ROOT} (markdown) — 3 page(s)")
    assert "  create: 3" in out and "dry run — nothing was written" in out
    assert "take a backup first (`atrium backup`)" in out
    assert digest(data) == before


def test_apply_with_yes_writes_one_commit_and_again_finds_nothing_to_do(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = write_bundle(tmp_path / "bundle", CLEAN)
    count = commits(data)
    capsys.readouterr()
    assert run_apply(data, str(bundle), "--yes") == cli.EXIT_OK
    out = capsys.readouterr().out
    assert f"imported: commit #{count + 1} — 3 created, 0 updated" in out
    assert "Undo it" in out
    assert commits(data) == count + 1
    assert set(pages_by_title(data)) == {"Home", "Clients", "Scratch"}
    assert run_apply(data, str(bundle), "--yes") == cli.EXIT_OK
    assert "nothing to import: no page to create or update" in capsys.readouterr().out
    assert commits(data) == count + 1


def test_apply_again_after_a_change_updates_the_same_pages(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_apply(data, str(write_bundle(tmp_path / "one", CLEAN)), "--yes") == cli.EXIT_OK
    ids = pages_by_title(data)
    changed = {**CLEAN, "Scratch": "temporary, rewritten\n"}
    capsys.readouterr()
    assert run_apply(data, str(write_bundle(tmp_path / "two", changed)), "--yes") == cli.EXIT_OK
    out = capsys.readouterr().out
    assert f"  update: 1\n    Scratch → {ids['Scratch'][0]}" in out
    assert "0 created, 1 updated" in out
    assert pages_by_title(data) == ids


def test_apply_refuses_a_bundle_with_a_sensitive_value_even_with_yes(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = write_bundle(tmp_path / "bundle")
    count = commits(data)
    capsys.readouterr()
    assert run_apply(data, str(bundle), "--yes") == cli.EXIT_FAILED
    out = capsys.readouterr().out
    assert "refused — fix these first (there is no override)" in out
    assert "    Clients/Example Co: secret_token" in out
    assert SECRET not in out
    assert commits(data) == count


def test_apply_names_an_invalid_bundle_problem(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = write_bundle(tmp_path / "bundle", CLEAN)
    (bundle / body_path("Scratch")).rename(tmp_path / "moved.md")
    capsys.readouterr()
    assert run_apply(data, str(bundle), "--yes") == cli.EXIT_FAILED
    assert "atrium import apply: " in capsys.readouterr().err
