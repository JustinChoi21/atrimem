"""The page-body markdown renderer (SCR-077 — `atrium/app/web/markdown.py`): what it draws and what
it never lets through. Unit tests on synthetic text."""

import re

import pytest

from atrium.app.web.markdown import render
from atrium.core.domain.references import (
    escape_references,
    escaped_count,
    references,
    shown_references,
)


@pytest.mark.parametrize(
    ("text", "html"),
    [
        ("# 절차", "<h2>절차</h2>"),
        ("###### 깊은 제목", "<h6>깊은 제목</h6>"),
        ("첫 줄\n둘째 줄", "<p>첫 줄<br>둘째 줄</p>"),
        ("문단 하나\n\n문단 둘", "<p>문단 하나</p><p>문단 둘</p>"),
        ("- 하나\n* 둘", "<ul><li>하나</li><li>둘</li></ul>"),
        ("1. 첫째\n2) 둘째", "<ol><li>첫째</li><li>둘째</li></ol>"),
        ("> 인용", "<blockquote><p>인용</p></blockquote>"),
        ("---", "<hr>"),
        (
            "**굵게** *기울임* _기울임_",
            "<p><strong>굵게</strong> <em>기울임</em> <em>기울임</em></p>",
        ),
        ("`a < b`", "<p><code>a &lt; b</code></p>"),
        ("```\n<b>그대로</b>\n```", "<pre><code>&lt;b&gt;그대로&lt;/b&gt;</code></pre>"),
        ("[내부](/pages/W-2)", '<p><a href="/pages/W-2">내부</a></p>'),
        ("snake_case_name", "<p>snake_case_name</p>"),
        ("", ""),
    ],
)
def test_markdown_draws_these_blocks_and_inlines(text: str, html: str) -> None:
    assert render(text) == html


def test_external_links_open_apart_and_keep_their_query() -> None:
    assert render("[문서](https://example.com/a?b=1&c=2)") == (
        '<p><a href="https://example.com/a?b=1&amp;c=2" rel="noopener noreferrer" '
        'target="_blank">문서</a></p>'
    )


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        "[x](javascript:alert(1))",
        "[x](JAVASCRIPT:alert(1))",
        "[x](data:text/html,hi)",
        "[x](//evil.example)",
        '[x](https://example.com/"onmouseover="alert(1))',
    ],
)
def test_markup_and_unsafe_links_never_come_through(text: str) -> None:
    drawn = render(text)
    assert "<script" not in drawn and "<img" not in drawn
    assert 'href="javascript' not in drawn.lower() and 'href="data:' not in drawn
    assert 'href="//' not in drawn and '"onmouseover' not in drawn


# -- references (#66) -----------------------------------------------------------------------------

PATHS = {"W": "/pages", "T": "/tasks"}


@pytest.mark.parametrize(
    ("text", "html"),
    [
        ("W-12", '<p><a href="/pages/W-12">W-12</a></p>'),
        ("T-3와 W-4", '<p><a href="/tasks/T-3">T-3</a>와 <a href="/pages/W-4">W-4</a></p>'),
        ("**W-1**", '<p><strong><a href="/pages/W-1">W-1</a></strong></p>'),
        ("`W-1`", "<p><code>W-1</code></p>"),
        ("```\nW-1\n```", "<pre><code>W-1</code></pre>"),
        ("~~~\nT-1\n~~~", "<pre><code>T-1</code></pre>"),
        ("[W-1 안내](/pages/W-1)", '<p><a href="/pages/W-1">W-1 안내</a></p>'),
        ("AW-1 · W-01 · P-1 · W_W-1", "<p>AW-1 · W-01 · P-1 · W_W-1</p>"),
        ("- W-2", '<ul><li><a href="/pages/W-2">W-2</a></li></ul>'),
        ("> T-2", '<blockquote><p><a href="/tasks/T-2">T-2</a></p></blockquote>'),
    ],
)
def test_bare_references_link_to_their_detail_outside_code_and_links(text: str, html: str) -> None:
    assert render(text, PATHS) == html


def test_references_stay_text_without_paths_or_for_a_prefix_without_one() -> None:
    assert render("W-1 T-2") == "<p>W-1 T-2</p>"
    assert render("W-1 T-2", {"T": "/tasks"}) == '<p>W-1 <a href="/tasks/T-2">T-2</a></p>'


# -- one fence rule and one reference rule with mentions and lint (#67) ----------------------------

FENCE_CASES = {
    "four spaces in a list": "- 목록\n    ```\n    W-5\n    ```",
    "inside a quote": "> ```\n> W-5\n> ```",
    "three inside four": "````\n```\nW-5\n```\n````",
    "text after the closing marks": "```\nW-4\n``` 덧붙임\nW-5\n```\n",
}


@pytest.mark.parametrize("text", FENCE_CASES.values(), ids=FENCE_CASES.keys())
def test_what_shows_as_code_is_what_mentions_and_lint_skip(text: str) -> None:
    linked = 'href="/pages/W-5"' in render(text, PATHS)
    assert linked == ("W-5" in references(text))


def test_a_fence_closes_only_on_a_bare_line_at_least_as_long() -> None:
    assert render("````\n```\nW-5\n```\n````", PATHS) == ("<pre><code>```\nW-5\n```</code></pre>")
    assert render("```\nW-4\n``` 덧붙임\n```\n뒤", PATHS) == (
        "<pre><code>W-4\n``` 덧붙임</code></pre><p>뒤</p>"
    )


def test_a_fence_in_a_quote_or_indented_four_spaces_is_text() -> None:
    assert "<pre>" not in render("> ```\n> W-5\n> ```", PATHS)
    assert "<pre>" not in render("- 목록\n    ```\n    W-5\n    ```", PATHS)


@pytest.mark.parametrize(
    ("text", "html", "named"),
    [
        (
            "https://jira.example.com/browse/T-12 와 T-3",
            '<p>https://jira.example.com/browse/T-12 와 <a href="/tasks/T-3">T-3</a></p>',
            ["T-3"],
        ),
        ("T-3rd · W-12_draft", "<p>T-3rd · W-12_draft</p>", []),
    ],
)
def test_references_in_another_hosts_url_or_with_a_letter_after_stay_text(
    text: str, html: str, named: list[str]
) -> None:
    assert render(text, PATHS) == html
    assert references(text) == named


def test_atriums_own_absolute_urls_are_internal_links_and_their_references_link() -> None:
    home = "https://atrium.example.com"
    own = render("[설계](https://atrium.example.com/pages/W-31)", PATHS, home)
    assert own == '<p><a href="https://atrium.example.com/pages/W-31">설계</a></p>'
    other = render("[지라](https://jira.example.com/T-1)", PATHS, home)
    assert 'target="_blank"' in other
    bare = render("https://atrium.example.com/pages/W-30 · https://x.example.com/W-2", PATHS, home)
    assert bare.count('href="/pages/W-30"') == 1 and 'href="/pages/W-2"' not in bare
    assert 'href="/pages/W-30"' not in render("https://atrium.example.com/pages/W-30", PATHS)


def test_the_renderer_ends_urls_where_references_do() -> None:
    text = "https://x.example.com/T-1)와W-2 · see https://x.example.com/a,W-5"
    shown = render(text, PATHS)
    assert 'href="/pages/W-2"' in shown and 'href="/pages/W-5"' in shown
    assert 'href="/tasks/T-1"' not in shown


# --- escaped references (#101) ---

ESCAPE_CASES = {
    "bare": ("Form W\\-2 and more", "W-2"),
    "in bold": ("**W\\-4** form", "W-4"),
    "in a link text": ("[W\\-8 form](https://forms.example.com/w8)", "W-8"),
    "in a list": ("- T\\-3 is a code here", "T-3"),
    "in a quote": ("> W\\-7 request", "W-7"),
    "after a korean word": ("서식W\\-9와", "W-9"),
}


@pytest.mark.parametrize(("text", "shown_as"), ESCAPE_CASES.values(), ids=ESCAPE_CASES.keys())
def test_an_escaped_reference_shows_without_a_backslash_and_links_nothing(
    text: str, shown_as: str
) -> None:
    shown = render(text, PATHS)
    assert shown_as in shown and "\\-" not in shown
    assert f'/{shown_as}"' not in shown  # never a link to the id it looks like
    assert shown_as not in references(text)  # nor a mention


def test_escaped_and_plain_references_follow_one_rule_in_the_renderer_and_mentions() -> None:
    text = "Form W\\-2 · see W-5 · `W\\-3` stays as written"
    assert render(text, PATHS) == (
        '<p>Form W-2 · see <a href="/pages/W-5">W-5</a> · <code>W\\-3</code> stays as written</p>'
    )
    assert references(text) == ["W-5"]


def test_an_escaped_reference_in_a_fence_stays_as_written() -> None:
    assert render("```\nW\\-2\n```", PATHS) == "<pre><code>W\\-2</code></pre>"


def test_escape_references_leaves_code_links_and_urls_alone() -> None:
    text = (
        "Form W-2 and W-9\n"
        "`W-3` [W-4](/pages/W-4) https://forms.example.com/T-5 [a](atrium-import:Tax/W-2)\n"
        "```\nW-6\n```\n"
        "    T-7 indented — text in Atrium\n"
    )
    escaped, count = escape_references(text)
    assert count == 3
    assert escaped == (
        "Form W\\-2 and W\\-9\n"
        "`W-3` [W-4](/pages/W-4) https://forms.example.com/T-5 [a](atrium-import:Tax/W-2)\n"
        "```\nW-6\n```\n"
        "    T\\-7 indented — text in Atrium\n"
    )
    assert escaped_count(escaped) == 3
    assert references(escaped) == ["W-2", "W-4"]  # only what the links name (their targets)
    assert escape_references(escaped) == (escaped, 0)  # once escaped, nothing more to do
    assert "<a" not in render("Form W\\-2 and W\\-9", PATHS)


def test_the_search_text_shows_escaped_references_as_the_renderer_does() -> None:
    text = "Form W\\-2 · `W\\-3`\n```\nT\\-4\n```\n> W\\-5"
    assert shown_references(text) == "Form W-2 · `W\\-3`\n```\nT\\-4\n```\n> W-5"
    shown = render(text, PATHS)
    assert "Form W-2" in shown and "W\\-3" in shown and "T\\-4" in shown and "W-5" in shown


def test_escape_references_keeps_line_breaks_as_they_were() -> None:
    assert escape_references("W-1\r\nT-2\rW-3") == ("W\\-1\r\nT\\-2\rW\\-3", 3)


# --- pipe tables (#116) ---

GLOSSARY = """| 용어 | 별칭 | 뜻 |
|---|---|---|
| 페이지 | `page` | 위키 한 장 — W-12 참고 |
"""


def test_a_pipe_table_draws_a_header_and_body_rows() -> None:
    assert render(GLOSSARY) == (
        '<div class="md-table"><table><thead><tr><th>용어</th><th>별칭</th><th>뜻</th></tr></thead>'
        "<tbody><tr><td>페이지</td><td><code>page</code></td><td>위키 한 장 — W-12 참고</td></tr>"
        "</tbody></table></div>"
    )


@pytest.mark.parametrize(
    "text",
    [
        "a | b\n--- | ---\n1 | 2",  # no outer pipes
        "| a | b |\n| :--- | ---: |\n| 1 | 2 |",
        "|a|b|\n|-|-|\n|1|2|",  # one dash is enough
    ],
)
def test_leading_and_trailing_pipes_are_optional(text: str) -> None:
    drawn = render(text)
    assert drawn.count("</th>") == 2 and drawn.count("</td>") == 2 and "<p>" not in drawn


def test_the_delimiter_row_aligns_columns_with_classes_not_styles() -> None:
    drawn = render("| a | b | c | d |\n|:---|:---:|---:|---|\n| 1 | 2 | 3 | 4 |")
    assert '<th class="md-align-left">a</th>' in drawn
    assert '<th class="md-align-center">b</th>' in drawn
    assert '<td class="md-align-right">3</td><td>4</td>' in drawn
    assert "style" not in drawn


def test_an_escaped_pipe_is_a_literal_pipe_and_a_pipe_in_code_stays_in_its_cell() -> None:
    drawn = render("| a | b |\n|---|---|\n| x \\| y | `p|q` |")
    assert "<td>x | y</td><td><code>p|q</code></td>" in drawn


def test_cells_keep_inline_markup_and_link_references() -> None:
    text = "| 용어 | 뜻 |\n|---|---|\n| **굵게** | [안내](/pages/W-1) · T-3 · `W-9` |"
    assert render(text, PATHS) == (
        '<div class="md-table"><table><thead><tr><th>용어</th><th>뜻</th></tr></thead><tbody><tr>'
        '<td><strong>굵게</strong></td><td><a href="/pages/W-1">안내</a> · '
        '<a href="/tasks/T-3">T-3</a> · <code>W-9</code></td></tr></tbody></table></div>'
    )


def test_short_rows_are_padded_and_extra_cells_dropped() -> None:
    drawn = render("| a | b | c |\n|---|---|---|\n| 1 |\n| 1 | 2 | 3 | 4 |")
    assert "<tr><td>1</td><td></td><td></td></tr>" in drawn
    assert "<tr><td>1</td><td>2</td><td>3</td></tr>" in drawn and "4" not in drawn


def test_a_table_in_a_fence_stays_code() -> None:
    assert render("```\n| a | b |\n|---|---|\n| W-1 | 2 |\n```", PATHS) == (
        "<pre><code>| a | b |\n|---|---|\n| W-1 | 2 |</code></pre>"
    )


@pytest.mark.parametrize(
    "text",
    [
        "| a | b |\n| 1 | 2 |",  # no delimiter row
        "| a | b |\n|---|",  # the delimiter row has fewer cells than the header
        "| a | b |\n|---|x--|",  # a delimiter cell that is not dashes
        "a\n---",  # no pipe at all: a paragraph and a rule, as before
    ],
)
def test_without_a_valid_delimiter_row_the_lines_stay_text(text: str) -> None:
    assert "<table>" not in render(text)


def test_html_in_a_cell_stays_escaped() -> None:
    drawn = render("| a | b |\n|---|---|\n| <script>x()</script> | <img src=x onerror=y> |")
    assert "<script" not in drawn and "<img" not in drawn
    assert "<td>&lt;script&gt;x()&lt;/script&gt;</td>" in drawn


def test_a_table_ends_at_a_blank_line_or_another_block_and_can_follow_a_paragraph() -> None:
    drawn = render("머리말\n| a | b |\n|---|---|\n| 1 | 2 |\n## 다음\n| c |\n\n뒤")
    assert drawn.startswith('<p>머리말</p><div class="md-table">')
    assert "<tr><td>1</td><td>2</td></tr><tr><td>| c |</td>" not in drawn
    assert "</table></div><h3>다음</h3><p>| c |</p><p>뒤</p>" in drawn


TABLE_REFERENCES = """| 용어 | 별칭 | 뜻 |
|---|---|---|
| 페이지 | W-1 | [안내](/pages/W-2) · T-3 |
| 코드 | `W-4` | 서식 W\\-5 · x \\| W-6 |
| 셀 | `a|W-7` | https://jira.example.com/browse/T-8 |

```
| W-9 | x |
|---|---|
```
"""


def test_references_in_table_cells_link_exactly_what_mentions_count() -> None:
    shown = render(TABLE_REFERENCES, PATHS)
    linked = sorted(set(re.findall(r'href="/(?:pages|tasks)/([WT]-\d+)"', shown)))
    assert references(TABLE_REFERENCES) == ["T-3", "W-1", "W-2", "W-6"]
    assert linked == sorted(references(TABLE_REFERENCES))
    assert "서식 W-5" in shown and "<code>W-4</code>" in shown
