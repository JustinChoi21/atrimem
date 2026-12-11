"""Splitting a body too long for one page (#82 · atrium/core/domain/import_split.py).
Synthetic text only."""

from atrium.core.domain.import_plan import BODY_MAX_LENGTH
from atrium.core.domain.import_split import (
    HEAD_MAX_LENGTH,
    PART_MAX_LENGTH,
    needs_split,
    part_title,
    split_body,
)

WORDS = "lorem ipsum dolor sit amet "  # 27 characters


def _text(length: int) -> str:
    return (WORDS * (length // len(WORDS) + 1))[:length].rstrip() + "\n"


def _whole(body: str) -> None:
    cut = split_body(body)
    assert cut.head + "".join(cut.parts) == body
    assert all(len(part) <= PART_MAX_LENGTH for part in cut.parts)
    assert len(cut.head) <= HEAD_MAX_LENGTH


def test_only_a_body_over_the_page_limit_is_split() -> None:
    assert not needs_split("x" * BODY_MAX_LENGTH)
    assert needs_split("x" * (BODY_MAX_LENGTH + 1))


def test_level_two_sections_are_packed_into_parts_and_the_preamble_stays() -> None:
    sections = [f"## Section {n}\n\n{_text(15_000)}\n" for n in range(1, 6)]
    body = "Preamble.\n\n" + "".join(sections)
    cut = split_body(body)
    assert cut.head == "Preamble.\n\n"
    assert [part.splitlines()[0] for part in cut.parts] == ["## Section 1", "## Section 4"]
    _whole(body)


def test_a_section_still_too_long_is_cut_at_its_level_three_headings() -> None:
    inner = "".join(f"### Detail {n}\n\n{_text(20_000)}\n" for n in range(1, 4))
    body = f"## Only section\n\n{inner}"
    cut = split_body(body)
    assert cut.head == ""
    assert len(cut.parts) == 2
    assert cut.parts[1].startswith("### Detail 3")
    _whole(body)


def test_without_headings_the_body_is_cut_at_blank_lines() -> None:
    body = "".join(f"{_text(9_000)}\n" for _ in range(8))
    cut = split_body(body)
    assert len(cut.parts) == 2
    assert all(part.endswith("\n\n") for part in cut.parts[:-1])
    _whole(body)


def test_one_paragraph_longer_than_a_part_is_cut_at_a_space() -> None:
    body = _text(BODY_MAX_LENGTH * 2)
    cut = split_body(body)
    assert len(cut.parts) == 3
    assert cut.parts[0].endswith(" ")
    _whole(body)


def test_headings_inside_fenced_code_do_not_cut() -> None:
    code = "```\n" + "".join(f"## not a heading {n}\n" for n in range(3)) + "```\n"
    body = f"## Real\n\n{_text(30_000)}\n{code}\n## Second\n\n{_text(30_000)}"
    cut = split_body(body)
    assert [part.splitlines()[0] for part in cut.parts] == ["## Real", "## Second"]
    _whole(body)


def test_a_long_preamble_becomes_a_part_of_its_own() -> None:
    body = _text(HEAD_MAX_LENGTH + 10) + "\n## Later\n\n" + _text(30_000)
    cut = split_body(body)
    assert cut.head == ""
    _whole(body)


def test_a_part_is_named_by_its_first_heading_or_its_number() -> None:
    assert part_title("Big", "## Costs\n\ntext", 2, 200) == "Costs"
    assert part_title("Big", "just text", 3, 200) == "Big (part 3)"
    assert part_title("Big", "## " + "x" * 300, 1, 200) == "x" * 199 + "…"


def test_a_hard_cut_moves_before_a_link_placeholder() -> None:
    link = "[a label with spaces](atrium-import:Some%20Key)"
    body = "a" * (PART_MAX_LENGTH - 10) + " " + link + " " + "c" * 10_000
    cut = split_body(body)
    assert cut.parts[1].startswith(link)
    _whole(body)


def test_a_hard_cut_moves_before_a_fenced_code_block() -> None:
    fence = "```\n" + "code line\n" * 1_000 + "```\n"
    body = "w" * 45_000 + "\n" + fence + "tail " * 2_000
    cut = split_body(body)
    assert cut.parts[0] == "w" * 45_000 + "\n"
    assert cut.parts[1].startswith(fence)
    _whole(body)
