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
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QIcon,
                           QPainter, QPainterPath, QPalette, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox,
                               QFormLayout, QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QRadioButton, QScrollArea, QSizePolicy,
                               QStackedWidget, QVBoxLayout, QWidget)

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
    "Apple Music": "Scrolling lines and word highlighting",
    "Minimal Editorial": "Text only, no color effects",
    "Cinema Center": "Centered on the screen",
    "Light Glass": "Dark text for light wallpapers",
    "Neon Stroke": "Outlined text drawn line by line",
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
  "hide_when_no_lyrics": false,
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
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#1f4e8c"))
    p.drawRoundedRect(QRectF(4, 4, 56, 56), 10, 10)
    f = QFont()
    f.setPixelSize(36)
    p.setFont(f)
    p.setPen(QColor("#ffffff"))
    p.drawText(pm.rect(), Qt.AlignCenter, "♪")
    p.end()
    return QIcon(pm)


class LivePreviewWidget(QWidget):
    """Still preview of the chosen layout."""
    def __init__(self, state_dict, parent=None):
        super().__init__(parent)
        self.state = state_dict
        self.setMinimumSize(320, 280)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        s = self.state
        w, h = float(self.width()), float(self.height())
        light = s["color_mode"] == "light"
        pos = s["default_position"]
        ink = QColor("#15171a" if light else "#ffffff")
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#e8eaed" if light else "#2b2f36"))
        p.drawRoundedRect(QRectF(0, 0, w, h), 6, 6)

        def font(px, bold=False):
            f = QFont("Manrope")
            f.setPixelSize(px)
            f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Medium)
            return f

        def x_for(width):
            return 24.0 if pos == "left" else (w - width) / 2 if pos == "center" else w - 24 - width

        def line(text, y, px, alpha, bold=False):
            f = font(px, bold)
            c = QColor(ink)
            c.setAlphaF(alpha)
            p.setFont(f)
            p.setPen(c)
            p.drawText(QPointF(x_for(QFontMetricsF(f).horizontalAdvance(text)), y), text)

        cy = h * 0.42
        if s["show_context_lines"]:
            line("The previous line", cy - 34, 14, 0.4)
            line("The next line", cy + 34, 14, 0.4)
            if s["scroll_drum"]:
                line("An earlier line", cy - 58, 12, 0.2)
                line("A later line", cy + 56, 12, 0.2)

        words = ["The", " current", " lyric", " line"]
        f = font(22, True)
        fm = QFontMetricsF(f)
        x = x_for(fm.horizontalAdvance("".join(words)))
        if s["transition_effect"] == "stroke":
            path = QPainterPath()
            path.addText(QPointF(x, cy), f, "".join(words))
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(ink, 1.0))
            p.drawPath(path)
        else:
            p.setFont(f)
            for i, word in enumerate(words):
                c = QColor(ink)
                c.setAlphaF(0.4 if s["karaoke_enabled"] and i > 1 else 1.0)
                p.setPen(c)
                lift = 2 if s["karaoke_word_lift"] and i == 1 else 0
                p.drawText(QPointF(x, cy - lift), word)
                x += fm.horizontalAdvance(word)

        art = 34 if s["show_album_art"] else 0
        cw = 150 + art
        cx, top = x_for(cw), h - 76
        if s["credit_glass"]:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 200) if light else QColor(0, 0, 0, 90))
            p.drawRoundedRect(QRectF(cx - 8, top - 8, cw + 16, 52), 6, 6)
        if art:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#8a9099"))
            p.drawRoundedRect(QRectF(cx, top, 30, 30), 4, 4)
        for text, dy, px, alpha in (("Song title", 13, 12, 230), ("Artist name", 28, 11, 160)):
            c = QColor(ink)
            c.setAlpha(alpha)
            p.setPen(c)
            p.setFont(font(px))
            p.drawText(QPointF(cx + art + (6 if art else 0), top + dy), text)


# ---------------------------------------------------------------- installer worker

class InstallBridge(QObject):
    finished = Signal(bool, str)


# ---------------------------------------------------------------- setup wizard

QSS = """
QWidget#Root { background: #ffffff; }
QLabel, QCheckBox, QRadioButton { color: #1c1e21; font-size: 13px; }
QLabel#Muted { color: #5f6368; }
QLabel#Title { font-size: 20px; font-weight: 600; }
QLabel#Subtitle { color: #5f6368; }
QLabel#Section { font-weight: 600; }
QFrame#Side { background: #f4f5f6; border-right: 1px solid #dadce0; }
QFrame#Card { border: 1px solid #dadce0; border-radius: 6px; }
QPushButton { background: #ffffff; color: #1c1e21; border: 1px solid #c4c7cc;
    border-radius: 4px; padding: 6px 18px; min-height: 18px; }
QPushButton:hover { background: #f1f3f4; }
QPushButton:focus { border: 1px solid #1f4e8c; }
QPushButton#Primary { background: #1f4e8c; color: #ffffff; border-color: #1f4e8c; }
QPushButton#Primary:hover { background: #193f72; }
QPushButton:disabled { color: #9aa0a6; }
"""


class SetupWizard(QWidget):
    def __init__(self, initial_page=0):
        super().__init__()
        self.setObjectName("Root")
        self.setWindowTitle("LiveLyrics Setup")
        self.setWindowIcon(app_icon())
        self.resize(900, 620)
        self.setMinimumSize(820, 560)
        self.setStyleSheet(QSS)

        # Check before generating: a new config starts from Apple Music,
        # an existing one is loaded as it is
        had_config = CONFIG_PATH.exists()
        _ensure_config()
        self.state = dict(PRESETS["Apple Music"],
                          default_position="right", window_mode="auto")
        if had_config:
            saved = load_config()
            self.state.update({k: saved[k] for k in self.state if k in saved})
        self.install_bridge = InstallBridge()
        self.install_bridge.finished.connect(self._on_install_done)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        side = QFrame()
        side.setObjectName("Side")
        side.setFixedWidth(180)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(20, 24, 16, 20)
        sl.setSpacing(14)
        brand = QLabel("LiveLyrics")
        brand.setObjectName("Title")
        sl.addWidget(brand)
        sl.addSpacing(10)
        self.step_labels = [QLabel(n) for n in ("Welcome", "System check", "Appearance", "How to use", "Finish")]
        for lbl in self.step_labels:
            sl.addWidget(lbl)
        sl.addStretch(1)
        root.addWidget(side)

        outer = QVBoxLayout()
        outer.setContentsMargins(24, 20, 24, 18)
        root.addLayout(outer, 1)
        self.stack = QStackedWidget()
        for build in (self._build_welcome, self._build_checks, self._build_style,
                      self._build_tutorial, self._build_ready):
            self.stack.addWidget(build())
        outer.addWidget(self.stack, 1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        self.btn_back = QPushButton("Back")
        self.btn_back.clicked.connect(lambda: self.go(self.stack.currentIndex() - 1))
        foot.addWidget(self.btn_back)
        self.btn_next = QPushButton("Continue")
        self.btn_next.setObjectName("Primary")
        self.btn_next.clicked.connect(self._on_next)
        foot.addWidget(self.btn_next)
        outer.addLayout(foot)
        self.go(initial_page)

    def _page(self, title, subtitle):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(12)
        for text, name in ((title, "Title"), (subtitle, "Subtitle")):
            lbl = QLabel(text)
            lbl.setObjectName(name)
            lbl.setWordWrap(True)
            lay.addWidget(lbl)
        return w, lay

    def _build_welcome(self):
        w, lay = self._page("Set up LiveLyrics", f"LiveLyrics shows synced lyrics on your {PLATFORM_LABEL} desktop.")
        lbl = QLabel("Setup checks your system, lets you choose how lyrics look, and explains how to start and stop the app.")
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        lay.addStretch(1)
        return w

    # ---- Page 2: System Check
    def _build_checks(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 4)
        lay.setSpacing(12)

        t = QLabel("System check")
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
            missing_req = missing_req or (required and not ok)
            wrap = QWidget()
            r = QHBoxLayout(wrap)
            r.setContentsMargins(0, 3, 0, 3)
            r.addWidget(QLabel(label))
            r.addStretch(1)
            dl = QLabel(detail)
            color = "#5f6368" if ok or not required else "#b3261e"
            dl.setStyleSheet(f"color: {color};")
            r.addWidget(dl)
            self.checks_lay.addWidget(wrap)

        self.btn_install.setVisible(missing_req)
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
        importlib.invalidate_caches()
        self.install_status.setText(msg)
        self._populate_checks()

    # ---- Page 3
    def _build_style(self):
        w, lay = self._page("Appearance", "You can change these later from the tray menu.")
        body = QHBoxLayout()
        body.setSpacing(20)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(280)
        ctrl = QWidget()
        cl = QVBoxLayout(ctrl)
        cl.setContentsMargins(0, 0, 8, 0)

        def heading(text):
            lbl = QLabel(text)
            lbl.setObjectName("Section")
            cl.addWidget(lbl)

        heading("Preset")
        self.preset_group = QButtonGroup(self)
        self.preset_buttons = {}
        for name, blurb in PRESET_BLURBS.items():
            b = QRadioButton(name)
            b.setToolTip(blurb)
            b.clicked.connect(lambda _=False, n=name: self._select_preset(n))
            self.preset_group.addButton(b)
            self.preset_buttons[name] = b
            cl.addWidget(b)

        cl.addSpacing(8)
        heading("Layout")
        form = QFormLayout()
        self.combos = {}
        for label, key, options in (
            ("Position", "default_position", ("left", "center", "right")),
            ("Text", "color_mode", ("dark", "light")),
            ("Transition", "transition_effect", ("flow", "disintegrate", "stroke", "fade", "blur")),
        ):
            box = QComboBox()
            for o in options:
                text = {"dark": "White", "light": "Dark"}.get(o, o.title())
                box.addItem(text, o)
            box.setCurrentIndex(box.findData(self.state[key]))
            box.currentIndexChanged.connect(lambda _, k=key, b=box: self._set_state(k, b.currentData()))
            form.addRow(label, box)
            self.combos[key] = box
        cl.addLayout(form)

        cl.addSpacing(8)
        heading("Options")
        self.toggle_boxes = {}
        for label, key in (
            ("Scrolling lines", "scroll_drum"),
            ("Raise the word being sung", "karaoke_word_lift"),
            ("Album color background", "ambient_mesh"),
            ("Panel behind song details", "credit_glass"),
            ("Album art", "show_album_art"),
        ):
            cb = QCheckBox(label)
            cb.setChecked(bool(self.state[key]))
            cb.toggled.connect(lambda val, k=key: self._set_state(k, val))
            cl.addWidget(cb)
            self.toggle_boxes[key] = cb
        cl.addStretch(1)
        scroll.setWidget(ctrl)
        body.addWidget(scroll)
        self.preview = LivePreviewWidget(self.state)
        body.addWidget(self.preview, 1)
        lay.addLayout(body, 1)
        self._show_preset(self._matching_preset())
        return w

    def _matching_preset(self):
        found = [n for n, p in PRESETS.items() if all(self.state.get(k) == v for k, v in p.items())]
        return max(found, key=lambda n: len(PRESETS[n]), default=None)

    def _show_preset(self, name):
        self.selected_preset = name
        self.preset_group.setExclusive(False)
        for n, b in self.preset_buttons.items():
            b.setChecked(n == name)
        self.preset_group.setExclusive(True)

    def _select_preset(self, name):
        self.state.update(PRESETS[name])
        for key, box in self.combos.items():
            box.blockSignals(True)
            box.setCurrentIndex(box.findData(self.state[key]))
            box.blockSignals(False)
        for key, cb in self.toggle_boxes.items():
            cb.blockSignals(True)
            cb.setChecked(bool(self.state[key]))
            cb.blockSignals(False)
        self._show_preset(name)
        self.preview.update()

    def _set_state(self, key, val):
        self.state[key] = val
        if key == "karaoke_word_lift" and val:
            self.state["karaoke_enabled"] = True
        self._show_preset(self._matching_preset())
        self.preview.update()

    # ---- Page 4
    def _build_tutorial(self):
        w, lay = self._page("How to use", "The basics for starting, stopping and adjusting LiveLyrics.")
        if IS_WIN:
            start = "Double-click start.vbs to start. Double-click stop.vbs to stop."
            layer = "By default, lyrics sit on the desktop, behind your app windows."
        else:
            start = "Run ./setup.sh once, then ./start.sh to start. Run ./stop.sh to stop."
            layer = "By default, lyrics stay behind your app windows."
        for head, text in (
            ("Start and stop", start),
            ("Play music", "Play a song in any media player that reports to your system."),
            ("Tray menu", "Right-click the ♪ tray icon to change presets, position and effects, or to reopen setup."),
            ("Window layer", f"{layer} You can change this in the tray menu."),
            ("Configuration file", "Edit overlay_config.json, then choose Reload Config in the tray menu."),
        ):
            h = QLabel(head)
            h.setObjectName("Section")
            b = QLabel(text)
            b.setObjectName("Muted")
            b.setWordWrap(True)
            lay.addWidget(h)
            lay.addWidget(b)
        lay.addStretch(1)
        return w

    # ---- Page 5
    def _build_ready(self):
        w, lay = self._page("Finish setup", "Your choices will be saved to overlay_config.json.")
        self.summary_lbl = QLabel()
        lay.addWidget(self.summary_lbl)
        self.chk_launch = QCheckBox("Start LiveLyrics now")
        self.chk_launch.setChecked(True)
        lay.addWidget(self.chk_launch)
        lay.addStretch(1)
        return w

    def _update_summary(self):
        s = self.state
        rows = (("Preset", self.selected_preset or "Custom"),
                ("Position", s["default_position"].title()),
                ("Text", "Dark" if s["color_mode"] == "light" else "White"),
                ("Transition", s["transition_effect"].title()))
        self.summary_lbl.setText("<table cellpadding='4'>" + "".join(
            f"<tr><td width='110'>{k}</td><td>{v}</td></tr>" for k, v in rows) + "</table>")

    # ---- navigation
    def go(self, idx):
        idx = max(0, min(self.stack.count() - 1, idx))
        self.stack.setCurrentIndex(idx)
        for i, lbl in enumerate(self.step_labels):
            style = "color: #1f4e8c; font-weight: 600;" if i == idx else "color: #5f6368;"
            lbl.setStyleSheet(style)
        self.btn_back.setVisible(idx > 0)
        last = idx == self.stack.count() - 1
        if last:
            self._update_summary()
        self.btn_next.setText("Finish" if last else "Continue")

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
                QMessageBox.warning(self, "LiveLyrics did not start",
                                    f"Your settings were saved.\n\n{exc}")
                return
        self.close()


def main():
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setPalette(QPalette(QColor("#ffffff"), QColor("#ffffff")))
    for fp in sorted(FONT_DIR.glob("Manrope*.ttf")):
        QFontDatabase.addApplicationFont(str(fp))
    wiz = SetupWizard()
    wiz.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
