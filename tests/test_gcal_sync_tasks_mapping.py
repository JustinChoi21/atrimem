"""The Google Tasks sync's pure rules (ADR-025 ④ · REQ-034): the upward filter, titles, notes and
the field merge."""

from datetime import UTC, date, datetime, timedelta

import pytest

from integrations.gcal_sync.google_tasks import GTask
from integrations.gcal_sync.model import TaskValues, TaskView
from integrations.gcal_sync.tasks_mapping import (
    CLIPPED,
    DESCRIPTION_OUT,
    clip,
    goes_up,
    google_values,
    gtask_title,
    merge_task,
    notes_out,
    notes_text,
    read_title,
)

NOW = datetime(2026, 12, 14, 9, tzinfo=UTC)
OWNER = "P-1"
URL = "https://atrium.example.com/tasks/T-7"
BASE = TaskValues("Plan", "p2", date(2026, 12, 20), False, "Notes", "Work")


def task(**more: object) -> TaskView:
    fields: dict[str, object] = {
        "id": "T-7",
        "ver": 1,
        "title": "Plan",
        "status": "ready",
        "priority": "p2",
        "assignee": OWNER,
        "due": None,
        "updated_at": NOW,
    }
    return TaskView(**(fields | more))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("more", "paired", "up"),
    [
        ({}, False, True),
        ({"assignee": None}, False, False),
        ({"assignee": "P-2"}, False, False),
        ({"status": "done"}, False, False),
        ({"sensitive": True}, False, False),
        ({"retracted": True}, False, False),
        ({"title": "[To:Agent] a message"}, False, False),
        ({"assignee": None}, True, False),
        ({"status": "done"}, True, True),
        ({"assignee": "P-2"}, True, False),
        ({"sensitive": True}, True, False),
    ],
)
def test_which_tasks_go_up(more: dict[str, object], paired: bool, up: bool) -> None:
    assert goes_up(task(**more), OWNER, paired) is up


def test_a_task_made_in_google_stays_up_while_nobody_holds_it() -> None:
    assert goes_up(task(assignee=None), OWNER, paired=True, from_google=True)
    assert not goes_up(task(assignee="P-2"), OWNER, paired=True, from_google=True)


def test_the_priority_rides_in_the_title_and_p2_has_no_prefix() -> None:
    assert gtask_title("Plan", "p1") == "[p1] Plan"
    assert gtask_title("Plan", "p2") == "Plan"
    assert gtask_title("Plan", "p3") == "[p3] Plan"
    assert read_title("[P3]  Plan ") == ("Plan", "p3")
    assert read_title("Plan") == ("Plan", "p2")


def test_notes_carry_a_last_line_that_reading_drops() -> None:
    notes = notes_out("Bring photos", "T-7", URL)
    assert notes == f"Bring photos\n\n— Atrium T-7 {URL}"
    assert notes_text(notes) == "Bring photos"
    assert notes_text(notes_out("", "T-7", URL)) == ""
    assert notes_text("Written in Google") == "Written in Google"


def test_a_long_description_goes_out_clipped_and_marked() -> None:
    long = "a" * (DESCRIPTION_OUT + 1)
    assert clip(long).endswith(CLIPPED) and clip(long).startswith("a" * DESCRIPTION_OUT)
    assert clip("short") == "short"


def test_google_notes_that_are_the_clipped_description_mean_no_change() -> None:
    long = "a" * (DESCRIPTION_OUT + 10)
    synced = TaskValues("Plan", "p2", None, False, long, "Work")
    same = GTask("g1", "l1", "Plan", NOW, notes=notes_out(long, "T-7", URL))
    assert google_values(same, "Work", synced).values.description == long
    edited = GTask("g1", "l1", "Plan", NOW, notes="cut short")
    side = google_values(edited, "Work", synced)
    assert side.values.description == long and side.lost == "cut short"


def test_merge_takes_each_sides_own_change() -> None:
    google = TaskValues("Plan B", "p2", date(2026, 12, 20), True, "Notes", "Work")
    atrium = TaskValues("Plan", "p1", date(2026, 12, 21), False, "Notes", "Home")
    result = merge_task(BASE, google, atrium, NOW, NOW)
    assert result.values == TaskValues("Plan B", "p1", date(2026, 12, 21), True, "Notes", "Home")
    assert set(result.to_atrium) == {"title", "done"}
    assert set(result.to_google) == {"priority", "due", "list"}
    assert result.notes == ()


def test_on_a_clash_the_later_change_wins_and_the_other_is_a_note() -> None:
    google = TaskValues("From Google", "p2", BASE.due, False, "Notes", "Work")
    atrium = TaskValues("From Atrium", "p2", BASE.due, False, "Notes", "Work")
    later = merge_task(BASE, google, atrium, NOW + timedelta(minutes=1), NOW)
    assert later.values.title == "From Google"
    (note,) = later.notes
    assert '"From Atrium"' in note and "later Google Tasks change" in note
    tie = merge_task(BASE, google, atrium, NOW, NOW)
    assert tie.values.title == "From Atrium"  # a tie goes to Atrium
