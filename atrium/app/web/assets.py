"""Versioned static files (issue 137) — a deploy never leaves a browser on the old CSS or JS.

Each file under `static/` gets a short hash of its bytes, read once when the console starts.
Templates link a file only through `static_url('app.css')` → `/static/app.css?v=<hash>`, so a new
file is a new URL. A request with the file's current `v` is cached for a year as immutable; any
other request (no `v`, or an old one) gets `no-cache` and revalidates with the ETag. The manifest's
own icon links have no `v` and so always revalidate. stdlib only.
"""

import hashlib
from functools import cache
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs

from atrium.app.web.routes import STATIC_PREFIX

STATIC_DIR = Path(__file__).resolve().parent / "static"
VERSION_PARAM = "v"
VERSION_LENGTH = 12  # hex characters of the SHA-256 — enough to tell two builds of a file apart
IMMUTABLE = "public, max-age=31536000, immutable"  # one year: the URL changes with the file
REVALIDATE = "no-cache"  # keep a copy, but ask (ETag) before using it


def _version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:VERSION_LENGTH]


class StaticAssets:
    """The version of every file in `directory`, computed once."""

    def __init__(self, directory: Path = STATIC_DIR) -> None:
        self.directory = directory
        self.versions: dict[str, str] = {
            path.relative_to(directory).as_posix(): _version(path)
            for path in sorted(directory.rglob("*"))
            if path.is_file()
        }

    def url(self, name: str) -> str:
        """`/static/<name>?v=<hash>`; a name with no file is a template bug, so it fails loudly."""
        version = self.versions.get(name)
        if version is None:
            raise LookupError(f"no static file {name!r} in {self.directory}")
        return f"{STATIC_PREFIX}/{name}?{VERSION_PARAM}={version}"

    def cache_control(self, path: str, query_string: bytes) -> str:
        """Immutable only when the request names the file's current version."""
        name = PurePosixPath(path.replace("\\", "/")).as_posix()
        sent = parse_qs(query_string.decode("latin-1")).get(VERSION_PARAM, [])
        current = self.versions.get(name)
        return IMMUTABLE if current is not None and sent == [current] else REVALIDATE


@cache
def static_assets(directory: Path = STATIC_DIR) -> StaticAssets:
    """One `StaticAssets` per folder for the life of the process — the templates' links and the
    server's cache headers always agree."""
    return StaticAssets(directory)
