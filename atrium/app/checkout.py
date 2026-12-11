"""The commit the code runs from (issue 174) — read from the checkout's git files, no process.

Atrium is deployed by checking out a `dev` commit (ADR-015) and the package version stays the same
across many deploys, so the console's build line shows the commit next to the version. This
reads `.git/HEAD` once at start-up: a detached HEAD holds the hash; a branch ref resolves through
the loose ref file or `packed-refs`; a linked worktree's `.git` is a file naming its git dir, whose
`commondir` holds the shared refs. Anything else — a wheel install, a broken or unusual
checkout — is None: never an error, never a guess.

The container image (issue 177) has no `.git`: its build writes the commit into `BUILD_COMMIT`
beside this package (`ops/deploy/Dockerfile`). `running_commit` reads that file only when the code
does not run from a git checkout — a checkout always answers from git — and keeps it only when it
is a full commit hash.
"""

import re
from pathlib import Path

SHORT = 7  # `git rev-parse --short`'s usual length
_HASH = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")  # SHA-1 or SHA-256 object names
_GITDIR = "gitdir:"
BUILD_COMMIT_FILE = "BUILD_COMMIT"  # written by the image build, beside the installed package
_REF = "ref:"


def head_commit(root: Path) -> str | None:
    """The full commit hash `root`'s checkout has at HEAD, or None when it cannot be read."""
    try:
        git_dir = _git_dir(root)
        if git_dir is None:
            return None
        head = _read(git_dir / "HEAD")
        if head is None:
            return None
        if _HASH.fullmatch(head):
            return head
        if not head.startswith(_REF):
            return None
        return _resolve(_common_dir(git_dir), head[len(_REF) :].strip())
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def running_commit(root: Path, package_dir: Path) -> str | None:
    """The commit the running code was built from: git's HEAD when `root` is a checkout (a `.git`
    there, readable or not), else the hash the image build left in `package_dir`."""
    if (root / ".git").exists():
        return head_commit(root)
    return build_commit(package_dir)


def build_commit(package_dir: Path) -> str | None:
    """The full hash in `package_dir/BUILD_COMMIT`, or None when it is absent or not a hash."""
    try:
        text = _read(package_dir / BUILD_COMMIT_FILE)
    except (OSError, UnicodeDecodeError):
        return None
    return text if text is not None and _HASH.fullmatch(text) else None


def short_commit(commit: str) -> str:
    return commit[:SHORT]


def _git_dir(root: Path) -> Path | None:
    """`root/.git` itself, or the directory a linked worktree's `.git` file points at."""
    dot_git = root / ".git"
    if dot_git.is_dir():
        return dot_git
    pointer = _read(dot_git) if dot_git.is_file() else None
    if pointer is None or not pointer.startswith(_GITDIR):
        return None
    target = Path(pointer[len(_GITDIR) :].strip())
    git_dir = target if target.is_absolute() else root / target
    return git_dir if git_dir.is_dir() else None


def _common_dir(git_dir: Path) -> Path:
    """Where the refs live: a linked worktree's git dir names it in `commondir`."""
    common = _read(git_dir / "commondir")
    if common is None:
        return git_dir
    path = Path(common)
    return path if path.is_absolute() else git_dir / path


def _resolve(common: Path, ref: str) -> str | None:
    if not ref.startswith("refs/") or ".." in ref.split("/"):
        return None
    loose = _read(common / ref)
    if loose is not None:
        return loose if _HASH.fullmatch(loose) else None
    packed = _read(common / "packed-refs")
    for line in (packed or "").splitlines():
        if line.startswith(("#", "^")):
            continue
        name, _, value = line.partition(" ")
        if value.strip() == ref:
            return name if _HASH.fullmatch(name) else None
    return None


def _read(path: Path) -> str | None:
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8").strip()
