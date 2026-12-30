#!/usr/bin/env python3
"""Cross-platform (PySide6) port of lyrics-overlay.py.

    pip install PySide6 websockets numpy
    Windows: pip install winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Media.Control

    python overlay.py [--position left|center|right] [--top|--desktop|--bottom] [--backend ws://host:port]
Start server.py first. On Windows the default is Rainmeter-style: the overlay
sits on the desktop, just above the icons and behind other windows; --top
floats it above everything instead.
Position and window mode come from overlay_config.json (default_position /
window_mode), overridable per-launch with --position/--top/--desktop/--bottom,
and movable live from the tray menu. No state files are used.
"""
import argparse, asyncio, json, os, queue, signal, sys, tempfile, threading, time
from pathlib import Path

import numpy as np
import websockets
from PySide6.QtCore import QLockFile, QObject, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QFontDatabase, QFontMetricsF, QIcon,
                           QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRegion)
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


def _strip_json_comments(text):
    """Blank out // and /* */ comments (string-aware: ws:// URLs survive),
    preserving newlines so JSON error line numbers stay meaningful."""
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
    """Load human-editable overlay config from overlay_config.json (next to this script).
    The file may contain // comments (JSONC-style); they are stripped before parsing."""
    cfg_path = Path(__file__).parent / "overlay_config.json"
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.loads(_strip_json_comments(f.read()))
    cfg["font_weight"] = FONT_WEIGHT_MAP.get(cfg.get("font_weight", "Light"), QFont.Weight.Light)
    return cfg


cfg = load_config()

BACKEND = cfg["backend"]
FONT_SOURCE = str(cfg.get("font_source", "bundled")).lower()
FONT_FAMILY = "Manrope" if FONT_SOURCE == "bundled" else cfg["font_family"]
FONT_WEIGHT = cfg["font_weight"]
POSITIONS = tuple(cfg["positions"])
DEFAULT_POSITION = cfg["default_position"]
EDGE_PADDING = cfg["edge_padding"]
X_OFFSET = cfg["x_offset"]
Y_OFFSET = cfg["y_offset"]
WINDOW_MODES = ("top", "desktop", "bottom")
WINDOW_MODE = str(cfg.get("window_mode", "auto")).lower()

WRAPPED = dict(cfg["styles"]["wrapped"])
CLASSIC = dict(cfg["styles"]["classic"])

COLOR_MODE = str(cfg.get("color_mode", "dark")).lower()
TEXT_RGB = (0, 0, 0) if COLOR_MODE == "light" else (255, 255, 255)
TEXT_OPACITY = cfg["text_opacity"]
GHOST_OPACITY = cfg["ghost_opacity"]
TRANSITION_EFFECT = cfg["transition_effect"]
FADE_OUT_MS = cfg["fade_out_ms"]
FADE_IN_MS = cfg["fade_in_ms"]
OUT_MS = cfg["out_ms"]
IN_MS = cfg["in_ms"]
TILE = cfg["tile"]
SHOW_CREDIT_LINE = cfg.get("show_credit_line", True)
SHOW_CREDIT_LINE = SHOW_CREDIT_LINE if isinstance(SHOW_CREDIT_LINE, bool) else str(SHOW_CREDIT_LINE).lower() in ("true", "yes", "1", "on")
SUB_OPACITY = cfg["sub_opacity"]
SUB_FRACTION = cfg["sub_fraction"]
SUB_MARGIN = cfg["sub_margin"]
SECOND_MARGIN = cfg["second_margin"]
SECOND_SLIDE = cfg["second_slide"]
SECOND_DURATION = cfg["second_duration"]
SECOND_SIZE = cfg["second_size"]
CREDIT_MOVE_MS = cfg.get("credit_move_ms", 300)
STROKE_OUT_MS = cfg.get("stroke_out_ms", 300)
STROKE_MS = cfg.get("stroke_ms", 1400)
STROKE_OVERLAP_AT = cfg.get("stroke_overlap_at", 0.8)
STROKE_WIDTH = cfg.get("stroke_width", 1.5)
STROKE_DELAY_MS = cfg.get("stroke_delay_ms", 180)
STROKE_SETTLE_MS = cfg.get("stroke_settle_ms", 300)
STROKE_MIN_MS = cfg.get("stroke_min_ms", 200)


def _text_color(alpha=255):
    return QColor(TEXT_RGB[0], TEXT_RGB[1], TEXT_RGB[2], alpha)


def font(size, weight=FONT_WEIGHT):
    f = QFont(FONT_FAMILY)
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


def default_window_mode():
    return "desktop" if sys.platform == "win32" else "bottom"


class LyricState:
    """Returns (text, ghost); suppresses the old track's line after a song change."""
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


# ---------------------------------------------------------------- media state

_win_manager = None


async def media_state():
    """'playing' / 'paused' / 'stopped', or None if the OS can't be asked."""
    global _win_manager
    try:
        if sys.platform == "win32":
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
            if _win_manager is None:
                _win_manager = await asyncio.wait_for(Manager.request_async(), 2)
            manager = _win_manager
            found = {s.get_playback_info().playback_status for s in manager.get_sessions()}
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
    """Drain play/pause clicks from the overlay thread: one short
    /control websocket per action, via the server's existing protocol.
    Polls non-blockingly: a blocking to_thread(queue.get) leaves a
    non-daemon pool worker that hangs interpreter shutdown forever."""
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
    while not _stopped():
        try:
            async with websockets.connect(url + "/poll", ping_interval=20, close_timeout=2) as ws:
                while not _stopped():
                    await ws.send(json.dumps({"globalMode": True}))
                    data = json.loads(await ws.recv())
                    lyrics, track, player = (data.get(k) or {} for k in ("lyrics", "track", "player"))
                    if time.monotonic() - checked >= 1.0:
                        cached, checked = await media_state(), time.monotonic()
                    status = str(data.get("playback_status", "")).lower()
                    state = cached or ("playing" if status == "playing" else "stopped")
                    key = (player.get("identity"), track.get("title"), track.get("artist"))
                    text, ghost = lyric_state.update(key, lyrics.get("current_lyric"), state)
                    second_text = " ".join((lyrics.get("second_lyric") or "").split())
                    bridge.poll.emit(dict(
                        text=text, ghost=ghost, playing=state == "playing",
                        position=data.get("position_ms") or 0,     # microseconds, despite the name
                        next=" ".join((lyrics.get("next_lyric") or "").split()),
                        next_start=lyrics.get("next_start_us") or 0,
                        second=second_text,
                        credit=(lyrics.get("title") or "", lyrics.get("artist") or "")))
                    await asyncio.sleep(0.25 if state != "stopped" else 1.0)
        except Exception as exc:
            if _stopped():
                break
            print(f"lyrics-overlay: backend: {exc!r}", file=sys.stderr)
            bridge.poll.emit(dict(text="", ghost=False, playing=False, position=0,
                                  next="", next_start=0, second="", credit=("", "")))
            for _ in range(12):
                if _stopped():
                    break
                await asyncio.sleep(0.25)


# -------------------------------------------------------------------- overlay

def _flags_for_mode(mode):
    layer = {"top": Qt.WindowStaysOnTopHint, "bottom": Qt.WindowStaysOnBottomHint}.get(mode, 0)
    return Qt.FramelessWindowHint | Qt.Tool | layer | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus



class Overlay(QWidget):
    def __init__(self, window_mode="bottom", position=None, on_control=None):
        self.window_mode = window_mode if window_mode in WINDOW_MODES else default_window_mode()
        self._initial_position = position if position in POSITIONS else (DEFAULT_POSITION if DEFAULT_POSITION in POSITIONS else "right")
        super().__init__(None, _flags_for_mode(self.window_mode))
        self._desktop_offset = (0, 0)
        self._view_w = None
        self._view_h = None
        self._closing = False
        self.pos_base_us = None
        self.pos_started = 0.0
        self.pos_playing = False
        self.next_start_us = 0
        self.pre_text = self.pre_image = self.pre_particles = None
        self.stroke = False
        self.stroke_hold = False
        self.stroke_delay_end = 0.0
        self.stroke_dur_ms = STROKE_MS
        self.line_start_us = 0
        self.last_interval_us = 0
        self.stroke_path = None
        self.stroke_contours = []
        self.stroke_len = 0.0
        self.stroke_started = 0.0
        self.stroke_eased = 0.0
        self.fade_image = None
        self.fade_opacity = self.fade_from = 0.0
        self.fade_started = 0.0
        self.fade_dur = 0.0
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.position = self._initial_position
        self.screen_rect = None
        self.shown = self.pending = self.next_text = ""
        self.image = self.particles = None
        self.opacity = self.target = self.start_opacity = self.sub_opacity = 0.0
        self.phase, self.started, self.effect = "idle", 0.0, False
        self.credit = ("", "")
        # animated (top, font size) of the credit line; None = not placed yet
        self.credit_pos = self.credit_from = self.credit_goal = None
        self.credit_move_started = 0.0
        self.second_image = None
        self.second_text = ""
        self.second_pending = ""
        self.second_opacity = self.second_y = 0.0
        self.second_phase, self.second_started = "idle", 0.0
        self.last = None

        self.anim = QTimer(self, interval=16, timerType=Qt.PreciseTimer)
        self.anim.timeout.connect(self.tick)
        self.next_timer = QTimer(self, singleShot=True, timerType=Qt.PreciseTimer)
        self.next_timer.timeout.connect(self.fire_next)
        self.watch = QTimer(self, interval=400)
        self.watch.timeout.connect(self.place)
        self.watch.start()
        self.place()

    # ---- placement and layout
    def style_(self):
        return CLASSIC if self.position == "center" else WRAPPED

    def band(self):
        return int(self.screen_rect.width() * self.style_()["width"])

    def set_position(self, name):
        """Move live (tray menu); temporary until restart, which returns
        to the config's default_position."""
        if name in POSITIONS and name != self.position:
            self.position = name
            self.place(force=True)

    def resizeEvent(self, event):
        # Only record the actual size here; relayout happens on the watch
        # tick. Calling place()/setGeometry synchronously during a resize
        # races Qt's paint flush and can segfault in the Wayland backing
        # store (observed on shutdown).
        super().resizeEvent(event)
        if self._closing:
            return
        sz = event.size()
        self._view_w, self._view_h = sz.width(), sz.height()

    def place(self, force=False):
        if self._closing:
            return
        screen = QApplication.primaryScreen()
        avail = screen.geometry() if screen is not None else QRectF(0, 0, 1920, 1080)
        # Layout against the actual mapped size when the compositor gave us
        # something other than fullscreen (e.g. niri tiling this window):
        # requesting fullscreen is still attempted below, but band/anchor
        # math must match the surface we actually paint on.
        rect = QRectF(0, 0, self._view_w, self._view_h) if self._view_w else avail
        if not force and rect == self.screen_rect:
            return
        self.screen_rect = rect
        self.credit_pos = None
        # Request fullscreen only before the first map: once composited,
        # resizing under Qt's paint flush can segfault in the Wayland
        # backing store, and the compositor owns the size anyway.
        if self._view_w is None or not self.isVisible():
            ox, oy = self._desktop_offset
            self.setGeometry(avail.x() - ox, avail.y() - oy, avail.width(), avail.height())
        self.image = self.render_text(self.shown)
        self.particles = None
        self.pre_text = self.pre_image = self.pre_particles = None
        self.stroke_path = None
        self.stroke_contours = []
        if self.stroke or self.stroke_hold:
            # Layout changed under a running reveal: cancel it cleanly and
            # show the filled line rather than stranding the animation.
            self.stroke = False
            self.stroke_hold = False
            if self.phase == "in":
                self.phase = "idle"
                self.opacity = self.target
        self.fade_image = None
        self.fade_opacity = 0.0
        self.update()

    def apply_window_mode(self, mode):
        if mode == self.window_mode or mode not in WINDOW_MODES:
            return
        self.hide()
        if sys.platform == "win32" and self.window_mode == "desktop":
            self.detach_from_desktop()
        self.window_mode = mode
        if mode != "desktop":
            self._desktop_offset = (0, 0)
        self.setWindowFlags(_flags_for_mode(mode))
        self.show()
        if mode == "desktop" and sys.platform == "win32" and not self.attach_to_desktop():
            self.window_mode = "desktop"  # force the flag swap below to bottom
            self.hide()
            self.window_mode = "bottom"
            self._desktop_offset = (0, 0)
            self.setWindowFlags(_flags_for_mode("bottom"))
            self.show()
        self.place(force=True)

    @staticmethod
    def _user32():
        """Private user32 handle with declared signatures (Windows only), so
        64-bit handles aren't squeezed through ctypes' default C int."""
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
        # 32-bit user32 has no *LongPtrW exports
        get_long = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
        set_long = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
        sig(get_long, wt.LPARAM, wt.HWND, ctypes.c_int)
        sig(set_long, wt.LPARAM, wt.HWND, ctypes.c_int, wt.LPARAM)
        u.get_long, u.set_long = get_long, set_long
        return u

    def attach_to_desktop(self):
        """Rainmeter-style: stay a top-level window (Qt's transparent drawing
        didn't show up as a child of the 24H2 desktop), but make the desktop
        our owner. Windows keeps an owned window above its owner, so we sit
        just over the icons and behind app windows. Requires a shown window.
        False on failure."""
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes as wt
            user32 = self._user32()
            # The owner is whichever window holds the icons: Progman, or on
            # some setups a top-level WorkerW.
            host = user32.FindWindowW("Progman", None)
            if not (host and user32.FindWindowExW(host, None, "SHELLDLL_DefView", None)):
                proc_type = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
                found = []

                def enum_proc(hwnd, _lparam):
                    if user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None):
                        found.append(hwnd)
                    return True

                user32.EnumWindows(proc_type(enum_proc), 0)
                host = found[0] if found else host
            if not host:
                return False
            hwnd = int(self.winId())
            GWLP_HWNDPARENT, HWND_BOTTOM = -8, 1
            user32.set_long(hwnd, GWLP_HWNDPARENT, host)  # sets the owner
            SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
            return bool(user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0,
                                            SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE))
        except Exception as exc:
            print(f"lyrics-overlay: desktop attach: {exc!r}", file=sys.stderr)
            return False

    def detach_from_desktop(self):
        """Undo attach_to_desktop, so the other window modes work again."""
        if sys.platform != "win32":
            return
        self._user32().set_long(int(self.winId()), -8, 0)

    def current_position_us(self):
        if self.pos_base_us is None:
            return None
        if not self.pos_playing:
            return self.pos_base_us
        return self.pos_base_us + int((time.monotonic() - self.pos_started) * 1_000_000)

    def _lead_ms(self, nominal=False):
        """How long before a line's timestamp a swap should start so the new
        line forms on the boundary, per effect. nominal=True ignores the
        transient opacity (used when fitting durations mid-reveal)."""
        if self.opacity <= 0 and not nominal:
            return 0
        if TRANSITION_EFFECT == "disintegrate":
            return OUT_MS
        if TRANSITION_EFFECT == "stroke":
            return int(STROKE_OUT_MS * STROKE_OVERLAP_AT)
        return FADE_OUT_MS

    def fire_next(self):
        if not self.next_text or self.next_text == self.pending:
            return
        lead_ms = self._lead_ms()
        pos = self.current_position_us()
        if pos is None:
            return
        expected = self.next_start_us - lead_ms * 1000
        if abs(pos - expected) > 700_000:
            return  # seeked/stale schedule; next poll reschedules
        self.show_line(self.next_text, TEXT_OPACITY)

    def wrap(self, text, size):
        fm, lines = QFontMetricsF(font(size)), []
        for word in text.split():
            if lines and fm.horizontalAdvance(" ".join(lines[-1] + [word])) <= self.band():
                lines[-1].append(word)
            else:
                lines.append([word])
        return lines

    def scrap(self, text, size):
        lines = self.wrap(text, size)
        if len(lines) < 2:
            return False
        last = lines[-1]
        return (len(last) <= 2 or
                QFontMetricsF(font(size)).horizontalAdvance(" ".join(last)) < self.band() * 0.5)

    def fit(self, text):
        s = self.style_()
        size = s["base"]
        if not s["wrap"]:
            while size > s["min"] and QFontMetricsF(font(size)).horizontalAdvance(text) > self.band():
                size -= s["step"]
            return size, [text]
        if self.scrap(text, size):
            count = len(self.wrap(text, size))
            for smaller in range(size - s["step"], s["min"], -s["step"]):
                if len(self.wrap(text, smaller)) < count and not self.scrap(text, smaller):
                    size = smaller
                    break
        return size, [" ".join(line) for line in self.wrap(text, size)]

    def align_x(self, width, avail):
        return {"left": 0, "center": (avail - width) / 2, "right": avail - width}[self.position]

    def render_text(self, text):
        """White text block; used both for display and as the particle source."""
        if not text:
            return None
        size, lines = self.fit(text)
        fm = QFontMetricsF(font(size))
        step = fm.height() * self.style_()["line"]
        width, height = self.band(), int(step * (len(lines) - 1) + fm.height()) + 6
        dpr = self.devicePixelRatioF()
        image = QImage(int(width * dpr), int(height * dpr), QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(font(size))
        p.setPen(_text_color())
        for i, line in enumerate(lines):
            x = self.align_x(fm.horizontalAdvance(line), width)
            p.drawText(QPointF(x, 3 + fm.ascent() + i * step), line)
        p.end()
        return image

    def make_stroke_path(self, text):
        """Glyph outlines for `text` laid out exactly like render_text, as
        a combined QPainterPath plus its total contour length, and the
        per-contour split. Qt restarts dash patterns at every subpath, so
        a single long dash would draw every glyph contour at once; the
        reveal instead spends a length budget contour by contour."""
        if not text:
            return None, 0.0, []
        size, lines = self.fit(text)
        fm = QFontMetricsF(font(size))
        step = fm.height() * self.style_()["line"]
        width = self.band()
        path = QPainterPath()
        for i, line in enumerate(lines):
            x = self.align_x(fm.horizontalAdvance(line), width)
            path.addText(QPointF(x, 3 + fm.ascent() + i * step), font(size), line)
        try:
            total = path.length()
        except Exception:
            total = 0.0
        if total <= 0:
            return None, 0.0, []
        # Per-contour polygons (PySide path elements expose no curve
        # control points, so contours can't be rebuilt exactly; flattened
        # polygons at this pen width are indistinguishable). Each entry:
        # (full polyline path, points, perimeter length).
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
            clen = sum(((b.x() - a.x()) ** 2 + (b.y() - a.y()) ** 2) ** 0.5 for a, b in segs)
            if clen > 0:
                contours.append((full, pts, clen))
        if contours:
            total = sum(c[2] for c in contours)  # budget in polygon lengths
        return path, total, contours

    def _stroke_segments(self, eased):
        """(full_path, points, fraction) pieces to stroke for reveal
        progress: fully drawn contours plus at most one partial."""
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
        """Polyline of the first `dist` units along a contour polygon."""
        p = QPainterPath()
        p.moveTo(pts[0])
        segs = list(zip(pts, pts[1:]))
        if pts[-1] != pts[0]:
            segs.append((pts[-1], pts[0]))
        for a, b in segs:
            if dist <= 0:
                break
            seglen = ((b.x() - a.x()) ** 2 + (b.y() - a.y()) ** 2) ** 0.5
            if seglen <= 0:
                continue
            if dist >= seglen:
                p.lineTo(b)
                dist -= seglen
            else:
                t = dist / seglen
                p.lineTo(QPointF(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t))
                dist = 0
        return p

    def _stroke_progress(self):
        if not self.stroke or self.stroke_path is None or self.stroke_len <= 0 or self.stroke_dur_ms <= 0:
            return 0.0, 0.0
        raw = min(1.0, max(0.0, (time.monotonic() - self.stroke_started) / (self.stroke_dur_ms / 1000)))
        return raw, 1.0 - (1.0 - raw) ** 2

    def _fit_stroke_duration(self):
        """Target reveal duration for this line: STROKE_MS (slowest/current
        speed) when the line is long enough, scaled down so draw + delay +
        settle finish before the next line's transition. The successor's
        start comes from the latest poll, or predicted from the previous
        line interval when it isn't known yet (anticipated transitions)."""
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
        trigger_mono = time.monotonic() + ((succ - pos) / 1000 - lead) / 1000
        avail_ms = (trigger_mono - self.stroke_started) * 1000 - (STROKE_DELAY_MS + STROKE_SETTLE_MS)
        return min(STROKE_MS, max(STROKE_MIN_MS, avail_ms))

    def _smooth_stroke_duration(self):
        """Ease the effective duration toward the fitted target a bounded
        step per tick, preserving raw progress, so the pen accelerates
        gradually instead of jumping when the successor becomes known."""
        if not self.stroke or self.phase != "in":
            return
        target = self._fit_stroke_duration()
        if abs(target - self.stroke_dur_ms) < 1:
            return
        # Proportional approach: pen velocity changes by a fixed ratio per
        # tick (smooth acceleration), converging in ~0.5s.
        new_dur = self.stroke_dur_ms + (target - self.stroke_dur_ms) * 0.12
        if abs(target - self.stroke_dur_ms) < 10:
            new_dur = target
        now = time.monotonic()
        raw = min(1.0, max(0.0, (now - self.stroke_started) / (self.stroke_dur_ms / 1000))) if self.stroke_dur_ms > 0 else 0.0
        self.stroke_dur_ms = new_dur
        self.stroke_started = now - raw * (new_dur / 1000)

    def _stroke_hold_t(self):
        """0 during the post-stroke delay, then 0..1 across the settle
        fade where the outline crossfades into the real text."""
        if STROKE_SETTLE_MS <= 0:
            return 1.0
        return min(1.0, max(0.0, (time.monotonic() - self.stroke_delay_end) / (STROKE_SETTLE_MS / 1000)))

    def draw_stroke(self, p, origin):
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
        # Outline stays at full strength while drawing and through the
        # delay, then fades out exactly as the real text fades in.
        alpha = min(1.0, TEXT_OPACITY * 1.15) * (1.0 - fade)
        pen = QPen(_text_color(int(255 * alpha)))
        pen.setWidthF(STROKE_WIDTH)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        segments = list(self._stroke_segments(eased))
        p.save()
        p.translate(origin)
        p.setOpacity(1.0)
        p.setBrush(Qt.NoBrush)
        for full, pts, frac in segments:
            if frac is None:
                p.strokePath(full, pen)
            else:
                clen = full.length()
                p.strokePath(self._poly_partial(pts, frac * clen), pen)
        p.restore()

    def render_second(self, text):
        """Second (backup-singer) line rendered at credit-line size."""
        if not text:
            return None
        size = max(14, min(26, round(self.style_()["base"] * SECOND_SIZE)))
        size, lines = self.fit_width(text, size)
        fm = QFontMetricsF(font(size))
        step = fm.height() * 1.0
        width = self.band()
        height = int(step * (len(lines) - 1) + fm.height()) + 6
        dpr = self.devicePixelRatioF()
        image = QImage(int(width * dpr), int(height * dpr), QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(font(size))
        p.setPen(_text_color())
        for i, line in enumerate(lines):
            x = self.align_x(fm.horizontalAdvance(line), width)
            p.drawText(QPointF(x, 3 + fm.ascent() + i * step), line)
        p.end()
        return image

    def fit_width(self, text, size):
        lines = self.wrap(text, size)
        while len(lines) > 1 and size > 12:
            size -= 1
            lines = self.wrap(text, size)
        return size, [" ".join(line) for line in lines]

    def anchor_x(self):
        width = self.screen_rect.width()
        band = self.band()
        return {"left": int(width * EDGE_PADDING),
                "center": (width - band) // 2 + X_OFFSET,
                "right": width - int(width * EDGE_PADDING) - band}[self.position]

    def origin(self, image):
        height = image.height() / image.devicePixelRatio()
        sub = SUB_MARGIN + 24 if SHOW_CREDIT_LINE and any(self.credit) else 0
        return QPointF(self.anchor_x(), (self.height() - height - sub) / 2 + Y_OFFSET)

    def _step_credit(self):
        """Glide the credit line toward its place under the current lyric.
        True while it is still moving."""
        if self.image is None or not SHOW_CREDIT_LINE or not any(self.credit):
            return False  # no line to sit under: stay put while fading out
        height = self.image.height() / self.image.devicePixelRatio()
        goal = (self.origin(self.image).y() + height + SUB_MARGIN, self._credit_layout()[2])
        now = time.monotonic()
        if self.credit_pos is None or self.sub_opacity <= 0.01 or CREDIT_MOVE_MS <= 0:
            self.credit_pos = self.credit_from = self.credit_goal = goal  # invisible: just place it
            return False
        if goal != self.credit_goal:
            self.credit_from, self.credit_goal, self.credit_move_started = self.credit_pos, goal, now
        t = min(1.0, (now - self.credit_move_started) / (CREDIT_MOVE_MS / 1000))
        k = self.ease(t)
        self.credit_pos = tuple(a + (b - a) * k for a, b in zip(self.credit_from, self.credit_goal))
        return self.credit_pos != self.credit_goal and t < 1

    def ease(self, t):
        return t * t * (3 - 2 * t)

    def ease_in(self, t):
        return t * t * t

    def ease_out(self, t):
        return 1 - (1 - t) * (1 - t) * (1 - t)

    def second_origin(self, image):
        height = image.height() / image.devicePixelRatio()
        main = self.origin(self.image) if self.image else QPointF(self.anchor_x(), self.height() / 2)
        return QPointF(self.anchor_x(), main.y() - height - SECOND_MARGIN + self.second_y)

    # ---- particles
    def make_particles(self, image):
        dpr = image.devicePixelRatio()
        cell = max(1, round(TILE * dpr))
        h, w = image.height(), image.width()
        raw = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())
        alpha = np.pad(raw[:, 3:w * 4:4], ((0, -h % cell), (0, -w % cell)))
        counts = (alpha.reshape(alpha.shape[0] // cell, cell, -1, cell) > 48).sum(axis=(1, 3))
        rows, cols = np.nonzero(counts)
        n = len(rows)
        rng = np.random.default_rng()
        x, y = (cols + 0.5) * cell / dpr, (rows + 0.5) * cell / dpr
        dx, dy = x - w / dpr / 2, y - h / dpr / 2
        length = np.hypot(dx, dy) + 1e-6
        dist = length / (np.hypot(w, h) / dpr / 2)
        ux = dx / length + rng.uniform(-0.5, 0.5, n)
        uy = dy / length + rng.uniform(-0.5, 0.5, n)
        norm = (np.hypot(ux, uy) + 1e-6) / (18 + dist * 118)
        threshold = (1 - dist) * 0.5 + rng.random(n) * 0.8
        grain = rng.uniform(0.7, 1.0, n)
        dot = TILE * (0.45 + 0.35 * counts[rows, cols] / cell ** 2) * (0.8 + 0.3 * grain)
        return (x - dot / 2, y - dot / 2, dot, threshold * 0.45, 0.88 + threshold * 0.12,
                ux / norm, uy / norm, grain)

    def draw_particles(self, p, progress):
        x, y, dot, start, end, tx, ty, grain = self.particles
        if self.phase == "out":
            t = progress * progress * (3 - 2 * progress)
            local = np.clip((t - start) * 1.818, 0, 1)
            alpha = TEXT_OPACITY * min(1, progress / 0.25) * (1 - local) ** 2 * grain
            drift = local ** 2
        else:
            drift = np.clip(1 - progress / end, 0, 1) ** 3
            fade = 1 - min(1, max(0, (progress - 0.875) / 0.125))
            alpha = TEXT_OPACITY * fade * (0.3 + 0.7 * progress) * grain
        origin = self.origin(self.image)
        px, py = origin.x() + x + tx * drift, origin.y() + y + ty * drift
        keys = np.rint(alpha * 24).astype(int)
        p.setPen(Qt.NoPen)
        for key in np.unique(keys[keys > 0]):
            m = keys == key
            p.setBrush(_text_color(int(255 * min(1, key / 24))))
            p.drawRects([QRectF(a, b, s, s) for a, b, s in
                         zip(px[m].tolist(), py[m].tolist(), dot[m].tolist())])

    # ---- transitions
    def apply(self, text):
        self.shown = text
        if text == self.pre_text and self.pre_image is not None:
            self.image = self.pre_image
        else:
            self.image = self.render_text(text)
        self.particles = None

    def begin(self, phase):
        # Build particles/stroke path before stamping the start time, so
        # the scan doesn't eat into the phase (except pre-built sets).
        if self.effect and self.image is not None:
            if phase == "in" and self.pre_particles is not None and self.pre_text == self.pending:
                self.particles = self.pre_particles
            else:
                self.particles = self.make_particles(self.image)
        if self.stroke and phase == "in":
            self.stroke_path, self.stroke_len, self.stroke_contours = self.make_stroke_path(self.shown)
            if self.stroke_path is None:
                self.stroke = False
        self.pre_text = self.pre_image = self.pre_particles = None
        self.phase, self.started = phase, time.monotonic()
        if self.stroke and phase == "in":
            # Reveal begins STROKE_OVERLAP_AT into the old line's fade, so
            # the fade and the stroke draw run at the same time.
            self.stroke_started = (self.fade_started + STROKE_OVERLAP_AT * self.fade_dur
                                   if self.fade_image is not None else self.started)
            self.stroke_eased = 0.0
            self.opacity = 0.0
            self.stroke_dur_ms = self._fit_stroke_duration()
        self.start_opacity = self.opacity
        self.anim.start()

    def show_line(self, text, target):
        if text == self.pending and target == self.target:
            return
        swap = text != self.shown
        self.pending, self.target = text, target
        self.particles = None
        self.effect = TRANSITION_EFFECT == "disintegrate" and swap and target == TEXT_OPACITY
        self.stroke_hold = False
        self.stroke = TRANSITION_EFFECT == "stroke" and swap and target == TEXT_OPACITY and bool(text)
        if swap and target == TEXT_OPACITY:
            now_us = self.current_position_us() or 0
            if self.line_start_us and now_us > self.line_start_us:
                self.last_interval_us = now_us - self.line_start_us
            self.line_start_us = now_us
        if self.stroke and self.shown and self.opacity > 0:
            # Old line keeps fading on a background layer while the new
            # line's stroke reveal starts over it (see begin()).
            self.fade_image, self.fade_from = self.image, self.opacity
            self.fade_opacity = self.opacity
            self.fade_started = time.monotonic()
            self.fade_dur = STROKE_OUT_MS / 1000
            self.apply(text)
            self.begin("in")
        elif swap and self.shown and self.opacity > 0:
            self.begin("out")
        else:
            if swap:
                self.apply(text)
            self.begin("in")

    def duration(self):
        if self.phase == "out":
            return (OUT_MS if self.effect else FADE_OUT_MS) / 1000
        if self.stroke:
            return self.stroke_dur_ms / 1000
        return (IN_MS if self.effect else FADE_IN_MS) / 1000

    def progress(self):
        return min(1.0, (time.monotonic() - self.started) / self.duration())

    def tick(self):
        if self.fade_image is not None:
            ft = (time.monotonic() - self.fade_started) / self.fade_dur if self.fade_dur > 0 else 1.0
            if ft >= 1:
                self.fade_image = None
                self.fade_opacity = 0.0
            else:
                self.fade_opacity = self.fade_from * max(0.0, 1.0 - ft)
        if self.stroke_hold and self.phase == "in":
            # Pen finished: outline holds for STROKE_DELAY_MS, then the
            # real text fades in as the outline fades out (see draw_stroke).
            ft = self._stroke_hold_t()
            self.opacity = self.target * (ft * ft * (3 - 2 * ft))
            if ft >= 1:
                self.opacity = self.target
                self.phase, self.particles, self.effect = "idle", None, False
                self.stroke_hold, self.stroke_path, self.stroke_contours = False, None, []
        elif self.stroke and self.phase == "in":
            self._smooth_stroke_duration()
            raw, eased = self._stroke_progress()
            self.stroke_eased = eased
            self.opacity = 0.0  # real text stays hidden until after the delay
            if raw >= 1:
                self.stroke = False
                self.stroke_hold = True
                self.stroke_delay_end = time.monotonic() + STROKE_DELAY_MS / 1000
        elif self.phase != "idle":
            progress = self.progress()
            goal = 0.0 if self.phase == "out" else self.target
            self.opacity = self.start_opacity + (goal - self.start_opacity) * progress
            if progress >= 1:
                if self.phase == "out":
                    self.apply(self.pending)
                    self.begin("in")
                else:
                    self.phase, self.particles, self.effect = "idle", None, False
            elif self.phase == "out" and self.effect and self.pending and progress >= 0.25 and self.pre_text != self.pending:
                # Pre-build the incoming line's tiles during the out phase
                # (GTK parity: worker thread there, GUI thread here) so the
                # out->in switch frame doesn't stall on render+scan.
                self.pre_image = self.render_text(self.pending)
                self.pre_particles = self.make_particles(self.pre_image) if self.pre_image is not None else None
                self.pre_text = self.pending
        if self.second_phase == "in":
            progress = min(1.0, (time.monotonic() - self.second_started) / SECOND_DURATION)
            t = self.ease_out(progress)
            self.second_opacity = TEXT_OPACITY * t
            self.second_y = SECOND_SLIDE * (1 - t)
            if progress >= 1:
                self.second_opacity = TEXT_OPACITY
                self.second_y = 0.0
                if self.second_pending:
                    self.second_phase = "out"
                    self.second_started = time.monotonic()
                else:
                    self.second_phase = "idle"
        elif self.second_phase == "out":
            progress = min(1.0, (time.monotonic() - self.second_started) / SECOND_DURATION)
            t = self.ease_in(progress)
            self.second_opacity = TEXT_OPACITY * (1 - t)
            self.second_y = SECOND_SLIDE * t
            if progress >= 1:
                if self.second_pending:
                    self.second_text = self.second_pending
                    self.second_pending = ""
                    self.second_image = self.render_second(self.second_text)
                    self.second_phase = "in"
                    self.second_started = time.monotonic()
                    self.second_opacity = 0.0
                    self.second_y = SECOND_SLIDE
                else:
                    self.second_image = None
                    self.second_text = ""
                    self.second_opacity = 0.0
                    self.second_y = 0.0
                    self.second_phase = "idle"
        moving = self._step_credit()
        live = any(self.credit) and (self.pending or self.shown)
        goal = self.target * SUB_OPACITY if live else 0.0
        self.sub_opacity += (goal - self.sub_opacity) * 0.25
        if abs(goal - self.sub_opacity) < 0.01:
            self.sub_opacity = goal
            if self.phase == "idle" and self.second_phase == "idle" and self.fade_image is None and not moving:
                self.anim.stop()
        self.update()

    def on_poll(self, d):
        # Re-anchor the extrapolated position clock every poll (position is
        # microseconds despite the name), like the GTK original.
        self.pos_base_us = d["position"] or 0
        self.pos_started = time.monotonic()
        self.pos_playing = bool(d["playing"])
        # Record the successor's timing before show_line so a poll-driven
        # stroke reveal can fit its duration to this line's length at once.
        self.next_text = d["next"]
        self.next_start_us = d["next_start"] or 0
        if (d["text"], d["ghost"]) != self.last:
            self.last = (d["text"], d["ghost"])
            if d["ghost"]:
                self.show_line(self.pending, GHOST_OPACITY)
            else:
                self.show_line(d["text"], TEXT_OPACITY)
        if d["credit"] != self.credit:
            self.credit = d["credit"]
            self.anim.start()
            # track changed: clear any lingering second-singer line instantly
            self.second_text = ""
            self.second_image = None
            self.second_opacity = 0.0
            self.second_phase = "idle"
            self.second_pending = ""
        # second-singer line: slide in/out synced with current song position
        new_second = d["second"] or ""
        if new_second != self.second_text:
            if new_second:
                if self.second_phase == "idle":
                    if self.second_text:
                        # slide out current, slide in new after
                        self.second_pending = new_second
                        self.second_phase = "out"
                        self.second_started = time.monotonic()
                    else:
                        # slide in new
                        self.second_text = new_second
                        self.second_image = self.render_second(new_second)
                        self.second_phase = "in"
                        self.second_started = time.monotonic()
                        self.second_opacity = 0.0
                        self.second_y = SECOND_SLIDE
                elif self.second_phase == "in":
                    # still sliding in; queue new one
                    self.second_pending = new_second
                elif self.second_phase == "out":
                    # already sliding out; retarget pending
                    self.second_pending = new_second
                self.anim.start()
            else:
                # second went empty: slide out
                if self.second_phase == "idle" and self.second_text:
                    self.second_phase = "out"
                    self.second_started = time.monotonic()
                    self.anim.start()
                elif self.second_phase == "in":
                    # abort slide-in and clear instantly
                    self.second_image = None
                    self.second_text = ""
                    self.second_opacity = 0.0
                    self.second_y = 0.0
                    self.second_phase = "idle"
                    self.second_pending = ""
                    self.anim.start()
                elif self.second_phase == "out":
                    self.second_pending = ""
        # Start the out phase early so the new line forms on its timestamp,
        # timed against the extrapolated position clock, not the stale poll.
        self.next_timer.stop()
        self.next_text = d["next"]
        self.next_start_us = d["next_start"] or 0
        if d["playing"] and self.next_text and self.next_text != self.pending and self.next_start_us:
            lead = self._lead_ms()
            delay = (self.next_start_us - self.current_position_us()) / 1000 - lead
            if -700 < delay < 60_000:
                self.next_timer.start(max(0, int(delay)))

    # ---- painting
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        bottom = self.height() / 2 + Y_OFFSET
        if self.second_image is not None and self.second_opacity > 0:
            so = self.second_origin(self.second_image)
            p.setOpacity(self.second_opacity)
            p.drawImage(so, self.second_image)
        if self.fade_image is not None and self.fade_opacity > 0:
            p.setOpacity(self.fade_opacity)
            p.drawImage(self.origin(self.fade_image), self.fade_image)
        if self.image is not None:
            origin = self.origin(self.image)
            bottom = origin.y() + self.image.height() / self.image.devicePixelRatio()
            text_opacity = self.opacity
            if (self.stroke or self.stroke_hold) and self.phase == "in":
                self.draw_stroke(p, origin)
            if self.effect and self.particles is not None and self.phase != "idle":
                progress = self.progress()
                if self.phase == "out":
                    text_opacity *= 1 - min(1, progress / 0.25)
                else:
                    text_opacity = self.target * max(0, (progress - 0.875) / 0.125)
                self.draw_particles(p, progress)
            p.setOpacity(text_opacity)
            p.drawImage(origin, self.image)
        if SHOW_CREDIT_LINE and self.sub_opacity > 0 and any(self.credit):
            self.draw_credit(p, self.credit_pos[0] if self.credit_pos else bottom + SUB_MARGIN)

    def _credit_layout(self):
        """(parts, used_width, size, band) for the credit line, shared by
        drawing it and by placing the play button before it."""
        shown_text = self.shown or self.pending
        lyric_size = self.fit(shown_text)[0] if shown_text else self.style_()["base"]
        size = max(12, min(18, round(lyric_size * SUB_FRACTION)))
        title, artist = self.credit
        band, parts, used = self.band(), [], 0.0
        for text, weight in ((title, QFont.Weight.Bold), (artist, QFont.Weight.Medium)):
            if not text:
                continue
            if parts:
                text = "  ·  " + text
            fm = QFontMetricsF(font(size, weight))
            text = fm.elidedText(text, Qt.ElideRight, max(0, band - used))
            parts.append((text, font(size, weight), used))
            used += fm.horizontalAdvance(text)
        return parts, used, size, band

    def draw_credit(self, p, top):
        if not SHOW_CREDIT_LINE:
            return
        parts, used, size, band = self._credit_layout()
        # Scale from the target size so a size change is gradual too
        scale = self.credit_pos[1] / size if self.credit_pos else 1.0
        p.save()
        p.translate(self.anchor_x() + self.align_x(used * scale, band), top)
        p.scale(scale, scale)
        p.setOpacity(self.sub_opacity)
        p.setPen(_text_color())
        for text, f, offset in parts:
            p.setFont(f)
            p.drawText(QPointF(offset, QFontMetricsF(f).ascent()), text)
        p.restore()


def add_tray(app, overlay):
    """The overlay ignores the mouse, so quit/move from the tray."""
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    p.setPen(QColor("white"))  # tray glyph stays white-on-grey in both modes
    p.setBrush(QColor("#444"))
    p.drawEllipse(1, 1, 30, 30)
    p.setFont(font(20, QFont.Weight.Bold))
    p.drawText(pixmap.rect(), Qt.AlignCenter, "♪")
    p.end()
    tray, menu = QSystemTrayIcon(QIcon(pixmap), app), QMenu()
    for name in POSITIONS:
        action = QAction(name.title(), menu)
        action.triggered.connect(lambda _=False, n=name: overlay.set_position(n))
        menu.addAction(action)
    menu.addSeparator()
    for name, mode in (("Topmost", "top"), ("On Desktop", "desktop"), ("Behind Windows", "bottom")):
        action = QAction(name, menu)
        action.triggered.connect(lambda _=False, m=mode: overlay.apply_window_mode(m))
        menu.addAction(action)
    menu.addSeparator()
    menu.addAction("Quit", app.quit)
    tray.setContextMenu(menu)
    tray.setToolTip("Lyrics Overlay")
    tray.show()
    return tray, menu


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--top", action="store_true", help="draw above other windows")
    parser.add_argument("--desktop", action="store_true", help="on the desktop, Rainmeter-style (Windows)")
    parser.add_argument("--bottom", action="store_true", help="behind other windows")
    parser.add_argument("--position", choices=POSITIONS, help="left, center or right")
    parser.add_argument("--backend", default=BACKEND)
    args = parser.parse_args()
    cli_mode = "top" if args.top else "desktop" if args.desktop else "bottom" if args.bottom else None
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    # Qt's exec() runs in C++, so Python signal handlers never fire unless the
    # interpreter gets control back. Route SIGINT/SIGTERM to app.quit() and
    # keep a no-op timer firing so a queued signal is handled promptly.
    def _quit(*_args):
        # Hide first: flushing pending paints against surfaces being torn
        # down on quit intermittently segfaults in Qt's Wayland backing
        # store. `overlay` is bound by the time a signal can matter.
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
        return 0                       # already running (single instance per user/temp dir)
    # Bundled fonts (fonts/Manrope*.ttf, OFL) work without installing them;
    # font_source "system" skips them and uses installed system fonts only.
    if FONT_SOURCE == "bundled":
        font_dir = Path(__file__).parent / "fonts"
        font_paths = sorted(font_dir.glob("Manrope*.ttf")) or sorted(Path(__file__).parent.glob("Manrope*.ttf"))
        for path in font_paths:
            QFontDatabase.addApplicationFont(str(path))
    mode = cli_mode or (WINDOW_MODE if WINDOW_MODE in WINDOW_MODES else default_window_mode())
    if sys.platform == "win32" and not cli_mode and mode == "bottom":
        mode = "desktop"  # a config "bottom" (e.g. shared with Linux) means desktop here
    control_queue = queue.Queue()
    overlay = Overlay(mode, args.position, on_control=control_queue.put)
    tray = add_tray(app, overlay)
    bridge = Bridge()
    bridge.poll.connect(overlay.on_poll)
    stop_event = threading.Event()
    backend_thread = threading.Thread(
        target=lambda: asyncio.run(backend_loop(args.backend, bridge, control_queue, stop_event)),
        daemon=True)
    backend_thread.start()
    overlay.show()
    if mode == "desktop" and sys.platform == "win32" and not overlay.attach_to_desktop():
        overlay.apply_window_mode("bottom")  # desktop parenting unavailable: behind windows
    else:
        overlay.place(force=True)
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
        # Stop and join the backend thread before interpreter teardown:
        # a daemon thread still emitting Qt signals during destruction
        # intermittently segfaults on exit.
        stop_event.set()
        backend_thread.join(timeout=3)
        if lock.isLocked():
            lock.unlock()


if __name__ == "__main__":
    sys.exit(main())