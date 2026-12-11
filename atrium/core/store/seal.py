"""The `age` adapter — sealing backup archives to public keys (ADR-020 · REQ-084).

Every call to the `age` command-line tool goes through this file; Atrium adds no Python dependency
for it. The server holds only recipients (public keys, `[backup] recipients`). The secret key is
given to `unseal` by the operator for a restore and passed to `age` through a pipe on its standard
input — never in the arguments, the environment, a file or a log line. Failure messages carry what
`age` said with anything that looks like a secret key replaced. Every `age` run has a time limit.
"""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import IO, BinaryIO

from atrium.core.contracts.datafolder import SECRET_FILE_MODE

AGE_PROGRAM = "age"
# Every binary age file starts with this line (age-encryption.org/v1 — the format's version line).
AGE_HEADER = b"age-encryption.org/v1\n"
SECRET_KEY_PREFIX = "AGE-SECRET-KEY-1"
FINGERPRINT_HEX = 16  # a recipient is named in the sidecar by the first 16 hex of its SHA-256
PROBE_PLAINTEXT = b"atrium seal probe\n"
MAX_REPORTED_CHARS = 300  # how much of age's stderr a failure message keeps
REDACTED = "[redacted]"
# How long one `age` run may take before it is stopped (a hung `age` must not hang the app).
PROBE_TIMEOUT_SECONDS = 30.0
SEAL_TIMEOUT_SECONDS = 1800.0  # one backup archive
UNSEAL_TIMEOUT_SECONDS = 1800.0  # one restore
MIN_AGE_VERSION = (1, 1)  # `age -d -i -` (the key on standard input) needs 1.1
_VERSION = re.compile(r"v?(\d+)\.(\d+)(?:\.\d+)?")
_SECRET_KEY = re.compile(re.escape(SECRET_KEY_PREFIX) + r"[0-9A-Z]*", re.IGNORECASE)
_OWNER_ONLY_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_TRUNC


class SealError(RuntimeError):
    """`age` is missing, refused or failed. The message never holds a secret key."""


def age_program() -> str:
    """The `age` executable on PATH; an installation with recipients cannot back up without it."""
    found = shutil.which(AGE_PROGRAM)
    if found is None:
        raise SealError(
            "age is not installed (or not on PATH) but [backup] recipients are set — "
            "install age (https://age-encryption.org); backups are never written unencrypted"
        )
    return found


def recipient_fingerprint(recipient: str) -> str:
    return hashlib.sha256(recipient.encode("utf-8")).hexdigest()[:FINGERPRINT_HEX]


def is_sealed(path: Path) -> bool:
    """True when the file starts with the age header (no key needed)."""
    try:
        with path.open("rb") as handle:
            return handle.read(len(AGE_HEADER)) == AGE_HEADER
    except OSError:
        return False


def check_identity(text: str) -> str:
    """The identity text as given, when it holds an age secret key; the error never echoes it."""
    if not any(line.strip().upper().startswith(SECRET_KEY_PREFIX) for line in text.splitlines()):
        raise SealError(f"no age secret key ({SECRET_KEY_PREFIX}…) was given on standard input")
    return text


def _redact(text: str, identity: str | None) -> str:
    if identity:
        for line in identity.splitlines():
            if line.strip():
                text = text.replace(line.strip(), REDACTED)
    text = _SECRET_KEY.sub(REDACTED, text).strip()
    return text[:MAX_REPORTED_CHARS]


def _failure(action: str, code: int | None, err: IO[bytes], identity: str | None = None) -> str:
    err.seek(0)
    said = _redact(err.read().decode("utf-8", "replace"), identity)
    return f"age could not {action} (exit {code}): {said or 'no message'}"


def _recipient_args(recipients: Sequence[str]) -> list[str]:
    if not recipients:
        raise SealError("no recipients to seal to")
    return [arg for recipient in recipients for arg in ("--recipient", recipient)]


@contextmanager
def _owner_only(dest: Path) -> Iterator[BinaryIO]:
    fd = os.open(dest, _OWNER_ONLY_FLAGS, SECRET_FILE_MODE)
    os.fchmod(fd, SECRET_FILE_MODE)
    with os.fdopen(fd, "wb") as handle:
        yield handle


class _Watchdog:
    """Kills `age` when it runs past `seconds` — a hung `age` must not hang a backup or a probe."""

    def __init__(self, proc: subprocess.Popen[bytes], seconds: float) -> None:
        self.seconds = seconds
        self.expired = threading.Event()
        self._proc = proc
        self._timer = threading.Timer(seconds, self._expire)
        self._timer.daemon = True

    def _expire(self) -> None:
        self.expired.set()
        self._proc.kill()

    def __enter__(self) -> "_Watchdog":
        self._timer.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._timer.cancel()


def _timed_out(action: str, seconds: float) -> SealError:
    return SealError(
        f"age could not {action}: it did not finish within {seconds:g} s and was stopped"
    )


@contextmanager
def sealed_writer(recipients: Sequence[str], dest: Path) -> Iterator[IO[bytes]]:
    """Write plaintext into the yielded stream; `dest` (0600) receives the age file.

    The plaintext only passes through a pipe to `age`. On any failure `dest` may hold a partial
    age file — callers write it inside a temporary folder they remove. `age` is stopped after
    `SEAL_TIMEOUT_SECONDS`.
    """
    args = [age_program(), "--encrypt", *_recipient_args(recipients)]
    with _owner_only(dest) as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=out, stderr=err)
        stdin = proc.stdin
        assert stdin is not None  # stdin=PIPE
        with _Watchdog(proc, SEAL_TIMEOUT_SECONDS) as watchdog:
            try:
                yield stdin
                stdin.close()
            except BrokenPipeError as exc:  # age stopped reading — it failed or was stopped
                proc.wait()
                if watchdog.expired.is_set():
                    raise _timed_out("encrypt", watchdog.seconds) from exc
                raise SealError(_failure("encrypt", proc.returncode, err)) from exc
            except BaseException:
                proc.kill()
                proc.wait()
                raise
            code = proc.wait()
        if watchdog.expired.is_set():
            raise _timed_out("encrypt", watchdog.seconds)
        if code != 0:
            raise SealError(_failure("encrypt", code, err))
    if not is_sealed(dest):
        raise SealError("age finished but its output is not an age file")


def _run(
    args: list[str], data: bytes, out: IO[bytes] | int, err: IO[bytes], seconds: float, action: str
) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            args, input=data, stdout=out, stderr=err, check=False, timeout=seconds
        )
    except subprocess.TimeoutExpired as exc:  # run() has killed age already
        raise _timed_out(action, seconds) from exc


def unseal(source: Path, identity: str, dest: Path) -> None:
    """Decrypt `source` with `identity` (piped to `age -d -i -`) into `dest` (0600)."""
    check_identity(identity)
    args = [age_program(), "--decrypt", "--identity", "-", str(source)]
    with _owner_only(dest) as out, tempfile.TemporaryFile() as err:
        data = identity.encode("utf-8")
        done = _run(args, data, out, err, UNSEAL_TIMEOUT_SECONDS, "decrypt")
        if done.returncode != 0:
            raise SealError(_failure("decrypt", done.returncode, err, identity))


def check_version(program: str) -> None:
    """Refuse an `age` older than 1.1 (`-i -` reads the key from standard input since 1.1)."""
    with tempfile.TemporaryFile() as err:
        args = [program, "--version"]
        done = _run(args, b"", subprocess.PIPE, err, PROBE_TIMEOUT_SECONDS, "report its version")
    found = _VERSION.search(done.stdout.decode("utf-8", "replace"))
    if found is None:
        return  # a development build without a release number — the probe still runs
    if (int(found.group(1)), int(found.group(2))) < MIN_AGE_VERSION:
        need = ".".join(str(part) for part in MIN_AGE_VERSION)
        raise SealError(f"age {need} or newer is needed; found {found.group(0)}")


def probe(recipients: Sequence[str]) -> None:
    """Check the `age` version and seal a few bytes to `recipients` — the start-up check."""
    program = age_program()
    check_version(program)
    args = [program, "--encrypt", *_recipient_args(recipients)]
    with tempfile.TemporaryFile() as err:
        done = _run(
            args, PROBE_PLAINTEXT, subprocess.PIPE, err, PROBE_TIMEOUT_SECONDS, "encrypt a probe"
        )
        if done.returncode != 0:
            raise SealError(_failure("encrypt a probe", done.returncode, err))
    if not done.stdout.startswith(AGE_HEADER):
        raise SealError("age finished but its output is not an age file")
