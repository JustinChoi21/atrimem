"""The Google Calendar bridge stays outside the core (ADR-024 ① · REQ-012 · REQ-034).

- The core (`atrium/`) and `ops/` never import the bridge.
- The bridge reaches Atrium only over MCP: it imports none of Atrium's store, service, app or CLI —
  only the shared contracts and the feed's pure filter.
- Third-party libraries sit in named adapter files; Google's library only in the session file.
- A default install has no Google library: it is only in the optional extra `gcal`.

`tests/test_import_rules.py` (the outbound-call rule of REQ-012) scans `atrium/` and `ops/` and is
unchanged — this file covers `integrations/`.
"""

import ast
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BRIDGE = REPO_ROOT / "integrations"
ATRIUM_ALLOWED = ("atrium.core.contracts", "atrium.core.domain.feed")
THIRD_PARTY_ALLOWED: dict[str, tuple[str, ...]] = {
    "mcp": ("integrations/gcal_sync/atrium_mcp.py",),
    "httpx2": ("integrations/gcal_sync/atrium_mcp.py",),
    "google": ("integrations/gcal_sync/google_session.py",),
    "google_auth_oauthlib": ("integrations/gcal_sync/google_oauth.py",),
    "keyring": ("integrations/gcal_sync/secret_store.py",),
    "anyio": ("integrations/gcal_sync/cli.py",),  # the MCP SDK's own async runtime
}
GOOGLE_PACKAGES = ("google-auth", "google-api-python-client", "google-auth-oauthlib")


def _imports(path: Path) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.module, node.lineno))
    return found


def _files(root: Path) -> list[Path]:
    return sorted(root.rglob("*.py"))


def test_the_core_and_ops_never_import_the_bridge() -> None:
    hits = [
        f"{path.relative_to(REPO_ROOT)}:{line}"
        for root in ("atrium", "ops")
        for path in _files(REPO_ROOT / root)
        for name, line in _imports(path)
        if name.split(".")[0] == "integrations"
    ]
    assert not hits, hits


def test_the_bridge_imports_only_atriums_contracts_and_the_feed_filter() -> None:
    hits = [
        f"{path.relative_to(REPO_ROOT)}:{line} imports {name}"
        for path in _files(BRIDGE)
        for name, line in _imports(path)
        if name.split(".")[0] == "atrium" and not name.startswith(ATRIUM_ALLOWED)
    ]
    assert not hits, hits


def test_the_bridges_third_party_imports_stay_in_their_adapter_files() -> None:
    hits: list[str] = []
    for path in _files(BRIDGE):
        rel = path.relative_to(REPO_ROOT).as_posix()
        for name, line in _imports(path):
            top = name.split(".")[0]
            if top in sys.stdlib_module_names or top in ("atrium", "integrations"):
                continue
            if rel not in THIRD_PARTY_ALLOWED.get(top, ()):
                hits.append(f"{rel}:{line} imports {top}")
    assert not hits, hits


def test_google_libraries_are_only_in_the_optional_extra() -> None:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    default = " ".join(project["dependencies"])
    assert not any(name in default for name in GOOGLE_PACKAGES)
    assert any(dep.startswith("google-auth") for dep in project["optional-dependencies"]["gcal"])
    lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
    # the distribution name from pyproject: `atrium` here, `atrimem` in the public export
    (atrium,) = [p for p in lock["package"] if p["name"] == project["name"]]
    default_names = {d["name"] for d in atrium["dependencies"]}
    assert not default_names & set(GOOGLE_PACKAGES)
    extra = {d["name"] for d in atrium["optional-dependencies"]["gcal"]}
    assert {"google-auth", "google-auth-oauthlib", "keyring"} <= extra
    assert "keyring" not in default_names
