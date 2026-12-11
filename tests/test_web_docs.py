"""Project docs in the console (SCR-095 · REQ-087 · issue #49) — synthetic doc trees only.

The setting is off by default (every `/docs` path 404, no sidebar item); on, only signed-in members
see the docs; nothing outside the three folders can be sent; no docs response may be framed, and the
dashboard's files are sent inert — no script of theirs runs on the console's origin (issue #198).
"""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from web_samples import DANA, SAM, SESSION_COOKIE, cookie_auth, synthetic_settings

from atrium.app.web.docs import DocsLibrary, doc_link, render_doc
from atrium.app.web.security import DOCS_INERT_POLICY
from atrium.app.web.viewer import Viewer
from atrium.app.wiring import DOCS_DIR, build_console
from atrium.core.config.loader import parse_config
from atrium.core.i18n import Catalog

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"
DOC_PATHS = (
    "/docs",
    "/docs/index",
    "/docs/derived/",
    "/docs/derived/index.html",
    "/docs/derived/page.html",
    "/docs/official/GUIDE.md",
    "/docs/decisions/ADR-001-example.md",
)
GUIDE = """# Example guide

> **유형**: 정본-스펙 · **정본여부**: 정본 · **갱신**: 2026-11-22

See [the decision](../decisions/ADR-001-example.md#why) and [outside](../../secret.md).

| Name | Value |
|---|---|
| `a|b` | **bold** |
| plain \\| pipe | <script>x()</script> |

```
| not | a table |
|---|---|
[kept](../decisions/ADR-001-example.md)
```
"""
# A dashboard page a contribution has slipped scripts into: it is still sent, but inert.
PAGE = """<!doctype html>
<head><title>Example &amp; page</title><script src="assets/app.js"></script></head>
<body><p>Example page</p><script>document.title = "x"</script>
<svg><title>A figure title, not the page title</title></svg></body>
"""
MakeDocsClient = Callable[..., TestClient]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def docs_root(tmp_path: Path) -> Path:
    """A synthetic `docs/` with the three folders, plus files that must never be sent."""
    root = tmp_path / "repo" / "docs"
    _write(root / "derived" / "index.html", "<!doctype html><title>Example hub</title>")
    _write(root / "derived" / "page.html", PAGE)
    _write(root / "derived" / "untitled.html", "<!doctype html><p>No title</p>")
    _write(root / "derived" / "assets" / "app.js", "console.log('example');")
    _write(root / "derived" / "assets" / "style.css", "body { margin: 0; }")
    _write(root / "derived" / "assets" / "figure.svg", "<svg xmlns='http://www.w3.org/2000/svg'/>")
    _write(root / "derived" / "notes.txt", "not an allowed type")
    _write(root / "derived" / "README.md", "# Not served from derived")
    _write(root / "derived" / ".hidden.html", "<p>hidden</p>")
    _write(root / "derived" / "drafts" / "draft.html", "<p>draft</p>")
    _write(root / "official" / "GUIDE.md", GUIDE)
    _write(root / "official" / "notes.txt", "not markdown")
    _write(root / "decisions" / "ADR-001-example.md", "# ADR-001 Example decision\n\nBody.\n")
    _write(
        root / "decisions" / "ADR-002-summary-first.md",
        "> 요약: an example summary.\n\n## ADR-002: Summary first\nStatus: Accepted\n",
    )
    _write(root / "handoffs" / "note.md", "# Not one of the three folders\n")
    _write(tmp_path / "repo" / "secret.md", "# SECRET outside docs\n")
    _write(tmp_path / "repo" / "secret.html", "<p>SECRET outside docs</p>")
    return root


@pytest.fixture
def make_docs_client(catalog: Catalog, docs_root: Path) -> Iterator[MakeDocsClient]:
    clients: list[TestClient] = []

    def make(signed_in: Viewer | None = None, docs: bool = True) -> TestClient:
        auth = cookie_auth({v.id: v for v in (DANA, SAM)})
        library = DocsLibrary(docs_root) if docs else None
        console = build_console(synthetic_settings(), catalog, auth, docs=library)
        client = TestClient(console.app(), base_url=BASE_URL)
        if signed_in is not None:
            client.cookies.set(SESSION_COOKIE, signed_in.id)
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.close()


# -- the setting ----------------------------------------------------------------------------------


def test_docs_are_off_unless_the_config_switches_them_on() -> None:
    raw = {"company": {"name": "Example Co"}, "server": {"base_url": BASE_URL}}
    assert parse_config(raw).docs.enabled is False
    assert parse_config(raw | {"docs": {"enabled": True}}).docs.enabled is True


@pytest.mark.parametrize("path", DOC_PATHS)
def test_with_docs_off_every_docs_path_is_not_found(
    make_docs_client: MakeDocsClient, path: str
) -> None:
    response = make_docs_client(DANA, docs=False).get(path, follow_redirects=False)
    assert response.status_code == 404


def test_with_docs_off_the_sidebar_has_no_docs_item(make_docs_client: MakeDocsClient) -> None:
    page = make_docs_client(DANA, docs=False).get("/").text
    assert 'href="/docs/index"' not in page


@pytest.mark.parametrize("path", DOC_PATHS)
def test_a_stranger_is_sent_to_sign_in(make_docs_client: MakeDocsClient, path: str) -> None:
    response = make_docs_client().get(path, follow_redirects=False)
    assert response.status_code == 401
    assert "Sign in required" in response.text and "/login?next=%2Fdocs" in response.text
    assert "Example" not in response.text


# -- what a member sees ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/docs", "/docs/derived/", "/docs/derived/index.html"])
def test_docs_and_the_old_hub_address_open_the_docs_list(
    make_docs_client: MakeDocsClient, path: str
) -> None:
    response = make_docs_client(SAM).get(path, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/docs/index#docs-dashboard"


DASHBOARD_FILES = [
    ("/docs/derived/page.html", "text/html"),
    ("/docs/derived/untitled.html", "text/html"),
    ("/docs/derived/assets/style.css", "text/css"),
    ("/docs/derived/assets/figure.svg", "image/svg+xml"),
]


@pytest.mark.parametrize(("path", "kind"), DASHBOARD_FILES)
def test_dashboard_files_are_sent_with_their_type(
    make_docs_client: MakeDocsClient, path: str, kind: str
) -> None:
    response = make_docs_client(DANA).get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(kind)
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


# -- dashboard files are inert on the console's origin (issue #198) -------------------------------


def _directives(policy: str) -> dict[str, str]:
    parts = (part.strip().split(" ", 1) for part in policy.split(";"))
    return {part[0]: part[1] if len(part) > 1 else "" for part in parts}


def test_the_inert_policy_blocks_every_script_and_form_and_sandboxes_the_page() -> None:
    directives = _directives(DOCS_INERT_POLICY)
    assert directives["script-src"] == "'none'"
    assert directives["form-action"] == "'none'"
    assert directives["object-src"] == "'none'"
    assert directives["frame-ancestors"] == "'none'"
    # The sandbox keeps the origin only so the stylesheet requests carry the session cookie; with
    # no `allow-scripts` (nor forms · popups · top navigation) nothing can use it.
    assert directives["sandbox"] == "allow-same-origin"


@pytest.mark.parametrize(("path", "kind"), DASHBOARD_FILES)
def test_a_dashboard_file_never_runs_script_on_the_console_origin(
    make_docs_client: MakeDocsClient, path: str, kind: str
) -> None:
    response = make_docs_client(DANA).get(path)
    assert response.headers["content-security-policy"] == DOCS_INERT_POLICY
    assert response.headers["x-frame-options"] == "DENY"


def test_a_page_with_slipped_in_scripts_is_sent_as_written_but_inert(
    make_docs_client: MakeDocsClient,
) -> None:
    response = make_docs_client(DANA).get("/docs/derived/page.html")
    assert response.text == PAGE  # not rewritten: the browser refuses to run it
    assert _directives(response.headers["content-security-policy"])["script-src"] == "'none'"


@pytest.mark.parametrize("path", ["/docs/derived/assets/app.js", "/docs/derived/nav.mjs"])
def test_dashboard_scripts_are_never_sent(make_docs_client: MakeDocsClient, path: str) -> None:
    response = make_docs_client(DANA).get(path)
    assert response.status_code == 404 and "example" not in response.text


def test_the_docs_list_shows_the_dashboard_documents_and_decisions(
    make_docs_client: MakeDocsClient,
) -> None:
    page = make_docs_client(DANA).get("/docs/index").text
    assert 'href="/docs/derived/page.html">Example &amp; page</a>' in page
    assert 'href="/docs/derived/untitled.html">untitled.html</a>' in page
    assert "/docs/derived/index.html" not in page and 'href="/docs/derived/"' not in page
    assert 'href="/docs/official/GUIDE.md">Example guide</a>' in page
    assert 'href="/docs/decisions/ADR-001-example.md">ADR-001 Example decision</a>' in page
    assert 'href="/docs/decisions/ADR-002-summary-first.md">ADR-002: Summary first</a>' in page
    assert "notes.txt" not in page and "Not one of the three folders" not in page
    assert 'href="/docs/index" aria-current="page"' in page  # the sidebar item


def test_a_document_is_drawn_in_the_console_read_only(make_docs_client: MakeDocsClient) -> None:
    response = make_docs_client(SAM).get("/docs/official/GUIDE.md")
    assert response.status_code == 200
    page = response.text
    assert "<h1>Example guide</h1>" in page and "docs/official/GUIDE.md" in page
    assert '<a href="/docs/decisions/ADR-001-example.md#why">the decision</a>' in page
    assert 'href="/docs/index#docs-dashboard"' in page
    assert 'href="/docs/index" aria-current="page"' in page
    assert "<table>" in page and "<script>x()" not in page and "&lt;script&gt;" in page
    assert "<form" not in page.split('id="main"')[1]  # nothing to edit


def test_an_adr_takes_its_heading_after_the_summary_as_the_title(
    make_docs_client: MakeDocsClient,
) -> None:
    page = make_docs_client(DANA).get("/docs/decisions/ADR-002-summary-first.md").text
    assert "<h1>ADR-002: Summary first</h1>" in page and "an example summary." in page
    assert "<h2>ADR-002" not in page and "<h3>ADR-002" not in page


def test_hard_wrapped_lines_are_joined_but_blocks_stay_apart() -> None:
    text = "A paragraph\nwrapped here.\n\n- An item\n  wrapped too.\n- Next\n## Head\nAfter head\n"
    html = render_doc(text, "official")
    assert "<p>A paragraph wrapped here.</p>" in html
    assert "<li>An item wrapped too.</li><li>Next</li>" in html
    assert "<h3>Head</h3><p>After head</p>" in html


def test_relative_links_stay_inside_the_doc_folders() -> None:
    assert doc_link("official", "SCREENS.md") == "/docs/official/SCREENS.md"
    assert doc_link("official", "../decisions/README.md") == "/docs/decisions/README.md"
    assert doc_link("decisions", "../derived/index.html#x") == "/docs/derived/index.html#x"
    for outside in ("../../secret.md", "../handoffs/note.md", "/etc/passwd", "https://x.test"):
        assert doc_link("official", outside) is None


def test_tables_keep_code_pipes_and_skip_code_fences() -> None:
    html = render_doc(GUIDE, "official")
    assert "<td><code>a|b</code></td><td><strong>bold</strong></td>" in html
    assert "<td>plain | pipe</td>" in html
    assert html.count("<table>") == 1  # the fenced one stays code
    assert "[kept](../decisions/ADR-001-example.md)" in html  # links in code are left as written
    assert "[outside](../../secret.md)" in html  # a link out of the folders stays text


# -- nothing outside the three folders ------------------------------------------------------------

ESCAPES = (
    "/docs/derived/%2e%2e/official/GUIDE.md",
    "/docs/derived/..%2f..%2fsecret.html",
    "/docs/derived/%2e%2e%2f%2e%2e%2fsecret.html",
    "/docs/derived/%2fetc%2fpasswd",
    "/docs/derived//etc/hosts",
    "/docs/derived/assets/..%2f..%2f..%2fsecret.html",
    "/docs/official/..%2f..%2fsecret.md",
    "/docs/official/%2e%2e%2fsecret.md",
    "/docs/decisions/..%5c..%5csecret.md",
    "/docs/derived/notes.txt",
    "/docs/derived/README.md",
    "/docs/derived/.hidden.html",
    "/docs/derived/drafts/draft.html",
    "/docs/official/notes.txt",
    "/docs/official/GUIDE",
    "/docs/official/GUIDE.md%00.html",
    "/docs/handoffs/note.md",
)


@pytest.mark.parametrize("path", ESCAPES)
def test_paths_out_of_the_folders_or_types_are_not_found(
    make_docs_client: MakeDocsClient, path: str
) -> None:
    response = make_docs_client(DANA).get(path, follow_redirects=False)
    assert response.status_code == 404
    assert "SECRET" not in response.text and "hidden" not in response.text


@pytest.mark.parametrize(
    "relative",
    ["../secret.html", "/etc/hosts", "a/../../secret.html", "", "./index.html", "a\\b.html"],
)
def test_the_library_refuses_unsafe_relative_paths(docs_root: Path, relative: str) -> None:
    assert DocsLibrary(docs_root).locate("derived", relative, frozenset({".html"})) is None


def test_symbolic_links_are_refused(make_docs_client: MakeDocsClient, docs_root: Path) -> None:
    outside = docs_root.parent
    (docs_root / "derived" / "link.html").symlink_to(outside / "secret.html")
    (docs_root / "derived" / "linked").symlink_to(outside, target_is_directory=True)
    (docs_root / "official" / "LINK.md").symlink_to(outside / "secret.md")
    client = make_docs_client(DANA)
    for path in (
        "/docs/derived/link.html",
        "/docs/derived/linked/secret.html",
        "/docs/official/LINK.md",
    ):
        response = client.get(path)
        assert response.status_code == 404 and "SECRET" not in response.text
    listed = client.get("/docs/index").text
    assert "LINK.md" not in listed and "link.html" not in listed


def test_a_linked_doc_folder_is_refused(tmp_path: Path, docs_root: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _write(elsewhere / "page.html", "<p>elsewhere</p>")
    root = tmp_path / "linked-docs"
    root.mkdir()
    (root / "derived").symlink_to(elsewhere, target_is_directory=True)
    assert DocsLibrary(root).asset("page.html") is None


# -- framing --------------------------------------------------------------------------------------


def test_no_docs_response_may_be_framed(make_docs_client: MakeDocsClient) -> None:
    client = make_docs_client(DANA)
    paths = ("/", "/docs/index", "/docs/official/GUIDE.md", "/docs/derived/page.html")
    for path in (*paths, "/docs/derived/notes.txt", "/docs/derived/assets/style.css"):
        response = client.get(path)
        policy = _directives(response.headers["content-security-policy"])
        assert policy["frame-ancestors"] == "'none'"
        assert response.headers["x-frame-options"] == "DENY"


# -- the checkout's own docs ----------------------------------------------------------------------


def test_the_checkout_docs_are_served_when_switched_on(catalog: Catalog) -> None:
    auth = cookie_auth({DANA.id: DANA})
    console = build_console(synthetic_settings(), catalog, auth, docs=DocsLibrary(DOCS_DIR))
    with TestClient(console.app(), base_url=BASE_URL) as client:
        client.cookies.set(SESSION_COOKIE, DANA.id)
        listed = client.get("/docs/index").text
        assert 'href="/docs/derived/overview.html"' in listed
        assert "/docs/derived/index.html" not in listed
        overview = client.get("/docs/derived/overview.html")
        assert overview.status_code == 200
        assert overview.headers["content-security-policy"] == DOCS_INERT_POLICY
        assert client.get("/docs/derived/assets/style.css").status_code == 200
        assert client.get("/docs/derived/assets/nav.js").status_code == 404
        requirements = client.get("/docs/official/REQUIREMENTS.md")
        assert requirements.status_code == 200 and "<table>" in requirements.text
        assert client.get("/docs/decisions/README.md").status_code == 200
