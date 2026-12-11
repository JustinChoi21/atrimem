"""`atrium/app/wiring.py` assembles the console from a synthetic data folder (ARCHITECTURE §2.1)."""

import re
import tomllib
from collections.abc import Callable
from importlib import metadata
from pathlib import Path

import pytest
from auth_samples import synthetic_password
from starlette.testclient import TestClient

import atrium.app.wiring as wiring
import atrium.cli.main as cli
from atrium.app.web.security import CSRF_FIELD
from atrium.app.wiring import (
    DOCS_DIR,
    DOCS_MISSING,
    REPO_ROOT,
    UNKNOWN_VERSION,
    app_distribution,
    app_version,
    assemble,
    checkout_docs,
)
from atrium.core.config.datafolder import prepare_data_folder, write_example_config
from atrium.core.contracts.datafolder import DataFolder
from atrium.core.store.migrate import code_version

pytestmark = pytest.mark.integration
BASE_URL = "https://atrium.example.com"  # the example config's server.base_url
ADMIN, ADMIN_EMAIL = "P-1", "alex@example.com"  # the example config's bootstrap admin
DOCS_PATHS = ("/docs/index", "/docs/official/RUNBOOK.md", "/docs/derived/overview.html")


def _workspace(root: Path) -> DataFolder:
    folder = DataFolder(root)
    prepare_data_folder(folder)
    write_example_config(folder)
    return folder


def _site_packages(root: Path) -> Path:
    """What `wiring.REPO_ROOT` is in a wheel install: site-packages, with no pyproject or docs."""
    (root / "atrium").mkdir(parents=True)
    return root


def test_assemble_migrates_and_serves_healthz_and_keeps_the_project_version(tmp_path: Path) -> None:
    folder = _workspace(tmp_path / "data")
    assembled = assemble(folder)
    try:
        version = assembled.service.conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == code_version()
        settings = assembled.console.settings
        assert settings.company_name == "Example Co"
        assert settings.type_routes["person"] == "/people"
        assert settings.version == app_version()  # for signed-in screens, not for `/healthz`
        assert assembled.docs_problem is None  # `[docs]` is off in the example config
        with TestClient(assembled.console.app()) as client:
            body = client.get("/healthz").json()
            assert body == {"status": "ok"}
            assert client.get("/").status_code == 401
            assert "Sign in" in client.get("/login").text
    finally:
        assembled.service.conn.close()


def test_the_version_comes_from_the_package_metadata() -> None:
    def not_installed(name: str) -> str:
        raise metadata.PackageNotFoundError(name)

    def installed_as(distribution: str) -> Callable[[str], str]:
        def lookup(name: str) -> str:
            if name != distribution:
                raise metadata.PackageNotFoundError(name)
            return "1.2.3"

        return lookup

    assert app_version(installed_as("atrium")) == "1.2.3"  # the code name's distribution
    assert app_version(installed_as("atrimem")) == "1.2.3"  # the public name's
    assert app_version(not_installed) == UNKNOWN_VERSION


def test_the_mcp_server_name_is_the_installed_distribution() -> None:
    def installed(*names: str) -> Callable[[str], str]:
        def lookup(name: str) -> str:
            if name not in names:
                raise metadata.PackageNotFoundError(name)
            return "1.2.3"

        return lookup

    assert app_distribution(installed("atrimem")) == "atrimem"
    assert app_distribution(installed("atrium")) == "atrium"
    assert app_distribution(installed("atrimem", "atrium")) == "atrimem"  # the public name first
    assert app_distribution(installed()) == "atrium"  # not installed: the code name


def test_the_checkout_install_reports_the_pyproject_version() -> None:
    """`uv sync` installs the checkout editable, so its metadata is pyproject's (#145)."""
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert app_version() == project["project"]["version"]


def test_docs_are_found_only_in_a_source_checkout(tmp_path: Path) -> None:
    assert checkout_docs(REPO_ROOT) == DOCS_DIR
    site = _site_packages(tmp_path / "site-packages")
    assert checkout_docs(site) is None
    (site / "docs").mkdir()  # a stray top-level `docs/` from another package is not ours
    assert checkout_docs(site) is None


def _docs_install(root: Path) -> DataFolder:
    """`atrium init` (the example admin) with `[docs] enabled = true`."""
    assert cli.main(["--data", str(root), "init"]) == cli.EXIT_OK
    folder = DataFolder(root)
    text = folder.config_file.read_text(encoding="utf-8")
    switched = text.replace("[docs]\nenabled = false", "[docs]\nenabled = true")
    assert switched != text
    folder.config_file.write_text(switched, encoding="utf-8")
    return folder


def _docs_statuses(folder: DataFolder) -> tuple[str | None, list[int]]:
    """Assemble, sign the admin in, and answer the docs warning and each docs path's status."""
    assembled = assemble(folder)
    try:
        link = assembled.accounts.issue_link(ADMIN, ADMIN)
        assert assembled.accounts.redeem_link(link.token, synthetic_password()) is not None
        with TestClient(assembled.console.app(), base_url=BASE_URL) as client:
            csrf = re.search(rf'name="{CSRF_FIELD}" value="([^"]+)"', client.get("/login").text)
            assert csrf is not None
            form = {"email": ADMIN_EMAIL, "password": synthetic_password(), CSRF_FIELD: csrf[1]}
            assert client.post("/login", data=form, follow_redirects=False).status_code == 303
            statuses = [client.get(path, follow_redirects=False).status_code for path in DOCS_PATHS]
        return assembled.docs_problem, statuses
    finally:
        assembled.service.conn.close()


def test_a_checkout_with_docs_on_shows_them_without_a_warning(tmp_path: Path) -> None:
    assert _docs_statuses(_docs_install(tmp_path / "data")) == (None, [200, 200, 200])


def test_a_wheel_install_with_docs_on_warns_at_start_and_docs_is_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _docs_install(tmp_path / "data")
    monkeypatch.setattr(wiring, "REPO_ROOT", _site_packages(tmp_path / "site-packages"))
    assert _docs_statuses(folder) == (DOCS_MISSING, [404, 404, 404])
    served: list[str] = []
    monkeypatch.setattr(cli, "serve", lambda _app, host, _port, _proxies: served.append(host))
    capsys.readouterr()
    assert cli.main(["--data", str(folder.root), "serve"]) == cli.EXIT_OK
    assert served == [cli.DEFAULT_HOST]
    assert f"WARNING: {DOCS_MISSING}" in capsys.readouterr().err


_THEME = re.compile(r'<html lang="[a-z]+" data-theme="([a-z]+)">')


def _theme(html: str) -> str:
    found = _THEME.search(html)
    assert found is not None
    return found.group(1)


def test_an_install_set_to_dark_reaches_every_screen_and_a_members_choice_wins(
    tmp_path: Path,
) -> None:
    """`[console] theme` through the real wiring (issue 165): public screens and a member with no
    choice are dark; a member's own choice (`user_prefs` `ui.theme`) wins."""
    root = tmp_path / "data"
    assert cli.main(["--data", str(root), "init"]) == cli.EXIT_OK  # the example admin
    folder = DataFolder(root)
    text = folder.config_file.read_text(encoding="utf-8")
    switched = text.replace('[console]\ntheme = "light"', '[console]\ntheme = "dark"')
    assert switched != text
    folder.config_file.write_text(switched, encoding="utf-8")
    assembled = assemble(folder)
    try:
        link = assembled.accounts.issue_link(ADMIN, ADMIN)
        assert assembled.accounts.redeem_link(link.token, synthetic_password()) is not None
        with TestClient(assembled.console.app(), base_url=BASE_URL) as client:
            login = client.get("/login").text
            assert _theme(login) == "dark"
            csrf = re.search(rf'name="{CSRF_FIELD}" value="([^"]+)"', login)
            assert csrf is not None
            form = {"email": ADMIN_EMAIL, "password": synthetic_password(), CSRF_FIELD: csrf[1]}
            assert client.post("/login", data=form, follow_redirects=False).status_code == 303
            assert _theme(client.get("/").text) == "dark"
            assembled.service.set_user_pref(ADMIN, "ui.theme", "light")
            assert _theme(client.get("/").text) == "light"
    finally:
        assembled.service.conn.close()


def test_the_commit_is_read_once_at_start_up_and_shown_only_when_signed_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue 174 through the real wiring: the checkout's HEAD is read when the app is assembled,
    never per request; the build line is on signed-in pages, and no public page has it (#32)."""
    commit = "311bca6" + "0" * 33
    reads: list[Path] = []

    def read_head(root: Path, _package_dir: Path) -> str:
        reads.append(root)
        return commit

    monkeypatch.setattr(wiring, "running_commit", read_head)
    root = tmp_path / "data"
    assert cli.main(["--data", str(root), "init"]) == cli.EXIT_OK  # the example admin
    folder = DataFolder(root)
    assembled = assemble(folder)
    try:
        assert reads == [REPO_ROOT] and assembled.console.settings.commit == commit
        link = assembled.accounts.issue_link(ADMIN, ADMIN)
        with TestClient(assembled.console.app(), base_url=BASE_URL) as client:
            public = [client.get(p).text for p in ("/login", f"/invite/{link.token}", "/")]
            for html in public:
                assert app_version() not in html and commit[:7] not in html
            assert assembled.accounts.redeem_link(link.token, synthetic_password()) is not None
            login = client.get("/login").text
            csrf = re.search(rf'name="{CSRF_FIELD}" value="([^"]+)"', login)
            assert csrf is not None
            form = {"email": ADMIN_EMAIL, "password": synthetic_password(), CSRF_FIELD: csrf[1]}
            assert client.post("/login", data=form, follow_redirects=False).status_code == 303
            for _ in range(2):
                assert f"v{app_version()} · 311bca6</span></p>" in client.get("/").text
        assert len(reads) == 1
    finally:
        assembled.service.conn.close()
