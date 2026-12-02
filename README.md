# ☢ Valt87 — Remote Dash Hub Theme

**Valt87** is a standalone theme for [Remote Dash Hub](https://github.com/skydev1975-coder/Remote-Dash-Hub). It's a retro amber CRT "overseer terminal" control panel for your gaming PC that runs in any browser: your phone, a tablet, or a second monitor.

It is one Python file, with a **Windows** version and a **Linux** version. Run it on your PC, open the page, and you get RGB lighting control, live hardware sensors, a Steam game launcher, a music player, a Spotify embed and weather. Everything is wrapped in a vault-bunker look.

> Built on Remote Dash Hub **v1.0.7**. The server code is the same as v1.0.7. Only the look and the page behavior changed.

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
| 📟 **Vault Diagnostics** | Live CPU, GPU, DDR (RAM), cooling fans and storage (drive, temperature, space used). Windows reads them from LibreHardwareMonitor, Linux reads them straight from the system |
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
- **Check for updates**: only runs when you click it. It reads the latest release number from GitHub and never downloads or installs anything.
- Your layout and settings are saved in the browser

### Made for phones
Tuned for portrait phones (tested on a Samsung S23) as well as desktop browsers.

---

## Requirements

### On the PC that runs the hub
- **Python 3.9 or newer**: [python.org/downloads](https://www.python.org/downloads/). On Windows, tick **"Add Python to PATH"** during install.
- **Python packages**: installed in the next section.

### Optional programs (each one turns on a card)
| Program | Needed for | Notes |
|---|---|---|
| [OpenRGB](https://openrgb.org/) | Reactor Lighting, quick buttons | The SDK Server must be running |
| [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) | Vault Diagnostics temps, fans, clocks, storage temps | **Windows only.** Its Remote Web Server must be running. The Linux version doesn't need it |
| [Steam](https://store.steampowered.com/about/) | Game Locker | Found automatically |
| NVIDIA GPU driver | Extra GPU readings | Only with the optional `nvidia-ml-py` package |

The hub runs without any of these. A card with nothing connected just shows empty or default values.

---

## Installation (Windows)

On Linux? Skip to [Installation (Linux Mint / Ubuntu)](#installation-linux-mint--ubuntu).

### 1. Download
Download `Valt87_RDH.py`, `requirements.txt` and `steam_games.lua` from this repo into one folder. Or clone it:
```bash
git clone https://github.com/skydev1975-coder/Valt87_RemoteDashHub.git
```

### 2. Install the Python packages
Open a terminal in that folder.

```bash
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

### 4. Set up LibreHardwareMonitor (for sensors)
1. Run LibreHardwareMonitor **as Administrator**. Many sensors need it.
2. Click **Options → Remote Web Server → Run** (port `8085`).
3. Check that `http://localhost:8085/data.json` opens in your browser.

### 5. Start the hub
```bash
python Valt87_RDH.py
```

Then open **http://localhost:5010** on the same PC.

---

## Installation (Linux Mint / Ubuntu)

The Linux version is `Valt87_RDH_Linux.py`. It's the same dashboard, but it reads sensors straight from the system, so **no LibreHardwareMonitor** is needed. The start script `Valt87_RDH_Linux.sh` sets up everything on the first run.

### 1. Install the basics
```bash
sudo apt install python3 python3-venv lm-sensors git
```

### 2. Download
```bash
git clone https://github.com/skydev1975-coder/Valt87_RemoteDashHub.git
cd Valt87_RemoteDashHub
```
Or download the ZIP from GitHub and unzip it. You need `Valt87_RDH_Linux.py`, `Valt87_RDH_Linux.sh` and `requirements.txt` in one folder.

### 3. Turn on your sensors (one time)
```bash
sudo sensors-detect --auto
```
Then restart the PC. This finds your motherboard's sensor chip so fan speeds and voltages show up.

For **SATA drive temperatures** (NVMe drives work without this):
```bash
sudo modprobe drivetemp
echo drivetemp | sudo tee /etc/modules-load.d/drivetemp.conf
```

### 4. Set up OpenRGB (for lighting)
1. Install OpenRGB from [openrgb.org](https://openrgb.org/). The `.deb` package includes the device permission rules.
2. In OpenRGB, open the **SDK Server** tab and click **Start Server** (port `6742`). Or start it with `openrgb --server`.
3. RGB on RAM and some motherboards needs SMBus access. Follow the SMBus steps in OpenRGB's Linux setup guide.

### 5. Start the hub
```bash
bash Valt87_RDH_Linux.sh
```
The first start takes a minute while it installs the Python packages. After that it starts right away. The script prints the address to open on your phone.

### 6. Start it automatically (optional)
Open **Menu → Startup Applications → Add → Custom command**:
- **Name:** `Valt87`
- **Command:** `bash "/home/YOUR-NAME/Valt87_RemoteDashHub/Valt87_RDH_Linux.sh"` (use your real folder)

Use Startup Applications rather than a system service. The hub has to run inside your desktop session so that Game Locker can open games on your screen.

### What Linux shows

| Reading | Linux |
|---|---|
| CPU temperature, clock, usage | ✅ Intel and AMD |
| CPU voltage | Only if your sensor chip names it (shows **N/A** otherwise) |
| CPU wattage | Shows **N/A**: Linux only lets the admin (root) read it. That's normal. |
| GPU | ✅ AMD and NVIDIA (temps, clocks, power, VRAM, fans). Intel: clock and temperature only. NVIDIA fans show in **%** instead of RPM, and NVIDIA hot spot is not available on Linux. |
| RAM brand, speed, voltage | ✅ Linux Mint 21 or newer |
| RAM stick temperatures | DDR5, and DDR4 sticks that have a sensor |
| Fans | ✅ after `sensors-detect` |
| Drives | ✅ shown by folder (`/`, `/home`) or by name for USB drives. NVMe temps always, SATA temps with `drivetemp`. |

### Linux troubleshooting

| Problem | Fix |
|---|---|
| `Could not create the environment` | `sudo apt install python3-venv`, then start the script again |
| No fans showing | Run `sudo sensors-detect --auto` and restart the PC |
| SATA drive temp says N/A | Load `drivetemp` (step 3) |
| A game doesn't open from Game Locker | Make sure Steam is installed and the hub was started from your desktop (step 6), not with `sudo` |
| Start over with a fresh setup | Delete the `venv` folder next to the script and start it again |

---

## Using it from your phone

1. Find your PC's local IP address:
   - Windows: run `ipconfig` and look for the **IPv4 Address** (for example `192.168.1.25`)
   - Linux: run `hostname -I`
2. On your phone, connected to the **same Wi-Fi**, open `http://192.168.1.25:5010`.
3. If it doesn't load, allow port **5010** through the PC firewall. On Windows, click **Allow** when the firewall prompt appears the first time you start the hub. Or add an inbound rule for TCP port 5010. On Linux Mint the firewall is off by default; if you turned it on, run `sudo ufw allow 5010/tcp`.

Tip: in your phone browser, use **Add to Home screen** to get an app-style icon.

---

## Settings

You can change these with environment variables. No code edits needed.

| Variable | Default | What it does |
|---|---|---|
| `PORT` | `5010` | Dashboard port |
| `OPENRGB_HOST` | `127.0.0.1` | Address of the OpenRGB SDK server |
| `OPENRGB_PORT` | `6742` | OpenRGB SDK port |
| `LHM_URL` | `http://localhost:8085/data.json` | LibreHardwareMonitor data address (Windows only) |
| `UPDATE_REPO` | `skydev1975-coder/Remote-Dash-Hub` | GitHub repo used by "Check for updates" |
| `SECRET_KEY` | random | Flask secret key |

Example (Windows):
```bash
set PORT=8080
python Valt87_RDH.py
```
Example (Linux):
```bash
PORT=8080 bash Valt87_RDH_Linux.sh
```

---

## Files the hub creates or reads

| File | Purpose |
|---|---|
| `zone_names.json` | Your custom RGB zone names. Created next to the script when you rename a zone, either in the app or by editing the file. |
| `spotify_playlist.json` | Your saved Music Streamer playlist. Created when you press Tune; Reset deletes it and returns to the default playlist. |
| `steam_games.lua` | *Optional.* The Steam scanner used by Game Locker (needs `lupa`). The same script is built into `Valt87_RDH.py` and `Valt87_RDH_Linux.py`, so the hub works without this file. Edit it to change how games are found. |

---

## What's in this repo

| File | What it is |
|---|---|
| `Valt87_RDH.py` | The whole hub for **Windows**: server and dashboard page in one file |
| `Valt87_RDH_Linux.py` | The whole hub for **Linux**: same dashboard, reads sensors from the system |
| `Valt87_RDH_Linux.sh` | Linux start script: sets everything up on the first run, then starts the hub |
| `requirements.txt` | Python packages to install |
| `steam_games.lua` | Editable Steam scanner (optional) |
| `README.md` | This guide |
| `LICENSE` | MIT License |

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

- Base project: [Remote Dash Hub](https://github.com/skydev1975-coder/Remote-Dash-Hub)
- Uses [OpenRGB](https://openrgb.org/), [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor), [Flask](https://flask.palletsprojects.com/), [Flask-SocketIO](https://flask-socketio.readthedocs.io/), [openrgb-python](https://github.com/jath03/openrgb-python), [psutil](https://github.com/giampaolo/psutil), [Tailwind CSS](https://tailwindcss.com/) and [wttr.in](https://wttr.in/)

Valt87 is an original retro-terminal design. It is not affiliated with or endorsed by any game, studio or franchise.

---

## License

Released under the [MIT License](LICENSE).
