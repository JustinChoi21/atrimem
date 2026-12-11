// The memory map's canvas (SCR-003 · issues 163, 169, 173, 189 · ADR-007 Amendment 2026-11-30). Read-only:
// it fetches `/map/data` once and draws the 3-D points the server computed (`map_layout.py`)
// through a small perspective camera — turn, zoom, move. No library, no inline script; colours
// come from the `--map-*` token variables, and how bright and large each kind of dot is comes from
// `layout.style` (tested in Python for 3:1 as composited). Nearer dots are larger and brighter,
// farther ones smaller and dimmer, but never under the style's floor.
//
// Input: drag turns; Shift-drag or right-drag moves; Ctrl/⌘ + wheel (or a trackpad pinch) zooms
// toward the pointer — a plain wheel scrolls the page; double-click resets. On touch, one finger
// scrolls the page; two fingers turn (drag) and zoom (pinch, toward the fingers). The focused canvas
// takes arrows (turn; with Shift, move), + / − (zoom) and 0 (reset). The buttons under it do the
// same, and pause or play the motion.
//
// Motion: picking a dot sends one pulse ring out of it and eases the camera toward it. At rest the
// view sways about ±11° across and ±3.5° up and down within a minute and the dots twinkle (issue
// 173 — the numbers are the "idle motion" block below) — at a reduced frame rate, and not at all
// while the tab is hidden, the canvas is off-screen, the motion is paused, for a few seconds after
// any input, or under `prefers-reduced-motion` (then the camera jumps, the pulse is a still ring
// and nothing drifts). After five minutes without any input on the page the drift and twinkle slow
// to rest (no frames) until the next input. A picked dot drifts with the rest: its ring, pulse and
// title follow it. The pause is not remembered: it resets per page view.
//
// Links (issue 173) grow clearer with zoom; the picked dot's own links and the dots at their other
// ends take the ring colour, the hovered dot's more lightly. Titles: with "Labels" on (the default,
// not remembered), the top-ranked dots in view (`layout.rank`) carry their title — about a dozen at
// zoom 1, more as the camera zooms in — placed greedily without overlap. The set is chosen again
// only when the camera, the pick, the area in focus or the toggle changes; while the view drifts
// the titles follow their dots, and one that comes to overlap a higher-ranked title (or leaves the
// canvas) fades out until it is clear again. The picked and the hovered dot are always titled
// (a sensitive item, which has no title, gets no label). A long title keeps its start and its end.
//
// Replay (issue 189): the playhead is either the present — nothing is left out, the map as it always
// was — or a moment in the past, when only what had appeared by then (`layout.timeline`) is drawn,
// titled and picked; a link shows once both its ends do. Nothing moves and the titles are not chosen
// again: each comes with its dot. Playing holds the drift and the twinkle still, waits while the tab
// is hidden or the canvas off-screen, and stops with "Pause motion"; under `prefers-reduced-motion`
// it jumps to the present. Dragging the range always works.
//
// Agent rings (issue 189): a dot an agent changed in the last 24 hours (`agent_at`) wears a broken
// ring that breathes on the twinkle's clock, so it stops when the twinkle does. Only at the present.
//
// An area in focus — `?area=` on load, or an area link hovered or focused — dims every dot outside
// it; dimmed is not hidden, and no area name is drawn. The area list under the canvas is the same
// information without JS and the keyboard path with it: focusing an item opens the same side panel
// as clicking its dot, filled from the one answer already fetched.
(function () {
  "use strict";
  var root = document.querySelector("[data-map]");
  var canvas = document.querySelector("canvas[data-map-src]");
  var panel = document.querySelector("[data-map-panel]");
  if (!root || !canvas || !panel || !canvas.getContext || !window.fetch) { return; }
  var context = canvas.getContext("2d");
  if (!context) { return; }

  var MAX_PIXEL_RATIO = 2;
  var MARGIN = 0.03;           // of the stage, around the sphere that holds the brain
  var HIT_RADIUS = 10;         // CSS pixels: how near a click must land to pick a dot
  var CLICK_SLOP = 4;          // CSS pixels a press may move and still be a click
  var FULL_WIDTH = 800;        // CSS pixels: below this the halos shrink so fresh dots stay apart
  var DISTANCE = 3.0;          // camera distance, in box units: near dots up to twice the far ones
  var DEPTH_SPAN = 1.1;        // box units either side of the centre that the depth cue spans
  var RIM_SPAN = 0.5;          // shell dots this near the centre's depth are on the outline
  var RIM_FLOOR = 0.15;        // a shell dot facing the eye keeps this share of its light
  var RIM_GROW = 0.4;          // ... and is this much smaller than one on the outline
  var DEFAULT_YAW = -0.55;     // radians (about 32°): a three-quarter view of the left side ...
  var DEFAULT_PITCH = 0.32;    // ... from above (about 18°), so the top and the gap show
  var PITCH_LIMIT = 1.35;
  var ZOOM_MIN = 0.6;
  var ZOOM_MAX = 8;
  var ZOOM_STEP = 1.25;
  var MAX_GROW = 2;            // dots grow with the square root of the zoom, at most this much
  var TURN_PER_PIXEL = 0.008;  // radians per CSS pixel of drag
  var KEY_TURN = 0.12;
  var KEY_MOVE = 0.08;         // box units per arrow press with Shift
  // The idle motion (issue 173) — tune here. At zoom 1 on a 1,300-pixel-wide canvas the edge of
  // the brain moves about 5-8 pixels a second at the fastest point of the sway; the amplitude is
  // divided by the zoom, so the on-screen speed is the same at any zoom. The twinkle's depth is
  // `layout.style.twinkle`.
  var DRIFT_YAW = 0.19;        // radians (about 11°) either way ...
  var DRIFT_YAW_MS = 45000;    // ... over 45 seconds
  var DRIFT_PITCH = 0.06;      // about 3.5° either way ...
  var DRIFT_PITCH_MS = 67000;  // ... over 67 seconds, out of step with the yaw
  var TWINKLE_MS = 5000;       // the fastest twinkle; each dot's is between this and twice it
  var IDLE_FRAME_MS = 50;      // the drift draws twenty frames a second
  var RESUME_MS = 4000;        // input on the map pauses the drift this long
  var REST_AFTER_MS = 300000;  // no input anywhere on the page for five minutes: the drift and the
  var REST_FADE_MS = 3000;     // ... twinkle slow to a stop over three seconds; input resumes them
  var MOVE_MS = 420;           // the eased camera move toward a picked dot
  var PULSE_MS = 650;
  var PULSE_REACH = 26;        // CSS pixels the pulse ring grows by
  var RING = 7;                // CSS pixels: the ring around the picked dot
  var SPRITE = 32;             // pixels of the pre-drawn dot and halo images
  var END_RING = 4.5;          // CSS pixels: the ring around a dot at the far end of a picked link
  var LABEL_GAP = 4;           // CSS pixels between a dot's edge and its title
  var LABEL_PAD = 2;           // CSS pixels two titles keep apart when placed
  var LABEL_CLEAR = 6;         // ... and a faded title needs this much room before it comes back
  var LABEL_FADE_MS = 250;
  var LABEL_TRIES = 4;         // candidates tried per title in the budget before giving up
  var REPLAY_MS = 13000;       // a replay from the first record to now
  var DATE_ONLY_SPAN = 172800; // seconds: a history longer than two days shows dates without times
  var AGENT_PULSE_MS = 3200;   // one breath of an agent ring
  var AGENT_ARC = 0.68;        // the share of an agent ring that is drawn; the rest is its gaps
  var AGENT_CLEAR = 4;         // CSS pixels between the picked dot's ring and its agent ring
  var PAUSE_ICON = "\u23F8\uFE0E";
  var PLAY_ICON = "\u25B6\uFE0E";
  var TOKENS = ["--map-bg", "--map-dot", "--map-recent", "--map-ring", "--map-link", "--map-label",
    "--map-agent"];
  var ELLIPSIS = "\u2026";

  var stage = canvas.closest(".map-stage");
  var viewport = canvas.parentElement;  // the focusable view around the canvas (keys)
  var details = panel.querySelector("[data-map-details]");
  var titleField = panel.querySelector("[data-field='title']");
  var hint = titleField.textContent;
  var motionButton = stage.querySelector("[data-map-motion]");
  var timeline = stage.querySelector("[data-map-timeline]");
  var replayButton = stage.querySelector("[data-map-replay]");
  var playhead = stage.querySelector("[data-map-playhead]");
  var dateField = stage.querySelector("[data-map-date]");
  var labelsButton = stage.querySelector("[data-map-labels]");
  var reduced = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  var kinds = {};
  var kindItems = panel.querySelectorAll("[data-map-kinds] [data-type]");
  for (var k = 0; k < kindItems.length; k++) {
    kinds[kindItems[k].getAttribute("data-type")] = {
      label: kindItems[k].textContent,
      route: kindItems[k].getAttribute("data-route")
    };
  }

  var data = null;
  var indexOf = {};
  var colours = {};
  var sprites = {};
  var centre = [0, 0, 0];
  var radius = 1;              // of the sphere around the shell, from `centre`
  var view = { width: 0, height: 0, ratio: 1, base: 1, offX: 0, offY: 0 };
  var camera = home();
  var move = null;             // { from, to, start } while the camera eases
  var pulse = null;            // { index, start } while the pulse ring grows
  var picked = -1;
  var pinnedArea = canvas.getAttribute("data-map-area") || "";
  var focusArea = pinnedArea;
  var paused = false;
  var onScreen = true;
  var lastInput = -Infinity;
  var lastActivity = 0;        // the last input anywhere on the page (for REST_AFTER_MS)
  var pace = 1;                // how fast the idle motion runs: 1 awake … 0 at rest
  var clock = 0;               // milliseconds of drift so far: it stands still while nothing drifts
  var shimmer = 0;             // milliseconds of twinkle so far: it also runs while a dot is picked
  var lastFrame = 0;
  var frame = 0;
  var timer = 0;
  var dirty = false;
  var nodes = null, shell = null, moons = null;  // projected: x, y, scale, depth factor, depth
  var ties = [];               // per node, the indexes at the other end of its links (all of them)
  var order = [];              // node indexes by `layout.rank`
  var texts = [];              // per node, the title as drawn (cut); "" for a sensitive item
  var widths = null;           // per node, the measured width of that title (NaN until measured)
  var font = "";
  var labelsOn = true;
  var labels = [];             // the titled dots: { index, side, alpha, shown }
  var placedFor = "";          // the camera, pick, focus and toggle the titles were chosen for
  var fading = false;
  var lastLabels = 0;
  var hover = -1;              // the dot under the mouse
  var progress = 1;            // the playhead: 0 at the first record … 1 at the present
  var moment = null;           // ... in seconds since 1970; null at the present
  var playing = false;
  var dates = null;            // the formatter of the playhead's date
  var agents = [];             // the node indexes that wear an agent ring
  var pointer = null;          // [x, y] while a mouse is over the canvas and not pressed

  function home() { return { yaw: DEFAULT_YAW, pitch: DEFAULT_PITCH, zoom: 1, panX: 0, panY: 0 }; }
  function still() { return !!(reduced && reduced.matches); }
  function clamp(value, low, high) { return Math.max(low, Math.min(high, value)); }

  function readColours() {
    var style = window.getComputedStyle(canvas);
    for (var i = 0; i < TOKENS.length; i++) {
      colours[TOKENS[i]] = style.getPropertyValue(TOKENS[i]).trim();
    }
    var family = window.getComputedStyle(document.body).fontFamily || "sans-serif";
    font = data.layout.style.label_size + "px " + family;
    if (widths) { widths.fill(NaN); }
    sprites.dot = disc(colours["--map-dot"]);
    sprites.fresh = disc(colours["--map-recent"]);
    sprites.halo = halo(colours["--map-recent"]);
  }

  // Pre-drawn images: one drawImage per dot is far cheaper than a path per dot.
  function sprite(paint) {
    var image = document.createElement("canvas");
    image.width = image.height = SPRITE;
    paint(image.getContext("2d"), SPRITE / 2);
    return image;
  }
  function disc(colour) {
    return sprite(function (pen, half) {
      pen.fillStyle = colour;
      pen.beginPath(); pen.arc(half, half, half - 1, 0, Math.PI * 2); pen.fill();
    });
  }
  function halo(colour) {        // soft light from stacked faint circles, no gradient colour stops
    return sprite(function (pen, half) {
      pen.fillStyle = colour;
      pen.globalAlpha = 0.14;
      for (var r = half; r > 2; r -= 2) {
        pen.beginPath(); pen.arc(half, half, r, 0, Math.PI * 2); pen.fill();
      }
    });
  }

  // -- the camera ---------------------------------------------------------------------------------

  // The sway, divided by the zoom so it moves the same few pixels on screen at any zoom.
  function drift() {
    if (still()) { return { yaw: 0, pitch: 0 }; }
    return {
      yaw: DRIFT_YAW / camera.zoom * Math.sin(Math.PI * 2 * clock / DRIFT_YAW_MS),
      pitch: DRIFT_PITCH / camera.zoom * Math.sin(Math.PI * 2 * clock / DRIFT_PITCH_MS)
    };
  }

  // Turn, then perspective: `out` gets, per point, screen x, y, size scale, depth factor
  // (1 near … `depth_far` far) and the raw depth.
  function project(points, offset, out, cam) {
    var sway = drift();
    var yaw = cam.yaw + sway.yaw, pitch = cam.pitch + sway.pitch;
    var cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    var far = data.layout.style.depth_far;
    var scale = view.base * cam.zoom;
    var midX = view.width / 2 + view.offX, midY = view.height / 2 + view.offY;
    for (var i = 0, o = 0; i < points.length; i++, o += 5) {
      var p = points[i];
      var x = p[offset] - centre[0], y = p[offset + 1] - centre[1], z = p[offset + 2] - centre[2];
      var x1 = cy * x + sy * z, z1 = -sy * x + cy * z;
      var y2 = cp * y - sp * z1, z2 = sp * y + cp * z1;
      var persp = DISTANCE / (DISTANCE + z2);
      out[o] = midX + (x1 - cam.panX) * scale * persp;
      out[o + 1] = midY + (y2 - cam.panY) * scale * persp;
      out[o + 2] = persp;
      out[o + 3] = 1 - (1 - far) * clamp((z2 + DEPTH_SPAN) / (2 * DEPTH_SPAN), 0, 1);
      out[o + 4] = z2;
    }
  }

  // Where a point lands in the turned frame, before perspective — the pan that centres it.
  function turned(point) {
    var sway = drift();
    var yaw = camera.yaw + sway.yaw, pitch = camera.pitch + sway.pitch;
    var x = point[0] - centre[0], y = point[1] - centre[1], z = point[2] - centre[2];
    var x1 = Math.cos(yaw) * x + Math.sin(yaw) * z, z1 = -Math.sin(yaw) * x + Math.cos(yaw) * z;
    return [x1, Math.cos(pitch) * y - Math.sin(pitch) * z1];
  }

  // Fit the brain's bounding sphere into the stage, so no turn takes it outside at zoom 1: the
  // sphere's nearest point is enlarged most by the perspective.
  function fit() {
    var width = canvas.clientWidth;
    var height = canvas.clientHeight;
    var ratio = Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO);
    if (width === view.width && height === view.height && ratio === view.ratio) { return; }
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    var reach = radius * DISTANCE / Math.sqrt(DISTANCE * DISTANCE - radius * radius);
    view = {
      width: width, height: height, ratio: ratio, offX: 0, offY: 0,
      base: Math.min(width, height) * (1 - 2 * MARGIN) / (2 * reach)
    };
  }

  function ease(t) { return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; }

  // Go to `target`: at once under reduced motion, else eased over `MOVE_MS`.
  function travel(target) {
    if (still()) { camera = target; move = null; } else {
      move = { from: camera, to: target, start: performance.now() };
    }
    wake();
  }

  function stepCamera(now) {
    if (!move) { return; }
    var t = clamp((now - move.start) / MOVE_MS, 0, 1), e = ease(t), next = {};
    for (var key in move.to) {
      if (move.to.hasOwnProperty(key)) { next[key] = move.from[key] + (move.to[key] - move.from[key]) * e; }
    }
    camera = next;
    if (t >= 1) { move = null; }
  }

  function zoomAt(factor, x, y) {
    var zoom = clamp(camera.zoom * factor, ZOOM_MIN, ZOOM_MAX);
    var scaleBefore = view.base * camera.zoom, scaleAfter = view.base * zoom;
    var dx = x - view.width / 2 - view.offX, dy = y - view.height / 2 - view.offY;
    camera = {
      yaw: camera.yaw, pitch: camera.pitch, zoom: zoom,
      panX: camera.panX + dx / scaleBefore - dx / scaleAfter,
      panY: camera.panY + dy / scaleBefore - dy / scaleAfter
    };
    move = null;
  }

  function turn(dYaw, dPitch) {
    camera.yaw += dYaw;
    camera.pitch = clamp(camera.pitch + dPitch, -PITCH_LIMIT, PITCH_LIMIT);
    move = null;
  }

  function pan(dx, dy) {
    var scale = view.base * camera.zoom;
    camera.panX -= dx / scale;
    camera.panY -= dy / scale;
    move = null;
  }

  // -- drawing ------------------------------------------------------------------------------------

  function outside(index) {
    return focusArea !== "" && data.nodes[index].area !== focusArea;
  }

  // Had this node (or satellite) appeared by the playhead? At the present, always.
  function born(index) { return moment === null || data.layout.timeline.nodes[index] <= moment; }
  function moonBorn(index) { return moment === null || data.layout.timeline.satellites[index] <= moment; }

  // A slow, unsynchronised breath per dot: 1 at its brightest, 1 - amount at its faintest.
  function twinkle(index, amount) {
    if (still()) { return 1; }
    var period = TWINKLE_MS * (1 + ((index * 0.6180339) % 1));
    return 1 - amount * (0.5 + 0.5 * Math.sin(Math.PI * 2 * shimmer / period + index * 2.3999));
  }

  // Zooming in grows the dots a little (not in proportion, so a cluster opens up).
  function grow() { return Math.min(MAX_GROW, Math.sqrt(camera.zoom)); }

  function drawShell(style) {
    var scale = grow();
    context.fillStyle = colours["--map-dot"];
    for (var i = 0, o = 0; i < data.layout.shell.length; i++, o += 5) {
      // The outline (dots near the centre's depth) carries the form: firmer and a little larger.
      // Shell dots do not twinkle — they are the brain's surface, not stars.
      var rim = 1 - Math.min(1, Math.abs(shell[o + 4]) / RIM_SPAN);
      var size = style.shell_size * shell[o + 2] * scale * (1 - RIM_GROW + RIM_GROW * rim);
      context.globalAlpha = style.shell_alpha * (RIM_FLOOR + (1 - RIM_FLOOR) * rim * rim) *
        (0.6 + 0.4 * shell[o + 3]);
      context.fillRect(shell[o] - size / 2, shell[o + 1] - size / 2, size, size);
    }
  }

  // Links in four depth bands, each one path: near ones clearer, far ones fainter, and all of them
  // clearer and a little wider as the camera zooms in (up to the style's caps).
  function drawLinks(style) {
    var links = data.layout.links;
    var gain = Math.min(style.link_zoom_cap, Math.pow(camera.zoom, style.link_zoom));
    context.strokeStyle = colours["--map-link"];
    context.lineWidth = Math.min(style.link_width_max, style.link_width * Math.sqrt(camera.zoom));
    for (var band = 0; band < 8; band++) {   // 4 depth bands × (dimmed, in focus)
      var faded = band >= 4, depth = (band % 4 + 0.5) / 4;
      context.globalAlpha = style.link_alpha * gain * (style.link_far + (1 - style.link_far) * depth) *
        (faded ? style.dim : 1);
      context.beginPath();
      for (var i = 0; i < links.length; i++) {
        var a = links[i][0] * 5, b = links[i][1] * 5;
        var own = Math.min(3, Math.floor((nodes[a + 3] + nodes[b + 3]) / 2 * 4));
        if (!born(links[i][0]) || !born(links[i][1])) { continue; }
        if (own !== band % 4 || (outside(links[i][0]) && outside(links[i][1])) !== faded) { continue; }
        context.moveTo(nodes[a], nodes[a + 1]);
        context.lineTo(nodes[b], nodes[b + 1]);
      }
      context.stroke();
    }
  }

  // Every link of one dot (also those inside its region, which `layout.links` leaves out), in the
  // ring colour: the picked dot's brightly, the hovered dot's more lightly.
  function drawTies(index, alpha, width) {
    if (index < 0 || !born(index)) { return; }
    var a = index * 5, list = ties[index];
    context.strokeStyle = colours["--map-ring"];
    context.globalAlpha = alpha;
    context.lineWidth = width;
    context.beginPath();
    for (var i = 0; i < list.length; i++) {
      if (!born(list[i])) { continue; }
      var b = list[i] * 5;
      context.moveTo(nodes[a], nodes[a + 1]);
      context.lineTo(nodes[b], nodes[b + 1]);
    }
    context.stroke();
  }

  // A small ring around each dot at the far end of the picked dot's links.
  function drawEnds(style) {
    if (picked < 0 || !born(picked)) { return; }
    var list = ties[picked];
    context.strokeStyle = colours["--map-ring"];
    context.lineWidth = 1;
    for (var i = 0; i < list.length; i++) {
      if (!born(list[i])) { continue; }
      var o = list[i] * 5;
      context.globalAlpha = style.link_end_alpha * (outside(list[i]) ? style.dim : 1);
      context.beginPath(); context.arc(nodes[o], nodes[o + 1], END_RING, 0, Math.PI * 2); context.stroke();
    }
  }

  function drawMoons(style) {
    var list = data.layout.satellites, scale = grow();
    context.fillStyle = colours["--map-dot"];
    for (var i = 0, o = 0; i < list.length; i++, o += 5) {
      if (!moonBorn(i)) { continue; }
      var size = style.satellite_size * moons[o + 2] * scale;
      context.globalAlpha = style.satellite_alpha * moons[o + 3] * (outside(list[i][0]) ? style.dim : 1);
      context.fillRect(moons[o] - size / 2, moons[o + 1] - size / 2, size, size);
    }
  }

  // Real dots, added light: never under `node_alpha`; above it, age (glow), depth and twinkle.
  // A dot changed in the last 24 hours takes the fresh colour and a halo.
  function drawNodes(style) {
    var layout = data.layout;
    var shrink = Math.min(1, view.width / FULL_WIDTH), scale = grow();
    for (var i = 0, o = 0; i < layout.points.length; i++, o += 5) {
      if (!born(i)) { continue; }
      var dim = outside(i) ? style.dim : 1, x = nodes[o], y = nodes[o + 1], near = nodes[o + 2] * scale;
      var light = nodes[o + 3] * twinkle(i, style.twinkle), radius;
      if (layout.fresh[i]) {
        radius = style.fresh_radius * near;
        if (dim === 1) {  // the halo's size follows depth only; the twinkle is in its light
          var glowSize = (4 + 7 * nodes[o + 3]) * shrink * near + radius;
          context.globalAlpha = style.halo_alpha * light;
          context.drawImage(sprites.halo, x - glowSize, y - glowSize, glowSize * 2, glowSize * 2);
        }
        context.globalAlpha = (style.node_alpha + (style.fresh_alpha - style.node_alpha) * light) * dim;
        context.drawImage(sprites.fresh, x - radius, y - radius, radius * 2, radius * 2);
        continue;
      }
      var glow = layout.glow[i];
      radius = Math.max(1, (style.node_radius + style.node_radius_glow * glow) * near);
      context.globalAlpha = (style.node_alpha + (1 - style.node_alpha) * glow * light) * dim;
      context.drawImage(sprites.dot, x - radius, y - radius, radius * 2, radius * 2);
    }
  }

  // How far an agent ring sits from its dot's centre with its breath at `breath` (0 … 1); around the
  // picked dot it stays clear of the picked ring.
  function agentRadius(index, style, breath) {
    var least = index === picked ? RING + AGENT_CLEAR : 0;
    return Math.max(least, style.fresh_radius * nodes[index * 5 + 2] * grow() + style.agent_gap) +
      style.agent_pulse * breath;
  }

  // The agent rings: arcs with gaps, not a whole circle, so the shape alone tells one from the
  // picked dot's ring. Each breathes out of step with the others; under reduced motion none does.
  function drawAgents(style) {
    if (moment !== null) { return; }
    var step = Math.PI * 2 / style.agent_arcs;
    context.strokeStyle = colours["--map-agent"];
    context.lineWidth = style.agent_width;
    for (var faded = 0; faded < 2; faded++) {
      context.globalAlpha = style.agent_alpha * (faded ? style.dim : 1);
      context.beginPath();
      for (var i = 0; i < agents.length; i++) {
        var index = agents[i], x = nodes[index * 5], y = nodes[index * 5 + 1];
        if (outside(index) !== (faded === 1)) { continue; }
        var breath = still() ? 0 : 0.5 + 0.5 * Math.sin(Math.PI * 2 * shimmer / AGENT_PULSE_MS + index * 2.3999);
        var r = agentRadius(index, style, breath);
        for (var arc = 0; arc < style.agent_arcs; arc++) {
          var from = arc * step - Math.PI / 2;
          context.moveTo(x + r * Math.cos(from), y + r * Math.sin(from));
          context.arc(x, y, r, from, from + step * AGENT_ARC);
        }
      }
      context.stroke();
    }
  }

  function drawPick(now) {
    if (picked < 0) { return; }
    if (!born(picked)) { pulse = null; return; }  // a pulse left running would ask for frames forever
    var o = picked * 5;
    context.strokeStyle = colours["--map-ring"];
    context.globalAlpha = 1;
    context.lineWidth = 1.5;
    context.beginPath(); context.arc(nodes[o], nodes[o + 1], RING, 0, Math.PI * 2); context.stroke();
    if (!pulse || pulse.index !== picked) { return; }
    var t = (now - pulse.start) / PULSE_MS;
    if (t >= 1) { pulse = null; return; }
    var out = 1 - Math.pow(1 - t, 3);
    context.globalAlpha = 0.8 * (1 - t);
    context.lineWidth = 1.2;
    context.beginPath();
    context.arc(nodes[o], nodes[o + 1], RING + PULSE_REACH * out, 0, Math.PI * 2);
    context.stroke();
  }

  function draw(now) {
    var layout = data.layout, style = layout.style;
    fit();
    project(layout.points, 0, nodes, camera);
    project(layout.shell, 0, shell, camera);
    project(layout.satellites, 1, moons, camera);
    context.setTransform(view.ratio, 0, 0, view.ratio, 0, 0);
    context.globalCompositeOperation = "source-over";
    context.globalAlpha = 1;
    context.fillStyle = colours["--map-bg"];
    context.fillRect(0, 0, view.width, view.height);
    hover = pointer && !press ? nearest(pointer[0], pointer[1]) : -1;  // nothing hovers while dragging
    canvas.classList.toggle("map-pointing", hover >= 0);
    drawShell(style);
    drawLinks(style);
    var width = Math.min(style.link_width_max, style.link_width * Math.sqrt(camera.zoom));
    if (hover !== picked) { drawTies(hover, style.link_hover_alpha, width); }
    drawTies(picked, style.link_pick_alpha, Math.max(width, style.link_pick_width));
    context.globalCompositeOperation = "lighter";
    drawMoons(style);
    drawNodes(style);
    context.globalCompositeOperation = "source-over";
    drawAgents(style);
    drawEnds(style);
    drawPick(now);
    drawLabels(style, now);
  }

  // -- titles -------------------------------------------------------------------------------------

  // The title as drawn: cut to `label_chars` characters (code points, so Korean cuts cleanly).
  // The title as drawn: at most `label_chars` characters; a longer one keeps its start and its last
  // `label_tail` characters around an ellipsis, so "… Manager (3)" and "… Manager (11)" still differ.
  // Characters are graphemes where the browser can tell (an emoji or a flag is one), else code points.
  var segmenter = window.Intl && Intl.Segmenter ? new Intl.Segmenter(undefined, { granularity: "grapheme" }) : null;
  function graphemes(title) {
    return segmenter ? Array.from(segmenter.segment(title), function (part) { return part.segment; })
      : Array.from(title);
  }
  function cut(title, most, tail) {
    var chars = graphemes(title);
    if (chars.length <= most) { return title; }
    var head = most - 1 - tail;
    return chars.slice(0, head).join("").replace(/\s+$/, "") + ELLIPSIS +
      chars.slice(chars.length - tail).join("").replace(/^\s+/, "");
  }

  function widthOf(index) {
    if (isNaN(widths[index])) { widths[index] = context.measureText(texts[index]).width; }
    return widths[index];
  }

  // The box a title takes beside its dot — to the right, or to the left (`side` -1).
  function box(index, side, width, style) {
    var o = index * 5, gap = LABEL_GAP + 3 * nodes[o + 2] * grow(), h = style.label_size + 2;
    if (index === picked) { gap = Math.max(gap, RING + LABEL_GAP); }  // clear of the picked ring
    if (data.nodes[index].agent_at) { gap = Math.max(gap, agentRadius(index, style, 1) + LABEL_GAP); }
    var left = side > 0 ? nodes[o] + gap : nodes[o] - gap - width;
    return { x: left, y: nodes[o + 1] - h / 2, w: width, h: h };
  }
  function inside(b) { return b.x >= 0 && b.y >= 0 && b.x + b.w <= view.width && b.y + b.h <= view.height; }
  function hits(b, boxes, pad) {
    for (var i = 0; i < boxes.length; i++) {
      var c = boxes[i];
      if (b.x < c.x + c.w + pad && c.x < b.x + b.w + pad && b.y < c.y + c.h + pad && c.y < b.y + b.h + pad) {
        return true;
      }
    }
    return false;
  }

  // What the titles were chosen for: a change here (not the drift, which is outside the camera)
  // chooses them again.
  function placement() {
    return [camera.yaw, camera.pitch, camera.zoom, camera.panX, camera.panY, view.width, view.height,
      picked, focusArea, labelsOn].join(" ");
  }

  // Walk the dots by rank — a tie goes to the nearer dot — and title each one in view and not
  // dimmed whose title fits on the canvas beside it without touching one already placed, until
  // the zoom's budget is spent.
  function placeLabels(style) {
    labels = [];
    placedFor = placement();
    if (!labelsOn) { return; }
    // A canvas narrower than `FULL_WIDTH` (a phone) takes proportionally fewer titles.
    var budget = Math.round(style.label_count * Math.min(1, view.width / FULL_WIDTH) *
      Math.pow(Math.max(1, camera.zoom), style.label_zoom));
    var boxes = picked >= 0 && texts[picked] ? [box(picked, 1, widthOf(picked), style)] : [];
    var tries = budget * LABEL_TRIES, rank = data.layout.rank;
    for (var i = 0; i < order.length && labels.length < budget && tries > 0;) {
      var group = [], j = i;
      for (; j < order.length && rank[order[j]] === rank[order[i]]; j++) {
        var n = order[j], o = n * 5;
        if (n !== picked && texts[n] && !outside(n) && nodes[o] >= 0 && nodes[o] <= view.width &&
            nodes[o + 1] >= 0 && nodes[o + 1] <= view.height) { group.push(n); }
      }
      group.sort(function (a, b) { return nodes[a * 5 + 4] - nodes[b * 5 + 4]; });
      for (var g = 0; g < group.length && labels.length < budget && tries > 0; g++, tries--) {
        var w = widthOf(group[g]), side = 1, b = box(group[g], 1, w, style);
        if (!inside(b)) { side = -1; b = box(group[g], -1, w, style); }
        if (!inside(b) || hits(b, boxes, LABEL_PAD)) { continue; }
        boxes.push(b);
        labels.push({ index: group[g], side: side, alpha: 1, shown: true });
      }
      i = j;
    }
  }

  // Every frame: the picked and hovered dots first, then the placed titles in rank order — one that
  // now overlaps an earlier title or leaves the canvas fades out, and fades back once clear.
  function drawLabels(style, now) {
    context.font = font;
    if (placement() !== placedFor) { placeLabels(style); }
    var step = still() ? 1 : clamp((now - lastLabels) / LABEL_FADE_MS, 0, 1);
    lastLabels = now;
    var boxes = [], forced = [], i;
    // A dot without a title (a sensitive item) gets no label at all — the side panel says what it is.
    if (picked >= 0 && texts[picked] && born(picked)) { forced.push(picked); }
    if (hover >= 0 && hover !== picked && texts[hover]) { forced.push(hover); }
    for (i = 0; i < forced.length; i++) {
      var title = texts[forced[i]], w = widthOf(forced[i]), b = box(forced[i], 1, w, style);
      if (!inside(b) && inside(box(forced[i], -1, w, style))) { b = box(forced[i], -1, w, style); }
      boxes.push(b);
      forced[i] = { box: b, text: title };
    }
    fading = false;
    context.textBaseline = "middle";
    context.lineJoin = "round";
    context.lineWidth = style.label_outline;
    context.strokeStyle = colours["--map-bg"];
    context.fillStyle = colours["--map-label"];
    for (i = 0; i < labels.length; i++) {
      var label = labels[i];
      if (!born(label.index)) { label.alpha = 0; continue; }     // it comes with its dot
      if (label.index === hover) { label.alpha = 0; continue; }  // drawn as the hovered one
      var at = box(label.index, label.side, widthOf(label.index), style);
      label.shown = inside(at) && !hits(at, boxes, label.shown ? 0 : LABEL_CLEAR);
      if (label.shown) { boxes.push(at); }
      label.alpha = clamp(label.alpha + (label.shown ? step : -step), 0, 1);
      if (label.alpha !== (label.shown ? 1 : 0)) { fading = true; }
      if (label.alpha > 0) { text(texts[label.index], at, label.alpha); }
    }
    for (i = 0; i < forced.length; i++) { text(forced[i].text, forced[i].box, 1); }
  }

  function text(title, at, alpha) {
    context.globalAlpha = alpha;
    context.strokeText(title, at.x, at.y + at.h / 2);
    context.fillText(title, at.x, at.y + at.h / 2);
  }

  // -- the frame loop -----------------------------------------------------------------------------

  // The idle motion runs — also while a dot is picked: its ring, pulse and title follow it.
  function idling(now) {
    return !still() && !paused && !playing && onScreen && !document.hidden && now - lastInput >= RESUME_MS;
  }

  // At rest: the page has had no input for `REST_AFTER_MS` and the motion has slowed to a stop.
  function resting(now) { return pace === 0 && now - lastActivity >= REST_AFTER_MS; }

  // One frame now when something changed or eases, or a replay plays on screen; else, while drifting, one every
  // `IDLE_FRAME_MS`; else none until the next change. Never while the tab is hidden.
  function schedule() {
    if (frame || timer || document.hidden || !data) { return; }
    var now = performance.now();
    if (dirty || move || pulse || fading || (playing && onScreen)) {
      frame = window.requestAnimationFrame(tick);
    } else if (!still() && !paused && !playing && onScreen && !resting(now)) {
      var wait = Math.max(IDLE_FRAME_MS - (now - lastFrame), RESUME_MS - (now - lastInput), 0);
      timer = window.setTimeout(function () {
        timer = 0;
        frame = window.requestAnimationFrame(tick);
      }, wait);
    }
  }

  function tick(now) {
    frame = 0;
    if (idling(now)) {
      var step = Math.min(now - lastFrame, 2 * IDLE_FRAME_MS);
      var awake = now - lastActivity < REST_AFTER_MS;
      var real = now - lastFrame;  // the fade runs on the wall clock, however few frames there are
      pace = clamp(pace + (awake ? real : -real) / REST_FADE_MS, 0, 1);
      shimmer += step * pace;
      clock += step * pace;
    }
    if (playing && onScreen) { stepReplay(now); }
    lastFrame = now;
    dirty = false;
    stepCamera(now);
    draw(now);
    schedule();
  }

  function wake() {
    dirty = true;
    if (timer && (move || pulse || dirty)) { window.clearTimeout(timer); timer = 0; }
    schedule();
  }

  // -- the replay -----------------------------------------------------------------------------------

  // A long gap between frames (a hidden tab, a slow frame) does not jump the playhead; reduced motion
  // switched on during a replay ends it.
  function stepReplay(now) {
    seek(still() ? 1 : progress + clamp(now - lastFrame, 0, 2 * IDLE_FRAME_MS) / REPLAY_MS);
    if (progress === 1) { play(false); }
  }

  function seek(to) {
    var line = data.layout.timeline;
    progress = clamp(to, 0, 1);
    moment = progress === 1 ? null : line.start + (line.end - line.start) * progress;
    playhead.value = String(Math.round(progress * Number(playhead.max)));
    var date = dates.format(new Date((moment === null ? line.end : moment) * 1000));
    if (moment === null) { date += " \u00B7 " + timeline.getAttribute("data-now"); }
    if (dateField.textContent !== date) {
      dateField.textContent = date;
      playhead.setAttribute("aria-valuetext", date);
    }
  }

  // One fixed name ("Replay") and `aria-pressed`, like the motion button. When a replay stops, the
  // drift waits as after any input, so the last picture of a replay is the map without one.
  function play(on) {
    playing = on;
    replayButton.setAttribute("aria-pressed", on ? "true" : "false");
    replayButton.querySelector("[data-map-replay-icon]").textContent = on ? PAUSE_ICON : PLAY_ICON;
    touched();
  }

  // From the present, start over; under reduced motion, go straight to the end.
  function replay() {
    if (playing) { play(false); return; }
    if (still()) { seek(1); return; }
    if (progress === 1) { seek(0); }
    lastFrame = performance.now();
    play(true);
  }

  // An empty map has nothing to replay: the row stays hidden.
  function startTimeline() {
    var line = data.layout.timeline;
    timeline.hidden = data.nodes.length === 0;
    var options = { year: "numeric", month: "short", day: "numeric" };
    if (line.end - line.start <= DATE_ONLY_SPAN) {
      options.hour = options.minute = "2-digit";
      dateField.classList.add("map-timeline-times");
    }
    dates = new Intl.DateTimeFormat(document.documentElement.lang || undefined, options);
    seek(1);
    // Taking hold of the thumb stops a replay at once, before it has moved.
    playhead.addEventListener("pointerdown", function () { if (playing) { play(false); } });
    playhead.addEventListener("input", function () {
      if (playing) { play(false); }
      seek(Number(playhead.value) / Number(playhead.max));
      touched();
      wake();
    });
  }

  function touched() { lastInput = performance.now(); }

  // Any input on the page keeps the idle motion awake, or wakes it from rest. Not "input on the
  // map": a pointer moving over the page does not pause the drift, it only keeps it going.
  function stirred() {
    var now = performance.now(), was = resting(now);
    lastActivity = now;
    if (was) { lastFrame = now; schedule(); }
  }
  ["pointermove", "pointerdown", "keydown", "wheel", "touchstart", "scroll"].forEach(function (type) {
    window.addEventListener(type, stirred, { passive: true, capture: true });
  });

  // -- the side panel -----------------------------------------------------------------------------

  function setField(name, text) {
    var field = panel.querySelector("[data-field='" + name + "']");
    field.textContent = text;
    return field;
  }

  function when(stamp) {
    var at = new Date(stamp);
    return isNaN(at) ? stamp : at.toLocaleString(document.documentElement.lang || undefined);
  }

  function show(index) {
    var node = data.nodes[index];
    var sensitive = node.title === "";
    var kind = kinds[node.type] || { label: node.type, route: "" };
    picked = index;
    titleField.textContent = sensitive ? panel.getAttribute("data-sensitive") : node.title;
    setField("summary", sensitive ? "" : (node.summary || "")).hidden = sensitive || !node.summary;
    setField("type", kind.label);
    setField("changed", when(node.updated_at));
    setField("agent", node.agent_at ? when(node.agent_at) : "");
    var agentRow = panel.querySelectorAll("[data-agent-row]");
    for (var r = 0; r < agentRow.length; r++) { agentRow[r].hidden = !node.agent_at; }
    setField("links", String(data.layout.degree[index]));
    panel.querySelector("[data-field='open']").href = kind.route + "/" + encodeURIComponent(node.id);
    details.hidden = false;
    panel.removeAttribute("data-idle");
    var marked = root.querySelectorAll("[data-node].map-selected");
    for (var i = 0; i < marked.length; i++) { marked[i].classList.remove("map-selected"); }
    var items = root.querySelectorAll("[data-node='" + node.id + "']");
    for (var j = 0; j < items.length; j++) { items[j].classList.add("map-selected"); }
    towards(index);
  }

  // A pulse out of the picked dot and an eased move that brings it toward the middle — all the
  // way once zoomed in, half way at the whole-brain view so the brain stays in frame. A dot that had
  // not appeared by the playhead has neither: the camera does not go to an empty spot.
  function towards(index) {
    if (!born(index)) { touched(); wake(); return; }
    var at = turned(data.layout.points[index]), share = Math.min(1, camera.zoom / 2);
    pulse = still() ? null : { index: index, start: performance.now() };
    touched();
    travel({
      yaw: camera.yaw, pitch: camera.pitch, zoom: camera.zoom,
      panX: camera.panX + (at[0] - camera.panX) * share,
      panY: camera.panY + (at[1] - camera.panY) * share
    });
  }

  function close() {
    picked = -1;
    pulse = null;
    titleField.textContent = hint;
    details.hidden = true;
    panel.setAttribute("data-idle", "");
    wake();
  }

  // The dot nearest the pointer on screen within `HIT_RADIUS`; on a tie, the one nearer the eye.
  function nearest(x, y) {
    var best = -1, bestDistance = HIT_RADIUS * HIT_RADIUS, bestDepth = Infinity;
    for (var o = 0, i = 0; o < nodes.length; o += 5, i++) {
      if (!born(i)) { continue; }
      var dx = nodes[o] - x, dy = nodes[o + 1] - y, distance = dx * dx + dy * dy;
      if (distance < bestDistance || (distance === bestDistance && nodes[o + 4] < bestDepth)) {
        best = i; bestDistance = distance; bestDepth = nodes[o + 4];
      }
    }
    return best;
  }

  // -- input --------------------------------------------------------------------------------------

  var press = null;            // the mouse or pen press being dragged
  var dragged = false;
  var pinch = null;            // the two-finger gesture

  function local(event) {
    var box = canvas.getBoundingClientRect();
    return [event.clientX - box.left, event.clientY - box.top];
  }

  // The middle button is left to the browser (autoscroll). The press does not select text when it
  // drags out of the canvas; focus still moves to the view, as a click would move it.
  canvas.addEventListener("pointerdown", function (event) {
    if (!data || event.pointerType === "touch" || event.button === 1) { return; }
    event.preventDefault();
    viewport.focus({ preventScroll: true });
    var moving = event.button === 2 || event.shiftKey || event.altKey;
    press = { x: event.clientX, y: event.clientY, moving: moving, travelled: 0 };
    dragged = false;
    try { canvas.setPointerCapture(event.pointerId); } catch (error) { /* a pointer already gone */ }
    touched();
  });
  canvas.addEventListener("pointermove", function (event) {
    if (!data || event.pointerType === "touch") { return; }
    if (!press) { hoverAt(local(event)); return; }
    if (event.buttons === 0) { release(); return; }  // the release was missed: stop turning
    var dx = event.clientX - press.x, dy = event.clientY - press.y;
    press.x = event.clientX; press.y = event.clientY;
    press.travelled += Math.abs(dx) + Math.abs(dy);
    if (press.travelled < CLICK_SLOP) { return; }
    dragged = true;
    canvas.classList.add("map-dragging");
    if (press.moving) { pan(dx, dy); } else { turn(dx * TURN_PER_PIXEL, dy * TURN_PER_PIXEL); }
    touched();
    wake();
  });
  function release() { press = null; canvas.classList.remove("map-dragging"); }
  // The dot under a resting mouse is titled and its links light up; hovering is not input that
  // pauses the drift.
  function hoverAt(at) {
    pointer = at;
    var found = at ? nearest(at[0], at[1]) : -1;
    if (found !== hover) { hover = found; wake(); }
  }
  canvas.addEventListener("pointerleave", function () { if (data) { hoverAt(null); } });
  canvas.addEventListener("pointerup", release);
  canvas.addEventListener("pointercancel", release);
  canvas.addEventListener("lostpointercapture", release);
  canvas.addEventListener("contextmenu", function (event) { event.preventDefault(); });
  canvas.addEventListener("click", function (event) {
    if (!data || dragged) { dragged = false; return; }
    var at = local(event);
    var found = nearest(at[0], at[1]);
    if (found >= 0) { show(found); } else { close(); }
  });
  canvas.addEventListener("dblclick", function () { if (data) { reset(); } });
  canvas.addEventListener("wheel", function (event) {
    if (!data || !(event.ctrlKey || event.metaKey)) { return; }  // a plain wheel scrolls the page
    event.preventDefault();
    var at = local(event);
    zoomAt(Math.exp(-event.deltaY * 0.0025), at[0], at[1]);
    touched();
    wake();
  }, { passive: false });

  // Two fingers turn (drag) and zoom (pinch, toward the fingers); one finger is the page's.
  function fingers(event) {
    var a = event.touches[0], b = event.touches[1], box = canvas.getBoundingClientRect();
    return {
      x: (a.clientX + b.clientX) / 2 - box.left, y: (a.clientY + b.clientY) / 2 - box.top,
      span: Math.max(1, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY))
    };
  }
  canvas.addEventListener("touchstart", function (event) {
    if (!data || event.touches.length !== 2) { pinch = null; return; }
    event.preventDefault();
    pinch = fingers(event);
    touched();
  }, { passive: false });
  canvas.addEventListener("touchmove", function (event) {
    if (!pinch || event.touches.length !== 2) { return; }
    event.preventDefault();
    var now = fingers(event);
    turn((now.x - pinch.x) * TURN_PER_PIXEL, (now.y - pinch.y) * TURN_PER_PIXEL);
    zoomAt(now.span / pinch.span, now.x, now.y);
    pinch = now;
    touched();
    wake();
  }, { passive: false });
  canvas.addEventListener("touchend", function (event) {
    if (event.touches.length < 2) { pinch = null; }
  });

  viewport.addEventListener("keydown", function (event) {
    if (!data || event.altKey || event.ctrlKey || event.metaKey) { return; }
    var key = event.key, step = event.shiftKey ? KEY_MOVE * view.base * camera.zoom : 0;
    if (key === "ArrowLeft") { if (step) { pan(step, 0); } else { turn(-KEY_TURN, 0); } }
    else if (key === "ArrowRight") { if (step) { pan(-step, 0); } else { turn(KEY_TURN, 0); } }
    else if (key === "ArrowUp") { if (step) { pan(0, step); } else { turn(0, -KEY_TURN); } }
    else if (key === "ArrowDown") { if (step) { pan(0, -step); } else { turn(0, KEY_TURN); } }
    else if (key === "+" || key === "=") { zoomBy(ZOOM_STEP); }
    else if (key === "-" || key === "_") { zoomBy(1 / ZOOM_STEP); }
    else if (key === "0") { reset(); }
    else { return; }
    event.preventDefault();
    touched();
    wake();
  });

  function zoomBy(factor) {
    zoomAt(factor, view.width / 2 + view.offX, view.height / 2 + view.offY);
  }
  function reset() { touched(); travel(home()); }

  function control(name, action) {
    var button = stage.querySelector("[data-map-" + name + "]");
    if (button) { button.addEventListener("click", function () { if (data) { action(); touched(); wake(); } }); }
  }
  control("zoom-in", function () { zoomBy(ZOOM_STEP); });
  control("zoom-out", function () { zoomBy(1 / ZOOM_STEP); });
  control("reset", reset);
  // While a replay plays this always stops it, and the motion is (or stays) paused.
  control("motion", function () {
    paused = playing || !paused;
    if (playing) { play(false); }
    motionLabel();
  });
  control("replay", replay);
  control("labels", function () {
    labelsOn = !labelsOn;
    labelsButton.setAttribute("aria-pressed", labelsOn ? "true" : "false");
  });

  function motionLabel() {
    if (!motionButton) { return; }
    motionButton.hidden = still();  // nothing moves to pause
    // One fixed name ("Pause motion") and `aria-pressed`; the icon shows the state as well.
    motionButton.setAttribute("aria-pressed", paused ? "true" : "false");
    var icon = motionButton.querySelector("[data-map-motion-icon]");
    if (icon) { icon.textContent = paused ? PLAY_ICON : PAUSE_ICON; }
  }
  if (reduced && reduced.addEventListener) {
    reduced.addEventListener("change", function () { motionLabel(); move = null; pulse = null; wake(); });
  }

  root.addEventListener("focusin", function (event) {
    var target = event.target;
    if (!data || !(target instanceof Element)) { return; }
    var key = areaOf(target);
    if (key !== null) { setFocusArea(key); return; }
    var item = target.closest("[data-node]");
    if (item && indexOf.hasOwnProperty(item.getAttribute("data-node"))) {
      show(indexOf[item.getAttribute("data-node")]);
    }
  });
  panel.querySelector("[data-map-close]").addEventListener("click", close);

  // An area link hovered or focused puts its area in focus for a moment; leaving returns to the
  // area of the page (`?area=`), or to none.
  function areaOf(target) {
    var link = target instanceof Element ? target.closest("[data-area]") : null;
    return link ? link.getAttribute("data-area") : null;
  }
  function setFocusArea(key) {
    if (key !== focusArea) { focusArea = key; wake(); }
  }
  root.addEventListener("mouseover", function (event) {
    var key = areaOf(event.target);
    if (key !== null) { setFocusArea(key); }
  });
  root.addEventListener("mouseout", function (event) {
    if (areaOf(event.target) !== null) { setFocusArea(pinnedArea); }
  });
  root.addEventListener("focusout", function (event) {
    if (areaOf(event.target) !== null) { setFocusArea(pinnedArea); }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && picked >= 0) { close(); }
  });
  window.addEventListener("resize", wake);
  // A theme change (`<html data-theme>`) swaps the token values: read them again and redraw.
  if (window.MutationObserver) {
    new MutationObserver(function () {
      if (data) { readColours(); wake(); }
    }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) { lastFrame = performance.now(); wake(); }
  });
  // Off-screen, the drift stops; back on screen, it carries on from where it stood.
  if (window.IntersectionObserver) {
    new IntersectionObserver(function (entries) {
      onScreen = entries[entries.length - 1].isIntersecting;
      if (onScreen) { lastFrame = performance.now(); wake(); }
    }).observe(canvas);
  }

  function middle(points) {
    var low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
    for (var i = 0; i < points.length; i++) {
      for (var a = 0; a < 3; a++) {
        low[a] = Math.min(low[a], points[i][a]); high[a] = Math.max(high[a], points[i][a]);
      }
    }
    return [(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, (low[2] + high[2]) / 2];
  }

  function reach(points, from) {
    var most = 0;
    for (var i = 0; i < points.length; i++) {
      var dx = points[i][0] - from[0], dy = points[i][1] - from[1], dz = points[i][2] - from[2];
      most = Math.max(most, dx * dx + dy * dy + dz * dz);
    }
    return Math.sqrt(most);
  }

  // The one request: the overview with its layout. On any failure the list stays the screen.
  window.fetch(canvas.getAttribute("data-map-src"), {
    credentials: "same-origin",
    headers: { Accept: "application/json" }
  }).then(function (response) {
    return response.ok ? response.json() : null;
  }).then(function (answer) {
    var layout = answer && answer.layout;
    if (!layout || !layout.style || !Array.isArray(answer.nodes) || !Array.isArray(layout.points) ||
        layout.points.length !== answer.nodes.length || !Array.isArray(layout.fresh) ||
        !layout.timeline) {
      return;
    }
    data = answer;
    var i, count = data.nodes.length;
    for (i = 0; i < count; i++) { indexOf[data.nodes[i].id] = i; ties.push([]); }
    var links = Array.isArray(answer.links) ? answer.links : [];
    for (i = 0; i < links.length; i++) {
      var a = indexOf[links[i].from], b = indexOf[links[i].to];
      if (a !== undefined && b !== undefined && a !== b) { ties[a].push(b); ties[b].push(a); }
    }
    var rank = Array.isArray(layout.rank) && layout.rank.length === count ? layout.rank : null;
    for (i = 0; i < count; i++) {
      order.push(i);
      texts.push(data.nodes[i].title
        ? cut(String(data.nodes[i].title), layout.style.label_chars, layout.style.label_tail) : "");
      if (data.nodes[i].agent_at) { agents.push(i); }
    }
    if (rank) { order.sort(function (x, y) { return rank[x] - rank[y] || x - y; }); }
    else { layout.rank = order.map(function () { return 0; }); }
    widths = new Float64Array(count).fill(NaN);
    centre = middle(layout.shell);
    radius = reach(layout.shell, centre);
    nodes = new Float64Array(layout.points.length * 5);
    shell = new Float64Array(layout.shell.length * 5);
    moons = new Float64Array(layout.satellites.length * 5);
    stage.hidden = false;
    panel.hidden = false;
    panel.setAttribute("data-idle", "");
    root.classList.add("map-ready");
    readColours();
    motionLabel();
    startTimeline();
    lastFrame = lastActivity = performance.now();
    wake();
  }).catch(function () { /* the list is already there */ });
})();
