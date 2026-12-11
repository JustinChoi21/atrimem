"""`atrium index` on a synthetic data folder (#94) — reads only, unless `--write` saves each changed
area index as one revision by the acting admin over `system`. Every page here is made up."""

import hashlib
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from test_mcp_tools import BASE_URL, _text

import atrium.cli.main as cli
from atrium.app.mcp.longtext import LINK_LIMIT
from atrium.app.mcp.tools import Caller, McpTools
from atrium.app.wiring import Assembled, assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import AiConnection, Command, JsonValue, TokenScope, Via

pytestmark = pytest.mark.integration
ADMIN = "P-1"


@pytest.fixture
def data(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    assert cli.main(["--data", str(folder), "init"]) == 0
    return folder


@pytest.fixture
def opened(data: Path) -> Iterator[Assembled]:
    assembled = assemble(DataFolder(data))
    try:
        yield assembled
    finally:
        assembled.service.conn.close()


def apply(assembled: Assembled, action: str, target: str | None = None, **args: JsonValue) -> int:
    command = Command(uuid4().hex, action, ADMIN, Via.WEB, target=target, args=args)
    seq = assembled.service.apply(command).seq
    assert seq is not None
    return seq


def new_page(
    assembled: Assembled, title: str, parent: str | None = None, summary: str | None = "Sample"
) -> str:
    fields: dict[str, JsonValue] = {"title": title, "body": "", "kind": "note"}
    if parent is not None:
        fields["parent"] = parent
    if summary is not None:
        fields["summary"] = summary
    command = Command(uuid4().hex, "page.create", ADMIN, Via.WEB, args=fields)
    return assembled.service.apply(command).target


def configure(data: Path, *areas: tuple[str, str]) -> None:
    config = data / "config" / "atrium.toml"
    listed = ", ".join(f'{{ parent = "{p}", page = "{w}" }}' for p, w in areas)
    text = config.read_text(encoding="utf-8")
    assert text.count("\nareas = []") == 1  # the example config's empty [index] areas
    config.write_text(text.replace("\nareas = []", f"\nareas = [{listed}]"), encoding="utf-8")


def area(assembled: Assembled) -> tuple[str, str]:
    """(area, index page): a sample area with a child, a grandchild, a retracted child and a child
    without a summary; the index page sits in the area too."""
    top = new_page(assembled, "Sample area")
    index = new_page(assembled, "Sample area index", parent=top)
    guide = new_page(assembled, "Guide", parent=top, summary="Read when starting")
    new_page(assembled, "Guide details", parent=guide)
    new_page(assembled, "Loose notes", parent=top, summary=None)
    gone = new_page(assembled, "Old draft", parent=top)
    apply(assembled, "page.retract", target=gone, reason="Duplicate")
    return top, index


def scalar(assembled: Assembled, sql: str, *params: object) -> object:
    return assembled.service.conn.execute(sql, params).fetchone()[0]


def digest(folder: Path) -> str:
    files = sorted(folder.glob("atrium.sqlite*"))
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()


def run(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), "index", *args])


def body(data: Path, page_id: str) -> str:
    assembled = assemble(DataFolder(data))
    try:
        return str(scalar(assembled, "SELECT body FROM pages WHERE id = ?", page_id))
    finally:
        assembled.service.conn.close()


def test_without_write_it_prints_the_index_and_writes_nothing(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    top, index = area(opened)
    configure(data, (top, index))
    commits = scalar(opened, "SELECT count(*) FROM commits")
    before = digest(data)
    capsys.readouterr()
    assert run(data) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith(f"{index} (index of {top}): 3 page(s), 1 without a summary, ")
    assert "— would change" in out and "- [Loose notes](/pages/W-5) · note · (요약 없음)" in out
    assert "Old draft" not in out and f"/pages/{index})" not in out
    assert scalar(opened, "SELECT count(*) FROM commits") == commits
    assert digest(data) == before


def test_write_twice_saves_once_as_a_system_commit_that_undo_takes_back(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assembled = assemble(DataFolder(data))
    try:
        top, index = area(assembled)
    finally:
        assembled.service.conn.close()
    configure(data, (top, index))
    assert run(data, "--write") == cli.EXIT_OK
    assert f"— saved as {index}.r2 (commit #" in capsys.readouterr().out
    written = body(data, index)
    assert written.startswith("**요약:** [Sample area]") and "[Guide](/pages/W-3)" in written

    assert run(data, "--write", "--by", ADMIN) == cli.EXIT_OK  # same tree: no commit
    assert capsys.readouterr().out.rstrip().endswith("— unchanged")
    assembled = assemble(DataFolder(data))
    try:
        rows = assembled.service.conn.execute(
            "SELECT actor, via FROM commits WHERE action = 'page.revise'"
        ).fetchall()
        assert [tuple(row) for row in rows] == [(ADMIN, "system")]
        new_page(assembled, "Another guide", parent=top)
    finally:
        assembled.service.conn.close()

    assert run(data, "--write") == cli.EXIT_OK  # the tree changed: one more revision
    assert f"saved as {index}.r3" in capsys.readouterr().out
    assembled = assemble(DataFolder(data))
    try:
        latest = scalar(assembled, "SELECT max(seq) FROM commits WHERE action = 'page.revise'")
        assert isinstance(latest, int)
        apply(assembled, "commit.undo", seq=latest)
    finally:
        assembled.service.conn.close()
    assert body(data, index) == written  # undone back to the first index


def test_index_links_are_mentions_and_get_keeps_within_its_link_cap(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    top = new_page(opened, "Big area")
    index = new_page(opened, "Big area index")
    children = [new_page(opened, f"Child {n:03}", parent=top) for n in range(LINK_LIMIT + 5)]
    configure(data, (top, index))
    assert run(data, "--write") == cli.EXIT_OK
    mentioned = opened.service.conn.execute(
        "SELECT to_id FROM links WHERE from_id = ? AND rel = 'mentions' AND removed_seq IS NULL",
        (index,),
    ).fetchall()
    assert {row[0] for row in mentioned} == {top, *children}
    tools = McpTools(opened.service, BASE_URL, _text)
    found = tools.call(
        "get",
        {"type": "page", "id": index, "include_links": True},
        Caller(ADMIN, "test", TokenScope.READ, AiConnection("pat-1", True)),
    )
    assert not found.error, found.data
    links = found.data["links"]
    assert isinstance(links, list) and len(links) == LINK_LIMIT
    assert (found.data["links_total"], found.data["links_truncated"]) == (LINK_LIMIT + 6, True)


@pytest.mark.parametrize("broken", ["parent", "page"])
def test_a_missing_or_retracted_page_stops_every_write(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str], broken: str
) -> None:
    top, index = area(opened)
    other_top, other_index = new_page(opened, "Second area"), new_page(opened, "Second index")
    gone = other_top if broken == "parent" else other_index
    apply(opened, "page.retract", target=gone, reason="Duplicate")
    configure(data, (top, index), (other_top, other_index), ("W-404", index.replace("-", "-9")))
    commits = scalar(opened, "SELECT count(*) FROM commits")
    capsys.readouterr()
    assert run(data, "--write") == cli.EXIT_FAILED
    err = capsys.readouterr().err
    assert f"[index] areas: {broken} {gone} is retracted" in err
    assert "[index] areas: parent W-404 is not a page" in err
    assert scalar(opened, "SELECT count(*) FROM commits") == commits


def test_a_config_without_areas_has_nothing_to_do(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert run(data, "--write") == cli.EXIT_OK
    assert capsys.readouterr().out.startswith("no areas: add [index] areas")


def test_a_bad_area_in_the_config_is_reported(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    configure(data, ("W-1", "W-1"))
    capsys.readouterr()
    assert run(data) == cli.EXIT_FAILED
    assert "index.areas[0].page: is the area's own parent page W-1" in capsys.readouterr().err


def hand_written(assembled: Assembled, title: str) -> str:
    command = Command(
        uuid4().hex,
        "page.create",
        ADMIN,
        Via.WEB,
        args={"title": title, "body": "**요약:** written by hand\n\nNotes.\n", "kind": "guide"},
    )
    return assembled.service.apply(command).target


def test_a_config_typo_pointing_at_a_hand_written_page_writes_nothing(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    top, index = area(opened)
    guide = hand_written(opened, "Hand-written guide")
    configure(data, (top, index), (top, guide))  # the second area meant another page
    commits = scalar(opened, "SELECT count(*) FROM commits")
    capsys.readouterr()
    assert run(data, "--write") == cli.EXIT_FAILED
    err = capsys.readouterr().err
    assert f"{guide} holds a page people wrote, not an index" in err
    assert f"--adopt {guide}" in err
    assert scalar(opened, "SELECT count(*) FROM commits") == commits  # the good area waits too
    assert body(data, guide) == "**요약:** written by hand\n\nNotes.\n"
    assert run(data) == cli.EXIT_FAILED  # the report says so as well
    out = capsys.readouterr().out
    assert f"{guide} (index of {top})" in out and "refused: a page people wrote" in out


def test_adopt_replaces_one_hand_written_page_once(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    top, _ = area(opened)
    guide = hand_written(opened, "Becomes the index")
    configure(data, (top, guide))
    assert run(data, "--write", "--adopt", guide) == cli.EXIT_OK
    assert f"saved as {guide}.r2" in capsys.readouterr().out
    assert body(data, guide).startswith("**요약:** [Sample area]")
    assert run(data, "--write") == cli.EXIT_OK  # an index now: no --adopt needed
    assert capsys.readouterr().out.rstrip().endswith("— unchanged")


def test_adopt_names_only_a_configured_index_page(
    data: Path, opened: Assembled, capsys: pytest.CaptureFixture[str]
) -> None:
    top, index = area(opened)
    configure(data, (top, index))
    capsys.readouterr()
    assert run(data, "--write", "--adopt", top) == cli.EXIT_FAILED
    assert f"--adopt {top} is not an index page in [index] areas" in capsys.readouterr().err
