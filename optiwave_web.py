#!/usr/bin/env python3
"""
Universal Cross-Platform CD/DVD & Audio Web Player
==================================================
Runs on Linux, Windows, and macOS with ZERO extra dependencies.
Uses Python's standard library and opens a sleek HTML5 Canvas
visualizer with real-time dancing equalizer and rotating holographic disc.
"""

import os
import re
import glob
import json
import time
import shutil
import socket
import platform
import subprocess
import tempfile
import webbrowser
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

CURRENT_OS = platform.system()

IPC_SOCK_PATH = (
    os.path.join(tempfile.gettempdir(), "optiwave_web_mpv.sock")
    if CURRENT_OS != "Windows"
    else r"\\.\pipe\optiwave_web_mpv"
)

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
        seen = set()
        for dev in devs:
            real = os.path.realpath(dev)
            if real not in seen:
                seen.add(real)
                return dev
        if os.path.exists("/dev/cdrom"):
            return "/dev/cdrom"
        return None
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
        return None
    elif CURRENT_OS == "Darwin":
        try:
            out = subprocess.check_output(["drutil", "status"], text=True)
            m = re.search(r"Name:\s*(/dev/[a-zA-Z0-9]+)", out)
            if m:
                return m.group(1).replace("/dev/disk", "/dev/rdisk")
        except Exception:
            pass
        return None
    return None


def get_linux_mountpoint_for(device):
    if CURRENT_OS != "Linux" or not device:
        return None
    try:
        target_real = os.path.realpath(device)
        with open("/proc/mounts", "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 2:
                    continue
                src = parts[0]
                if src == device or (src.startswith("/dev/") and os.path.realpath(src) == target_real):
                    return (
                        parts[1]
                        .replace("\\040", " ")
                        .replace("\\011", "\t")
                        .replace("\\012", "\n")
                        .replace("\\134", "\\")
                    )
    except OSError:
        pass
    return None


def _decode_udev_escaped(val):
    if not val:
        return ""
    buf = bytearray()
    i = 0
    n = len(val)
    while i < n:
        if val[i] == "\\" and i + 3 < n and val[i + 1] == "x":
            try:
                buf.append(int(val[i + 2:i + 4], 16))
                i += 4
                continue
            except ValueError:
                pass
        buf.extend(val[i].encode("utf-8"))
        i += 1
    return buf.decode("utf-8", errors="replace")


def _read_sysfs_diskseq(device):
    try:
        base = os.path.basename(os.path.realpath(device))
        path = f"/sys/block/{base}/diskseq"
        if os.path.exists(path):
            with open(path, "r") as f:
                return f.read().strip()
    except OSError:
        pass
    return ""


def probe_linux_udev(device):
    if CURRENT_OS != "Linux" or not device:
        return None
    try:
        props = {}
        try:
            st = os.stat(device)
            udev_db = f"/run/udev/data/b{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}"
            with open(udev_db, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("E:") and "=" in line:
                        k, v = line[2:].rstrip("\n").split("=", 1)
                        props[k] = v
        except OSError:
            pass

        if not props and shutil.which("udevadm"):
            res = subprocess.run(
                ["udevadm", "info", "--query=property", f"--name={device}"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            if res.returncode != 0:
                return None
            for line in res.stdout.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    props[k] = v

        if not props:
            return None

        def _int(key):
            try:
                return int(props.get(key, "0"))
            except ValueError:
                return 0

        if props.get("ID_CDROM_MEDIA_BD") == "1":
            media_kind = "Blu-ray"
        elif props.get("ID_CDROM_MEDIA_DVD_PLUS_RW") == "1":
            media_kind = "DVD+RW"
        elif props.get("ID_CDROM_MEDIA_DVD_PLUS_R") == "1":
            media_kind = "DVD+R"
        elif props.get("ID_CDROM_MEDIA_DVD_RW") == "1":
            media_kind = "DVD-RW"
        elif props.get("ID_CDROM_MEDIA_DVD_R") == "1":
            media_kind = "DVD-R"
        elif props.get("ID_CDROM_MEDIA_DVD") == "1":
            media_kind = "DVD"
        elif props.get("ID_CDROM_MEDIA_CD_RW") == "1":
            media_kind = "CD-RW"
        elif props.get("ID_CDROM_MEDIA_CD_R") == "1":
            media_kind = "CD-R"
        elif props.get("ID_CDROM_MEDIA_CD") == "1":
            media_kind = "CD"
        else:
            media_kind = "Optical Disc"

        label = _decode_udev_escaped(props.get("ID_FS_LABEL_ENC", "")) or props.get("ID_FS_LABEL", "")
        audio_tracks = _int("ID_CDROM_MEDIA_TRACK_COUNT_AUDIO")
        data_tracks = _int("ID_CDROM_MEDIA_TRACK_COUNT_DATA")
        media_state = props.get("ID_CDROM_MEDIA_STATE", "")
        fs_usage = props.get("ID_FS_USAGE", "")
        media_known = bool(
            media_state == "blank"
            or audio_tracks > 0
            or data_tracks > 0
            or fs_usage == "filesystem"
        )
        return {
            "diskseq": props.get("DISKSEQ") or _read_sysfs_diskseq(device),
            "has_media": props.get("ID_CDROM_MEDIA") == "1",
            "processing": props.get("ID_PROCESSING") == "1",
            "media_known": media_known,
            "media_state": media_state,
            "fs_type": props.get("ID_FS_TYPE", ""),
            "fs_label": label.strip(),
            "fs_uuid": props.get("ID_FS_UUID", ""),
            "fs_usage": fs_usage,
            "audio_tracks": audio_tracks,
            "data_tracks": data_tracks,
            "media_kind": media_kind,
        }
    except Exception:
        return None


def get_disc_info(dev=None):
    if dev is None:
        dev = detect_drive()
    if not dev:
        return {
            "drive": None,
            "disc_type": "no_drive",
            "status_text": "No Drive Found",
            "label": "",
            "fs_type": "",
            "media_kind": "",
            "mountpoint": None,
            "fingerprint": "no_drive",
        }

    mountpoint = get_linux_mountpoint_for(dev) if CURRENT_OS == "Linux" else None
    udev = probe_linux_udev(dev) if CURRENT_OS == "Linux" else None

    if udev is None:
        fp = f"{dev}|mounted={mountpoint or ''}"
        return {
            "drive": dev,
            "disc_type": "data" if mountpoint else "unknown",
            "status_text": f"Data Disc ({os.path.basename(mountpoint)})" if mountpoint else "Optical Drive Ready",
            "label": os.path.basename(mountpoint) if mountpoint else "",
            "fs_type": "",
            "media_kind": "Optical Disc",
            "mountpoint": mountpoint,
            "fingerprint": fp,
        }

    fp = "|".join([
        dev,
        udev["diskseq"],
        str(int(udev["has_media"])),
        str(int(udev["processing"])),
        udev["media_state"],
        udev["fs_type"],
        udev["fs_uuid"],
        udev["fs_label"],
        str(udev["audio_tracks"]),
        str(udev["data_tracks"]),
        mountpoint or "",
    ])

    label = udev["fs_label"] or (os.path.basename(mountpoint.rstrip("/")) if mountpoint else "")
    if udev["processing"] and not mountpoint and not udev.get("media_known"):
        disc_type = "loading"
        status_text = f"Loading {udev['media_kind']}..."
    elif udev["has_media"] and udev["media_state"] == "blank":
        disc_type = "blank"
        status_text = f"Blank {udev['media_kind']}"
    elif udev["audio_tracks"] > 0 and udev["data_tracks"] > 0:
        disc_type = "mixed"
        status_text = f"Mixed-Mode CD ({udev['audio_tracks']} Audio + Data)"
    elif udev["audio_tracks"] > 0:
        disc_type = "audio"
        status_text = f"Audio CD ({udev['audio_tracks']} Tracks)"
    elif mountpoint or udev["data_tracks"] > 0 or udev["fs_usage"] == "filesystem":
        disc_type = "data"
        name = f" — {label}" if label else ""
        status_text = f"{udev['media_kind']} Data Disc{name}" if mountpoint else f"{udev['media_kind']} Data Disc (Not Mounted)"
    elif not udev["has_media"]:
        disc_type = "empty"
        status_text = "No Disc Inserted"
    else:
        disc_type = "unknown"
        status_text = "Disc Present"

    return {
        "drive": dev,
        "disc_type": disc_type,
        "status_text": status_text,
        "label": label,
        "fs_type": udev["fs_type"],
        "media_kind": udev["media_kind"],
        "mountpoint": mountpoint,
        "fingerprint": fp,
    }


def scan_audio_directory(folder_dir, duration_label="File"):
    audio_exts = (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".opus", ".aac", ".wma")
    found = []
    try:
        for root, dirs, files in os.walk(folder_dir):
            dirs.sort(key=str.lower)
            for fname in sorted(files, key=str.lower):
                if fname.lower().endswith(audio_exts):
                    full_path = os.path.join(root, fname)
                    if os.path.isfile(full_path):
                        stem, ext = os.path.splitext(fname)
                        fmt = ext.lstrip(".").upper() or "AUDIO"
                        try:
                            size_mb = os.path.getsize(full_path) / (1024 * 1024)
                            dur_str = f"{size_mb:.1f} MB"
                        except OSError:
                            dur_str = duration_label
                        found.append({
                            "track": len(found) + 1,
                            "title": stem.replace("_", " "),
                            "filename": fname,
                            "format": fmt,
                            "duration": dur_str,
                            "duration_sec": 200,
                            "local_file": full_path,
                        })
    except OSError:
        pass
    return found


def get_tracks(source="auto", custom_dir=None):
    # Explicit local library presets / custom folder
    if source == "music":
        music_dir = os.path.expanduser("~/Music")
        return (scan_audio_directory(music_dir) if os.path.isdir(music_dir) else []), "My Music", music_dir
    if source == "downloads":
        dl_dir = os.path.expanduser("~/Downloads")
        return (scan_audio_directory(dl_dir) if os.path.isdir(dl_dir) else []), "Downloads", dl_dir
    if source == "folder" and custom_dir and os.path.isdir(custom_dir):
        return scan_audio_directory(custom_dir), os.path.basename(custom_dir.rstrip(os.sep)) or custom_dir, custom_dir

    tracks = []
    dev = detect_drive()

    # macOS .aiff disc inspection
    if CURRENT_OS == "Darwin":
        try:
            volumes = glob.glob("/Volumes/*")
            for vol in volumes:
                aiff_files = sorted(glob.glob(os.path.join(vol, "*.aiff")))
                if aiff_files:
                    for idx, aiff in enumerate(aiff_files, start=1):
                        base = os.path.basename(aiff)
                        title = os.path.splitext(base)[0]
                        tracks.append({
                            "track": idx,
                            "title": title,
                            "filename": base,
                            "format": "CD",
                            "duration": "Audio Track",
                            "duration_sec": 180,
                            "local_file": aiff,
                        })
                    return tracks, "Audio CD", vol
        except Exception:
            pass

    if CURRENT_OS == "Linux" and dev:
        udev = probe_linux_udev(dev)
        # Fast path: if drive is mounted as a data/MP3 disc, scan its audio files directly
        mountpoint = get_linux_mountpoint_for(dev)
        if mountpoint and os.path.isdir(mountpoint):
            disc_files = scan_audio_directory(mountpoint, duration_label="Disc File")
            if disc_files:
                return disc_files, "Data Disc", mountpoint

        # Skip blocking TOC ioctls if udev reports empty, loading, blank, or pure data disc
        skip_toc = bool(
            udev is not None
            and (
                not udev["has_media"]
                or (udev["processing"] and not udev.get("media_known"))
                or udev["media_state"] == "blank"
                or (udev["audio_tracks"] == 0 and (udev["data_tracks"] > 0 or udev["fs_usage"] == "filesystem"))
            )
        )

        if not skip_toc and HAS_FCNTL and os.path.exists(dev):
            try:
                CDROM_DISC_STATUS = 0x5327
                CDS_DATA_1, CDS_DATA_2, CDS_XA_2_1, CDS_XA_2_2 = 101, 102, 103, 104
                CDROMREADTOCHDR = 0x5305
                CDROMREADTOCENTRY = 0x5306
                CD_MSF = 0x02

                fd = None
                offsets = []
                try:
                    fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
                    try:
                        disc_status = fcntl.ioctl(fd, CDROM_DISC_STATUS, 0x7fffffff)
                    except Exception:
                        disc_status = None

                    if disc_status not in (CDS_DATA_1, CDS_DATA_2, CDS_XA_2_1, CDS_XA_2_2):
                        tochdr = bytearray(2)
                        fcntl.ioctl(fd, CDROMREADTOCHDR, tochdr)
                        start_trk, end_trk = tochdr[0], tochdr[1]
                        if start_trk >= 1 and end_trk >= start_trk and end_trk <= 99:
                            for trk in range(start_trk, end_trk + 1):
                                entry = bytearray(12)
                                entry[0] = trk
                                entry[2] = CD_MSF
                                fcntl.ioctl(fd, CDROMREADTOCENTRY, entry)
                                is_data = bool((entry[1] >> 4) & 0x04)
                                frames = (entry[4] * 60 + entry[5]) * 75 + entry[6]
                                offsets.append((trk, frames, is_data))

                            leadout = bytearray(12)
                            leadout[0] = 0xAA
                            leadout[2] = CD_MSF
                            fcntl.ioctl(fd, CDROMREADTOCENTRY, leadout)
                            total_frames = (leadout[4] * 60 + leadout[5]) * 75 + leadout[6]
                            offsets.append(("Leadout", total_frames, False))
                finally:
                    if fd is not None:
                        try:
                            os.close(fd)
                        except Exception:
                            pass

                for i in range(len(offsets) - 1):
                    trk_num, s_f, is_data = offsets[i]
                    _, n_f, _ = offsets[i + 1]
                    if is_data:
                        continue
                    dur_sec = max(0, (n_f - s_f) // 75)
                    m, s = dur_sec // 60, dur_sec % 60
                    tracks.append({
                        "track": trk_num,
                        "title": f"Track {trk_num:02d}",
                        "format": "CD",
                        "duration": f"{m:02d}:{s:02d}",
                        "duration_sec": dur_sec,
                        "is_cdda": True,
                    })
            except Exception:
                pass

    # Windows .cda inspection (playback must still use cdda://, not the .cda stub)
    elif CURRENT_OS == "Windows" and dev and os.path.exists(dev + "\\"):
        try:
            cda = sorted(glob.glob(os.path.join(dev + "\\", "*.cda")))
            for idx, _ in enumerate(cda, start=1):
                tracks.append({
                    "track": idx,
                    "title": f"Track {idx:02d}",
                    "format": "CD",
                    "duration": "Audio Track",
                    "duration_sec": 180,
                    "is_cdda": True,
                })
        except OSError:
            pass

    if tracks:
        return tracks, "Audio CD", dev or ""

    # If user explicitly asked for CD only
    if source == "cd":
        return [], "Optical Drive", dev or ""

    # Fallback to local audio folders (~/Music first, then ~/Downloads)
    for label, candidate in (("My Music", os.path.expanduser("~/Music")), ("Downloads", os.path.expanduser("~/Downloads"))):
        if os.path.isdir(candidate):
            local_tracks = scan_audio_directory(candidate)
            if local_tracks:
                return local_tracks, label, candidate

    return [], "My Music", os.path.expanduser("~/Music")


APP_ICON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons", "optiwave.svg")

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>OptiWave — Modern Music &amp; Disc Player</title>
<link rel="icon" type="image/svg+xml" href="/icon.svg">
<style>
  :root {
    --bg: #070912;
    --glass: rgba(17, 21, 36, 0.72);
    --glass-strong: rgba(20, 24, 42, 0.88);
    --border: rgba(148, 163, 255, 0.14);
    --border-hi: rgba(122, 162, 247, 0.42);
    --text: #eef2ff;
    --muted: #8b95b7;
    --c1: #22d3ee;
    --c2: #a855f7;
    --c3: #f472b6;
    --glow: rgba(168, 85, 247, 0.28);
    --orb1: rgba(34, 211, 238, 0.22);
    --orb2: rgba(168, 85, 247, 0.24);
    --orb3: rgba(244, 114, 182, 0.18);
  }
  [data-theme="aurora"] {
    --c1: #34d399;
    --c2: #38bdf8;
    --c3: #818cf8;
    --glow: rgba(56, 189, 248, 0.28);
    --orb1: rgba(52, 211, 153, 0.20);
    --orb2: rgba(56, 189, 248, 0.22);
    --orb3: rgba(129, 140, 248, 0.20);
  }
  [data-theme="sunset"] {
    --c1: #fbbf24;
    --c2: #fb7185;
    --c3: #c084fc;
    --glow: rgba(251, 113, 133, 0.28);
    --orb1: rgba(251, 191, 36, 0.18);
    --orb2: rgba(251, 113, 133, 0.22);
    --orb3: rgba(192, 132, 252, 0.20);
  }

  * {
    box-sizing: border-box;
    margin: 0;
    padding: 0;
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
  }
  html, body { min-height: 100%; }
  body {
    background: var(--bg);
    color: var(--text);
    padding: 22px 18px 40px;
    display: flex;
    justify-content: center;
    overflow-x: hidden;
    position: relative;
  }

  /* Ambient Background Orbs */
  .ambient {
    position: fixed;
    inset: 0;
    z-index: 0;
    pointer-events: none;
    overflow: hidden;
  }
  .orb {
    position: absolute;
    border-radius: 50%;
    filter: blur(90px);
    opacity: 0.72;
    transition: background 0.8s ease, opacity 0.6s ease;
    animation: drift 16s ease-in-out infinite alternate;
  }
  .orb.o1 { width: 460px; height: 460px; top: -140px; left: -80px; background: var(--orb1); }
  .orb.o2 { width: 520px; height: 520px; top: 18%; right: -150px; background: var(--orb2); animation-delay: -5s; }
  .orb.o3 { width: 420px; height: 420px; bottom: -140px; left: 28%; background: var(--orb3); animation-delay: -10s; }
  body.playing .orb { opacity: 1; }

  @keyframes drift {
    from { transform: translate(0, 0) scale(1); }
    to { transform: translate(40px, -28px) scale(1.08); }
  }

  /* Splash */
  #splash {
    position: fixed;
    inset: 0;
    z-index: 9999;
    background: radial-gradient(circle at center, #151933 0%, #070912 68%);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    transition: opacity 0.45s cubic-bezier(0.22, 1, 0.36, 1), visibility 0.45s ease;
  }
  #splash.hide { opacity: 0; visibility: hidden; pointer-events: none; }
  .splash-stage { position: relative; width: 168px; height: 168px; display: flex; align-items: center; justify-content: center; }
  .splash-ring {
    position: absolute;
    width: 108px; height: 108px;
    border-radius: 50%;
    border: 2px solid var(--c1);
    opacity: 0;
    animation: ringPulse 1.1s cubic-bezier(0.16, 1, 0.3, 1) forwards;
  }
  .splash-ring.r2 { border-color: var(--c2); animation-delay: 0.14s; }
  .splash-ring.r3 { border-color: var(--c3); animation-delay: 0.28s; }
  .splash-logo {
    width: 112px; height: 112px;
    filter: drop-shadow(0 0 28px var(--glow));
    animation: logoPop 0.85s cubic-bezier(0.22, 1, 0.36, 1) forwards;
  }
  .splash-title {
    margin-top: 16px;
    font-size: 32px;
    font-weight: 800;
    letter-spacing: -0.5px;
    background: linear-gradient(90deg, var(--c1), var(--c2), var(--c3));
    -webkit-background-clip: text;
    background-clip: text;
    color: transparent;
    animation: fadeUp 0.6s 0.12s cubic-bezier(0.22, 1, 0.36, 1) both;
  }
  .splash-sub {
    margin-top: 4px;
    font-size: 13px;
    color: var(--muted);
    animation: fadeUp 0.6s 0.22s cubic-bezier(0.22, 1, 0.36, 1) both;
  }

  @keyframes ringPulse {
    0% { transform: scale(0.75); opacity: 0.72; }
    100% { transform: scale(2.7); opacity: 0; }
  }
  @keyframes logoPop {
    0% { transform: scale(0.4) rotate(-140deg); opacity: 0; }
    65% { transform: scale(1.06) rotate(8deg); opacity: 1; }
    100% { transform: scale(1) rotate(0deg); opacity: 1; }
  }
  @keyframes fadeUp {
    from { transform: translateY(12px); opacity: 0; }
    to { transform: translateY(0); opacity: 1; }
  }
  @keyframes spin360 {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
  }
  @keyframes eqBounce {
    0%, 100% { transform: scaleY(0.3); }
    50% { transform: scaleY(1); }
  }

  .app {
    position: relative;
    z-index: 1;
    width: 100%;
    max-width: 920px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  /* Glass Surface */
  .glass {
    background: var(--glass);
    backdrop-filter: blur(24px) saturate(140%);
    -webkit-backdrop-filter: blur(24px) saturate(140%);
    border: 1px solid var(--border);
    border-radius: 22px;
    box-shadow: 0 20px 60px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.06);
  }

  /* Top Bar */
  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    padding: 4px 2px;
    animation: fadeUp 0.45s 0.05s ease both;
  }
  .brand { display: flex; align-items: center; gap: 12px; }
  .brand img {
    width: 38px; height: 38px;
    filter: drop-shadow(0 0 14px var(--glow));
  }
  .brand-title {
    font-size: 22px;
    font-weight: 800;
    letter-spacing: -0.4px;
    background: linear-gradient(90deg, var(--c1), var(--c2), var(--c3));
    -webkit-background-clip: text;
    background-clip: text;
    color: transparent;
  }
  .brand-sub { font-size: 11.5px; color: var(--muted); }

  .top-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .theme-dots {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 5px 9px;
  }
  .dot {
    width: 14px; height: 14px;
    border-radius: 50%;
    border: 2px solid transparent;
    cursor: pointer;
    padding: 0;
    transition: transform 0.16s ease, border-color 0.2s ease;
  }
  .dot:hover { transform: scale(1.18); }
  .dot.active { border-color: #fff; transform: scale(1.15); }
  .dot.cyber { background: linear-gradient(135deg, #22d3ee, #a855f7, #f472b6); }
  .dot.aurora { background: linear-gradient(135deg, #34d399, #38bdf8, #818cf8); }
  .dot.sunset { background: linear-gradient(135deg, #fbbf24, #fb7185, #c084fc); }

  .pill-btn {
    background: rgba(255, 255, 255, 0.05);
    color: var(--text);
    border: 1px solid var(--border);
    padding: 7px 13px;
    border-radius: 999px;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    transition: all 0.18s ease;
  }
  .pill-btn svg { width: 14px; height: 14px; flex-shrink: 0; }
  .pill-btn:hover { background: rgba(255, 255, 255, 0.1); border-color: var(--border-hi); transform: translateY(-1px); }
  .pill-btn.active {
    background: linear-gradient(135deg, color-mix(in srgb, var(--c1) 24%, transparent), color-mix(in srgb, var(--c2) 24%, transparent));
    border-color: var(--c1);
    color: #fff;
  }
  .pill-btn:disabled {
    opacity: 0.38;
    cursor: not-allowed;
    transform: none;
  }
  .pill-btn.spinning svg { animation: spin360 0.7s linear infinite; }

  /* Hero Stage */
  .hero {
    padding: 18px;
    transition: border-color 0.3s ease, box-shadow 0.3s ease;
    animation: fadeUp 0.5s 0.12s ease both;
  }
  body.playing .hero {
    border-color: rgba(168, 85, 247, 0.38);
    box-shadow: 0 24px 70px rgba(0, 0, 0, 0.5), 0 0 42px var(--glow), inset 0 1px 0 rgba(255, 255, 255, 0.09);
  }
  .stage-wrap {
    position: relative;
    border-radius: 16px;
    overflow: hidden;
    border: 1px solid rgba(255, 255, 255, 0.07);
    background: #060811;
  }
  #visCanvas {
    width: 100%;
    height: 220px;
    display: block;
  }
  .vis-switch {
    position: absolute;
    top: 12px;
    right: 12px;
    display: inline-flex;
    gap: 4px;
    padding: 4px;
    border-radius: 999px;
    background: rgba(8, 10, 20, 0.65);
    backdrop-filter: blur(12px);
    border: 1px solid rgba(255, 255, 255, 0.1);
  }
  .vis-tab {
    background: transparent;
    border: none;
    color: var(--muted);
    font-size: 11px;
    font-weight: 700;
    padding: 5px 11px;
    border-radius: 999px;
    cursor: pointer;
    letter-spacing: 0.2px;
    transition: all 0.18s ease;
  }
  .vis-tab:hover { color: #fff; }
  .vis-tab.active {
    color: #080a14;
    background: linear-gradient(90deg, var(--c1), var(--c2));
  }
  .stage-meta {
    position: absolute;
    left: 16px;
    bottom: 12px;
    display: flex;
    align-items: center;
    gap: 8px;
    pointer-events: none;
  }
  .live-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
    color: var(--muted);
    background: rgba(8, 10, 20, 0.68);
    border: 1px solid rgba(255, 255, 255, 0.08);
    backdrop-filter: blur(10px);
  }
  .live-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--muted); }
  body.playing .live-chip { color: #fff; border-color: rgba(255, 255, 255, 0.18); }
  body.playing .live-dot { background: var(--c1); box-shadow: 0 0 8px var(--c1); }

  /* Now Playing & Scrubber */
  .np-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-top: 16px;
    flex-wrap: wrap;
  }
  .np-info { min-width: 0; flex: 1; }
  .np-title {
    font-size: 19px;
    font-weight: 800;
    letter-spacing: -0.3px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .np-sub {
    font-size: 12.5px;
    color: var(--muted);
    margin-top: 2px;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .fmt-badge {
    display: inline-flex;
    align-items: center;
    padding: 2px 7px;
    border-radius: 6px;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 0.4px;
    color: var(--c1);
    background: color-mix(in srgb, var(--c1) 14%, transparent);
    border: 1px solid color-mix(in srgb, var(--c1) 32%, transparent);
  }

  .scrubber {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-top: 14px;
  }
  .time-lbl {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11.5px;
    color: var(--muted);
    min-width: 38px;
    font-variant-numeric: tabular-nums;
  }
  .time-lbl.end { text-align: right; }

  /* Custom Range Sliders */
  input[type="range"].slider {
    -webkit-appearance: none;
    appearance: none;
    flex: 1;
    height: 6px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.12);
    outline: none;
    cursor: pointer;
    --pct: 0%;
    background-image: linear-gradient(90deg, var(--c1), var(--c2), var(--c3));
    background-size: var(--pct) 100%;
    background-repeat: no-repeat;
  }
  input[type="range"].slider::-webkit-slider-thumb {
    -webkit-appearance: none;
    appearance: none;
    width: 14px; height: 14px;
    border-radius: 50%;
    background: #fff;
    box-shadow: 0 0 10px var(--glow), 0 1px 4px rgba(0, 0, 0, 0.5);
    transition: transform 0.14s ease;
  }
  input[type="range"].slider:hover::-webkit-slider-thumb { transform: scale(1.22); }
  input[type="range"].slider::-moz-range-thumb {
    width: 14px; height: 14px;
    border: none;
    border-radius: 50%;
    background: #fff;
    box-shadow: 0 0 10px var(--glow);
  }

  /* Transport Controls */
  .controls-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-top: 14px;
    flex-wrap: wrap;
  }
  .transport {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .icon-btn {
    width: 40px; height: 40px;
    border-radius: 50%;
    border: 1px solid transparent;
    background: rgba(255, 255, 255, 0.05);
    color: var(--text);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: all 0.16s ease;
  }
  .icon-btn svg { width: 18px; height: 18px; }
  .icon-btn:hover { background: rgba(255, 255, 255, 0.12); transform: translateY(-1px); }
  .icon-btn:active { transform: scale(0.94); }
  .icon-btn.active { color: var(--c1); background: color-mix(in srgb, var(--c1) 16%, transparent); border-color: color-mix(in srgb, var(--c1) 36%, transparent); }
  .icon-btn.sm { width: 34px; height: 34px; }
  .icon-btn.sm svg { width: 16px; height: 16px; }

  .play-hero {
    width: 56px; height: 56px;
    border-radius: 50%;
    border: none;
    color: #080a14;
    background: linear-gradient(135deg, var(--c1), var(--c2), var(--c3));
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    box-shadow: 0 8px 28px var(--glow);
    transition: transform 0.16s ease, box-shadow 0.2s ease;
  }
  .play-hero svg { width: 24px; height: 24px; }
  .play-hero:hover { transform: scale(1.07); box-shadow: 0 10px 34px var(--glow); }
  .play-hero:active { transform: scale(0.95); }

  .vol-box {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 150px;
  }
  .vol-box .slider { max-width: 110px; --pct: 85%; }
  .kbd-hint {
    font-size: 11px;
    color: var(--muted);
    display: flex;
    align-items: center;
    gap: 6px;
  }
  kbd {
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 5px;
    padding: 1px 5px;
    font-size: 10px;
    font-family: ui-monospace, monospace;
    color: var(--text);
  }

  /* Optical Drive Drawer (Hidden by default for laptop users without CD) */
  .disc-drawer {
    padding: 14px 18px;
    display: none;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    animation: fadeUp 0.25s ease both;
  }
  .disc-drawer.open { display: flex; }
  .disc-meta { font-size: 13px; color: var(--muted); }
  .disc-meta strong { color: var(--text); }

  /* Library Card */
  .library {
    padding: 18px;
    animation: fadeUp 0.52s 0.2s ease both;
  }
  .lib-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    margin-bottom: 12px;
  }
  .source-tabs { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .search-wrap {
    position: relative;
    flex: 1;
    min-width: 190px;
    max-width: 280px;
  }
  .search-wrap svg {
    position: absolute;
    left: 11px;
    top: 50%;
    transform: translateY(-50%);
    width: 14px; height: 14px;
    color: var(--muted);
    pointer-events: none;
  }
  .search-input {
    width: 100%;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 7px 14px 7px 32px;
    color: var(--text);
    font-size: 12.5px;
    outline: none;
    transition: border-color 0.2s ease, background 0.2s ease;
  }
  .search-input:focus { border-color: var(--c1); background: rgba(255, 255, 255, 0.08); }
  .search-input::placeholder { color: var(--muted); }

  .lib-sub {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 12px;
    color: var(--muted);
    margin-bottom: 10px;
    padding: 0 4px;
  }

  .track-list {
    display: flex;
    flex-direction: column;
    gap: 4px;
    max-height: 390px;
    overflow-y: auto;
    padding-right: 4px;
  }
  .track-list::-webkit-scrollbar { width: 6px; }
  .track-list::-webkit-scrollbar-track { background: transparent; }
  .track-list::-webkit-scrollbar-thumb { background: rgba(255, 255, 255, 0.14); border-radius: 999px; }
  .track-list::-webkit-scrollbar-thumb:hover { background: var(--c1); }

  .track-row {
    display: grid;
    grid-template-columns: 38px 1fr auto auto;
    align-items: center;
    gap: 12px;
    padding: 9px 12px;
    border-radius: 12px;
    border: 1px solid transparent;
    cursor: pointer;
    transition: background 0.16s ease, border-color 0.18s ease, transform 0.15s ease;
  }
  .track-row:hover {
    background: rgba(255, 255, 255, 0.06);
    border-color: rgba(255, 255, 255, 0.08);
    transform: translateX(2px);
  }
  .track-row.active {
    background: linear-gradient(90deg, color-mix(in srgb, var(--c1) 14%, transparent), color-mix(in srgb, var(--c2) 10%, transparent));
    border-color: color-mix(in srgb, var(--c1) 38%, transparent);
  }
  .idx-cell {
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 12.5px;
    font-weight: 700;
    color: var(--muted);
    font-variant-numeric: tabular-nums;
  }
  .track-row.active .idx-cell { color: var(--c1); }
  .mini-eq { display: inline-flex; align-items: flex-end; gap: 2px; height: 13px; }
  .mini-eq span {
    width: 3px; height: 100%;
    border-radius: 2px;
    background: linear-gradient(180deg, var(--c1), var(--c3));
    transform-origin: bottom;
    animation: eqBounce 0.7s ease-in-out infinite;
  }
  .mini-eq span:nth-child(2) { animation-delay: -0.22s; }
  .mini-eq span:nth-child(3) { animation-delay: -0.45s; }
  body:not(.playing) .mini-eq span { animation-play-state: paused; transform: scaleY(0.35); }

  .t-title {
    font-size: 13.8px;
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .track-row.active .t-title { color: #fff; }
  .t-dur {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 12px;
    color: var(--muted);
    font-variant-numeric: tabular-nums;
  }

  .empty-state {
    text-align: center;
    padding: 36px 18px;
    color: var(--muted);
    font-size: 13.5px;
    line-height: 1.6;
  }
  .empty-state strong { color: var(--text); display: block; font-size: 15px; margin-bottom: 4px; }

  /* Folder Modal */
  .modal-back {
    position: fixed;
    inset: 0;
    z-index: 500;
    background: rgba(4, 6, 14, 0.72);
    backdrop-filter: blur(8px);
    display: none;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }
  .modal-back.open { display: flex; }
  .modal {
    width: 100%;
    max-width: 460px;
    padding: 22px;
  }
  .modal h3 { font-size: 17px; font-weight: 800; margin-bottom: 6px; }
  .modal p { font-size: 12.5px; color: var(--muted); margin-bottom: 14px; }
  .modal input[type="text"] {
    width: 100%;
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 10px 14px;
    color: var(--text);
    font-size: 13px;
    outline: none;
    margin-bottom: 14px;
  }
  .modal input[type="text"]:focus { border-color: var(--c1); }
  .modal-actions { display: flex; justify-content: flex-end; gap: 8px; }
  .btn-grad {
    border: none;
    border-radius: 999px;
    padding: 8px 18px;
    font-size: 12.5px;
    font-weight: 700;
    color: #080a14;
    background: linear-gradient(90deg, var(--c1), var(--c2));
    cursor: pointer;
  }

  @media (max-width: 640px) {
    .kbd-hint { display: none; }
    #visCanvas { height: 185px; }
    .track-row { grid-template-columns: 32px 1fr auto; }
    .track-row .fmt-badge { display: none; }
  }
</style>
</head>
<body>
<div class="ambient">
  <div class="orb o1"></div>
  <div class="orb o2"></div>
  <div class="orb o3"></div>
</div>

<!-- Opening Splash -->
<div id="splash">
  <div class="splash-stage">
    <div class="splash-ring"></div>
    <div class="splash-ring r2"></div>
    <div class="splash-ring r3"></div>
    <img src="/icon.svg" alt="OptiWave" class="splash-logo">
  </div>
  <div class="splash-title">OptiWave</div>
  <div class="splash-sub">Your Modern Music &amp; Disc Studio</div>
</div>

<div class="app">
  <!-- Header -->
  <header class="topbar">
    <div class="brand">
      <img src="/icon.svg" alt="OptiWave">
      <div>
        <div class="brand-title">OptiWave</div>
        <div class="brand-sub" id="platformSub">Music Player &amp; Audio Visualizer</div>
      </div>
    </div>
    <div class="top-actions">
      <div class="theme-dots" title="Switch accent theme">
        <button class="dot cyber active" data-theme="cyber" aria-label="Cyber theme" onclick="setTheme('cyber')"></button>
        <button class="dot aurora" data-theme="aurora" aria-label="Aurora theme" onclick="setTheme('aurora')"></button>
        <button class="dot sunset" data-theme="sunset" aria-label="Sunset theme" onclick="setTheme('sunset')"></button>
      </div>
      <button class="pill-btn" id="btnDiscDrawer" onclick="toggleDiscDrawer()" title="Optical Drive Controls">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/></svg>
        CD Drive
      </button>
      <button class="pill-btn" id="btnRefresh" onclick="loadTracks()" title="Refresh Library">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><polyline points="21 3 21 9 15 9"/></svg>
        Refresh
      </button>
    </div>
  </header>

  <!-- Collapsible CD Drive Drawer -->
  <section class="glass disc-drawer" id="discDrawer">
    <div class="disc-meta">
      <strong id="discStatusHeading">Optical Drive</strong>
      <span id="discDetail"> — Insert an Audio CD or use your local music folders below.</span>
    </div>
    <div style="display:flex; gap:8px;">
      <button class="pill-btn" onclick="switchSource('cd')">Load CD</button>
      <button class="pill-btn" id="btnEjectTray" onclick="ejectTray()" disabled title="Available when a disc is detected">
        <svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 5l-7 9h14zM5 17h14v2H5z"/></svg>
        Eject Tray
      </button>
      <button class="pill-btn" id="btnOpenTray" onclick="openTray()" disabled title="Available when no disc is in the drive">
        <svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 5l-7 9h14zM5 17h14v2H5z"/></svg>
        Open Tray
      </button>
    </div>
  </section>

  <!-- Hero Visualizer & Player Dock -->
  <section class="glass hero">
    <div class="stage-wrap">
      <canvas id="visCanvas" width="880" height="220"></canvas>
      <div class="vis-switch" role="tablist" aria-label="Visualizer mode">
        <button class="vis-tab active" data-mode="disc" onclick="setVisMode('disc')">Disc</button>
        <button class="vis-tab" data-mode="wave" onclick="setVisMode('wave')">Wave</button>
        <button class="vis-tab" data-mode="bars" onclick="setVisMode('bars')">Bars</button>
      </div>
      <div class="stage-meta">
        <div class="live-chip"><span class="live-dot"></span><span id="liveState">IDLE</span></div>
      </div>
    </div>

    <div class="np-row">
      <div class="np-info">
        <div class="np-title" id="nowPlayingText">Ready to play</div>
        <div class="np-sub">
          <span class="fmt-badge" id="nowFormat" style="display:none;">MP3</span>
          <span id="statusSub">Pick any track from your library or drop in a CD</span>
        </div>
      </div>
      <div class="kbd-hint">
        <span><kbd>Space</kbd> Play</span>
        <span><kbd>←</kbd><kbd>→</kbd> Seek</span>
        <span><kbd>/</kbd> Search</span>
      </div>
    </div>

    <div class="scrubber">
      <span class="time-lbl" id="timeCur">0:00</span>
      <input type="range" class="slider" id="seekBar" min="0" max="100" value="0" step="0.5" aria-label="Seek">
      <span class="time-lbl end" id="timeTot">0:00</span>
    </div>

    <div class="controls-bar">
      <div class="transport">
        <button class="icon-btn sm" id="btnShuffle" onclick="toggleShuffle()" title="Shuffle">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 3 21 3 21 8"/><line x1="4" y1="20" x2="21" y2="3"/><polyline points="21 16 21 21 16 21"/><line x1="15" y1="15" x2="21" y2="21"/><line x1="4" y1="4" x2="9" y2="9"/></svg>
        </button>
        <button class="icon-btn" onclick="prevTrack()" title="Previous">
          <svg viewBox="0 0 24 24" fill="currentColor"><path d="M6 6h2v12H6zm3.5 6L18 18V6z"/></svg>
        </button>
        <button class="play-hero" id="btnPlayPause" onclick="togglePlay()" title="Play / Pause"></button>
        <button class="icon-btn" onclick="nextTrack()" title="Next">
          <svg viewBox="0 0 24 24" fill="currentColor"><path d="M16 6h2v12h-2zM6 18l8.5-6L6 6z"/></svg>
        </button>
        <button class="icon-btn sm" id="btnRepeat" onclick="cycleRepeat()" title="Repeat: Off">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>
        </button>
        <button class="icon-btn sm" onclick="stopTrack()" title="Stop">
          <svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2.5"/></svg>
        </button>
      </div>

      <div class="vol-box">
        <button class="icon-btn sm" id="btnMute" onclick="toggleMute()" title="Mute (M)">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>
        </button>
        <input type="range" class="slider" id="volBar" min="0" max="120" value="85" aria-label="Volume">
      </div>
    </div>
  </section>

  <!-- Music Library -->
  <section class="glass library">
    <div class="lib-head">
      <div class="source-tabs">
        <button class="pill-btn active" data-src="auto" onclick="switchSource('auto')">All / Auto</button>
        <button class="pill-btn" data-src="music" onclick="switchSource('music')">My Music</button>
        <button class="pill-btn" data-src="downloads" onclick="switchSource('downloads')">Downloads</button>
        <button class="pill-btn" onclick="openFolderModal()">+ Open Folder</button>
      </div>
      <div class="search-wrap">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
        <input type="text" class="search-input" id="searchInput" placeholder="Search tracks..." oninput="renderTracks()">
      </div>
    </div>
    <div class="lib-sub">
      <span id="sourceLabel">Loading library...</span>
      <span id="trackCountBadge">0 tracks</span>
    </div>
    <div class="track-list" id="trackList"></div>
  </section>
</div>

<!-- Open Folder Modal -->
<div class="modal-back" id="folderModal" onclick="if(event.target===this) closeFolderModal()">
  <div class="glass modal">
    <h3>Open Music Folder</h3>
    <p>Enter the full path to any folder containing MP3, FLAC, WAV, OGG, or M4A files.</p>
    <input type="text" id="folderPathInput" placeholder="e.g. ~/Music/Synthwave" onkeydown="if(event.key==='Enter') submitFolder()">
    <div class="modal-actions">
      <button class="pill-btn" onclick="closeFolderModal()">Cancel</button>
      <button class="btn-grad" onclick="submitFolder()">Load Songs</button>
    </div>
  </div>
</div>

<script>
const SVG_PLAY = '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>';
const SVG_PAUSE = '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1.2"/><rect x="14" y="5" width="4" height="14" rx="1.2"/></svg>';
const SVG_VOL = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>';
const SVG_MUTE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>';
const SVG_REPEAT = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>';
const SVG_REPEAT_ONE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/><text x="12" y="15" font-size="8" font-weight="800" text-anchor="middle" fill="currentColor" stroke="none">1</text></svg>';

const THEMES = {
  cyber:  { c1: '#22d3ee', c2: '#a855f7', c3: '#f472b6', glow: 'rgba(168,85,247,0.34)' },
  aurora: { c1: '#34d399', c2: '#38bdf8', c3: '#818cf8', glow: 'rgba(56,189,248,0.34)' },
  sunset: { c1: '#fbbf24', c2: '#fb7185', c3: '#c084fc', glow: 'rgba(251,113,133,0.34)' },
};

let themeName = localStorage.getItem('optiwave_theme') || 'cyber';
let visMode = localStorage.getItem('optiwave_vis') || 'disc';
let tracks = [];
let currentIndex = -1;
let isPlaying = false;
let isPaused = false;
let shuffleOn = false;
let repeatMode = 'off'; // 'off' | 'all' | 'one'
let isMuted = false;
let volume = 85;
let curTime = 0;
let totTime = 0;
let isSeeking = false;
let discAngle = 0;
let discSpeed = 0.003;
let lastDiscFingerprint = null;
let lastDiscType = 'unknown';
let currentSource = 'auto';
const DISC_DETECTED_TYPES = new Set(['audio', 'mixed', 'data', 'video_dvd', 'blank']);

function syncTrayButtons(discType, hasDrive = true) {
  if (typeof discType === 'string') lastDiscType = discType;
  const ejectBtn = document.getElementById('btnEjectTray');
  const openBtn = document.getElementById('btnOpenTray');
  if (ejectBtn) ejectBtn.disabled = !(hasDrive && DISC_DETECTED_TYPES.has(lastDiscType));
  if (openBtn) openBtn.disabled = !(hasDrive && lastDiscType === 'empty');
}
let customFolder = '';

const canvas = document.getElementById('visCanvas');
const ctx = canvas.getContext('2d');
const seekBar = document.getElementById('seekBar');
const volBar = document.getElementById('volBar');

function fmtTime(sec) {
  if (!Number.isFinite(sec) || sec < 0) return '0:00';
  const s = Math.floor(sec);
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}

function setSliderFill(el, pct) {
  el.style.setProperty('--pct', Math.max(0, Math.min(100, pct)) + '%');
}

function setTheme(name) {
  if (!THEMES[name]) name = 'cyber';
  themeName = name;
  localStorage.setItem('optiwave_theme', name);
  if (name === 'cyber') document.documentElement.removeAttribute('data-theme');
  else document.documentElement.setAttribute('data-theme', name);
  document.querySelectorAll('.dot').forEach(d => d.classList.toggle('active', d.dataset.theme === name));
}
setTheme(themeName);

function setVisMode(mode) {
  visMode = mode;
  localStorage.setItem('optiwave_vis', mode);
  document.querySelectorAll('.vis-tab').forEach(b => b.classList.toggle('active', b.dataset.mode === mode));
}
setVisMode(visMode);

function setPlayPauseButton(playingNow) {
  document.getElementById('btnPlayPause').innerHTML = playingNow ? SVG_PAUSE : SVG_PLAY;
  document.body.classList.toggle('playing', playingNow);
  document.getElementById('liveState').textContent = playingNow ? 'PLAYING' : (isPaused ? 'PAUSED' : 'IDLE');
}
setPlayPauseButton(false);

setTimeout(() => {
  const splash = document.getElementById('splash');
  if (splash) splash.classList.add('hide');
}, 950);

function toggleDiscDrawer() {
  document.getElementById('discDrawer').classList.toggle('open');
  document.getElementById('btnDiscDrawer').classList.toggle('active');
}

function openFolderModal() {
  document.getElementById('folderModal').classList.add('open');
  setTimeout(() => document.getElementById('folderPathInput').focus(), 40);
}
function closeFolderModal() {
  document.getElementById('folderModal').classList.remove('open');
}
function submitFolder() {
  const p = document.getElementById('folderPathInput').value.trim();
  if (!p) return;
  customFolder = p;
  closeFolderModal();
  switchSource('folder');
}

function switchSource(src) {
  currentSource = src;
  document.querySelectorAll('[data-src]').forEach(b => b.classList.toggle('active', b.dataset.src === src));
  const params = new URLSearchParams({ source: src });
  if (src === 'folder' && customFolder) params.set('path', customFolder);
  fetch('/api/library?' + params.toString())
    .then(r => r.json().then(body => ({ ok: r.ok, body })))
    .then(({ ok, body }) => {
      if (!ok) {
        document.getElementById('statusSub').textContent = body.error || 'Could not open folder';
        return;
      }
      applyTracksResponse(body);
    })
    .catch(err => {
      document.getElementById('statusSub').textContent = 'Library error: ' + err.message;
    });
}

function applyTracksResponse(data) {
  tracks = data.tracks || [];
  currentIndex = tracks.findIndex(t => t.local_file && tracks[currentIndex] && t.local_file === tracks[currentIndex].local_file);
  document.getElementById('platformSub').textContent = 'Modern Music & Disc Studio • ' + (data.os || 'Universal');
  if (data.disc) {
    lastDiscFingerprint = data.disc.fingerprint;
    const hasDrive = Boolean(data.disc.drive);
    document.getElementById('discStatusHeading').textContent = data.disc.status_text || 'Optical Drive';
    document.getElementById('discDetail').textContent = hasDrive
      ? ' • Drive: ' + data.disc.drive
      : ' • No optical drive detected — enjoy local laptop playback!';
    if (data.disc.disc_type === 'audio' || data.disc.disc_type === 'mixed') {
      document.getElementById('btnDiscDrawer').classList.add('active');
    }
    syncTrayButtons(data.disc.disc_type, hasDrive);
  }
  document.getElementById('sourceLabel').textContent = data.source_label || 'Library';
  document.getElementById('trackCountBadge').textContent = tracks.length + (tracks.length === 1 ? ' track' : ' tracks');
  renderTracks();
}

function loadTracks() {
  const rBtn = document.getElementById('btnRefresh');
  if (rBtn) rBtn.classList.add('spinning');
  const params = new URLSearchParams({ source: currentSource });
  if (currentSource === 'folder' && customFolder) params.set('path', customFolder);
  fetch('/api/tracks?' + params.toString())
    .then(r => {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    })
    .then(applyTracksResponse)
    .catch(err => {
      document.getElementById('statusSub').textContent = 'Failed to load tracks: ' + err.message;
    })
    .finally(() => {
      if (rBtn) setTimeout(() => rBtn.classList.remove('spinning'), 350);
    });
}
loadTracks();

function renderTracks() {
  const container = document.getElementById('trackList');
  const query = (document.getElementById('searchInput').value || '').trim().toLowerCase();
  container.textContent = '';

  const filtered = tracks
    .map((t, idx) => ({ t, idx }))
    .filter(({ t }) => !query || t.title.toLowerCase().includes(query) || (t.filename || '').toLowerCase().includes(query));

  if (tracks.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    const strong = document.createElement('strong');
    strong.textContent = 'No songs found here yet';
    empty.appendChild(strong);
    empty.appendChild(document.createTextNode('Drop music files in ~/Music or ~/Downloads, click "+ Open Folder", or insert an Audio CD.'));
    container.appendChild(empty);
    return;
  }

  if (filtered.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    empty.textContent = 'No tracks match "' + query + '".';
    container.appendChild(empty);
    return;
  }

  filtered.forEach(({ t, idx }) => {
    const row = document.createElement('div');
    row.className = 'track-row' + (idx === currentIndex ? ' active' : '');
    row.addEventListener('click', () => playTrack(idx));

    const idxCell = document.createElement('div');
    idxCell.className = 'idx-cell';
    if (idx === currentIndex && (isPlaying || isPaused)) {
      const eq = document.createElement('div');
      eq.className = 'mini-eq';
      eq.innerHTML = '<span></span><span></span><span></span>';
      idxCell.appendChild(eq);
    } else {
      idxCell.textContent = String(t.track).padStart(2, '0');
    }

    const title = document.createElement('div');
    title.className = 't-title';
    title.textContent = t.title;
    title.title = t.filename || t.title;

    const fmt = document.createElement('span');
    fmt.className = 'fmt-badge';
    fmt.textContent = t.format || (t.is_cdda ? 'CD' : 'AUDIO');

    const dur = document.createElement('span');
    dur.className = 't-dur';
    dur.textContent = t.duration || '';

    row.appendChild(idxCell);
    row.appendChild(title);
    row.appendChild(fmt);
    row.appendChild(dur);
    container.appendChild(row);
  });
}

function resetUiStopped(subtitle) {
  isPlaying = false;
  isPaused = false;
  curTime = 0;
  totTime = 0;
  seekBar.value = 0;
  setSliderFill(seekBar, 0);
  document.getElementById('timeCur').textContent = '0:00';
  document.getElementById('timeTot').textContent = '0:00';
  setPlayPauseButton(false);
  document.getElementById('nowPlayingText').textContent = 'Ready to play';
  document.getElementById('nowFormat').style.display = 'none';
  document.getElementById('statusSub').textContent = subtitle || 'Pick any track from your library';
  renderTracks();
}

function playTrack(idx) {
  if (idx < 0 || idx >= tracks.length) return;
  const track = tracks[idx];
  fetch('/api/play?track=' + encodeURIComponent(track.track))
    .then(r => r.json().then(body => ({ ok: r.ok, body })))
    .then(({ ok, body }) => {
      if (!ok) {
        resetUiStopped(body.error || 'Playback failed');
        return;
      }
      currentIndex = idx;
      isPlaying = true;
      isPaused = false;
      curTime = 0;
      totTime = track.duration_sec && track.is_cdda ? track.duration_sec : 0;
      setPlayPauseButton(true);
      document.getElementById('nowPlayingText').textContent = track.title;
      const fmtEl = document.getElementById('nowFormat');
      fmtEl.textContent = track.format || (track.is_cdda ? 'CD' : 'AUDIO');
      fmtEl.style.display = 'inline-flex';
      document.getElementById('statusSub').textContent = 'Playing through system audio';
      renderTracks();
      if (volume !== 100) fetch('/api/volume?level=' + encodeURIComponent(isMuted ? 0 : volume)).catch(() => {});
    })
    .catch(err => resetUiStopped('Playback error: ' + err.message));
}

function togglePlay() {
  if ((!isPlaying && !isPaused) || currentIndex === -1) {
    if (tracks.length > 0) playTrack(currentIndex >= 0 ? currentIndex : 0);
    return;
  }
  fetch('/api/pause')
    .then(r => r.json())
    .then(data => {
      if (data.status === 'stopped') {
        resetUiStopped('Playback ended');
        return;
      }
      isPaused = Boolean(data.paused);
      isPlaying = !isPaused;
      setPlayPauseButton(isPlaying);
      document.getElementById('statusSub').textContent = isPlaying ? 'Playing through system audio' : 'Paused';
      renderTracks();
    })
    .catch(err => { document.getElementById('statusSub').textContent = 'Pause error: ' + err.message; });
}

function stopTrack() {
  fetch('/api/stop').finally(() => resetUiStopped('Playback stopped'));
}

function nextTrack(autoAdvance = false) {
  if (tracks.length === 0) return;
  if (autoAdvance && repeatMode === 'one' && currentIndex >= 0) {
    playTrack(currentIndex);
    return;
  }
  if (shuffleOn && tracks.length > 1) {
    let n = currentIndex;
    while (n === currentIndex) n = Math.floor(Math.random() * tracks.length);
    playTrack(n);
    return;
  }
  if (autoAdvance && repeatMode === 'off' && currentIndex + 1 >= tracks.length) {
    resetUiStopped('Reached end of queue');
    return;
  }
  playTrack((currentIndex + 1) % tracks.length);
}

function prevTrack() {
  if (tracks.length === 0) return;
  if (curTime > 4 && (isPlaying || isPaused)) {
    fetch('/api/seek?pos=0').catch(() => {});
    curTime = 0;
    return;
  }
  playTrack((currentIndex - 1 + tracks.length) % tracks.length);
}

function toggleShuffle() {
  shuffleOn = !shuffleOn;
  document.getElementById('btnShuffle').classList.toggle('active', shuffleOn);
}

function cycleRepeat() {
  repeatMode = repeatMode === 'off' ? 'all' : (repeatMode === 'all' ? 'one' : 'off');
  const btn = document.getElementById('btnRepeat');
  btn.classList.toggle('active', repeatMode !== 'off');
  btn.innerHTML = repeatMode === 'one' ? SVG_REPEAT_ONE : SVG_REPEAT;
  btn.title = 'Repeat: ' + repeatMode.charAt(0).toUpperCase() + repeatMode.slice(1);
}

function toggleMute() {
  isMuted = !isMuted;
  document.getElementById('btnMute').innerHTML = isMuted ? SVG_MUTE : SVG_VOL;
  fetch('/api/mute').catch(() => {});
}

function runTrayAction(mode) {
  const ejectBtn = document.getElementById('btnEjectTray');
  const openBtn = document.getElementById('btnOpenTray');
  if (ejectBtn) ejectBtn.disabled = true;
  if (openBtn) openBtn.disabled = true;
  document.getElementById('statusSub').textContent = mode === 'open' ? 'Opening drive tray...' : 'Ejecting drive tray...';
  fetch('/api/eject?mode=' + encodeURIComponent(mode))
    .then(r => r.json().then(body => ({ ok: r.ok, body })))
    .then(({ ok, body }) => {
      currentIndex = -1;
      resetUiStopped(ok ? (mode === 'open' ? 'Tray opened' : 'Tray ejected') : (body.error || 'Tray action failed'));
      setTimeout(loadTracks, 500);
    })
    .catch(err => {
      document.getElementById('statusSub').textContent = 'Tray error: ' + err.message;
      syncTrayButtons(lastDiscType, lastDiscType !== 'no_drive');
    });
}

function ejectTray() {
  if (!DISC_DETECTED_TYPES.has(lastDiscType)) return;
  runTrayAction('eject');
}

function openTray() {
  if (lastDiscType !== 'empty') return;
  runTrayAction('open');
}

// Scrubber & Volume sliders
seekBar.addEventListener('input', () => {
  isSeeking = true;
  const pct = Number(seekBar.value);
  setSliderFill(seekBar, pct);
  if (totTime > 0) {
    document.getElementById('timeCur').textContent = fmtTime((pct / 100) * totTime);
  }
});
seekBar.addEventListener('change', () => {
  const pct = Number(seekBar.value);
  if (totTime > 0) {
    const pos = (pct / 100) * totTime;
    curTime = pos;
    fetch('/api/seek?pos=' + encodeURIComponent(pos.toFixed(1))).catch(() => {});
  }
  isSeeking = false;
});

setSliderFill(volBar, (volume / 120) * 100);
volBar.addEventListener('input', () => {
  volume = Number(volBar.value);
  setSliderFill(volBar, (volume / 120) * 100);
  if (volume === 0 && !isMuted) {
    isMuted = true;
    document.getElementById('btnMute').innerHTML = SVG_MUTE;
  } else if (volume > 0 && isMuted) {
    isMuted = false;
    document.getElementById('btnMute').innerHTML = SVG_VOL;
  }
  fetch('/api/volume?level=' + encodeURIComponent(volume)).catch(() => {});
});

// Keyboard shortcuts
document.addEventListener('keydown', (e) => {
  const tag = (e.target.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea') {
    if (e.key === 'Escape') { e.target.blur(); closeFolderModal(); }
    return;
  }
  if (e.key === ' ') { e.preventDefault(); togglePlay(); }
  else if (e.key === '/') { e.preventDefault(); document.getElementById('searchInput').focus(); }
  else if (e.key === 'm' || e.key === 'M') { toggleMute(); }
  else if (e.key === 'ArrowRight' && totTime > 0) {
    curTime = Math.min(totTime, curTime + 5);
    fetch('/api/seek?pos=' + encodeURIComponent(curTime.toFixed(1))).catch(() => {});
  } else if (e.key === 'ArrowLeft' && totTime > 0) {
    curTime = Math.max(0, curTime - 5);
    fetch('/api/seek?pos=' + encodeURIComponent(curTime.toFixed(1))).catch(() => {});
  } else if (e.key === 'ArrowUp') {
    e.preventDefault();
    volBar.value = Math.min(120, Number(volBar.value) + 5);
    volBar.dispatchEvent(new Event('input'));
  } else if (e.key === 'ArrowDown') {
    e.preventDefault();
    volBar.value = Math.max(0, Number(volBar.value) - 5);
    volBar.dispatchEvent(new Event('input'));
  }
});

// Poll playback status & live time position
setInterval(() => {
  fetch('/api/status')
    .then(r => r.json())
    .then(data => {
      if (currentSource === 'auto' && data.disc_fingerprint && lastDiscFingerprint !== null && data.disc_fingerprint !== lastDiscFingerprint) {
        lastDiscFingerprint = data.disc_fingerprint;
        if (!data.active && (isPlaying || isPaused)) resetUiStopped('Disc changed — reloading...');
        loadTracks();
        return;
      }
      if (data.disc_status_text) {
        document.getElementById('discStatusHeading').textContent = data.disc_status_text;
      }
      if (data.disc_type) {
        syncTrayButtons(data.disc_type, data.disc_type !== 'no_drive');
      }
      if (data.active && !isSeeking) {
        if (typeof data.time_pos === 'number') curTime = data.time_pos;
        if (typeof data.duration === 'number' && data.duration > 0) totTime = data.duration;
        document.getElementById('timeCur').textContent = fmtTime(curTime);
        document.getElementById('timeTot').textContent = fmtTime(totTime);
        if (totTime > 0) {
          const pct = Math.min(100, (curTime / totTime) * 100);
          seekBar.value = pct;
          setSliderFill(seekBar, pct);
        }
      }
      if (!data.active && (isPlaying || isPaused)) {
        if (data.natural_end && tracks.length > 0) nextTrack(true);
        else resetUiStopped(data.natural_end ? 'Reached end of queue' : 'Playback stopped');
      }
    })
    .catch(() => {});
}, 900);

// 60 FPS Multi-Mode Visualizer Engine (Disc / Wave / Bars)
const numBars = 36;
const barHeights = new Array(numBars).fill(5);
const peakCaps = new Array(numBars).fill(5);

function drawRoundRect(x, y, w, h, r) {
  r = Math.max(0, Math.min(r, w / 2, h / 2));
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + w - r, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + r);
  ctx.lineTo(x + w, y + h - r);
  ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  ctx.lineTo(x + r, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}

function drawDisc(cdX, cdY, cdR, th, pulse) {
  const halo = ctx.createRadialGradient(cdX, cdY, cdR * 0.45, cdX, cdY, cdR * 1.55);
  const ha = isPlaying ? (0.30 + 0.16 * pulse) : 0.11;
  halo.addColorStop(0, th.c2 + (isPlaying ? '66' : '22'));
  halo.addColorStop(0.55, th.c1 + (isPlaying ? '33' : '12'));
  halo.addColorStop(1, 'rgba(6,8,17,0)');
  ctx.fillStyle = halo;
  ctx.beginPath();
  ctx.arc(cdX, cdY, cdR * 1.55, 0, Math.PI * 2);
  ctx.fill();

  ctx.save();
  ctx.translate(cdX, cdY);
  ctx.rotate(discAngle);

  ctx.fillStyle = '#242942';
  ctx.beginPath();
  ctx.arc(0, 0, cdR, 0, Math.PI * 2);
  ctx.fill();

  const grad = ctx.createRadialGradient(0, 0, cdR * 0.28, 0, 0, cdR);
  grad.addColorStop(0, '#141726');
  grad.addColorStop(0.38, th.c1);
  grad.addColorStop(0.7, th.c2);
  grad.addColorStop(0.9, th.c3);
  grad.addColorStop(1, '#151829');
  ctx.fillStyle = grad;
  ctx.beginPath();
  ctx.arc(0, 0, cdR * 0.94, 0, Math.PI * 2);
  ctx.fill();

  ctx.strokeStyle = 'rgba(255,255,255,0.16)';
  ctx.lineWidth = 1;
  [0.88, 0.78, 0.68, 0.56, 0.46].forEach(r => {
    ctx.beginPath();
    ctx.arc(0, 0, cdR * r, 0, Math.PI * 2);
    ctx.stroke();
  });

  [0, Math.PI / 2, Math.PI, Math.PI * 1.5].forEach(rot => {
    ctx.save();
    ctx.rotate(rot);
    const b = ctx.createLinearGradient(0, 0, cdR * 0.92, 0);
    b.addColorStop(0, 'rgba(255,255,255,0)');
    b.addColorStop(0.5, isPlaying ? 'rgba(255,255,255,0.34)' : 'rgba(255,255,255,0.16)');
    b.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = b;
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(cdR * 0.92, -11);
    ctx.lineTo(cdR * 0.92, 11);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  });

  ctx.fillStyle = '#0e1120';
  ctx.beginPath();
  ctx.arc(0, 0, cdR * 0.36, 0, Math.PI * 2);
  ctx.fill();

  const hub = ctx.createRadialGradient(-5, -5, 2, 0, 0, cdR * 0.25);
  hub.addColorStop(0, '#eef2ff');
  hub.addColorStop(1, th.c2);
  ctx.fillStyle = hub;
  ctx.beginPath();
  ctx.arc(0, 0, cdR * 0.24, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = '#060811';
  ctx.beginPath();
  ctx.arc(0, 0, cdR * 0.11, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  if (isPlaying) {
    ctx.strokeStyle = th.c1 + 'aa';
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    ctx.arc(cdX, cdY, cdR * 1.08, discAngle * 1.35, discAngle * 1.35 + 1.05);
    ctx.stroke();
  }
}

function drawVisualizer() {
  const w = canvas.width;
  const h = canvas.height;
  const t = Date.now() / 1000;
  const pulse = 0.5 + 0.5 * Math.sin(t * (isPlaying ? 3.8 : 1.4));
  const th = THEMES[themeName] || THEMES.cyber;

  const bg = ctx.createLinearGradient(0, 0, w, h);
  bg.addColorStop(0, '#060812');
  bg.addColorStop(0.5, '#0d1022');
  bg.addColorStop(1, '#070914');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);

  // Update spectrum energy
  for (let i = 0; i < numBars; i++) {
    if (isPlaying) {
      const env = 0.68 + 0.32 * Math.sin((i / (numBars - 1)) * Math.PI);
      const h1 = Math.sin(t * 7.2 + i * 0.42) * 38;
      const h2 = Math.cos(t * 11.4 - i * 0.31) * 28;
      const h3 = Math.sin(t * 3.1 + i * 0.7) * 16;
      const target = Math.max(8, Math.min(140, (56 + h1 + h2 + h3 + Math.random() * 6) * env));
      barHeights[i] += (target - barHeights[i]) * 0.28;
      if (barHeights[i] > peakCaps[i]) peakCaps[i] = barHeights[i];
      else peakCaps[i] = Math.max(8, peakCaps[i] - 1.1);
    } else {
      barHeights[i] = Math.max(4, barHeights[i] * 0.9);
      peakCaps[i] = Math.max(4, peakCaps[i] - 1.4);
    }
  }

  const targetSpeed = isPlaying ? 0.042 : 0.003;
  discSpeed += (targetSpeed - discSpeed) * 0.08;
  discAngle = (discAngle + discSpeed) % (Math.PI * 2);

  if (visMode === 'disc') {
    drawDisc(122, h / 2, 74, th, pulse);

    const startX = 238;
    const availW = w - startX - 28;
    const gap = 4.5;
    const barW = (availW - gap * (numBars - 1)) / numBars;
    const baseY = h - 38;

    const lineG = ctx.createLinearGradient(startX, baseY, w - 28, baseY);
    lineG.addColorStop(0, th.c1 + '66');
    lineG.addColorStop(0.5, th.c2 + '88');
    lineG.addColorStop(1, th.c3 + '66');
    ctx.fillStyle = lineG;
    ctx.fillRect(startX, baseY + 1, availW, 1.2);

    for (let i = 0; i < numBars; i++) {
      const bx = startX + i * (barW + gap);
      const bh = barHeights[i];
      const by = baseY - bh;

      const bGrad = ctx.createLinearGradient(bx, baseY, bx, by);
      bGrad.addColorStop(0, th.c1);
      bGrad.addColorStop(0.55, th.c2);
      bGrad.addColorStop(1, th.c3);
      ctx.fillStyle = bGrad;
      drawRoundRect(bx, by, barW, bh, 3.5);
      ctx.fill();

      const rh = Math.min(20, bh * 0.25);
      const rGrad = ctx.createLinearGradient(bx, baseY + 3, bx, baseY + 3 + rh);
      rGrad.addColorStop(0, th.c1 + '44');
      rGrad.addColorStop(1, th.c1 + '00');
      ctx.fillStyle = rGrad;
      ctx.fillRect(bx, baseY + 3, barW, rh);

      ctx.fillStyle = 'rgba(248,250,252,0.92)';
      drawRoundRect(bx, baseY - peakCaps[i] - 4, barW, 2.5, 1.2);
      ctx.fill();
    }
  } else if (visMode === 'wave') {
    const layers = [
      { color: th.c3, amp: isPlaying ? 34 : 8, freq: 0.011, speed: 2.1, alpha: 0.48 },
      { color: th.c2, amp: isPlaying ? 46 : 11, freq: 0.014, speed: 3.0, alpha: 0.65 },
      { color: th.c1, amp: isPlaying ? 56 : 14, freq: 0.018, speed: 3.9, alpha: 0.92 },
    ];
    layers.forEach((L, li) => {
      ctx.save();
      ctx.beginPath();
      const midY = h / 2;
      for (let x = 0; x <= w; x += 6) {
        const env = Math.sin((x / w) * Math.PI);
        const y = midY
          + Math.sin(x * L.freq + t * L.speed + li) * L.amp * env
          + Math.cos(x * L.freq * 1.9 - t * (L.speed * 0.7)) * (L.amp * 0.35) * env;
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = L.color;
      ctx.globalAlpha = L.alpha;
      ctx.lineWidth = li === 2 ? 3 : 2;
      ctx.shadowBlur = isPlaying ? 18 : 6;
      ctx.shadowColor = L.color;
      ctx.stroke();
      ctx.restore();
    });
  } else {
    // Full-width center-mirrored spectrum bars
    const padX = 36;
    const availW = w - padX * 2;
    const gap = 6;
    const barW = (availW - gap * (numBars - 1)) / numBars;
    const midY = h / 2;
    for (let i = 0; i < numBars; i++) {
      const bx = padX + i * (barW + gap);
      const half = Math.max(4, barHeights[i] * 0.62);
      const grad = ctx.createLinearGradient(bx, midY - half, bx, midY + half);
      grad.addColorStop(0, th.c3);
      grad.addColorStop(0.5, th.c1);
      grad.addColorStop(1, th.c2);
      ctx.fillStyle = grad;
      drawRoundRect(bx, midY - half, barW, half * 2, barW / 2);
      ctx.fill();
    }
  }

  requestAnimationFrame(drawVisualizer);
}
requestAnimationFrame(drawVisualizer);
</script>
</body>
</html>
"""

player_lock = threading.Lock()
active_process = None
is_paused = False
user_stopped = False
cached_tracks = None


def send_mpv_ipc(command_list):
    """Sends a JSON IPC command to mpv with a short timeout."""
    if CURRENT_OS == "Windows":
        try:
            with open(IPC_SOCK_PATH, "r+b", buffering=0) as pipe:
                pipe.write(json.dumps({"command": command_list}).encode("utf-8") + b"\n")
                res = pipe.readline()
                return json.loads(res.decode("utf-8")) if res else None
        except Exception:
            return None
    else:
        if not hasattr(socket, "AF_UNIX") or not os.path.exists(IPC_SOCK_PATH):
            return None
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(0.3)
                s.connect(IPC_SOCK_PATH)
                s.sendall(json.dumps({"command": command_list}).encode("utf-8") + b"\n")
                res = s.recv(4096)
                if res:
                    return json.loads(res.split(b"\n")[0].decode("utf-8"))
                return None
        except Exception:
            return None


def _cleanup_ipc_socket():
    if CURRENT_OS != "Windows" and os.path.exists(IPC_SOCK_PATH):
        try:
            os.remove(IPC_SOCK_PATH)
        except OSError:
            pass


def stop_active_player():
    global active_process, is_paused, user_stopped
    with player_lock:
        user_stopped = True
        proc = active_process
        active_process = None
        is_paused = False

    if proc and proc.poll() is None:
        send_mpv_ipc(["quit"])
        try:
            proc.wait(timeout=0.3)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=0.2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=0.1)
                except Exception:
                    pass
    _cleanup_ipc_socket()


class PlayerServer(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Suppress noisy HTTP request logging in terminal
        pass

    def _send_json(self, status_code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        global active_process, is_paused, user_stopped, cached_tracks
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()

        elif path == "/icon.svg":
            if os.path.isfile(APP_ICON_PATH):
                with open(APP_ICON_PATH, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                self.send_header("Cache-Control", "public, max-age=3600")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        elif path == "/api/disc":
            self._send_json(200, get_disc_info())

        elif path == "/api/library":
            src = query.get("source", ["auto"])[0]
            raw_path = query.get("path", [""])[0]
            custom_dir = os.path.expanduser(raw_path) if raw_path else None
            if src == "folder" and (not custom_dir or not os.path.isdir(custom_dir)):
                self._send_json(400, {"error": f"Folder not found: {raw_path}"})
                return
            disc = get_disc_info()
            tracks, label, resolved = get_tracks(source=src, custom_dir=custom_dir)
            with player_lock:
                cached_tracks = tracks
            self._send_json(200, {
                "os": CURRENT_OS,
                "drive": disc["drive"],
                "disc": disc,
                "tracks": tracks,
                "source_label": label,
                "source_path": resolved,
            })

        elif path == "/api/tracks":
            src = query.get("source", ["auto"])[0]
            raw_path = query.get("path", [""])[0]
            custom_dir = os.path.expanduser(raw_path) if raw_path else None
            disc = get_disc_info()
            tracks, label, resolved = get_tracks(source=src, custom_dir=custom_dir)
            with player_lock:
                cached_tracks = tracks
            self._send_json(200, {
                "os": CURRENT_OS,
                "drive": disc["drive"],
                "disc": disc,
                "tracks": tracks,
                "source_label": label,
                "source_path": resolved,
            })

        elif path == "/api/status":
            disc = get_disc_info()
            with player_lock:
                proc = active_process
                if proc is not None and proc.poll() is not None:
                    rc = proc.returncode
                    natural = (not user_stopped) and (rc == 0)
                    active_process = None
                    is_paused = False
                    _cleanup_ipc_socket()
                    self._send_json(200, {
                        "active": False,
                        "paused": False,
                        "natural_end": natural,
                        "returncode": rc,
                        "disc_fingerprint": disc["fingerprint"],
                        "disc_status_text": disc["status_text"],
                        "disc_type": disc["disc_type"],
                    })
                    return
                active = proc is not None
                paused_now = is_paused if active else False
            time_pos = None
            duration = None
            if active:
                tp = send_mpv_ipc(["get_property", "time-pos"])
                dr = send_mpv_ipc(["get_property", "duration"])
                if isinstance(tp, dict) and isinstance(tp.get("data"), (int, float)):
                    time_pos = float(tp["data"])
                if isinstance(dr, dict) and isinstance(dr.get("data"), (int, float)):
                    duration = float(dr["data"])
            self._send_json(200, {
                "active": active,
                "paused": paused_now,
                "natural_end": False,
                "time_pos": time_pos,
                "duration": duration,
                "disc_fingerprint": disc["fingerprint"],
                "disc_status_text": disc["status_text"],
                "disc_type": disc["disc_type"],
            })

        elif path == "/api/seek":
            try:
                pos = max(0.0, float(query.get("pos", ["0"])[0]))
            except (ValueError, TypeError):
                self._send_json(400, {"error": "Invalid seek position"})
                return
            send_mpv_ipc(["set_property", "time-pos", pos])
            self._send_json(200, {"status": "ok", "pos": pos})

        elif path == "/api/volume":
            try:
                lvl = max(0.0, min(150.0, float(query.get("level", ["85"])[0])))
            except (ValueError, TypeError):
                self._send_json(400, {"error": "Invalid volume level"})
                return
            send_mpv_ipc(["set_property", "volume", lvl])
            self._send_json(200, {"status": "ok", "volume": lvl})

        elif path == "/api/mute":
            res = send_mpv_ipc(["cycle", "mute"])
            self._send_json(200, {"status": "ok", "res": bool(res)})

        elif path == "/api/play":
            raw_track = query.get("track", ["1"])[0]
            try:
                track_num = int(raw_track)
            except (ValueError, TypeError):
                self._send_json(400, {"error": f"Invalid track number: {raw_track}"})
                return

            if not shutil.which("mpv"):
                self._send_json(500, {"error": "mpv is not installed or not found in PATH."})
                return

            with player_lock:
                tracks = list(cached_tracks) if cached_tracks is not None else None
            if tracks is None:
                tracks, _, _ = get_tracks()
                with player_lock:
                    cached_tracks = tracks
            target_idx = next((i for i, t in enumerate(tracks) if t.get("track") == track_num), None)
            if target_idx is None:
                self._send_json(404, {"error": f"Track #{track_num} not found."})
                return
            target_track = tracks[target_idx]

            stop_active_player()
            _cleanup_ipc_socket()

            ao_args = get_mpv_ao_args()
            cmd = [
                "mpv",
                "--no-terminal",
                "--no-video",
                f"--input-ipc-server={IPC_SOCK_PATH}",
            ] + ao_args

            if target_track.get("local_file"):
                cmd.append(target_track["local_file"])
            else:
                dev = detect_drive()
                if not dev:
                    self._send_json(404, {"error": "No optical drive detected."})
                    return
                dev_arg = dev.rstrip("\\/") if CURRENT_OS == "Windows" else dev
                cmd.extend([f"--cdda-device={dev_arg}", f"--start=#{track_num}"])
                if target_idx + 1 < len(tracks) and tracks[target_idx + 1].get("is_cdda"):
                    cmd.append(f"--end=#{tracks[target_idx + 1]['track']}")
                cmd.append("cdda://")

            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                with player_lock:
                    active_process = proc
                    is_paused = False
                    user_stopped = False
            except Exception as e:
                print(f"[!] Error launching mpv: {e}")
                self._send_json(500, {"error": f"Error launching mpv: {e}"})
                return

            self._send_json(200, {"status": "playing", "track": track_num})

        elif path == "/api/pause":
            with player_lock:
                proc = active_process
                if not proc or proc.poll() is not None:
                    active_process = None
                    is_paused = False
                    self._send_json(200, {"status": "stopped", "paused": False})
                    return
                current_paused = is_paused

            res = send_mpv_ipc(["cycle", "pause"])
            if res is not None:
                with player_lock:
                    is_paused = not current_paused
                    new_paused = is_paused
                self._send_json(200, {"status": "paused" if new_paused else "playing", "paused": new_paused})
            else:
                self._send_json(200, {"status": "paused" if current_paused else "playing", "paused": current_paused})

        elif path == "/api/stop":
            stop_active_player()
            self._send_json(200, {"status": "stopped"})

        elif path == "/api/eject":
            mode = query.get("mode", ["eject"])[0]
            disc_before = get_disc_info()
            disc_type_now = disc_before.get("disc_type", "unknown")
            detected_types = ("audio", "mixed", "data", "video_dvd", "blank")
            if mode == "open" and disc_type_now != "empty":
                self._send_json(409, {"error": "Open Tray is only available when no disc is in the drive."})
                return
            if mode == "eject" and disc_type_now not in detected_types:
                self._send_json(409, {"error": "Eject Tray is only available when a disc is detected."})
                return
            stop_active_player()
            with player_lock:
                cached_tracks = None
            dev = detect_drive()
            try:
                if CURRENT_OS == "Linux":
                    ejected = False
                    last_err = ""
                    # 1. Preferred: UDisks2 D-Bus Drive.Eject (same fast path as file manager)
                    if dev and shutil.which("busctl"):
                        try:
                            dev_name = os.path.basename(os.path.realpath(dev))
                            block_path = f"/org/freedesktop/UDisks2/block_devices/{dev_name}"
                            if get_linux_mountpoint_for(dev):
                                subprocess.run(
                                    ["busctl", "call", "org.freedesktop.UDisks2", block_path,
                                     "org.freedesktop.UDisks2.Filesystem", "Unmount", "a{sv}", "0"],
                                    capture_output=True, text=True, timeout=10,
                                )
                            gp = subprocess.run(
                                ["busctl", "get-property", "org.freedesktop.UDisks2", block_path,
                                 "org.freedesktop.UDisks2.Block", "Drive"],
                                capture_output=True, text=True, timeout=3,
                            )
                            if gp.returncode == 0 and '"' in gp.stdout:
                                drive_path = gp.stdout.split('"')[1]
                                ej = subprocess.run(
                                    ["busctl", "call", "org.freedesktop.UDisks2", drive_path,
                                     "org.freedesktop.UDisks2.Drive", "Eject", "a{sv}", "0"],
                                    capture_output=True, text=True, timeout=15,
                                )
                                if ej.returncode == 0:
                                    ejected = True
                                else:
                                    last_err = (ej.stderr or "").strip()
                        except Exception as e:
                            last_err = str(e)
                    # 2. Fallback: SCSI eject (-s) then default eject
                    if not ejected:
                        for flags in (["-s", "-m"], ["-m"]):
                            cmd = ["eject"] + flags + ([dev] if dev else [])
                            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                            if res.returncode == 0:
                                ejected = True
                                break
                            last_err = (res.stderr or "").strip() or last_err
                    if not ejected:
                        self._send_json(500, {"error": last_err or "Unable to eject tray"})
                        return
                elif CURRENT_OS == "Windows":
                    import ctypes
                    ctypes.windll.winmm.mciSendStringW("set cdaudio door open", None, 0, None)
                elif CURRENT_OS == "Darwin":
                    subprocess.run(["drutil", "tray", "eject"], capture_output=True, timeout=6)
            except Exception as e:
                self._send_json(500, {"error": f"Eject failed: {e}"})
                return
            self._send_json(200, {"status": "ejected"})

        else:
            self._send_json(404, {"error": "Not found"})


class OptiWaveHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def find_free_port(start_port=8089, max_attempts=20):
    for p in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return start_port


def main():
    port = find_free_port(8089)
    print("=" * 60)
    print("   OptiWave - Universal Optical Disc & Audio Web Player")
    print(f"   Detected OS: {CURRENT_OS} | Detected Drive: {detect_drive()}")
    if not shutil.which("mpv"):
        print("   [!] Warning: 'mpv' not found in PATH. Playback requires mpv.")
    print("=" * 60)
    print(f"[*] Starting local audio server on http://localhost:{port}")

    server = OptiWaveHTTPServer(("127.0.0.1", port), PlayerServer)

    def open_browser():
        time.sleep(0.6)
        webbrowser.open(f"http://localhost:{port}")

    threading.Thread(target=open_browser, daemon=True).start()

    print(f"[✓] Web player is running on http://localhost:{port} (Press Ctrl+C to stop).")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down player server...")
    finally:
        stop_active_player()
        server.server_close()


if __name__ == "__main__":
    main()
