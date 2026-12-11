"""The quick note screen `GET /capture` (SCR-096 · #134 · ADR-022): one field and Save, the sign-in
round trip, the words the script shows, the home-screen manifest and icons. Synthetic data only.

The app is assembled the way `atrium serve` does (`atrium.app.wiring.assemble`) on a synthetic data
folder whose config names the inbox page; the member signs in with a synthetic password.
"""

import json
import re
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from auth_samples import Clock, synthetic_password
from starlette.testclient import TestClient

from atrium.app.web.assets import STATIC_DIR, static_assets
from atrium.app.web.capture import SCREEN_SECRET_KINDS
from atrium.app.web.security import CSRF_FIELD
from atrium.app.wiring import Assembled, assemble
from atrium.cli.main import main
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.contracts.records import Command, Via

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"  # the example config's server.base_url
ADMIN, ADMIN_EMAIL = "P-1", "alex@example.com"  # the example config's bootstrap admin
INBOX = "W-1"
NOTE = "Ask the landlord about the window latch"
MANIFEST = STATIC_DIR / "capture.webmanifest"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _folder(tmp_path: Path, inbox: str | None) -> DataFolder:
    assert main(["--data", str(tmp_path), "init"]) == 0
    folder = DataFolder(tmp_path)
    if inbox is not None:
        config = folder.config_file.read_text(encoding="utf-8")
        config = config.replace("\n[capture]\n", f'\n[capture]\ninbox = "{inbox}"\n')
        folder.config_file.write_text(config, encoding="utf-8")
    return folder


def _built(tmp_path: Path, inbox: str | None) -> Assembled:
    built = assemble(_folder(tmp_path, inbox), Clock())
    command = Command(
        cmd="test-inbox", action="page.create", actor=ADMIN, via=Via.CLI,
        args={"title": "Inbox", "body": ""},
    )  # fmt: skip
    assert built.service.apply(command).target == INBOX
    link = built.accounts.issue_link(ADMIN, ADMIN)
    assert built.accounts.redeem_link(link.token, synthetic_password()) is not None
    return built


@pytest.fixture
def assembled(tmp_path: Path) -> Iterator[Assembled]:
    built = _built(tmp_path, INBOX)
    yield built
    built.service.conn.close()


@pytest.fixture
def client(assembled: Assembled) -> Iterator[TestClient]:
    with TestClient(assembled.console.app(), base_url=BASE_URL) as test_client:
        yield test_client


def _form_csrf(html: str) -> str:
    found = re.search(rf'name="{CSRF_FIELD}" value="([^"]+)"', html)
    assert found is not None
    return found.group(1)


def _sign_in(client: TestClient, target: str) -> Any:
    csrf = _form_csrf(client.get("/login").text)
    data = {
        "email": ADMIN_EMAIL,
        "password": synthetic_password(),
        "next": target,
        CSRF_FIELD: csrf,
    }
    return client.post("/login", data=data, follow_redirects=False)


def test_a_stranger_is_sent_to_sign_in_and_comes_back_to_the_screen(client: TestClient) -> None:
    stranger = client.get("/capture", follow_redirects=False)
    assert stranger.status_code == 303
    assert stranger.headers["location"] == "/login?next=%2Fcapture"
    login = client.get(stranger.headers["location"])
    assert 'name="next" value="/capture"' in login.text
    signed_in = _sign_in(client, "/capture")
    assert (signed_in.status_code, signed_in.headers["location"]) == (303, "/capture")
    assert client.get("/capture").status_code == 200


def test_the_screen_is_one_focused_field_and_save_and_its_note_lands_under_the_inbox(
    client: TestClient, assembled: Assembled
) -> None:
    _sign_in(client, "/capture")
    screen = client.get("/capture")
    html = screen.text
    assert screen.headers["cache-control"] == "no-store"
    assert html.count("<textarea") == 1 and "autofocus" in html
    assert html.count('type="submit"') == 1
    assert '<label class="visually-hidden" for="capture-text">Note</label>' in html
    assert 'class="sidebar"' not in html  # outside the shell: writing comes first
    sent = client.post(
        "/capture",
        json={"text": NOTE, "source": "web"},
        headers={"X-CSRF-Token": _form_csrf(html), "Idempotency-Key": "draft-1"},
    )
    assert sent.status_code == 201
    made = assembled.service.read(ADMIN, Via.CLI, "page.get", {"id": sent.json()["id"]})
    assert isinstance(made, dict)
    fields = made["fields"]
    assert isinstance(fields, dict) and fields["parent"] == INBOX


def test_the_screen_loads_only_its_own_files_with_no_inline_script_or_style(
    client: TestClient,
) -> None:
    _sign_in(client, "/capture")
    html = client.get("/capture").text
    assert "<script>" not in html and "style=" not in html  # CSP
    scripts = re.findall(r'<script src="([^"]+)" defer></script>', html)
    assert scripts == [static_assets().url("capture.js")]
    links = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
    assert len(links) == 6  # manifest · two icons · two style sheets · the script
    for path in links:
        name = path.removeprefix("/static/").split("?")[0]
        assert path == static_assets().url(name)  # versioned (issue #137)
        assert client.get(path).status_code == 200, path


def test_the_script_gets_the_words_for_every_answer_from_the_catalog(client: TestClient) -> None:
    _sign_in(client, "/capture")
    html = client.get("/capture").text
    for name in ("saved", "secret", "invalid", "limit", "offline", "signed-out", "failed"):
        assert re.search(rf'data-{name}="[^"]+"', html), name
    assert "{kinds}" in html and "{status}" in html  # filled in by capture.js
    for kind in SCREEN_SECRET_KINDS:
        assert f'data-kind="{kind}"' in html
    assert 'data-sign-in-href="/login?next=%2Fcapture"' in html


def test_the_screen_is_404_when_capture_is_off_and_hidden_from_strangers(tmp_path: Path) -> None:
    built = _built(tmp_path, None)
    try:
        with TestClient(built.console.app(), base_url=BASE_URL) as test_client:
            assert test_client.get("/capture", follow_redirects=False).status_code == 401
            _sign_in(test_client, "/")
            assert test_client.get("/capture").status_code == 404
            assert "Quick note" not in test_client.get("/pages").text
    finally:
        built.service.conn.close()


def test_the_pages_screen_links_to_the_quick_note(client: TestClient) -> None:
    _sign_in(client, "/pages")
    assert '<a href="/capture">Quick note →</a>' in client.get("/pages").text


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == PNG_SIGNATURE and data[12:16] == b"IHDR"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_the_manifest_opens_the_screen_standalone_with_icons_of_the_sizes_it_names(
    client: TestClient,
) -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest["start_url"] == "/capture" and manifest["display"] == "standalone"
    assert manifest["start_url"].startswith(manifest["scope"])  # sign-in stays in the app
    assert manifest["name"] and manifest["short_name"]
    purposes = {icon["purpose"] for icon in manifest["icons"]}
    assert purposes == {"any", "maskable"}
    for icon in manifest["icons"]:
        width, height = (int(n) for n in icon["sizes"].split("x"))
        assert _png_size(STATIC_DIR / Path(icon["src"]).name) == (width, height)
    assert {"192x192", "512x512"} <= {icon["sizes"] for icon in manifest["icons"]}
    assert _png_size(STATIC_DIR / "capture-icon-180.png") == (180, 180)  # apple-touch-icon
    served = client.get("/static/capture.webmanifest")
    assert served.headers["content-type"].startswith("application/manifest+json")
