"""Where the bridge keeps its two secrets — the Google refresh token and the Atrium token
(ADR-024 ⑩): the OS keychain through `keyring` (optional extra `gcal`), or on a machine without a
keychain a 0600 file in the data folder's `secrets/`. Never the Atrium database, the repo or a log.
"""

import json
import os
import sys
from pathlib import Path
from typing import Any, Protocol

GOOGLE_REFRESH_TOKEN = "google-refresh-token"
ATRIUM_TOKEN = "atrium-token"
SERVICE = "atrium-gcal-sync"
SECRET_FILE = "gcal-sync.json"
FILE_MODE = 0o600
DIR_MODE = 0o700


class SecretUnavailable(Exception):
    """The keychain refused or failed (locked, or asks a question no one can answer)."""


class SecretStore(Protocol):
    where: str

    def get(self, name: str) -> str | None: ...

    def set(self, name: str, value: str) -> None: ...

    def delete(self, name: str) -> None: ...


class KeyringBackend(Protocol):
    """The part of the `keyring` module the bridge uses."""

    def get_password(self, service_name: str, username: str) -> str | None: ...

    def set_password(self, service_name: str, username: str, password: str) -> None: ...

    def delete_password(self, service_name: str, username: str) -> None: ...


class KeyringStore:
    """Secrets in the OS keychain, one entry per name and data folder."""

    def __init__(self, data: Path, backend: KeyringBackend | None = None) -> None:
        self._backend = backend if backend is not None else _keyring()
        self._account = f"{{name}} ({data.resolve()})"
        self.where = "the OS keychain"

    def get(self, name: str) -> str | None:
        try:
            return self._backend.get_password(SERVICE, self._account.format(name=name))
        except Exception as exc:  # keyring.errors.KeyringError and backend errors
            raise SecretUnavailable(f"the OS keychain refused to read {name}: {exc}") from exc

    def set(self, name: str, value: str) -> None:
        try:
            self._backend.set_password(SERVICE, self._account.format(name=name), value)
        except Exception as exc:
            raise SecretUnavailable(f"the OS keychain refused to store {name}: {exc}") from exc

    def delete(self, name: str) -> None:
        try:
            self._backend.delete_password(SERVICE, self._account.format(name=name))
        except Exception as exc:  # keyring.errors.PasswordDeleteError — already gone
            if type(exc).__name__ != "PasswordDeleteError":
                raise


class FileStore:
    """Secrets in `<data>/secrets/gcal-sync.json`, readable by the owner only."""

    def __init__(self, data: Path) -> None:
        self.path = data / "secrets" / SECRET_FILE
        self.where = str(self.path)

    def _read(self) -> dict[str, str]:
        if not self.path.is_file():
            return {}
        loaded: Any = json.loads(self.path.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}

    def _write(self, values: dict[str, str]) -> None:
        self.path.parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(values, out)
        self.path.chmod(FILE_MODE)

    def get(self, name: str) -> str | None:
        return self._read().get(name)

    def set(self, name: str, value: str) -> None:
        self._write(self._read() | {name: value})

    def delete(self, name: str) -> None:
        values = self._read()
        if values.pop(name, None) is not None:
            self._write(values)


def _keyring() -> KeyringBackend:
    import keyring

    backend: KeyringBackend = keyring
    return backend


def _keyring_usable() -> bool:
    try:
        import keyring
    except ImportError:
        return False
    return float(getattr(keyring.get_keyring(), "priority", 0)) > 0


def open_store(data: Path, kind: str = "auto") -> SecretStore:
    """`keychain`, `file`, or `auto`: the keychain on macOS or wherever `keyring` has a working
    backend, the 0600 file otherwise."""
    if kind == "file":
        return FileStore(data)
    if kind == "keychain" or (kind == "auto" and (sys.platform == "darwin" or _keyring_usable())):
        return KeyringStore(data)
    return FileStore(data)
