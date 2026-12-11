"""`python -m atrium.cli` is the CLI entry point; `python -m ops.atrium` stays a thin shim for one
release so a launchd plist written before the move keeps working until `install.sh` rewrites it
(#144). The installed package also has the `atrium` console script (#145)."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import atrium.cli.main as cli
import ops.atrium as shim
from atrium.app.wiring import app_version

REPO_ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.integration


def test_the_old_entry_point_runs_the_same_main() -> None:
    assert shim.main is cli.main


@pytest.mark.parametrize("module", ["atrium.cli", "ops.atrium"])
def test_both_module_invocations_start_the_cli(module: str) -> None:
    done = subprocess.run(
        [sys.executable, "-m", module, "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "serve" in done.stdout and "restore-check" in done.stdout


@pytest.mark.parametrize("command", ["atrium", "atrimem"])
def test_the_installed_console_scripts_run_the_cli(command: str) -> None:
    """`uv sync` installs the project, so the venv has `atrium` (#145) and the public name's
    `atrimem` (issue 210) next to its python; each reports itself and the app version."""
    script = shutil.which(command, path=str(Path(sys.executable).parent))
    assert script is not None
    done = subprocess.run(
        [script, "--version"], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"{command} {app_version()}"
