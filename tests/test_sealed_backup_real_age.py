"""The sealed backup round trip with the real `age` (ADR-020 · REQ-084) — runs only where `age` and
`age-keygen` are on PATH and is skipped, with the reason, elsewhere. The key is made by `age-keygen`
inside the test and kept in memory (stdout); it is a throwaway key for synthetic data only."""

import io
import shutil
import subprocess
from pathlib import Path

import pytest
from age_samples import files_containing

import atrium.cli.main as cli
from atrium.cli.restore_check import differences
from atrium.core.contracts import DataFolder
from atrium.core.store.backup import sealed_path_in, sidecar_path_in
from atrium.core.store.seal import AGE_HEADER, SECRET_KEY_PREFIX, probe

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        shutil.which("age") is None or shutil.which("age-keygen") is None,
        reason="age and age-keygen are not installed — the real-age round trip is skipped",
    ),
]

PUBLIC_KEY_PREFIX = "# public key: "


def _keypair() -> tuple[str, str]:
    """A throwaway (identity text, recipient) from `age-keygen`, never written to a file."""
    made = subprocess.run(["age-keygen"], capture_output=True, text=True, check=True)
    lines = (made.stdout + made.stderr).splitlines()
    recipient = next(
        line.removeprefix(PUBLIC_KEY_PREFIX) for line in lines if line.startswith(PUBLIC_KEY_PREFIX)
    )
    return made.stdout, recipient.strip()


def _run(data: Path, *args: str) -> int:
    return cli.main(["--data", str(data), *args])


def test_real_age_backup_restores_with_the_key_on_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity, recipient = _keypair()
    assert SECRET_KEY_PREFIX in identity
    probe((recipient,))  # the installed age is new enough and seals to the key
    data = tmp_path / "data"
    assert _run(data, "init") == 0
    source = DataFolder(data.resolve())
    text = source.config_file.read_text(encoding="utf-8")
    source.config_file.write_text(
        text.replace("recipients = []", f'recipients = ["{recipient}"]'), encoding="utf-8"
    )
    assert _run(data, "backup") == 0
    archives = list(source.backups_dir.glob("atrium-*.tar.gz.age"))
    assert len(archives) == 1
    slot = archives[0].name.removeprefix("atrium-").removesuffix(".tar.gz.age")
    assert sealed_path_in(source.backups_dir, slot).read_bytes().startswith(AGE_HEADER)
    assert sidecar_path_in(source.backups_dir, slot).is_file()
    assert list(source.backups_dir.glob("atrium-*.tar.gz")) == []
    assert _run(data, "restore-check", "--sealed") == cli.EXIT_OK
    target = DataFolder((tmp_path / "restored").resolve())
    monkeypatch.setattr("sys.stdin", io.StringIO(identity))
    assert _run(target.root, "restore", str(archives[0]), "--identity-stdin") == cli.EXIT_OK
    assert differences(source, target) == []
    secret_line = next(line for line in identity.splitlines() if line.startswith(SECRET_KEY_PREFIX))
    assert files_containing(tmp_path, secret_line) == []
