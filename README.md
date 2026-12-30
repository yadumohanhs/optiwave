<div align="center">

<img src="icons/optiwave.png" width="112" height="112" alt="OptiWave Logo" />

# OptiWave

**A Modern, Glass-Studio Music Player & Optical Disc Visualizer**

No CD drive? No problem. **OptiWave** automatically loads songs from your laptop's `Music` or `Downloads` folders with a 60 FPS visualizer, live seek bar, themes, shuffle/repeat, and instant search — *and* brings full Audio CD playback, ripping, and ISO backup when you plug in a disc drive.

Works on **Linux**, **Windows**, and **macOS**.

[![CI](https://github.com/yadumohanhs/optiwave/actions/workflows/ci.yml/badge.svg)](https://github.com/yadumohanhs/optiwave/actions/workflows/ci.yml)
![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20Windows%20%7C%20macOS-7aa2f7)
![Python](https://img.shields.io/badge/python-3.10%2B-3776ab?logo=python&logoColor=white)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Screenshots](#-screenshots) • [Features](#-features) • [Quick Start](#-quick-start) • [Platform Guides](#-platform-guides) • [Project Structure](#-project-structure) • [Contributing](#-contributing)

<br />

<img src="docs/screenshots/visualizer-disc.png" alt="OptiWave playing with Holographic Disc and Spectrum Visualizer" width="100%" />

</div>

---

## 📸 Screenshots

| **Disc Mode** — Holographic CD & 36-bar spectrum | **Wave Mode** — Layered neon waveforms |
| :---: | :---: |
| <img src="docs/screenshots/visualizer-disc.png" alt="Disc visualizer mode" /> | <img src="docs/screenshots/visualizer-wave.png" alt="Wave visualizer mode" /> |

| **Bars Mode** — Symmetrical mirror analyzer | **Optical Drive Tools** — Clean collapsible drawer |
| :---: | :---: |
| <img src="docs/screenshots/visualizer-bars.png" alt="Bars visualizer mode" /> | <img src="docs/screenshots/empty-drive-tools.png" alt="Idle state with Optical Drive & Disc Tools expanded" /> |

---

## ✨ Features

- **Built for Everyday Laptop Music (No CD Needed)** — Automatically loads `~/Music` or `~/Downloads` when no disc is present, with a calm **Laptop Mode** and collapsible optical drive tools so the UI stays clean and distraction-free.
- **3 Live 60 FPS Visualizer Modes** — Switch instantly between **Disc** (holographic spinning vinyl/CD + 36-bar spectrum with reflections & peak caps), **Wave** (layered glowing sine waveforms), and **Bars** (full-width center-mirrored analyzer).
- **3 Accent Themes** — Flip between **Cyber** (cyan/violet/pink), **Aurora** (emerald/sky/indigo), and **Sunset** (amber/coral/rose) right from the header.
- **Modern Playback Controls** — Live seek scrubber with elapsed/total time, volume slider & mute, **Shuffle**, **Repeat** (`Off` / `All` / `One`), instant track **Search**, format badges (`FLAC`, `MP3`, `WAV`, `CD`), and keyboard shortcuts (`Space`, `←`/`→`, `↑`/`↓`, `M`, `/`).
- **Two Editions, One Repo**
  - **GTK4 Desktop App (`optiwave.py`)** — Native glass-style window with Cairo graphics, startup splash screen, ISO backup, activity log, and auto-fallback to the Web edition if GTK4 isn't installed.
  - **Zero-Dependency Web Edition (`optiwave_web.py`)** — Python stdlib + `mpv`, frosted glassmorphism UI with ambient drifting orbs, folder picker modal, and live HTML5 Canvas visualizer in your browser.
- **Full Optical Disc Superpowers** — Mount & open discs, eject/open tray, read Audio CD TOCs, rip lossless `.wav` tracks (`cdparanoia` on Linux or `mpv` cross-platform), and back up data discs to `.iso`.

---

## 🚀 Quick Start

```bash
git clone https://github.com/yadumohanhs/optiwave.git
cd optiwave
```

### Run the Desktop App (GTK4)

```bash
./run.sh
# or
python3 optiwave.py
```

### Run the Web Edition (No Python Dependencies)

```bash
python3 optiwave_web.py
```

Your default browser opens automatically to the local player server (default port `8089`).

### Install the Linux Desktop Launcher & Icon

```bash
./install.sh
```

To remove it later: `./install.sh --uninstall`.

---

## 🌍 Platform Guides

> **Requirement:** All editions require [`mpv`](https://mpv.io/) on your `PATH` for audio playback.

<details>
<summary><b>🐧 Linux (CachyOS / Arch / Ubuntu / Fedora)</b></summary>

**Arch / CachyOS / Manjaro:**
```bash
sudo pacman -S python-gobject gtk4 python-cairo mpv cdparanoia audiocd-kio
```

**Ubuntu / Debian / Linux Mint / Pop!_OS:**
```bash
sudo apt update
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 mpv cdparanoia kio-audiocd
```

**Fedora / RHEL:**
```bash
sudo dnf install python3-gobject gtk4 python3-cairo mpv cdparanoia
```

**Optional one-time drive fix (if discs aren't auto-detected or hit permission errors):**
```bash
sudo ./optiwave_setup.sh
```
This configures 2000ms kernel media polling, disables USB autosuspend for Initio optical bridges (`13fd:0840`), adds your user to the `optical` and `storage` groups, ensures optical kernel modules load at boot, and installs `audiocd-kio` on Arch-based systems.

</details>

<details>
<summary><b>🪟 Windows (10 / 11)</b></summary>

**Option A — Web Edition (Recommended)**
1. Install Python 3.10+ from [python.org](https://www.python.org/) (*Add Python to PATH*).
2. Install `mpv`:
   ```powershell
   winget install mpv.mpv
   ```
3. Run:
   ```powershell
   python optiwave_web.py
   ```

**Option B — Native GTK4 Desktop Edition**
1. Install [MSYS2](https://www.msys2.org/) and open the **MSYS2 UCRT64** terminal.
2. Install dependencies:
   ```bash
   pacman -S mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-gobject mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-python-cairo mingw-w64-ucrt-x86_64-mpv
   ```
3. Run:
   ```bash
   python optiwave.py
   ```

</details>

<details>
<summary><b>🍎 macOS (Apple Silicon & Intel)</b></summary>

**Option A — Web Edition (Recommended)**
```bash
brew install mpv
python3 optiwave_web.py
```

**Option B — Native GTK4 Desktop Edition**
```bash
brew install pygobject3 gtk4 cairo mpv
python3 optiwave.py
```

</details>

---

## 🛠️ CLI Ripper

To extract an Audio CD directly from the terminal:

```bash
python3 optiwave_ripper.py
```

Tracks are exported to `~/Downloads/Audio_CD_Tracks/`. Uses `cdparanoia` when available on Linux and falls back to `mpv` PCM extraction on all platforms.

---

## 🌐 Web Edition API

When `optiwave_web.py` is running, it exposes a local JSON API bound to `127.0.0.1`:

| Endpoint | Description |
| :--- | :--- |
| `GET /api/disc` | Current optical drive and inserted disc status |
| `GET /api/tracks?source=<auto\|music\|downloads\|cd\|folder>&path=<dir>` | List tracks from the selected library or disc |
| `GET /api/library?source=<...>&path=<dir>` | Switch active library source and return tracks |
| `GET /api/status` | Playback state, live `time_pos`, `duration`, and disc status |
| `GET /api/play?track=<n>` | Play the specified track |
| `GET /api/pause` | Toggle pause / resume |
| `GET /api/seek?pos=<seconds>` | Seek active playback to a timestamp |
| `GET /api/volume?level=<0-150>` | Set playback volume |
| `GET /api/mute` | Toggle mute |
| `GET /api/stop` | Stop playback |
| `GET /api/eject` | Eject the optical drive tray |

---

## 📂 Project Structure

```text
optiwave/
├── optiwave.py           # GTK4 + Cairo desktop app (auto-falls back to web edition)
├── optiwave_web.py       # Zero-dependency cross-platform web player
├── optiwave_ripper.py    # Cross-platform Audio CD ripping utility
├── optiwave_setup.sh     # Linux udev, kernel module & permissions setup script
├── install.sh            # Linux user-level launcher & icon installer (--uninstall supported)
├── run.sh                # Convenience launcher for optiwave.py
├── optiwave.desktop      # XDG desktop entry template
├── docs/
│   └── screenshots/      # App screenshots featured in README
├── icons/
│   ├── optiwave.png      # 512×512 application icon
│   └── optiwave.svg      # Scalable vector icon
├── .github/              # Issue templates, PR template, and CI workflow
├── CONTRIBUTING.md       # Contribution guidelines
├── LICENSE               # MIT License
└── README.md
```

---

## 🤝 Contributing

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

## 📄 License

Distributed under the **MIT License**. See [LICENSE](LICENSE) for details.
