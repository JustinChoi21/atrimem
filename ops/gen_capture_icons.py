"""gen_capture_icons — draw the quick-note screen's home-screen icons (issue 197).

The three PNGs under `atrium/app/web/static/` (`capture-icon-180/192/512.png`, SCR-096) are made
here and nowhere else, so their origin is this file: an accent square with a white note sheet and
three accent lines, all inside the maskable safe zone (the middle 80%). Shapes are rounded boxes
drawn with a signed distance, one sample per pixel, which gives a one-pixel soft edge. Colors are
the light theme's `--accent` and `--on-accent` from `tokens.css`. Standard library only.

Modes: no argument = write the three files · `--check` = compare the pixels of the committed files
with a fresh drawing and exit 1 on a difference (compressed bytes may differ between zlib builds,
pixels do not).

Run: python ops/gen_capture_icons.py [--check]
"""

import argparse
import math
import struct
import sys
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "atrium" / "app" / "web" / "static"
SIZES = (180, 192, 512)
ACCENT = (0x22, 0x52, 0xB8)  # tokens.css --accent (light)
ON_ACCENT = (0xFF, 0xFF, 0xFF)  # tokens.css --on-accent (light)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
COLOR_TYPE_RGB = 2
BIT_DEPTH = 8
FILTER_NONE = 0
ZLIB_LEVEL = 9


@dataclass(frozen=True)
class Box:
    """A rounded box in units of the icon's side (0..1)."""

    left: float
    top: float
    right: float
    bottom: float
    radius: float


SHEET = Box(0.30, 0.24, 0.70, 0.76, 0.045)
LINE_HEIGHT = 0.043
LINES = tuple(
    Box(0.40, centre - LINE_HEIGHT / 2, right, centre + LINE_HEIGHT / 2, LINE_HEIGHT / 2)
    for centre, right in ((0.38, 0.60), (0.50, 0.60), (0.62, 0.51))
)


def coverage(box: Box, size: int, x: float, y: float) -> float:
    """How much of the pixel centred at (x, y) the box covers, 0..1 (signed distance in pixels)."""
    half_w = (box.right - box.left) * size / 2
    half_h = (box.bottom - box.top) * size / 2
    radius = box.radius * size
    qx = abs(x - (box.left + box.right) * size / 2) - (half_w - radius)
    qy = abs(y - (box.top + box.bottom) * size / 2) - (half_h - radius)
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0))
    distance = outside + min(max(qx, qy), 0.0) - radius
    return min(max(0.5 - distance, 0.0), 1.0)


def mix(under: Sequence[int], over: Sequence[int], amount: float) -> bytes:
    return bytes(round(u + (o - u) * amount) for u, o in zip(under, over, strict=True))


def pixel(size: int, px: int, py: int) -> bytes:
    x, y = px + 0.5, py + 0.5
    sheet = coverage(SHEET, size, x, y)
    line = max(coverage(box, size, x, y) for box in LINES)
    # the lines sit on the sheet: white over the accent ground, then the accent over the white
    return mix(mix(ACCENT, ON_ACCENT, sheet), ACCENT, line)


def draw(size: int) -> bytes:
    """Raw scanlines (filter byte + RGB) of one icon."""
    rows = bytearray()
    for py in range(size):
        rows.append(FILTER_NONE)
        for px in range(size):
            rows += pixel(size, px, py)
    return bytes(rows)


def chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


def encode(size: int, raw: bytes) -> bytes:
    header = struct.pack(">IIBBBBB", size, size, BIT_DEPTH, COLOR_TYPE_RGB, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, ZLIB_LEVEL))
        + chunk(b"IEND", b"")
    )


def decode(data: bytes) -> bytes:
    """Raw scanlines of a PNG this script wrote (RGB, filter 0) — enough for `--check`."""
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("not a PNG")
    offset, idat = len(PNG_SIGNATURE), b""
    while offset < len(data):
        (length,) = struct.unpack(">I", data[offset : offset + 4])
        kind = data[offset + 4 : offset + 8]
        if kind == b"IDAT":
            idat += data[offset + 8 : offset + 8 + length]
        offset += 12 + length
    return zlib.decompress(idat)


def icon_path(size: int) -> Path:
    return STATIC_DIR / f"capture-icon-{size}.png"


def stale_icons() -> list[str]:
    """Names of committed icons whose pixels differ from a fresh drawing."""
    stale = []
    for size in SIZES:
        path = icon_path(size)
        if not path.is_file() or decode(path.read_bytes()) != draw(size):
            stale.append(path.name)
    return stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare, do not write")
    args = parser.parse_args(argv)
    if args.check:
        stale = stale_icons()
        for name in stale:
            print(f"{name} differs from ops/gen_capture_icons.py — run it without --check")
        return 1 if stale else 0
    for size in SIZES:
        icon_path(size).write_bytes(encode(size, draw(size)))
        print(f"wrote {icon_path(size).relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
