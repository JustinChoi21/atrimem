"""The quick-note icons are drawn by ops/gen_capture_icons.py — their origin is here (#197)."""

import struct

import ops.gen_capture_icons as icons


def test_committed_icons_match_the_generator() -> None:
    assert icons.stale_icons() == [], "run: uv run python ops/gen_capture_icons.py"


def test_an_icon_is_accent_at_the_corner_and_white_on_the_sheet() -> None:
    size = 192
    raw = icons.draw(size)
    stride = 1 + 3 * size

    def rgb(x: int, y: int) -> tuple[int, ...]:
        start = y * stride + 1 + 3 * x
        return tuple(raw[start : start + 3])

    assert rgb(0, 0) == icons.ACCENT
    assert rgb(int(size * 0.32), size // 2) == icons.ON_ACCENT  # sheet, left of the lines
    assert rgb(size // 2, int(size * 0.50)) == icons.ACCENT  # middle line


def test_the_encoder_writes_a_png_the_decoder_reads_back() -> None:
    raw = icons.draw(8)
    data = icons.encode(8, raw)
    assert data.startswith(icons.PNG_SIGNATURE)
    width, height = struct.unpack(">II", data[16:24])
    assert (width, height) == (8, 8)
    assert icons.decode(data) == raw
