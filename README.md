# LiveLyrics

LiveLyrics is a cross-platform lyrics overlay for your music player. A small Python
bridge (`server.py`) queries your player's metadata over MPRIS (Linux) or the
Windows Media Control API, fetches synced lyrics from public providers, and serves
them over a WebSocket. A PySide6 overlay (`overlay.py`) renders the lyrics on screen
with animated transitions (stroke, fade, disintegrate), a credit line, a second-singer
line, and a system tray menu for live positioning.

Works with any MPRIS player on Linux (Spotify, YouTube Music, etc. via `playerctl`)
and Windows media sessions, including `lx-music-desktop` and Open Orpheus.

## ⚠️ Vibe Coded Warning

This project was **vibe-coded** — generated with AI assistance (OpenCode). It has not been
thoroughly audited, tested, or security-reviewed by a human. Use at your own risk.
Review the code carefully before running it, especially the networking and media-control
parts in `server.py` and `overlay.py`. Also.. this whole README is made with AI. Unprecedented things could happen, though don't worry, I've tested this on a Linux and Windows laptop and it works fine.

## Features

* **Live-synced lyrics** — word-level timing where available, with current / next line
* **Animated transitions** — stroke (pen-drawn glyph reveal), fade, or disintegrate
* **Tray controls** — move left/center/right, switch topmost/desktop/bottom, quit
* **Credit line** — "Title · Artist" under the lyric
* **Second-singer line** — backing vocals shown above the main line
* **Cross-platform** — Linux and Windows, single-file server and overlay
* **No state files** — configuration lives in `overlay_config.json`

## Requirements

* Python 3.10+
* Linux: `aiohttp`, `dbus-next`, `numpy`, `PySide6`, `websockets`, `playerctl` (optional, for pause detection)
* Windows: `aiohttp`, `numpy`, `PySide6`, `websockets`, `winrt-runtime`, `winrt-Windows.Media.Control` (and friends)

See `requirements.txt` for the full list.

## Installation

### Linux (setup.sh)

```sh
git clone https://github.com/kevinmichaelsn/livelyrics.git
cd livelyrics
chmod +x setup.sh start.sh stop.sh
./setup.sh
./start.sh
```

`setup.sh` creates a `.venv`, installs Python dependencies, and offers to install
Python via your distro's package manager if it's missing. `start.sh` launches
`server.py` and `overlay.py` in the background. Stop with `./stop.sh`.

### Windows (setup.bat / start.vbs)

Double-click `setup.bat` to install Python (if needed) and the requirements, then
double-click `start.vbs` to launch both server and overlay with no console windows.
Stop with `stop.vbs`. Or run `run.bat` from a terminal.

### Manual

```sh
python3 -m venv .venv
source .venv/bin/activate        # Linux
# .venv\Scripts\activate         # Windows
pip install -r requirements.txt
python server.py   # start the bridge first
python overlay.py  # then start the overlay
```

## Configuration

Edit `overlay_config.json` (JSONC — `//` comments are allowed). Key options:

| Key | Meaning |
|-----|---------|
| `backend` | WebSocket URL of `server.py` (default `ws://127.0.0.1:23560`) |
| `font_source` | `"bundled"` (Manrope in `fonts/`) or `"system"` |
| `font_weight` | Thin … Black (default Light) |
| `positions` / `default_position` | left / center / right |
| `window_mode` | auto / top / desktop / bottom |
| `edge_padding`, `x_offset`, `y_offset` | text placement fine-tuning |
| `styles.wrapped` / `styles.classic` | font sizes, band width, line height per placement |
| `color_mode` | dark (white text) / light (black text) |
| `transition_effect` | fade / stroke / disintegrate |
| `text_opacity`, `ghost_opacity` | opacity while playing / paused |
| `show_credit_line`, `sub_opacity`, `sub_fraction`, `sub_margin` | credit line styling |
| `second_*` | second-singer line styling |

Launch flags override config per-session: `--position left|center|right`, `--top`,
`--desktop`, `--bottom`, `--backend ws://host:port`.

## File layout

```
livelyrics/
├── LICENSE              # GPL-3.0 (this project); fonts are OFL (fonts/OFL.txt)
├── README.md            # this file
├── overlay.py           # PySide6 lyrics overlay + tray
├── server.py            # aiohttp WebSocket bridge + lyrics fetching
├── overlay_config.json  # human-editable overlay configuration
├── requirements.txt     # Python dependencies
├── start.sh / stop.sh   # Linux: start / stop both scripts
├── setup.sh             # Linux: create .venv and install deps
├── run.bat              # Windows: start both (no console)
├── setup.bat            # Windows: install Python + deps
├── start.vbs / stop.vbs # Windows: start / stop with no windows
├── fonts/               # Manrope font family (SIL Open Font License)
│   ├── Manrope-*.ttf
│   └── OFL.txt
└── .venv/               # local virtualenv (created by setup.sh, not committed)
```

## How it works

1. `server.py` opens a WebSocket server on `ws://127.0.0.1:23560`.
2. The overlay connects to `/poll` and receives the current track, lyrics, and
   playback status on every poll.
3. `server.py` reads the player via MPRIS (`dbus-next`, Linux) or the Windows Media
   Control API (`winrt`), then fetches matching lyrics from lrclib, lrc.red,
   BetterLyrics (QQ/Kugou), Unison, LyricsPlus, or Kugou directly.
4. The overlay renders the active line with the chosen transition effect, draws a
   credit line underneath, and slides second-singer lines in/out.

## License

This project is licensed under the **GNU General Public License v3.0** — see
`LICENSE`.

The bundled Manrope fonts in `fonts/` are licensed separately under the **SIL Open
Font License v1.1** — see `fonts/OFL.txt`. They are not covered by the GPL.

## Contributing

Patches and issue reports welcome. Because this project is GPL-licensed, any
derivative work must also be released under the GPL and its source made available.
