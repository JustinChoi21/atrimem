"""Reading a crafted page body takes linear time — headings (`sections.py`), the console renderer
(`markdown.py`) and references (`references.py`) on 50,000-character adversarial lines (2026-12-12
internal security audit C1 · C3 · C8). The old patterns took seconds to minutes on these lines and
ran on the server's only event loop. Synthetic text only."""

import time
from collections.abc import Callable

import pytest

from atrium.app.web.markdown import MAX_QUOTE_DEPTH, render
from atrium.core.domain.references import (
    code_spans,
    escape_references,
    link_spans,
    prose,
    references,
    shown_references,
    url_spans,
)
from atrium.core.domain.sections import headings, section_span

SIZE = 50_000  # a page body's max_length
# Linear code reads these in tens of milliseconds; the old patterns took 1 s to minutes. The bound
# is loose so a slow CI runner does not fail it.
TIME_BOUND = 1.0
HOME = "https://atrium.example.test"
PATHS = {"W": "/pages", "T": "/tasks"}

ADVERSARIAL = {
    "heading of spaces": "# a" + " " * SIZE + "x",
    "hash then spaces": "#" + " " * SIZE + "x",
    "open brackets": "[" * SIZE,
    "unclosed link targets": "[a](" * (SIZE // 4),
    "unclosed images": "![a](" * (SIZE // 5),
    "bold never closed": "**a " * (SIZE // 4),
    "underline bold never closed": "__a " * (SIZE // 4),
    "italic never closed": "*a " * (SIZE // 3),
    "underline italic never closed": "_a " * (SIZE // 3),
    "one backtick run": "`" * SIZE,
    "backtick runs": "``a`" * (SIZE // 4),
    "letters without a URL": "a" * SIZE,
    "URL with closing parens": "https://x.test/" + ")" * SIZE,
    "URL with trailing dots": "https://x.test/" + "." * SIZE,
    "references between URLs": "W-1 https://x.test/a " * (SIZE // 21),
    "nested quotes": ">" * SIZE + " x",
    "table row of pipes": "|a|b|\n|-|-|\n" + "|`" * (SIZE // 2),
}

READERS: dict[str, Callable[[str], object]] = {
    "render": lambda text: render(text, PATHS, HOME),
    "headings": headings,
    "section_span": lambda text: section_span(text, "a"),
    "references": lambda text: references(text, HOME),
    "prose": lambda text: prose(text, HOME),
    "shown_references": shown_references,
    "escape_references": escape_references,
}


@pytest.mark.parametrize("reader", sorted(READERS))
@pytest.mark.parametrize("case", sorted(ADVERSARIAL))
def test_a_crafted_line_is_read_in_linear_time(case: str, reader: str) -> None:
    started = time.perf_counter()
    READERS[reader](ADVERSARIAL[case])
    assert time.perf_counter() - started < TIME_BOUND


def test_a_long_heading_line_still_reads_as_its_words() -> None:
    assert [(h.level, h.text) for h in headings("## Plan" + " " * SIZE + "##")] == [(2, "Plan")]
    assert render("## Plan" + " " * SIZE + "##") == "<h3>Plan</h3>"


def test_heading_words_drop_only_a_closing_run_after_a_blank() -> None:
    found = headings("# C#\n## Plan ##\n### ###\n#### a ## b\n#\n#######x")
    assert [(h.level, h.text) for h in found] == [
        (1, "C#"),
        (2, "Plan"),
        (3, "###"),
        (4, "a ## b"),
        (1, ""),
    ]


def test_a_code_span_closes_at_the_next_run_of_as_many_backticks() -> None:
    assert render("``a`b``") == "<p><code>a`b</code></p>"
    assert render("``a`") == "<p>``a`</p>"
    assert [span.code("x `a` ``b`` c") for span in code_spans("x `a` ``b`` c")] == ["a", "b"]


def test_links_are_found_left_to_right_without_overlap() -> None:
    line = "![i](/a) [t](/b) [x [y](/c) [z](no end"
    found = [(link.text, link.target) for link in link_spans(line)]
    assert found == [("i", "/a"), ("t", "/b"), ("x [y", "/c")]
    assert line[link_spans(line)[0].start] == "!"
    assert [link.text for link in link_spans("[](/a) [b]()", empty=False)] == []


def test_url_spans_keep_their_scheme_and_trim_unopened_parens() -> None:
    text = "see 1http://x.test/a_(b)). and ftp://y.test/c"
    assert [text[a:b] for a, b in url_spans(text)] == ["http://x.test/a_(b)", "ftp://y.test/c"]


def test_quotes_deeper_than_the_bound_show_as_text() -> None:
    deep = render(">" * (MAX_QUOTE_DEPTH + 1) + " x")
    assert deep.count("<blockquote>") == MAX_QUOTE_DEPTH
    assert render("> > x") == "<blockquote><blockquote><p>x</p></blockquote></blockquote>"
