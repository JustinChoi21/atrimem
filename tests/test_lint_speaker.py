"""The speaker check of `atrium lint` (#104) on synthetic pages: decision lines (top-level list
items) added since `since` that start with no configured marker — and no section without the
`[lint.speaker]` setting. The markers here are made up; the code ships none."""

from datetime import UTC, date, datetime

import pytest

from atrium.cli.lint import SpeakerScope, render
from atrium.core.config.loader import ConfigError, parse_config
from atrium.core.config.schema import SpeakerConfig
from atrium.core.domain.lint import (
    CHECK_KEYS,
    MAP,
    SPEAKER,
    LintInput,
    LintPage,
    SpeakerInput,
    SpeakerRule,
    added_lines,
    check_speaker,
    decision_lines,
    run_checks,
)

NOW = datetime(2026, 11, 24, 5, 0, tzinfo=UTC)
SINCE = date(2026, 11, 20)
MARKERS = ("Owner(", "Self-decided", "Proposal:")
RULE = SpeakerRule(MARKERS, title_prefixes=("[Decisions]",))
LOG = "W-7"
MINIMAL = {"company": {"name": "Example Co"}, "server": {"base_url": "http://localhost:8000"}}


def page(
    page_id: str, body: str, title: str = "[Decisions] Sample", kind: str | None = "log"
) -> LintPage:
    return LintPage(page_id, title, body, kind, "Sample", NOW, 1)


def rows(pages: list[LintPage], before: dict[str, str], rule: SpeakerRule = RULE) -> list[str]:
    found = check_speaker(pages, SpeakerInput(rule, SINCE, before))
    return [f"{f.page_id}: {f.value}" for f in found]


def test_only_the_unmarked_line_added_since_the_day_is_reported() -> None:
    before = "## 2026-11-18\n- Picked the blue theme\n"
    body = before + '## 2026-11-24\n- Owner(2026-11-24): "ship it"\n- Moved the launch to May\n'
    assert rows([page(LOG, body)], {LOG: before}) == [
        f'{LOG}: 1줄 · 첫 줄 "Moved the launch to May…"'
    ]


def test_a_page_with_no_revision_before_the_day_counts_every_line() -> None:
    body = "- Self-decided (reversible): renamed the tag\n- Dropped the old export\n- Kept it\n"
    assert rows([page(LOG, body)], {}) == [f'{LOG}: 2줄 · 첫 줄 "Dropped the old export…"']


def test_a_marked_page_has_no_row_and_the_excerpt_stays_short() -> None:
    marked = "- **Owner(2026-11-24)**: yes\n- _Proposal:_ maybe\n1. Self-decided: tidy up\n"
    assert rows([page(LOG, marked)], {}) == []
    long_line = "- " + "word " * 40
    [row] = rows([page(LOG, long_line)], {})
    assert row == f'{LOG}: 1줄 · 첫 줄 "{("word " * 8).rstrip()}…"'


def test_decision_lines_are_top_level_list_items_outside_code() -> None:
    body = (
        "# Heading\nA paragraph line.\n- first\n  - nested detail\n* second\n+ third\n"
        "10. fourth\n2) fifth\n```\n- inside a fence\n```\n* * *\n---\n-not an item\n"
    )
    assert decision_lines(body) == ["first", "second", "third", "fourth", "fifth"]


def test_added_lines_count_repeats_and_an_edited_old_line_as_added() -> None:
    assert added_lines(["a", "b"], ["a", "b", "a"]) == ["a"]
    assert added_lines(["a", "b"], ["a", "b changed"]) == ["b changed"]


def test_pages_must_pass_every_filter_that_is_set() -> None:
    body = "- Unmarked\n"
    pages = [
        page("W-1", body),
        page("W-2", body, kind="note"),
        page("W-3", body, title="Elsewhere"),
        page("W-4", body, title="Elsewhere", kind="log"),
    ]
    both = SpeakerRule(MARKERS, title_prefixes=("[Decisions]",), kinds=("log",))
    assert [r.split(":")[0] for r in rows(pages, {}, both)] == ["W-1"]
    by_kind = SpeakerRule(MARKERS, kinds=("log",))
    assert [r.split(":")[0] for r in rows(pages, {}, by_kind)] == ["W-1", "W-3", "W-4"]


def test_without_the_setting_there_is_no_speaker_section() -> None:
    results = run_checks(LintInput([page(LOG, "- Unmarked\n")], {}, NOW))
    assert [r.key for r in results] == list(CHECK_KEYS)
    assert "말한 이 표시" not in render(results, 1, NOW)


def test_the_speaker_section_comes_after_the_map_and_names_the_day() -> None:
    given = LintInput(
        [page(LOG, "- Unmarked\n")],
        {LOG: False},
        NOW,
        map_page=LOG,
        speaker=SpeakerInput(RULE, SINCE, {}),
    )
    results = run_checks(given)
    assert [r.key for r in results] == [*CHECK_KEYS, MAP, SPEAKER]
    report = render(results, 1, NOW, speaker=SpeakerScope(SINCE, 1))
    assert report.splitlines()[0].endswith(" · 지도 0 · 말한 이 표시 없음 1")
    section = report[report.index("## 말한 이 표시 없음 (1)") :]
    assert "페이지 1개 · 2026-11-20부터" in section
    assert f'| {LOG} | [Decisions] Sample | 1줄 · 첫 줄 "Unmarked…" |' in section


def test_the_setting_is_optional_and_read_as_written() -> None:
    assert parse_config(MINIMAL).lint.speaker is None
    raw = {"since": date(2026, 11, 20), "markers": list(MARKERS), "kinds": ["log"]}
    assert parse_config({**MINIMAL, "lint": {"speaker": raw}}).lint.speaker == SpeakerConfig(
        SINCE, MARKERS, (), ("log",)
    )
    as_text = {**raw, "since": "2026-11-20", "title_prefixes": ["[Decisions]"]}
    speaker = parse_config({**MINIMAL, "lint": {"speaker": as_text}}).lint.speaker
    assert speaker is not None and speaker.since == SINCE
    assert speaker.title_prefixes == ("[Decisions]",)


@pytest.mark.parametrize(
    ("speaker", "problem"),
    [
        ({"markers": ["A:"], "kinds": ["log"]}, "lint.speaker.since: is required"),
        (
            {"since": "Nov 20", "markers": ["A:"], "kinds": ["log"]},
            "lint.speaker.since: must be a date (YYYY-MM-DD): 'Nov 20'",
        ),
        (
            {"since": "2026-11-20", "markers": [], "kinds": ["log"]},
            "lint.speaker.markers: needs at least one marker, none of them empty",
        ),
        (
            {"since": "2026-11-20", "markers": ["A:", " "], "kinds": ["log"]},
            "lint.speaker.markers: needs at least one marker, none of them empty",
        ),
        (
            {"since": "2026-11-20", "markers": ["A:"]},
            "lint.speaker.title_prefixes: set title_prefixes or kinds — which pages to check",
        ),
        (
            {"since": "2026-11-20", "markers": ["A:"], "kinds": ["log"], "pages": ["W-1"]},
            "lint.speaker.pages: is not a known setting",
        ),
        ("on", "lint.speaker: must be a table ([lint.speaker])"),
    ],
)
def test_a_wrong_setting_is_refused_with_its_reason(speaker: object, problem: str) -> None:
    with pytest.raises(ConfigError) as caught:
        parse_config({**MINIMAL, "lint": {"speaker": speaker}})
    assert caught.value.problems == [problem]
