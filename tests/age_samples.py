"""A stand-in `age` for tests (ADR-020) — synthetic keys only, never a real one.

The real `age` is not needed for most tests: `install_fake_age` writes an executable named `age`
into a folder and puts that folder first on PATH. In `ok` mode it seals by writing the age header,
the recipients and the input XOR-ed (so the plaintext is not readable in the file), and opens only
with an identity whose fake recipient is listed — enough to exercise `atrium/core/store/seal.py` end
to end. The other modes fail the way a broken `age` would (`hang` never answers, `old` reports a
version before 1.1). Every call is logged (arguments, and
whether any environment value held a secret key) to the file in `FAKE_AGE_LOG`.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
KEY_CHARS = 58
LOG_ENV = "FAKE_AGE_LOG"
MODES = ("ok", "fail", "die", "garbage", "leak", "hang", "old")

_SCRIPT = """#!{python}
import hashlib, json, os, sys

MODE = {mode!r}
HEADER = b"age-encryption.org/v1\\n"
BECH32 = {bech32!r}


def recipient_for(identity):
    digest = hashlib.sha256(identity.strip().upper().encode()).digest() * 2
    return "age1" + "".join(BECH32[b % 32] for b in digest[:{key_chars}])


def scramble(data):
    return bytes(b ^ 0x5A for b in data)


def die(message):
    sys.stderr.write("age: error: " + message + "\\n")
    sys.exit(1)


args = sys.argv[1:]
log = os.environ.get({log_env!r})
if log:
    leaked = any("AGE-SECRET-KEY" in value.upper() for value in os.environ.values())
    with open(log, "a") as handle:
        handle.write(json.dumps({{"argv": args, "env_has_secret_key": leaked}}) + "\\n")
if MODE == "die":
    die("refusing to start")
if "--version" in args:
    print("v1.0.1" if MODE == "old" else "v1.3.2")
    sys.exit(0)
if MODE == "hang":
    import time
    time.sleep(60)
if "--encrypt" in args:
    data = sys.stdin.buffer.read()
    if MODE == "fail":
        die("malformed recipient")
    recipients = [args[i + 1] for i, a in enumerate(args) if a == "--recipient"]
    if MODE == "garbage":
        sys.stdout.buffer.write(b"not an age file")
        sys.exit(0)
    head = b"-> fake " + " ".join(recipients).encode() + b"\\n---\\n"
    sys.stdout.buffer.write(HEADER + head + scramble(data))
    sys.exit(0)
if "--decrypt" in args:
    identity = sys.stdin.read()
    if MODE == "leak":
        die("could not parse identity " + identity)
    with open(args[-1], "rb") as handle:
        raw = handle.read()
    if not raw.startswith(HEADER):
        die("not an age file")
    head, _, body = raw[len(HEADER):].partition(b"\\n---\\n")
    listed = head.decode().removeprefix("-> fake ").split()
    lines = [line.strip() for line in identity.splitlines()]
    keys = [line for line in lines if line.upper().startswith("AGE-SECRET-KEY-1")]
    if not any(recipient_for(key) in listed for key in keys):
        die("no identity matched any of the recipients")
    sys.stdout.buffer.write(scramble(body))
    sys.exit(0)
die("unknown command")
"""


def fake_identity(seed: str) -> str:
    """A synthetic secret key shaped like an age X25519 identity."""
    digest = hashlib.sha256(seed.encode()).digest() * 2
    return "AGE-SECRET-KEY-1" + "".join(BECH32[b % 32] for b in digest[:KEY_CHARS]).upper()


def fake_recipient(identity: str) -> str:
    """The public key the fake `age` pairs with `identity` (same rule as the script)."""
    digest = hashlib.sha256(identity.strip().upper().encode()).digest() * 2
    return "age1" + "".join(BECH32[b % 32] for b in digest[:KEY_CHARS])


def install_fake_age(folder: Path, monkeypatch: pytest.MonkeyPatch, mode: str = "ok") -> Path:
    """Write the fake `age` into `folder`, put only it (and Python) on PATH; return the log path."""
    assert mode in MODES
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "age"
    script.write_text(
        _SCRIPT.format(
            python=sys.executable, mode=mode, bech32=BECH32, key_chars=KEY_CHARS, log_env=LOG_ENV
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)
    log = folder / "calls.jsonl"
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setenv(LOG_ENV, str(log))
    return log


def hide_age(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PATH without any `age` at all."""
    folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PATH", str(folder))


def logged_calls(log: Path) -> list[dict[str, object]]:
    if not log.is_file():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def files_containing(root: Path, needle: str) -> list[Path]:
    """Every file under `root` whose bytes hold `needle`."""
    raw = needle.encode("utf-8")
    return [p for p in root.rglob("*") if p.is_file() and raw in p.read_bytes()]


def environment_holds(needle: str) -> bool:
    return any(needle in value for value in os.environ.values())
