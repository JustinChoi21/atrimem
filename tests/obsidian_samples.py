"""A synthetic Obsidian vault for the import tests (#83 · REQ-001).

Everything here is made up. The shape follows what a personal wiki tends to have: area folders
at the top, an `overview.md` in many folders (so the name repeats and some links need the folder
path), aliases, a broken and an ambiguous link, a page over the 50,000-character limit, checkboxes,
front matter with the usual keys, an attachment, a hidden settings folder and a note whose front
matter is not readable YAML. `WORD` appears in note text only, so a report can be checked for
leaked text.
"""

from pathlib import Path

WORD = "quokka-lantern"  # in note bodies only — never in a path, a title or a front matter key
SECRET = "s" + "k-" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6"  # shaped like an API key, not a real one
BIG_REPEAT = 1_300  # times the big note's line is written — over 50,000 characters

NOTES: dict[str, str] = {
    "index.md": (
        "---\ntitle: Sample Wiki\ntags: [home]\n---\n"
        f"# Sample Wiki\n\nStart at [[Projects/overview|the projects]] or the [[log]]. {WORD}\n"
    ),
    "overview.md": "How this sample is laid out: one folder per area.\n",
    "log.md": "- 2026-01-02 started the sample\n- 2026-01-03 added [[Glossary]]\n",
    "Projects/overview.md": (
        "---\ntitle: Overview\ncategory: area\n---\nAll sample projects. See [[Alpha/overview]].\n"
    ),
    "Projects/Alpha/overview.md": (
        "---\ntitle: Alpha Project\nstatus: active\n---\n"
        f"Alpha is a made-up project. {WORD}\n\n[[plan]] · [[Beta/overview|Beta]]\n"
    ),
    "Projects/Alpha/plan.md": (
        "---\n"
        'title: "Alpha: the plan"\n'
        "category: project\n"
        "created: 2026-01-05\n"
        "updated: 2026-02-01\n"
        "status: draft\n"
        "tags:\n  - planning\n  - '#sample'\n"
        "aliases: [Alpha Plan, A-plan]\n"
        "sources:\n  - https://example.com/alpha\n  - Sample interview notes\n"
        'related:\n  - "[[Beta/notes]]"\n  - Missing related\n'
        "owner: Sample Owner\n"
        "---\n"
        "## Tasks\n\n"
        "- [ ] write the outline\n"
        "- [x] pick a name\n"
        "  * [ ] nested step\n\n"
        "## Links\n\n"
        "Back to [[overview]] (same folder), on to [[Projects/Beta/overview#Risks|Beta risks]].\n"
        "A broken one: [[Missing note]]. An ambiguous one: [[notes]].\n"
        "In a table: | [[Glossary\\|terms]] |\n"
        "Embeds: ![[diagram.png]] and ![[Beta/notes#Risks]]. In-page: [[#Tasks]].\n"
        "Inline code stays: `[[not a link]]`.\n\n"
        "```\n[[inside a fence]]\n```\n"
    ),
    "Projects/Alpha/diagram.png": "",  # an attachment — not a note
    "Projects/Beta/overview.md": "---\ntitle: Overview\n---\nBeta is another made-up project.\n",
    "Projects/Beta/notes.md": "## Risks\n\nNone yet. Old key " + SECRET + "\n",
    "Areas/Health/notes.md": f"Made-up health notes. {WORD}\n",
    "Areas/Health/Running/overview.md": "Running logs live here.\n",
    "Reference/Glossary.md": (
        "---\naliases:\n  - Terms\n---\nWords used in this sample. See [[Alpha Plan]].\n"
    ),
    "Reference/Big.md": "A long reference page.\n"
    + ("lorem ipsum dolor sit amet " * 2 + "\n") * BIG_REPEAT,
    "Resources/Broken front.md": "---\ntitle: [unclosed\n---\nFront matter that is not YAML.\n",
    "Archive/2025/Old note.md": "An archived note that points at [[Terms]].\n",
    ".obsidian/app.json": '{"theme": "sample"}\n',
    ".trash/Deleted.md": f"Deleted sample note. {WORD}\n",
}
AREAS = ("Archive", "Areas", "Projects", "Reference", "Resources")


def write_vault(root: Path, notes: dict[str, str] = NOTES) -> Path:
    """Write the vault under `root` and return it."""
    for relative, body in notes.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")
    return root


def snapshot(root: Path) -> dict[str, bytes]:
    """Every file under `root` and its bytes — to show a command left a folder as it was."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
