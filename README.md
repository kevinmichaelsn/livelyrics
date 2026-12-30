# LiveLyrics

LiveLyrics is a cross-platform Apple Music-style lyrics overlay for your desktop.
A small Python bridge (`server.py`) reads your player's metadata over MPRIS
(Linux) or the Windows Media Control API, extracts album art and a matching color
palette, fetches synced lyrics from public providers, and serves them over a
WebSocket. A PySide6 overlay (`overlay.py`) renders the lyrics with a smooth
5-line scroll-drum, word-by-word karaoke sweep and micro-lift, depth-of-field
blur, frosted glass footer card, and a built-in Setup Wizard & Tutorial
(`setup_wizard.py`).

Works with any MPRIS player on Linux (Spotify, YouTube Music, Chrome, Firefox,
VLC, etc. via `playerctl`) and Windows media sessions, including
`lx-music-desktop` and Open Orpheus.

## ⚠️ Vibe Coded Warning

This project was **vibe-coded** — generated with AI assistance (OpenCode /
Antigravity). It has not been thoroughly audited, tested, or security-reviewed
by a human. Use at your own risk. Review the code carefully before running it,
especially the networking and media-control parts in `server.py` and
`overlay.py`. Also.. this whole README is made with AI. Unprecedented things
could happen, though it has been tested on Windows (and Linux MPRIS code paths
follow the same architecture — see notes below).

## Features

* **Apple Music-style 5-line scroll-drum** — the whole stack glides smoothly with staggered timing and optical depth-of-field blur on surrounding lines
* **True word-by-word karaoke & micro-lift** — feathered sweep with text-hugging glow and gentle buoyancy on the active word (line-synced songs fall back cleanly to full-lit text)
* **Live album art & 3-color ambient mesh** — extracts cover art thumbnails and a harmonious palette automatically on both **Windows** (WinRT) and **Linux** (MPRIS `mpris:artUrl`: `file://`, `http(s)://`, `data:`)
* **Instrumental countdown dots** — 3 pulsing dots fill across intros and long instrumental breaks before vocals enter
* **Frosted glass Now-Playing footer** — rounded cover art, stacked Title / Artist, animated 3-bar equalizer, and ultra-thin progress hairline with elapsed / remaining timestamps (or toggle bare minimal mode)
* **Dual-stage optical shadow & glow** — crisp readability over dark or bright wallpapers, plus DP balanced line wrapping and optical letter spacing
* **Animated transitions** — `flow` (default smooth glide), `disintegrate` (breeze-drifted stardust), `stroke` (glowing pen-draw outlines), or `fade`
* **Second-singer / backing vocal line** — accent-tinted italic harmony line that automatically hides the previous line to prevent overlap
* **5 one-click Theme Presets** — `Apple Music`, `Minimal Editorial`, `Cinema Center`, `Light Glass`, `Neon Stroke`
* **Setup Wizard & Tutorial (`setup_wizard.py`)** — cross-platform GUI for system checks, one-click package install, live visual preview, OS-aware tutorial, and saving choices cleanly to `overlay_config.json`
* **System tray controls** — live toggles for presets, position, window layer, transition, color mode, every visual effect, **Setup & Tutorial…**, **Save Current Look to Config** (preserves JSONC comments), and **Reload Config**

## Requirements

* Python 3.10+ *(the setup scripts offer to install it for you if missing)*
* **Core:** `aiohttp`, `numpy`, `Pillow`, `PySide6`, `websockets`
* **Linux:** `dbus-next`, plus `playerctl` (optional, recommended for pause detection)
* **Windows:** `winrt-runtime`, `winrt-Windows.Foundation`, `winrt-Windows.Foundation.Collections`, `winrt-Windows.Media.Control`

See `requirements.txt` for the exact list (platform markers handle Linux vs. Windows automatically).

## Installation & Setup

> **Why keep `setup.sh` and `setup.bat`?** The graphical Setup Wizard (`setup_wizard.py`) runs on PySide6, so fresh systems without Python or PySide6 can't launch it directly. Run `setup.sh` (Linux) or `setup.bat` (Windows) once — they install Python 3.10+ if missing, install `requirements.txt`, and **automatically open the Setup Wizard** when finished.

### Linux (including Fedora)

```sh
git clone https://github.com/kevinmichaelsn/livelyrics.git
cd livelyrics
chmod +x setup.sh start.sh stop.sh
./setup.sh
```

On **Fedora**, optionally install `playerctl` for accurate pause detection:

```sh
sudo dnf install -y playerctl
```

*(Debian/Ubuntu: `sudo apt install playerctl` · Arch: `sudo pacman -S playerctl`)*

After setup:
* `./start.sh` — launch `server.py` and `overlay.py` in the background
* `./stop.sh` — stop both
* `.venv/bin/python setup_wizard.py` — reopen the Setup Wizard anytime (or click **♪ → Setup & Tutorial…** in the tray)

**Fedora / GNOME tray tip:** Default GNOME hides system tray icons unless you install the AppIndicator extension (`sudo dnf install -y gnome-shell-extension-appindicator`, log out/in, and enable it). KDE Plasma and most tiling WMs show the **♪** icon automatically.

### Windows

1. Double-click **`setup.bat`** — installs Python 3.13 via `winget` (if missing), installs all dependencies, and opens **`setup_wizard.py`** automatically.
2. Daily launch: double-click **`start.vbs`** (no console windows), or run **`run.bat`** from a terminal.
3. Stop: double-click **`stop.vbs`**.

### Manual (if Python 3.10+ is already installed)

```sh
python3 -m venv .venv
source .venv/bin/activate        # Linux
# .venv\Scripts\activate         # Windows
pip install -r requirements.txt
python setup_wizard.py           # guided setup + live preview + launch
# or launch directly:
python server.py                 # start the bridge first
python overlay.py                # then start the overlay
```

## Configuration

All settings live in `overlay_config.json` (JSONC — `//` comments are allowed). You can edit it directly and click **♪ → Reload Config**, or save changes from the Setup Wizard / tray menu (**Save Current Look to Config** preserves your comments).

| Key | Meaning |
|-----|---------|
| `backend` | WebSocket URL of `server.py` (default `ws://127.0.0.1:23560`) |
| `font_source` / `font_family` | `"bundled"` (Manrope in `fonts/`) or `"system"` |
| `font_weight` | `Thin` … `Black` (default `"DemiBold"`) |
| `letter_spacing` / `balanced_wrap` | Optical tracking and DP balanced line wrapping |
| `positions` / `default_position` | `"left"`, `"center"`, `"right"` |
| `window_mode` | `"auto"` (desktop on Windows, bottom on Linux), `"top"`, `"desktop"`, `"bottom"` |
| `edge_padding`, `x_offset`, `y_offset` | Placement fine-tuning |
| `styles.wrapped` / `styles.classic` | Font size range, band width, and line height per placement |
| `color_mode` | `"dark"` (white text) or `"light"` (charcoal text) |
| `accent_mode` | `"album"` (auto from cover art), `"neutral"`, or any hex like `"#7dd3fc"` |
| `ambient_mesh` / `mesh_strength` | Subtle 3-color album-tinted backdrop wash |
| `shadow_enabled` / `glow_enabled` | Dual-stage optical drop shadow and Gaussian halo |
| `karaoke_enabled` / `karaoke_word_lift` | Word-by-word feathered sweep and active-word micro-lift |
| `scroll_drum` / `context_blur` | 5-line vertical scroll reel with depth-of-field blur |
| `show_context_lines` | Show dimmed surrounding lines above/below the active lyric |
| `countdown_dots` / `countdown_gap_ms` | Pulsing 3-dot intro/instrumental break indicator |
| `transition_effect` | `"flow"` (default), `"disintegrate"`, `"stroke"`, `"fade"` |
| `show_credit_line` / `credit_glass` | Show footer lockup and toggle frosted glass pill vs. bare text |
| `show_album_art` / `show_progress` / `show_timestamps` / `show_eq` | Footer elements |
| `second_*` | Second-singer / backing vocal line styling |

Launch flags override config per-session: `--position left|center|right`, `--top`,
`--desktop`, `--bottom`, `--backend ws://host:port`.

## File layout

```
livelyrics/
├── LICENSE              # GPL-3.0 (this project); fonts are OFL (fonts/OFL.txt)
├── README.md            # this file
├── overlay.py           # PySide6 lyrics overlay, presets & tray menu
├── server.py            # aiohttp WebSocket bridge, lyrics + album art/palette
├── setup_wizard.py      # Cross-platform Setup Wizard & Tutorial GUI
├── overlay_config.json  # human-editable JSONC overlay configuration
├── requirements.txt     # Python dependencies (with OS markers)
├── setup.sh             # Linux: install Python/deps, then launch setup_wizard.py
├── start.sh / stop.sh   # Linux: start / stop both scripts in background
├── setup.bat            # Windows: install Python/deps, then launch setup_wizard.py
├── run.bat              # Windows: start both (no console)
├── start.vbs / stop.vbs # Windows: start / stop silently
├── fonts/               # Manrope font family (SIL Open Font License)
│   ├── Manrope-*.ttf
│   └── OFL.txt
└── .venv/               # local virtualenv (created by setup.sh, not committed)
```

## How it works

1. `server.py` opens a WebSocket server on `ws://127.0.0.1:23560`.
2. It reads the active player via MPRIS (`dbus-next`, Linux) or Windows Media Control (`winrt`), caches cover art thumbnails, and extracts a 3-color palette.
3. It fetches synced lyrics from lrclib, lrc.red, BetterLyrics (QQ/Kugou), Unison, LyricsPlus, or Kugou and returns a 5-line window plus word timings (when available).
4. `overlay.py` renders the active line, blurred context drum, karaoke sweep/micro-lift, ambient mesh, countdown dots, backing vocals, and frosted glass footer.

## License

This project is licensed under the **GNU General Public License v3.0** — see `LICENSE`.

The bundled Manrope fonts in `fonts/` are licensed separately under the **SIL Open Font License v1.1** — see `fonts/OFL.txt`. They are not covered by the GPL.

## Contributing

Patches and issue reports welcome. Because this project is GPL-licensed, any derivative work must also be released under the GPL and its source made available.
