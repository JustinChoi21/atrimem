"""개발 도구 진입점의 정합을 고정한다 — Claude 스킬 원본 ↔ Codex 진입점, 지침 import."""

import subprocess
import sys
from pathlib import Path

import pytest

from ops.sync_dev_skills import sync_skills

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_claude_entry_imports_the_shared_agents_file() -> None:
    assert "@AGENTS.md" in (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8")


def test_codex_skill_entrypoints_are_in_sync() -> None:
    result = subprocess.run(
        [sys.executable, "ops/sync_dev_skills.py", "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_checkout_without_dev_skills_has_nothing_to_sync(tmp_path: Path) -> None:
    """A clone without `.claude/` or `.agents/` has nothing to sync — the check passes."""
    assert sync_skills(tmp_path, check=True) == []


def test_a_codex_entry_point_without_its_source_is_still_reported(tmp_path: Path) -> None:
    orphan = tmp_path / ".agents" / "skills" / "orphan" / "SKILL.md"
    orphan.parent.mkdir(parents=True)
    orphan.write_text("---\nname: orphan\n---\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unmapped Codex skills"):
        sync_skills(tmp_path, check=True)
