"""Front matter and wiki links of Obsidian notes (#83 · `atrium/cli/obsidian_text.py`) — synthetic
text."""

from atrium.cli.obsidian_text import (
    AMBIGUOUS,
    BROKEN,
    FILE,
    IN_PAGE,
    LEFT_OUT,
    NOTE,
    SELF,
    LinkContext,
    LinkCount,
    NoteIndex,
    as_list,
    parse_front_matter,
    parse_wikilink,
    rewrite_links,
    split_front_matter,
)


def test_front_matter_is_split_from_the_body() -> None:
    block, rest = split_front_matter("---\ntitle: A\n---\n\nBody\n")
    assert block == "title: A"
    assert rest == "Body\n"


def test_a_block_that_never_closes_is_not_front_matter() -> None:
    assert split_front_matter("---\ntitle: A\nBody\n") == (None, "---\ntitle: A\nBody\n")
    assert split_front_matter("Body\n---\n") == (None, "Body\n---\n")


def test_the_yaml_subset_notes_use_is_read() -> None:
    block = "\n".join(
        [
            'title: "Alpha: the plan"',
            "single: 'it''s'",
            'tags: [one, "two, three"]',
            "aliases:",
            "  - First",
            "  - 'Second'",
            "list at key level:",
            "- x",
            "created: 2026-01-05 # a comment",
            "empty:",
            "nothing: ~",
            "folded: >",
            "  one",
            "  two",
            "nested:",
            "  a: 1",
            "  b: 2",
            "# a comment line",
        ]
    )
    assert parse_front_matter(block) == {
        "title": "Alpha: the plan",
        "single": "it's",
        "tags": ("one", "two, three"),
        "aliases": ("First", "Second"),
        "list at key level": ("x",),
        "created": "2026-01-05",
        "folded": "one two",
        "nested": "a: 1; b: 2",
    }


def test_yaml_it_does_not_take_makes_the_block_unreadable() -> None:
    assert parse_front_matter("title: [unclosed") is None
    assert parse_front_matter('title: "unclosed') is None
    assert parse_front_matter("just a sentence") is None
    assert parse_front_matter("  indented: first") is None


def test_a_scalar_list_is_split_at_commas() -> None:
    assert as_list("a, b ,c") == ("a", "b", "c")
    assert as_list("https://example.com/a,b", split=False) == ("https://example.com/a,b",)
    assert as_list(("x",)) == ("x",)
    assert as_list(None) == ()


def test_a_wiki_link_is_read_into_its_parts() -> None:
    link = parse_wikilink("Folder/Note.md#Part|shown")
    assert (link.target, link.heading, link.shown) == ("Folder/Note", "Part", "shown")
    assert parse_wikilink("Note\\|in a table").target == "Note"
    assert parse_wikilink("Note#Part").text() == "Note#Part"
    assert parse_wikilink("#Part").target == ""


INDEX = NoteIndex.of(
    {
        "overview": [],
        "Projects/overview": [],
        "Projects/Alpha/overview": [],
        "Projects/Alpha/plan": ["Alpha Plan"],
        "Projects/Beta/notes": [],
        "Areas/Health/notes": [],
        "Reference/Glossary": ["Terms", "terms"],
    },
    ["Projects/Alpha/diagram.png"],
)


def test_a_path_from_the_top_is_found_first() -> None:
    assert INDEX.resolve("Projects/overview", "Areas") == (NOTE, "Projects/overview")
    assert INDEX.resolve("projects/ALPHA/plan", "") == (NOTE, "Projects/Alpha/plan")


def test_a_path_suffix_finds_the_one_note_that_ends_so() -> None:
    assert INDEX.resolve("Alpha/overview", "Projects") == (NOTE, "Projects/Alpha/overview")
    assert INDEX.resolve("plan", "Areas") == (NOTE, "Projects/Alpha/plan")


def test_among_several_the_note_in_the_same_folder_wins() -> None:
    assert INDEX.resolve("overview", "Projects/Alpha") == (NOTE, "Projects/Alpha/overview")
    assert INDEX.resolve("overview", "") == (NOTE, "overview")
    assert INDEX.resolve("notes", "Projects/Beta") == (NOTE, "Projects/Beta/notes")


def test_several_matches_and_none_in_the_folder_are_ambiguous() -> None:
    assert INDEX.resolve("overview", "Areas/Health") == (AMBIGUOUS, None)
    assert INDEX.resolve("notes", "Projects/Alpha") == (AMBIGUOUS, None)


def test_a_moved_path_falls_back_to_the_file_name() -> None:
    assert INDEX.resolve("Old/place/Glossary", "") == (NOTE, "Reference/Glossary")


def test_aliases_come_last() -> None:
    assert INDEX.resolve("Alpha Plan", "") == (NOTE, "Projects/Alpha/plan")
    assert INDEX.resolve("TERMS", "") == (NOTE, "Reference/Glossary")


def test_files_in_page_and_missing_targets() -> None:
    assert INDEX.resolve("diagram.png", "") == (FILE, None)
    assert INDEX.resolve("", "") == (IN_PAGE, None)
    assert INDEX.resolve("Nowhere", "") == (BROKEN, None)


# A vault whose folder is named "My Vault", with an `overview` at the top and in sub-folders (#110).
PREFIXED = NoteIndex.of(
    {
        "overview": [],
        "index": [],
        "works/area/b c/overview": [],
        "works/area/b c/plan": [],
        "works/other/overview": [],
    },
    [],
    "My Vault",
)


def test_a_path_that_starts_with_the_vault_name_is_read_without_it() -> None:
    expected = (NOTE, "works/area/b c/overview")
    assert PREFIXED.resolve("My Vault/works/area/b c/overview", "") == expected
    assert PREFIXED.resolve("my vault/works/area/b c/overview", "") == expected
    assert PREFIXED.resolve("works/area/b c/overview", "") == expected
    assert PREFIXED.resolve("My Vault/b c/plan", "") == (NOTE, "works/area/b c/plan")


def test_a_folder_named_like_the_vault_is_still_found_as_written() -> None:
    index = NoteIndex.of({"My Vault/plan": [], "plan": []}, [], "My Vault")
    assert index.resolve("My Vault/plan", "") == (NOTE, "My Vault/plan")


def test_the_file_name_fallback_prefers_the_closest_folder_over_the_linking_one() -> None:
    # Nothing ends with the whole path, so the file name decides — `b c/overview` shares more of
    # the path than the top `overview` in the linking note's own folder.
    written = "Elsewhere/works/area/b c/overview"
    assert PREFIXED.resolve(written, "") == (NOTE, "works/area/b c/overview")
    assert PREFIXED.resolve("Elsewhere/overview", "") == (NOTE, "overview")  # its own folder
    assert PREFIXED.resolve("Elsewhere/overview", "works") == (AMBIGUOUS, None)


def test_a_link_to_the_page_it_is_in_is_converted_and_listed() -> None:
    count = LinkCount()
    keys = {"overview": "index", "index": "index", "works/area/b c/overview": "works/area/b c"}
    context = LinkContext("index", "", PREFIXED, keys.get, count)
    body = "[[overview]] · [[My Vault/works/area/b c/overview|b c]] · [s](index.md) · [[#Top]]\n"
    body += "[[index#Top|a heading of its own]] is not listed.\n"
    assert rewrite_links(body, context) == (
        "[overview](atrium-import:index) · [b c](atrium-import:works/area/b%20c) · "
        "[s](atrium-import:index) · [[#Top]]\n"
        "[a heading of its own](atrium-import:index#Top) is not listed.\n"
    )
    assert (count.resolved, count.markdown_resolved, count.in_page) == (3, 1, 1)
    assert [(p.page, p.status, p.target) for p in count.problems] == [
        ("index", SELF, "overview"),
        ("index", SELF, "index"),
    ]


def _context(count: LinkCount, left_out: frozenset[str] = frozenset()) -> LinkContext:
    keys = {"Projects/Alpha/overview": "Projects/Alpha", "Reference/Glossary": "Reference/Glossary"}

    def key_of(path: str) -> str | None:
        return None if path in left_out else keys.get(path, path)

    return LinkContext("Projects/Alpha/plan", "Projects/Alpha", INDEX, key_of, count)


def test_links_become_placeholders_and_problems_stay_text() -> None:
    count = LinkCount()
    body = (
        "See [[overview]], [[Glossary|the terms]] and ![[Alpha Plan#Next step]].\n"
        "Broken [[Nowhere]], ambiguous [[notes]], file ![[diagram.png]], here [[#Top]].\n"
    )
    assert rewrite_links(body, _context(count)) == (
        "See [overview](atrium-import:Projects/Alpha), "
        "[the terms](atrium-import:Reference/Glossary) and "
        "[Alpha Plan#Next step](atrium-import:Projects/Alpha/plan#Next%20step).\n"
        "Broken [[Nowhere]], ambiguous [[notes]], file ![[diagram.png]], here [[#Top]].\n"
    )
    assert (count.links, count.embeds, count.resolved, count.files, count.in_page) == (
        7,
        2,
        3,
        1,
        1,
    )
    assert [(p.status, p.target) for p in count.problems] == [
        (BROKEN, "Nowhere"),
        (AMBIGUOUS, "notes"),
    ]


def test_code_is_left_as_it_is() -> None:
    count = LinkCount()
    body = "Inline `[[Glossary]]` stays.\n```\n[[Glossary]]\n```\n~~~md\n[[Glossary]]\n~~~\n"
    assert rewrite_links(body, _context(count)) == body
    assert count.links == 0


def test_a_link_to_a_note_left_out_is_reported() -> None:
    count = LinkCount()
    text = rewrite_links("[[Glossary]]\n", _context(count, frozenset({"Reference/Glossary"})))
    assert text == "[[Glossary]]\n"
    assert [p.status for p in count.problems] == [LEFT_OUT]


def test_keys_with_spaces_and_brackets_are_percent_encoded() -> None:
    index = NoteIndex.of({"A folder/Note (draft)": []}, [])
    count = LinkCount()
    context = LinkContext("x", "", index, lambda path: path, count)
    assert rewrite_links("[[Note (draft)]]", context) == (
        "[Note (draft)](atrium-import:A%20folder/Note%20%28draft%29)"
    )


def test_unquoted_wiki_links_in_front_matter_are_text_not_lists() -> None:
    assert parse_front_matter("related: [[bom]]") == {"related": "[[bom]]"}
    assert parse_front_matter("related: [[a]], [[b|c, d]]") == {"related": "[[a]], [[b|c, d]]"}
    assert parse_front_matter("tags: [a, b]") == {"tags": ("a", "b")}


def test_indented_code_is_left_as_it_is_but_list_continuations_are_not() -> None:
    count = LinkCount()
    body = (
        "Para\n\n    [[Glossary]] in code\n\n\tand [[Glossary]] after a tab\n"
        "After [[Glossary]]\n"
        "- item\n\n    continued [[Glossary]]\n"
        "Lazy\n    [[Glossary]] continues the paragraph\n"
    )
    rewritten = rewrite_links(body, _context(count))
    assert "    [[Glossary]] in code\n" in rewritten
    assert "\tand [[Glossary]] after a tab\n" in rewritten
    assert "After [Glossary](atrium-import:Reference/Glossary)\n" in rewritten
    assert "    continued [Glossary](atrium-import:Reference/Glossary)\n" in rewritten
    assert "    [Glossary](atrium-import:Reference/Glossary) continues" in rewritten
    assert count.resolved == 3


def test_markdown_links_to_notes_become_placeholders() -> None:
    count = LinkCount()
    body = (
        "[p](plan.md) [g](../../Reference/Glossary.md#Top) [o](/Projects/overview.md) "
        "[t](<Glossary.md>) [w](https://example.com/x.md) [out](../../../x.md) "
        "[r](../Missing/plan.md) [i](diagram.png) [m](missing.md) ![e](plan.md) "
        "`[c](plan.md)`\n"
    )
    assert rewrite_links(body, _context(count)) == (
        "[p](atrium-import:Projects/Alpha/plan) [g](atrium-import:Reference/Glossary#Top) "
        "[o](atrium-import:Projects/overview) [t](atrium-import:Reference/Glossary) "
        "[w](https://example.com/x.md) [out](../../../x.md) [r](../Missing/plan.md) "
        "[i](diagram.png) [m](missing.md) ![e](plan.md) `[c](plan.md)`\n"
    )
    assert (count.markdown, count.markdown_resolved) == (7, 4)
