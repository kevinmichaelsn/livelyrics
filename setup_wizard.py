#!/usr/bin/env python3
"""LiveLyrics Setup Wizard & Tutorial (Windows & Linux, PySide6).

Walks first-time users through:
  1. Welcome overview
  2. Cross-platform system & dependency check (+ one-click pip install)
  3. Theme, layout & visual customization with a real-time live preview
  4. OS-aware quick tutorial (start/stop, tray controls, config reload)
  5. Save to overlay_config.json (preserving comments) & launch LiveLyrics

Run directly:
    python setup_wizard.py
"""
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QIcon,
                           QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QFrame,
                               QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "overlay_config.json"
REQ_PATH = ROOT / "requirements.txt"
FONT_DIR = ROOT / "fonts"
IS_WIN = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")
PLATFORM_LABEL = "Windows" if IS_WIN else "Linux" if IS_LINUX else sys.platform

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

PRESET_BLURBS = {
    "Apple Music": "5-line scroll reel, word lift & glass card",
    "Minimal Editorial": "Pure floating typography, monochrome",
    "Cinema Center": "Centered widescreen lyric showcase",
    "Light Glass": "Charcoal ink & frosted pearl card",
    "Neon Stroke": "Glowing pen-drawn glyph outlines",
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


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.loads(_strip_json_comments(f.read()))
    except Exception:
        return {}


def _default_config_text():
    return """{
  "backend": "ws://127.0.0.1:23560",
  "font_source": "bundled",
  "font_family": "Manrope",
  "font_weight": "DemiBold",
  "letter_spacing": -0.022,
  "balanced_wrap": true,
  "positions": ["left", "center", "right"],
  "default_position": "right",
  "window_mode": "auto",
  "edge_padding": 0.075,
  "x_offset": 0,
  "y_offset": 0,
  "styles": {
    "wrapped": {"base": 44, "min": 30, "step": 2, "width": 0.35, "line": 0.98, "wrap": true},
    "classic": {"base": 60, "min": 30, "step": 2, "width": 0.68, "line": 1.04, "wrap": false}
  },
  "color_mode": "dark",
  "text_opacity": 0.95,
  "ghost_opacity": 0.24,
  "accent_mode": "album",
  "ambient_mesh": true,
  "mesh_strength": 0.22,
  "shadow_enabled": true,
  "shadow_strength": 0.62,
  "glow_enabled": true,
  "glow_strength": 0.44,
  "glow_radius": 16,
  "karaoke_enabled": true,
  "karaoke_dim_opacity": 0.36,
  "karaoke_feather": 32,
  "karaoke_word_glow": true,
  "karaoke_word_lift": true,
  "karaoke_lift_px": 2.8,
  "scroll_drum": true,
  "drum_ms": 560,
  "context_blur": true,
  "show_context_lines": true,
  "prev_opacity": 0.30,
  "next_opacity": 0.34,
  "far_opacity": 0.14,
  "context_scale": 0.62,
  "context_margin": 14,
  "countdown_dots": true,
  "countdown_gap_ms": 4200,
  "transition_effect": "flow",
  "flow_ms": 540,
  "flow_shift": 20,
  "stroke_out_ms": 240,
  "stroke_ms": 1100,
  "stroke_overlap_at": 0.75,
  "stroke_width": 1.3,
  "stroke_delay_ms": 120,
  "stroke_settle_ms": 260,
  "stroke_min_ms": 180,
  "fade_out_ms": 180,
  "fade_in_ms": 280,
  "out_ms": 420,
  "in_ms": 380,
  "tile": 2,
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
  "second_margin": 10,
  "second_slide": 18,
  "second_duration": 0.28,
  "second_size": 0.44
}"""


def _ensure_config():
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(_default_config_text(), encoding="utf-8")


def save_config_values(updates):
    _ensure_config()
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
    CONFIG_PATH.write_text(text, encoding="utf-8")


def run_system_checks():
    checks = []
    # Python
    py_ok = sys.version_info >= (3, 10)
    checks.append(("Python 3.10+", py_ok, True,
                   f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"))
    # Core packages
    for label, mod in [
        ("PySide6 (UI & Overlay)", "PySide6"),
        ("aiohttp (Lyrics Bridge)", "aiohttp"),
        ("websockets (Live Sync)", "websockets"),
        ("numpy (Blur & Particles)", "numpy"),
        ("Pillow (Album Art & Colors)", "PIL"),
    ]:
        ok = importlib.util.find_spec(mod) is not None
        checks.append((label, ok, True, "Installed" if ok else "Missing — click Install below"))

    # Platform media backend
    if IS_WIN:
        winrt_ok = (
            importlib.util.find_spec("winrt.windows.media.control") is not None
            and importlib.util.find_spec("winrt.windows.storage.streams") is not None
        )
        checks.append(("Windows Media Control (winrt)", winrt_ok, True,
                       "Installed (album art & live sync ready)" if winrt_ok else "Missing — click Install below"))
    elif IS_LINUX:
        dbus_ok = importlib.util.find_spec("dbus_next") is not None
        checks.append(("MPRIS D-Bus Bridge (dbus-next)", dbus_ok, True,
                       "Installed (Spotify / browsers / VLC)" if dbus_ok else "Missing — click Install below"))
        pctl = shutil.which("playerctl")
        checks.append(("playerctl (Pause Detection)", pctl is not None, False,
                       f"Found at {pctl}" if pctl else "Optional — install via apt/dnf/pacman"))
    else:
        checks.append((f"Platform ({PLATFORM_LABEL})", False, True, "Only Windows and Linux are supported"))

    # Fonts & config files
    fonts_ok = any(FONT_DIR.glob("Manrope*.ttf"))
    checks.append(("Bundled Manrope Fonts", fonts_ok, False,
                   f"{len(list(FONT_DIR.glob('Manrope*.ttf')))} weights in fonts/" if fonts_ok else "Using system fonts"))
    files_ok = (ROOT / "server.py").exists() and (ROOT / "overlay.py").exists() and CONFIG_PATH.exists()
    checks.append(("LiveLyrics Core Files", files_ok, True,
                   "server.py, overlay.py & overlay_config.json present" if files_ok else "Missing core script(s)"))
    return checks


def launch_livelyrics():
    """Start server.py and overlay.py detached on Windows or Linux."""
    py = sys.executable
    if IS_WIN:
        # Prefer pythonw so no console windows flash
        pyw = Path(py).with_name("pythonw.exe")
        exe = str(pyw if pyw.exists() else py)
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([exe, "-u", str(ROOT / "server.py")], cwd=str(ROOT),
                         creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.Popen([exe, "-u", str(ROOT / "overlay.py")], cwd=str(ROOT),
                         creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen([py, "-u", str(ROOT / "server.py")], cwd=str(ROOT),
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.Popen([py, "-u", str(ROOT / "overlay.py")], cwd=str(ROOT),
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def app_icon():
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    g = QLinearGradient(0, 0, 64, 64)
    g.setColorAt(0.0, QColor("#7c5cff"))
    g.setColorAt(0.55, QColor("#c856bc"))
    g.setColorAt(1.0, QColor("#4ec8ff"))
    p.setPen(QPen(QColor(255, 255, 255, 90), 2.0))
    p.setBrush(g)
    p.drawRoundedRect(QRectF(4, 4, 56, 56), 16, 16)
    f = QFont("Manrope", 30)
    f.setWeight(QFont.Weight.Bold)
    p.setFont(f)
    p.setPen(QColor("#ffffff"))
    p.drawText(pm.rect(), Qt.AlignCenter, "♪")
    p.end()
    return QIcon(pm)


# ---------------------------------------------------------------- live preview

class LivePreviewWidget(QWidget):
    """Real-time miniature Apple Music desktop preview matching the user's choices."""
    def __init__(self, state_dict, parent=None):
        super().__init__(parent)
        self.state = state_dict
        self.phase = 0.0
        self.setMinimumSize(360, 290)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._timer = QTimer(self, interval=33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self):
        self.phase = (self.phase + 0.035) % (math.pi * 200.0)
        self.update()

    def _font(self, px, weight=QFont.Weight.DemiBold, italic=False):
        f = QFont("Manrope")
        f.setPixelSize(max(8, int(round(px))))
        f.setWeight(weight)
        f.setItalic(italic)
        f.setLetterSpacing(QFont.PercentageSpacing, 98.0)
        return f

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        w, h = float(self.width()), float(self.height())
        s = self.state
        is_light = s["color_mode"] == "light"
        pos_mode = s["default_position"]
        fx = s["transition_effect"]
        radius = 16.0

        # Clip rounded preview card
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), radius, radius)
        p.setClipPath(clip)

        # Wallpaper backdrop
        bg = QLinearGradient(0, 0, w, h)
        if is_light:
            bg.setColorAt(0.0, QColor("#eef2f8"))
            bg.setColorAt(0.55, QColor("#dce6f5"))
            bg.setColorAt(1.0, QColor("#f5ebf0"))
        else:
            bg.setColorAt(0.0, QColor("#0a0c18"))
            bg.setColorAt(0.5, QColor("#14142b"))
            bg.setColorAt(1.0, QColor("#0a1222"))
        p.fillRect(0, 0, w, h, bg)

        # Subtle desktop ambient mesh
        if s["ambient_mesh"]:
            acc = QColor("#608adc") if is_light else QColor("#a078ff")
            acc2 = QColor("#da98ba") if is_light else QColor("#e05cb8")
            cx_m = w * (0.30 if pos_mode == "left" else 0.50 if pos_mode == "center" else 0.72)
            for ox, oy, rad, col, alpha in (
                (-48, -28, 175, acc, 42 if is_light else 76),
                (54, 34, 155, acc2, 34 if is_light else 58),
            ):
                rg = QRadialGradient(QPointF(cx_m + ox + math.sin(self.phase * 0.4) * 10,
                                             h * 0.42 + oy + math.cos(self.phase * 0.3) * 8), rad)
                rg.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), alpha))
                rg.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
                p.setBrush(rg)
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(cx_m + ox, h * 0.42 + oy), rad, rad)

        # Fake subtle taskbar bar at bottom so it feels like a real desktop!
        tb_h = 18.0
        tb_col = QColor(255, 255, 255, 115) if is_light else QColor(12, 14, 22, 130)
        p.fillRect(QRectF(0, h - tb_h, w, tb_h), tb_col)
        p.setBrush(QColor(0, 0, 0, 35) if is_light else QColor(255, 255, 255, 55))
        p.setPen(Qt.NoPen)
        for i in range(4):
            p.drawRoundedRect(QRectF(w * 0.5 - 32 + i * 18, h - 12.5, 10, 7), 2, 2)

        # Alignment geometry
        band = w * (0.76 if pos_mode == "center" else 0.62)
        ax = 22.0 if pos_mode == "left" else (w - band) * 0.5 if pos_mode == "center" else w - 22.0 - band
        ink = QColor(16, 18, 24) if is_light else QColor(255, 255, 255)
        acc_rgb = (96, 138, 220) if is_light else (168, 128, 255)

        def draw_aligned(text, y_base, fnt, alpha, extra_stroke=False):
            fm = QFontMetricsF(fnt)
            tw = fm.horizontalAdvance(text)
            tx = ax if pos_mode == "left" else ax + (band - tw) * 0.5 if pos_mode == "center" else ax + band - tw
            if extra_stroke:
                path = QPainterPath()
                path.addText(QPointF(tx, y_base), fnt, text)
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(*acc_rgb, int(110 * alpha)), 2.8))
                p.drawPath(path)
                p.setPen(QPen(QColor(ink.red(), ink.green(), ink.blue(), int(240 * alpha)), 1.0))
                p.drawPath(path)
                return
            p.setFont(fnt)
            if not is_light and s["shadow_enabled"]:
                p.setPen(QColor(0, 0, 0, int(125 * alpha)))
                p.drawText(QPointF(tx, y_base + 1.5), text)
            p.setPen(QColor(ink.red(), ink.green(), ink.blue(), int(255 * alpha)))
            p.drawText(QPointF(tx, y_base), text)

        cy = h * 0.42
        if s["show_context_lines"]:
            if s["scroll_drum"]:
                draw_aligned("City lights begin to fade", cy - 58, self._font(12, QFont.Weight.Medium), 0.16)
            draw_aligned("Holding onto every word", cy - 35, self._font(14, QFont.Weight.Medium), 0.34)

        # Active hero lyric with animated karaoke sweep + optional micro-lift
        hero_words = ["Dancing", "slow", "in", "neon", "rain"]
        hf = self._font(24 if pos_mode == "center" else 22, QFont.Weight.DemiBold)
        fm_h = QFontMetricsF(hf)
        full_hero = " ".join(hero_words)
        if fx == "stroke":
            draw_aligned(full_hero, cy + 4, hf, 0.96, extra_stroke=True)
        else:
            tw_all = fm_h.horizontalAdvance(full_hero)
            hx = ax if pos_mode == "left" else ax + (band - tw_all) * 0.5 if pos_mode == "center" else ax + band - tw_all
            # Animated active word index cycling smoothly
            cyc = (self.phase * 0.42) % len(hero_words)
            cur_x = hx
            for wi, word in enumerate(hero_words):
                ww = fm_h.horizontalAdvance(word)
                if s["karaoke_enabled"]:
                    if wi < int(cyc):
                        a_word, lift = 0.96, 0.0
                    elif wi == int(cyc):
                        frac = cyc - int(cyc)
                        a_word = 0.42 + 0.58 * frac
                        lift = -2.4 * math.sin(frac * math.pi) if s["karaoke_word_lift"] else 0.0
                    else:
                        a_word, lift = 0.34, 0.0
                else:
                    a_word, lift = 0.95, 0.0
                p.setFont(hf)
                if s["glow_enabled"] and a_word > 0.7 and not is_light:
                    p.setPen(QColor(*acc_rgb, 65))
                    p.drawText(QPointF(cur_x, cy + 4 + lift), word)
                if not is_light and s["shadow_enabled"]:
                    p.setPen(QColor(0, 0, 0, int(130 * a_word)))
                    p.drawText(QPointF(cur_x, cy + 5.5 + lift), word)
                p.setPen(QColor(ink.red(), ink.green(), ink.blue(), int(255 * a_word)))
                p.drawText(QPointF(cur_x, cy + 4 + lift), word)
                cur_x += ww + fm_h.horizontalAdvance(" ")

        if s["show_context_lines"]:
            draw_aligned("Pulling us back home again", cy + 32, self._font(14, QFont.Weight.Medium), 0.36)
            if s["scroll_drum"]:
                draw_aligned("Never meant to be alone", cy + 54, self._font(12, QFont.Weight.Medium), 0.16)

        # Mini glass footer pill
        pw = min(band, 198.0)
        ph = 44.0 if s["credit_glass"] else 34.0
        px = ax if pos_mode == "left" else ax + (band - pw) * 0.5 if pos_mode == "center" else ax + band - pw
        py = h - tb_h - ph - 20.0
        if s["credit_glass"]:
            r_rect = QRectF(px, py, pw, ph)
            fill = QColor(255, 255, 255, 215) if is_light else QColor(20, 22, 34, 175)
            rim = QColor(0, 0, 0, 24) if is_light else QColor(255, 255, 255, 60)
            p.setBrush(fill)
            p.setPen(QPen(rim, 1.0))
            p.drawRoundedRect(r_rect, 11, 11)
        tx_c = px + 9.0
        if s["show_album_art"]:
            art_rect = QRectF(tx_c, py + 7.0, 24.0, 24.0)
            ag = QLinearGradient(art_rect.topLeft(), art_rect.bottomRight())
            ag.setColorAt(0.0, QColor("#7c5cff"))
            ag.setColorAt(0.6, QColor("#d65cb8"))
            ag.setColorAt(1.0, QColor("#5ad4ff"))
            p.setBrush(ag)
            p.setPen(QPen(QColor(255, 255, 255, 70), 0.8))
            p.drawRoundedRect(art_rect, 6, 6)
            tx_c += 32.0
        p.setFont(self._font(10.5, QFont.Weight.DemiBold))
        p.setPen(QColor(ink.red(), ink.green(), ink.blue(), 240))
        p.drawText(QPointF(tx_c, py + 17.0), "Midnight Echoes")
        p.setFont(self._font(9, QFont.Weight.Medium))
        p.setPen(QColor(ink.red(), ink.green(), ink.blue(), 165))
        p.drawText(QPointF(tx_c, py + 28.0), "The Velvet Horizon")

        if s["show_eq"]:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(*acc_rgb, 235))
            for bi in range(3):
                bh = 4.0 + 7.5 * (0.5 + 0.5 * math.sin(self.phase * (1.2 + 0.3 * bi) + bi * 1.8))
                p.drawRoundedRect(QRectF(px + pw - 22 + bi * 4.5, py + 19 - bh * 0.5, 2.2, bh), 1.1, 1.1)

        if s["show_progress"]:
            bx = px + 9.0
            bw = pw - 18.0
            by = py + ph - 7.0
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 32) if is_light else QColor(255, 255, 255, 42))
            p.drawRoundedRect(QRectF(bx, by, bw, 1.8), 0.9, 0.9)
            frac = 0.25 + 0.55 * (0.5 + 0.5 * math.sin(self.phase * 0.12))
            p.setBrush(QColor(*acc_rgb, 235))
            p.drawRoundedRect(QRectF(bx, by, bw * frac, 1.8), 0.9, 0.9)

        # Tiny "LIVE PREVIEW" pill badge in top-left
        badge = QRectF(12, 12, 86, 20)
        p.setBrush(QColor(255, 255, 255, 180) if is_light else QColor(12, 14, 24, 155))
        p.setPen(QPen(QColor(0, 0, 0, 22) if is_light else QColor(255, 255, 255, 45), 0.8))
        p.drawRoundedRect(badge, 10, 10)
        p.setFont(self._font(8.5, QFont.Weight.Bold))
        p.setPen(QColor(ink.red(), ink.green(), ink.blue(), 200))
        p.drawText(badge, Qt.AlignCenter, "LIVE PREVIEW")

        # Outer border
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), radius, radius)


# ---------------------------------------------------------------- installer worker

class InstallBridge(QObject):
    finished = Signal(bool, str)


# ---------------------------------------------------------------- setup wizard

QSS = """
QWidget#Root {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #0b0d15, stop:0.55 #121524, stop:1 #0d1220);
    color: #f3f5fa;
    font-family: "Manrope", "Segoe UI", sans-serif;
}
QLabel { color: #e8ecf6; background: transparent; }
QLabel#Muted { color: #9aa3b8; font-size: 12px; }
QLabel#Title { color: #ffffff; font-size: 24px; font-weight: 700; }
QLabel#Subtitle { color: #a7b0c4; font-size: 13px; }
QLabel#Section { color: #c7d0e6; font-size: 11px; font-weight: 700; letter-spacing: 0.6px; }
QFrame#Card {
    background: rgba(255, 255, 255, 11);
    border: 1px solid rgba(255, 255, 255, 22);
    border-radius: 14px;
}
QPushButton {
    background: rgba(255, 255, 255, 16);
    color: #edf1fa;
    border: 1px solid rgba(255, 255, 255, 26);
    border-radius: 10px;
    padding: 8px 16px;
    font-size: 12.5px;
    font-weight: 600;
}
QPushButton:hover { background: rgba(255, 255, 255, 28); }
QPushButton:disabled { color: #677087; background: rgba(255, 255, 255, 8); }
QPushButton#Primary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7c5cff, stop:1 #4fb3ff);
    color: #ffffff;
    border: none;
    padding: 9px 22px;
}
QPushButton#Primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #8c70ff, stop:1 #63bfff);
}
QPushButton#Primary:disabled {
    background: rgba(52, 211, 153, 30);
    border: 1px solid rgba(52, 211, 153, 85);
    color: #6ee7b7;
}
QPushButton#Chip {
    padding: 6px 12px;
    border-radius: 9px;
    font-size: 11.5px;
    background: rgba(255, 255, 255, 10);
    border: 1px solid rgba(255, 255, 255, 20);
}
QPushButton#Chip:checked {
    background: rgba(124, 92, 255, 78);
    border: 1px solid rgba(168, 138, 255, 190);
    color: #ffffff;
}
QPushButton#PresetCard {
    text-align: left;
    padding: 9px 12px;
    border-radius: 11px;
    background: rgba(255, 255, 255, 9);
    border: 1px solid rgba(255, 255, 255, 18);
}
QPushButton#PresetCard:checked {
    background: rgba(124, 92, 255, 62);
    border: 1px solid rgba(168, 138, 255, 195);
}
QCheckBox { color: #dfe5f2; font-size: 12px; spacing: 8px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 5px;
    border: 1px solid rgba(255, 255, 255, 45);
    background: rgba(255, 255, 255, 10);
}
QCheckBox::indicator:checked {
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.65,
        stop:0 #ffffff, stop:0.42 #ffffff, stop:0.46 #7c5cff, stop:1 #7c5cff);
    border: 1px solid #a992ff;
}
QScrollBar:vertical {
    background: transparent;
    width: 6px;
    margin: 2px 0 2px 0;
}
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 48);
    border-radius: 3px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 85); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
"""


class SetupWizard(QWidget):
    def __init__(self, initial_page=0):
        super().__init__()
        self.setObjectName("Root")
        self.setWindowTitle(f"LiveLyrics Setup & Tutorial — {PLATFORM_LABEL}")
        self.setWindowIcon(app_icon())
        self.resize(900, 620)
        self.setMinimumSize(820, 560)
        self.setStyleSheet(QSS)

        existing = load_config()
        self.selected_preset = "Apple Music"
        self.state = dict(
            default_position=existing.get("default_position", "right"),
            window_mode=existing.get("window_mode", "auto"),
            color_mode=existing.get("color_mode", "dark"),
            accent_mode=existing.get("accent_mode", "album"),
            transition_effect=existing.get("transition_effect", "flow"),
            font_weight=existing.get("font_weight", "DemiBold"),
            scroll_drum=bool(existing.get("scroll_drum", True)),
            show_context_lines=bool(existing.get("show_context_lines", True)),
            context_blur=bool(existing.get("context_blur", True)),
            karaoke_enabled=bool(existing.get("karaoke_enabled", True)),
            karaoke_word_lift=bool(existing.get("karaoke_word_lift", True)),
            karaoke_word_glow=bool(existing.get("karaoke_word_glow", True)),
            ambient_mesh=bool(existing.get("ambient_mesh", True)),
            countdown_dots=bool(existing.get("countdown_dots", True)),
            credit_glass=bool(existing.get("credit_glass", True)),
            show_album_art=bool(existing.get("show_album_art", True)),
            show_progress=bool(existing.get("show_progress", True)),
            show_timestamps=bool(existing.get("show_timestamps", True)),
            show_eq=bool(existing.get("show_eq", True)),
            glow_enabled=bool(existing.get("glow_enabled", True)),
            shadow_enabled=bool(existing.get("shadow_enabled", True)),
        )
        self.install_bridge = InstallBridge()
        self.install_bridge.finished.connect(self._on_install_done)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 22, 28, 20)
        outer.setSpacing(14)

        # Header progress bar
        hdr = QHBoxLayout()
        brand = QLabel("♪  LiveLyrics")
        brand.setStyleSheet("font-size: 14px; font-weight: 700; color: #ffffff;")
        hdr.addWidget(brand)
        hdr.addSpacing(8)
        os_pill = QLabel(PLATFORM_LABEL)
        os_pill.setStyleSheet(
            "background: rgba(124,92,255,55); border: 1px solid rgba(168,138,255,120);"
            "border-radius: 9px; padding: 2px 9px; font-size: 10.5px; font-weight: 600; color: #e2dbff;"
        )
        hdr.addWidget(os_pill)
        hdr.addStretch(1)
        self.step_labels = []
        for idx, name in enumerate(("Welcome", "System Check", "Style", "Tutorial", "Ready")):
            lbl = QLabel(f"{idx + 1}. {name}")
            hdr.addWidget(lbl)
            if idx < 4:
                sep = QLabel("·")
                sep.setStyleSheet("color: #4d556b; padding: 0 4px;")
                hdr.addWidget(sep)
            self.step_labels.append(lbl)
        outer.addLayout(hdr)

        # Pages
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_welcome())
        self.stack.addWidget(self._build_checks())
        self.stack.addWidget(self._build_style())
        self.stack.addWidget(self._build_tutorial())
        self.stack.addWidget(self._build_ready())
        outer.addWidget(self.stack, 1)

        # Footer nav
        foot = QHBoxLayout()
        self.btn_back = QPushButton("Back")
        self.btn_back.clicked.connect(lambda: self.go(self.stack.currentIndex() - 1))
        foot.addWidget(self.btn_back)
        foot.addStretch(1)
        self.btn_next = QPushButton("Get Started")
        self.btn_next.setObjectName("Primary")
        self.btn_next.clicked.connect(self._on_next)
        foot.addWidget(self.btn_next)
        outer.addLayout(foot)

        self.go(initial_page)

    # ---- Page 1: Welcome
    def _build_welcome(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(16, 22, 16, 12)
        lay.setSpacing(18)
        lay.addStretch(1)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(app_icon().pixmap(64, 64))
        icon_lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(icon_lbl)

        title = QLabel("Welcome to LiveLyrics")
        title.setObjectName("Title")
        title.setStyleSheet("font-size: 32px; font-weight: 800; color: #ffffff;")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)

        sub = QLabel(
            f"Apple Music-style synced lyrics, live album art colors, and silky animations\n"
            f"right on your {PLATFORM_LABEL} desktop."
        )
        sub.setObjectName("Subtitle")
        sub.setStyleSheet("font-size: 14px; color: #a9b3c9;")
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(sub)
        lay.addSpacing(8)

        cards = QHBoxLayout()
        cards.setSpacing(14)
        for ico, head, body in (
            ("✓", "Quick System Check",
             "Verifies Python, packages, fonts, and media integration with one-click install."),
            ("✦", "Live Visual Preview",
             "Pick Apple Music, Minimal, Light Glass, or Neon Stroke and see it live."),
            ("▸", "2-Minute Tutorial",
             f"Shows exactly how to start, stop, and customize on {PLATFORM_LABEL}."),
        ):
            card = QFrame()
            card.setObjectName("Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(18, 16, 18, 16)
            cl.setSpacing(6)
            il = QLabel(ico)
            il.setStyleSheet("font-size: 20px; color: #a78bfa; font-weight: 700;")
            hl = QLabel(head)
            hl.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #ffffff;")
            bl = QLabel(body)
            bl.setObjectName("Muted")
            bl.setWordWrap(True)
            cl.addWidget(il)
            cl.addWidget(hl)
            cl.addWidget(bl)
            cl.addStretch(1)
            cards.addWidget(card)
        lay.addLayout(cards)
        lay.addStretch(2)
        return w

    # ---- Page 2: System Check
    def _build_checks(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 4)
        lay.setSpacing(12)

        t = QLabel(f"System Check — {PLATFORM_LABEL}")
        t.setObjectName("Title")
        lay.addWidget(t)
        s = QLabel("Making sure everything LiveLyrics needs is installed and ready.")
        s.setObjectName("Subtitle")
        lay.addWidget(s)

        self.checks_frame = QFrame()
        self.checks_frame.setObjectName("Card")
        self.checks_lay = QVBoxLayout(self.checks_frame)
        self.checks_lay.setContentsMargins(16, 14, 16, 14)
        self.checks_lay.setSpacing(8)
        lay.addWidget(self.checks_frame)

        row = QHBoxLayout()
        self.btn_install = QPushButton("Install Missing Packages")
        self.btn_install.setObjectName("Primary")
        self.btn_install.clicked.connect(self._install_missing)
        self.btn_recheck = QPushButton("Re-check")
        self.btn_recheck.clicked.connect(self._populate_checks)
        row.addWidget(self.btn_install)
        row.addWidget(self.btn_recheck)
        row.addSpacing(10)
        self.install_status = QLabel("")
        self.install_status.setObjectName("Muted")
        row.addWidget(self.install_status, 1)
        lay.addLayout(row)

        if IS_LINUX:
            tip = QFrame()
            tip.setObjectName("Card")
            tl = QVBoxLayout(tip)
            tl.setContentsMargins(14, 10, 14, 10)
            lbl = QLabel(
                "Linux tip: install playerctl for accurate pause detection — "
                "e.g. sudo apt install playerctl  (Ubuntu/Debian) · "
                "sudo pacman -S playerctl  (Arch) · sudo dnf install playerctl  (Fedora)"
            )
            lbl.setObjectName("Muted")
            lbl.setWordWrap(True)
            tl.addWidget(lbl)
            lay.addWidget(tip)

        lay.addStretch(1)
        self._populate_checks()
        return w

    def _populate_checks(self):
        while self.checks_lay.count():
            item = self.checks_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        results = run_system_checks()
        missing_req = False
        for label, ok, required, detail in results:
            if required and not ok:
                missing_req = True
            r = QHBoxLayout()
            badge = QLabel("✓" if ok else ("!" if required else "i"))
            badge.setFixedSize(22, 22)
            badge.setAlignment(Qt.AlignCenter)
            if ok:
                badge.setStyleSheet("background: rgba(52,211,153,48); color: #6ee7b7; border-radius: 11px; font-weight: 800;")
            elif required:
                badge.setStyleSheet("background: rgba(248,113,113,55); color: #fca5a5; border-radius: 11px; font-weight: 800;")
            else:
                badge.setStyleSheet("background: rgba(96,165,250,45); color: #93c5fd; border-radius: 11px; font-weight: 800;")
            nl = QLabel(label)
            nl.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #f1f4fb;")
            dl = QLabel(detail)
            dl.setObjectName("Muted")
            r.setContentsMargins(2, 2, 2, 2)
            r.addWidget(badge)
            r.addSpacing(6)
            r.addWidget(nl)
            r.addStretch(1)
            r.addWidget(dl)
            wrap = QWidget()
            wrap.setMinimumHeight(26)
            wrap.setLayout(r)
            self.checks_lay.addWidget(wrap)

        self.btn_install.setEnabled(missing_req)
        self.btn_install.setText("Install Missing Packages" if missing_req else "All Required Packages Ready")
        if not missing_req and not self.install_status.text():
            self.install_status.setText("Everything required is installed.")

    def _install_missing(self):
        self.btn_install.setEnabled(False)
        self.install_status.setText("Installing requirements via pip…")

        def worker():
            try:
                cmd = [sys.executable, "-m", "pip", "install", "-r", str(REQ_PATH)]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
                if proc.returncode == 0:
                    self.install_bridge.finished.emit(True, "Installed successfully!")
                else:
                    msg = (proc.stderr or proc.stdout or "pip failed").strip().splitlines()[-1]
                    self.install_bridge.finished.emit(False, msg[:120])
            except Exception as exc:
                self.install_bridge.finished.emit(False, str(exc)[:120])

        threading.Thread(target=worker, daemon=True).start()

    def _on_install_done(self, ok, msg):
        self.install_status.setText(msg)
        self._populate_checks()

    # ---- Page 3: Style + Live Preview
    def _build_style(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 6, 8, 2)
        lay.setSpacing(10)

        t = QLabel("Pick Your Look")
        t.setObjectName("Title")
        lay.addWidget(t)
        s = QLabel("Changes update the live preview immediately — and you can tweak them anytime from the tray.")
        s.setObjectName("Subtitle")
        lay.addWidget(s)

        body = QHBoxLayout()
        body.setSpacing(16)

        # Left controls
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(365)
        ctrl = QWidget()
        cl = QVBoxLayout(ctrl)
        cl.setContentsMargins(0, 0, 6, 0)
        cl.setSpacing(10)

        sec_p = QLabel("THEME PRESETS")
        sec_p.setObjectName("Section")
        cl.addWidget(sec_p)
        self.preset_group = QButtonGroup(self)
        self.preset_buttons = {}
        for pname, blurb in PRESET_BLURBS.items():
            # Escape & as && so Qt doesn't treat it as a keyboard mnemonic
            b = QPushButton(f"{pname}\n{blurb}".replace("&", "&&"))
            b.setObjectName("PresetCard")
            b.setCheckable(True)
            b.setChecked(pname == self.selected_preset)
            b.clicked.connect(lambda _=False, n=pname: self._select_preset(n))
            self.preset_group.addButton(b)
            cl.addWidget(b)
            self.preset_buttons[pname] = b

        cl.addSpacing(4)
        sec_l = QLabel("POSITION & COLOR")
        sec_l.setObjectName("Section")
        cl.addWidget(sec_l)

        pos_row = QHBoxLayout()
        self.pos_group = QButtonGroup(self)
        self.pos_btns = {}
        for opt in ("left", "center", "right"):
            b = QPushButton(opt.title())
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setChecked(self.state["default_position"] == opt)
            b.clicked.connect(lambda _=False, o=opt: self._set_state("default_position", o))
            self.pos_group.addButton(b)
            pos_row.addWidget(b)
            self.pos_btns[opt] = b
        cl.addLayout(pos_row)

        col_row = QHBoxLayout()
        self.col_group = QButtonGroup(self)
        self.col_btns = {}
        for label, opt in (("Dark (White Text)", "dark"), ("Light (Dark Text)", "light")):
            b = QPushButton(label)
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setChecked(self.state["color_mode"] == opt)
            b.clicked.connect(lambda _=False, o=opt: self._set_state("color_mode", o))
            self.col_group.addButton(b)
            col_row.addWidget(b)
            self.col_btns[opt] = b
        cl.addLayout(col_row)

        cl.addSpacing(4)
        sec_t = QLabel("TRANSITION & EFFECTS")
        sec_t.setObjectName("Section")
        cl.addWidget(sec_t)

        fx_row = QHBoxLayout()
        self.fx_group = QButtonGroup(self)
        self.fx_btns = {}
        for opt in ("flow", "disintegrate", "stroke", "fade"):
            b = QPushButton(opt.title())
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setChecked(self.state["transition_effect"] == opt)
            b.clicked.connect(lambda _=False, o=opt: self._set_state("transition_effect", o))
            self.fx_group.addButton(b)
            fx_row.addWidget(b)
            self.fx_btns[opt] = b
        cl.addLayout(fx_row)

        self.toggle_boxes = {}
        for label, key in (
            ("5-Line Scroll Reel", "scroll_drum"),
            ("Word Karaoke + Micro-Lift", "karaoke_word_lift"),
            ("Ambient Album Color Mesh", "ambient_mesh"),
            ("Frosted Glass Credit Pill", "credit_glass"),
            ("Album Art Thumbnail", "show_album_art"),
        ):
            cb = QCheckBox(label)
            cb.setChecked(bool(self.state[key]))
            cb.toggled.connect(lambda val, k=key: self._set_state(k, val))
            cl.addWidget(cb)
            self.toggle_boxes[key] = cb

        cl.addStretch(1)
        scroll.setWidget(ctrl)
        body.addWidget(scroll)

        # Right live preview
        self.preview = LivePreviewWidget(self.state)
        body.addWidget(self.preview, 1)
        lay.addLayout(body, 1)
        return w

    def _select_preset(self, name):
        self.selected_preset = name
        for k, v in PRESETS[name].items():
            self.state[k] = v
        self.pos_btns[self.state["default_position"]].setChecked(True)
        self.col_btns[self.state["color_mode"]].setChecked(True)
        self.fx_btns[self.state["transition_effect"]].setChecked(True)
        for k, cb in self.toggle_boxes.items():
            cb.blockSignals(True)
            cb.setChecked(bool(self.state[k]))
            cb.blockSignals(False)
        self.preview.update()

    def _set_state(self, key, val):
        self.state[key] = val
        if key == "karaoke_word_lift" and val:
            self.state["karaoke_enabled"] = True
        self.preview.update()

    # ---- Page 4: Tutorial
    def _build_tutorial(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 4)
        lay.setSpacing(12)

        t = QLabel(f"Quick Tutorial — {PLATFORM_LABEL}")
        t.setObjectName("Title")
        lay.addWidget(t)
        s = QLabel("Everything you need to know in 30 seconds.")
        s.setObjectName("Subtitle")
        lay.addWidget(s)

        if IS_WIN:
            start_txt = "Double-click start.vbs to launch silently with no console window.\nDouble-click stop.vbs anytime to close both server and overlay."
            media_txt = "Works automatically with Chrome, Edge, Spotify, Apple Music, VLC, and any app using Windows Media Controls."
            layer_txt = "Default layer is On Desktop (Rainmeter-style, just above icons and behind app windows). Switch to Topmost anytime from the tray."
        else:
            start_txt = "Run ./setup.sh once, then ./start.sh to launch both in the background.\nStop anytime with ./stop.sh."
            media_txt = "Works automatically with Spotify, YouTube Music, Chrome, Firefox, VLC, and any MPRIS-compatible player."
            layer_txt = "Default layer is Behind Windows. Switch to Topmost anytime from the tray menu."

        steps = [
            ("1", "Start & Stop", start_txt),
            ("2", "Play Any Song", media_txt),
            ("3", "System Tray Controls  (♪)",
             "Right-click the ♪ icon near your clock to switch Theme Presets, Position, Transition, Color Mode, toggle any visual effect, Save Current Look to Config, or reopen this Setup Wizard."),
            ("4", "Window Layer & Manual Config",
             f"{layer_txt}\nYou can also edit overlay_config.json directly and hit Reload Config."),
        ]

        grid = QVBoxLayout()
        grid.setSpacing(10)
        for num, heading, body in steps:
            card = QFrame()
            card.setObjectName("Card")
            hl = QHBoxLayout(card)
            hl.setContentsMargins(16, 12, 16, 12)
            hl.setSpacing(14)
            nb = QLabel(num)
            nb.setFixedSize(32, 32)
            nb.setAlignment(Qt.AlignCenter)
            nb.setStyleSheet(
                "background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #7c5cff,stop:1 #4fb3ff);"
                "color: #ffffff; border-radius: 16px; font-size: 13px; font-weight: 800;"
            )
            hl.addWidget(nb, 0, Qt.AlignTop)
            tl = QVBoxLayout()
            tl.setSpacing(3)
            h_lbl = QLabel(heading)
            h_lbl.setStyleSheet("font-size: 13.5px; font-weight: 700; color: #ffffff;")
            b_lbl = QLabel(body)
            b_lbl.setObjectName("Muted")
            b_lbl.setWordWrap(True)
            tl.addWidget(h_lbl)
            tl.addWidget(b_lbl)
            hl.addLayout(tl, 1)
            grid.addWidget(card)
        lay.addLayout(grid)
        lay.addStretch(1)
        return w

    # ---- Page 5: Ready
    def _build_ready(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 26, 20, 12)
        lay.setSpacing(14)
        lay.addStretch(1)

        badge = QLabel("✓")
        badge.setFixedSize(62, 62)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(
            "background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #10b981,stop:1 #38bdf8);"
            "color: #ffffff; border-radius: 31px; font-size: 28px; font-weight: 800;"
        )
        b_row = QHBoxLayout()
        b_row.addStretch(1)
        b_row.addWidget(badge)
        b_row.addStretch(1)
        lay.addLayout(b_row)

        t = QLabel("You're All Set!")
        t.setObjectName("Title")
        t.setStyleSheet("font-size: 28px; font-weight: 800; color: #ffffff;")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)

        self.summary_card = QFrame()
        self.summary_card.setObjectName("Card")
        sl = QVBoxLayout(self.summary_card)
        sl.setContentsMargins(22, 16, 22, 16)
        sl.setSpacing(6)
        self.summary_lbl = QLabel("")
        self.summary_lbl.setTextFormat(Qt.RichText)
        self.summary_lbl.setWordWrap(True)
        self.summary_lbl.setMinimumHeight(92)
        self.summary_lbl.setStyleSheet("font-size: 13px; color: #dfe6f5;")
        self.summary_lbl.setAlignment(Qt.AlignCenter)
        sl.addWidget(self.summary_lbl)
        lay.addWidget(self.summary_card)

        self.chk_launch = QCheckBox("Launch LiveLyrics immediately when I finish")
        self.chk_launch.setChecked(True)
        self.chk_launch.toggled.connect(
            lambda checked: self.btn_next.setText("Save && Launch" if checked else "Save && Finish")
            if self.stack.currentIndex() == self.stack.count() - 1 else None
        )
        c_row = QHBoxLayout()
        c_row.addStretch(1)
        c_row.addWidget(self.chk_launch)
        c_row.addStretch(1)
        lay.addLayout(c_row)

        hint = QLabel("Tip: you can reopen this setup & tutorial anytime from the ♪ tray icon → Setup & Tutorial…")
        hint.setObjectName("Muted")
        hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(hint)
        lay.addStretch(2)
        return w

    def _update_summary(self):
        s = self.state
        self.summary_lbl.setText(
            f"<div style='line-height: 170%;'>"
            f"<b>Preset:</b> {self.selected_preset} &nbsp;·&nbsp; "
            f"<b>Theme:</b> {s['color_mode'].title()} &nbsp;·&nbsp; "
            f"<b>Position:</b> {s['default_position'].title()} &nbsp;·&nbsp; "
            f"<b>Transition:</b> {s['transition_effect'].title()}<br>"
            f"<b>Scroll Reel:</b> {'On' if s['scroll_drum'] else 'Off'} &nbsp;·&nbsp; "
            f"<b>Word Lift:</b> {'On' if s['karaoke_word_lift'] else 'Off'} &nbsp;·&nbsp; "
            f"<b>Glass Card:</b> {'On' if s['credit_glass'] else 'Off'}<br>"
            f"<span style='color:#9aa3b8; font-size:12px;'>"
            f"Saved cleanly to overlay_config.json (comments preserved).</span>"
            f"</div>"
        )

    # ---- navigation
    def go(self, idx):
        idx = max(0, min(self.stack.count() - 1, idx))
        self.stack.setCurrentIndex(idx)
        for i, lbl in enumerate(self.step_labels):
            if i == idx:
                lbl.setStyleSheet("color: #ffffff; font-size: 11.5px; font-weight: 700;")
            elif i < idx:
                lbl.setStyleSheet("color: #9b87f5; font-size: 11.5px; font-weight: 600;")
            else:
                lbl.setStyleSheet("color: #5c657c; font-size: 11.5px; font-weight: 500;")
        self.btn_back.setVisible(idx > 0)
        if idx == 0:
            self.btn_next.setText("Get Started")
        elif idx == self.stack.count() - 1:
            self._update_summary()
            self.btn_next.setText("Save && Launch" if self.chk_launch.isChecked() else "Save && Finish")
        else:
            self.btn_next.setText("Continue")

    def _on_next(self):
        idx = self.stack.currentIndex()
        if idx < self.stack.count() - 1:
            self.go(idx + 1)
            return
        save_config_values(self.state)
        if self.chk_launch.isChecked():
            try:
                launch_livelyrics()
            except Exception as exc:
                print(f"setup_wizard: launch error: {exc!r}", file=sys.stderr)
        self.close()


def main():
    app = QApplication(sys.argv[:1])
    for fp in sorted(FONT_DIR.glob("Manrope*.ttf")):
        QFontDatabase.addApplicationFont(str(fp))
    _ensure_config()
    wiz = SetupWizard()
    wiz.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
