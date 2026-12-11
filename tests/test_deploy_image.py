"""`ops/deploy/` image files (issue 177 · ADR-005): the build script, the Dockerfile, .dockerignore.

The script runs with `--dry-run` and a stand-in `docker` that only reports an architecture — nothing
is built here (CI's `image` workflow builds and smoke-tests the real image).
"""

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "ops" / "deploy" / "build-image.sh"
DOCKERFILE = (REPO / "ops" / "deploy" / "Dockerfile").read_text(encoding="utf-8")
WORKFLOW = (REPO / ".github" / "workflows" / "image.yml").read_text(encoding="utf-8")
VERSION = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
NEEDS_GIT_AND_BASH = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("bash") is None or not (REPO / ".git").exists(),
    reason="a git checkout with bash",
)


def _build(
    tmp_path: Path,
    *args: str,
    arch: str = "aarch64",
    script: Path = SCRIPT,
    cwd: Path | None = None,
    allow_dirty: bool = True,
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "docker"
    fake.write_text(f"#!/bin/sh\necho {arch}\n", encoding="utf-8")  # `docker version` only
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    flags = ["--dry-run", *(["--allow-dirty"] if allow_dirty else [])]
    return subprocess.run(
        ["bash", str(script), *flags, *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        check=False,
    )


def _builds(stdout: str) -> list[str]:
    return [line for line in stdout.splitlines() if line.startswith("+ git archive")]


@NEEDS_GIT_AND_BASH
def test_the_tag_is_the_version_and_the_short_commit_for_the_hosts_architecture(
    tmp_path: Path,
) -> None:
    head = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    done = _build(tmp_path)
    assert done.returncode == 0, done.stderr
    tag = re.search(r"^built atrium:(\S+)$", done.stdout, flags=re.M)
    assert tag is not None and re.fullmatch(rf"{re.escape(VERSION)}-{head[:7]}(-dirty)?", tag[1])
    builds = _builds(done.stdout)
    assert len(builds) == 1 and "--platform linux/arm64" in builds[0]
    assert "| docker build" in builds[0] and builds[0].endswith(" -")  # the tar is the context
    commit_arg = "" if tag[1].endswith("-dirty") else head  # a dirty tree carries no commit
    assert f"--build-arg ATRIUM_COMMIT={commit_arg} " in builds[0]


@NEEDS_GIT_AND_BASH
def test_both_architectures_are_built_and_saved_one_tarball_each(tmp_path: Path) -> None:
    done = _build(tmp_path, "--platform", "both", "--save", str(tmp_path / "out"))
    assert done.returncode == 0, done.stderr
    builds = _builds(done.stdout)
    saves = [line for line in done.stdout.splitlines() if line.startswith("+ docker save")]
    assert ["linux/amd64" in builds[0], "linux/arm64" in builds[1]] == [True, True]
    assert len(saves) == 2 and saves[0].split()[4].endswith("-amd64.tar")
    assert saves[1].split()[4].endswith("-arm64.tar")


@NEEDS_GIT_AND_BASH
def test_both_without_a_tarball_folder_is_refused(tmp_path: Path) -> None:
    done = _build(tmp_path, "--platform", "both")
    assert done.returncode == 2 and "needs --save" in done.stderr


def _scratch_checkout(tmp_path: Path) -> Path:
    """A tiny git checkout holding the script and committed build inputs."""
    repo = tmp_path / "repo"
    (repo / "ops" / "deploy").mkdir(parents=True)
    (repo / "atrium").mkdir()
    shutil.copy2(SCRIPT, repo / "ops" / "deploy" / "build-image.sh")
    (repo / "pyproject.toml").write_text('[project]\nversion = "9.8.7"\n', encoding="utf-8")
    (repo / "atrium" / "core.py").write_text("X = 1\n", encoding="utf-8")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    return repo


@NEEDS_GIT_AND_BASH
def test_a_changed_tracked_input_is_refused_but_untracked_files_are_not(tmp_path: Path) -> None:
    repo = _scratch_checkout(tmp_path)
    script = repo / "ops" / "deploy" / "build-image.sh"
    (repo / "atrium" / "stray.env").write_text("NOT=SHIPPED\n", encoding="utf-8")  # untracked
    clean = _build(tmp_path, script=script, allow_dirty=False)
    assert clean.returncode == 0, clean.stderr  # untracked files never reach the context
    assert "built atrium:9.8.7-" in clean.stdout and "-dirty" not in clean.stdout
    (repo / "atrium" / "core.py").write_text("X = 2\n", encoding="utf-8")
    dirty = _build(tmp_path, script=script, allow_dirty=False)
    assert dirty.returncode == 1 and "uncommitted changes" in dirty.stderr
    allowed = _build(tmp_path, script=script)
    assert allowed.returncode == 0 and "-dirty" in allowed.stdout
    assert "--build-arg ATRIUM_COMMIT= " in _builds(allowed.stdout)[0]


@NEEDS_GIT_AND_BASH
def test_a_relative_save_folder_is_where_the_script_was_run(tmp_path: Path) -> None:
    caller = tmp_path / "caller"
    caller.mkdir()
    done = _build(tmp_path, "--save", "out", cwd=caller)
    assert done.returncode == 0, done.stderr
    saved = re.search(r"^saved (\S+)$", done.stdout, flags=re.M)
    assert saved is not None and Path(saved[1]).parent == caller / "out"


def test_the_script_never_pushes_or_logs_in() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"docker\s+(push|login)|buildx .*--push", text)
    assert os.access(SCRIPT, os.X_OK)


def test_the_image_runs_one_serve_process_as_a_non_root_user_on_data() -> None:
    assert "ARG PYTHON_IMAGE=python:3.11-slim" in DOCKERFILE
    assert "FROM ${PYTHON_IMAGE}" in DOCKERFILE
    assert re.search(r"^USER atrium$", DOCKERFILE, flags=re.M)
    assert "ATRIUM_DATA=/data" in DOCKERFILE and "VOLUME /data" in DOCKERFILE
    assert "EXPOSE 8080" in DOCKERFILE and "HEALTHCHECK" in DOCKERFILE
    assert 'CMD ["serve", "--host", "0.0.0.0", "--port", "8080"]' in DOCKERFILE
    assert "install -y --no-install-recommends age" in DOCKERFILE  # sealed backups (ADR-020)
    assert "venv --without-pip" in DOCKERFILE and "--compile-bytecode" in DOCKERFILE
    assert "COPY docs" not in DOCKERFILE and "COPY tests" not in DOCKERFILE


def test_the_build_context_carries_only_the_wheels_inputs() -> None:
    lines = (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines()
    rules = [line for line in lines if line and not line.startswith("#")]
    assert rules[0] == "*"  # everything out, then the wheel's inputs back in
    allowed = {r for r in rules if r.startswith("!")}
    assert allowed == {"!pyproject.toml", "!uv.lock", "!.gitignore", "!atrium/"}
    assert "atrium/BUILD_COMMIT" in rules  # a stray file never stands in for the build's commit


def test_the_image_workflow_runs_only_for_image_inputs_and_never_pushes() -> None:
    triggers = WORKFLOW.split("\njobs:\n", 1)[0]
    assert "workflow_dispatch:" in triggers and "push:" not in triggers
    paths = set(re.findall(r'^      - "([^"]+)"$', triggers, flags=re.M))
    assert {
        "ops/deploy/Dockerfile",
        ".dockerignore",
        "ops/deploy/build-image.sh",
        "pyproject.toml",
        "uv.lock",
    } <= paths
    assert not re.search(r"docker\s+(push|login)|docker/login-action|push: true", WORKFLOW)
    assert re.search(r"^    timeout-minutes: \d+", WORKFLOW, flags=re.M)
    assert "packages: write" not in WORKFLOW


IMAGE_DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def test_the_base_images_are_pinned_to_a_digest() -> None:
    args = dict(re.findall(r"^ARG (\w+_IMAGE)=(\S+)$", DOCKERFILE, flags=re.M))
    assert set(args) == {"PYTHON_IMAGE", "UV_IMAGE"}
    assert all(IMAGE_DIGEST.search(ref) for ref in args.values()), args
    assert not re.search(r"^FROM (?!\$\{\w+_IMAGE\})", DOCKERFILE, flags=re.M)
