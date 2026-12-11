"""Markdown headings and sections — `atrium/core/domain/sections.py` (#53 · #54). Synthetic text
only.

A section runs from its heading to the next heading of the same or a higher level, so it holds its
sub-headings; `#` lines inside fenced code are not headings; the first of two equal headings wins.
"""

from atrium.core.domain.sections import Heading, headings, section_span

DOC = (
    "# Guide\n"
    "intro\n"
    "## Setup\n"
    "install\n"
    "### Details\n"
    "```sh\n"
    "# not a heading\n"
    "```\n"
    "more\n"
    "## Use\n"
    "run it\n"
    "## Setup\n"
    "second setup\n"
)


def _section(text: str, title: str) -> str:
    span = section_span(text, title)
    assert span is not None
    return text[span[0] : span[1]]


def test_headings_list_level_text_and_start_and_skip_fenced_code() -> None:
    found = headings(DOC)
    assert [(h.level, h.text) for h in found] == [
        (1, "Guide"),
        (2, "Setup"),
        (3, "Details"),
        (2, "Use"),
        (2, "Setup"),
    ]
    assert all(DOC[h.start :].startswith("#" * h.level + " " + h.text) for h in found)


def test_a_section_holds_its_sub_headings_and_stops_at_the_next_same_level_heading() -> None:
    assert _section(DOC, "Setup") == (
        "## Setup\ninstall\n### Details\n```sh\n# not a heading\n```\nmore\n"
    )
    assert _section(DOC, "Use") == "## Use\nrun it\n"


def test_the_last_section_runs_to_the_end_and_the_top_heading_takes_everything() -> None:
    assert _section(DOC, "Guide") == DOC
    assert _section(DOC, "Details").endswith("more\n")


def test_the_title_ignores_surrounding_whitespace_but_keeps_case() -> None:
    assert _section("##   Use  \nx\n", " Use ") == "##   Use  \nx\n"
    assert section_span(DOC, "use") is None
    assert section_span(DOC, "not a heading") is None


def test_closing_hashes_tilde_fences_and_non_headings() -> None:
    text = "# Title ##\n~~~\n## inside\n~~~\n#nospace\n    # indented code\n## After\n"
    assert headings(text) == [Heading(1, "Title", 0), Heading(2, "After", text.index("## After"))]


def test_an_unclosed_fence_hides_every_later_heading() -> None:
    assert [h.text for h in headings("# A\n```\n# B\n")] == ["A"]


def test_only_newline_breaks_end_a_line_so_no_heading_hides_mid_line() -> None:
    for odd in ("\x0c", "\x85", "\u2028", "\u2029", "\x0b", "\x1c"):
        text = f"a{odd}# fake\n## Real\n"
        assert [h.text for h in headings(text)] == ["Real"], repr(odd)
        assert section_span(text, "fake") is None
        assert _section(text, "Real") == "## Real\n"


def test_crlf_and_cr_bodies_keep_exact_offsets() -> None:
    crlf = "# A\r\none\r\n## B\r\ntwo\r\n# C\r\n"
    assert [(h.text, h.start) for h in headings(crlf)] == [
        ("A", 0),
        ("B", crlf.index("## B")),
        ("C", crlf.index("# C")),
    ]
    assert _section(crlf, "A") == "# A\r\none\r\n## B\r\ntwo\r\n"
    cr = "# A\rone\r# B\r"
    assert _section(cr, "B") == "# B\r"
