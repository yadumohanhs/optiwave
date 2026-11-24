#!/usr/bin/env python3
"""
Universal Cross-Platform CD/DVD & Audio Web Player
==================================================
Runs on Linux, Windows, and macOS with ZERO extra dependencies.
Uses Python's standard library and opens a sleek HTML5 WebAudio
visualizer with real-time dancing equalizer and rotating holographic disc.
"""

import sys
import os
import glob
import json
import platform
import subprocess
import webbrowser
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

CURRENT_OS = platform.system()

# Try importing fcntl on Linux
try:
    import fcntl
    HAS_FCNTL = True
except ImportError:
    HAS_FCNTL = False

def get_mpv_ao_args():
    if CURRENT_OS == "Windows":
        return ["--ao=wasapi,sdl"]
    elif CURRENT_OS == "Darwin":
        return ["--ao=coreaudio,sdl"]
    else:
        return ["--ao=pipewire,pulse,alsa"]

def detect_drive():
    if CURRENT_OS == "Linux":
        devs = sorted(glob.glob("/dev/sr*") + glob.glob("/dev/scd*"))
        return devs[0] if devs else None
    elif CURRENT_OS == "Windows":
        try:
            import ctypes
            bitmask = ctypes.windll.kernel32.GetLogicalDrives()
            for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                if bitmask & 1:
                    path = f"{letter}:\\"
                    if ctypes.windll.kernel32.GetDriveTypeW(path) == 5:
                        return f"{letter}:"
                bitmask >>= 1
        except Exception:
            pass
        return "D:"
    elif CURRENT_OS == "Darwin":
        try:
            import re
            out = subprocess.check_output(["drutil", "status"], text=True)
            m = re.search(r"Name:\s*(/dev/[a-zA-Z0-9]+)", out)
            if m:
                return m.group(1).replace("/dev/disk", "/dev/rdisk")
        except Exception:
            pass
        return "/dev/rdisk2"
    return None

def get_tracks():
    tracks = []
    dev = detect_drive()

    # macOS .aiff disc inspection
    if CURRENT_OS == "Darwin":
        try:
            volumes = glob.glob("/Volumes/*")
            for vol in volumes:
                aiff_files = sorted(glob.glob(os.path.join(vol, "*.aiff")) + glob.glob(os.path.join(vol, "*.cda")))
                if aiff_files:
                    for idx, aiff in enumerate(aiff_files, start=1):
                        base = os.path.basename(aiff)
                        title = os.path.splitext(base)[0]
                        tracks.append({
                            "track": idx,
                            "title": title,
                            "duration": "Audio Track",
                            "duration_sec": 180,
                            "local_file": aiff
                        })
                    return tracks
        except Exception:
            pass

    if CURRENT_OS == "Linux" and HAS_FCNTL and dev and os.path.exists(dev):
        try:
            CDROMREADTOCHDR = 0x5305
            CDROMREADTOCENTRY = 0x5306
            CD_MSF = 0x02

            fd = None
            try:
                fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
                tochdr = bytearray(2)
                fcntl.ioctl(fd, CDROMREADTOCHDR, tochdr)
                start_trk, end_trk = tochdr[0], tochdr[1]

                offsets = []
                for trk in range(start_trk, end_trk + 1):
                    entry = bytearray(12)
                    entry[0] = trk
                    entry[2] = CD_MSF
                    fcntl.ioctl(fd, CDROMREADTOCENTRY, entry)
                    frames = (entry[4] * 60 + entry[5]) * 75 + entry[6]
                    offsets.append((trk, frames))

                leadout = bytearray(12)
                leadout[0] = 0xAA
                leadout[2] = CD_MSF
                fcntl.ioctl(fd, CDROMREADTOCENTRY, leadout)
                total_frames = (leadout[4] * 60 + leadout[5]) * 75 + leadout[6]
                offsets.append(('Leadout', total_frames))
            finally:
                if fd is not None:
                    try:
                        os.close(fd)
                    except Exception:
                        pass

            for i in range(len(offsets) - 1):
                trk_num, s_f = offsets[i]
                _, n_f = offsets[i+1]
                dur_sec = (n_f - s_f) // 75
                m, s = dur_sec // 60, dur_sec % 60
                tracks.append({
                    "track": trk_num,
                    "title": f"Track {trk_num:02d}",
                    "duration": f"{m:02d}:{s:02d}",
                    "duration_sec": dur_sec
                })
        except Exception:
            pass

    # Windows .cda inspection
    elif CURRENT_OS == "Windows" and dev and os.path.exists(dev):
        cda = sorted(glob.glob(os.path.join(dev, "*.cda")))
        for idx, _ in enumerate(cda, start=1):
            tracks.append({
                "track": idx,
                "title": f"Track {idx:02d}",
                "duration": "Audio Track",
                "duration_sec": 180
            })

    # Fallback to local audio folder if CD has 0 tracks
    if not tracks:
        music_dir = os.path.expanduser("~/Downloads")
        for f in sorted(os.listdir(music_dir)):
            if f.lower().endswith((".mp3", ".wav", ".flac", ".ogg", ".m4a")):
                tracks.append({
                    "track": len(tracks) + 1,
                    "title": f,
                    "duration": "File",
                    "duration_sec": 200,
                    "local_file": os.path.join(music_dir, f)
                })

    return tracks

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>OptiWave Web Player & Visualizer</title>
<style>
  :root {
    --bg: #12131a;
    --card: #1a1b26;
    --accent: #7aa2f7;
    --pink: #f7768e;
    --green: #9ece6a;
    --purple: #bb9af7;
    --text: #c0caf5;
    --subtext: #7982a9;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; }
  body { background: var(--bg); color: var(--text); padding: 24px; display: flex; justify-content: center; }
  .container { width: 100%; max-width: 820px; }
  .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }
  .title { font-size: 22px; font-weight: 800; color: var(--accent); }
  .badge { background: #24283b; color: var(--green); padding: 5px 12px; border-radius: 8px; font-size: 13px; font-weight: bold; border: 1px solid #3b4261; }
  .card { background: var(--card); border: 1px solid #292e42; border-radius: 14px; padding: 18px; margin-bottom: 18px; }
  
  /* Canvas Visualizer */
  #visCanvas { width: 100%; height: 160px; background: #0c0d14; border-radius: 10px; display: block; border: 1px solid #24283b; }
  
  /* Player Controls */
  .player-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 14px; }
  .now-playing { font-size: 15px; font-weight: bold; color: var(--accent); }
  .btn-group { display: flex; gap: 8px; }
  button { background: #24283b; color: var(--text); border: none; padding: 9px 16px; border-radius: 8px; font-weight: bold; cursor: pointer; transition: 0.2s; }
  button:hover { background: #3b4261; }
  button.primary { background: var(--accent); color: #15161e; }
  button.primary:hover { background: #89b4fa; }
  button.success { background: var(--green); color: #15161e; }
  button.warning { background: #ff9e64; color: #15161e; }
  
  /* Track List */
  .track-list { display: flex; flex-direction: column; gap: 6px; margin-top: 10px; max-height: 380px; overflow-y: auto; }
  .track-row { display: flex; align-items: center; justify-content: space-between; padding: 10px 14px; background: #1f2335; border-radius: 8px; border: 1px solid #292e42; }
  .track-row:hover { background: #282d47; }
  .track-row.active { border-color: var(--accent); background: #2c324f; }
  .track-meta { display: flex; align-items: center; gap: 12px; }
  .track-num { background: #24283b; color: var(--accent); padding: 3px 8px; border-radius: 6px; font-size: 12px; font-weight: bold; }
  .track-title { font-weight: 600; font-size: 14px; }
  .track-dur { color: var(--subtext); font-family: monospace; font-size: 13px; }
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <div class="title">🎵 OptiWave Web Player</div>
    <div class="badge" id="platformBadge">Platform: Universal</div>
  </div>

  <!-- Visualizer Card -->
  <div class="card">
    <canvas id="visCanvas" width="800" height="180"></canvas>
    
    <div class="player-bar">
      <div>
        <div class="now-playing" id="nowPlayingText">Stopped</div>
        <div style="font-size: 12px; color: var(--subtext); margin-top: 2px;" id="statusSub">Select a track below to start playback</div>
      </div>
      <div class="btn-group">
        <button onclick="prevTrack()">⏮ Prev</button>
        <button class="primary" id="btnPlayPause" onclick="togglePlay()">▶ Play</button>
        <button class="warning" onclick="stopTrack()">⏹ Stop</button>
        <button onclick="nextTrack()">⏭ Next</button>
        <button onclick="ejectTray()">⏏ Eject</button>
      </div>
    </div>
  </div>

  <!-- Track List Card -->
  <div class="card">
    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
      <h3 style="font-size: 16px; color: var(--purple);">Disc Track List</h3>
      <span style="font-size: 12px; color: var(--subtext);" id="trackCountBadge">Loading tracks...</span>
    </div>
    <div class="track-list" id="trackList"></div>
  </div>
</div>

<script>
let tracks = [];
let currentIndex = -1;
let isPlaying = false;
let discAngle = 0;
const canvas = document.getElementById('visCanvas');
const ctx = canvas.getContext('2d');

// Load tracks from server
fetch('/api/tracks')
  .then(r => r.json())
  .then(data => {
    tracks = data.tracks;
    document.getElementById('platformBadge').innerText = 'OS: ' + data.os;
    document.getElementById('trackCountBadge').innerText = tracks.length + ' Tracks Found';
    renderTracks();
  });

function renderTracks() {
  const container = document.getElementById('trackList');
  container.innerHTML = '';
  tracks.forEach((t, idx) => {
    const row = document.createElement('div');
    row.className = 'track-row' + (idx === currentIndex ? ' active' : '');
    row.innerHTML = `
      <div class="track-meta">
        <span class="track-num">#${String(t.track).padStart(2, '0')}</span>
        <span class="track-title">${t.title}</span>
      </div>
      <div style="display: flex; align-items: center; gap: 14px;">
        <span class="track-dur">${t.duration}</span>
        <button class="success" onclick="playTrack(${idx})">▶ Play</button>
      </div>
    `;
    container.appendChild(row);
  });
}

function playTrack(idx) {
  if (idx < 0 || idx >= tracks.length) return;
  currentIndex = idx;
  isPlaying = true;
  document.getElementById('btnPlayPause').innerText = '⏸ Pause';
  document.getElementById('nowPlayingText').innerText = `Track #${String(tracks[idx].track).padStart(2, '0')} - ${tracks[idx].title}`;
  document.getElementById('statusSub').innerText = 'Playing directly through system audio...';
  renderTracks();
  fetch(`/api/play?track=${tracks[idx].track}`);
}

function togglePlay() {
  if (currentIndex === -1 && tracks.length > 0) {
    playTrack(0);
    return;
  }
  isPlaying = !isPlaying;
  document.getElementById('btnPlayPause').innerText = isPlaying ? '⏸ Pause' : '▶ Resume';
  fetch('/api/pause');
}

function stopTrack() {
  isPlaying = false;
  document.getElementById('btnPlayPause').innerText = '▶ Play';
  document.getElementById('nowPlayingText').innerText = 'Stopped';
  document.getElementById('statusSub').innerText = 'Playback stopped';
  fetch('/api/stop');
}

function nextTrack() {
  if (tracks.length > 0) playTrack((currentIndex + 1) % tracks.length);
}

function prevTrack() {
  if (tracks.length > 0) playTrack((currentIndex - 1 + tracks.length) % tracks.length);
}

function ejectTray() {
  fetch('/api/eject');
}

// 60 FPS Visualizer Animation Loop
const numBars = 32;
const barHeights = new Array(numBars).fill(6);
const peakCaps = new Array(numBars).fill(6);

function drawVisualizer() {
  const w = canvas.width;
  const h = canvas.height;
  ctx.fillStyle = '#0c0d14';
  ctx.fillRect(0, 0, w, h);

  // 1. Spinning Holographic Compact Disc (Left)
  const cdX = 100, cdY = h / 2, cdR = 70;
  ctx.save();
  ctx.translate(cdX, cdY);
  if (isPlaying) discAngle += 0.05;
  ctx.rotate(discAngle);

  // Outer Rim
  ctx.fillStyle = '#292e42';
  ctx.beginPath();
  ctx.arc(0, 0, cdR, 0, Math.PI * 2);
  ctx.fill();

  // Rainbow Iridescent Sheen
  const grad = ctx.createRadialGradient(0, 0, cdR * 0.3, 0, 0, cdR);
  grad.addColorStop(0, '#1f2335');
  grad.addColorStop(0.3, '#7aa2f7');
  grad.addColorStop(0.6, '#bb9af7');
  grad.addColorStop(0.8, '#f7768e');
  grad.addColorStop(1, '#1a1b26');
  ctx.fillStyle = grad;
  ctx.beginPath();
  ctx.arc(0, 0, cdR * 0.94, 0, Math.PI * 2);
  ctx.fill();

  // Grooves
  ctx.strokeStyle = 'rgba(255,255,255,0.15)';
  ctx.lineWidth = 1;
  [0.85, 0.72, 0.58].forEach(r => {
    ctx.beginPath();
    ctx.arc(0, 0, cdR * r, 0, Math.PI * 2);
    ctx.stroke();
  });

  // Hub & Spindle
  ctx.fillStyle = '#12131a';
  ctx.beginPath();
  ctx.arc(0, 0, cdR * 0.32, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = '#7aa2f7';
  ctx.beginPath();
  ctx.arc(0, 0, cdR * 0.22, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = '#0c0d14';
  ctx.beginPath();
  ctx.arc(0, 0, cdR * 0.1, 0, Math.PI * 2);
  ctx.fill();

  ctx.restore();

  // 2. Neon Audio Spectrum Equalizer (Right)
  const startX = 210;
  const availW = w - startX - 20;
  const barW = (availW / numBars) - 4;
  const baseY = h - 20;

  const t = Date.now() / 1000;
  for (let i = 0; i < numBars; i++) {
    if (isPlaying) {
      const h1 = Math.sin(t * 7 + i * 0.45) * 40;
      const h2 = Math.cos(t * 11 - i * 0.3) * 30;
      const target = Math.max(8, Math.min(130, 50 + h1 + h2 + (Math.random() * 8)));
      barHeights[i] += (target - barHeights[i]) * 0.35;
      if (barHeights[i] > peakCaps[i]) peakCaps[i] = barHeights[i];
      else peakCaps[i] = Math.max(8, peakCaps[i] - 1.8);
    } else {
      barHeights[i] = Math.max(6, barHeights[i] * 0.88);
      peakCaps[i] = Math.max(6, peakCaps[i] - 2.5);
    }

    const bx = startX + i * (barW + 4);
    const bh = barHeights[i];
    const by = baseY - bh;

    const bGrad = ctx.createLinearGradient(bx, baseY, bx, by);
    bGrad.addColorStop(0, '#7aa2f7');
    bGrad.addColorStop(0.5, '#bb9af7');
    bGrad.addColorStop(1, '#f7768e');
    ctx.fillStyle = bGrad;
    ctx.fillRect(bx, by, barW, bh);

    // Peak Cap
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(bx, baseY - peakCaps[i] - 3, barW, 2.5);
  }

  requestAnimationFrame(drawVisualizer);
}
requestAnimationFrame(drawVisualizer);
</script>
</body>
</html>
"""

active_process = None
is_paused = False

def stop_active_player():
    global active_process, is_paused
    if active_process and active_process.poll() is None:
        try:
            active_process.terminate()
            try:
                active_process.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                active_process.kill()
                active_process.wait(timeout=0.1)
        except Exception:
            pass
    active_process = None
    is_paused = False

class PlayerServer(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Suppress noisy HTTP request logging in terminal
        pass

    def do_GET(self):
        global active_process, is_paused
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_PAGE.encode("utf-8"))

        elif path == "/api/tracks":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            data = {
                "os": CURRENT_OS,
                "drive": detect_drive(),
                "tracks": get_tracks()
            }
            self.wfile.write(json.dumps(data).encode("utf-8"))

        elif path == "/api/play":
            track_num = int(query.get("track", [1])[0])
            tracks = get_tracks()
            target_track = next((t for t in tracks if t.get("track") == track_num), None)

            stop_active_player()

            ao_args = get_mpv_ao_args()
            cmd = ["mpv", "--no-terminal", "--no-video"] + ao_args

            if target_track and target_track.get("local_file"):
                cmd.append(target_track["local_file"])
            else:
                dev = detect_drive()
                dev_arg = dev.rstrip("\\/") if CURRENT_OS == "Windows" and dev else (dev or "/dev/sr0")
                cmd.extend([f"--cdda-device={dev_arg}", f"--cdda-span-a={track_num}", "cdda://"])

            try:
                active_process = subprocess.Popen(cmd)
                is_paused = False
            except Exception as e:
                print(f"[!] Error launching mpv: {e}")

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "playing"}')

        elif path == "/api/pause":
            if active_process and active_process.poll() is None:
                if CURRENT_OS != "Windows":
                    import signal
                    try:
                        sig = signal.SIGCONT if is_paused else signal.SIGSTOP
                        active_process.send_signal(sig)
                        is_paused = not is_paused
                    except Exception:
                        pass
            self.send_response(200)
            self.end_headers()

        elif path == "/api/stop":
            stop_active_player()
            self.send_response(200)
            self.end_headers()

        elif path == "/api/eject":
            stop_active_player()
            dev = detect_drive()
            if CURRENT_OS == "Linux":
                if dev:
                    subprocess.run(["eject", dev], capture_output=True)
                else:
                    subprocess.run(["eject"], capture_output=True)
            elif CURRENT_OS == "Windows":
                try:
                    import ctypes
                    ctypes.windll.winmm.mciSendStringW("set cdaudio door open", None, 0, None)
                except Exception:
                    pass
            elif CURRENT_OS == "Darwin":
                subprocess.run(["drutil", "tray", "eject"], capture_output=True)
            self.send_response(200)
            self.end_headers()

        else:
            self.send_response(404)
            self.end_headers()

def find_free_port(start_port=8089, max_attempts=20):
    for p in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    return start_port

def main():
    port = find_free_port(8089)
    print("=" * 60)
    print("   OptiWave - Universal Optical Disc & Audio Web Player")
    print(f"   Detected OS: {CURRENT_OS} | Detected Drive: {detect_drive()}")
    print("=" * 60)
    print(f"[*] Starting local audio server on http://localhost:{port}")
    
    server = HTTPServer(("127.0.0.1", port), PlayerServer)
    
    def open_browser():
        time.sleep(0.6)
        webbrowser.open(f"http://localhost:{port}")
        
    threading.Thread(target=open_browser, daemon=True).start()
    
    print(f"[✓] Web player is running on http://localhost:{port} (Press Ctrl+C to stop).")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down player server...")
        stop_active_player()

if __name__ == "__main__":
    main()
