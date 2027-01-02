#!/usr/bin/env python3
"""LiveLyrics — Apple Music Edition (PySide6).

    pip install PySide6 websockets numpy
    Windows: pip install winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Media.Control

    python overlay.py [--position left|center|right] [--top|--desktop|--bottom] [--backend ws://host:port]
Start server.py first. All visual options live in overlay_config.json (JSONC),
and presets / toggles can be switched live from the system tray menu.
"""
import argparse, asyncio, base64, json, math, os, queue, re, signal, sys, tempfile, threading, time
from pathlib import Path

import numpy as np
import websockets
from PySide6.QtCore import QLockFile, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFont, QFontDatabase, QFontMetricsF,
                           QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

FONT_WEIGHT_MAP = {
    "Thin": QFont.Weight.Thin,
    "ExtraLight": QFont.Weight.ExtraLight,
    "Light": QFont.Weight.Light,
    "Normal": QFont.Weight.Normal,
    "Medium": QFont.Weight.Medium,
    "DemiBold": QFont.Weight.DemiBold,
    "Bold": QFont.Weight.Bold,
    "ExtraBold": QFont.Weight.ExtraBold,
    "Black": QFont.Weight.Black,
}

BLUR_OUT_MS = 400  # old line blurs away before the new one appears
TRANSITIONS = ("flow", "disintegrate", "stroke", "fade", "blur")
WINDOW_MODES = ("top", "desktop", "bottom")
CONFIG_PATH = Path(__file__).parent / "overlay_config.json"

PRESETS = {
    "Apple Music": dict(
        color_mode="dark", accent_mode="album", transition_effect="flow",
        font_weight="DemiBold", scroll_drum=True, show_context_lines=True,
        context_blur=True, karaoke_enabled=True, karaoke_word_lift=True,
        karaoke_word_glow=True, ambient_mesh=True, countdown_dots=True,
        credit_glass=True, show_album_art=True, show_progress=True,
        show_timestamps=True, show_eq=True, glow_enabled=True,
        shadow_enabled=True,
    ),
    "Minimal Editorial": dict(
        color_mode="dark", accent_mode="neutral", transition_effect="flow",
        font_weight="Medium", scroll_drum=True, show_context_lines=True,
        context_blur=False, karaoke_enabled=True, karaoke_word_lift=False,
        karaoke_word_glow=False, ambient_mesh=False, countdown_dots=True,
        credit_glass=False, show_album_art=False, show_progress=True,
        show_timestamps=False, show_eq=False, glow_enabled=False,
        shadow_enabled=True,
    ),
    "Cinema Center": dict(
        default_position="center", color_mode="dark", accent_mode="album",
        transition_effect="flow", font_weight="DemiBold", scroll_drum=True,
        show_context_lines=True, context_blur=True, karaoke_enabled=True,
        karaoke_word_lift=True, karaoke_word_glow=True, ambient_mesh=True,
        countdown_dots=True, credit_glass=True, show_album_art=True,
        show_progress=True, show_timestamps=True, show_eq=True,
        glow_enabled=True, shadow_enabled=True,
    ),
    "Light Glass": dict(
        color_mode="light", accent_mode="album", transition_effect="flow",
        font_weight="DemiBold", scroll_drum=True, show_context_lines=True,
        context_blur=True, karaoke_enabled=True, karaoke_word_lift=True,
        karaoke_word_glow=False, ambient_mesh=True, countdown_dots=True,
        credit_glass=True, show_album_art=True, show_progress=True,
        show_timestamps=True, show_eq=True, glow_enabled=True,
        shadow_enabled=True,
    ),
    "Neon Stroke": dict(
        color_mode="dark", accent_mode="album", transition_effect="stroke",
        font_weight="DemiBold", scroll_drum=False, show_context_lines=True,
        context_blur=True, karaoke_enabled=True, karaoke_word_lift=False,
        karaoke_word_glow=True, ambient_mesh=True, countdown_dots=True,
        credit_glass=True, show_album_art=True, show_progress=True,
        show_timestamps=True, show_eq=True, glow_enabled=True,
        shadow_enabled=True,
    ),
}


def _strip_json_comments(text):
    out, i, n, in_str, esc = [], 0, len(text), False, False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            out.append("  ")
            i += 2
            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append("  ")
                i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _as_bool(value, default=True):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "yes", "1", "on")


def _parse_hex_rgb(value):
    s = str(value).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) == 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except ValueError:
            return None
    return None


def _clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def _lerp(a, b, t):
    return a + (b - a) * t


def _mix_rgb(c1, c2, t):
    return (
        int(round(_lerp(c1[0], c2[0], t))),
        int(round(_lerp(c1[1], c2[1], t))),
        int(round(_lerp(c1[2], c2[2], t))),
    )


def _ease_out_cubic(t):
    u = 1.0 - _clamp(t, 0.0, 1.0)
    return 1.0 - u * u * u


def _ease_out_quint(t):
    u = 1.0 - _clamp(t, 0.0, 1.0)
    return 1.0 - u * u * u * u * u


def _ease_in_cubic(t):
    t = _clamp(t, 0.0, 1.0)
    return t * t * t


def _ease_in_out_cubic(t):
    t = _clamp(t, 0.0, 1.0)
    if t < 0.5:
        return 4.0 * t * t * t
    u = -2.0 * t + 2.0
    return 1.0 - (u * u * u) / 2.0


def _fmt_time(us):
    secs = max(0, int(round(us / 1_000_000.0)))
    m, s = divmod(secs, 60)
    return f"{m}:{s:02d}"


def _default_config_text():
    return """{
  // Backend websocket the overlay polls for lyrics (server.py, port 23560).
  "backend": "ws://127.0.0.1:23560",
  // Font selection:
  //   "bundled" = Manrope shipped in fonts/ (ignores font_family, no install needed)
  //   "system"  = use font_family from your OS's installed fonts
  "font_source": "bundled",
  "font_family": "Manrope",
  // Font weight for the active lyric: Thin, ExtraLight, Light, Normal,
  // Medium, DemiBold, Bold, ExtraBold, Black.
  "font_weight": "DemiBold",
  // Optical letter spacing as a fraction of em (-0.022 = sleek tight editorial look).
  "letter_spacing": -0.022,
  // DP balanced line wrapping avoids awkward ragged lines and orphan words.
  "balanced_wrap": true,
  // Horizontal placements: any of "left", "center", "right".
  "positions": [
    "left",
    "center",
    "right"
  ],
  "default_position": "right",
  // Window layer: "auto" (desktop on Windows), "top", "desktop", or "bottom".
  "window_mode": "auto",
  // Hide the entire overlay (lyrics, credit pill & ambient mesh) when no synced
  // lyrics are found for the current track — handy for non-music videos.
  "hide_when_no_lyrics": false,
  // Fraction of screen width between text band and screen edge (left/right only).
  "edge_padding": 0.075,
  "x_offset": 0,
  "y_offset": 0,
  // Text styles per placement:
  //   wrapped (left/right): balanced multi-line block inside `width` of screen width.
  //   classic (center): single line; font shrinks to fit.
  "styles": {
    "wrapped": {
      "base": 44,
      "min": 30,
      "step": 2,
      "width": 0.35,
      "line": 0.98,
      "wrap": true
    },
    "classic": {
      "base": 60,
      "min": 30,
      "step": 2,
      "width": 0.68,
      "line": 1.04,
      "wrap": false
    }
  },
  // Text color scheme: "dark" = crisp white text, "light" = charcoal text.
  "color_mode": "dark",
  "text_opacity": 0.95,
  "ghost_opacity": 0.24,
  // Dynamic accent tinting: "album", "neutral", or any hex like "#7dd3fc".
  "accent_mode": "album",
  // Subtle multi-hue ambient color wash behind the lyrics stack (from album art).
  "ambient_mesh": true,
  "mesh_strength": 0.22,
  // Dual-stage optical drop shadow keeps text sharp on ANY wallpaper.
  "shadow_enabled": true,
  "shadow_strength": 0.62,
  // Soft Gaussian ambient glow halo behind the active lyric.
  "glow_enabled": true,
  "glow_strength": 0.44,
  "glow_radius": 16,
  // Apple Music word-by-word karaoke sweep + per-word micro-lift.
  "karaoke_enabled": true,
  "karaoke_dim_opacity": 0.36,
  "karaoke_feather": 32,
  "karaoke_word_glow": true,
  "karaoke_word_lift": true,
  "karaoke_lift_px": 2.8,
  // Apple Music 5-line vertical scroll-drum with depth-of-field blur.
  "scroll_drum": true,
  "drum_ms": 560,
  "context_blur": true,
  "show_context_lines": true,
  "prev_opacity": 0.30,
  "next_opacity": 0.34,
  "far_opacity": 0.14,
  "context_scale": 0.62,
  "context_margin": 14,
  // Pulsing 3-dot instrumental countdown before vocals enter.
  "countdown_dots": true,
  "countdown_gap_ms": 4200,
  // Line-change animation: "flow", "disintegrate", "stroke", "fade", or "blur".
  // --- blur: time for new words to focus, and their starting size ---
  "blur_ms": 1100,
  "blur_scale": 1.3,
  "transition_effect": "flow",
  // --- flow effect timing ---
  "flow_ms": 540,
  "flow_shift": 20,
  // --- stroke effect timing ---
  "stroke_out_ms": 240,
  "stroke_ms": 1100,
  "stroke_overlap_at": 0.75,
  "stroke_width": 1.3,
  "stroke_delay_ms": 120,
  "stroke_settle_ms": 260,
  "stroke_min_ms": 180,
  // --- fade effect timing ---
  "fade_out_ms": 180,
  "fade_in_ms": 280,
  // --- disintegrate effect timing ---
  "out_ms": 420,
  "in_ms": 380,
  "tile": 2,
  // Now-playing frosted glass credit footer:
  "show_credit_line": true,
  "credit_glass": true,
  "show_album_art": true,
  "show_progress": true,
  "show_timestamps": true,
  "show_eq": true,
  "sub_opacity": 0.90,
  "sub_fraction": 0.33,
  "sub_margin": 20,
  "credit_move_ms": 340,
  // Second-singer (backing vocal) line shown above the active lyric:
  "second_margin": 10,
  "second_slide": 18,
  "second_duration": 0.28,
  "second_size": 0.44
}
"""

def _ensure_config():
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(_default_config_text(), encoding="utf-8")


def load_config():
    _ensure_config()
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        c = json.loads(_strip_json_comments(f.read()))
    c["font_weight_name"] = c.get("font_weight", "DemiBold")
    c["font_weight"] = FONT_WEIGHT_MAP.get(c["font_weight_name"], QFont.Weight.DemiBold)
    return c


def save_config_values(updates):
    """Update top-level JSONC keys in overlay_config.json while preserving comments."""
    text = CONFIG_PATH.read_text(encoding="utf-8")
    for key, val in updates.items():
        if isinstance(val, bool):
            js = "true" if val else "false"
        elif isinstance(val, str):
            js = json.dumps(val)
        elif isinstance(val, (int, float)):
            js = str(val)
        else:
            continue
        pat = re.compile(rf'^(\s*"{re.escape(key)}"\s*:\s*)([^,\n]+)', re.MULTILINE)
        if pat.search(text):
            text = pat.sub(lambda m, v=js: m.group(1) + v, text, count=1)
        else:
            # Old config without this key: insert right after the opening brace
            # so trailing // comments can't swallow the separator.
            i = text.find("{")
            if i != -1:
                text = text[:i + 1] + f'\n  "{key}": {js},' + text[i + 1:]
    CONFIG_PATH.write_text(text, encoding="utf-8")


def apply_globals(c):
    global cfg, BACKEND, FONT_SOURCE, FONT_FAMILY, FONT_WEIGHT, FONT_WEIGHT_NAME
    global POSITIONS, DEFAULT_POSITION, EDGE_PADDING, X_OFFSET, Y_OFFSET, WINDOW_MODE
    global HIDE_WHEN_NO_LYRICS
    global WRAPPED, CLASSIC, COLOR_MODE, TEXT_RGB, TEXT_OPACITY, GHOST_OPACITY
    global LETTER_SPACING, BALANCED_WRAP, TRANSITION_EFFECT, FLOW_MS, FLOW_SHIFT
    global FADE_OUT_MS, FADE_IN_MS, OUT_MS, IN_MS, TILE
    global SHADOW_ENABLED, SHADOW_STRENGTH, GLOW_ENABLED, GLOW_STRENGTH, GLOW_RADIUS
    global ACCENT_MODE, CUSTOM_ACCENT_RGB, AMBIENT_MESH, MESH_STRENGTH
    global KARAOKE_ENABLED, KARAOKE_DIM_OPACITY, KARAOKE_FEATHER
    global KARAOKE_WORD_GLOW, KARAOKE_WORD_LIFT, KARAOKE_LIFT_PX
    global SCROLL_DRUM, DRUM_MS, CONTEXT_BLUR, SHOW_CONTEXT_LINES
    global PREV_OPACITY, NEXT_OPACITY, FAR_OPACITY, CONTEXT_SCALE, CONTEXT_MARGIN
    global COUNTDOWN_DOTS, COUNTDOWN_GAP_MS
    global SHOW_CREDIT_LINE, CREDIT_GLASS, SHOW_ALBUM_ART, SHOW_PROGRESS, SHOW_TIMESTAMPS
    global SHOW_EQ, SUB_OPACITY, SUB_FRACTION, SUB_MARGIN, CREDIT_MOVE_MS
    global SECOND_MARGIN, SECOND_SLIDE, SECOND_DURATION, SECOND_SIZE
    global STROKE_OUT_MS, STROKE_MS, STROKE_OVERLAP_AT, STROKE_WIDTH
    global STROKE_DELAY_MS, STROKE_SETTLE_MS, STROKE_MIN_MS, BLUR_MS, BLUR_SCALE

    cfg = c
    BACKEND = c["backend"]
    FONT_SOURCE = str(c.get("font_source", "bundled")).lower()
    FONT_FAMILY = "Manrope" if FONT_SOURCE == "bundled" else c["font_family"]
    FONT_WEIGHT_NAME = c.get("font_weight_name", "DemiBold")
    FONT_WEIGHT = c["font_weight"]
    POSITIONS = tuple(c["positions"])
    DEFAULT_POSITION = c["default_position"]
    EDGE_PADDING = float(c["edge_padding"])
    X_OFFSET = int(c["x_offset"])
    Y_OFFSET = int(c["y_offset"])
    WINDOW_MODE = str(c.get("window_mode", "auto")).lower()
    HIDE_WHEN_NO_LYRICS = _as_bool(c.get("hide_when_no_lyrics"), False)

    WRAPPED = dict(c["styles"]["wrapped"])
    CLASSIC = dict(c["styles"]["classic"])

    COLOR_MODE = str(c.get("color_mode", "dark")).lower()
    TEXT_RGB = (16, 18, 24) if COLOR_MODE == "light" else (255, 255, 255)
    TEXT_OPACITY = float(c["text_opacity"])
    GHOST_OPACITY = float(c["ghost_opacity"])
    LETTER_SPACING = float(c.get("letter_spacing", -0.022))
    BALANCED_WRAP = _as_bool(c.get("balanced_wrap"), True)

    TRANSITION_EFFECT = str(c.get("transition_effect", "flow")).lower()
    if TRANSITION_EFFECT not in TRANSITIONS:
        TRANSITION_EFFECT = "flow"
    FLOW_MS = int(c.get("flow_ms", 540))
    BLUR_MS = max(100, int(c.get("blur_ms", 1100)))
    BLUR_SCALE = _clamp(float(c.get("blur_scale", 1.3)), 1.0, 2.0)
    FLOW_SHIFT = float(c.get("flow_shift", 20))
    FADE_OUT_MS = int(c["fade_out_ms"])
    FADE_IN_MS = int(c["fade_in_ms"])
    OUT_MS = int(c["out_ms"])
    IN_MS = int(c["in_ms"])
    TILE = max(1, int(c["tile"]))

    SHADOW_ENABLED = _as_bool(c.get("shadow_enabled"), True)
    SHADOW_STRENGTH = _clamp(float(c.get("shadow_strength", 0.62)), 0.0, 1.0)
    GLOW_ENABLED = _as_bool(c.get("glow_enabled"), True)
    GLOW_STRENGTH = _clamp(float(c.get("glow_strength", 0.44)), 0.0, 1.0)
    GLOW_RADIUS = _clamp(float(c.get("glow_radius", 16.0)), 4.0, 32.0)

    raw_accent = str(c.get("accent_mode", "album")).strip()
    parsed = _parse_hex_rgb(raw_accent)
    if parsed is not None:
        ACCENT_MODE = "custom"
        CUSTOM_ACCENT_RGB = parsed
    elif raw_accent.lower() in ("neutral", "white", "none"):
        ACCENT_MODE = "neutral"
        CUSTOM_ACCENT_RGB = None
    else:
        ACCENT_MODE = "album"
        CUSTOM_ACCENT_RGB = None

    AMBIENT_MESH = _as_bool(c.get("ambient_mesh"), True)
    MESH_STRENGTH = _clamp(float(c.get("mesh_strength", 0.22)), 0.0, 0.55)

    KARAOKE_ENABLED = _as_bool(c.get("karaoke_enabled"), True)
    KARAOKE_DIM_OPACITY = _clamp(float(c.get("karaoke_dim_opacity", 0.36)), 0.12, 0.85)
    KARAOKE_FEATHER = _clamp(float(c.get("karaoke_feather", 32.0)), 4.0, 80.0)
    KARAOKE_WORD_GLOW = _as_bool(c.get("karaoke_word_glow"), True)
    KARAOKE_WORD_LIFT = _as_bool(c.get("karaoke_word_lift"), True)
    KARAOKE_LIFT_PX = _clamp(float(c.get("karaoke_lift_px", 3.4)), 0.0, 8.0)

    SCROLL_DRUM = _as_bool(c.get("scroll_drum"), True)
    DRUM_MS = int(c.get("drum_ms", 560))
    CONTEXT_BLUR = _as_bool(c.get("context_blur"), True)
    SHOW_CONTEXT_LINES = _as_bool(c.get("show_context_lines"), True)
    PREV_OPACITY = _clamp(float(c.get("prev_opacity", 0.30)), 0.0, 0.75)
    NEXT_OPACITY = _clamp(float(c.get("next_opacity", 0.34)), 0.0, 0.75)
    FAR_OPACITY = _clamp(float(c.get("far_opacity", 0.14)), 0.0, 0.50)
    CONTEXT_SCALE = _clamp(float(c.get("context_scale", 0.62)), 0.35, 0.85)
    CONTEXT_MARGIN = int(c.get("context_margin", 14))

    COUNTDOWN_DOTS = _as_bool(c.get("countdown_dots"), True)
    COUNTDOWN_GAP_MS = int(c.get("countdown_gap_ms", 4200))

    SHOW_CREDIT_LINE = _as_bool(c.get("show_credit_line"), True)
    CREDIT_GLASS = _as_bool(c.get("credit_glass"), True)
    SHOW_ALBUM_ART = _as_bool(c.get("show_album_art"), True)
    SHOW_PROGRESS = _as_bool(c.get("show_progress"), True)
    SHOW_TIMESTAMPS = _as_bool(c.get("show_timestamps"), True)
    SHOW_EQ = _as_bool(c.get("show_eq"), True)
    SUB_OPACITY = float(c["sub_opacity"])
    SUB_FRACTION = float(c["sub_fraction"])
    SUB_MARGIN = int(c["sub_margin"])
    CREDIT_MOVE_MS = int(c.get("credit_move_ms", 340))

    SECOND_MARGIN = int(c["second_margin"])
    SECOND_SLIDE = float(c["second_slide"])
    SECOND_DURATION = float(c["second_duration"])
    SECOND_SIZE = float(c["second_size"])

    STROKE_OUT_MS = int(c.get("stroke_out_ms", 240))
    STROKE_MS = int(c.get("stroke_ms", 1100))
    STROKE_OVERLAP_AT = float(c.get("stroke_overlap_at", 0.75))
    STROKE_WIDTH = float(c.get("stroke_width", 1.3))
    STROKE_DELAY_MS = int(c.get("stroke_delay_ms", 120))
    STROKE_SETTLE_MS = int(c.get("stroke_settle_ms", 260))
    STROKE_MIN_MS = int(c.get("stroke_min_ms", 180))


apply_globals(load_config())


def _text_color(alpha=255):
    return QColor(TEXT_RGB[0], TEXT_RGB[1], TEXT_RGB[2], int(_clamp(alpha, 0, 255)))


def _default_accent():
    if ACCENT_MODE == "custom" and CUSTOM_ACCENT_RGB is not None:
        return CUSTOM_ACCENT_RGB
    if COLOR_MODE == "light":
        return (62, 86, 138)
    return (195, 220, 255)


def font(size, weight=None, letter_spacing=None, italic=False):
    f = QFont(FONT_FAMILY)
    f.setPixelSize(max(8, int(round(size))))
    f.setWeight(FONT_WEIGHT if weight is None else weight)
    if italic:
        f.setItalic(True)
    if letter_spacing is not None and abs(letter_spacing) > 1e-4:
        f.setLetterSpacing(QFont.PercentageSpacing, 100.0 + letter_spacing * 100.0)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def default_window_mode():
    return "desktop" if sys.platform == "win32" else "bottom"


# ---------------------------------------------------------------- blur & FX

def _gaussian_1d(arr, sigma, axis):
    if sigma <= 0.35:
        return arr
    radius = max(1, int(math.ceil(sigma * 2.6)))
    xs = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-(xs * xs) / (2.0 * sigma * sigma))
    kernel /= kernel.sum()
    if axis == 1:
        padded = np.pad(arr, ((0, 0), (radius, radius)), mode="constant")
        out = np.zeros_like(arr)
        w = arr.shape[1]
        for i, k in enumerate(kernel):
            if k > 1e-4:
                out += padded[:, i:i + w] * k
        return out
    padded = np.pad(arr, ((radius, radius), (0, 0)), mode="constant")
    out = np.zeros_like(arr)
    h = arr.shape[0]
    for i, k in enumerate(kernel):
        if k > 1e-4:
            out += padded[i:i + h, :] * k
    return out


def _blur_alpha(alpha_u8, sigma):
    if sigma <= 0.35 or alpha_u8.size == 0:
        return alpha_u8.astype(np.float32) / 255.0
    a = alpha_u8.astype(np.float32) / 255.0
    if sigma >= 7.0 and a.shape[0] >= 8 and a.shape[1] >= 8:
        h, w = a.shape
        ph = h + (h & 1)
        pw = w + (w & 1)
        pad = np.pad(a, ((0, ph - h), (0, pw - w)), mode="constant")
        small = 0.25 * (pad[0::2, 0::2] + pad[0::2, 1::2] + pad[1::2, 0::2] + pad[1::2, 1::2])
        s_blur = _gaussian_1d(_gaussian_1d(small, sigma * 0.5, 1), sigma * 0.5, 0)
        up = np.empty((ph, pw), dtype=np.float32)
        up[0::2, 0::2] = s_blur
        up[0::2, 1::2] = s_blur
        up[1::2, :] = up[0::2, :]
        up = _gaussian_1d(_gaussian_1d(up, 0.9, 1), 0.9, 0)
        return np.clip(up[:h, :w], 0.0, 1.0)
    return np.clip(_gaussian_1d(_gaussian_1d(a, sigma, 1), sigma, 0), 0.0, 1.0)


def _tinted_image_from_alpha(alpha_f, rgb, strength, dpr):
    h, w = alpha_f.shape
    a = np.clip(alpha_f * strength * 255.0, 0.0, 255.0).astype(np.uint8)
    buf = np.empty((h, w, 4), dtype=np.uint8)
    af = a.astype(np.float32) / 255.0
    buf[..., 0] = np.clip(rgb[2] * af, 0, 255).astype(np.uint8)
    buf[..., 1] = np.clip(rgb[1] * af, 0, 255).astype(np.uint8)
    buf[..., 2] = np.clip(rgb[0] * af, 0, 255).astype(np.uint8)
    buf[..., 3] = a
    img = QImage(buf.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
    img.setDevicePixelRatio(dpr)
    return img


def _extract_alpha_plane(qimage):
    h, w = qimage.height(), qimage.width()
    raw = np.frombuffer(qimage.constBits(), np.uint8).reshape(h, qimage.bytesPerLine())
    return raw[:, 3:w * 4:4].copy()


def _shift_alpha(alpha_f, dy_px, dx_px=0):
    if dy_px == 0 and dx_px == 0:
        return alpha_f
    out = np.zeros_like(alpha_f)
    h, w = alpha_f.shape
    sy0, sy1 = max(0, -dy_px), min(h, h - dy_px)
    dy0, dy1 = max(0, dy_px), min(h, h + dy_px)
    sx0, sx1 = max(0, -dx_px), min(w, w - dx_px)
    dx0, dx1 = max(0, dx_px), min(w, w + dx_px)
    if sy1 > sy0 and sx1 > sx0:
        out[dy0:dy1, dx0:dx1] = alpha_f[sy0:sy1, sx0:sx1]
    return out


# Any non-translate transform makes Qt resample instead of snapping to whole pixels.
_SUBPIXEL_SCALE = 1.0005
_PIXEL_ALIGNED = (QTransform.TransformationType.TxNone, QTransform.TransformationType.TxTranslate)


def _blit_lifted(p, x, y, img, lift):
    """drawImage at (x, y + lift), moving smoothly in fractions of a pixel."""
    if not lift:
        p.drawImage(QPointF(x, y), img)
        return
    dpr = img.devicePixelRatio()
    t = p.transform()
    if t.type() in _PIXEL_ALIGNED:  # keep the resting position exactly where Qt puts it
        x = math.floor((x + t.dx()) * dpr + 0.5) / dpr - t.dx()
        y = math.floor((y + t.dy()) * dpr + 0.5) / dpr - t.dy()
    hw, hh = img.width() / dpr / 2.0, img.height() / dpr / 2.0
    p.save()
    p.translate(x + hw, y + hh + lift)
    p.scale(_SUBPIXEL_SCALE, _SUBPIXEL_SCALE)
    p.drawImage(QPointF(-hw, -hh), img)
    p.restore()


def _lift_wave(t, held):
    """0 -> 1 -> 0 over a word. Held notes ease in, float, and ease out."""
    if not held:
        return math.sin(t * math.pi) ** 0.85
    u = _clamp(min(t, 1.0 - t) / 0.35, 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


class WordPatch:
    """Individual cached word image for Apple Music per-word micro-lift + sweep."""
    __slots__ = (
        "text", "line", "x", "y", "w", "h", "pad", "dpr",
        "start_us", "end_us", "is_held",
        "fill_img", "shadow_img", "glow_alpha", "glow_img", "glow_rgb",
        "sweep_img", "sweep_glow_img", "sweep_sig",
    )

    def __init__(self, text, line, x, y, w, h, pad, dpr, start_us, end_us,
                 fill_img, shadow_img, glow_alpha):
        self.text = text
        self.line = line
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.pad = pad
        self.dpr = dpr
        self.start_us = start_us
        self.end_us = end_us
        self.is_held = (end_us - start_us) >= 650_000
        self.fill_img = fill_img
        self.shadow_img = shadow_img
        self.glow_alpha = glow_alpha
        self.glow_img = None
        self.glow_rgb = None
        self.sweep_img = None
        self.sweep_glow_img = None
        self.sweep_sig = None

    def ensure_glow(self, rgb):
        if self.glow_alpha is None or not GLOW_ENABLED or GLOW_STRENGTH <= 0.01:
            return None
        key = (rgb[0] // 4, rgb[1] // 4, rgb[2] // 4)
        if self.glow_img is None or self.glow_rgb != key:
            self.glow_rgb = key
            self.glow_img = _tinted_image_from_alpha(
                self.glow_alpha, rgb, GLOW_STRENGTH, self.dpr
            )
        return self.glow_img


class TextRender:
    """Cached multi-layer render for a lyric line."""
    __slots__ = (
        "text", "size", "lines", "line_meta", "pad", "content_w", "content_h",
        "dpr", "fill_img", "shadow_img", "glow_alpha", "glow_img", "glow_rgb",
        "soft_img", "far_img",
        "word_spans", "word_patches", "words_key",
        "karaoke_img", "karaoke_glow_img", "karaoke_sig",
    )

    def __init__(self, text, size, lines, line_meta, pad, content_w, content_h,
                 dpr, fill_img, shadow_img, glow_alpha, word_spans=None,
                 word_patches=None, words_key=None, soft_img=None, far_img=None):
        self.text = text
        self.size = size
        self.lines = lines
        self.line_meta = line_meta
        self.pad = pad
        self.content_w = content_w
        self.content_h = content_h
        self.dpr = dpr
        self.fill_img = fill_img
        self.shadow_img = shadow_img
        self.glow_alpha = glow_alpha
        self.glow_img = None
        self.glow_rgb = None
        self.soft_img = soft_img
        self.far_img = far_img
        self.word_spans = word_spans or []
        self.word_patches = word_patches or []
        self.words_key = words_key
        self.karaoke_img = None
        self.karaoke_glow_img = None
        self.karaoke_sig = None

    def ensure_glow(self, rgb):
        if self.glow_alpha is None or not GLOW_ENABLED or GLOW_STRENGTH <= 0.01:
            return None
        key = (rgb[0] // 4, rgb[1] // 4, rgb[2] // 4)
        if self.glow_img is None or self.glow_rgb != key:
            self.glow_rgb = key
            self.glow_img = _tinted_image_from_alpha(
                self.glow_alpha, rgb, GLOW_STRENGTH, self.dpr
            )
        return self.glow_img


class DrumSlot:
    """One animated line slot inside the Apple Music vertical scroll-drum."""
    __slots__ = (
        "key", "idx", "text", "words", "render",
        "y", "y_from", "y_goal",
        "scale", "scale_from", "scale_goal",
        "opacity", "op_from", "op_goal",
        "blur", "blur_from", "blur_goal",
        "move_started", "move_delay", "move_dur",
        "exiting",
    )

    def __init__(self, key, idx, text, words, render, y, scale, opacity, blur):
        self.key = key
        self.idx = idx
        self.text = text
        self.words = words
        self.render = render
        self.y = self.y_from = self.y_goal = y
        self.scale = self.scale_from = self.scale_goal = scale
        self.opacity = self.op_from = self.op_goal = opacity
        self.blur = self.blur_from = self.blur_goal = blur
        self.move_started = 0.0
        self.move_delay = 0.0
        self.move_dur = 0.56
        self.exiting = False


def _rounded_art_image(raw_bytes, size_px, dpr):
    try:
        src = QImage.fromData(raw_bytes)
        if src.isNull():
            return None
        px = max(1, int(round(size_px * dpr)))
        scaled = src.scaled(px, px, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        if scaled.width() != px or scaled.height() != px:
            scaled = scaled.copy((scaled.width() - px) // 2, (scaled.height() - px) // 2, px, px)
        out = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        radius = size_px * 0.24
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, size_px, size_px), radius, radius)
        p.setClipPath(clip)
        p.drawImage(QRectF(0, 0, size_px, size_px), scaled)
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 72), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(0.5, 0.5, size_px - 1.0, size_px - 1.0), radius, radius)
        p.end()
        return out
    except Exception:
        return None


def _align_word_spans(lines, line_meta, words, fnt):
    if not words or not lines:
        return []
    fm = QFontMetricsF(fnt)
    chars = []
    for li, line in enumerate(lines):
        for ci, ch in enumerate(line):
            if not ch.isspace():
                chars.append((li, ci, ch.lower()))
    if not chars:
        return []
    cursor = 0
    spans = []
    for w in words:
        raw_txt = w.get("text") or ""
        w_chars = [c.lower() for c in raw_txt if not c.isspace()]
        if not w_chars:
            continue
        start_us = int(w.get("start_us") or 0)
        end_us = int(w.get("end_us") or (start_us + 250_000))
        if end_us <= start_us:
            end_us = start_us + 180_000
        found = None
        wlen = len(w_chars)
        limit = min(len(chars) - wlen + 1, cursor + 12)
        for pos in range(cursor, max(cursor, limit)):
            if all(chars[pos + j][2] == w_chars[j] for j in range(wlen)):
                found = pos
                break
        if found is None:
            continue
        end_pos = found + wlen - 1
        cursor = end_pos + 1
        seg_start = found
        while seg_start <= end_pos:
            li = chars[seg_start][0]
            seg_end = seg_start
            while seg_end + 1 <= end_pos and chars[seg_end + 1][0] == li:
                seg_end += 1
            c0 = chars[seg_start][1]
            c1 = chars[seg_end][1] + 1
            line = lines[li]
            lx, _lr, by, y0, y1, _lw = line_meta[li]
            x0 = lx + fm.horizontalAdvance(line[:c0])
            x1 = lx + fm.horizontalAdvance(line[:c1])
            spans.append(dict(
                line=li, c0=c0, c1=c1, x0=x0, x1=x1, y0=y0, y1=y1, by=by,
                start_us=start_us, end_us=end_us, text=line[c0:c1],
            ))
            seg_start = seg_end + 1
    # give attached punctuation to its word
    taken = {(sp["line"], i) for sp in spans for i in range(sp["c0"], sp["c1"])}
    for sp in spans:
        li, c0, c1, line = sp["line"], sp.pop("c0"), sp.pop("c1"), lines[sp["line"]]
        while c0 > 0 and not line[c0 - 1].isspace() and (li, c0 - 1) not in taken:
            c0 -= 1
            taken.add((li, c0))
        while c1 < len(line) and not line[c1].isspace() and (li, c1) not in taken:
            taken.add((li, c1))
            c1 += 1
        lx = line_meta[li][0]
        sp.update(x0=lx + fm.horizontalAdvance(line[:c0]),
                  x1=lx + fm.horizontalAdvance(line[:c1]), text=line[c0:c1])
    if len(spans) < max(1, int(len(words) * 0.55)):
        return []
    return spans


def _build_word_patches(spans, fnt, dpr):
    """Build per-word cached fill/shadow/glow patches for seamless micro-lift."""
    if not spans:
        return []
    fm = QFontMetricsF(fnt)
    pad = max(28.0, GLOW_RADIUS * 1.6 if GLOW_ENABLED else 0.0)
    patches = []
    for sp in spans:
        txt = sp["text"]
        w = max(2.0, sp["x1"] - sp["x0"])
        h = max(4.0, sp["y1"] - sp["y0"])
        iw = max(1, int(math.ceil((w + 2.0 * pad) * dpr)))
        ih = max(1, int(math.ceil((h + 2.0 * pad) * dpr)))
        img = QImage(iw, ih, QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.setFont(fnt)
        p.setPen(_text_color())
        p.drawText(QPointF(pad, pad + fm.ascent()), txt)
        p.end()

        sh_img = None
        gl_alpha = None
        if SHADOW_ENABLED or GLOW_ENABLED:
            au8 = _extract_alpha_plane(img)
            if SHADOW_ENABLED and SHADOW_STRENGTH > 0.01:
                if COLOR_MODE == "light":
                    sa = _shift_alpha(_blur_alpha(au8, 5.0 * dpr), int(round(1.6 * dpr)))
                    sh_img = _tinted_image_from_alpha(sa, (255, 255, 255), SHADOW_STRENGTH * 0.5, dpr)
                else:
                    sa = _shift_alpha(_blur_alpha(au8, 8.5 * dpr), int(round(3.2 * dpr)))
                    sc = _shift_alpha(_blur_alpha(au8, 2.5 * dpr), int(round(1.3 * dpr)))
                    sh_img = _tinted_image_from_alpha(
                        np.clip(sa * 0.72 + sc * 0.65, 0.0, 1.0), (0, 0, 0), SHADOW_STRENGTH, dpr
                    )
            if GLOW_ENABLED and GLOW_STRENGTH > 0.01:
                sigma = (GLOW_RADIUS * 0.56 if COLOR_MODE != "light" else GLOW_RADIUS * 0.42) * dpr
                gl_alpha = _blur_alpha(au8, sigma)
        patches.append(WordPatch(
            text=txt, line=sp["line"], x=sp["x0"], y=sp["y0"], w=w, h=h,
            pad=pad, dpr=dpr, start_us=sp["start_us"], end_us=sp["end_us"],
            fill_img=img, shadow_img=sh_img, glow_alpha=gl_alpha,
        ))
    return patches


# ---------------------------------------------------------------- media state

class LyricState:
    def __init__(self):
        self.track = self.stale = None

    def update(self, track, lyric, state):
        if self.track is None:
            self.track = track
        elif track != self.track:
            self.track, self.stale = track, lyric
            return "", False
        if self.stale is not None and lyric == self.stale:
            return "", False
        self.stale = None
        if state == "paused":
            return "", True
        if state == "playing" and lyric:
            return " ".join(lyric.split()), False
        return "", False


_win_manager = None


async def media_state():
    global _win_manager
    try:
        if sys.platform == "win32":
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
            if _win_manager is None:
                _win_manager = await asyncio.wait_for(Manager.request_async(), 2)
            found = {s.get_playback_info().playback_status for s in _win_manager.get_sessions()}
            if Status.PLAYING in found:
                return "playing"
            return "paused" if Status.PAUSED in found else "stopped"
        proc = await asyncio.create_subprocess_exec(
            "playerctl", "--all-players", "status",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 2)
        found = out.decode(errors="replace").lower().split()
        return next((s for s in ("playing", "paused") if s in found), "stopped")
    except Exception:
        return None


class Bridge(QObject):
    poll = Signal(object)


async def _control_sender(control_queue, url):
    while True:
        try:
            action = control_queue.get_nowait()
        except queue.Empty:
            await asyncio.sleep(0.05)
            continue
        try:
            async with websockets.connect(url + "/control", ping_interval=20, close_timeout=2) as ws:
                await ws.send(json.dumps({"action": action}))
                try:
                    await asyncio.wait_for(ws.recv(), 3)
                except Exception:
                    pass
        except Exception as exc:
            print(f"lyrics-overlay: control: {exc!r}", file=sys.stderr)


async def backend_loop(url, bridge, control_queue=None, stop_event=None):
    if control_queue is not None:
        asyncio.create_task(_control_sender(control_queue, url))

    def _stopped():
        return stop_event is not None and stop_event.is_set()

    lyric_state, cached, checked = LyricState(), None, 0.0
    have_art = None
    while not _stopped():
        try:
            async with websockets.connect(url + "/poll", ping_interval=20, close_timeout=2,
                                          max_size=2 * 1024 * 1024) as ws:
                have_art = None
                while not _stopped():
                    req = {"globalMode": True}
                    if have_art:
                        req["have_art"] = have_art
                    await ws.send(json.dumps(req))
                    data = json.loads(await ws.recv())
                    lyrics, track, player = (data.get(k) or {} for k in ("lyrics", "track", "player"))
                    if time.monotonic() - checked >= 1.0:
                        cached, checked = await media_state(), time.monotonic()
                    status = str(data.get("playback_status", "")).lower()
                    state = cached or ("playing" if status == "playing" else "stopped")
                    key = (player.get("identity"), track.get("title"), track.get("artist"))
                    text, ghost = lyric_state.update(key, lyrics.get("current_lyric"), state)
                    art_hash = track.get("art_hash")
                    cover_b64 = track.get("cover_b64")
                    if art_hash and cover_b64:
                        have_art = art_hash
                    elif not art_hash:
                        have_art = None
                    credit_title = lyrics.get("title") or track.get("title") or ""
                    credit_artist = lyrics.get("artist") or track.get("artist") or ""
                    has_lyrics = lyrics.get("has_lyrics")
                    if has_lyrics is None:  # older server without the explicit flag
                        has_lyrics = bool(lyrics.get("lines_window")
                                          or lyrics.get("current_lyric")
                                          or lyrics.get("next_lyric"))
                    bridge.poll.emit(dict(
                        text=text,
                        ghost=ghost,
                        has_lyrics=bool(has_lyrics),
                        playing=state == "playing",
                        position=data.get("position_ms") or 0,
                        duration=track.get("duration") or 0,
                        current_idx=lyrics.get("current_idx", -1),
                        current_start=lyrics.get("current_start_us") or 0,
                        current_end_est=lyrics.get("current_end_est_us") or 0,
                        line_end=lyrics.get("line_end_us") or 0,
                        words=lyrics.get("words") or [],
                        lines_window=lyrics.get("lines_window"),
                        prev=" ".join((lyrics.get("prev_lyric") or "").split()),
                        next=" ".join((lyrics.get("next_lyric") or "").split()),
                        next_words=lyrics.get("next_words") or [],
                        next_start=lyrics.get("next_start_us") or 0,
                        second=" ".join((lyrics.get("second_lyric") or "").split()),
                        credit=(credit_title, credit_artist),
                        track_key=key,
                        art_hash=art_hash,
                        cover_b64=cover_b64,
                        accent_rgb=track.get("accent_rgb"),
                        palette_rgb=track.get("palette_rgb") or [],
                    ))
                    await asyncio.sleep(0.20 if state != "stopped" else 1.0)
        except Exception as exc:
            if _stopped():
                break
            print(f"lyrics-overlay: backend: {exc!r}", file=sys.stderr)
            have_art = None
            bridge.poll.emit(dict(
                text="", ghost=False, has_lyrics=False, playing=False, position=0, duration=0,
                current_idx=-1, current_start=0, current_end_est=0, line_end=0,
                words=[], lines_window=None, prev="", next="", next_words=[],
                next_start=0, second="", credit=("", ""), track_key=None,
                art_hash=None, cover_b64=None, accent_rgb=None, palette_rgb=[],
            ))
            for _ in range(12):
                if _stopped():
                    break
                await asyncio.sleep(0.25)


# -------------------------------------------------------------------- overlay

def _flags_for_mode(mode):
    layer = {"top": Qt.WindowStaysOnTopHint, "bottom": Qt.WindowStaysOnBottomHint}.get(mode, 0)
    return Qt.FramelessWindowHint | Qt.Tool | layer | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus


class Overlay(QWidget):
    def __init__(self, window_mode="bottom", position=None, on_control=None, headless=False):
        self.window_mode = window_mode if window_mode in WINDOW_MODES else default_window_mode()
        self._initial_position = (
            position if position in POSITIONS
            else (DEFAULT_POSITION if DEFAULT_POSITION in POSITIONS else "right")
        )
        super().__init__(None, _flags_for_mode(self.window_mode))
        self._headless = headless
        self._desktop_offset = (0, 0)
        self._desktop_host = None
        self._x11_applied = None
        self._last_screen_geom = None
        self._taskbar_bottom = 0.0
        self._view_w = self._view_h = None
        self._closing = False
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        if hasattr(Qt, "WA_X11DoNotAcceptFocus"):
            self.setAttribute(Qt.WA_X11DoNotAcceptFocus)
        self.setWindowTitle("")
        self.position = self._initial_position
        self.screen_rect = None

        # Playback clock & track metadata
        self.pos_base_us = None
        self.pos_started = 0.0
        self.pos_playing = False
        self.track_duration_us = 0
        self.current_idx = -1
        self.current_start_us = 0
        self.current_end_est_us = 0
        self.line_end_us = 0
        self.next_start_us = 0
        self.line_start_us = 0
        self.last_interval_us = 0
        self.track_key = None

        # Dynamic accent & multi-hue palette
        default_acc = _default_accent()
        self.accent_rgb = tuple(float(c) for c in default_acc)
        self.accent_target = default_acc
        self.palette_rgb = [default_acc, _mix_rgb(default_acc, (120, 140, 255), 0.45), _mix_rgb(default_acc, (255, 160, 210), 0.35)]
        self.mesh_phase = 0.0
        self.art_hash = None
        self.art_raw = None
        self.art_img = None
        self.art_img_size = None

        # Lyric state
        self.has_lyrics = False
        self.shown = self.pending = ""
        self.shown_words = []
        self.pending_words = []
        self.prev_text = self.next_text = ""
        self.next_words = []
        self.lines_window = None
        self.current_render = None
        self.prev_render = self.next_render = None
        self.prev_line_render = None
        self.pre_text = self.pre_words = self.pre_render = self.pre_particles = None
        self.particles = None

        # 5-line Apple Music scroll-drum state
        self.drum_slots = {}          # key -> DrumSlot
        self.drum_window_keys = [None] * 5
        self.drum_animating = False

        # Countdown dots state
        self.dots_opacity = 0.0
        self.dots_progress = 0.0
        self.dots_phase = 0.0

        # Non-drum transitions
        self.opacity = self.target = self.start_opacity = self.sub_opacity = 0.0
        self.prev_opacity = self.next_opacity = 0.0
        self.phase, self.started, self.effect = "idle", 0.0, False
        self.flow = False
        self.blur_in = False
        self.blur_words = None
        self.blur_old = None
        self.flow_out_started = 0.0
        self.flow_out_opacity = self.flow_out_from = 0.0
        self.stroke = self.stroke_hold = False
        self.stroke_delay_end = 0.0
        self.stroke_dur_ms = STROKE_MS
        self.stroke_path = None
        self.stroke_contours = []
        self.stroke_len = self.stroke_started = self.stroke_eased = 0.0
        self.fade_render = None
        self.fade_opacity = self.fade_from = self.fade_started = self.fade_dur = 0.0

        # Credit & EQ
        self.credit = ("", "")
        self.credit_pos = self.credit_from = self.credit_goal = None
        self.credit_move_started = 0.0
        self.eq_phase = 0.0
        self.eq_last_t = time.monotonic()

        # Backing vocal
        self.second_render = None
        self.second_text = self.second_pending = ""
        self.second_opacity = self.second_y = 0.0
        self.second_phase, self.second_started = "idle", 0.0
        self.last = None

        self.anim = QTimer(self, interval=16, timerType=Qt.PreciseTimer)
        self.anim.timeout.connect(self.tick)
        self.next_timer = QTimer(self, singleShot=True, timerType=Qt.PreciseTimer)
        self.next_timer.timeout.connect(self.fire_next)
        self.watch = QTimer(self, interval=400)
        self.watch.timeout.connect(self.place)
        self.watch.timeout.connect(self._maintain_window_state)
        if not headless:
            self.watch.start()
        self.place()

    # ---- no-lyrics display suppression
    def _hidden_no_lyrics(self):
        return HIDE_WHEN_NO_LYRICS and not self.has_lyrics

    def _clear_display(self):
        self.anim.stop()
        self.next_timer.stop()
        self.opacity = self.target = self.start_opacity = 0.0
        self.sub_opacity = self.prev_opacity = self.next_opacity = 0.0
        self.dots_opacity = 0.0
        self.second_text = self.second_pending = ""
        self.second_render = None
        self.second_opacity = self.second_y = 0.0
        self.second_phase, self.second_started = "idle", 0.0
        self.drum_slots.clear()
        self.drum_window_keys = [None] * 5
        self.prev_line_render = self.fade_render = self.blur_old = None
        self.phase, self.effect, self.flow, self.blur_in = "idle", False, False, False
        self.shown = self.pending = ""
        self.shown_words = self.pending_words = []
        self.current_render = self.prev_render = self.next_render = None
        self.prev_text = self.next_text = ""
        self.credit = ("", "")
        self.credit_pos = None
        self.last = None
        self.update()

    # ---- presets & live controls
    def apply_preset(self, name):
        p = PRESETS.get(name)
        if not p:
            return
        g = globals()
        for k, v in p.items():
            if k == "color_mode":
                g["COLOR_MODE"] = v
                g["TEXT_RGB"] = (16, 18, 24) if v == "light" else (255, 255, 255)
            elif k == "default_position":
                self.position = v
            elif k == "font_weight":
                g["FONT_WEIGHT_NAME"] = v
                g["FONT_WEIGHT"] = FONT_WEIGHT_MAP.get(v, QFont.Weight.DemiBold)
            elif k == "accent_mode":
                parsed = _parse_hex_rgb(v)
                if parsed is not None:
                    g["ACCENT_MODE"] = "custom"
                    g["CUSTOM_ACCENT_RGB"] = parsed
                else:
                    g["ACCENT_MODE"] = "neutral" if v == "neutral" else "album"
                    g["CUSTOM_ACCENT_RGB"] = None
            else:
                uk = k.upper()
                if uk in g:
                    g[uk] = v
        if ACCENT_MODE != "album":
            self.accent_target = _default_accent()
        self.drum_slots.clear()
        self.place(force=True)
        if self.lines_window:
            self._sync_drum(self.lines_window, instant=True)
        self.anim.start()

    def save_current_config(self):
        acc_val = ACCENT_MODE
        if ACCENT_MODE == "custom" and CUSTOM_ACCENT_RGB is not None:
            acc_val = "#{:02x}{:02x}{:02x}".format(*CUSTOM_ACCENT_RGB)
        try:
            save_config_values(dict(
                default_position=self.position,
                window_mode=self.window_mode,
                color_mode=COLOR_MODE,
                accent_mode=acc_val,
                font_weight=FONT_WEIGHT_NAME,
                transition_effect=TRANSITION_EFFECT,
                scroll_drum=SCROLL_DRUM,
                context_blur=CONTEXT_BLUR,
                show_context_lines=SHOW_CONTEXT_LINES,
                karaoke_enabled=KARAOKE_ENABLED,
                karaoke_word_lift=KARAOKE_WORD_LIFT,
                karaoke_word_glow=KARAOKE_WORD_GLOW,
                ambient_mesh=AMBIENT_MESH,
                countdown_dots=COUNTDOWN_DOTS,
                credit_glass=CREDIT_GLASS,
                show_album_art=SHOW_ALBUM_ART,
                show_progress=SHOW_PROGRESS,
                show_timestamps=SHOW_TIMESTAMPS,
                show_eq=SHOW_EQ,
                hide_when_no_lyrics=HIDE_WHEN_NO_LYRICS,
                glow_enabled=GLOW_ENABLED,
                shadow_enabled=SHADOW_ENABLED,
            ))
        except Exception as exc:
            print(f"lyrics-overlay: save config failed: {exc!r}", file=sys.stderr)

    def reload_config(self):
        try:
            apply_globals(load_config())
        except Exception as exc:
            print(f"lyrics-overlay: config reload failed: {exc!r}", file=sys.stderr)
            return
        if ACCENT_MODE != "album":
            self.accent_target = _default_accent()
        self.art_img = None
        self.drum_slots.clear()
        self.place(force=True)
        if self.lines_window:
            self._sync_drum(self.lines_window, instant=True)
        self.anim.start()

    def set_transition(self, name):
        global TRANSITION_EFFECT
        if name in TRANSITIONS:
            TRANSITION_EFFECT = name
            self.drum_slots.clear()
            if name == "flow" and SCROLL_DRUM and self.lines_window:
                self._sync_drum(self.lines_window, instant=True)
            self.anim.start()
            self.update()

    def set_color_mode(self, mode):
        global COLOR_MODE, TEXT_RGB
        if mode in ("dark", "light") and mode != COLOR_MODE:
            COLOR_MODE = mode
            TEXT_RGB = (16, 18, 24) if mode == "light" else (255, 255, 255)
            if ACCENT_MODE != "album":
                self.accent_target = _default_accent()
            self.drum_slots.clear()
            self.place(force=True)
            if self.lines_window:
                self._sync_drum(self.lines_window, instant=True)

    def toggle_option(self, attr_name):
        g = globals()
        g[attr_name] = not bool(g[attr_name])
        if attr_name == "HIDE_WHEN_NO_LYRICS":
            if self._hidden_no_lyrics():
                self._clear_display()
            else:
                self.anim.start()
                self.update()
            return
        if attr_name in (
            "SHADOW_ENABLED", "GLOW_ENABLED", "KARAOKE_ENABLED",
            "KARAOKE_WORD_LIFT", "BALANCED_WRAP", "CONTEXT_BLUR",
            "SCROLL_DRUM", "SHOW_CONTEXT_LINES",
        ):
            self.drum_slots.clear()
            self.place(force=True)
            if self._use_drum() and self.lines_window:
                self._sync_drum(self.lines_window, instant=True)
        self.anim.start()
        self.update()

    # ---- placement & geometry
    def _use_drum(self):
        return (
            SCROLL_DRUM
            and TRANSITION_EFFECT == "flow"
            and bool(self.lines_window)
            and any(self.lines_window)
        )

    def style_(self):
        return CLASSIC if self.position == "center" else WRAPPED

    def band(self):
        return int(self.screen_rect.width() * self.style_()["width"])

    def set_position(self, name):
        if name in POSITIONS and name != self.position:
            self.position = name
            self.drum_slots.clear()
            self.place(force=True)
            if self.lines_window:
                self._sync_drum(self.lines_window, instant=True)

    def _effective_accent(self):
        return (
            int(_clamp(round(self.accent_rgb[0]), 0, 255)),
            int(_clamp(round(self.accent_rgb[1]), 0, 255)),
            int(_clamp(round(self.accent_rgb[2]), 0, 255)),
        )

    def _glow_rgb(self):
        if COLOR_MODE == "light":
            return (255, 255, 255)
        acc = self._effective_accent()
        if ACCENT_MODE == "neutral":
            return (240, 245, 255)
        return _mix_rgb(acc, (255, 255, 255), 0.42)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._closing:
            return
        sz = event.size()
        self._view_w, self._view_h = sz.width(), sz.height()

    def _rebuild_all_renders(self):
        self.current_render = self.render_text(self.shown, self.shown_words, with_blur=True, with_words=True)
        self.prev_render = self.render_aux(self.prev_text) if (SHOW_CONTEXT_LINES and self.prev_text) else None
        self.next_render = self.render_aux(self.next_text) if (SHOW_CONTEXT_LINES and self.next_text) else None
        self.second_render = self.render_second(self.second_text) if self.second_text else None
        self.pre_text = self.pre_words = self.pre_render = self.pre_particles = None
        self.particles = self.prev_line_render = self.fade_render = None
        self.fade_opacity = 0.0
        self.blur_words = self.blur_old = None
        self.stroke_path = None
        self.stroke_contours = []

    def place(self, force=False):
        if self._closing:
            return
        screen = QApplication.primaryScreen()
        geom = screen.geometry() if screen is not None else QRectF(0, 0, 1536, 864)
        avail = screen.availableGeometry() if screen is not None else geom
        self._taskbar_bottom = max(0.0, float(geom.bottom() - avail.bottom()))
        geom_key = (int(geom.x()), int(geom.y()), int(geom.width()), int(geom.height()))
        screen_changed = not self._headless and screen is not None and geom_key != self._last_screen_geom
        if screen_changed:
            self._last_screen_geom = geom_key
            rect = QRectF(0, 0, float(geom.width()), float(geom.height()))
            self._view_w, self._view_h = int(geom.width()), int(geom.height())
        else:
            rect = (QRectF(0, 0, float(self._view_w), float(self._view_h))
                    if self._view_w else QRectF(0, 0, float(geom.width()), float(geom.height())))
        if not force and not screen_changed and rect == self.screen_rect:
            return
        self.screen_rect = rect
        self.credit_pos = None
        if not self._headless and (screen_changed or not self.isVisible()):
            ox, oy = self._desktop_offset
            self.setGeometry(int(geom.x() - ox), int(geom.y() - oy),
                             int(geom.width()), int(geom.height()))
        self._rebuild_all_renders()
        self.drum_slots.clear()
        if self._use_drum():
            self._sync_drum(self.lines_window, instant=True)
        if self.stroke or self.stroke_hold:
            self.stroke = self.stroke_hold = False
            if self.phase == "in":
                self.phase = "idle"
                self.opacity = self.target
        if self.isVisible():
            self._skip_taskbar(force=force or screen_changed)
        self.update()

    def _maintain_window_state(self):
        """Lightweight periodic check (never spams SetWindowPos or XOpenDisplay)."""
        if self._headless or self._closing or not self.isVisible():
            return
        try:
            if sys.platform == "win32":
                u, hwnd = self._user32(), int(self.winId())
                if not hwnd or not u.IsWindow(hwnd):
                    return
                # Re-attach automatically if explorer.exe restarted in desktop mode
                if self.window_mode == "desktop":
                    host = self._desktop_host
                    if not host or not u.IsWindow(host) or int(u.GetWindow(hwnd, 4) or 0) != int(host):
                        self.attach_to_desktop()
                        return
                self._skip_taskbar(force=False)
            elif QApplication.platformName() == "xcb":
                self._skip_taskbar(force=False)
        except Exception as exc:
            print(f"lyrics-overlay: maintain state: {exc!r}", file=sys.stderr)

    def _skip_taskbar(self, force=False):
        """Keep the window out of Alt-Tab / taskbar and preserve intended z-order."""
        if self._headless or self._closing:
            return
        try:
            if sys.platform == "win32":
                u, hwnd = self._user32(), int(self.winId())
                if not hwnd or not u.IsWindow(hwnd):
                    return
                old = u.get_long(hwnd, -20)  # GWL_EXSTYLE
                # WS_EX_TOOLWINDOW (0x80) | WS_EX_NOACTIVATE (0x08000000) | WS_EX_TRANSPARENT (0x20)
                # clear WS_EX_APPWINDOW (0x40000)
                new = (old | 0x80 | 0x08000000 | 0x20) & ~0x40000
                style_changed = new != old
                if style_changed:
                    u.set_long(hwnd, -20, new)
                if self.isVisible() and (style_changed or force):
                    # NOSIZE | NOMOVE | NOACTIVATE | FRAMECHANGED
                    flags = 0x1 | 0x2 | 0x10 | 0x20
                    if self.window_mode == "top":
                        u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags)  # HWND_TOPMOST
                    else:
                        if old & 0x8:  # WS_EX_TOPMOST
                            u.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)
                        # No SWP_NOOWNERZORDER: owner z-order keeps desktop mode ABOVE icons
                        u.SetWindowPos(hwnd, 1, 0, 0, 0, 0, flags)  # HWND_BOTTOM
            elif QApplication.platformName() == "xcb" and self.isVisible():
                hwnd = int(self.winId())
                if not hwnd:
                    return
                state_key = (hwnd, self.window_mode)
                if force or state_key != self._x11_applied:
                    self._x11_states(hwnd)
                    self._x11_applied = state_key
        except Exception as exc:
            print(f"lyrics-overlay: window style: {exc!r}", file=sys.stderr)

    def _x11_states(self, hwnd):
        """Send EWMH _NET_WM_STATE client messages (only on map or mode change)."""
        import ctypes as C

        class Event(C.Structure):
            _fields_ = [("type", C.c_int), ("serial", C.c_ulong), ("send", C.c_int),
                        ("display", C.c_void_p), ("window", C.c_ulong),
                        ("message_type", C.c_ulong), ("format", C.c_int),
                        ("data", C.c_long * 5), ("pad", C.c_long * 12)]

        x = C.CDLL("libX11.so.6")
        x.XOpenDisplay.restype = C.c_void_p
        x.XOpenDisplay.argtypes = [C.c_char_p]
        x.XInternAtom.restype = C.c_ulong
        x.XInternAtom.argtypes = [C.c_void_p, C.c_char_p, C.c_int]
        x.XDefaultRootWindow.restype = C.c_ulong
        x.XDefaultRootWindow.argtypes = [C.c_void_p]
        x.XSendEvent.restype = C.c_int
        x.XSendEvent.argtypes = [C.c_void_p, C.c_ulong, C.c_int, C.c_long, C.c_void_p]
        x.XFlush.restype = C.c_int
        x.XFlush.argtypes = [C.c_void_p]
        x.XCloseDisplay.restype = C.c_int
        x.XCloseDisplay.argtypes = [C.c_void_p]
        d = x.XOpenDisplay(None)
        if not d:
            return
        try:
            atom = lambda n: x.XInternAtom(d, n.encode(), 0)
            root = x.XDefaultRootWindow(d)
            wm_state = atom("_NET_WM_STATE")
            # (action: 1=ADD, 0=REMOVE), atom suffix
            ops = [
                (1, "SKIP_TASKBAR"),
                (1, "SKIP_PAGER"),
                (1, "STICKY"),
                (1 if self.window_mode == "top" else 0, "ABOVE"),
                (0 if self.window_mode == "top" else 1, "BELOW"),
            ]
            mask = (1 << 19) | (1 << 20)
            for action, name in ops:
                ev = Event(type=33, send=1, display=d, window=hwnd,
                           message_type=wm_state, format=32)
                ev.data[0], ev.data[1], ev.data[3] = action, atom("_NET_WM_STATE_" + name), 1
                x.XSendEvent(d, root, 0, mask, C.byref(ev))
            x.XFlush(d)
        finally:
            x.XCloseDisplay(d)

    def apply_window_mode(self, mode):
        if mode == self.window_mode or mode not in WINDOW_MODES:
            return
        self.hide()
        if sys.platform == "win32" and self.window_mode == "desktop":
            self.detach_from_desktop()
        self.window_mode = mode
        self._x11_applied = None
        if mode != "desktop":
            self._desktop_offset = (0, 0)
            self._desktop_host = None
        self.setWindowFlags(_flags_for_mode(mode))
        self.show()
        if mode == "desktop" and sys.platform == "win32" and not self.attach_to_desktop():
            self.hide()
            self.window_mode = "bottom"
            self._desktop_offset = (0, 0)
            self._desktop_host = None
            self.setWindowFlags(_flags_for_mode("bottom"))
            self.show()
        self._skip_taskbar(force=True)
        self.place(force=True)
        if QApplication.platformName() == "xcb":
            QTimer.singleShot(150, lambda: self._skip_taskbar(force=True))

    @staticmethod
    def _user32():
        import ctypes
        from ctypes import wintypes as wt
        u = ctypes.WinDLL("user32", use_last_error=True)

        def sig(fn, res, *args):
            fn.restype, fn.argtypes = res, args

        sig(u.FindWindowW, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
        sig(u.FindWindowExW, wt.HWND, wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
        sig(u.GetWindowRect, wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
        sig(u.SetWindowPos, wt.BOOL, wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wt.UINT)
        sig(u.GetWindow, wt.HWND, wt.HWND, wt.UINT)
        sig(u.IsWindow, wt.BOOL, wt.HWND)
        get_long = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
        set_long = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
        sig(get_long, wt.LPARAM, wt.HWND, ctypes.c_int)
        sig(set_long, wt.LPARAM, wt.HWND, ctypes.c_int, wt.LPARAM)
        u.get_long, u.set_long = get_long, set_long
        return u

    def attach_to_desktop(self):
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes as wt
            user32 = self._user32()
            host = user32.FindWindowW("Progman", None)
            if not (host and user32.FindWindowExW(host, None, "SHELLDLL_DefView", None)):
                proc_type = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
                user32.EnumWindows.restype = wt.BOOL
                user32.EnumWindows.argtypes = [proc_type, wt.LPARAM]
                found = []

                def enum_proc(hwnd, _lparam):
                    if user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None):
                        found.append(hwnd)
                    return True

                user32.EnumWindows(proc_type(enum_proc), 0)
                host = found[0] if found else host
            if not host:
                self._desktop_host = None
                return False
            hwnd = int(self.winId())
            if not hwnd or not user32.IsWindow(hwnd):
                return False
            self._desktop_host = int(host)
            old = user32.get_long(hwnd, -20)
            new = (old | 0x80 | 0x08000000 | 0x20) & ~0x40000
            if new != old:
                user32.set_long(hwnd, -20, new)
            user32.set_long(hwnd, -8, host)
            if old & 0x8:
                user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)
            return bool(user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x20))
        except Exception as exc:
            print(f"lyrics-overlay: desktop attach: {exc!r}", file=sys.stderr)
            return False

    def detach_from_desktop(self):
        self._desktop_host = None
        if sys.platform != "win32":
            return
        try:
            u, hwnd = self._user32(), int(self.winId())
            if hwnd and u.IsWindow(hwnd):
                u.set_long(hwnd, -8, 0)
        except Exception:
            pass

    # ---- clock
    def current_position_us(self):
        if self.pos_base_us is None:
            return None
        if not self.pos_playing:
            return self.pos_base_us
        pos = self.pos_base_us + int((time.monotonic() - self.pos_started) * 1_000_000)
        if self.track_duration_us > 0:
            pos = min(pos, self.track_duration_us)
        return pos

    def _lead_ms(self, nominal=False):
        if self.opacity <= 0 and not nominal and not self._use_drum():
            return 0
        if TRANSITION_EFFECT == "disintegrate":
            return OUT_MS
        if TRANSITION_EFFECT == "blur":
            return BLUR_OUT_MS // 2
        if TRANSITION_EFFECT == "stroke":
            return int(STROKE_OUT_MS * STROKE_OVERLAP_AT)
        if TRANSITION_EFFECT == "flow":
            return int((DRUM_MS if SCROLL_DRUM else FLOW_MS) * 0.24)
        return FADE_OUT_MS

    def fire_next(self):
        if not self.next_text or self.next_text == self.pending:
            return
        pos = self.current_position_us()
        if pos is None:
            return
        expected = self.next_start_us - self._lead_ms() * 1000
        if abs(pos - expected) > 700_000:
            return
        self.show_line(self.next_text, TEXT_OPACITY, words=self.next_words)

    # ---- balanced wrapping
    def _wrap_greedy(self, text, size, max_w=None, fnt=None):
        max_w = self.band() if max_w is None else max_w
        fnt = font(size, letter_spacing=LETTER_SPACING) if fnt is None else fnt
        fm = QFontMetricsF(fnt)
        lines = []
        for word in text.split():
            if lines and fm.horizontalAdvance(" ".join(lines[-1] + [word])) <= max_w:
                lines[-1].append(word)
            else:
                lines.append([word])
        return lines

    def _wrap_balanced(self, text, size, max_w=None, fnt=None):
        words = text.split()
        if len(words) <= 1:
            return [words] if words else []
        max_w = self.band() if max_w is None else max_w
        fnt = font(size, letter_spacing=LETTER_SPACING) if fnt is None else fnt
        greedy = self._wrap_greedy(text, size, max_w=max_w, fnt=fnt)
        target_lines = len(greedy)
        if target_lines <= 1 or not BALANCED_WRAP or len(words) > 28:
            return greedy
        fm = QFontMetricsF(fnt)
        n = len(words)
        INF = 1e18
        dp = [[(INF, -1)] * (n + 1) for _ in range(target_lines + 1)]
        dp[0][0] = (0.0, -1)
        for k in range(1, target_lines + 1):
            for j in range(k, n + 1):
                best = (INF, -1)
                for i in range(k - 1, j):
                    if dp[k - 1][i][0] >= INF:
                        continue
                    w = fm.horizontalAdvance(" ".join(words[i:j]))
                    if w > max_w and j - i > 1:
                        continue
                    slack = max(0.0, max_w - w)
                    orphan = (max_w * 0.35) ** 2 if (k == target_lines and j - i == 1 and w < max_w * 0.36) else 0.0
                    cost = dp[k - 1][i][0] + slack * slack + orphan
                    if cost < best[0]:
                        best = (cost, i)
                dp[k][j] = best
        if dp[target_lines][n][0] >= INF:
            return greedy
        out = []
        j = n
        for k in range(target_lines, 0, -1):
            i = dp[k][j][1]
            out.append(words[i:j])
            j = i
        out.reverse()
        return out

    def wrap(self, text, size, max_w=None, fnt=None):
        return self._wrap_balanced(text, size, max_w=max_w, fnt=fnt)

    def _is_scrap(self, lines, size):
        if len(lines) < 2:
            return False
        fm = QFontMetricsF(font(size, letter_spacing=LETTER_SPACING))
        last = lines[-1]
        return len(last) == 1 and fm.horizontalAdvance(last[0]) < self.band() * 0.38

    def fit(self, text):
        s = self.style_()
        size = int(s["base"])
        min_sz = int(s["min"])
        step = max(1, int(s["step"]))
        if not s["wrap"]:
            while size > min_sz and QFontMetricsF(
                font(size, letter_spacing=LETTER_SPACING)
            ).horizontalAdvance(text) > self.band():
                size -= step
            return size, [text]
        lines = self.wrap(text, size)
        if self._is_scrap(lines, size):
            count = len(lines)
            for smaller in range(size - step, min_sz - 1, -step):
                cand = self.wrap(text, smaller)
                if len(cand) < count and not self._is_scrap(cand, smaller):
                    return smaller, [" ".join(ln) for ln in cand]
        return size, [" ".join(ln) for ln in lines]

    def align_x(self, width, avail):
        return {"left": 0.0, "center": (avail - width) / 2.0, "right": avail - width}[self.position]

    # ---- multi-layer rendering
    def _blur_padding(self):
        if not (SHADOW_ENABLED or GLOW_ENABLED or CONTEXT_BLUR):
            return 4
        return int(math.ceil(max(GLOW_RADIUS * 2.2 if GLOW_ENABLED else 0, 34)))

    def render_text(self, text, words=None, with_blur=False, with_words=True):
        if not text:
            return None
        size, lines = self.fit(text)
        fnt = font(size, FONT_WEIGHT, letter_spacing=LETTER_SPACING)
        fm = QFontMetricsF(fnt)
        step = fm.height() * float(self.style_()["line"])
        content_w = float(self.band())
        content_h = float(step * (len(lines) - 1) + fm.height()) + 6.0
        pad = float(self._blur_padding())
        dpr = self.devicePixelRatioF()
        img_w = max(1, int(math.ceil((content_w + 2.0 * pad) * dpr)))
        img_h = max(1, int(math.ceil((content_h + 2.0 * pad) * dpr)))

        fill_img = QImage(img_w, img_h, QImage.Format_ARGB32_Premultiplied)
        fill_img.setDevicePixelRatio(dpr)
        fill_img.fill(Qt.transparent)
        p = QPainter(fill_img)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.setFont(fnt)
        p.setPen(_text_color())
        line_meta = []
        for i, line in enumerate(lines):
            lw = fm.horizontalAdvance(line)
            x = self.align_x(lw, content_w)
            by = 3.0 + fm.ascent() + i * step
            y0 = 3.0 + i * step
            y1 = y0 + fm.height()
            p.drawText(QPointF(pad + x, pad + by), line)
            line_meta.append((x, x + lw, by, y0, y1, lw))
        p.end()

        shadow_img = glow_alpha = soft_img = far_img = None
        if SHADOW_ENABLED or GLOW_ENABLED or (with_blur and CONTEXT_BLUR):
            alpha_u8 = _extract_alpha_plane(fill_img)
            if SHADOW_ENABLED and SHADOW_STRENGTH > 0.01:
                if COLOR_MODE == "light":
                    sa = _shift_alpha(_blur_alpha(alpha_u8, 6.0 * dpr), int(round(2.0 * dpr)))
                    shadow_img = _tinted_image_from_alpha(sa, (255, 255, 255), SHADOW_STRENGTH * 0.55, dpr)
                else:
                    sa = _shift_alpha(_blur_alpha(alpha_u8, 10.5 * dpr), int(round(4.0 * dpr)))
                    sc = _shift_alpha(_blur_alpha(alpha_u8, 2.8 * dpr), int(round(1.6 * dpr)))
                    shadow_img = _tinted_image_from_alpha(
                        np.clip(sa * 0.72 + sc * 0.68, 0.0, 1.0), (0, 0, 0), SHADOW_STRENGTH, dpr
                    )
            if GLOW_ENABLED and GLOW_STRENGTH > 0.01:
                sigma = (GLOW_RADIUS * 0.60 if COLOR_MODE != "light" else GLOW_RADIUS * 0.44) * dpr
                glow_alpha = _blur_alpha(alpha_u8, sigma)
            if with_blur and CONTEXT_BLUR:
                # Apple Music optical depth-of-field blur levels
                soft_img = _tinted_image_from_alpha(_blur_alpha(alpha_u8, 1.65 * dpr), TEXT_RGB, 1.0, dpr)
                far_img = _tinted_image_from_alpha(_blur_alpha(alpha_u8, 3.6 * dpr), TEXT_RGB, 1.0, dpr)

        word_spans = _align_word_spans(lines, line_meta, words, fnt) if (words and with_words) else []
        # word patches replace the whole line, so only use them if no glyph would be lost
        covered = sum(len("".join(sp["text"].split())) for sp in word_spans)
        complete = covered == sum(len("".join(ln.split())) for ln in lines)
        word_patches = _build_word_patches(word_spans, fnt, dpr) if (complete and KARAOKE_WORD_LIFT) else []
        words_key = tuple((w.get("start_us"), w.get("text")) for w in (words or ()))
        return TextRender(
            text=text, size=size, lines=lines, line_meta=line_meta,
            pad=pad, content_w=content_w, content_h=content_h, dpr=dpr,
            fill_img=fill_img, shadow_img=shadow_img, glow_alpha=glow_alpha,
            word_spans=word_spans, word_patches=word_patches, words_key=words_key,
            soft_img=soft_img, far_img=far_img,
        )

    def _render_muted_line(self, text, size, weight=QFont.Weight.Medium,
                           letter_spacing=0.0, shadow_mul=0.65, max_lines=2,
                           italic=False, color=None, auto_shrink_min=None):
        if not text:
            return None
        band_w = float(self.band())
        cur_sz = max(12, int(round(size)))
        fnt = font(cur_sz, weight, letter_spacing=letter_spacing, italic=italic)
        fm = QFontMetricsF(fnt)
        if max_lines == 1:
            if auto_shrink_min is not None:
                while cur_sz > auto_shrink_min and fm.horizontalAdvance(text) > band_w:
                    cur_sz -= 1
                    fnt = font(cur_sz, weight, letter_spacing=letter_spacing, italic=italic)
                    fm = QFontMetricsF(fnt)
            lines = [fm.elidedText(text, Qt.ElideRight, band_w)]
        else:
            raw_lines = self._wrap_greedy(text, cur_sz, max_w=band_w, fnt=fnt)
            while len(raw_lines) > max_lines and cur_sz > 12:
                cur_sz -= 1
                fnt = font(cur_sz, weight, letter_spacing=letter_spacing, italic=italic)
                raw_lines = self._wrap_greedy(text, cur_sz, max_w=band_w, fnt=fnt)
            fm = QFontMetricsF(fnt)
            lines = [" ".join(ln) for ln in raw_lines[:max_lines]]
            if len(raw_lines) > max_lines:
                lines[-1] = fm.elidedText(lines[-1] + "…", Qt.ElideRight, band_w)

        step = fm.height() * 1.08
        content_h = float(step * (len(lines) - 1) + fm.height()) + 4.0
        pad = 16.0 if SHADOW_ENABLED else 2.0
        dpr = self.devicePixelRatioF()
        img_w = max(1, int(math.ceil((band_w + 2.0 * pad) * dpr)))
        img_h = max(1, int(math.ceil((content_h + 2.0 * pad) * dpr)))
        fill_img = QImage(img_w, img_h, QImage.Format_ARGB32_Premultiplied)
        fill_img.setDevicePixelRatio(dpr)
        fill_img.fill(Qt.transparent)
        p = QPainter(fill_img)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.setFont(fnt)
        p.setPen(_text_color() if color is None else QColor(*color))
        line_meta = []
        for i, line in enumerate(lines):
            lw = fm.horizontalAdvance(line)
            x = self.align_x(lw, band_w)
            by = 2.0 + fm.ascent() + i * step
            p.drawText(QPointF(pad + x, pad + by), line)
            line_meta.append((x, x + lw, by, 2.0 + i * step, 2.0 + i * step + fm.height(), lw))
        p.end()

        shadow_img = None
        if SHADOW_ENABLED and SHADOW_STRENGTH > 0.01:
            au8 = _extract_alpha_plane(fill_img)
            sh = _shift_alpha(_blur_alpha(au8, 4.5 * dpr), int(round(1.8 * dpr)))
            col = (255, 255, 255) if COLOR_MODE == "light" else (0, 0, 0)
            shadow_img = _tinted_image_from_alpha(sh, col, SHADOW_STRENGTH * shadow_mul, dpr)

        return TextRender(
            text=text, size=cur_sz, lines=lines, line_meta=line_meta,
            pad=pad, content_w=band_w, content_h=content_h,
            dpr=dpr, fill_img=fill_img, shadow_img=shadow_img, glow_alpha=None,
        )

    def render_aux(self, text):
        base = self.current_render.size if self.current_render is not None else int(self.style_()["base"])
        ctx_sz = max(16, min(24, round(base * 0.48)))
        return self._render_muted_line(
            text, ctx_sz, weight=QFont.Weight.Medium,
            letter_spacing=-0.012, shadow_mul=0.58, max_lines=1, auto_shrink_min=14,
        )

    def render_second(self, text):
        base = self.current_render.size if self.current_render is not None else int(self.style_()["base"])
        size = max(15, min(23, round(base * SECOND_SIZE)))
        tint = _mix_rgb(TEXT_RGB, self._effective_accent(), 0.28 if COLOR_MODE != "light" else 0.18)
        return self._render_muted_line(
            text, size, weight=QFont.Weight.Medium,
            letter_spacing=0.0, shadow_mul=0.68, max_lines=2, italic=True, color=tint,
        )

    # ---- Apple Music 5-line scroll-drum
    def _drum_hero_center_y(self):
        sub = self._credit_block_height()
        # Slightly higher than center in wrapped mode so 5 lines + glass pill stay balanced
        bias = 36.0 if self.style_()["wrap"] else 14.0
        return (self.height() - sub) * 0.50 + Y_OFFSET - bias

    def _drum_slot_targets(self, slot_renders):
        hero_cy = self._drum_hero_center_y()
        lb = 0.12 if COLOR_MODE == "light" else 0.0
        hide_prev = bool(self.second_text) or self.second_opacity > 0.02

        hero_r = slot_renders.get(0)
        hero_h = hero_r.content_h if hero_r is not None else 58.0
        hero_y = hero_cy - hero_h * 0.5

        scales = {
            -2: CONTEXT_SCALE * 0.80,
            -1: CONTEXT_SCALE * 0.96,
            0: 1.0,
            1: CONTEXT_SCALE * 0.98,
            2: CONTEXT_SCALE * 0.80,
        }
        ops = {
            -2: 0.0 if hide_prev else min(0.50, FAR_OPACITY + lb * 0.5) * self.target,
            -1: 0.0 if hide_prev else min(0.65, PREV_OPACITY + lb) * self.target,
            0: self.target,
            1: min(0.68, NEXT_OPACITY + lb) * self.target,
            2: min(0.50, FAR_OPACITY + lb * 0.5) * self.target,
        }
        if not SHOW_CONTEXT_LINES:
            ops[-2] = ops[-1] = ops[1] = ops[2] = 0.0
        blurs = {-2: 1.0, -1: 0.52, 0: 0.0, 1: 0.48, 2: 1.0}

        # Account for the visual center-anchored scaling in _draw_layered_render:
        # visual top = y + content_h * (1 - scale) / 2
        # visual bottom = y + content_h * (1 + scale) / 2
        def vis_h(s, r):
            return (r.content_h * scales[s]) if r is not None else 28.0

        ys = {0: hero_y}
        cur_vis_top = hero_y
        for s in (-1, -2):
            r = slot_renders.get(s)
            ch = r.content_h if r is not None else 28.0
            vh = vis_h(s, r)
            gap = CONTEXT_MARGIN if s == -1 else max(8.0, CONTEXT_MARGIN * 0.65)
            vis_bot_target = cur_vis_top - gap
            vis_top_target = vis_bot_target - vh
            # Convert visual top back to logical unscaled origin y
            ys[s] = vis_top_target - (ch - vh) * 0.5
            cur_vis_top = vis_top_target

        cur_vis_bot = hero_y + hero_h
        for s in (1, 2):
            r = slot_renders.get(s)
            ch = r.content_h if r is not None else 28.0
            vh = vis_h(s, r)
            gap = CONTEXT_MARGIN if s == 1 else max(8.0, CONTEXT_MARGIN * 0.65)
            vis_top_target = cur_vis_bot + gap
            vis_bot_target = vis_top_target + vh
            ys[s] = vis_top_target - (ch - vh) * 0.5
            cur_vis_bot = vis_bot_target

        return {s: (ys[s], scales[s], ops[s], blurs[s]) for s in (-2, -1, 0, 1, 2)}

    def _sync_drum(self, window, instant=False):
        if not window or len(window) != 5:
            return
        now = time.monotonic()
        base_idx = self.current_idx
        new_active = {}
        slot_renders = {}
        for pos_i, entry in enumerate(window):
            slot_off = pos_i - 2
            if not entry or not entry.get("text"):
                continue
            line_idx = base_idx + slot_off
            txt = " ".join(entry["text"].split())
            words = entry.get("words") or []
            key = (self.track_key, line_idx, txt)
            ds = self.drum_slots.get(key)
            if ds is None:
                rnd = self.render_text(txt, words=words, with_blur=True, with_words=True)
                ds = DrumSlot(key, line_idx, txt, words, rnd, 0.0, 0.6, 0.0, 1.0)
                self.drum_slots[key] = ds
            elif words and ds.render.words_key != tuple((w.get("start_us"), w.get("text")) for w in words):
                ds.words = words
                ds.render = self.render_text(txt, words=words, with_blur=True, with_words=True)
            ds.exiting = False
            new_active[slot_off] = ds
            slot_renders[slot_off] = ds.render

        # Ensure drum shifts gracefully downward during intro (when slot 0 is empty)
        targets = self._drum_slot_targets(slot_renders)
        new_keys = [new_active[s].key if s in new_active else None for s in (-2, -1, 0, 1, 2)]

        # Determine newly added slots: spawn softly from below/above!
        for s, ds in new_active.items():
            gy, gsc, gop, gbl = targets[s]
            was_existing = ds.key in self.drum_window_keys
            if instant or (not was_existing and ds.opacity <= 0.005):
                if instant:
                    ds.y = ds.y_from = ds.y_goal = gy
                    ds.scale = ds.scale_from = ds.scale_goal = gsc
                    ds.opacity = ds.op_from = ds.op_goal = gop
                    ds.blur = ds.blur_from = ds.blur_goal = gbl
                    ds.move_dur = 0.01
                    ds.move_delay = 0.0
                    ds.move_started = now - 1.0
                else:
                    # Fade in gracefully entering from below
                    ds.y = ds.y_from = gy + (28.0 if s >= 0 else -18.0)
                    ds.y_goal = gy
                    ds.scale = ds.scale_from = gsc * 0.94
                    ds.scale_goal = gsc
                    ds.opacity = ds.op_from = 0.0
                    ds.op_goal = gop
                    ds.blur = ds.blur_from = 1.0
                    ds.blur_goal = gbl
                    ds.move_delay = max(0.0, (s + 1) * 0.028)
                    ds.move_dur = DRUM_MS / 1000.0
                    ds.move_started = now
            else:
                if abs(ds.y_goal - gy) > 0.5 or abs(ds.op_goal - gop) > 0.008 or abs(ds.scale_goal - gsc) > 0.005:
                    ds.y_from, ds.y_goal = ds.y, gy
                    ds.scale_from, ds.scale_goal = ds.scale, gsc
                    ds.op_from, ds.op_goal = ds.opacity, gop
                    ds.blur_from, ds.blur_goal = ds.blur, gbl
                    # Apple Music staggered wave delay from top to bottom
                    ds.move_delay = max(0.0, (s + 2) * 0.022) if not instant else 0.0
                    ds.move_dur = DRUM_MS / 1000.0
                    ds.move_started = now

        # Any old slot that fell out of the 5-line window glides softly out & fades
        active_key_set = {k for k in new_keys if k is not None}
        for key, ds in list(self.drum_slots.items()):
            if key not in active_key_set and not ds.exiting:
                ds.exiting = True
                ds.y_from = ds.y
                ds.y_goal = ds.y - (34.0 if ds.idx < self.current_idx else -34.0)
                ds.scale_from, ds.scale_goal = ds.scale, ds.scale * 0.88
                ds.op_from, ds.op_goal = ds.opacity, 0.0
                ds.blur_from, ds.blur_goal = ds.blur, 1.0
                ds.move_delay = 0.0
                ds.move_dur = (DRUM_MS * 0.72) / 1000.0
                ds.move_started = now

        self.drum_window_keys = new_keys
        self.drum_animating = not instant
        if 0 in new_active:
            self.current_render = new_active[0].render
        self.anim.start()

    # ---- instrumental countdown dots
    def _countdown_state(self):
        """Returns (active_bool, progress_0_to_1) for Apple Music beat dots."""
        if not COUNTDOWN_DOTS or not self.pos_playing or not self.next_start_us:
            return False, 0.0
        pos = self.current_position_us()
        if pos is None:
            return False, 0.0
        gap_us = COUNTDOWN_GAP_MS * 1000
        remaining = self.next_start_us - pos
        if remaining <= 220_000:
            return False, 1.0
        # Case 1: Intro before the very first lyric
        if self.current_idx == -1 and self.next_start_us >= gap_us:
            # Fill dots across the intro window (capped to last 10s so pacing feels rhythmic)
            win = min(self.next_start_us, 10_000_000)
            prog = _clamp((win - remaining) / max(1.0, float(win)), 0.0, 1.0)
            return True, prog
        # Case 2: Long instrumental break between verses
        if self.current_end_est_us and (self.next_start_us - self.current_end_est_us) >= gap_us:
            if pos >= self.current_end_est_us + 450_000:
                span = max(1.0, float(self.next_start_us - (self.current_end_est_us + 450_000)))
                prog = _clamp((pos - (self.current_end_est_us + 450_000)) / span, 0.0, 1.0)
                return True, prog
        return False, 0.0

    # ---- stroke effect
    def make_stroke_path(self, text):
        if not text:
            return None, 0.0, []
        size, lines = self.fit(text)
        fnt = font(size, FONT_WEIGHT, letter_spacing=LETTER_SPACING)
        fm = QFontMetricsF(fnt)
        step = fm.height() * float(self.style_()["line"])
        width = float(self.band())
        path = QPainterPath()
        for i, line in enumerate(lines):
            x = self.align_x(fm.horizontalAdvance(line), width)
            path.addText(QPointF(x, 3.0 + fm.ascent() + i * step), fnt, line)
        try:
            total = path.length()
        except Exception:
            total = 0.0
        if total <= 0:
            return None, 0.0, []
        contours = []
        for poly in path.toSubpathPolygons():
            pts = list(poly)
            if len(pts) < 2:
                continue
            full = QPainterPath()
            full.moveTo(pts[0])
            for pt in pts[1:]:
                full.lineTo(pt)
            segs = list(zip(pts, pts[1:]))
            if pts[-1] != pts[0]:
                segs.append((pts[-1], pts[0]))
                full.closeSubpath()
            clen = sum(math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in segs)
            if clen > 0:
                contours.append((full, pts, clen))
        if contours:
            total = sum(c[2] for c in contours)
        return path, total, contours

    def _stroke_segments(self, eased):
        budget = eased * self.stroke_len
        acc = 0.0
        for full, pts, clen in self.stroke_contours:
            if budget >= acc + clen:
                yield full, pts, None
            elif budget > acc:
                yield full, pts, (min(clen, budget - acc) / clen if clen > 0 else 1.0)
                return
            else:
                return
            acc += clen

    @staticmethod
    def _poly_partial(pts, dist):
        p = QPainterPath()
        p.moveTo(pts[0])
        nib = pts[0]
        segs = list(zip(pts, pts[1:]))
        if pts[-1] != pts[0]:
            segs.append((pts[-1], pts[0]))
        for a, b in segs:
            if dist <= 0:
                break
            seglen = math.hypot(b.x() - a.x(), b.y() - a.y())
            if seglen <= 0:
                continue
            if dist >= seglen:
                p.lineTo(b)
                nib = b
                dist -= seglen
            else:
                t = dist / seglen
                nib = QPointF(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t)
                p.lineTo(nib)
                dist = 0
        return p, nib

    def _stroke_progress(self):
        if not self.stroke or self.stroke_path is None or self.stroke_len <= 0 or self.stroke_dur_ms <= 0:
            return 0.0, 0.0
        raw = _clamp((time.monotonic() - self.stroke_started) / (self.stroke_dur_ms / 1000.0), 0.0, 1.0)
        return raw, 1.0 - (1.0 - raw) ** 2

    def _fit_stroke_duration(self):
        lead = self._lead_ms(nominal=True)
        succ = 0
        if self.next_start_us and self.next_start_us > self.line_start_us + (lead + 150) * 1000:
            succ = self.next_start_us
        elif self.last_interval_us > (lead + 150) * 1000:
            succ = self.line_start_us + self.last_interval_us
        if not succ:
            return STROKE_MS
        pos = self.current_position_us()
        if pos is None:
            return STROKE_MS
        trigger_mono = time.monotonic() + ((succ - pos) / 1000.0 - lead) / 1000.0
        avail_ms = (trigger_mono - self.stroke_started) * 1000.0 - (STROKE_DELAY_MS + STROKE_SETTLE_MS)
        return min(STROKE_MS, max(STROKE_MIN_MS, avail_ms))

    def _smooth_stroke_duration(self):
        if not self.stroke or self.phase != "in":
            return
        target = self._fit_stroke_duration()
        if abs(target - self.stroke_dur_ms) < 1:
            return
        new_dur = self.stroke_dur_ms + (target - self.stroke_dur_ms) * 0.12
        if abs(target - self.stroke_dur_ms) < 10:
            new_dur = target
        now = time.monotonic()
        raw = _clamp((now - self.stroke_started) / (self.stroke_dur_ms / 1000.0), 0.0, 1.0) if self.stroke_dur_ms > 0 else 0.0
        self.stroke_dur_ms = new_dur
        self.stroke_started = now - raw * (new_dur / 1000.0)

    def _stroke_hold_t(self):
        if STROKE_SETTLE_MS <= 0:
            return 1.0
        return _clamp((time.monotonic() - self.stroke_delay_end) / (STROKE_SETTLE_MS / 1000.0), 0.0, 1.0)

    def draw_stroke(self, p, content_origin):
        if self.stroke:
            _raw, eased = self._stroke_progress()
            fade = 0.0
        elif self.stroke_hold:
            eased = 1.0
            fade = self._stroke_hold_t()
        else:
            return
        if eased <= 0:
            return
        alpha = min(1.0, TEXT_OPACITY * 1.15) * (1.0 - fade)
        pen = QPen(_text_color(int(255 * alpha)))
        pen.setWidthF(STROKE_WIDTH)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)

        segments = list(self._stroke_segments(eased))
        r = self.current_render
        edges = []
        if self._active_karaoke(r) and KARAOKE_WORD_LIFT and r.word_patches:
            edges = self._sweep_edges(r, self.current_position_us())
        p.save()
        p.translate(content_origin)
        p.setOpacity(1.0)
        p.setBrush(Qt.NoBrush)
        for full, pts, frac in segments:
            lift = 0.0
            if edges:
                c = full.boundingRect().center()
                hits = [(abs((r.line_meta[li][3] + r.line_meta[li][4]) / 2.0 - c.y()), dy)
                        for li, x0, x1, _e, _f, dy in edges if x0 - 2.0 <= c.x() <= x1 + 2.0]
                lift = min(hits)[1] if hits else 0.0
            p.translate(0.0, lift)
            if frac is None:
                p.strokePath(full, pen)
            else:
                clen = full.length()
                part, _ = self._poly_partial(pts, frac * clen)
                p.strokePath(part, pen)
            p.translate(0.0, -lift)
        p.restore()

    # ---- blur effect (word by word)
    def _make_blur_words(self, r):
        if r is None:
            return None
        fnt = font(r.size, FONT_WEIGHT, letter_spacing=LETTER_SPACING)
        fm = QFontMetricsF(fnt)
        dpr, pad, out = r.dpr, 30.0, []
        for line, meta in zip(r.lines, r.line_meta):
            lx, by = meta[0], meta[2]
            li = r.line_meta.index(meta)
            for m in re.finditer(r"\S+", line):
                img = QImage(int(math.ceil((fm.horizontalAdvance(m.group()) + 2 * pad) * dpr)),
                             int(math.ceil((fm.height() + 2 * pad) * dpr)),
                             QImage.Format_ARGB32_Premultiplied)
                img.setDevicePixelRatio(dpr)
                img.fill(Qt.transparent)
                p = QPainter(img)
                p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
                p.setFont(fnt)
                p.setPen(_text_color())
                p.drawText(QPointF(pad, pad + fm.ascent()), m.group())
                p.end()
                alpha = _extract_alpha_plane(img)
                levels = [img] + [
                    _tinted_image_from_alpha(_blur_alpha(alpha, b * dpr), TEXT_RGB, 1.0, dpr)
                    for b in (2.5, 5.5, 10.0)]
                wx = lx + fm.horizontalAdvance(line[:m.start()])
                out.append((wx - pad, by - fm.ascent() - pad, levels,
                            (li, wx, wx + fm.horizontalAdvance(m.group()))))
        return out

    def _draw_blur_word(self, p, origin, word, blur, alpha, scale=1.0, edges=None, unsung=1.0):
        x, y, levels, (li, wx0, wx1) = word
        level = blur * (len(levels) - 1)
        k = int(level)
        f = level - k
        dpr = levels[0].devicePixelRatio()
        hw = levels[0].width() / dpr / 2.0
        hh = levels[0].height() / dpr / 2.0

        # one segment per timed word (or syllable) inside this visual word
        segs = [(None, None, 0.0, 1.0)]  # (edge, feather, lift, brightness)
        bounds = []
        if edges is not None:
            hits = [e for e in edges if e[0] == li and min(e[2], wx1) - max(e[1], wx0) > 0.5]
            segs = []
            for _li, x0, x1, edge, feather, lift in hits:
                if edge - feather * 0.5 >= min(x1, wx1):
                    segs.append((None, None, lift, 1.0))
                elif edge + feather * 0.5 <= max(x0, wx0):
                    segs.append((None, None, lift, unsung))
                else:
                    segs.append((edge, feather, lift, 1.0))
            segs = segs or [(None, None, 0.0, unsung)]
            bounds = [(a[2] + b[1]) / 2.0 - x - hw for a, b in zip(hits, hits[1:])]

        for i, (edge, feather, lift, bright) in enumerate(segs):
            p.save()
            cx, cy = origin.x() + x + hw, origin.y() + y + hh
            s_ = scale
            if lift and abs(s_ - 1.0) < 1e-4:
                s_ = _SUBPIXEL_SCALE
            p.translate(cx, cy + lift)
            p.scale(s_, s_)
            if bounds:
                left = bounds[i - 1] if i > 0 else -hw - 4.0
                right = bounds[i] if i < len(bounds) else hw + 4.0
                p.setClipRect(QRectF(left, -hh - 4.0, right - left, 2.0 * hh + 8.0))
            for lvl, a in ((k, 1.0 - f), (k + 1, f)):
                if a <= 0.001 or lvl >= len(levels):
                    continue
                img = levels[lvl]
                if edge is not None:
                    img = img.copy()
                    grad = QLinearGradient(edge - feather * 0.5 - x, 0, edge + feather * 0.5 - x, 0)
                    grad.setColorAt(0.0, QColor(255, 255, 255, 255))
                    grad.setColorAt(1.0, QColor(255, 255, 255, int(round(255 * unsung))))
                    kp = QPainter(img)
                    kp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                    kp.fillRect(QRectF(0, 0, 2.0 * hw, 2.0 * hh), grad)
                    kp.end()
                p.setOpacity(alpha * a * bright)
                p.drawImage(QPointF(-hw, -hh), img)
            p.restore()

    def _draw_blur_old(self, p):
        render, words, opacity, started = self.blur_old
        ft = (time.monotonic() - started) / (BLUR_OUT_MS / 1000.0)
        if ft >= 1.0:
            return
        origin = self.content_origin(render)
        last = max(1, len(words) - 1)
        edges = self._sweep_edges(render, self.current_position_us()) if self._active_karaoke(render) else None
        for i, word in enumerate(words):
            t = _clamp((ft - 0.25 * i / last) / 0.75, 0.0, 1.0)
            fade = _clamp((t - 0.4) / 0.6, 0.0, 1.0)  # blur first, then fade
            self._draw_blur_word(p, origin, word, min(1.0, t / 0.6), opacity * (1.0 - fade),
                                 edges=edges, unsung=KARAOKE_DIM_OPACITY)

    def _draw_blur_in(self, p, origin):
        prog = self.progress()
        r = self.current_render
        last = max(1, len(self.blur_words) - 1)
        settle = 1.0
        edges = None
        ending = _clamp((prog - 0.75) / 0.25, 0.0, 1.0)
        if self._active_karaoke(r):  # unsung words ease to the karaoke level, sung ones stay lit
            settle -= (1.0 - KARAOKE_DIM_OPACITY) * ending
            pos_us = self.current_position_us()
            edges = self._sweep_edges(r, pos_us)
            self._draw_karaoke_render(p, r, origin, self.target, pos_us,
                                      shadow_k=prog ** 3, glow_k=ending, fill=False)
        elif r.shadow_img is not None:
            p.setOpacity(self.target * prog ** 3)
            p.drawImage(QPointF(origin.x() - r.pad, origin.y() - r.pad), r.shadow_img)
        for i, word in enumerate(self.blur_words):
            t = _clamp((prog - 0.25 * (i / last) ** 2.5) / 0.75, 0.0, 1.0)
            if t <= 0.0:
                continue
            rest = 1.0 - _ease_out_quint(t)
            self._draw_blur_word(p, origin, word, rest, self.target * min(1.0, t * 2.2),
                                 1.0 + (BLUR_SCALE - 1.0) * rest, edges=edges, unsung=settle)

    # ---- geometry
    def anchor_x(self):
        width = self.screen_rect.width()
        band = self.band()
        return {
            "left": int(width * EDGE_PADDING),
            "center": (width - band) // 2 + X_OFFSET,
            "right": width - int(width * EDGE_PADDING) - band,
        }[self.position]

    def _credit_block_height(self):
        if not SHOW_CREDIT_LINE or not any(self.credit):
            return 0.0
        return SUB_MARGIN + (56.0 if CREDIT_GLASS else 40.0)

    def _context_bottom_reserve(self):
        if SHOW_CONTEXT_LINES and self.next_render is not None:
            return CONTEXT_MARGIN + self.next_render.content_h * 0.85
        return 0.0

    def _slot_height(self, render):
        """Height reserved for the current lyric, even when there is none."""
        return render.content_h if render is not None else 56.0

    def content_origin(self, render):
        ch = self._slot_height(render)
        sub = self._credit_block_height() + self._context_bottom_reserve()
        return QPointF(self.anchor_x(), (self.height() - ch - sub) / 2.0 + Y_OFFSET)

    def _credit_goal_y(self):
        if self._use_drum():
            # Always place footer strictly below the lowest active drum slot's visual bottom!
            hero_cy = self._drum_hero_center_y()
            hero_h = self.current_render.content_h if self.current_render is not None else 56.0
            lowest = hero_cy + hero_h * 0.5
            for s_idx in (3, 4):
                if s_idx < len(self.drum_window_keys):
                    k = self.drum_window_keys[s_idx]
                    ds = self.drum_slots.get(k) if k is not None else None
                    if ds is not None and ds.render is not None and SHOW_CONTEXT_LINES:
                        vis_bot = ds.y_goal + ds.render.content_h * (1.0 + ds.scale_goal) * 0.5
                        if vis_bot > lowest:
                            lowest = vis_bot
            return min(self.height() - self._taskbar_bottom - 78.0, lowest + SUB_MARGIN + 4.0)
        bottom = self.content_origin(self.current_render).y() + self._slot_height(self.current_render)
        if SHOW_CONTEXT_LINES and self.next_render is not None:
            bottom += CONTEXT_MARGIN + self.next_render.content_h
        return bottom + SUB_MARGIN

    # ---- particles
    def make_particles(self, render):
        if render is None:
            return None
        image, dpr, pad = render.fill_img, render.dpr, render.pad
        cell = max(1, round(TILE * dpr))
        h, w = image.height(), image.width()
        raw = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())
        alpha = np.pad(raw[:, 3:w * 4:4], ((0, -h % cell), (0, -w % cell)))
        counts = (alpha.reshape(alpha.shape[0] // cell, cell, -1, cell) > 48).sum(axis=(1, 3))
        rows, cols = np.nonzero(counts)
        if len(rows) == 0:
            return None
        n = len(rows)
        rng = np.random.default_rng()
        x = (cols + 0.5) * cell / dpr - pad
        y = (rows + 0.5) * cell / dpr - pad
        dx = x - render.content_w / 2.0
        dy = y - render.content_h / 2.0
        length = np.hypot(dx, dy) + 1e-6
        dist = length / (math.hypot(render.content_w, render.content_h) / 2.0 + 1e-6)
        ux = dx / length + rng.uniform(-0.5, 0.5, n)
        uy = dy / length + rng.uniform(-0.5, 0.5, n)
        norm = (np.hypot(ux, uy) + 1e-6) / (18.0 + dist * 118.0)
        threshold = (1.0 - dist) * 0.5 + rng.random(n) * 0.8
        grain = rng.uniform(0.7, 1.0, n)
        dot = TILE * (0.55 + 0.42 * counts[rows, cols] / (cell ** 2)) * (0.85 + 0.25 * grain)
        return (x - dot / 2.0, y - dot / 2.0, dot, threshold * 0.45,
                0.88 + threshold * 0.12, ux / norm, uy / norm, grain)

    def draw_particles(self, p, progress, render, content_origin):
        if self.particles is None:
            return
        x, y, dot, start, end, tx, ty, grain = self.particles
        if self.phase == "out":
            t = progress * progress * (3.0 - 2.0 * progress)
            local = np.clip((t - start) * 1.818, 0.0, 1.0)
            alpha = TEXT_OPACITY * min(1.0, progress / 0.25) * (1.0 - local) ** 2 * grain
            drift = local ** 2
        else:
            drift = np.clip(1.0 - progress / end, 0.0, 1.0) ** 3
            fade = 1.0 - min(1.0, max(0.0, (progress - 0.875) / 0.125))
            alpha = TEXT_OPACITY * fade * (0.3 + 0.7 * progress) * grain
        lift = 0.0
        if self._active_karaoke(render):
            bright, lift = self._particle_karaoke(
                render, x + dot / 2.0, y + dot / 2.0, self.current_position_us())
            alpha = alpha * bright
        px = content_origin.x() + x + tx * drift
        py = content_origin.y() + y + ty * drift + lift
        p.setOpacity(1.0)
        keys = np.rint(alpha * 24).astype(int)
        p.setPen(Qt.NoPen)
        for key in np.unique(keys[keys > 0]):
            m = keys == key
            p.setBrush(_text_color(int(255 * min(1.0, key / 24.0))))
            p.drawRects([QRectF(a_, b_, s_, s_) for a_, b_, s_ in
                         zip(px[m].tolist(), py[m].tolist(), dot[m].tolist())])

    # ---- non-drum transitions
    def apply(self, text, words=None):
        self.shown = text
        self.shown_words = list(words) if words else []
        if text == self.pre_text and self.pre_render is not None:
            self.current_render = self.pre_render
            if self.shown_words and not self.current_render.word_spans:
                self.current_render = self.render_text(text, self.shown_words, with_blur=True, with_words=True)
        else:
            self.current_render = self.render_text(text, self.shown_words, with_blur=True, with_words=True)
        self.particles = None

    def begin(self, phase):
        if self.effect and self.current_render is not None:
            if phase == "in" and self.pre_particles is not None and self.pre_text == self.pending:
                self.particles = self.pre_particles
            else:
                self.particles = self.make_particles(self.current_render)
        if self.stroke and phase == "in":
            self.stroke_path, self.stroke_len, self.stroke_contours = self.make_stroke_path(self.shown)
            if self.stroke_path is None:
                self.stroke = False
        self.pre_text = self.pre_words = self.pre_render = self.pre_particles = None
        if self.blur_in and phase == "in":
            self.blur_words = self._make_blur_words(self.current_render)
        self.phase, self.started = phase, time.monotonic()
        if self.blur_in and self.blur_old is not None:
            # restart the old line's clock after the word images are built
            self.blur_old = self.blur_old[:3] + (self.started,)
            self.started += BLUR_OUT_MS * 0.5 / 1000.0
        if self.stroke and phase == "in":
            self.stroke_started = (
                self.fade_started + STROKE_OVERLAP_AT * self.fade_dur
                if self.fade_render is not None else self.started
            )
            self.stroke_eased = 0.0
            self.opacity = 0.0
            self.stroke_dur_ms = self._fit_stroke_duration()
        self.start_opacity = self.opacity
        self.anim.start()

    def show_line(self, text, target, words=None):
        words = list(words) if words else []
        if text == self.pending and target == self.target:
            if words and self.current_render is not None and text == self.shown and self.current_render.words_key != tuple((w.get("start_us"), w.get("text")) for w in words):
                self.shown_words = self.pending_words = words
                self.current_render = self.render_text(text, words, with_blur=True, with_words=True)
                self.anim.start()
            return
        swap = text != self.shown
        self.pending, self.pending_words, self.target = text, words, target
        self.particles = None
        self.effect = TRANSITION_EFFECT == "disintegrate" and swap and target == TEXT_OPACITY
        self.stroke_hold = False
        self.stroke = TRANSITION_EFFECT == "stroke" and swap and target == TEXT_OPACITY and bool(text)
        self.flow = TRANSITION_EFFECT == "flow" and swap and target == TEXT_OPACITY
        self.blur_in = TRANSITION_EFFECT == "blur" and swap and target == TEXT_OPACITY and bool(text)
        if swap and target == TEXT_OPACITY:
            now_us = self.current_position_us() or 0
            if self.line_start_us and now_us > self.line_start_us:
                self.last_interval_us = now_us - self.line_start_us
            self.line_start_us = now_us

        if self._use_drum():
            self.apply(text, words)
            self.opacity = target
            self.phase = "idle"
            return

        if self.flow and self.shown and self.opacity > 0:
            self.prev_line_render = self.current_render
            self.flow_out_started = time.monotonic()
            self.flow_out_from = self.flow_out_opacity = self.opacity
            self.apply(text, words)
            self.opacity = 0.0
            self.begin("in")
        elif self.stroke and self.shown and self.opacity > 0:
            self.fade_render, self.fade_from = self.current_render, self.opacity
            self.fade_opacity = self.opacity
            self.fade_started = time.monotonic()
            self.fade_dur = STROKE_OUT_MS / 1000.0
            self.apply(text, words)
            self.begin("in")
        elif self.blur_in:
            self.blur_old = None
            old = self.current_render
            if self.shown and self.opacity > 0 and old is not None:
                self.blur_old = (old, self._make_blur_words(old), self.opacity, time.monotonic())
            self.apply(text, words)
            self.opacity = 0.0
            self.begin("in")
        elif swap and self.shown and self.opacity > 0:
            self.begin("out")
        else:
            if swap:
                self.apply(text, words)
            self.begin("in")

    def duration(self):
        if self.phase == "out":
            return (OUT_MS if self.effect else FADE_OUT_MS) / 1000.0
        if self.stroke:
            return self.stroke_dur_ms / 1000.0
        if self.blur_in:
            return BLUR_MS / 1000.0
        if self.flow:
            return FLOW_MS / 1000.0
        return (IN_MS if self.effect else FADE_IN_MS) / 1000.0

    def progress(self):
        dur = self.duration()
        return 1.0 if dur <= 0 else _clamp((time.monotonic() - self.started) / dur, 0.0, 1.0)

    def _active_karaoke(self, render=None):
        r = self.current_render if render is None else render
        return (
            KARAOKE_ENABLED
            and r is not None
            and bool(r.word_spans)
            and self.current_position_us() is not None
        )

    # ---- tick
    def tick(self):
        if self._hidden_no_lyrics():
            self.anim.stop()
            return
        now = time.monotonic()
        dt = max(0.0, min(0.1, now - self.eq_last_t))
        self.eq_last_t = now

        # Smooth album accent color glide
        acc_diff = sum(abs(self.accent_target[i] - self.accent_rgb[i]) for i in range(3))
        acc_moving = acc_diff > 0.6
        if acc_moving:
            k = min(1.0, dt * 4.5)
            self.accent_rgb = tuple(
                self.accent_rgb[i] + (self.accent_target[i] - self.accent_rgb[i]) * k
                for i in range(3)
            )
        else:
            self.accent_rgb = tuple(float(c) for c in self.accent_target)

        # Ambient mesh drift & EQ phase
        if self.pos_playing:
            self.mesh_phase += dt * 0.42
            if SHOW_EQ and self.target > GHOST_OPACITY:
                self.eq_phase += dt * 4.8

        # Update 5-line scroll-drum physics
        drum_moving = False
        if self.drum_slots:
            for key, ds in list(self.drum_slots.items()):
                elapsed = now - ds.move_started - ds.move_delay
                if elapsed <= 0.0:
                    drum_moving = True
                    continue
                t = _clamp(elapsed / max(0.05, ds.move_dur), 0.0, 1.0)
                k = _ease_out_quint(t)
                ds.y = _lerp(ds.y_from, ds.y_goal, k)
                ds.scale = _lerp(ds.scale_from, ds.scale_goal, k)
                ds.opacity = _lerp(ds.op_from, ds.op_goal, k)
                ds.blur = _lerp(ds.blur_from, ds.blur_goal, k)
                if t < 1.0:
                    drum_moving = True
                elif ds.exiting:
                    del self.drum_slots[key]
        self.drum_animating = drum_moving

        # Countdown dots smoothing
        dots_on, dots_prog = self._countdown_state()
        self.dots_progress = dots_prog
        if dots_on:
            self.dots_phase += dt * 3.4
        dots_goal = self.target if dots_on else 0.0
        self.dots_opacity += (dots_goal - self.dots_opacity) * 0.16
        if abs(dots_goal - self.dots_opacity) < 0.008:
            self.dots_opacity = dots_goal
        dots_moving = (dots_goal != self.dots_opacity) or dots_on

        # Non-drum transitions
        if self.prev_line_render is not None:
            ft = (now - self.flow_out_started) / max(0.05, (FLOW_MS * 0.72) / 1000.0)
            if ft >= 1.0:
                self.prev_line_render = None
                self.flow_out_opacity = 0.0
            else:
                self.flow_out_opacity = self.flow_out_from * (1.0 - _ease_in_out_cubic(ft))

        if self.fade_render is not None:
            ft = (now - self.fade_started) / self.fade_dur if self.fade_dur > 0 else 1.0
            if ft >= 1.0:
                self.fade_render = None
                self.fade_opacity = 0.0
            else:
                self.fade_opacity = self.fade_from * max(0.0, 1.0 - ft)

        if self.stroke_hold and self.phase == "in":
            ft = self._stroke_hold_t()
            self.opacity = self.target * (ft * ft * (3.0 - 2.0 * ft))
            if ft >= 1.0:
                self.opacity = self.target
                self.phase, self.particles, self.effect = "idle", None, False
                self.stroke_hold, self.stroke_path, self.stroke_contours = False, None, []
        elif self.stroke and self.phase == "in":
            self._smooth_stroke_duration()
            raw, eased = self._stroke_progress()
            self.stroke_eased = eased
            self.opacity = 0.0
            if raw >= 1.0:
                self.stroke = False
                self.stroke_hold = True
                self.stroke_delay_end = now + STROKE_DELAY_MS / 1000.0
        elif self.phase != "idle":
            prog = self.progress()
            if self.flow and self.phase == "in":
                self.opacity = self.start_opacity + (self.target - self.start_opacity) * _ease_out_quint(prog)
            else:
                goal = 0.0 if self.phase == "out" else self.target
                self.opacity = self.start_opacity + (goal - self.start_opacity) * _ease_in_out_cubic(prog)
            if prog >= 1.0:
                if self.phase == "out":
                    self.apply(self.pending, self.pending_words)
                    self.begin("in")
                else:
                    self.phase, self.particles, self.effect, self.flow = "idle", None, False, False
                    self.blur_in, self.blur_words, self.blur_old = False, None, None
            elif self.phase == "out" and self.effect and self.pending and prog >= 0.25 and self.pre_text != self.pending:
                self.pre_render = self.render_text(self.pending, self.pending_words, with_blur=False, with_words=True)
                self.pre_particles = self.make_particles(self.pre_render) if self.pre_render is not None else None
                self.pre_text = self.pending

        # Backing vocal slide
        if self.second_phase == "in":
            prog = _clamp((now - self.second_started) / max(0.05, SECOND_DURATION), 0.0, 1.0)
            t = _ease_out_cubic(prog)
            self.second_opacity = TEXT_OPACITY * 0.78 * t
            self.second_y = SECOND_SLIDE * (1.0 - t)
            if prog >= 1.0:
                if self.second_pending:
                    self.second_phase = "out"
                    self.second_started = now
                else:
                    self.second_phase = "idle"
        elif self.second_phase == "out":
            prog = _clamp((now - self.second_started) / max(0.05, SECOND_DURATION), 0.0, 1.0)
            t = _ease_in_cubic(prog)
            self.second_opacity = TEXT_OPACITY * 0.78 * (1.0 - t)
            self.second_y = SECOND_SLIDE * t
            if prog >= 1.0:
                if self.second_pending:
                    self.second_text = self.second_pending
                    self.second_pending = ""
                    self.second_render = self.render_second(self.second_text)
                    self.second_phase = "in"
                    self.second_started = now
                    self.second_opacity = 0.0
                    self.second_y = SECOND_SLIDE
                else:
                    self.second_render = None
                    self.second_text = ""
                    self.second_opacity = self.second_y = 0.0
                    self.second_phase = "idle"

        # Context opacity (non-drum mode)
        hide_prev = bool(self.second_text) or self.second_opacity > 0.02
        live_main = bool(self.shown or self.pending)
        lb = 0.12 if COLOR_MODE == "light" else 0.0
        pg = self.target * min(0.65, PREV_OPACITY + lb) if (SHOW_CONTEXT_LINES and self.prev_render and live_main and not hide_prev) else 0.0
        ng = self.target * min(0.70, NEXT_OPACITY + lb) if (SHOW_CONTEXT_LINES and self.next_render and live_main) else 0.0
        self.prev_opacity += (pg - self.prev_opacity) * 0.16
        self.next_opacity += (ng - self.next_opacity) * 0.16
        if abs(pg - self.prev_opacity) < 0.005:
            self.prev_opacity = pg
        if abs(ng - self.next_opacity) < 0.005:
            self.next_opacity = ng
        ctx_moving = (pg != self.prev_opacity) or (ng != self.next_opacity)

        # Credit line glide
        moving = self._step_credit()
        live_credit = any(self.credit) and (live_main or self.pos_playing or dots_on)
        sub_goal = self.target * SUB_OPACITY if live_credit else 0.0
        if self.target == GHOST_OPACITY and live_credit:
            sub_goal = max(GHOST_OPACITY, self.target * SUB_OPACITY)
        self.sub_opacity += (sub_goal - self.sub_opacity) * 0.22
        if abs(sub_goal - self.sub_opacity) < 0.005:
            self.sub_opacity = sub_goal

        needs_continuous = self.pos_playing and (
            self._active_karaoke()
            or dots_on
            or ((SHOW_EQ or (SHOW_PROGRESS and self.track_duration_us > 0) or AMBIENT_MESH) and live_credit)
        )
        if (
            self.phase == "idle"
            and self.second_phase == "idle"
            and not drum_moving
            and not dots_moving
            and self.prev_line_render is None
            and self.fade_render is None
            and not moving
            and not ctx_moving
            and not acc_moving
            and abs(sub_goal - self.sub_opacity) < 0.005
            and not needs_continuous
        ):
            self.anim.stop()
        else:
            fast = (
                self.phase != "idle"
                or self.second_phase != "idle"
                or drum_moving
                or dots_moving
                or self.prev_line_render is not None
                or self.fade_render is not None
                or moving
                or ctx_moving
                or acc_moving
                or self._active_karaoke()
            )
            want_ms = 16 if fast else 50
            if self.anim.interval() != want_ms:
                self.anim.setInterval(want_ms)

        self.update()

    def _step_credit(self):
        if not SHOW_CREDIT_LINE or not any(self.credit):
            return False
        goal = (self._credit_goal_y(), self._credit_size())
        now = time.monotonic()
        if self.credit_pos is None or self.sub_opacity <= 0.01 or CREDIT_MOVE_MS <= 0:
            self.credit_pos = self.credit_from = self.credit_goal = goal
            return False
        if goal != self.credit_goal:
            self.credit_from, self.credit_goal, self.credit_move_started = self.credit_pos, goal, now
        t = _clamp((now - self.credit_move_started) / (CREDIT_MOVE_MS / 1000.0), 0.0, 1.0)
        k = _ease_out_cubic(t)
        self.credit_pos = tuple(_lerp(a, b, k) for a, b in zip(self.credit_from, self.credit_goal))
        return self.credit_pos != self.credit_goal and t < 1.0

    # ---- poll handler
    def on_poll(self, d):
        was_hidden = self._hidden_no_lyrics()
        self.has_lyrics = bool(d.get("has_lyrics"))
        new_pos = d["position"] or 0
        old_pos = self.current_position_us()
        if old_pos is not None and self.pos_playing and d["playing"] and d.get("track_key") == self.track_key:
            if abs(new_pos - old_pos) < 250_000:  # small drift: ease, don't jump
                new_pos = old_pos + int((new_pos - old_pos) * 0.2)
        self.pos_base_us = new_pos
        self.pos_started = time.monotonic()
        self.pos_playing = bool(d["playing"])
        self.track_duration_us = int(d.get("duration") or 0)
        self.current_idx = int(d.get("current_idx", -1))
        self.current_start_us = int(d.get("current_start") or 0)
        self.current_end_est_us = int(d.get("current_end_est") or 0)
        self.line_end_us = int(d.get("line_end") or 0)
        self.next_start_us = int(d.get("next_start") or 0)
        new_track = d.get("track_key")
        track_changed = new_track != self.track_key

        if self._hidden_no_lyrics():
            if not was_hidden:
                self._clear_display()
            return
        if was_hidden:
            self._clear_display()

        # Album art & palette
        art_hash, cover_b64 = d.get("art_hash"), d.get("cover_b64")
        if art_hash and cover_b64 and art_hash != self.art_hash:
            try:
                self.art_raw = base64.b64decode(cover_b64)
                self.art_hash = art_hash
                self.art_img = None
            except Exception:
                pass
        elif not art_hash and track_changed:
            self.art_hash = self.art_raw = self.art_img = None

        if ACCENT_MODE == "album":
            acc = d.get("accent_rgb")
            if acc and len(acc) == 3:
                self.accent_target = (int(acc[0]), int(acc[1]), int(acc[2]))
            else:
                self.accent_target = _default_accent()
            pal = d.get("palette_rgb") or []
            if pal:
                self.palette_rgb = [tuple(int(c) for c in col) for col in pal[:3]]
            else:
                a = self.accent_target
                self.palette_rgb = [a, _mix_rgb(a, (120, 140, 255), 0.45), _mix_rgb(a, (255, 160, 210), 0.35)]
        else:
            self.accent_target = _default_accent()
            a = self.accent_target
            self.palette_rgb = [a, _mix_rgb(a, (200, 210, 255), 0.45), _mix_rgb(a, (255, 255, 255), 0.30)]

        if track_changed:
            self.track_key = new_track
            self.drum_slots.clear()
            self.drum_window_keys = [None] * 5
            self.second_text = self.second_pending = ""
            self.second_render = None
            self.second_opacity = 0.0
            self.second_phase = "idle"

        # Context lines & 5-line window
        new_prev = d.get("prev") or ""
        new_next = d.get("next") or ""
        self.next_words = d.get("next_words") or []
        self.lines_window = d.get("lines_window")

        if new_prev != self.prev_text:
            self.prev_text = new_prev
            self.prev_render = self.render_aux(new_prev) if (SHOW_CONTEXT_LINES and new_prev) else None
            self.anim.start()
        if new_next != self.next_text:
            self.next_text = new_next
            self.next_render = self.render_aux(new_next) if (SHOW_CONTEXT_LINES and new_next) else None
            self.anim.start()

        words = d.get("words") or []
        state_key = (d["text"], d["ghost"])
        if state_key != self.last:
            self.last = state_key
            if d["ghost"]:
                self.show_line(self.pending, GHOST_OPACITY, words=self.pending_words)
            else:
                self.show_line(d["text"], TEXT_OPACITY, words=words)
        elif not d["ghost"] and d["text"] != self.pending:
            # fire_next() switched early, so the server still reports the old line.
            # Only go back if playback was really rewound out of that early window.
            if new_pos < self.next_start_us - (self._lead_ms(nominal=True) + 250) * 1000:
                self.show_line(d["text"], TEXT_OPACITY, words=words)
        elif (not d["ghost"] and words and self.current_render is not None
              and self.current_render.words_key != tuple((w.get("start_us"), w.get("text")) for w in words)):
            self.show_line(d["text"], TEXT_OPACITY, words=words)

        if self._use_drum():
            self._sync_drum(self.lines_window, instant=track_changed and not self.drum_slots)

        if d["credit"] != self.credit:
            self.credit = d["credit"]
            self.anim.start()

        # Backing vocal
        new_second = d.get("second") or ""
        if new_second != self.second_text:
            if new_second:
                if self.second_phase == "idle":
                    if self.second_text:
                        self.second_pending = new_second
                        self.second_phase = "out"
                        self.second_started = time.monotonic()
                    else:
                        self.second_text = new_second
                        self.second_render = self.render_second(new_second)
                        self.second_phase = "in"
                        self.second_started = time.monotonic()
                        self.second_opacity = 0.0
                        self.second_y = SECOND_SLIDE
                else:
                    self.second_pending = new_second
                self.anim.start()
            else:
                if self.second_phase == "idle" and self.second_text:
                    self.second_phase = "out"
                    self.second_started = time.monotonic()
                    self.anim.start()
                elif self.second_phase == "in":
                    self.second_render = None
                    self.second_text = self.second_pending = ""
                    self.second_opacity = self.second_y = 0.0
                    self.second_phase = "idle"
                    self.anim.start()
                elif self.second_phase == "out":
                    self.second_pending = ""

        if self.pos_playing:
            self.anim.start()

        self.next_timer.stop()
        if d["playing"] and self.next_text and self.next_text != self.pending and self.next_start_us:
            pos = self.current_position_us()
            if pos is not None:
                delay = (self.next_start_us - pos) / 1000.0 - self._lead_ms()
                if -700 < delay < 60_000:
                    self.next_timer.start(max(0, int(delay)))

    # ---- ambient mesh backdrop
    def _draw_ambient_mesh(self, p):
        if not AMBIENT_MESH or MESH_STRENGTH <= 0.005:
            return
        if self.sub_opacity <= 0.01 and not self.pos_playing:
            return
        band_w = self.band()
        cx = self.anchor_x() + band_w * 0.5
        cy = self._drum_hero_center_y() if self._use_drum() else self.height() * 0.5 + Y_OFFSET
        is_light = COLOR_MODE == "light"
        base_op = MESH_STRENGTH * (0.48 if is_light else 1.0) * max(0.3, min(1.0, self.target / max(0.01, TEXT_OPACITY)))
        if self.sub_opacity <= 0.02 and not (self.shown or self.pending):
            return
        p.save()
        p.setPen(Qt.NoPen)
        pal = self.palette_rgb if self.palette_rgb else [self._effective_accent()]
        # 3 completely edge-less drifting atmospheric blooms
        specs = [
            (0, -band_w * 0.18, -75.0, max(260.0, band_w * 0.85), 0.72, 0.0),
            (1, band_w * 0.20, 48.0, max(240.0, band_w * 0.76), 0.60, 2.1),
            (2, 0.0, 12.0, max(280.0, band_w * 0.90), 0.42, 4.2),
        ]
        for pi, ox, oy, rad, wmul, phase0 in specs:
            col = pal[pi % len(pal)]
            mx = cx + ox + math.sin(self.mesh_phase + phase0) * 24.0
            my = cy + oy + math.cos(self.mesh_phase * 0.85 + phase0) * 18.0
            a0 = int(_clamp(255 * base_op * wmul, 0, 255))
            rg = QRadialGradient(QPointF(mx, my), rad)
            rg.setColorAt(0.0, QColor(col[0], col[1], col[2], a0))
            rg.setColorAt(0.45, QColor(col[0], col[1], col[2], int(a0 * 0.42)))
            rg.setColorAt(1.0, QColor(col[0], col[1], col[2], 0))
            p.setBrush(rg)
            p.drawEllipse(QPointF(mx, my), rad, rad)
        p.restore()

    # ---- karaoke rendering (with per-word micro-lift!)
    def _compute_line_sweeps(self, render, pos_us):
        sweeps = {}
        for sp in render.word_spans:
            li = sp["line"]
            if pos_us >= sp["end_us"]:
                sweeps[li] = max(sweeps.get(li, -1e9), sp["x1"])
            elif pos_us <= sp["start_us"]:
                if li not in sweeps:
                    sweeps[li] = sp["x0"]
            else:
                t = _clamp((pos_us - sp["start_us"]) / max(1.0, float(sp["end_us"] - sp["start_us"])), 0.0, 1.0)
                sweeps[li] = _lerp(sp["x0"], sp["x1"], t)
        return sweeps

    def _apply_sweep_mask(self, src_img, render, sweeps, dim_alpha_frac):
        out = src_img.copy()
        kp = QPainter(out)
        kp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        pad = render.pad
        feather = KARAOKE_FEATHER * (render.size / 46.0)
        dim_a = int(round(255 * _clamp(dim_alpha_frac, 0.0, 1.0)))
        full_col = QColor(255, 255, 255, 255)
        dim_col = QColor(255, 255, 255, dim_a)
        w_log = out.width() / render.dpr
        for li, meta in enumerate(render.line_meta):
            lx, lr, _by, y0, y1, _lw = meta
            meta_all = render.line_meta
            band_y0 = pad + (y0 + meta_all[li - 1][4]) / 2 if li > 0 else 0.0
            band_y1 = (pad + (y1 + meta_all[li + 1][3]) / 2 if li < len(meta_all) - 1
                       else out.height() / render.dpr)
            sx = sweeps.get(li)
            if sx is not None:
                done = _clamp((sx - lx) / max(1.0, lr - lx), 0.0, 1.0)
                sx = lx - feather * 0.5 + (lr - lx + feather) * done
            if sx is None:
                kp.fillRect(QRectF(0, band_y0, w_log, band_y1 - band_y0), dim_col)
            elif sx >= lr + feather * 0.5:
                kp.fillRect(QRectF(0, band_y0, w_log, band_y1 - band_y0), full_col)
            elif sx <= lx - feather * 0.5:
                kp.fillRect(QRectF(0, band_y0, w_log, band_y1 - band_y0), dim_col)
            else:
                grad = QLinearGradient(pad + sx - feather * 0.5, 0, pad + sx + feather * 0.5, 0)
                grad.setColorAt(0.0, full_col)
                grad.setColorAt(1.0, dim_col)
                kp.fillRect(QRectF(0, band_y0, w_log, band_y1 - band_y0), grad)
        kp.end()
        return out

    def _draw_word_lift_karaoke(self, p, render, content_origin, opacity, pos_us,
                                reveal=1.0, shadow_k=1.0, glow_k=1.0, fill=True):
        """Apple Music signature per-word micro-lift + feathered fill + held-note glow."""
        glow_rgb = self._glow_rgb()
        feather = min(22.0, KARAOKE_FEATHER * 0.65)
        for wp in render.word_patches:
            if pos_us <= wp.start_us:
                state = "future"
                t = 0.0
                lift_y = 0.0
                glow_mul = 0.0
            elif pos_us >= wp.end_us:
                state = "past"
                t = 1.0
                # Graceful settle right after word finishes
                lift_y = 0.0
                glow_mul = 0.62
            else:
                state = "active"
                t = _clamp((pos_us - wp.start_us) / max(1.0, float(wp.end_us - wp.start_us)), 0.0, 1.0)
                # Silky buoyancy curve: rises smoothly, floats longer on held notes
                wave = math.sin(t * math.pi)
                lift_y = -KARAOKE_LIFT_PX * _lift_wave(t, wp.is_held)
                glow_mul = 0.72 + (0.48 if wp.is_held else 0.28) * wave

            wx = content_origin.x() + wp.x - wp.pad
            wy = content_origin.y() + wp.y - wp.pad

            if wp.shadow_img is not None:
                k = 0.65 * reveal if state == "future" else reveal + (1.0 - reveal) * t
                p.setOpacity(opacity * shadow_k * k)
                _blit_lifted(p, wx, wy, wp.shadow_img, lift_y)

            if state == "future":
                if fill and reveal > 0.0:
                    p.setOpacity(opacity * KARAOKE_DIM_OPACITY * reveal)
                    _blit_lifted(p, wx, wy, wp.fill_img, lift_y)
            elif state == "past":
                if KARAOKE_WORD_GLOW and GLOW_ENABLED:
                    gl = wp.ensure_glow(glow_rgb)
                    if gl is not None:
                        p.setOpacity(opacity * glow_mul * glow_k)
                        _blit_lifted(p, wx, wy, gl, lift_y)
                if fill:
                    p.setOpacity(opacity)
                    _blit_lifted(p, wx, wy, wp.fill_img, lift_y)
            else:
                sx = wp.pad - feather * 0.5 + (wp.w + feather) * t
                gl = wp.ensure_glow(glow_rgb) if (KARAOKE_WORD_GLOW and GLOW_ENABLED) else None
                sig = (round(sx, 1), COLOR_MODE, wp.glow_rgb, round(reveal, 2))
                if wp.sweep_img is None or wp.sweep_sig != sig:
                    wlog = wp.fill_img.width() / wp.dpr
                    hlog = wp.fill_img.height() / wp.dpr
                    dim_col = QColor(255, 255, 255, int(round(255 * KARAOKE_DIM_OPACITY * reveal)))
                    grad = QLinearGradient(sx - feather * 0.5, 0, sx + feather * 0.5, 0)
                    grad.setColorAt(0.0, QColor(255, 255, 255, 255))
                    grad.setColorAt(1.0, dim_col)
                    sw = wp.fill_img.copy()
                    kp = QPainter(sw)
                    kp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                    kp.fillRect(QRectF(0, 0, wlog, hlog), grad)
                    kp.end()
                    wp.sweep_img = sw
                    if gl is not None:
                        grad_g = QLinearGradient(sx - feather * 0.5, 0, sx + feather * 0.5, 0)
                        grad_g.setColorAt(0.0, QColor(255, 255, 255, 255))
                        grad_g.setColorAt(1.0, QColor(255, 255, 255, 0))
                        sg = gl.copy()
                        gp = QPainter(sg)
                        gp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                        gp.fillRect(QRectF(0, 0, wlog, hlog), grad_g)
                        gp.end()
                        wp.sweep_glow_img = sg
                    else:
                        wp.sweep_glow_img = None
                    wp.sweep_sig = sig
                if wp.sweep_glow_img is not None:
                    p.setOpacity(opacity * glow_mul * glow_k)
                    _blit_lifted(p, wx, wy, wp.sweep_glow_img, lift_y)
                if fill:
                    p.setOpacity(opacity)
                    _blit_lifted(p, wx, wy, wp.sweep_img, lift_y)

    def _draw_karaoke_render(self, p, render, content_origin, opacity, pos_us,
                             reveal=1.0, shadow_k=1.0, glow_k=1.0, fill=True):
        """The live karaoke state of a line. reveal fades in the not-yet-sung part."""
        if KARAOKE_WORD_LIFT and render.word_patches:
            self._draw_word_lift_karaoke(p, render, content_origin, opacity, pos_us,
                                         reveal, shadow_k, glow_k, fill)
            return
        pad = render.pad
        draw_pt = QPointF(content_origin.x() - pad, content_origin.y() - pad)
        sweeps = self._compute_line_sweeps(render, pos_us)
        glow_img = render.ensure_glow(self._glow_rgb())
        if render.shadow_img is not None:
            shadow = (render.shadow_img if reveal >= 1.0
                      else self._apply_sweep_mask(render.shadow_img, render, sweeps, reveal))
            p.setOpacity(opacity * shadow_k)
            p.drawImage(draw_pt, shadow)
        sig = (
            tuple((li, round(sweeps.get(li, -9999.0), 1)) for li in range(len(render.lines))),
            COLOR_MODE, render.glow_rgb, round(reveal, 2),
        )
        if render.karaoke_img is None or render.karaoke_sig != sig:
            render.karaoke_img = self._apply_sweep_mask(
                render.fill_img, render, sweeps, KARAOKE_DIM_OPACITY * reveal)
            render.karaoke_glow_img = (
                self._apply_sweep_mask(glow_img, render, sweeps, 0.0)
                if (glow_img is not None and KARAOKE_WORD_GLOW) else None
            )
            render.karaoke_sig = sig
        if render.karaoke_glow_img is not None:
            p.setOpacity(opacity * 0.78 * glow_k)
            p.drawImage(draw_pt, render.karaoke_glow_img)
        elif glow_img is not None:
            if reveal < 1.0:
                glow_img = self._apply_sweep_mask(glow_img, render, sweeps, reveal)
            p.setOpacity(opacity * 0.42 * glow_k)
            p.drawImage(draw_pt, glow_img)
        if fill:
            p.setOpacity(opacity)
            p.drawImage(draw_pt, render.karaoke_img)

    # ---- live karaoke state for transitions that draw their own pixels
    def _sweep_edges(self, render, pos_us):
        """[(line, x0, x1, edge, feather, lift)] in content coordinates."""
        if KARAOKE_WORD_LIFT and render.word_patches:
            feather = min(22.0, KARAOKE_FEATHER * 0.65)
            out = []
            for wp in render.word_patches:
                t = _clamp((pos_us - wp.start_us) / max(1.0, float(wp.end_us - wp.start_us)), 0.0, 1.0)
                lift = -KARAOKE_LIFT_PX * _lift_wave(t, wp.is_held) if 0.0 < t < 1.0 else 0.0
                out.append((wp.line, wp.x, wp.x + wp.w, wp.x - feather * 0.5 + (wp.w + feather) * t,
                            feather, lift))
            return out
        feather = KARAOKE_FEATHER * (render.size / 46.0)
        sweeps = self._compute_line_sweeps(render, pos_us)
        out = []
        for li, (lx, lr, _by, _y0, _y1, _lw) in enumerate(render.line_meta):
            sx = sweeps.get(li)
            done = 0.0 if sx is None else _clamp((sx - lx) / max(1.0, lr - lx), 0.0, 1.0)
            out.append((li, lx, lr, lx - feather * 0.5 + (lr - lx + feather) * done, feather, 0.0))
        return out

    def _particle_karaoke(self, render, cx, cy, pos_us):
        """Per-particle brightness and lift matching the line's karaoke state."""
        bright = np.full(cx.shape, KARAOKE_DIM_OPACITY)
        lift = np.zeros(cx.shape)
        meta = render.line_meta
        for li, x0, x1, edge, feather, dy in self._sweep_edges(render, pos_us):
            top = (meta[li][3] + meta[li - 1][4]) / 2.0 if li > 0 else -1e9
            bottom = (meta[li][4] + meta[li + 1][3]) / 2.0 if li < len(meta) - 1 else 1e9
            m = (cy >= top) & (cy < bottom) & (cx >= x0 - 2.0) & (cx <= x1 + 2.0)
            sung = np.clip((edge + feather * 0.5 - cx[m]) / feather, 0.0, 1.0)
            bright[m] = KARAOKE_DIM_OPACITY + (1.0 - KARAOKE_DIM_OPACITY) * sung
            lift[m] = dy
        return bright, lift

    def _karaoke_unfinished(self, render, pos_us):
        return self._active_karaoke(render) and pos_us < max(sp["end_us"] for sp in render.word_spans)

    def _draw_layered_render(self, p, render, content_origin, opacity, glow_mul=1.0, scale=1.0, blur_amt=0.0,
                             follow=False):
        if render is None or opacity <= 0.004:
            return
        pad = render.pad
        live = lambda img: img
        pos_us = self.current_position_us() if follow else None
        if follow and self._karaoke_unfinished(render, pos_us):
            # a line leaving while its last word is still being sung keeps sweeping
            sweeps = self._compute_line_sweeps(render, pos_us)
            live = lambda img: self._apply_sweep_mask(img, render, sweeps, KARAOKE_DIM_OPACITY)
        p.save()
        if abs(scale - 1.0) > 1e-4:
            ax = content_origin.x() + {"left": 0.0, "center": render.content_w * 0.5, "right": render.content_w}[self.position]
            ay = content_origin.y() + render.content_h * 0.5
            p.translate(ax, ay)
            p.scale(scale, scale)
            p.translate(-ax, -ay)
        draw_pt = QPointF(content_origin.x() - pad, content_origin.y() - pad)
        if render.shadow_img is not None:
            p.setOpacity(opacity * (1.0 - blur_amt * 0.35))
            p.drawImage(draw_pt, render.shadow_img)
        if glow_mul > 0.01 and blur_amt < 0.35:
            glow_img = render.ensure_glow(self._glow_rgb())
            if glow_img is not None:
                p.setOpacity(opacity * glow_mul * (1.0 - blur_amt / 0.35))
                p.drawImage(draw_pt, live(glow_img))
        # Smooth optical depth-of-field crossfade between sharp -> soft -> far
        if CONTEXT_BLUR and blur_amt > 0.02 and render.soft_img is not None and render.far_img is not None:
            if blur_amt <= 0.5:
                t = blur_amt * 2.0
                p.setOpacity(opacity * (1.0 - t))
                p.drawImage(draw_pt, live(render.fill_img))
                p.setOpacity(opacity * t)
                p.drawImage(draw_pt, live(render.soft_img))
            else:
                t = _clamp((blur_amt - 0.5) * 2.0, 0.0, 1.0)
                p.setOpacity(opacity * (1.0 - t))
                p.drawImage(draw_pt, live(render.soft_img))
                p.setOpacity(opacity * t)
                p.drawImage(draw_pt, live(render.far_img))
        else:
            p.setOpacity(opacity)
            p.drawImage(draw_pt, live(render.fill_img))
        p.restore()

    def _draw_countdown_dots(self, p):
        if self.dots_opacity <= 0.008:
            return
        band = float(self.band())
        total_w = 54.0
        base_x = self.anchor_x() + self.align_x(total_w, band)
        if self._use_drum():
            cy = self._drum_hero_center_y()
        else:
            cy = self.content_origin(self.current_render).y() + self._slot_height(self.current_render) * 0.5
        acc = self._glow_rgb() if COLOR_MODE != "light" else self._effective_accent()
        p.setOpacity(1.0)
        op = self.dots_opacity
        prog = self.dots_progress

        p.save()
        p.setPen(Qt.NoPen)
        for i in range(3):
            # Each dot fills smoothly over its third of the instrumental gap
            local = _clamp((prog - i / 3.0) * 3.0, 0.0, 1.0)
            breathe = 0.08 * math.sin(self.dots_phase + i * 0.9)
            r = 5.0 + 1.5 * local + breathe * 4.0
            cx = base_x + 9.0 + i * 18.0
            alpha = 0.24 + 0.72 * local
            if GLOW_ENABLED and local > 0.1 and COLOR_MODE != "light":
                rg = QRadialGradient(QPointF(cx, cy), r * 2.8)
                rg.setColorAt(0.0, QColor(acc[0], acc[1], acc[2], int(125 * local * op)))
                rg.setColorAt(1.0, QColor(acc[0], acc[1], acc[2], 0))
                p.setBrush(rg)
                p.drawEllipse(QPointF(cx, cy), r * 2.8, r * 2.8)
            col = _mix_rgb(TEXT_RGB, acc, 0.25 * local) if COLOR_MODE != "light" else TEXT_RGB
            p.setBrush(QColor(col[0], col[1], col[2], int(255 * alpha * op)))
            p.drawEllipse(QPointF(cx, cy), r, r)
        p.restore()

    # ---- credit lockup (glass pill + art + stacked title/artist + timestamps + EQ + progress)
    def _credit_size(self):
        shown_text = self.shown or self.pending
        lyric_size = self.current_render.size if (self.current_render is not None and shown_text == self.current_render.text) else int(self.style_()["base"])
        return max(12, min(16, round(lyric_size * SUB_FRACTION)))

    def _ensure_art_img(self, size_px):
        if not SHOW_ALBUM_ART or not self.art_raw:
            return None
        dpr = self.devicePixelRatioF()
        key = (round(size_px, 1), round(dpr, 2))
        if self.art_img is None or self.art_img_size != key:
            self.art_img = _rounded_art_image(self.art_raw, size_px, dpr)
            self.art_img_size = key
        return self.art_img

    def draw_credit(self, p, top):
        if not SHOW_CREDIT_LINE or not any(self.credit):
            return
        p.setOpacity(1.0)
        title, artist = self.credit
        base_sz = self.credit_pos[1] if self.credit_pos else self._credit_size()
        title_sz = max(12.0, min(15.5, base_sz))
        artist_sz = max(10.5, title_sz - 2.0)

        f_title = font(title_sz, QFont.Weight.DemiBold, letter_spacing=-0.01)
        f_artist = font(artist_sz, QFont.Weight.Medium, letter_spacing=0.01)
        f_time = font(9.5, QFont.Weight.Medium, letter_spacing=0.02)
        fm_t, fm_a, fm_tm = QFontMetricsF(f_title), QFontMetricsF(f_artist), QFontMetricsF(f_time)

        art_sz = 34.0 if (SHOW_ALBUM_ART and self.art_raw) else 0.0
        art_img = self._ensure_art_img(art_sz) if art_sz > 0 else None
        has_art = art_img is not None
        if not has_art:
            art_sz = 0.0

        has_eq = SHOW_EQ
        eq_w = 18.0 if has_eq else 0.0
        has_prog = SHOW_PROGRESS and self.track_duration_us > 0
        has_ts = SHOW_TIMESTAMPS and has_prog
        pad_x = 13.0 if CREDIT_GLASS else 0.0
        pad_top = 8.5 if CREDIT_GLASS else 2.0
        prog_h = 1.8 if has_prog else 0.0
        pad_bot = ((18.5 if has_ts else 12.5) if has_prog else 8.5) if CREDIT_GLASS else ((15.0 if has_ts else 9.0) if has_prog else 2.0)

        band = float(self.band())
        gap_art = 11.0 if has_art else 0.0
        gap_eq = 14.0 if has_eq else 0.0
        max_text_w = max(80.0, band - pad_x * 2.0 - art_sz - gap_art - eq_w - gap_eq)
        t_str = fm_t.elidedText(title, Qt.ElideRight, max_text_w) if title else ""
        a_str = fm_a.elidedText(artist, Qt.ElideRight, max_text_w) if artist else ""
        text_w = max(fm_t.horizontalAdvance(t_str) if t_str else 0.0, fm_a.horizontalAdvance(a_str) if a_str else 0.0)
        pill_w = min(band, pad_x * 2.0 + art_sz + gap_art + text_w + gap_eq + eq_w)
        if has_prog:
            pill_w = max(pill_w, min(band, 250.0))
        text_block_h = (fm_t.height() if t_str else 0.0) + (fm_a.height() - 2.0 if a_str else 0.0)
        inner_h = max(art_sz, text_block_h, 24.0)
        extra = 1.5 if CREDIT_GLASS else 0.0  # extra space above and below
        pad_top += extra
        pad_bot += extra
        ts_margin = 8.0 if (CREDIT_GLASS and has_ts) else 0.0  # space under the times
        pill_h = pad_top + inner_h + pad_bot + ts_margin

        px = self.anchor_x() + self.align_x(pill_w, band)
        py = top
        acc = self._effective_accent()
        op = self.sub_opacity
        is_light = COLOR_MODE == "light"

        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)

        if CREDIT_GLASS:
            radius = 15.0
            rect = QRectF(px, py, pill_w, pill_h)
            if SHADOW_ENABLED:
                p.setPen(Qt.NoPen)
                base_a = 14 if is_light else 36
                for spread, dy_s, mul in ((5.0, 5.5, 0.55), (2.2, 3.0, 0.75), (0.5, 1.5, 0.9)):
                    p.setBrush(QColor(0, 0, 0, int(base_a * mul * op)))
                    p.drawRoundedRect(
                        rect.adjusted(-spread * 0.5, dy_s - spread * 0.25, spread * 0.5, dy_s + spread * 0.35),
                        radius + spread * 0.4, radius + spread * 0.4,
                    )
            fill_grad = QLinearGradient(px, py, px, py + pill_h)
            if is_light:
                fill_grad.setColorAt(0.0, QColor(255, 255, 255, int(228 * op)))
                fill_grad.setColorAt(1.0, QColor(246, 248, 253, int(208 * op)))
            else:
                tint = _mix_rgb((14, 16, 22), acc, 0.14 if ACCENT_MODE == "album" else 0.0)
                fill_grad.setColorAt(0.0, QColor(tint[0] + 10, tint[1] + 10, tint[2] + 14, int(154 * op)))
                fill_grad.setColorAt(1.0, QColor(tint[0], tint[1], tint[2], int(124 * op)))
            p.setPen(Qt.NoPen)
            p.setBrush(fill_grad)
            p.drawRoundedRect(rect, radius, radius)

            rim_grad = QLinearGradient(px, py, px, py + pill_h)
            if is_light:
                rim_grad.setColorAt(0.0, QColor(255, 255, 255, int(205 * op)))
                rim_grad.setColorAt(1.0, QColor(0, 0, 0, int(28 * op)))
            else:
                rim_grad.setColorAt(0.0, QColor(255, 255, 255, int(72 * op)))
                rim_grad.setColorAt(1.0, QColor(255, 255, 255, int(18 * op)))
            p.setPen(QPen(rim_grad, 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)

        cur_x = px + pad_x
        center_y = py + pad_top + inner_h * 0.5
        if has_art:
            art_y = center_y - art_sz * 0.5
            if SHADOW_ENABLED:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, int(70 * op)))
                p.drawRoundedRect(QRectF(cur_x, art_y + 1.5, art_sz, art_sz), art_sz * 0.24, art_sz * 0.24)
            p.setOpacity(min(1.0, op * 1.18))
            p.drawImage(QPointF(cur_x, art_y), art_img)
            p.setOpacity(1.0)
            cur_x += art_sz + gap_art

        ty = center_y - text_block_h * 0.5
        if t_str:
            p.setFont(f_title)
            if not CREDIT_GLASS and SHADOW_ENABLED and not is_light:
                p.setPen(QColor(0, 0, 0, int(145 * op)))
                p.drawText(QPointF(cur_x, ty + fm_t.ascent() + 1.0), t_str)
            p.setPen(_text_color(int(255 * min(1.0, op * 1.12))))
            p.drawText(QPointF(cur_x, ty + fm_t.ascent()), t_str)
            ty += fm_t.height() - 2.0
        if a_str:
            p.setFont(f_artist)
            if not CREDIT_GLASS and SHADOW_ENABLED and not is_light:
                p.setPen(QColor(0, 0, 0, int(120 * op)))
                p.drawText(QPointF(cur_x, ty + fm_a.ascent() + 1.0), a_str)
            p.setPen(_text_color(int(255 * op * 0.72)))
            p.drawText(QPointF(cur_x, ty + fm_a.ascent()), a_str)

        if has_eq:
            eq_x = px + pill_w - pad_x - eq_w + 2.0
            bar_w, bar_gap, max_h, min_h = 2.6, 3.2, 13.0, 3.2
            eq_col = QColor(acc[0], acc[1], acc[2], int(235 * min(1.0, op * 1.1)))
            if is_light and ACCENT_MODE == "neutral":
                eq_col = _text_color(int(200 * op))
            p.setPen(Qt.NoPen)
            p.setBrush(eq_col)
            for bi in range(3):
                if self.pos_playing and self.target > GHOST_OPACITY:
                    amp = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(self.eq_phase * (1.0 + 0.27 * bi) + bi * 1.9))
                else:
                    amp = 0.16
                bh = min_h + (max_h - min_h) * amp
                p.drawRoundedRect(QRectF(eq_x + bi * (bar_w + bar_gap), center_y - bh * 0.5, bar_w, bh), bar_w * 0.5, bar_w * 0.5)

        if has_prog:
            pos = self.current_position_us() or 0
            frac = _clamp(pos / float(self.track_duration_us), 0.0, 1.0)
            bar_x = px + pad_x
            bar_w_full = pill_w - pad_x * 2.0
            bar_y = (py + pill_h - ts_margin - (14.5 if has_ts else 6.5)) if CREDIT_GLASS else (py + pill_h - (11.5 if has_ts else 3.5))
            track_col = QColor(0, 0, 0, int(36 * op)) if is_light else QColor(255, 255, 255, int(42 * op))
            p.setPen(Qt.NoPen)
            p.setBrush(track_col)
            p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w_full, prog_h), 1.0, 1.0)
            if frac > 0.002:
                fw = max(2.0, bar_w_full * frac)
                c_end = _mix_rgb(acc, (255, 255, 255), 0.35 if not is_light else 0.0)
                bar_grad = QLinearGradient(bar_x, bar_y, bar_x + fw, bar_y)
                bar_grad.setColorAt(0.0, QColor(acc[0], acc[1], acc[2], int(185 * op)))
                bar_grad.setColorAt(1.0, QColor(c_end[0], c_end[1], c_end[2], int(250 * min(1.0, op * 1.15))))
                p.setBrush(bar_grad)
                p.drawRoundedRect(QRectF(bar_x, bar_y, fw, prog_h), 1.0, 1.0)
                dot_x, dot_y = bar_x + fw, bar_y + prog_h * 0.5
                rg = QRadialGradient(QPointF(dot_x, dot_y), 4.0)
                rg.setColorAt(0.0, QColor(255, 255, 255, int(210 * op)))
                rg.setColorAt(0.35, QColor(c_end[0], c_end[1], c_end[2], int(150 * op)))
                rg.setColorAt(1.0, QColor(c_end[0], c_end[1], c_end[2], 0))
                p.setBrush(rg)
                p.drawEllipse(QPointF(dot_x, dot_y), 4.0, 4.0)
            if has_ts:
                p.setFont(f_time)
                p.setPen(_text_color(int(255 * op * 0.52)))
                el = _fmt_time(pos)
                rem = "-" + _fmt_time(max(0, self.track_duration_us - pos))
                ts_y = bar_y + prog_h + fm_tm.ascent() + 1.5
                p.drawText(QPointF(bar_x, ts_y), el)
                p.drawText(QPointF(bar_x + bar_w_full - fm_tm.horizontalAdvance(rem), ts_y), rem)
        p.restore()

    # ---- paint
    def paintEvent(self, _):
        if self._hidden_no_lyrics():
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)

        # 1. Soft edge-less album-colored ambient mesh backdrop
        self._draw_ambient_mesh(p)

        # 2. Apple Music 5-line scroll-drum mode
        if self._use_drum() and self.drum_slots:
            ax = self.anchor_x()
            pos_us = self.current_position_us()
            active_key = self.drum_window_keys[2] if len(self.drum_window_keys) >= 3 else None
            credit_top = (self.credit_pos[0] if self.credit_pos else self._credit_goal_y()) if (SHOW_CREDIT_LINE and any(self.credit)) else self.height()
            p.save()
            # Strictly clip drum lyrics above the glass pill so zero overlap can ever occur
            if SHOW_CREDIT_LINE and any(self.credit):
                p.setClipRect(QRectF(0, 0, self.width(), max(0.0, credit_top - 6.0)))
            ordered = sorted(self.drum_slots.values(), key=lambda s: 1 if s.key == active_key else 0)
            for ds in ordered:
                if ds.opacity <= 0.006 or ds.render is None:
                    continue
                origin = QPointF(ax, ds.y)
                is_hero = ds.key == active_key and not ds.exiting
                opacity = ds.opacity
                if is_hero:  # crossfade with the countdown dots
                    opacity *= 1.0 - _clamp(self.dots_opacity / max(0.01, self.target), 0.0, 1.0)
                if is_hero and self._active_karaoke(ds.render) and pos_us is not None:
                    if ds.blur > 0.02 and ds.render.soft_img is not None and CONTEXT_BLUR:
                        blur_op = NEXT_OPACITY * min(1.0, ds.blur / 0.48) * min(1.0, self.target / max(0.01, TEXT_OPACITY))
                        blur_op *= 1.0 - _clamp(self.dots_opacity / max(0.01, self.target), 0.0, 1.0)
                        self._draw_layered_render(
                            p, ds.render, origin, blur_op,
                            glow_mul=0.0, scale=ds.scale, blur_amt=ds.blur)
                    p.save()
                    ax2 = ax + {"left": 0.0, "center": 0.5, "right": 1.0}[self.position] * ds.render.content_w
                    ay2 = ds.y + ds.render.content_h * 0.5
                    p.translate(ax2, ay2)
                    p.scale(ds.scale, ds.scale)
                    p.translate(-ax2, -ay2)
                    self._draw_karaoke_render(p, ds.render, origin, opacity, pos_us)
                    p.restore()
                else:
                    self._draw_layered_render(
                        p, ds.render, origin, opacity, glow_mul=0.65 if is_hero else 0.0,
                        scale=ds.scale, blur_amt=ds.blur, follow=ds.idx < self.current_idx)
            if self.second_render is not None and self.second_opacity > 0.008:
                hero_ds = self.drum_slots.get(active_key)
                ref_y = hero_ds.y if hero_ds is not None else self._drum_hero_center_y() - 28.0
                so = QPointF(ax - self.second_render.pad, ref_y - self.second_render.content_h - SECOND_MARGIN - self.second_render.pad + self.second_y)
                p.setOpacity(self.second_opacity)
                if self.second_render.shadow_img is not None:
                    p.drawImage(so, self.second_render.shadow_img)
                p.drawImage(so, self.second_render.fill_img)
            self._draw_countdown_dots(p)
            p.restore()
            if SHOW_CREDIT_LINE and self.sub_opacity > 0.008 and any(self.credit):
                self.draw_credit(p, credit_top)
            return

        # 3. Classic / Disintegrate / Stroke / Fade modes
        main_origin = self.content_origin(self.current_render)
        bottom = main_origin.y() + self._slot_height(self.current_render)

        if SHOW_CONTEXT_LINES and self.prev_render is not None and self.prev_opacity > 0.008:
            po = QPointF(self.anchor_x() - self.prev_render.pad, main_origin.y() - self.prev_render.content_h - CONTEXT_MARGIN - self.prev_render.pad)
            p.setOpacity(self.prev_opacity)
            if self.prev_render.shadow_img is not None:
                p.drawImage(po, self.prev_render.shadow_img)
            p.drawImage(po, self.prev_render.fill_img)

        if self.second_render is not None and self.second_opacity > 0.008:
            so = QPointF(self.anchor_x() - self.second_render.pad, main_origin.y() - self.second_render.content_h - SECOND_MARGIN - self.second_render.pad + self.second_y)
            p.setOpacity(self.second_opacity)
            if self.second_render.shadow_img is not None:
                p.drawImage(so, self.second_render.shadow_img)
            p.drawImage(so, self.second_render.fill_img)

        if self.prev_line_render is not None and self.flow_out_opacity > 0.008:
            ft = _clamp((time.monotonic() - self.flow_out_started) / max(0.05, (FLOW_MS * 0.72) / 1000.0), 0.0, 1.0)
            old_o = self.content_origin(self.prev_line_render)
            self._draw_layered_render(
                p, self.prev_line_render,
                QPointF(old_o.x(), old_o.y() - FLOW_SHIFT * 0.85 * _ease_out_cubic(ft)),
                self.flow_out_opacity, glow_mul=0.35, scale=1.0 - 0.032 * _ease_out_cubic(ft),
                blur_amt=0.45 * _ease_out_cubic(ft), follow=True,
            )

        if self.fade_render is not None and self.fade_opacity > 0.008:
            self._draw_layered_render(p, self.fade_render, self.content_origin(self.fade_render), self.fade_opacity, glow_mul=0.25,
                                      follow=True)

        if self.blur_in and self.blur_old is not None:
            self._draw_blur_old(p)

        if self.current_render is not None and self.dots_opacity <= 0.45:
            dy = 0.0
            scale = 1.0
            blur_amt = 0.0
            reveal = 1.0
            text_opacity = self.opacity
            if self.flow and self.phase == "in":
                eased = _ease_out_quint(self.progress())
                dy = FLOW_SHIFT * (1.0 - eased)
                scale = 0.968 + 0.032 * eased
                blur_amt = 0.42 * (1.0 - eased)
            hero_origin = QPointF(main_origin.x(), main_origin.y() + dy)
            if self.blur_in and self.phase == "in" and self.blur_words:
                self._draw_blur_in(p, hero_origin)
                text_opacity = 0.0
            if (self.stroke or self.stroke_hold) and self.phase == "in":
                self.draw_stroke(p, hero_origin)
                if self._active_karaoke():
                    # sung words fill in as the outline draws; unsung ones wait for the settle fade
                    reveal = _clamp(self.opacity / max(0.01, self.target), 0.0, 1.0)
                    text_opacity = self.target
            if self.effect and self.particles is not None and self.phase != "idle":
                prog = self.progress()
                text_opacity = (
                    text_opacity * (1.0 - min(1.0, prog / 0.24))
                    if self.phase == "out"
                    else self.target * max(0.0, (prog - 0.86) / 0.14)
                )
                self.draw_particles(p, prog, self.current_render, hero_origin)
            if text_opacity > 0.005:
                if self._active_karaoke():
                    self._draw_karaoke_render(p, self.current_render, hero_origin, text_opacity,
                                              self.current_position_us(), reveal=reveal)
                else:
                    self._draw_layered_render(p, self.current_render, hero_origin, text_opacity, glow_mul=0.68, scale=scale, blur_amt=blur_amt)

        self._draw_countdown_dots(p)

        if SHOW_CONTEXT_LINES and self.next_render is not None and self.next_opacity > 0.008:
            no = QPointF(self.anchor_x() - self.next_render.pad, bottom + CONTEXT_MARGIN - self.next_render.pad)
            p.setOpacity(self.next_opacity)
            if self.next_render.shadow_img is not None:
                p.drawImage(no, self.next_render.shadow_img)
            p.drawImage(no, self.next_render.fill_img)

        if SHOW_CREDIT_LINE and self.sub_opacity > 0.008 and any(self.credit):
            default_top = bottom + (CONTEXT_MARGIN + self.next_render.content_h if (SHOW_CONTEXT_LINES and self.next_render is not None) else 0.0) + SUB_MARGIN
            self.draw_credit(p, self.credit_pos[0] if self.credit_pos else default_top)


def add_tray(app, overlay):
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    g = QLinearGradient(0, 0, 32, 32)
    g.setColorAt(0.0, QColor("#2a2d3a"))
    g.setColorAt(1.0, QColor("#14161e"))
    p.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
    p.setBrush(g)
    p.drawEllipse(1.5, 1.5, 29, 29)
    p.setPen(QColor("#e8eeff"))
    p.setFont(font(18, QFont.Weight.DemiBold))
    p.drawText(pixmap.rect(), Qt.AlignCenter, "♪")
    p.end()

    tray, menu = QSystemTrayIcon(QIcon(pixmap), app), QMenu()

    preset_menu = menu.addMenu("Theme Presets")
    for pname in PRESETS:
        a = QAction(pname, menu)
        a.triggered.connect(lambda _=False, n=pname: overlay.apply_preset(n))
        preset_menu.addAction(a)
    menu.addSeparator()

    pos_menu = menu.addMenu("Position")
    pos_group, pos_actions = QActionGroup(menu), {}
    for name in POSITIONS:
        a = QAction(name.title(), menu, checkable=True)
        a.triggered.connect(lambda _=False, n=name: overlay.set_position(n))
        pos_group.addAction(a); pos_menu.addAction(a); pos_actions[name] = a

    layer_menu = menu.addMenu("Window Layer")
    layer_group, layer_actions = QActionGroup(menu), {}
    for label, mode in (("Topmost", "top"), ("On Desktop", "desktop"), ("Behind Windows", "bottom")):
        a = QAction(label, menu, checkable=True)
        a.triggered.connect(lambda _=False, m=mode: overlay.apply_window_mode(m))
        layer_group.addAction(a); layer_menu.addAction(a); layer_actions[mode] = a

    fx_menu = menu.addMenu("Transition")
    fx_group, fx_actions = QActionGroup(menu), {}
    for label, fx in (("Flow (Apple Scroll)", "flow"), ("Disintegrate", "disintegrate"),
                      ("Stroke (Pen Draw)", "stroke"), ("Fade", "fade"), ("Blur", "blur")):
        a = QAction(label, menu, checkable=True)
        a.triggered.connect(lambda _=False, f=fx: overlay.set_transition(f))
        fx_group.addAction(a); fx_menu.addAction(a); fx_actions[fx] = a

    col_menu = menu.addMenu("Color Mode")
    col_group, col_actions = QActionGroup(menu), {}
    for label, cm in (("Dark (White Text)", "dark"), ("Light (Dark Text)", "light")):
        a = QAction(label, menu, checkable=True)
        a.triggered.connect(lambda _=False, c=cm: overlay.set_color_mode(c))
        col_group.addAction(a); col_menu.addAction(a); col_actions[cm] = a

    vis_menu = menu.addMenu("Visual Effects")
    toggles = [
        ("Hide When No Lyrics", "HIDE_WHEN_NO_LYRICS"),
        ("5-Line Scroll Drum", "SCROLL_DRUM"),
        ("Depth-of-Field Blur", "CONTEXT_BLUR"),
        ("Word-by-Word Karaoke", "KARAOKE_ENABLED"),
        ("Word Micro-Lift", "KARAOKE_WORD_LIFT"),
        ("Ambient Album Mesh", "AMBIENT_MESH"),
        ("Countdown Dots", "COUNTDOWN_DOTS"),
        ("Ambient Glow Halo", "GLOW_ENABLED"),
        ("Drop Shadow", "SHADOW_ENABLED"),
        ("Context Lines", "SHOW_CONTEXT_LINES"),
        ("Glass Credit Pill", "CREDIT_GLASS"),
        ("Album Art Thumbnail", "SHOW_ALBUM_ART"),
        ("Progress Hairline", "SHOW_PROGRESS"),
        ("Elapsed / Remaining Time", "SHOW_TIMESTAMPS"),
        ("Mini Equalizer", "SHOW_EQ"),
    ]
    toggle_actions = []
    for label, attr in toggles:
        a = QAction(label, menu, checkable=True)
        a.triggered.connect(lambda _=False, k=attr: overlay.toggle_option(k))
        vis_menu.addAction(a); toggle_actions.append((a, attr))

    def _sync_checks():
        for n, a in pos_actions.items():
            a.setChecked(overlay.position == n)
        for m, a in layer_actions.items():
            a.setChecked(overlay.window_mode == m)
        for fx, a in fx_actions.items():
            a.setChecked(TRANSITION_EFFECT == fx)
        for cm, a in col_actions.items():
            a.setChecked(COLOR_MODE == cm)
        for a, attr in toggle_actions:
            a.setChecked(bool(globals()[attr]))

    menu.aboutToShow.connect(_sync_checks)
    menu.addSeparator()
    def _open_setup():
        import subprocess
        wiz = Path(__file__).parent / "setup_wizard.py"
        if not wiz.exists():
            return
        kw = dict(cwd=str(wiz.parent), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if sys.platform == "win32":
            pyw = Path(sys.executable).with_name("pythonw.exe")
            exe = str(pyw if pyw.exists() else sys.executable)
            kw["creationflags"] = 0x00000008 | 0x00000200
        else:
            exe = sys.executable
            kw["start_new_session"] = True
        subprocess.Popen([exe, str(wiz)], **kw)
    setup_act = QAction("Setup && Tutorial…", menu)
    setup_act.triggered.connect(_open_setup)
    menu.addAction(setup_act)
    save_act = QAction("Save Current Look to Config", menu)
    save_act.triggered.connect(overlay.save_current_config)
    menu.addAction(save_act)
    reload_act = QAction("Reload Config", menu)
    reload_act.triggered.connect(overlay.reload_config)
    menu.addAction(reload_act)
    menu.addAction("Quit", app.quit)
    tray.setContextMenu(menu)
    tray.setToolTip("LiveLyrics — Apple Music Edition")
    tray.show()
    return tray, menu


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--top", action="store_true")
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--bottom", action="store_true")
    parser.add_argument("--position", choices=POSITIONS)
    parser.add_argument("--backend", default=BACKEND)
    args = parser.parse_args()
    cli_mode = "top" if args.top else "desktop" if args.desktop else "bottom" if args.bottom else None
    if sys.platform.startswith("linux") and os.environ.get("DISPLAY"):
        # native Wayland gives apps no say in stacking; XWayland does
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("LiveLyrics")
    app.setApplicationDisplayName("LiveLyrics")
    app.setQuitOnLastWindowClosed(False)

    def _quit(*_args):
        try:
            overlay.hide()
        except Exception:
            pass
        app.quit()

    signal.signal(signal.SIGINT, _quit)
    signal.signal(signal.SIGTERM, _quit)
    wakeup = QTimer(app, interval=100)
    wakeup.timeout.connect(lambda: None)
    wakeup.start()

    lock = QLockFile(str(Path(tempfile.gettempdir()) / "lyrics-overlay.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        return 0

    if FONT_SOURCE == "bundled":
        font_dir = Path(__file__).parent / "fonts"
        for path in sorted(font_dir.glob("Manrope*.ttf")) or sorted(Path(__file__).parent.glob("Manrope*.ttf")):
            QFontDatabase.addApplicationFont(str(path))

    mode = cli_mode or (WINDOW_MODE if WINDOW_MODE in WINDOW_MODES else default_window_mode())
    if sys.platform == "win32" and not cli_mode and mode == "bottom":
        mode = "desktop"

    control_queue = queue.Queue()
    overlay = Overlay(mode, args.position, on_control=control_queue.put)
    tray = add_tray(app, overlay)
    bridge = Bridge()
    bridge.poll.connect(overlay.on_poll)
    stop_event = threading.Event()
    backend_thread = threading.Thread(
        target=lambda: asyncio.run(backend_loop(args.backend, bridge, control_queue, stop_event)),
        daemon=True,
    )
    backend_thread.start()
    overlay.show()
    if mode == "desktop" and sys.platform == "win32" and not overlay.attach_to_desktop():
        overlay.apply_window_mode("bottom")
    else:
        overlay._skip_taskbar(force=True)
        overlay.place(force=True)
    if QApplication.platformName() == "xcb":
        QTimer.singleShot(150, lambda: overlay._skip_taskbar(force=True))
    try:
        return app.exec()
    except KeyboardInterrupt:
        app.quit()
        return 0
    finally:
        overlay._closing = True
        overlay.anim.stop()
        overlay.watch.stop()
        overlay.hide()
        stop_event.set()
        backend_thread.join(timeout=3)
        if lock.isLocked():
            lock.unlock()


if __name__ == "__main__":
    sys.exit(main())
