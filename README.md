<img width="789" height="221" alt="ScreenRecording2026-12-30214926-ezgif com-crop" src="https://github.com/user-attachments/assets/cfb09c3c-f626-44f4-9ad7-c06b242cd3a8" />

# LiveLyrics

ok so... listen. *listen.* LiveLyrics is like those Apple Music lyrics, right, the pretty ones, but they're floating on your desktop. on top of your stuff. or under it. you pick, i'm not your dad.

there's a lil Python bridge (`server.py`) that peeks at what your player is playing (MPRIS on Linux, the Windows Media Control API on, uh... Windows), grabs the album art, pulls some matching colors out of it, goes and finds synced lyrics, and yeets it all over a WebSocket. then a PySide6 overlay (`overlay.py`) makes it gorgeous. 5-line scroll drum. karaoke sweep. words doing a lil hop. blurry bits. a frosted glass card at the bottom. and a whole Setup Wizard (`setup_wizard.py`) that holds your hand. i love that guy.

works with basically any MPRIS player on Linux (Spotify, YouTube Music, Chrome, Firefox, VLC, whatever, via `playerctl`) and with Windows media sessions, including `lx-music-desktop` and Open Orpheus. if your Windows or Linux system supports that stuff, you're in, buddy.

## ⚠️ ok serious face for a sec: this is Vibe Coded

this whole thing was **vibe-coded**, meaning AI helped make it (OpenCode / Antigravity). no human has properly audited it, tested it, or security-reviewed it. **use at your own risk.** read the code before you run it, *especially* the networking and media-control bits in `server.py` and `overlay.py`.

also the README is AI too. it's AI all the way down, man. unprecedented things could happen. it *has* been tested on Windows, and the Linux MPRIS side is built the same way, so... yeah.

## the good stuff

* **5-line scroll drum** — the whole stack just *glides*, with staggered timing and the other lines go all soft and blurry. like my vision rn
* **word-by-word karaoke** — a feathery sweep, a glow that hugs the text, and the active word floats up a tiny bit. songs with only line timing just light up the whole line, no drama
* **live album art + 3-color mesh** — snags the cover art and makes a lil palette, on **Windows** (WinRT) and **Linux** (MPRIS `mpris:artUrl`: `file://`, `http(s)://`, `data:`)
* **countdown dots** — 3 pulsing dots during intros and long breaks, so you know when to start yelling
* **frosted glass footer** — rounded cover, title, artist, a bouncy 3-bar equalizer, and a skinny progress line with timestamps. or go minimal. be boring. it's fine
* **shadow & glow** — you can actually read it on bright OR dark wallpapers, plus balanced line wrapping and nice letter spacing
* **transitions** — `flow` (the default, smooth), `disintegrate` (stardust in a breeze, oh my god), `stroke` (glowing pen outlines), or `fade`
* **backing vocals** — the second singer gets a tinted italic line, and the previous line hides so they don't bonk into each other
* **5 one-click Theme Presets** — `Apple Music`, `Minimal Editorial`, `Cinema Center`, `Light Glass`, `Neon Stroke`
* **Setup Wizard & Tutorial** — system checks, one-click package install, live preview, a tutorial that knows your OS, and it saves your choices to `overlay_config.json`
* **tray controls** — flip presets, position, window layer, transition, color mode and every visual effect, plus **Setup & Tutorial…**, **Save Current Look to Config** (keeps your comments!!) and **Reload Config**

## what you need

* Python 3.10+ *(don't have it? the setup scripts will offer to install it. so nice of them)*
* **core:** `aiohttp`, `numpy`, `Pillow`, `PySide6`, `websockets`
* **Linux:** `dbus-next`, plus `playerctl` (optional, but get it, it knows when you hit pause)
* **Windows:** `winrt-runtime`, `winrt-Windows.Foundation`, `winrt-Windows.Foundation.Collections`, `winrt-Windows.Media.Control`

the exact list lives in `requirements.txt`, and it sorts out Linux vs. Windows by itself.

## installing it (you got this)

> **"why are there `setup.sh` AND `setup.bat`??"** good question, pal. the Setup Wizard runs on PySide6, so a fresh machine with no Python or PySide6 can't open it. run the setup script once. it installs Python 3.10+ if it's missing, installs `requirements.txt`, and then **opens the wizard for you**. magic.

### Linux

```sh
git clone https://github.com/kevinmichaelsn/livelyrics.git
cd livelyrics
chmod +x setup.sh start.sh stop.sh
./setup.sh
```

want proper pause detection? grab `playerctl` with whatever package manager your system uses.

after that:

* `./start.sh` — starts `server.py` and `overlay.py` in the background
* `./stop.sh` — shhhh. stops both
* `.venv/bin/python setup_wizard.py` — brings the wizard back (or click **♪ → Setup & Tutorial…** in the tray)

**GNOME tray thing:** default GNOME hides tray icons. install the AppIndicator extension, log out and back in, and turn it on. KDE Plasma and most tiling WMs just show the **♪** like good friends.

### Windows

1. double-click **`setup.bat`**. it installs Python 3.13 with `winget` (if you don't have Python), installs everything else, and opens **`setup_wizard.py`**
2. every day after: double-click **`start.vbs`** (no console windows), or run **`run.bat`** from a terminal
3. had enough? double-click **`stop.vbs`**

### by hand (if you already have Python 3.10+ and trust issues)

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

## fiddling with settings

everything's in `overlay_config.json` (it's JSONC, so `//` comments are cool). edit it and hit **♪ → Reload Config**, or save from the wizard or tray (**Save Current Look to Config** leaves your comments alone).

| key | what it does |
|-----|--------------|
| `backend` | WebSocket address of `server.py` (default `ws://127.0.0.1:23560`) |
| `font_source` / `font_family` | `"bundled"` (Manrope in `fonts/`) or `"system"` |
| `font_weight` | `Thin` … `Black` (default `"DemiBold"`, a solid choice) |
| `letter_spacing` / `balanced_wrap` | letter spacing and balanced line wrapping |
| `positions` / `default_position` | `"left"`, `"center"`, `"right"` |
| `window_mode` | `"auto"` (desktop on Windows, bottom on Linux), `"top"`, `"desktop"`, `"bottom"` |
| `hide_when_no_lyrics` | show nothing at all when no synced lyrics are found (great for non-music videos); also in the tray under **Visual Effects** |
| `edge_padding`, `x_offset`, `y_offset` | nudge it around |
| `styles.wrapped` / `styles.classic` | font size range, band width and line height for each placement |
| `color_mode` | `"dark"` (white text) or `"light"` (charcoal text) |
| `accent_mode` | `"album"` (from the cover art), `"neutral"`, or any hex like `"#7dd3fc"` |
| `ambient_mesh` / `mesh_strength` | that soft album-colored wash in the back |
| `shadow_enabled` / `glow_enabled` | drop shadow and glow |
| `karaoke_enabled` / `karaoke_word_lift` | the word sweep and the lil hop |
| `scroll_drum` / `context_blur` | the 5-line reel and its blur |
| `show_context_lines` | dim lines above and below the current one |
| `countdown_dots` / `countdown_gap_ms` | the 3 dots for intros and breaks |
| `transition_effect` | `"flow"` (default), `"disintegrate"`, `"stroke"`, `"fade"` |
| `show_credit_line` / `credit_glass` | show the footer, and pick glass pill or bare text |
| `show_album_art` / `show_progress` / `show_timestamps` / `show_eq` | footer bits |
| `second_*` | styling for the backing vocal line |

you can also override stuff for one session at launch: `--position left|center|right`, `--top`, `--desktop`, `--bottom`, `--backend ws://host:port`.

## what's in the box

```
livelyrics/
├── LICENSE              # GPL-3.0 (this project); fonts are OFL (fonts/OFL.txt)
├── README.md            # you are here. hi
├── overlay.py           # PySide6 lyrics overlay, presets & tray menu
├── server.py            # aiohttp WebSocket bridge, lyrics + album art/palette
├── setup_wizard.py      # Setup Wizard & Tutorial GUI
├── overlay_config.json  # your settings (JSONC)
├── requirements.txt     # Python dependencies (with OS markers)
├── setup.sh             # Linux: install Python/deps, then open the wizard
├── start.sh / stop.sh   # Linux: start / stop in background
├── setup.bat            # Windows: install Python/deps, then open the wizard
├── run.bat              # Windows: start both (no console)
├── start.vbs / stop.vbs # Windows: start / stop silently
├── fonts/               # Manrope font family (SIL Open Font License)
│   ├── Manrope-*.ttf
│   └── OFL.txt
└── .venv/               # local virtualenv (made by setup.sh, not committed)
```

## how the sausage gets made

1. `server.py` opens a WebSocket server on `ws://127.0.0.1:23560`
2. it reads your active player through MPRIS (`dbus-next`, Linux) or Windows Media Control (`winrt`), caches the cover art, and pulls a 3-color palette
3. it goes hunting for synced lyrics on lrclib, lrc.red, BetterLyrics (QQ/Kugou), Unison, LyricsPlus or Kugou, and sends back 5 lines plus word timings (when there are any)
4. `overlay.py` draws the whole pretty mess. *chef's kiss.* *hic*

## License

this project is under the **GNU General Public License v3.0**, see `LICENSE`.

the Manrope fonts in `fonts/` are licensed separately under the **SIL Open Font License v1.1**, see `fonts/OFL.txt`. they're not covered by the GPL.

## Contributing

patches and bug reports welcome, friend. it's GPL, so any derivative work has to be released under the GPL too, with its source available.

ok goodnight pookies
