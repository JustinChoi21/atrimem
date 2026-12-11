"""The commit the code runs from (issue 174): read from synthetic git files, never a process —
and, where there is no checkout (the container image — issue 177), from the build's file."""

from pathlib import Path

import pytest

from atrium.app.checkout import BUILD_COMMIT_FILE, head_commit, running_commit, short_commit

COMMIT = "311bca6" + "0" * 33  # a synthetic 40-hex object name
OTHER = "97aecd5a" + "1" * 32
BRANCH = "refs/heads/dev"


def _git(root: Path, head: str) -> Path:
    git_dir = root / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True)
    (git_dir / "HEAD").write_text(head + "\n", encoding="utf-8")
    return git_dir


def test_a_detached_head_holds_the_commit(tmp_path: Path) -> None:
    _git(tmp_path, COMMIT)
    assert head_commit(tmp_path) == COMMIT
    assert short_commit(COMMIT) == "311bca6"


def test_a_branch_resolves_through_its_loose_ref(tmp_path: Path) -> None:
    git_dir = _git(tmp_path, f"ref: {BRANCH}")
    (git_dir / BRANCH).write_text(COMMIT + "\n", encoding="utf-8")
    (git_dir / "packed-refs").write_text(f"{OTHER} {BRANCH}\n", encoding="utf-8")
    assert head_commit(tmp_path) == COMMIT  # the loose ref is newer than the packed one


def test_a_branch_resolves_through_packed_refs(tmp_path: Path) -> None:
    git_dir = _git(tmp_path, f"ref: {BRANCH}")
    packed = f"# pack-refs with: peeled fully-peeled sorted\n{OTHER} refs/heads/main\n"
    packed += f"{COMMIT} {BRANCH}\n^{OTHER}\n"
    (git_dir / "packed-refs").write_text(packed, encoding="utf-8")
    assert head_commit(tmp_path) == COMMIT


@pytest.mark.parametrize("absolute", [True, False])
def test_a_linked_worktree_follows_its_git_file_to_the_shared_refs(
    tmp_path: Path, absolute: bool
) -> None:
    main = _git(tmp_path / "main", COMMIT)  # the main checkout's own HEAD is not the worktree's
    (main / BRANCH).write_text(OTHER + "\n", encoding="utf-8")
    worktree_dir = main / "worktrees" / "wt"
    worktree_dir.mkdir(parents=True)
    (worktree_dir / "HEAD").write_text(f"ref: {BRANCH}\n", encoding="utf-8")
    (worktree_dir / "commondir").write_text("../..\n", encoding="utf-8")
    checkout = tmp_path / "wt"
    checkout.mkdir()
    pointer = worktree_dir if absolute else Path("..") / "main" / ".git" / "worktrees" / "wt"
    (checkout / ".git").write_text(f"gitdir: {pointer}\n", encoding="utf-8")
    assert head_commit(checkout) == OTHER


def test_not_a_checkout_gives_no_commit(tmp_path: Path) -> None:
    (tmp_path / "atrium").mkdir()  # a wheel install: site-packages has no `.git`
    assert head_commit(tmp_path) is None


@pytest.mark.parametrize(
    "head",
    [
        "",
        "not-a-hash",
        "ref: refs/heads/missing",
        "ref: refs/heads/../../../outside",
        "ref: HEAD",
    ],
)
def test_anything_unreadable_gives_no_commit_rather_than_an_error_or_a_guess(
    tmp_path: Path, head: str
) -> None:
    _git(tmp_path, head)
    assert head_commit(tmp_path) is None


def test_a_broken_git_file_or_ref_gives_no_commit(tmp_path: Path) -> None:
    (tmp_path / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
    assert head_commit(tmp_path) is None
    other = tmp_path / "other"
    git_dir = _git(other, f"ref: {BRANCH}")
    (git_dir / BRANCH).write_bytes(b"\xff\xfe")  # not text
    assert head_commit(other) is None


# -- the image's build commit (issue 177) ---------------------------------------------------------


def _installed(root: Path, build_commit: str | None) -> Path:
    """`root` laid out like site-packages: the package, and the build's file when given."""
    package = root / "atrium"
    package.mkdir(parents=True)
    if build_commit is not None:
        (package / BUILD_COMMIT_FILE).write_text(build_commit + "\n", encoding="utf-8")
    return package


def test_not_a_checkout_with_a_build_commit_gives_that_commit(tmp_path: Path) -> None:
    package = _installed(tmp_path, COMMIT)
    assert running_commit(tmp_path, package) == COMMIT
    assert short_commit(COMMIT) == "311bca6"  # the build line: v{version} · 311bca6


@pytest.mark.parametrize(
    "written", [None, "", "311bca6", "unknown", COMMIT.upper(), COMMIT + "0", f"{COMMIT} extra"]
)
def test_a_missing_or_malformed_build_commit_gives_no_commit(
    tmp_path: Path, written: str | None
) -> None:
    package = _installed(tmp_path, written)  # the build line then shows the version alone
    assert running_commit(tmp_path, package) is None


def test_a_checkout_answers_from_git_whatever_the_build_file_says(tmp_path: Path) -> None:
    package = _installed(tmp_path, OTHER)
    _git(tmp_path, COMMIT)
    assert running_commit(tmp_path, package) == COMMIT


def test_an_unreadable_checkout_does_not_fall_back_to_the_build_file(tmp_path: Path) -> None:
    package = _installed(tmp_path, OTHER)
    _git(tmp_path, "not-a-hash")
    assert running_commit(tmp_path, package) is None
