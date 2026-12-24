# ☢ Valt87 — Stealth Remote Dash Hub Theme

### Your gaming PC's overseer terminal, in the palm of your hand.

**Valt87** turns your phone into a retro amber CRT control panel for your whole rig. Run one Python file on your PC, open the dashboard on your phone over Wi-Fi, and the vault is yours to command:

- 🎨 **Reactor Lighting:** change colors and brightness on every RGB device, or black it all out
- 🌡️ **Vault Diagnostics:** CPU, GPU, memory, fans and drive temperatures in real time
- 🎮 **Game Locker:** launch any installed Steam game from the couch
- 📻 **Vault Radio and Tape Deck:** Spotify or your own music files
- 📡 **Surface Radar:** weather and clock at a glance

No app store and nothing to install on your phone. It works in any browser, on phones, tablets and second monitors. Tip: use your browser's **Add to Home Screen** and it opens like an app.

Valt87 is a standalone theme for [Stealth Remote Dash Hub](https://github.com/skydev1975-coder/Stealth_RemoteDashHub).

> Built on Stealth Remote Dash Hub. The server code is the same as Stealth_RDH. Only the look and the page behavior changed.

## Demo

<a href="https://antiripple.github.io/apps/valt87-rdh.html"><img src="https://antiripple.github.io/assets/video/Valt87_RDH_demo.jpg" width="240" alt="Watch the 26-second demo"></a>

▶ [Watch the 26-second demo](https://antiripple.github.io/assets/video/Valt87_RDH_demo.mp4)

## Where the idea came from

Valt87 started with **Fallout 3**.

In the game, Vault 87 is the most feared vault in the Capital Wasteland. It sits behind a wall of radiation, it's where the experiments that created the super mutants took place, and it's where the G.E.C.K. was kept: the device that could bring the wasteland back to life.

I wanted my gaming PC's control panel to feel like sitting at that vault's overseer terminal: amber CRT glow, a bunker full of machines humming behind a giant steel door. So every part of the dashboard got a vault name. The lights became the **Reactor**, the sensors became **Vault Diagnostics**, the Spotify player became **Vault Radio**. And when you're done, you seal the **Vault Door**.

> Valt87 is a fan-made project. It is not affiliated with or endorsed by Bethesda Softworks. Fallout is a trademark of its owner. No game art or logos are used.

---

## Features

### The look
- Yellow/amber CRT terminal style with scanlines, a vignette, a glowing title and corner brackets on every card
- Blinking `> OVERSEER TERMINAL READY_` line (desktop)
- Original radiation-symbol logo and a round bank-vault door marked **87**

### The Vault Door
A **Vault Door ON/OFF** switch sits in the header.
- **OFF:** the 7 cards burn with embers, get pulled into the vault, and the door seals.
- **ON:** the door unseals and the cards drop back out.
- While sealed, the Spotify player unloads and sensor polling pauses, so the dashboard uses almost nothing.
- The door remembers its state between visits.

### Cards
| Card | What it does |
|---|---|
| 📟 **Vault Diagnostics** | Live CPU, GPU, DDR (RAM), cooling fans and storage (drive letter, temperature, space used and live Read / Write %) from LibreHardwareMonitor. Rename any drive with the ✎ next to its name (saved in `drive_names.json`). Rename any fan with ✎, and drag the panels into your own order |
| **Reactor Lighting** | OpenRGB control: color picker, swatches, brightness, per-device and per-zone targeting, OpenRGB profiles, **Rescan** button, renameable zone names |
| 🛠️ **Vault Rig Schematic** | Animated picture of your rig with live readings |
| 📼 **Archive Tape Deck** | Plays your own audio files or a whole folder in the browser |
| 📻 **Vault Radio** | Spotify embed: paste any playlist, album or track link |
| 🎮 **Game Locker** | Finds every installed Steam game (all library folders) and launches it on the PC with one tap |
| 📡 **Surface Radar** | Weather by ZIP code plus a live clock, with a **Stream On/Off** switch to stop the requests and save data |

### Quick buttons
- **Vault Blackout**: all lights off
- **Bunker Lights 30%**: dim
- **Full Reactor 100%**: full brightness
- **Sync Vault Rig**: one color on every device

### Dashboard tools
- Drag cards to reorder them; **Span** and **Hide** buttons on each card
- **DPI** and **FONTS** size controls, and **Reset Dashboard**
- **Check for updates**: only runs when you click it. It reads the latest release number from GitHub and never downloads or installs anything. Publish each version as a GitHub release tagged like `v1.0.12` (the `APP_VERSION` at the top of `Valt87_RDH.py`).
- Your layout and settings are saved in the browser

### Made for phones
Tuned for portrait phones (tested on a Samsung Galaxy S23) as well as desktop browsers.

---

## Arrange your dashboard

Every card can be moved, resized and folded away, so you can set up the dashboard however you like:

- **Move:** drag a card by its **⋮⋮** handle and drop it where you want it. Works with a mouse and with your finger on a phone. Hold near the top or bottom of the screen to scroll while dragging.
- **Vault Diagnostics panels:** CPU, GPU, DDR, Cooling and Storage each have their own **⋮⋮** handle, so you can put them in any order.
- **Rename fans:** tap **✎** next to a fan in Cooling, type a name (like *CPU Radiator*) and press **Save**. Leave it empty to go back to the default name.
- **Span:** switches a card between half and full width (on wider screens; phones show one card per row).
- **Hide:** folds a card down to its title bar. Click it again to open the card back up.
- **🔄 Reset Dashboard:** puts every card and panel back to the default layout (your fan names stay).

Your layout is saved in your browser, so each phone, tablet or PC keeps its own setup. Fan names are saved on the PC, so every device sees the same names.

## Requirements

### On the PC that runs the hub
- **Python 3.9 or newer**: [python.org/downloads](https://www.python.org/downloads/). On Windows, tick **"Add Python to PATH"** during install.
- **Python packages**: installed in the next section.

### Optional programs (each one turns on a card)
| Program | Needed for | Notes |
|---|---|---|
| [OpenRGB](https://openrgb.org/) | Reactor Lighting, quick buttons | The SDK Server must be running |
| [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) | Vault Diagnostics temps, fans, clocks, storage temps | Windows. Its Remote Web Server must be running |
| [Steam](https://store.steampowered.com/about/) | Game Locker | Found automatically |
| NVIDIA GPU driver | Extra GPU readings | Only with the optional `nvidia-ml-py` package |

The hub runs without any of these. A card with nothing connected just shows empty or default values.

---

## Installation

### 1. Download
Download `Valt87_RDH.py`, `requirements.txt` and `steam_games.lua` from this repo into one folder. Or clone it:
```bash
git clone https://github.com/skydev1975-coder/Valt87_RemoteDashHub.git
cd Valt87_RemoteDashHub
```

### 2. Install the Python packages
Open a terminal in that folder.

**Windows:**
```bash
pip install -r requirements.txt
```

**Linux (Mint / Ubuntu):** use a virtual environment:
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Optional extras:
```bash
pip install lupa           # Game Locker scans Steam with the built-in Lua script (otherwise a Python fallback is used)
pip install nvidia-ml-py   # extra NVIDIA GPU readings
```

### 3. Set up OpenRGB (for lighting)
1. Open OpenRGB.
2. Go to the **SDK Server** tab and click **Start Server** (port `6742`).
3. Optional: in **Settings**, set OpenRGB to start with Windows and to start the server automatically.

On Linux you can run `openrgb --server`.

### 4. Set up LibreHardwareMonitor (for sensors, Windows)
1. Run LibreHardwareMonitor **as Administrator**. Many sensors need it.
2. Click **Options → Remote Web Server → Run** (port `8085`).
3. Check that `http://localhost:8085/data.json` opens in your browser.

### 5. Start the hub
```bash
python Valt87_RDH.py
```
(On Linux: `python3 Valt87_RDH.py`)

Then open **http://localhost:5010** on the same PC.

---

## System tray (Windows)

Start `Valt87_RDH.py` and its console window closes by itself. The hub keeps running, and an icon appears near the clock (click the `^` arrow if Windows hides it). It needs two packages, which `requirements.txt` installs (`pip install pystray pillow`). Without them the hub simply runs in the console as before.

Right-click the icon for:

| Item | What it does |
|---|---|
| **Open dashboard** | Opens the dashboard in your browser (also the left-click action) |
| **Copy Hub address** | Copies `http://<your-PC-IP>:5010` so you can paste it on your phone |
| **Open log** | The hub's messages, saved in `Valt87_RDH.log` next to the script |
| **Open app folder** | Opens the folder the hub runs from |
| **Start with Windows** | Tick it to launch the hub, hidden, every time you sign in |
| **Restart** | Restarts the hub (use it after editing settings or `zone_names.json`) |
| **Exit** | Stops the hub and removes the icon |

Starting a second copy just opens the dashboard. To see the console again for troubleshooting, run `python Valt87_RDH.py --console`. `Valt87_RDH.ico` is the same icon as a file, handy for desktop shortcuts.

## Using it from your phone

1. Find your PC's local IP address:
   - Windows: run `ipconfig` and look for the **IPv4 Address** (for example `192.168.1.25`)
   - Linux: run `hostname -I`
2. On your phone, connected to the **same Wi-Fi**, open `http://192.168.1.25:5010`.
3. If it doesn't load, allow port **5010** through the PC firewall. On Windows, click **Allow** when the firewall prompt appears the first time you start the hub. Or add an inbound rule for TCP port 5010.

Tip: in your phone browser, use **Add to Home screen** to get an app-style icon.

---

## Settings

You can change these with environment variables. No code edits needed.

| Variable | Default | What it does |
|---|---|---|
| `PORT` | `5010` | Dashboard port |
| `OPENRGB_HOST` | `127.0.0.1` | Address of the OpenRGB SDK server |
| `OPENRGB_PORT` | `6742` | OpenRGB SDK port |
| `LHM_URL` | `http://localhost:8085/data.json` | LibreHardwareMonitor data address |
| `UPDATE_REPO` | `skydev1975-coder/Valt87_RemoteDashHub` | GitHub repo used by "Check for updates" |
| `SECRET_KEY` | random | Flask secret key |

Example (Windows):
```bash
set PORT=8080
python Valt87_RDH.py
```
Example (Linux):
```bash
PORT=8080 python3 Valt87_RDH.py
```

---

## Files the hub creates or reads

| File | Purpose |
|---|---|
| `zone_names.json` | Your custom RGB zone names. Created next to the script when you rename a zone, either in the app or by editing the file. |
| `fan_names.json` | Your custom fan names in the Cooling panel. Created next to the script when you rename a fan, either in the app or by editing the file. |
| `spotify_playlist.json` | Your saved Music Streamer playlist. Created when you press Tune; Reset deletes it and returns to the default playlist. |
| `steam_games.lua` | *Optional.* The Steam scanner used by Game Locker (needs `lupa`). The same script is built into `Valt87_RDH.py`, so the hub works without this file. Edit it to change how games are found. |

---

## What's in this repo

| File | What it is |
|---|---|
| `Valt87_RDH.py` | The whole hub: server and dashboard page in one file |
| `Valt87_RDH.ico` | The tray icon as a file (for shortcuts) |
| `requirements.txt` | Python packages to install |
| `steam_games.lua` | Editable Steam scanner (optional) |
| `README.md` | This guide |

Layout, card order, DPI/font size, the Vault Door state and the Stream On/Off state are stored in your **browser**, so each device keeps its own setup.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Lighting does nothing | Make sure OpenRGB is open and the **SDK Server** is started, then press **Rescan** in Reactor Lighting |
| New RGB device missing | Press **Rescan** after plugging it in |
| Temps and fans show `--` | Start LibreHardwareMonitor as Administrator and turn on **Remote Web Server** |
| Game Locker is empty | Make sure Steam is installed and has games, then press refresh in the card |
| Phone can't connect | Same Wi-Fi, correct IP, port 5010 allowed in the firewall |
| Weather says unavailable | The PC needs internet; check the ZIP code and that **Stream On** is set |
| Port already in use | Start with a different `PORT` (see Settings) |

---

## Privacy & network use

The hub runs on your own PC and your local network. It only contacts the internet for:
- **Weather**: `wttr.in` and `api.zippopotam.us` (US ZIP lookup). Turn this off with **Stream Off**.
- **Spotify embed**: `open.spotify.com`, only while the Vault Radio card is loaded and the vault is open.
- **Page libraries**: Tailwind CSS and Socket.IO from public CDNs.
- **Check for updates**: `api.github.com`, only when you click the button.

There is no tracking and no auto-updating.

> ⚠ The hub has no login. Anyone on your local network who knows the address can open it. Don't expose port 5010 to the internet.

---

## Support

If you enjoy Valt87, you can support development:
- ☕ [Buy Me a Coffee](https://buymeacoffee.com/skydev1975n)
- 💳 [Square](https://square.link/u/V0XEInQx)
- ₿ Bitcoin: the address is in the **Support** pop-up inside the dashboard

---

## Credits

- Base project: [Stealth Remote Dash Hub](https://github.com/skydev1975-coder/Stealth_RemoteDashHub)
- Uses [OpenRGB](https://openrgb.org/), [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor), [Flask](https://flask.palletsprojects.com/), [Flask-SocketIO](https://flask-socketio.readthedocs.io/), [openrgb-python](https://github.com/jath03/openrgb-python), [psutil](https://github.com/giampaolo/psutil), [Tailwind CSS](https://tailwindcss.com/) and [wttr.in](https://wttr.in/)

Valt87 is an original retro-terminal design. It is not affiliated with or endorsed by any game, studio or franchise.

## Anti Ripple has moved

The Anti Ripple website moved from Wix to GitHub Pages. Its new home is **[antiripple.github.io](https://antiripple.github.io)**, where you'll find every skyDev app, project pages and support links. The old Wix address forwards there.

---

<sub>Made by **skyDev** · [Anti Ripple](https://antiripple.github.io) · [Project page](https://antiripple.github.io/apps/valt87-rdh.html) · [Support skyDev](https://antiripple.github.io/support.html)</sub>

**[Get more apps on App Hub](https://antiripple.github.io/hub/)**
