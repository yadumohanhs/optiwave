# 🎵 OptiWave

> **The Modern, Cross-Platform Optical Disc Player & Cyberpunk Audio Visualizer**  
> *Play Audio CDs, rip tracks, browse music files, and enjoy real-time dancing neon spectrum graphics and spinning holographic disc animations.*

[![GitHub Repository](https://img.shields.io/badge/GitHub-yadumohanhs%2Foptiwave-7aa2f7?style=for-the-badge&logo=github&logoColor=white)](https://github.com/yadumohanhs/optiwave)

🔗 **Official Repository:** [https://github.com/yadumohanhs/optiwave](https://github.com/yadumohanhs/optiwave)

---

## 📥 Clone Repository

Clone the project to your system using Git:

```bash
git clone https://github.com/yadumohanhs/optiwave.git
cd optiwave
```

---

## 🌟 Visualizer & Eye-Candy Features

**OptiWave** features an embedded hardware-accelerated canvas engine that brings your optical discs to life:

- **💿 Holographic Compact Disc (45 RPM):**
  - Real-time rotation with authentic polycarbonate data grooves, clear inner plastic hub, and brushed metal rims.
  - Multi-angle iridescent refraction beams shimmer across the disc surface in response to playback.
  - Automatically spins up when music begins and smoothly decelerates to a stop when paused.
- **⚡ Neon Audio Spectrum Equalizer:**
  - 28 dynamic frequency spectrum bars rendered with a vertical neon gradient (**Electric Cyan** $\rightarrow$ **Neon Purple** $\rightarrow$ **Hot Pink**).
  - High-precision floating peak caps with realistic gravity physics that bounce on audio peaks and gently drift down.
  - Runs at a silky-smooth 30–60 FPS with minimal CPU usage ($< 0.5\%$).
- **Integrated Player Controls:**
  - Dedicated **Play / Pause**, **Stop**, **Previous**, and **Next** buttons.
  - Automatic track advancement.
  - Track-by-track list with individual play and rip buttons.
  - One-click **Play Entire Album** and **Rip All Tracks** functions.

---

## 🚀 Quick Start on Linux (CachyOS / Arch / Ubuntu / Fedora)

### 1. Launch OptiWave Desktop App
- **Desktop Shortcut:** Double-click **OptiWave** on your Desktop.
- **Terminal:**
  ```bash
  cd ~/Downloads/optiwave
  ./run.sh
  # or: python3 optiwave.py
  ```

### 2. Apply One-Time Linux System Fix (If Drive is Not Detecting)
If your Linux system doesn't automatically detect disc insertions or throws permission errors:
```bash
cd ~/Downloads/optiwave
sudo ./optiwave_setup.sh
```
*(This sets 2000ms kernel media polling, disables USB sleep on optical bridges, adds your user to the `optical` group, and installs `audiocd-kio` for KDE Dolphin).*

---

## 🌍 Installing & Running on Other Operating Systems

OptiWave is architected to run across **Linux**, **Windows**, and **macOS**.

---

### 🪟 Windows (Windows 10 & Windows 11)

#### Option A: Zero-Dependency Web Edition *(Recommended — Fastest & Easiest)*
The Web Edition requires **zero extra libraries or compilers** — it runs on standard Python out of the box:

1. **Install Python:** Ensure Python 3.10+ is installed from [python.org](https://www.python.org/) (check the box *"Add Python to PATH"* during installation).
2. **Install MPV Audio Engine:**
   - Open PowerShell or Command Prompt and run:
     ```powershell
     winget install mpv.mpv
     ```
     *(Or download `mpv.exe` from [mpv.io](https://mpv.io/) and place it in your system PATH).*
3. **Clone & Launch the Player:**
   ```powershell
   git clone https://github.com/yadumohanhs/optiwave.git
   cd optiwave
   python optiwave_web.py
   ```
   *Your default browser (Edge / Chrome) will open automatically with the full 60 FPS HTML5 visualizer and CD controls!*

#### Option B: Native GTK4 Desktop Edition
If you prefer the standalone native desktop window on Windows:
1. Install **MSYS2** from [msys2.org](https://www.msys2.org/).
2. In the MSYS2 UCRT64 terminal, run:
   ```bash
   pacman -S mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-gobject mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-python-cairo mingw-w64-ucrt-x86_64-mpv
   ```
3. Run OptiWave:
   ```bash
   git clone https://github.com/yadumohanhs/optiwave.git
   cd optiwave
   python optiwave.py
   ```

---

### 🍎 macOS (Apple Silicon M1/M2/M3/M4 & Intel)

#### Option A: Zero-Dependency Web Edition *(Recommended)*
1. Ensure Python 3 is installed (comes pre-installed or via `brew install python`).
2. Install `mpv` via Homebrew for audio playback:
   ```bash
   brew install mpv
   ```
3. Clone & Run:
   ```bash
   git clone https://github.com/yadumohanhs/optiwave.git
   cd optiwave
   python3 optiwave_web.py
   ```
   *Opens immediately in Safari or Chrome with full optical disc detection via `drutil`.*

#### Option B: Native GTK4 Desktop Edition
1. Install dependencies via **Homebrew**:
   ```bash
   brew install pygobject3 gtk4 cairo mpv
   ```
2. Clone & Run OptiWave:
   ```bash
   git clone https://github.com/yadumohanhs/optiwave.git
   cd optiwave
   python3 optiwave.py
   ```

---

### 🐧 Other Linux Distributions

If you are using a distribution other than CachyOS:

- **Arch Linux / Manjaro:**
  ```bash
  sudo pacman -S python-gobject gtk4 python-cairo mpv cdparanoia audiocd-kio
  ```
- **Ubuntu / Debian / Linux Mint / Pop!_OS:**
  ```bash
  sudo apt update
  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 mpv cdparanoia kio-audiocd
  ```
- **Fedora / RHEL:**
  ```bash
  sudo dnf install python3-gobject gtk4 python3-cairo mpv cdparanoia
  ```
- Run:
  ```bash
  python3 optiwave.py
  ```

---

## 📂 Project Structure & Files

| File | Description |
| :--- | :--- |
| **`optiwave.py`** | Main desktop application (GTK4 + Cairo Visualizer). |
| **`optiwave_web.py`** | Zero-dependency cross-platform player (runs on Windows/Mac/Linux). |
| **`optiwave_setup.sh`** | Linux kernel and system fix script (udev rules, permissions, packages). |
| **`optiwave_ripper.py`** | Audio CD track ripping utility. |
| **`optiwave.desktop`** | Desktop shortcut and application menu launcher. |
| **`run.sh`** | Shell launcher script. |

---

## 💡 Tips & Shortcuts

- **No Disc Drive?** Click **"📁 Open Folder"** in the top bar to open and play music files (`.mp3`, `.flac`, `.wav`, `.ogg`, `.m4a`) from any local directory or USB drive on any operating system.
- **Ripping Audio Tracks:** Click **"⬇ Rip"** next to any track to export a `.wav` file into `~/Downloads/Audio_CD_Tracks/`.
- **Ejecting Discs:** Use the **"⏏ Eject Tray"** button in the app to open the drive door safely across Windows, Linux, and macOS.
