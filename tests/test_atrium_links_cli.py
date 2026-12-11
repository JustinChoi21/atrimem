"""`atrium links backfill-mentions` on a synthetic data folder (#66) — one `system` commit by the
acting admin the first time, nothing the second. Every page here is made up."""

from pathlib import Path
from uuid import uuid4

import pytest

import atrium.cli.main as cli
from atrium.app.wiring import assemble
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, Via

pytestmark = pytest.mark.integration
ADMIN = "P-1"


@pytest.fixture
def data(tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    assert cli.main(["--data", str(folder), "init"]) == 0
    return folder


def _write_pages(data: Path) -> None:
    """W-1 names W-2 before W-2 exists — its mention waits for the backfill."""
    assembled = assemble(DataFolder(data))
    try:
        for title, body in (("Earlier", "See W-2."), ("Later", "")):
            fields = {"title": title, "body": body}
            command = Command(uuid4().hex, "page.create", ADMIN, Via.WEB, args=fields)
            assembled.service.apply(command)
    finally:
        assembled.service.conn.close()


def _rows(data: Path, sql: str) -> list[tuple[object, ...]]:
    assembled = assemble(DataFolder(data))
    try:
        return [tuple(row) for row in assembled.service.conn.execute(sql)]
    finally:
        assembled.service.conn.close()


def test_backfill_fills_once_as_a_system_commit_and_the_second_run_changes_nothing(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_pages(data)
    assert cli.main(["--data", str(data), "links", "backfill-mentions"]) == 0
    first = capsys.readouterr().out
    assert "filled the mentions of 1 page(s): 1 added, 0 removed" in first
    links = "SELECT from_id, rel, to_id FROM links WHERE removed_seq IS NULL"
    assert _rows(data, links) == [("W-1", "mentions", "W-2")]
    commits = "SELECT actor, via, action FROM commits WHERE action = 'page.fill_mentions'"
    assert _rows(data, commits) == [(ADMIN, "system", "page.fill_mentions")]

    assert cli.main(["--data", str(data), "links", "backfill-mentions", "--by", ADMIN]) == 0
    assert "nothing to fill" in capsys.readouterr().out
    assert _rows(data, links) == [("W-1", "mentions", "W-2")]
    assert len(_rows(data, commits)) == 1


def test_backfill_refuses_an_acting_person_who_is_not_an_admin(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--data", str(data), "links", "backfill-mentions", "--by", "P-99"]) == 1
    assert "is not an active admin" in capsys.readouterr().err
