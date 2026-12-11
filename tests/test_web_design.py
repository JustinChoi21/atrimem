"""Design rules (ADR-007 ④): colors live only in tokens.css, and body text meets 4.5:1 contrast."""

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from atrium.app.web import map_layout

WEB = Path(__file__).resolve().parent.parent / "atrium" / "app" / "web"
TOKENS = WEB / "static" / "tokens.css"
_HEX = re.compile(r"(?<![&\w])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b")
_FUNC = re.compile(r"\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\(", re.IGNORECASE)
REQUIRED_TOKENS = (
    "bg", "surface", "surface-2", "border", "text-1", "text-2", "text-3", "accent", "accent-soft",
    "ok", "ok-bg", "warn", "warn-bg", "err", "err-bg",
)  # fmt: skip
BODY_CONTRAST = 4.5
THEMES = ("light", "dark")
_BLOCK = re.compile(r"(?P<selectors>[^{}]+)\{(?P<body>[^{}]*)\}")
_DECL = re.compile(r"--(?P<name>[a-z0-9-]+)\s*:\s*(?P<value>#[0-9a-fA-F]{6})\s*;")


def _color_literals(text: str) -> list[str]:
    return _HEX.findall(text) + _FUNC.findall(text)


def _scanned() -> list[Path]:
    files = [*WEB.rglob("*.css"), *WEB.rglob("*.js"), *WEB.rglob("*.html"), *WEB.rglob("*.py")]
    return [p for p in files if p != TOKENS]


def test_the_scanner_catches_hex_and_functional_colors() -> None:
    assert _color_literals("a { color: #fff; background: rgb(1,2,3) }") == ["#fff", "rgb("]
    assert _color_literals('<a href="#main">&#215;</a> --x: var(--accent)') == []


def test_no_color_literal_outside_tokens_css() -> None:
    found = {
        str(p.relative_to(WEB)): hits
        for p in _scanned()
        if (hits := _color_literals(p.read_text(encoding="utf-8")))
    }
    assert found == {}


def _theme_tokens() -> dict[str, dict[str, str]]:
    themes: dict[str, dict[str, str]] = {t: {} for t in THEMES}
    for block in _BLOCK.finditer(TOKENS.read_text(encoding="utf-8")):
        decls = {m["name"]: m["value"].lower() for m in _DECL.finditer(block["body"])}
        for theme in THEMES:
            if f'data-theme="{theme}"' in block["selectors"]:
                themes[theme] |= decls
    return themes


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("theme", THEMES)
def test_both_themes_define_every_token(theme: str) -> None:
    assert set(REQUIRED_TOKENS) <= set(_theme_tokens()[theme])


TEXT_PAIRS = [
    (fg, bg) for fg in ("text-1", "text-2", "text-3") for bg in ("bg", "surface", "surface-2")
] + [
    ("accent", "bg"),
    ("accent", "surface"),
    ("accent", "accent-soft"),
    ("on-accent", "accent"),
    ("ok", "ok-bg"),
    ("warn", "warn-bg"),
    ("err", "err-bg"),
]


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize(("fg", "bg"), TEXT_PAIRS)
def test_text_on_its_background_meets_body_contrast(theme: str, fg: str, bg: str) -> None:
    tokens = _theme_tokens()[theme]
    ratio = _contrast(tokens[fg], tokens[bg])
    assert ratio >= BODY_CONTRAST, f"{theme}: --{fg} on --{bg} = {ratio:.2f}"


# The memory map (SCR-003 · issue 163): its own tokens in both themes, a dark stage in both, and
# every dot colour readable on it — 3:1, the contrast for graphics (WCAG 1.4.11).
MAP_TOKENS = (
    "map-bg",
    "map-dot",
    "map-recent",
    "map-ring",
    "map-link",
    "map-label",
    "map-agent",
)
MAP_DOTS = ("map-dot", "map-recent", "map-ring", "map-agent")
GRAPHIC_CONTRAST = 3.0
DARK_STAGE = 0.05  # relative luminance: the map's background is dark in the light theme too


@pytest.mark.parametrize("theme", THEMES)
def test_both_themes_define_the_map_tokens(theme: str) -> None:
    tokens = _theme_tokens()[theme]
    assert set(MAP_TOKENS) <= set(tokens)
    assert _luminance(tokens["map-bg"]) <= DARK_STAGE


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("dot", MAP_DOTS)
def test_map_dots_stand_out_from_the_map_background(theme: str, dot: str) -> None:
    tokens = _theme_tokens()[theme]
    ratio = _contrast(tokens[dot], tokens["map-bg"])
    assert ratio >= GRAPHIC_CONTRAST, f"{theme}: --{dot} on --map-bg = {ratio:.2f}"


def _channels(hex_color: str) -> list[float]:
    return [int(hex_color[i : i + 2], 16) for i in (1, 3, 5)]


def _hex(channels: list[float]) -> str:
    return "#" + "".join(f"{min(255, round(c)):02x}" for c in channels)


def _lighter(dot: str, alpha: float, bg: str) -> str:
    """`globalCompositeOperation = "lighter"`: the dot's colour times alpha added to the stage."""
    return _hex([b + alpha * d for d, b in zip(_channels(dot), _channels(bg), strict=True)])


def _over(dot: str, alpha: float, bg: str) -> str:
    """Plain source-over at `alpha`."""
    return _hex(
        [alpha * d + (1 - alpha) * b for d, b in zip(_channels(dot), _channels(bg), strict=True)]
    )


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("dot", ("map-dot", "map-recent"))
def test_the_dimmest_real_dot_as_drawn_stands_out_from_the_map(theme: str, dot: str) -> None:
    """`map.js` draws a real dot additively at no less than `node_alpha` (`layout.style`): age,
    depth and twinkle only take away from the light above that floor (issue 169)."""
    tokens, style = _theme_tokens()[theme], map_layout.STYLE
    drawn = _lighter(tokens[dot], style["node_alpha"], tokens["map-bg"])
    ratio = _contrast(drawn, tokens["map-bg"])
    assert ratio >= GRAPHIC_CONTRAST, f"{theme}: dimmest --{dot} as drawn = {ratio:.2f}"


def _drawn_by_age(tokens: dict[str, str], days: float) -> float:
    """A real dot of that age, as drawn at its brightest (near, twinkle at its peak)."""
    style, now = map_layout.STYLE, datetime(2026, 11, 30, 12, tzinfo=UTC)
    stamp = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    alpha = style["node_alpha"] + (1 - style["node_alpha"]) * map_layout.glow(stamp, now)
    return _contrast(_lighter(tokens["map-dot"], alpha, tokens["map-bg"]), tokens["map-bg"])


@pytest.mark.parametrize("theme", THEMES)
def test_the_recency_scale_varies_across_a_young_workspace_as_drawn(theme: str) -> None:
    """Items 1-14 days old differ visibly; the 24-hour tier has its own colour (issue 169)."""
    tokens, style = _theme_tokens()[theme], map_layout.STYLE
    day, fortnight = _drawn_by_age(tokens, 1), _drawn_by_age(tokens, 14)
    assert fortnight >= GRAPHIC_CONTRAST and day / fortnight >= 1.4, (day, fortnight)
    fresh = _lighter(tokens["map-recent"], style["fresh_alpha"], tokens["map-bg"])
    assert _contrast(fresh, tokens["map-bg"]) > day  # the fresh tier outshines any older dot
    assert style["node_alpha"] <= style["fresh_alpha"] <= 1 and 0 < style["depth_far"] < 1


@pytest.mark.parametrize("theme", THEMES)
def test_the_twinkle_stays_faint_as_drawn(theme: str) -> None:
    """The brightest real dot at the bottom of its twinkle keeps 78% of its contrast — a visible
    shimmer, still not a blink (issue 169 review, raised in issue 173); the far side never goes
    under the floor either."""
    tokens, style = _theme_tokens()[theme], map_layout.STYLE
    bg, floor = tokens["map-bg"], style["node_alpha"]
    trough = floor + (1 - floor) * (1 - style["twinkle"])
    peak = _contrast(_lighter(tokens["map-dot"], 1.0, bg), bg)
    low = _contrast(_lighter(tokens["map-dot"], trough, bg), bg)
    assert low / peak >= 0.78, f"{theme}: {peak:.2f} -> {low:.2f}"
    far = floor + (1 - floor) * style["depth_far"] * (1 - style["twinkle"])
    assert far >= floor


@pytest.mark.parametrize("theme", THEMES)
def test_map_labels_as_drawn_are_readable_on_the_map(theme: str) -> None:
    """`map.js` draws a title at full alpha over a plate of `--map-bg` (a background-coloured
    outline), so as drawn it is the label token on the map background: text contrast, issue 173."""
    tokens = _theme_tokens()[theme]
    ratio = _contrast(tokens["map-label"], tokens["map-bg"])
    assert ratio >= BODY_CONTRAST, f"{theme}: --map-label on --map-bg = {ratio:.2f}"


@pytest.mark.parametrize("theme", THEMES)
def test_shell_dots_stay_dimmer_and_smaller_than_any_real_dot(theme: str) -> None:
    """At its brightest (on the outline, near) a shell dot stays under the dimmest real dot."""
    tokens, style = _theme_tokens()[theme], map_layout.STYLE
    bg = tokens["map-bg"]
    shell = _contrast(_over(tokens["map-dot"], style["shell_alpha"], bg), bg)
    real = _contrast(_lighter(tokens["map-dot"], style["node_alpha"], bg), bg)
    assert shell < real and shell < GRAPHIC_CONTRAST
    assert style["shell_size"] < 2 * style["node_radius"]  # a square side vs a dot's diameter


@pytest.mark.parametrize("theme", THEMES)
def test_agent_rings_as_drawn_stand_out_by_shape_and_width_not_colour_alone(theme: str) -> None:
    """Issue 189: the ring of a dot an agent changed keeps 3:1 as composited, and is broken into
    arcs and wider than the picked dot's ring (one whole circle, 1.5 pixels)."""
    tokens, style = _theme_tokens()[theme], map_layout.STYLE
    drawn = _over(tokens["map-agent"], style["agent_alpha"], tokens["map-bg"])
    assert _contrast(drawn, tokens["map-bg"]) >= GRAPHIC_CONTRAST
    script = (WEB / "static" / "map.js").read_text(encoding="utf-8")
    picked = re.search(r"context\.lineWidth = ([\d.]+);\n[^\n]*RING, 0, Math\.PI \* 2", script)
    gaps = re.search(r"AGENT_ARC = ([\d.]+);", script)
    assert picked is not None and style["agent_width"] > float(picked.group(1))
    assert gaps is not None and 0 < float(gaps.group(1)) <= 0.75 and style["agent_arcs"] >= 2


def test_the_map_script_draws_with_the_layout_style() -> None:
    script = (WEB / "static" / "map.js").read_text(encoding="utf-8")
    names = (
        "node_alpha",
        "node_radius",
        "fresh_alpha",
        "shell_alpha",
        "depth_far",
        "twinkle",
        "dim",
        "link_alpha",
        "link_zoom_cap",
        "link_pick_alpha",
        "link_end_alpha",
        "label_count",
        "label_zoom",
        "label_chars",
        "label_size",
        "label_outline",
        "label_tail",
        "agent_alpha",
        "agent_width",
        "agent_arcs",
        "agent_gap",
        "agent_pulse",
    )
    assert all(f"style.{name}" in script for name in names)
    assert '"lighter"' in script


def test_the_map_script_reads_every_map_token() -> None:
    script = (WEB / "static" / "map.js").read_text(encoding="utf-8")
    assert "getComputedStyle" in script
    assert all(f"--{name}" in script for name in MAP_TOKENS)


def _css_rule(css: str, selector: str) -> dict[str, str]:
    """The declarations of the one rule whose selector list is exactly `selector`."""
    for block in _BLOCK.finditer(css):
        if block["selectors"].strip() == selector:
            pairs = (d.split(":", 1) for d in block["body"].split(";") if ":" in d)
            return {k.strip(): v.strip() for k, v in pairs}
    raise AssertionError(f"no rule for {selector}")


def test_the_map_panel_close_button_never_wraps_or_shrinks() -> None:
    """A long title wraps; the button beside it keeps its label on one line (issue 168)."""
    css = re.sub(
        r"/\*.*?\*/", "", (WEB / "static" / "map.css").read_text(encoding="utf-8"), flags=re.S
    )
    button = _css_rule(css, ".map-panel-head .btn")
    assert button["flex"] == "none" and button["white-space"] == "nowrap"
    title = _css_rule(css, ".map-panel-head h2")
    assert title["min-width"] == "0" and title["overflow-wrap"] == "anywhere"
