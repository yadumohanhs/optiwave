#!/usr/bin/env python3
"""
OptiWave - Optical Disc Manager & Universal Music Player
=========================================================
A modern, cross-platform graphical audio player and optical disc utility
with real-time animated eye-candy spectrum visualizer and spinning disc.

Engineered with asynchronous non-blocking hardware polling and thread-safe
UI dispatch to ensure 100% responsiveness without glitches or freezes.

Supports Linux, Windows, and macOS.
"""

import sys
import os
import glob
import shutil
import subprocess
import tempfile
import threading
import platform
import socket
import json
import time
import math
import random

CURRENT_OS = platform.system()  # 'Linux', 'Windows', 'Darwin'

try:
    import fcntl
    HAS_FCNTL = True
except ImportError:
    HAS_FCNTL = False

try:
    import gi
    gi.require_version('Gtk', '4.0')
    from gi.repository import Gtk, GLib, Gdk
    import cairo
    HAS_GTK4 = True
except (ImportError, ValueError) as err:
    HAS_GTK4 = False
    GTK_ERROR = str(err)

def get_mpv_ao_args():
    """Returns platform-optimal audio output driver flags for mpv."""
    if CURRENT_OS == "Windows":
        return ["--ao=wasapi,sdl"]
    elif CURRENT_OS == "Darwin":
        return ["--ao=coreaudio,sdl"]
    else:
        return ["--ao=pipewire,pulse,alsa"]

def format_cdda_device(device):
    """Formats the device string appropriately for mpv's --cdda-device option."""
    if not device:
        return ""
    if CURRENT_OS == "Windows":
        return device.rstrip("\\/")
    return device

# CDROM ioctl constants (Linux)
CDROM_DRIVE_STATUS = 0x5326
CDROM_DISC_STATUS  = 0x5327
CDROMEJECT         = 0x5309
CDROMREADTOCHDR    = 0x5305
CDROMREADTOCENTRY  = 0x5306
CD_MSF             = 0x02

# Linux CDROM_DISC_STATUS values
CDS_AUDIO          = 100
CDS_DATA_1         = 101
CDS_DATA_2         = 102
CDS_XA_2_1         = 103
CDS_XA_2_2         = 104
CDS_MIXED          = 105

IPC_SOCK_PATH = (
    os.path.join(tempfile.gettempdir(), "optiwave_mpv.sock")
    if CURRENT_OS != "Windows"
    else r"\\.\pipe\optiwave_mpv"
)

DRIVE_STATUS_MAP = {
    0: ("Unknown", "badge-gray"),
    1: ("No Disc Inserted", "badge-yellow"),
    2: ("Tray Open", "badge-orange"),
    3: ("Drive Busy / Loading", "badge-blue"),
    4: ("Disc Detected", "badge-green")
}


def _decode_udev_escaped(val):
    """Decodes udev \\xHH escapes as UTF-8 (e.g. spaces or non-ASCII chars in ID_FS_LABEL_ENC)."""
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
    """Reads cached udev properties for an optical device with ZERO disc laser I/O.
    Reads /run/udev/data/b<maj>:<min> directly (~0.05ms) and falls back to udevadm info.
    """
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
        elif props.get("ID_CDROM_MEDIA_DVD_PLUS_R_DL") == "1":
            media_kind = "DVD+R DL"
        elif props.get("ID_CDROM_MEDIA_DVD_PLUS_R") == "1":
            media_kind = "DVD+R"
        elif props.get("ID_CDROM_MEDIA_DVD_RW") == "1":
            media_kind = "DVD-RW"
        elif props.get("ID_CDROM_MEDIA_DVD_R_DL") == "1":
            media_kind = "DVD-R DL"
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
        has_media = props.get("ID_CDROM_MEDIA") == "1"
        audio_tracks = _int("ID_CDROM_MEDIA_TRACK_COUNT_AUDIO")
        data_tracks = _int("ID_CDROM_MEDIA_TRACK_COUNT_DATA")
        sessions = _int("ID_CDROM_MEDIA_SESSION_COUNT")
        media_state = props.get("ID_CDROM_MEDIA_STATE", "")
        fs_type = props.get("ID_FS_TYPE", "")
        fs_uuid = props.get("ID_FS_UUID", "")
        fs_usage = props.get("ID_FS_USAGE", "")
        media_known = bool(
            media_state == "blank"
            or audio_tracks > 0
            or data_tracks > 0
            or fs_usage == "filesystem"
        )

        info = {
            "diskseq": props.get("DISKSEQ") or _read_sysfs_diskseq(device),
            "has_media": has_media,
            "processing": props.get("ID_PROCESSING") == "1",
            "media_known": media_known,
            "media_state": media_state,
            "fs_type": fs_type,
            "fs_label": label.strip(),
            "fs_uuid": fs_uuid,
            "fs_usage": fs_usage,
            "audio_tracks": audio_tracks,
            "data_tracks": data_tracks,
            "sessions": sessions,
            "media_kind": media_kind,
        }
        info["fingerprint"] = (
            device,
            info["diskseq"],
            info["has_media"],
            info["media_state"],
            info["fs_type"],
            info["fs_uuid"],
            info["fs_label"],
            info["audio_tracks"],
            info["data_tracks"],
            info["sessions"],
        )
        return info
    except Exception:
        return None


def is_video_dvd_mount(mountpoint):
    if not mountpoint:
        return False
    video_ts = os.path.join(mountpoint, "VIDEO_TS")
    if not os.path.isdir(video_ts):
        video_ts = os.path.join(mountpoint, "video_ts")
    if os.path.isdir(video_ts):
        try:
            for name in os.listdir(video_ts):
                if name.upper().endswith((".VOB", ".IFO")):
                    return True
        except OSError:
            pass
    return False

CSS_DATA = """
@keyframes pulse-glow {
    0% {
        box-shadow: 0 0 0px rgba(34, 211, 238, 0.0);
        opacity: 0.90;
    }
    50% {
        box-shadow: 0 0 12px rgba(34, 211, 238, 0.55);
        opacity: 1.0;
    }
    100% {
        box-shadow: 0 0 0px rgba(34, 211, 238, 0.0);
        opacity: 0.90;
    }
}

@keyframes spin-360 {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
}

@keyframes active-bar {
    0% { border-color: rgba(34, 211, 238, 0.65); }
    50% { border-color: rgba(168, 85, 247, 0.85); }
    100% { border-color: rgba(244, 114, 182, 0.65); }
}

scrollbar slider {
    min-width: 6px;
    min-height: 6px;
    border-radius: 999px;
    background-color: rgba(148, 163, 255, 0.22);
    transition: background-color 180ms ease;
}

scrollbar slider:hover {
    background-color: #22d3ee;
}

window {
    background-color: #070912;
    background-image: radial-gradient(ellipse at 18% 0%, rgba(34, 211, 238, 0.14), transparent 52%),
                      radial-gradient(ellipse at 85% 15%, rgba(168, 85, 247, 0.16), transparent 55%),
                      radial-gradient(ellipse at 50% 100%, rgba(244, 114, 182, 0.10), transparent 50%);
    color: #eef2ff;
}

headerbar {
    background-color: rgba(12, 15, 28, 0.88);
    border-bottom: 1px solid rgba(148, 163, 255, 0.12);
    color: #eef2ff;
    padding: 5px 8px;
}

.brand-title {
    font-size: 13.5pt;
    font-weight: 800;
    color: #eef2ff;
    letter-spacing: 0.2px;
}

.brand-sub {
    font-size: 7.8pt;
    color: #8b95b7;
}

.card {
    background-color: rgba(17, 21, 36, 0.86);
    border: 1px solid rgba(148, 163, 255, 0.13);
    border-radius: 18px;
    padding: 15px;
    margin: 5px;
    box-shadow: 0 12px 32px rgba(3, 5, 12, 0.45);
    transition: border-color 220ms ease, box-shadow 220ms ease;
}

.card:hover {
    border-color: rgba(148, 163, 255, 0.24);
}

.visualizer-card {
    background-color: rgba(13, 16, 30, 0.92);
    border: 1px solid rgba(148, 163, 255, 0.16);
    border-radius: 20px;
    padding: 14px;
    margin: 6px;
    box-shadow: 0 16px 42px rgba(2, 4, 12, 0.65);
    transition: border-color 260ms ease, box-shadow 260ms ease;
}

.visualizer-card-active {
    border-color: rgba(168, 85, 247, 0.55);
    box-shadow: 0 18px 48px rgba(2, 4, 12, 0.7), 0 0 28px rgba(168, 85, 247, 0.26);
}

.vis-canvas {
    border-radius: 14px;
}

.title-large {
    font-size: 13.5pt;
    font-weight: 800;
    color: #eef2ff;
}

.title-medium {
    font-size: 11pt;
    font-weight: 700;
    color: #c4b5fd;
}

.subtitle {
    font-size: 9pt;
    color: #8b95b7;
}

.np-title {
    font-size: 13.5pt;
    font-weight: 800;
    color: #f8fafc;
}

.np-sub {
    font-size: 8.8pt;
    color: #8b95b7;
}

.time-lbl {
    font-family: monospace;
    font-size: 8.5pt;
    color: #8b95b7;
    min-width: 38px;
}

.badge {
    border-radius: 999px;
    padding: 3px 10px;
    font-size: 8.3pt;
    font-weight: 700;
    transition: all 200ms ease;
}

.fmt-pill {
    border-radius: 6px;
    padding: 2px 7px;
    font-size: 7.4pt;
    font-weight: 800;
    letter-spacing: 0.4px;
    background-color: rgba(34, 211, 238, 0.14);
    color: #22d3ee;
    border: 1px solid rgba(34, 211, 238, 0.34);
}

.badge-pulse {
    animation: pulse-glow 1.8s ease-in-out infinite;
}

.badge-green {
    background-color: rgba(52, 211, 153, 0.15);
    color: #34d399;
    border: 1px solid rgba(52, 211, 153, 0.45);
}

.badge-yellow {
    background-color: rgba(251, 191, 36, 0.14);
    color: #fbbf24;
    border: 1px solid rgba(251, 191, 36, 0.42);
}

.badge-orange {
    background-color: rgba(251, 146, 60, 0.15);
    color: #fb923c;
    border: 1px solid rgba(251, 146, 60, 0.42);
}

.badge-blue {
    background-color: rgba(56, 189, 248, 0.15);
    color: #38bdf8;
    border: 1px solid rgba(56, 189, 248, 0.42);
}

.badge-gray {
    background-color: rgba(148, 163, 184, 0.14);
    color: #94a3b8;
    border: 1px solid rgba(148, 163, 184, 0.32);
}

.badge-red {
    background-color: rgba(251, 113, 133, 0.15);
    color: #fb7185;
    border: 1px solid rgba(251, 113, 133, 0.42);
}

.action-btn {
    border-radius: 999px;
    padding: 6px 13px;
    font-weight: 600;
    font-size: 9pt;
    transition: all 160ms ease;
}

.action-btn:hover {
    filter: brightness(1.14);
    box-shadow: 0 3px 14px rgba(168, 85, 247, 0.25);
}

.action-btn:active {
    opacity: 0.85;
}

.pill-toggle {
    background-color: rgba(255, 255, 255, 0.05);
    color: #94a3b8;
    border: 1px solid rgba(148, 163, 255, 0.14);
    border-radius: 999px;
    padding: 4px 11px;
    font-size: 8.2pt;
    font-weight: 700;
}

.pill-toggle:hover {
    background-color: rgba(255, 255, 255, 0.10);
    color: #eef2ff;
}

.pill-toggle-active {
    background-image: linear-gradient(90deg, rgba(34, 211, 238, 0.28), rgba(168, 85, 247, 0.30));
    color: #ffffff;
    border-color: rgba(34, 211, 238, 0.60);
}

.theme-dot {
    min-width: 16px;
    min-height: 16px;
    padding: 0;
    border-radius: 999px;
    border: 2px solid transparent;
}

.theme-dot-active {
    border-color: #ffffff;
}

.dot-cyber {
    background-image: linear-gradient(135deg, #22d3ee, #a855f7, #f472b6);
}

.dot-aurora {
    background-image: linear-gradient(135deg, #34d399, #38bdf8, #818cf8);
}

.dot-sunset {
    background-image: linear-gradient(135deg, #fbbf24, #fb7185, #c084fc);
}

.transport-btn {
    border-radius: 999px;
    min-width: 38px;
    min-height: 38px;
    padding: 6px;
    background-color: rgba(255, 255, 255, 0.06);
    color: #eef2ff;
    border: 1px solid transparent;
}

.transport-btn:hover {
    background-color: rgba(255, 255, 255, 0.13);
    border-color: rgba(148, 163, 255, 0.30);
}

.transport-btn-active {
    background-color: rgba(34, 211, 238, 0.18);
    color: #22d3ee;
    border-color: rgba(34, 211, 238, 0.45);
}

.play-hero-btn {
    border-radius: 999px;
    min-width: 52px;
    min-height: 52px;
    padding: 8px;
    background-image: linear-gradient(135deg, #22d3ee, #a855f7, #f472b6);
    color: #070912;
    border: none;
    box-shadow: 0 6px 24px rgba(168, 85, 247, 0.42);
}

.play-hero-btn:hover {
    filter: brightness(1.12);
    box-shadow: 0 8px 30px rgba(34, 211, 238, 0.48);
}

.seek-scale trough,
.vol-scale trough {
    min-height: 6px;
    border-radius: 999px;
    background-color: rgba(255, 255, 255, 0.12);
    border: none;
}

.seek-scale highlight,
.vol-scale highlight {
    border-radius: 999px;
    background-image: linear-gradient(90deg, #22d3ee, #a855f7, #f472b6);
}

.seek-scale slider,
.vol-scale slider {
    min-width: 14px;
    min-height: 14px;
    border-radius: 999px;
    background-color: #ffffff;
    border: none;
    box-shadow: 0 0 8px rgba(168, 85, 247, 0.55);
}

.search-box {
    background-color: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(148, 163, 255, 0.18);
    border-radius: 999px;
    color: #eef2ff;
    padding: 3px 10px;
}

.search-box:focus-within {
    border-color: #22d3ee;
    background-color: rgba(255, 255, 255, 0.08);
}

.spin-icon {
    animation: spin-360 0.7s linear infinite;
}

.btn-primary {
    background-image: linear-gradient(90deg, #22d3ee, #a855f7);
    color: #070912;
    border: none;
    font-weight: 700;
}

.btn-secondary {
    background-color: rgba(255, 255, 255, 0.06);
    color: #eef2ff;
    border: 1px solid rgba(148, 163, 255, 0.18);
}

.btn-secondary:hover {
    background-color: rgba(255, 255, 255, 0.12);
    border-color: rgba(34, 211, 238, 0.45);
}

.btn-warning {
    background-color: rgba(251, 146, 60, 0.16);
    color: #fb923c;
    border: 1px solid rgba(251, 146, 60, 0.45);
}

.btn-success {
    background-color: rgba(52, 211, 153, 0.16);
    color: #34d399;
    border: 1px solid rgba(52, 211, 153, 0.42);
}

.track-row {
    background-color: rgba(255, 255, 255, 0.025);
    border: 1px solid transparent;
    border-radius: 12px;
    padding: 8px 12px;
    margin-bottom: 3px;
    transition: background-color 180ms ease, border-color 180ms ease, box-shadow 180ms ease;
}

.track-row:hover {
    background-color: rgba(255, 255, 255, 0.07);
    border-color: rgba(148, 163, 255, 0.18);
}

.track-row-active {
    background-image: linear-gradient(90deg, rgba(34, 211, 238, 0.15), rgba(168, 85, 247, 0.12));
    border: 1px solid rgba(34, 211, 238, 0.45);
    box-shadow: 0 0 16px rgba(34, 211, 238, 0.16);
    animation: active-bar 2.8s ease-in-out infinite;
}

.player-bar {
    background-color: rgba(9, 11, 22, 0.55);
    border: 1px solid rgba(148, 163, 255, 0.10);
    border-radius: 14px;
    padding: 12px 14px;
    margin-top: 8px;
}

.status-log {
    background-color: #090b15;
    border: 1px solid rgba(148, 163, 255, 0.12);
    border-radius: 10px;
    padding: 8px 10px;
    font-family: monospace;
    font-size: 8.3pt;
    color: #34d399;
}

expander title {
    padding: 4px 2px;
    font-weight: 700;
    color: #c4b5fd;
}

.section-icon {
    color: #22d3ee;
}
"""

def open_file_manager(path):
    """Cross-platform directory / file explorer opener."""
    try:
        if CURRENT_OS == "Windows":
            os.startfile(path)
        elif CURRENT_OS == "Darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass

def msf_to_frames(m, s, f):
    return (m * 60 + s) * 75 + f

def frames_to_str(frames):
    total_sec = frames // 75
    m = total_sec // 60
    s = total_sec % 60
    return f"{m:02d}:{s:02d}"

def read_audio_cd_toc(device="/dev/sr0"):
    """Reads CD-DA Table of Contents safely via Linux kernel ioctls or Windows/macOS inspection."""
    tracks = []
    if not device and CURRENT_OS != "Darwin":
        return [], "00:00"

    # macOS CD-DA inspection via mounted virtual volume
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
                            'track': idx,
                            'title': title,
                            'file_path': aiff,
                            'duration': "Audio Track",
                            'is_data': False
                        })
                    return tracks, f"{len(tracks)} Tracks"
        except Exception:
            pass

    # Windows CD-DA inspection (playback uses cdda://, not the .cda stub file)
    if CURRENT_OS == "Windows":
        try:
            drive = device if device else "D:\\"
            cda_files = sorted(glob.glob(os.path.join(drive, "*.cda")))
            for idx, _ in enumerate(cda_files, start=1):
                tracks.append({
                    'track': idx,
                    'title': f"Track {idx:02d}",
                    'duration': "Audio Track",
                    'is_data': False
                })
            return tracks, f"{len(tracks)} Tracks"
        except Exception:
            return [], "00:00"

    # Linux direct ioctl inspection
    if CURRENT_OS == "Linux" and HAS_FCNTL and os.path.exists(device):
        fd = None
        try:
            fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
            try:
                disc_status = fcntl.ioctl(fd, CDROM_DISC_STATUS, 0x7fffffff)
            except Exception:
                disc_status = None

            # Pure data discs (ISO9660/UDF/MP3 CDs) have no CD-DA audio tracks
            if disc_status in (CDS_DATA_1, CDS_DATA_2, CDS_XA_2_1, CDS_XA_2_2):
                return [], "00:00"

            tochdr = bytearray(2)
            fcntl.ioctl(fd, CDROMREADTOCHDR, tochdr)
            start_trk, end_trk = tochdr[0], tochdr[1]
            if start_trk < 1 or end_trk < start_trk or end_trk > 99:
                return [], "00:00"

            raw_offsets = []
            for trk in range(start_trk, end_trk + 1):
                entry = bytearray(12)
                entry[0] = trk
                entry[2] = CD_MSF
                fcntl.ioctl(fd, CDROMREADTOCENTRY, entry)
                is_data = bool((entry[1] >> 4) & 0x04)
                frames = msf_to_frames(entry[4], entry[5], entry[6])
                raw_offsets.append((trk, frames, is_data))

            leadout = bytearray(12)
            leadout[0] = 0xAA
            leadout[2] = CD_MSF
            fcntl.ioctl(fd, CDROMREADTOCENTRY, leadout)
            total_frames = msf_to_frames(leadout[4], leadout[5], leadout[6])
            raw_offsets.append(('Leadout', total_frames, False))

            audio_frames = 0
            for i in range(len(raw_offsets) - 1):
                trk_num, start_f, is_data = raw_offsets[i]
                if is_data:
                    continue
                _, next_f, _ = raw_offsets[i + 1]
                dur_f = max(0, next_f - start_f)
                audio_frames += dur_f
                tracks.append({
                    'track': trk_num,
                    'title': f"Track {trk_num:02d}",
                    'start': frames_to_str(start_f),
                    'duration': frames_to_str(dur_f),
                    'duration_sec': dur_f // 75,
                    'is_data': False
                })
            if not tracks:
                return [], "00:00"
            return tracks, frames_to_str(audio_frames)
        except Exception:
            return [], "00:00"
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except Exception:
                    pass

    return [], "00:00"


# ==============================================================================
# Cross-Platform Hardware Abstraction
# ==============================================================================

class OpticalHardware:
    @staticmethod
    def detect_devices():
        if CURRENT_OS == "Linux":
            return OpticalHardware._detect_linux()
        elif CURRENT_OS == "Windows":
            return OpticalHardware._detect_windows()
        elif CURRENT_OS == "Darwin":
            return OpticalHardware._detect_macos()
        return []

    @staticmethod
    def _detect_linux():
        results = []
        candidates = sorted(glob.glob("/dev/sr*") + glob.glob("/dev/scd*"))
        if not candidates and os.path.exists("/dev/cdrom"):
            candidates = ["/dev/cdrom"]

        seen_real = set()
        for dev in candidates:
            real_dev = os.path.realpath(dev)
            if real_dev in seen_real:
                continue
            seen_real.add(real_dev)
            base_name = os.path.basename(real_dev)
            syspath = f"/sys/class/block/{base_name}"
            vendor, model = "Generic", "Optical Drive"
            if os.path.exists(syspath):
                v_path = f"{syspath}/device/vendor"
                m_path = f"{syspath}/device/model"
                if os.path.exists(v_path):
                    try:
                        with open(v_path, "r") as f:
                            vendor = f.read().strip()
                    except Exception:
                        pass
                if os.path.exists(m_path):
                    try:
                        with open(m_path, "r") as f:
                            model = f.read().strip()
                    except Exception:
                        pass
            results.append({
                "path": dev,
                "label": f"{vendor} {model} ({dev})",
                "vendor": vendor,
                "model": model,
                "type": "optical"
            })
        return results

    @staticmethod
    def _detect_windows():
        results = []
        try:
            import ctypes
            bitmask = ctypes.windll.kernel32.GetLogicalDrives()
            for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                if bitmask & 1:
                    drive_path = f"{letter}:\\"
                    drive_type = ctypes.windll.kernel32.GetDriveTypeW(drive_path)
                    if drive_type == 5:  # DRIVE_CDROM
                        results.append({
                            "path": drive_path,
                            "label": f"CD/DVD Drive ({drive_path})",
                            "vendor": "Generic",
                            "model": "Optical Drive",
                            "type": "optical"
                        })
                bitmask >>= 1
        except Exception:
            pass
        return results

    @staticmethod
    def _detect_macos():
        results = []
        try:
            import re
            out = subprocess.check_output(["drutil", "status"], text=True)
            if "Vendor" in out or "Name:" in out:
                m = re.search(r"Name:\s*(/dev/[a-zA-Z0-9]+)", out)
                dev_path = m.group(1).replace("/dev/disk", "/dev/rdisk") if m else "/dev/rdisk2"
                vendor = "Apple"
                model = "SuperDrive"
                v_match = re.search(r"Vendor\s+Product\s*\n\s*([^\n]+)", out)
                if v_match:
                    parts = v_match.group(1).split()
                    if len(parts) >= 1:
                        vendor = parts[0]
                    if len(parts) >= 2:
                        model = " ".join(parts[1:])

                results.append({
                    "path": dev_path,
                    "label": f"{vendor} {model} ({dev_path})",
                    "vendor": vendor,
                    "model": model,
                    "type": "optical"
                })
        except Exception:
            pass
        return results

    @staticmethod
    def _linux_tray_ioctl(device_path, ioctl_cmd):
        if not HAS_FCNTL or not device_path or not os.path.exists(device_path):
            return False, "No device"
        fd = None
        try:
            fd = os.open(device_path, os.O_RDONLY | os.O_NONBLOCK)
            fcntl.ioctl(fd, ioctl_cmd, 0)
            return True, ""
        except OSError as e:
            return False, str(e)
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    @staticmethod
    def _udisks2_eject(device_path, unmount_first=True):
        """Fast native UDisks2 D-Bus eject (same path KDE Dolphin / Solid uses)."""
        if not HAS_GTK4 or not device_path or not os.path.exists(device_path):
            return False, "No device"
        try:
            from gi.repository import Gio
            bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            dev_name = os.path.basename(os.path.realpath(device_path))
            block_path = f"/org/freedesktop/UDisks2/block_devices/{dev_name}"

            # Check if mounted via /proc/mounts (0.05ms) and unmount over D-Bus first
            if unmount_first:
                mounted = False
                target_real = os.path.realpath(device_path)
                try:
                    with open("/proc/mounts", "r") as f:
                        for line in f:
                            parts = line.split()
                            if parts and (parts[0] == device_path or (parts[0].startswith("/dev/") and os.path.realpath(parts[0]) == target_real)):
                                mounted = True
                                break
                except OSError:
                    pass
                if mounted:
                    bus.call_sync(
                        "org.freedesktop.UDisks2",
                        block_path,
                        "org.freedesktop.UDisks2.Filesystem",
                        "Unmount",
                        GLib.Variant("(a{sv})", ({},)),
                        None,
                        Gio.DBusCallFlags.NONE,
                        10000,
                        None,
                    )

            # Resolve Drive object path and invoke Drive.Eject directly
            res = bus.call_sync(
                "org.freedesktop.UDisks2",
                block_path,
                "org.freedesktop.DBus.Properties",
                "Get",
                GLib.Variant("(ss)", ("org.freedesktop.UDisks2.Block", "Drive")),
                GLib.VariantType("(v)"),
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
            drive_path = res.unpack()[0]
            if not drive_path or drive_path == "/":
                return False, "No UDisks2 drive object"

            bus.call_sync(
                "org.freedesktop.UDisks2",
                drive_path,
                "org.freedesktop.UDisks2.Drive",
                "Eject",
                GLib.Variant("(a{sv})", ({},)),
                None,
                Gio.DBusCallFlags.NONE,
                15000,
                None,
            )
            return True, ""
        except Exception as e:
            return False, str(e)

    @staticmethod
    def eject(device_path):
        if CURRENT_OS == "Linux":
            # 1. Preferred: UDisks2 D-Bus Drive.Eject (instant, same as Dolphin/file manager)
            ok, udisks_err = OpticalHardware._udisks2_eject(device_path, unmount_first=True)
            if ok:
                return True, ""
            if "DeviceBusy" in udisks_err or "target is busy" in udisks_err.lower():
                return False, "Disc is busy (another app is using it)"
            # 2. Fallback: SCSI eject (-s) works on USB-SATA bridges like Initio INIC-1618L
            last_err = udisks_err
            for flags in (["-s", "-m"], ["-m"]):
                cmd = ["eject"] + flags + ([device_path] if device_path else [])
                try:
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                    if res.returncode == 0:
                        return True, ""
                    last_err = (res.stderr or "").strip() or last_err
                except Exception as e:
                    last_err = str(e)
            return False, last_err
        elif CURRENT_OS == "Windows":
            try:
                import ctypes
                ctypes.windll.winmm.mciSendStringW("set cdaudio door open", None, 0, None)
                return True, ""
            except Exception as e:
                return False, str(e)
        elif CURRENT_OS == "Darwin":
            try:
                res = subprocess.run(["drutil", "tray", "eject"], capture_output=True, text=True, timeout=6)
                return res.returncode == 0, (res.stderr or "").strip()
            except Exception as e:
                return False, str(e)
        return False, "Unsupported OS"

    @staticmethod
    def open_tray(device_path):
        """Opens the optical drive tray (same hardware eject mechanism)."""
        return OpticalHardware.eject(device_path)


# ==============================================================================
# UI Icon Helpers & Opening Splash Animation
# ==============================================================================

APP_ICON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons", "optiwave.svg")


def _draw_rounded_rect(cr, x, y, w, h, r):
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    cr.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _make_brand_image(pixel_size=26):
    if os.path.exists(APP_ICON_PATH):
        try:
            img = Gtk.Image.new_from_file(APP_ICON_PATH)
            img.set_pixel_size(pixel_size)
            return img
        except Exception:
            pass
    img = Gtk.Image.new_from_icon_name("media-optical")
    img.set_pixel_size(pixel_size)
    return img


def _set_btn_icon_label(btn, icon_name, text):
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    box.set_halign(Gtk.Align.CENTER)
    img = Gtk.Image.new_from_icon_name(icon_name)
    img.set_pixel_size(15)
    lbl = Gtk.Label(label=text)
    box.append(img)
    box.append(lbl)
    btn.set_child(box)
    btn._icon_widget = img
    btn._label_widget = lbl


def _make_icon_btn(icon_name, text, css_classes, callback=None):
    btn = Gtk.Button()
    for c in css_classes:
        btn.add_css_class(c)
    _set_btn_icon_label(btn, icon_name, text)
    if callback:
        btn.connect("clicked", callback)
    return btn


def _get_btn_text(btn):
    if hasattr(btn, "_label_widget") and btn._label_widget is not None:
        return btn._label_widget.get_text()
    return btn.get_label() or ""


def _set_btn_text(btn, text, icon_name=None):
    if hasattr(btn, "_label_widget") and btn._label_widget is not None:
        btn._label_widget.set_text(text)
        if icon_name and hasattr(btn, "_icon_widget") and btn._icon_widget is not None:
            btn._icon_widget.set_from_icon_name(icon_name)
    else:
        btn.set_label(text)


class SplashOverlay(Gtk.DrawingArea):
    """Smooth 60 FPS Cairo opening splash animation that fades out into the live app."""

    DURATION = 1.15

    def __init__(self, on_done=None):
        super().__init__()
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_draw_func(self._on_draw)
        self._on_done = on_done
        self._start_t = time.time()
        self._progress = 0.0
        self._source_id = GLib.timeout_add(16, self._tick)
        self.connect("destroy", self._on_destroy)

    def _on_destroy(self, *_args):
        if self._source_id is not None:
            GLib.source_remove(self._source_id)
            self._source_id = None

    def _tick(self):
        elapsed = time.time() - self._start_t
        self._progress = min(1.0, elapsed / self.DURATION)
        self.queue_draw()
        if self._progress >= 1.0:
            self._source_id = None
            self.set_visible(False)
            if self._on_done:
                self._on_done()
            return False
        return True

    def _ease_out_cubic(self, x):
        return 1.0 - (1.0 - x) ** 3

    def _ease_out_back(self, x):
        c1 = 1.70158
        c3 = c1 + 1.0
        return 1.0 + c3 * ((x - 1.0) ** 3) + c1 * ((x - 1.0) ** 2)

    def _on_draw(self, area, cr, width, height):
        p = self._progress
        # Fade out smoothly during the final 28% of the splash
        if p > 0.72:
            fade = max(0.0, 1.0 - (p - 0.72) / 0.28)
            alpha = fade * fade
        else:
            alpha = 1.0

        cx = width / 2.0
        cy = height / 2.0 - 26.0

        # Background midnight radial gradient
        bg = cairo.RadialGradient(cx, cy, 10, cx, cy, max(width, height) * 0.75)
        bg.add_color_stop_rgba(0.0, 0.11, 0.13, 0.24, alpha)
        bg.add_color_stop_rgba(0.55, 0.07, 0.08, 0.14, alpha)
        bg.add_color_stop_rgba(1.0, 0.04, 0.05, 0.09, alpha)
        cr.set_source(bg)
        cr.paint()

        # Expanding neon pulse rings
        for delay, rgb in ((0.0, (0.22, 0.74, 0.97)), (0.14, (0.73, 0.60, 0.97)), (0.28, (0.96, 0.45, 0.71))):
            rp = max(0.0, min(1.0, (p - delay) / 0.62))
            if 0.0 < rp < 1.0:
                er = self._ease_out_cubic(rp)
                ring_r = 48.0 + er * 175.0
                cr.set_source_rgba(rgb[0], rgb[1], rgb[2], (1.0 - er) * 0.48 * alpha)
                cr.set_line_width(3.0 * (1.0 - er) + 0.8)
                cr.arc(cx, cy, ring_r, 0, 2 * math.pi)
                cr.stroke()

        # Holographic disc spin-in
        intro = min(1.0, p / 0.48)
        scale = 0.35 + 0.65 * self._ease_out_back(intro)
        angle = self._ease_out_cubic(min(1.0, p / 0.85)) * math.pi * 2.15
        disc_r = 72.0

        cr.save()
        cr.translate(cx, cy)
        cr.scale(scale, scale)
        cr.rotate(angle)

        # Ambient glow behind disc
        glow = cairo.RadialGradient(0, 0, disc_r * 0.4, 0, 0, disc_r * 1.45)
        glow.add_color_stop_rgba(0.0, 0.48, 0.64, 0.97, 0.38 * alpha)
        glow.add_color_stop_rgba(0.6, 0.73, 0.60, 0.97, 0.16 * alpha)
        glow.add_color_stop_rgba(1.0, 0.48, 0.64, 0.97, 0.0)
        cr.set_source(glow)
        cr.arc(0, 0, disc_r * 1.45, 0, 2 * math.pi)
        cr.fill()

        # Outer rim
        cr.set_source_rgba(0.18, 0.21, 0.33, alpha)
        cr.arc(0, 0, disc_r, 0, 2 * math.pi)
        cr.fill()

        # Iridescent disc surface
        irid = cairo.LinearGradient(-disc_r, -disc_r, disc_r, disc_r)
        irid.add_color_stop_rgba(0.0, 0.22, 0.74, 0.97, alpha)
        irid.add_color_stop_rgba(0.35, 0.51, 0.55, 0.97, alpha)
        irid.add_color_stop_rgba(0.68, 0.75, 0.52, 0.99, alpha)
        irid.add_color_stop_rgba(1.0, 0.96, 0.45, 0.71, alpha)
        cr.set_source(irid)
        cr.arc(0, 0, disc_r * 0.93, 0, 2 * math.pi)
        cr.fill()

        # Grooves
        for rr in (0.82, 0.68, 0.55):
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.22 * alpha)
            cr.set_line_width(1.2)
            cr.arc(0, 0, disc_r * rr, 0, 2 * math.pi)
            cr.stroke()

        # Refraction beams
        for rot in (0.0, math.pi / 2.0, math.pi, 3.0 * math.pi / 2.0):
            cr.save()
            cr.rotate(rot)
            beam = cairo.LinearGradient(0, 0, disc_r * 0.9, 0)
            beam.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.0)
            beam.add_color_stop_rgba(0.5, 1.0, 1.0, 1.0, 0.42 * alpha)
            beam.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
            cr.set_source(beam)
            cr.move_to(0, 0)
            cr.line_to(disc_r * 0.92, -13)
            cr.line_to(disc_r * 0.92, 13)
            cr.close_path()
            cr.fill()
            cr.restore()

        # Inner hub
        cr.set_source_rgba(0.08, 0.09, 0.16, alpha)
        cr.arc(0, 0, disc_r * 0.36, 0, 2 * math.pi)
        cr.fill()

        cr.set_source_rgba(0.48, 0.64, 0.97, alpha)
        cr.arc(0, 0, disc_r * 0.25, 0, 2 * math.pi)
        cr.fill()

        cr.set_source_rgba(0.05, 0.06, 0.11, alpha)
        cr.arc(0, 0, disc_r * 0.12, 0, 2 * math.pi)
        cr.fill()
        cr.restore()

        # Blooming neon soundwave bars below disc
        wave_y = cy + disc_r + 36.0
        bars = 9
        gap = 7.0
        bw = 9.0
        total_w = bars * bw + (bars - 1) * gap
        start_x = cx - total_w / 2.0
        heights = (16, 26, 38, 24, 44, 24, 38, 26, 16)
        for i in range(bars):
            bp = max(0.0, min(1.0, (p - 0.14 - abs(i - 4) * 0.04) / 0.35))
            wave = 0.8 + 0.25 * math.sin(p * 12.0 + i * 0.7)
            bh = max(4.0, heights[i] * self._ease_out_cubic(bp) * wave)
            bx = start_x + i * (bw + gap)
            by = wave_y - bh / 2.0
            bg_bar = cairo.LinearGradient(bx, by + bh, bx, by)
            bg_bar.add_color_stop_rgba(0.0, 0.13, 0.83, 0.93, alpha)
            bg_bar.add_color_stop_rgba(0.5, 0.66, 0.33, 0.97, alpha)
            bg_bar.add_color_stop_rgba(1.0, 0.98, 0.44, 0.52, alpha)
            cr.set_source(bg_bar)
            _draw_rounded_rect(cr, bx, by, bw, bh, bw / 2.0)
            cr.fill()

        # Title wordmark gliding upward
        tp = max(0.0, min(1.0, (p - 0.18) / 0.38))
        et = self._ease_out_cubic(tp)
        ty = wave_y + 54.0 + (1.0 - et) * 16.0
        ta = et * alpha

        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(28.0)
        ext = cr.text_extents("OptiWave")
        tx = cx - ext.width / 2.0 - ext.x_bearing
        title_grad = cairo.LinearGradient(tx, ty - 20, tx + ext.width, ty)
        title_grad.add_color_stop_rgba(0.0, 0.22, 0.74, 0.97, ta)
        title_grad.add_color_stop_rgba(0.55, 0.73, 0.60, 0.97, ta)
        title_grad.add_color_stop_rgba(1.0, 0.96, 0.45, 0.71, ta)
        cr.set_source(title_grad)
        cr.move_to(tx, ty)
        cr.show_text("OptiWave")

        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(11.5)
        sub = "Optical Disc & Music Player"
        sext = cr.text_extents(sub)
        cr.set_source_rgba(0.60, 0.65, 0.80, ta * 0.9)
        cr.move_to(cx - sext.width / 2.0 - sext.x_bearing, ty + 22.0)
        cr.show_text(sub)


# ==============================================================================
# Eye-Candy Visualizer Widget (Cairo Canvas)
# ==============================================================================

class EyeCandyVisualizer(Gtk.DrawingArea):
    """Animated 60 FPS canvas with switchable Disc, Wave, and Bars visualizer modes."""

    THEMES = {
        "cyber":  ((0.13, 0.83, 0.93), (0.66, 0.33, 0.97), (0.96, 0.45, 0.71)),
        "aurora": ((0.20, 0.83, 0.60), (0.22, 0.74, 0.97), (0.51, 0.55, 0.97)),
        "sunset": ((0.98, 0.75, 0.14), (0.98, 0.44, 0.52), (0.75, 0.52, 0.99)),
    }

    def __init__(self):
        super().__init__()
        self.set_content_width(720)
        self.set_content_height(178)
        self.add_css_class("vis-canvas")
        self.set_draw_func(self._on_draw)

        self.disc_angle = 0.0
        self.disc_speed = 0.004
        self.is_playing = False
        self.is_loading = False
        self.mode = "disc"  # "disc" | "wave" | "bars"
        self.theme = "cyber"
        self.num_bars = 36
        self.bar_heights = [4.0] * self.num_bars
        self.peak_caps = [4.0] * self.num_bars
        self._pulse = 0.0

        self._anim_source_id = GLib.timeout_add(16, self._on_anim_frame)
        self.connect("destroy", self._on_destroy)

    def _on_destroy(self, *_args):
        if self._anim_source_id is not None:
            GLib.source_remove(self._anim_source_id)
            self._anim_source_id = None

    def set_playing(self, playing):
        self.is_playing = playing

    def set_loading(self, loading):
        self.is_loading = loading

    def set_mode(self, mode):
        if mode in ("disc", "wave", "bars"):
            self.mode = mode
            self.queue_draw()

    def set_theme(self, theme):
        if theme in self.THEMES:
            self.theme = theme
            self.queue_draw()

    def _on_anim_frame(self):
        try:
            target_speed = 0.036 if self.is_playing else (0.018 if self.is_loading else 0.003)
            self.disc_speed += (target_speed - self.disc_speed) * 0.08
            self.disc_angle = (self.disc_angle + self.disc_speed) % (2 * math.pi)
            t = time.time()
            self._pulse = 0.5 + 0.5 * math.sin(t * (3.6 if self.is_playing else 1.4))

            if self.is_playing:
                for i in range(self.num_bars):
                    envelope = 0.68 + 0.32 * math.sin((i / max(1, self.num_bars - 1)) * math.pi)
                    h1 = math.sin(t * 7.2 + i * 0.42) * 32.0
                    h2 = math.cos(t * 11.4 - i * 0.31) * 22.0
                    h3 = math.sin(t * 3.3 + i * 0.78) * 18.0
                    target = max(8.0, (44.0 + h1 + h2 + h3 + random.uniform(-3, 3)) * envelope)
                    target = min(target, 100.0)

                    self.bar_heights[i] += (target - self.bar_heights[i]) * 0.28
                    if self.bar_heights[i] > self.peak_caps[i]:
                        self.peak_caps[i] = self.bar_heights[i]
                    else:
                        self.peak_caps[i] = max(4.0, self.peak_caps[i] - 0.9)
            elif self.is_loading:
                for i in range(self.num_bars):
                    target = 10.0 + 18.0 * (0.5 + 0.5 * math.sin(t * 5.0 - i * 0.38))
                    self.bar_heights[i] += (target - self.bar_heights[i]) * 0.22
                    self.peak_caps[i] = max(self.bar_heights[i], self.peak_caps[i] - 0.8)
            else:
                for i in range(self.num_bars):
                    self.bar_heights[i] = max(4.0, self.bar_heights[i] * 0.91)
                    self.peak_caps[i] = max(4.0, self.peak_caps[i] - 1.2)

            self.queue_draw()
        except Exception:
            pass
        return True

    def _on_draw(self, area, cr, width, height):
        c1, c2, c3 = self.THEMES.get(self.theme, self.THEMES["cyber"])
        t = time.time()

        # Clip to rounded canvas
        _draw_rounded_rect(cr, 0, 0, width, height, 14.0)
        cr.clip()

        # 1. Deep Studio Backdrop
        bg = cairo.LinearGradient(0, 0, width, height)
        bg.add_color_stop_rgb(0.0, 0.025, 0.032, 0.07)
        bg.add_color_stop_rgb(0.5, 0.052, 0.064, 0.13)
        bg.add_color_stop_rgb(1.0, 0.028, 0.035, 0.078)
        cr.set_source(bg)
        cr.paint()

        if self.mode == "wave":
            layers = [
                (c3, 30.0 if self.is_playing else 7.0, 0.011, 2.1, 0.45, 2.0),
                (c2, 42.0 if self.is_playing else 10.0, 0.014, 3.0, 0.65, 2.4),
                (c1, 52.0 if self.is_playing else 13.0, 0.018, 3.9, 0.92, 3.0),
            ]
            mid_y = height / 2.0
            for idx, (col, amp, freq, spd, alpha, lw) in enumerate(layers):
                cr.set_source_rgba(col[0], col[1], col[2], alpha)
                cr.set_line_width(lw)
                steps = max(20, int(width // 6))
                for s in range(steps + 1):
                    x = (s / steps) * width
                    env = math.sin((s / steps) * math.pi)
                    y = mid_y + math.sin(x * freq + t * spd + idx) * amp * env
                    y += math.cos(x * freq * 1.9 - t * spd * 0.7) * (amp * 0.34) * env
                    if s == 0:
                        cr.move_to(x, y)
                    else:
                        cr.line_to(x, y)
                cr.stroke()
            return

        if self.mode == "bars":
            pad_x = 28.0
            avail_w = max(80.0, width - pad_x * 2.0)
            gap = max(5.5, min(10.0, avail_w * 0.009))
            bar_w = max(3.5, min(20.0, (avail_w - gap * (self.num_bars - 1)) / self.num_bars))
            total_w = self.num_bars * bar_w + (self.num_bars - 1) * gap
            start_x = (width - total_w) * 0.5
            mid_y = height / 2.0
            max_half = max(10.0, height / 2.0 - 16.0)
            for i in range(self.num_bars):
                bx = start_x + i * (bar_w + gap)
                half = max(4.0, (self.bar_heights[i] / 100.0) * max_half)
                grad = cairo.LinearGradient(bx, mid_y - half, bx, mid_y + half)
                grad.add_color_stop_rgb(0.0, c3[0], c3[1], c3[2])
                grad.add_color_stop_rgb(0.5, c1[0], c1[1], c1[2])
                grad.add_color_stop_rgb(1.0, c2[0], c2[1], c2[2])
                cr.set_source(grad)
                _draw_rounded_rect(cr, bx, mid_y - half, bar_w, half * 2.0, bar_w / 2.0)
                cr.fill()
            return

        # 2. Ambient Halo behind Disc ("disc" mode)
        cd_cx = 96.0
        cd_cy = height / 2.0
        cd_r = min(height / 2.0 - 16.0, 62.0)

        halo_alpha = (0.30 + 0.16 * self._pulse) if self.is_playing else (0.20 * self._pulse if self.is_loading else 0.10)
        halo = cairo.RadialGradient(cd_cx, cd_cy, cd_r * 0.45, cd_cx, cd_cy, cd_r * 1.55)
        halo.add_color_stop_rgba(0.0, c2[0], c2[1], c2[2], halo_alpha)
        halo.add_color_stop_rgba(0.55, c1[0], c1[1], c1[2], halo_alpha * 0.45)
        halo.add_color_stop_rgba(1.0, 0.04, 0.05, 0.10, 0.0)
        cr.set_source(halo)
        cr.arc(cd_cx, cd_cy, cd_r * 1.55, 0, 2 * math.pi)
        cr.fill()

        # 3. Spinning Holographic Compact Disc
        cr.save()
        cr.translate(cd_cx, cd_cy)
        cr.rotate(self.disc_angle)

        cr.set_source_rgb(0.18, 0.21, 0.34)
        cr.arc(0, 0, cd_r, 0, 2 * math.pi)
        cr.fill()

        pat_irid = cairo.RadialGradient(0, 0, cd_r * 0.28, 0, 0, cd_r)
        pat_irid.add_color_stop_rgb(0.0, 0.10, 0.12, 0.20)
        pat_irid.add_color_stop_rgb(0.38, c1[0], c1[1], c1[2])
        pat_irid.add_color_stop_rgb(0.70, c2[0], c2[1], c2[2])
        pat_irid.add_color_stop_rgb(0.90, c3[0], c3[1], c3[2])
        pat_irid.add_color_stop_rgb(1.0, 0.11, 0.13, 0.22)
        cr.set_source(pat_irid)
        cr.arc(0, 0, cd_r * 0.94, 0, 2 * math.pi)
        cr.fill()

        for r_ratio in (0.88, 0.78, 0.68, 0.56, 0.46):
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
            cr.set_line_width(0.9)
            cr.arc(0, 0, cd_r * r_ratio, 0, 2 * math.pi)
            cr.stroke()

        for rot in (0.0, math.pi / 2.0, math.pi, 3.0 * math.pi / 2.0):
            cr.save()
            cr.rotate(rot)
            beam_pat = cairo.LinearGradient(0, 0, cd_r * 0.92, 0)
            beam_pat.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.0)
            beam_pat.add_color_stop_rgba(0.5, 1.0, 1.0, 1.0, 0.32 if self.is_playing else 0.16)
            beam_pat.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
            cr.set_source(beam_pat)
            cr.move_to(0, 0)
            cr.line_to(cd_r * 0.92, -10)
            cr.line_to(cd_r * 0.92, 10)
            cr.close_path()
            cr.fill()
            cr.restore()

        cr.set_source_rgb(0.07, 0.08, 0.14)
        cr.arc(0, 0, cd_r * 0.36, 0, 2 * math.pi)
        cr.fill()

        hub = cairo.RadialGradient(-cd_r * 0.08, -cd_r * 0.08, 2, 0, 0, cd_r * 0.25)
        hub.add_color_stop_rgb(0.0, 0.94, 0.96, 1.0)
        hub.add_color_stop_rgb(1.0, c2[0], c2[1], c2[2])
        cr.set_source(hub)
        cr.arc(0, 0, cd_r * 0.24, 0, 2 * math.pi)
        cr.fill()

        cr.set_source_rgb(0.03, 0.04, 0.08)
        cr.arc(0, 0, cd_r * 0.11, 0, 2 * math.pi)
        cr.fill()
        cr.restore()

        if self.is_playing or self.is_loading:
            arc_start = self.disc_angle * 1.4
            cr.set_source_rgba(c1[0], c1[1], c1[2], 0.65 if self.is_playing else 0.80)
            cr.set_line_width(2.2)
            cr.arc(cd_cx, cd_cy, cd_r * 1.07, arc_start, arc_start + 1.0)
            cr.stroke()

        # 4. Neon Audio Spectrum Equalizer with Rounded Caps & Reflections
        start_x = 198.0
        avail_w = max(80.0, width - start_x - 24.0)
        # Keep bar proportions sleek and modern even on wide/maximized displays
        gap = max(4.2, min(8.0, avail_w * 0.008))
        raw_bar_w = (avail_w - gap * (self.num_bars - 1)) / self.num_bars
        bar_w = max(3.2, min(18.0, raw_bar_w))
        total_eq_w = self.num_bars * bar_w + (self.num_bars - 1) * gap
        eq_x = start_x + max(0.0, (avail_w - total_eq_w) * 0.5)
        base_y = height - 28.0
        max_bar_h = max(14.0, base_y - 16.0)

        line_grad = cairo.LinearGradient(eq_x, base_y, eq_x + total_eq_w, base_y)
        line_grad.add_color_stop_rgba(0.0, c1[0], c1[1], c1[2], 0.40)
        line_grad.add_color_stop_rgba(0.5, c2[0], c2[1], c2[2], 0.50)
        line_grad.add_color_stop_rgba(1.0, c3[0], c3[1], c3[2], 0.40)
        cr.set_source(line_grad)
        cr.rectangle(eq_x, base_y + 0.5, total_eq_w, 1.2)
        cr.fill()

        for i in range(self.num_bars):
            bx = eq_x + i * (bar_w + gap)
            bh = max(3.0, min(max_bar_h, self.bar_heights[i] * (max_bar_h / 100.0)))
            by = base_y - bh
            rad = min(bar_w / 2.0, 3.5)

            grad = cairo.LinearGradient(bx, base_y, bx, by)
            grad.add_color_stop_rgb(0.0, c1[0], c1[1], c1[2])
            grad.add_color_stop_rgb(0.55, c2[0], c2[1], c2[2])
            grad.add_color_stop_rgb(1.0, c3[0], c3[1], c3[2])
            cr.set_source(grad)
            _draw_rounded_rect(cr, bx, by, bar_w, bh, rad)
            cr.fill()

            refl_h = min(16.0, bh * 0.24)
            refl_grad = cairo.LinearGradient(bx, base_y + 2.0, bx, base_y + 2.0 + refl_h)
            refl_grad.add_color_stop_rgba(0.0, c1[0], c1[1], c1[2], 0.24)
            refl_grad.add_color_stop_rgba(1.0, c1[0], c1[1], c1[2], 0.0)
            cr.set_source(refl_grad)
            cr.rectangle(bx, base_y + 2.0, bar_w, refl_h)
            cr.fill()

            peak_h = max(3.0, min(max_bar_h, self.peak_caps[i] * (max_bar_h / 100.0)))
            peak_y = base_y - peak_h
            cr.set_source_rgba(0.96, 0.98, 1.0, 0.92)
            _draw_rounded_rect(cr, bx, peak_y - 3.5, bar_w, 2.5, 1.2)
            cr.fill()


# ==============================================================================
# Main Application Window
# ==============================================================================

class CDDriveManagerWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="OptiWave — Modern Music & Disc Player")
        self.set_default_size(820, 820)

        self.device = None
        self.current_mountpoint = None

        # Playback Engine State
        self._proc_lock = threading.Lock()
        self.mpv_process = None
        self.is_playing = False
        self.is_paused = False
        self.user_stopped = False
        self.current_track_idx = None
        self.tracks = []
        self._track_rows = {}
        self.total_disc_time = "00:00"
        self._shuffle_on = False
        self._repeat_mode = "off"  # "off" | "all" | "one"
        self._is_muted = False
        self._volume = 85
        self._cur_time = 0.0
        self._tot_time = 0.0
        self._updating_seek_scale = False
        self._search_query = ""
        self._auto_loaded_local = False

        # Concurrency & Non-Blocking Poller State
        self._poll_in_progress = False
        self._poll_interval_ms = 1500
        self._last_drive_code = None
        self._last_disc_fingerprint = None
        self._probed_disc_fingerprint = None
        self._loaded_disc_fingerprint = None
        self._last_udev_info = None
        self._last_disc_type = "unknown"
        self._auto_mounted_fingerprints = set()
        self._drive_present = None
        self._current_source = "cd"  # "cd", "disc_data", or "folder"
        self._loaded_disc_mountpoint = None
        self._cached_cd_tracks = []
        self._cached_cd_total_time = "00:00"
        self._play_generation = 0
        self._shutdown_event = threading.Event()
        self._udev_monitor_proc = None
        self._debounce_source_id = None

        self._build_ui()
        self._load_css()
        self.connect("close-request", self._on_close_request)

        # Real-time kernel udev monitor (instant disc insert/eject/swap detection)
        if CURRENT_OS == "Linux" and shutil.which("udevadm"):
            threading.Thread(target=self._run_udev_monitor, daemon=True).start()

        # Non-blocking lightweight fallback polling
        self._poll_source_id = GLib.timeout_add(self._poll_interval_ms, self._periodic_poll)
        self._progress_source_id = GLib.timeout_add(750, self._poll_playback_progress)
        self.refresh_all()

    def _on_close_request(self, *_args):
        self._shutdown_event.set()
        if self._poll_source_id is not None:
            GLib.source_remove(self._poll_source_id)
            self._poll_source_id = None
        if getattr(self, "_progress_source_id", None) is not None:
            GLib.source_remove(self._progress_source_id)
            self._progress_source_id = None
        if self._debounce_source_id is not None:
            GLib.source_remove(self._debounce_source_id)
            self._debounce_source_id = None
        proc = self._udev_monitor_proc
        self._udev_monitor_proc = None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self.stop_playback(silent=True)
        return False

    def _load_css(self):
        provider = Gtk.CssProvider()
        if hasattr(provider, "load_from_string"):
            provider.load_from_string(CSS_DATA)
        else:
            provider.load_from_data(CSS_DATA.encode('utf-8'))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _build_ui(self):
        self.set_icon_name("optiwave")
        header = Gtk.HeaderBar()
        self.set_titlebar(header)

        brand_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
        brand_box.set_valign(Gtk.Align.CENTER)
        brand_box.append(_make_brand_image(28))

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        t_main = Gtk.Label(label="OptiWave")
        t_main.add_css_class("brand-title")
        t_main.set_xalign(0)
        title_box.append(t_main)
        t_sub = Gtk.Label(label="Modern Music & Disc Studio")
        t_sub.add_css_class("brand-sub")
        t_sub.set_xalign(0)
        title_box.append(t_sub)
        brand_box.append(title_box)
        header.set_title_widget(brand_box)

        btn_open_folder = _make_icon_btn(
            "folder-music-symbolic", "Open Folder", ["action-btn", "btn-secondary"], self._on_pick_local_folder
        )
        header.pack_start(btn_open_folder)

        # Theme accent dots in header bar
        theme_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        theme_box.set_valign(Gtk.Align.CENTER)
        theme_box.set_margin_end(6)
        self._theme_btns = {}
        for tname in ("cyber", "aurora", "sunset"):
            tb = Gtk.Button()
            tb.set_tooltip_text(f"{tname.capitalize()} theme")
            tb.add_css_class("theme-dot")
            tb.add_css_class(f"dot-{tname}")
            if tname == "cyber":
                tb.add_css_class("theme-dot-active")
            tb.connect("clicked", lambda b, n=tname: self._set_theme(n))
            theme_box.append(tb)
            self._theme_btns[tname] = tb
        header.pack_end(theme_box)

        self.btn_refresh = _make_icon_btn(
            "view-refresh-symbolic", "Refresh", ["action-btn", "btn-secondary"], lambda b: self.refresh_all()
        )
        header.pack_end(self.btn_refresh)

        # Keyboard shortcuts (Space play/pause, Left/Right seek, M mute)
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        overlay = Gtk.Overlay()
        self.set_child(overlay)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        overlay.set_child(scroller)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        main_box.set_margin_top(12)
        main_box.set_margin_bottom(18)
        main_box.set_margin_start(16)
        main_box.set_margin_end(16)
        main_box.set_halign(Gtk.Align.CENTER)
        main_box.set_size_request(760, -1)
        scroller.set_child(main_box)

        # 1. HERO VISUALIZER & PLAYER DOCK (Music-first!)
        self.vis_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.vis_box.add_css_class("visualizer-card")
        main_box.append(self.vis_box)

        vis_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        vis_live_lbl = Gtk.Label(label="●  STUDIO VISUALIZER")
        vis_live_lbl.add_css_class("subtitle")
        vis_live_lbl.set_hexpand(True)
        vis_live_lbl.set_xalign(0)
        vis_top.append(vis_live_lbl)

        self._vis_mode_btns = {}
        for mode_id, mode_lbl in (("disc", "Disc"), ("wave", "Wave"), ("bars", "Bars")):
            mb = Gtk.Button(label=mode_lbl)
            mb.add_css_class("pill-toggle")
            if mode_id == "disc":
                mb.add_css_class("pill-toggle-active")
            mb.connect("clicked", lambda b, m=mode_id: self._set_vis_mode(m))
            vis_top.append(mb)
            self._vis_mode_btns[mode_id] = mb
        self.vis_box.append(vis_top)

        self.visualizer = EyeCandyVisualizer()
        self.vis_box.append(self.visualizer)

        # Integrated Now Playing, Scrubber & Transport Dock
        self.player_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.player_bar.add_css_class("player-bar")
        self.vis_box.append(self.player_bar)

        np_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        np_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        np_text.set_hexpand(True)

        self.lbl_now_playing = Gtk.Label(label="Ready to play")
        self.lbl_now_playing.add_css_class("np-title")
        self.lbl_now_playing.set_xalign(0)
        self.lbl_now_playing.set_ellipsize(3)
        np_text.append(self.lbl_now_playing)

        self.lbl_np_sub = Gtk.Label(label="Pick any song below, open a folder, or insert an Audio CD")
        self.lbl_np_sub.add_css_class("np-sub")
        self.lbl_np_sub.set_xalign(0)
        self.lbl_np_sub.set_ellipsize(3)
        np_text.append(self.lbl_np_sub)
        np_row.append(np_text)

        self.lbl_now_fmt = Gtk.Label(label="")
        self.lbl_now_fmt.add_css_class("fmt-pill")
        self.lbl_now_fmt.set_valign(Gtk.Align.CENTER)
        self.lbl_now_fmt.set_visible(False)
        np_row.append(self.lbl_now_fmt)
        self.player_bar.append(np_row)

        # Live Seek / Scrubber bar
        scrub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.lbl_time_cur = Gtk.Label(label="0:00")
        self.lbl_time_cur.add_css_class("time-lbl")
        scrub_box.append(self.lbl_time_cur)

        self.seek_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 0.5)
        self.seek_scale.set_draw_value(False)
        self.seek_scale.set_hexpand(True)
        self.seek_scale.add_css_class("seek-scale")
        self.seek_scale.connect("change-value", self._on_seek_changed)
        scrub_box.append(self.seek_scale)

        self.lbl_time_tot = Gtk.Label(label="0:00")
        self.lbl_time_tot.add_css_class("time-lbl")
        self.lbl_time_tot.set_xalign(1)
        scrub_box.append(self.lbl_time_tot)
        self.player_bar.append(scrub_box)

        # Transport Row + Volume Control
        transport_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        transport_left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        transport_left.set_valign(Gtk.Align.CENTER)
        transport_left.set_hexpand(True)

        self.btn_shuffle = Gtk.Button()
        self.btn_shuffle.set_icon_name("media-playlist-shuffle-symbolic")
        self.btn_shuffle.set_tooltip_text("Shuffle")
        self.btn_shuffle.add_css_class("transport-btn")
        self.btn_shuffle.connect("clicked", self._toggle_shuffle)
        transport_left.append(self.btn_shuffle)

        self.btn_prev = Gtk.Button()
        self.btn_prev.set_icon_name("media-skip-backward-symbolic")
        self.btn_prev.set_tooltip_text("Previous")
        self.btn_prev.add_css_class("transport-btn")
        self.btn_prev.connect("clicked", lambda b: self.play_prev_track())
        transport_left.append(self.btn_prev)

        self.btn_play_pause = Gtk.Button()
        self.btn_play_pause.set_icon_name("media-playback-start-symbolic")
        self.btn_play_pause.set_tooltip_text("Play / Pause (Space)")
        self.btn_play_pause.add_css_class("play-hero-btn")
        self.btn_play_pause.connect("clicked", lambda b: self.toggle_pause())
        transport_left.append(self.btn_play_pause)

        self.btn_next = Gtk.Button()
        self.btn_next.set_icon_name("media-skip-forward-symbolic")
        self.btn_next.set_tooltip_text("Next")
        self.btn_next.add_css_class("transport-btn")
        self.btn_next.connect("clicked", lambda b: self.play_next_track())
        transport_left.append(self.btn_next)

        self.btn_repeat = Gtk.Button()
        self.btn_repeat.set_icon_name("media-playlist-repeat-symbolic")
        self.btn_repeat.set_tooltip_text("Repeat: Off")
        self.btn_repeat.add_css_class("transport-btn")
        self.btn_repeat.connect("clicked", self._cycle_repeat)
        transport_left.append(self.btn_repeat)

        self.btn_stop = Gtk.Button()
        self.btn_stop.set_icon_name("media-playback-stop-symbolic")
        self.btn_stop.set_tooltip_text("Stop")
        self.btn_stop.add_css_class("transport-btn")
        self.btn_stop.connect("clicked", lambda b: self.stop_playback(wait=False))
        transport_left.append(self.btn_stop)

        transport_row.append(transport_left)

        # Volume box
        vol_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        vol_box.set_valign(Gtk.Align.CENTER)
        self.btn_mute = Gtk.Button()
        self.btn_mute.set_icon_name("audio-volume-high-symbolic")
        self.btn_mute.set_tooltip_text("Mute (M)")
        self.btn_mute.add_css_class("transport-btn")
        self.btn_mute.connect("clicked", self._toggle_mute)
        vol_box.append(self.btn_mute)

        self.vol_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 120, 1)
        self.vol_scale.set_value(self._volume)
        self.vol_scale.set_draw_value(False)
        self.vol_scale.set_size_request(110, -1)
        self.vol_scale.add_css_class("vol-scale")
        self.vol_scale.connect("value-changed", self._on_volume_changed)
        vol_box.append(self.vol_scale)
        transport_row.append(vol_box)
        self.player_bar.append(transport_row)

        # 2. MUSIC LIBRARY CARD
        self.music_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.music_card.add_css_class("card")
        main_box.append(self.music_card)

        music_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.music_card.append(music_header)

        music_ico = Gtk.Image.new_from_icon_name("audio-x-generic-symbolic")
        music_ico.set_pixel_size(18)
        music_ico.add_css_class("section-icon")
        music_header.append(music_ico)

        music_title = Gtk.Label(label="Library")
        music_title.add_css_class("title-large")
        music_header.append(music_title)

        self.lbl_music_summary = Gtk.Label(label="No tracks loaded")
        self.lbl_music_summary.add_css_class("badge")
        self.lbl_music_summary.add_css_class("badge-blue")
        music_header.append(self.lbl_music_summary)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        music_header.append(spacer)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Search tracks...")
        self.search_entry.set_size_request(210, -1)
        self.search_entry.add_css_class("search-box")
        self.search_entry.connect("search-changed", self._on_search_changed)
        music_header.append(self.search_entry)

        album_actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        self.music_card.append(album_actions_box)

        btn_my_music = _make_icon_btn(
            "folder-music-symbolic", "My Music", ["action-btn", "btn-secondary"],
            lambda b: self._open_preset_folder("My Music", os.path.expanduser("~/Music")),
        )
        album_actions_box.append(btn_my_music)

        btn_downloads = _make_icon_btn(
            "folder-download-symbolic", "Downloads", ["action-btn", "btn-secondary"],
            lambda b: self._open_preset_folder("Downloads", os.path.expanduser("~/Downloads")),
        )
        album_actions_box.append(btn_downloads)

        self.btn_play_album = _make_icon_btn(
            "media-playback-start-symbolic",
            "Play All",
            ["action-btn", "btn-success"],
            lambda b: self.play_track(self.tracks[0]['track']) if self.tracks else None,
        )
        album_actions_box.append(self.btn_play_album)

        self.btn_open_ext_mpv = _make_icon_btn(
            "window-new-symbolic",
            "External MPV",
            ["action-btn", "btn-secondary"],
            lambda b: self.launch_external_mpv(),
        )
        album_actions_box.append(self.btn_open_ext_mpv)

        self.btn_rip_all = _make_icon_btn(
            "document-save-as-symbolic", "Rip All", ["action-btn", "btn-secondary"], self._on_rip_all_clicked
        )
        album_actions_box.append(self.btn_rip_all)

        # Interactive Track List Box (smoothly revealed on updates)
        self.track_list_revealer = Gtk.Revealer()
        self.track_list_revealer.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        self.track_list_revealer.set_transition_duration(240)
        self.track_list_revealer.set_reveal_child(True)
        self.music_card.append(self.track_list_revealer)

        self.track_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.track_list_revealer.set_child(self.track_list_box)

        # 3. COLLAPSIBLE OPTICAL DRIVE & TOOLS CARD (clean for non-CD laptop users!)
        disc_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        disc_card.add_css_class("card")
        main_box.append(disc_card)

        disc_expander = Gtk.Expander(label="Optical Drive & Disc Tools")
        disc_expander.set_expanded(False)
        disc_card.append(disc_expander)
        self.disc_expander = disc_expander

        disc_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        disc_inner.set_margin_top(8)
        disc_expander.set_child(disc_inner)

        disc_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        disc_inner.append(disc_header)

        disc_ico = Gtk.Image.new_from_icon_name("drive-optical-symbolic")
        disc_ico.set_pixel_size(16)
        disc_ico.add_css_class("section-icon")
        disc_header.append(disc_ico)

        disc_title = Gtk.Label(label="Drive Status")
        disc_title.add_css_class("title-medium")
        disc_header.append(disc_title)

        self.lbl_disc_badge = Gtk.Label(label="Checking...")
        self.lbl_disc_badge.add_css_class("badge")
        self.lbl_disc_badge.add_css_class("badge-gray")
        disc_header.append(self.lbl_disc_badge)

        self.lbl_disc_info = Gtk.Label()
        self.lbl_disc_info.set_xalign(0)
        self.lbl_disc_info.set_wrap(True)
        disc_inner.append(self.lbl_disc_info)

        drive_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        drive_btn_box.set_homogeneous(True)
        disc_inner.append(drive_btn_box)

        self.btn_open_mount = _make_icon_btn(
            "folder-open-symbolic", "Mount & Open", ["action-btn", "btn-primary"], self._on_open_or_mount_clicked
        )
        drive_btn_box.append(self.btn_open_mount)

        self.btn_eject = _make_icon_btn(
            "media-eject-symbolic", "Eject Tray", ["action-btn", "btn-warning"], self._on_eject_clicked
        )
        self.btn_eject.set_sensitive(False)
        drive_btn_box.append(self.btn_eject)

        self.btn_open_tray = _make_icon_btn(
            "media-eject-symbolic", "Open Tray", ["action-btn", "btn-secondary"], self._on_open_tray_clicked
        )
        self.btn_open_tray.set_sensitive(False)
        drive_btn_box.append(self.btn_open_tray)

        self.btn_backup_iso = _make_icon_btn(
            "document-save-symbolic", "Backup ISO", ["action-btn", "btn-secondary"], self._on_backup_iso_clicked
        )
        drive_btn_box.append(self.btn_backup_iso)

        # 4. Collapsible Activity Log (cross-platform)
        util_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        util_card.add_css_class("card")
        main_box.append(util_card)

        util_expander = Gtk.Expander(label="Activity Log")
        util_expander.set_expanded(False)
        util_card.append(util_expander)

        util_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        util_inner.set_margin_top(8)
        util_expander.set_child(util_inner)

        self.lbl_log = Gtk.Label(label=f"Application ready on {CURRENT_OS}.")
        self.lbl_log.add_css_class("status-log")
        self.lbl_log.set_xalign(0)
        self.lbl_log.set_wrap(True)
        util_inner.append(self.lbl_log)

        # Opening splash overlay (runs smoothly while hardware detects in background)
        self.splash = SplashOverlay()
        overlay.add_overlay(self.splash)

    def _set_vis_mode(self, mode):
        self.visualizer.set_mode(mode)
        for m, btn in self._vis_mode_btns.items():
            if m == mode:
                btn.add_css_class("pill-toggle-active")
            else:
                btn.remove_css_class("pill-toggle-active")

    def _set_theme(self, theme):
        self.visualizer.set_theme(theme)
        for n, btn in self._theme_btns.items():
            if n == theme:
                btn.add_css_class("theme-dot-active")
            else:
                btn.remove_css_class("theme-dot-active")

    def _fmt_sec(self, sec):
        if sec is None or sec < 0:
            return "0:00"
        s = int(sec)
        return f"{s // 60}:{s % 60:02d}"

    def _open_preset_folder(self, label, path):
        if os.path.isdir(path):
            self._scan_data_cd_music(path, source="folder")
        else:
            self._clear_music_browser(f"{label} folder not found — click 'Open Folder' to choose one")

    def _auto_load_local_library(self):
        """For laptop users without a CD, automatically load ~/Music or ~/Downloads."""
        if self._auto_loaded_local:
            return
        self._auto_loaded_local = True
        for candidate in (os.path.expanduser("~/Music"), os.path.expanduser("~/Downloads")):
            if os.path.isdir(candidate):
                audio_exts = (".mp3", ".flac", ".wav", ".ogg", ".opus", ".m4a", ".aac", ".wma")
                try:
                    has_audio = any(
                        fname.lower().endswith(audio_exts)
                        for _, _, files in os.walk(candidate)
                        for fname in files
                    )
                except OSError:
                    has_audio = False
                if has_audio:
                    self._scan_data_cd_music(candidate, source="folder")
                    return

    def _on_search_changed(self, entry):
        self._search_query = (entry.get_text() or "").strip().lower()
        if self.tracks:
            self._populate_track_list()

    def _toggle_shuffle(self, btn):
        self._shuffle_on = not self._shuffle_on
        if self._shuffle_on:
            btn.add_css_class("transport-btn-active")
        else:
            btn.remove_css_class("transport-btn-active")

    def _cycle_repeat(self, btn):
        self._repeat_mode = "all" if self._repeat_mode == "off" else ("one" if self._repeat_mode == "all" else "off")
        if self._repeat_mode == "off":
            btn.remove_css_class("transport-btn-active")
            btn.set_icon_name("media-playlist-repeat-symbolic")
            btn.set_tooltip_text("Repeat: Off")
        elif self._repeat_mode == "all":
            btn.add_css_class("transport-btn-active")
            btn.set_icon_name("media-playlist-repeat-symbolic")
            btn.set_tooltip_text("Repeat: All")
        else:
            btn.add_css_class("transport-btn-active")
            btn.set_icon_name("media-playlist-repeat-song-symbolic")
            btn.set_tooltip_text("Repeat: One")

    def _toggle_mute(self, btn=None):
        self._is_muted = not self._is_muted
        self.btn_mute.set_icon_name(
            "audio-volume-muted-symbolic" if self._is_muted else "audio-volume-high-symbolic"
        )
        threading.Thread(target=lambda: self._send_ipc(["cycle", "mute"]), daemon=True).start()

    def _on_volume_changed(self, scale):
        self._volume = int(scale.get_value())
        if self._volume == 0 and not self._is_muted:
            self._is_muted = True
            self.btn_mute.set_icon_name("audio-volume-muted-symbolic")
        elif self._volume > 0 and self._is_muted:
            self._is_muted = False
            self.btn_mute.set_icon_name("audio-volume-high-symbolic")
        vol = self._volume
        threading.Thread(target=lambda: self._send_ipc(["set_property", "volume", vol]), daemon=True).start()

    def _on_seek_changed(self, scale, scroll, value):
        if self._updating_seek_scale or self._tot_time <= 0:
            return False
        pct = max(0.0, min(100.0, float(value)))
        pos = (pct / 100.0) * self._tot_time
        self._cur_time = pos
        self.lbl_time_cur.set_text(self._fmt_sec(pos))
        threading.Thread(target=lambda: self._send_ipc(["set_property", "time-pos", pos]), daemon=True).start()
        return False

    def _on_key_pressed(self, ctrl, keyval, keycode, state):
        focus = self.get_focus()
        if isinstance(focus, (Gtk.Entry, Gtk.SearchEntry, Gtk.Editable)):
            return False
        if keyval == Gdk.KEY_space:
            self.toggle_pause()
            return True
        if keyval in (Gdk.KEY_m, Gdk.KEY_M):
            self._toggle_mute()
            return True
        if keyval == Gdk.KEY_Right and self._tot_time > 0:
            pos = min(self._tot_time, self._cur_time + 5.0)
            self._cur_time = pos
            threading.Thread(target=lambda: self._send_ipc(["set_property", "time-pos", pos]), daemon=True).start()
            return True
        if keyval == Gdk.KEY_Left and self._tot_time > 0:
            pos = max(0.0, self._cur_time - 5.0)
            self._cur_time = pos
            threading.Thread(target=lambda: self._send_ipc(["set_property", "time-pos", pos]), daemon=True).start()
            return True
        return False

    def _poll_playback_progress(self):
        if self._shutdown_event.is_set():
            return False
        if not self.is_playing or self.is_paused:
            return True

        def fetch():
            tp = self._send_ipc(["get_property", "time-pos"])
            dr = self._send_ipc(["get_property", "duration"])
            tval = tp.get("data") if isinstance(tp, dict) else None
            dval = dr.get("data") if isinstance(dr, dict) else None
            if isinstance(tval, (int, float)) or isinstance(dval, (int, float)):
                GLib.idle_add(self._apply_progress_ui, tval, dval)

        threading.Thread(target=fetch, daemon=True).start()
        return True

    def _apply_progress_ui(self, tval, dval):
        if isinstance(tval, (int, float)):
            self._cur_time = float(tval)
            self.lbl_time_cur.set_text(self._fmt_sec(self._cur_time))
        if isinstance(dval, (int, float)) and dval > 0:
            self._tot_time = float(dval)
            self.lbl_time_tot.set_text(self._fmt_sec(self._tot_time))
        if self._tot_time > 0:
            self._updating_seek_scale = True
            self.seek_scale.set_value(min(100.0, (self._cur_time / self._tot_time) * 100.0))
            self._updating_seek_scale = False
        return False

    def _set_play_pause_icon(self, playing_now):
        self.btn_play_pause.set_icon_name(
            "media-playback-pause-symbolic" if playing_now else "media-playback-start-symbolic"
        )

    def log(self, text):
        """Thread-safe UI logging."""
        timestamp = time.strftime("%H:%M:%S")
        msg = f"[{timestamp}] {text}"
        GLib.idle_add(self._apply_log_ui, msg)

    def _apply_log_ui(self, msg):
        self.lbl_log.set_text(msg)
        return False

    def _set_poll_interval(self, interval_ms):
        if self._shutdown_event.is_set() or interval_ms == self._poll_interval_ms:
            return
        self._poll_interval_ms = interval_ms
        if self._poll_source_id is not None:
            GLib.source_remove(self._poll_source_id)
        self._poll_source_id = GLib.timeout_add(self._poll_interval_ms, self._periodic_poll)

    def _run_udev_monitor(self):
        """Listens to Linux block udev events for instant optical disc change notifications."""
        try:
            proc = subprocess.Popen(
                ["udevadm", "monitor", "--udev", "--subsystem-match=block"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            self._udev_monitor_proc = proc
            for line in proc.stdout:
                if self._shutdown_event.is_set():
                    break
                if "/sr" in line or "block/sr" in line:
                    GLib.idle_add(self._schedule_debounced_poll)
        except Exception:
            pass

    def _schedule_debounced_poll(self):
        if self._shutdown_event.is_set():
            return False
        if self._debounce_source_id is not None:
            GLib.source_remove(self._debounce_source_id)
        self._debounce_source_id = GLib.timeout_add(80, self._fire_debounced_poll)
        return False

    def _fire_debounced_poll(self):
        self._debounce_source_id = None
        if self._poll_in_progress or self._shutdown_event.is_set():
            # Retry shortly if a poll is currently in flight
            self._debounce_source_id = GLib.timeout_add(150, self._fire_debounced_poll)
            return False
        self._poll_in_progress = True
        threading.Thread(
            target=self._async_poll_worker,
            kwargs={'force_refresh': False, 'from_event': True},
            daemon=True,
        ).start()
        return False

    def _periodic_poll(self):
        """Timer callback running on UI thread - delegates lightweight checks to async worker."""
        if self._shutdown_event.is_set() or self._poll_in_progress:
            return True

        # On Linux with udevadm, polling only reads cached udev props + /proc/mounts (zero laser I/O).
        # On other OSes, avoid interrupting optical laser playback.
        if CURRENT_OS != "Linux" and self.is_playing and self._current_source in ("cd", "disc_data"):
            return True

        self._poll_in_progress = True
        threading.Thread(target=self._async_poll_worker, kwargs={'force_refresh': False}, daemon=True).start()
        return True


    def detect_hardware(self):
        devs = OpticalHardware.detect_devices()
        self._on_devices_detected(devs)

    def poll_drive_status(self):
        self._async_poll_worker(force_refresh=True)

    def refresh_all(self):
        """Initiates a full asynchronous hardware scan."""
        self._current_source = "cd"
        self._loaded_disc_mountpoint = None
        self._loaded_disc_fingerprint = None
        self._probed_disc_fingerprint = None
        self._cached_cd_tracks = []
        self._cached_cd_total_time = "00:00"
        self.lbl_disc_badge.set_text("Scanning...")
        self._set_badge_class(self.lbl_disc_badge, "badge-blue")
        self.lbl_disc_badge.add_css_class("badge-pulse")
        self.visualizer.set_loading(True)
        if hasattr(self.btn_refresh, "_icon_widget") and self.btn_refresh._icon_widget is not None:
            self.btn_refresh._icon_widget.add_css_class("spin-icon")

        def bg_refresh():
            devs = OpticalHardware.detect_devices()
            detected_device = devs[0]["path"] if devs else None
            GLib.idle_add(self._on_devices_detected, devs)
            self._async_poll_worker(force_refresh=True, device=detected_device)

        threading.Thread(target=bg_refresh, daemon=True).start()

    def _on_devices_detected(self, devs):
        if not devs:
            self._drive_present = False
            self.device = None
            self.current_mountpoint = None
            self._last_disc_fingerprint = None
            self._probed_disc_fingerprint = None
            self._loaded_disc_fingerprint = None
            self._loaded_disc_mountpoint = None
            self._last_udev_info = None
            self._last_disc_type = "no_drive"
            self.lbl_disc_badge.set_text("Laptop Mode")
            self._set_badge_class(self.lbl_disc_badge, "badge-blue")
            self.btn_open_mount.set_sensitive(False)
            self.btn_eject.set_sensitive(False)
            self.btn_open_tray.set_sensitive(False)
            self.btn_backup_iso.set_sensitive(False)
            self.lbl_disc_info.set_markup(
                f"No optical drive detected on {GLib.markup_escape_text(CURRENT_OS)} — "
                "using <b>Laptop Library Mode</b>. Use <b>My Music</b>, <b>Downloads</b>, or <b>Open Folder</b> anytime!"
            )
            if self._current_source in ("cd", "disc_data"):
                self._auto_load_local_library()
                if not self.tracks:
                    self._clear_music_browser("No songs found yet — click 'Open Folder' to add your music")
            return False

        self._drive_present = True
        self.device = devs[0]["path"]
        self._sync_tray_buttons()
        label = GLib.markup_escape_text(devs[0]["label"])
        self.lbl_disc_info.set_markup(
            f"<b>Device:</b> {label} | <b>Platform:</b> {GLib.markup_escape_text(CURRENT_OS)}"
        )
        return False

    def _auto_mount_disc(self, device, fingerprint):
        """Automatically mounts a newly inserted data disc once per disc fingerprint."""
        if CURRENT_OS != "Linux" or not device or not shutil.which("udisksctl"):
            return
        if fingerprint in self._auto_mounted_fingerprints:
            return
        self._auto_mounted_fingerprints.add(fingerprint)

        def mount_task():
            self.log(f"Auto-mounting data disc on {device}...")
            try:
                res = subprocess.run(
                    ["udisksctl", "mount", "-b", device],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                if res.returncode == 0:
                    self.log(f"Mounted disc: {res.stdout.strip()}")
                    GLib.idle_add(self._schedule_debounced_poll)
                else:
                    err = (res.stderr or "").strip()
                    if err and "already mounted" not in err.lower():
                        self.log(f"Auto-mount skipped: {err}")
                    else:
                        GLib.idle_add(self._schedule_debounced_poll)
            except Exception as e:
                self.log(f"Auto-mount error: {e}")

        threading.Thread(target=mount_task, daemon=True).start()

    def _classify_disc(self, drive_code, udev_info, mountpoint, tracks):
        if drive_code == 2:
            return "tray_open"
        if drive_code == 3:
            return "loading"
        if udev_info and udev_info.get("processing") and not mountpoint and not udev_info.get("media_known"):
            return "loading"
        if drive_code == 1:
            return "empty"
        if udev_info and udev_info.get("has_media") and udev_info.get("media_state") == "blank":
            return "blank"
        if drive_code == 4:
            if tracks and (mountpoint or (udev_info and udev_info.get("data_tracks", 0) > 0)):
                return "mixed"
            if tracks:
                return "audio"
            if mountpoint and is_video_dvd_mount(mountpoint):
                return "video_dvd"
            if mountpoint or (udev_info and (udev_info.get("data_tracks", 0) > 0 or udev_info.get("fs_usage") == "filesystem")):
                return "data"
            if udev_info and not udev_info.get("has_media"):
                return "empty"
            return "unknown"
        return "unknown"

    def _async_poll_worker(self, force_refresh=False, device=None, from_event=False):
        """Background thread worker for instant udev-driven drive status and TOC reading."""
        try:
            # Handle USB optical drive hot-plug or unplug
            if device is None:
                device = self.device
            if not device or (CURRENT_OS == "Linux" and not os.path.exists(device)):
                devs = OpticalHardware.detect_devices()
                if not devs:
                    if self._drive_present is not False or force_refresh:
                        GLib.idle_add(self._on_devices_detected, [])
                    return
                new_dev = devs[0]["path"]
                if self._drive_present is not True or new_dev != self.device:
                    device = new_dev
                    self._last_disc_fingerprint = None
                    self._probed_disc_fingerprint = None
                    GLib.idle_add(self._on_devices_detected, devs)

            drive_code = 0
            mountpoint = None
            udev_info = None
            fingerprint = None

            if CURRENT_OS == "Linux":
                mountpoint = self._get_linux_mountpoint_for(device)
                udev_info = probe_linux_udev(device)
                if udev_info is not None:
                    fingerprint = udev_info["fingerprint"]

                # Determine drive_code instantly from mountpoint & cached udev db (zero 26s SCSI stalls!)
                if mountpoint:
                    drive_code = 4
                elif udev_info is not None and udev_info.get("has_media") and udev_info.get("media_known"):
                    # Do NOT wait on ID_PROCESSING=1 when udev already identified the media/filesystem
                    drive_code = 4
                elif udev_info is not None and udev_info["processing"]:
                    drive_code = 3  # Still waiting for initial media identification
                elif udev_info is not None and not udev_info["has_media"] and not force_refresh:
                    drive_code = 1
                elif (
                    udev_info is not None
                    and not force_refresh
                    and not from_event
                    and fingerprint == self._last_disc_fingerprint
                    and self._last_drive_code in (1, 2, 4)
                ):
                    drive_code = self._last_drive_code
                elif self.is_playing and self._current_source in ("cd", "disc_data") and not force_refresh and not from_event:
                    # Never interrupt active disc playback with ioctl probes
                    return
                elif HAS_FCNTL and os.path.exists(device):
                    fd = None
                    try:
                        fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
                        try:
                            drive_code = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, 0x7fffffff)
                        except Exception:
                            drive_code = 4 if (mountpoint or (udev_info and udev_info["has_media"])) else 0
                    except Exception:
                        drive_code = 4 if mountpoint else 0
                    finally:
                        if fd is not None:
                            try:
                                os.close(fd)
                            except Exception:
                                pass
                elif udev_info is not None:
                    drive_code = 4 if udev_info["has_media"] else 1
            elif CURRENT_OS == "Windows":
                drive_code = 4 if device and os.path.exists(device) else 1
            elif CURRENT_OS == "Darwin":
                drive_code = 4
            else:
                drive_code = 0

            if fingerprint is None:
                fingerprint = (device, drive_code, mountpoint)

            disc_changed = (fingerprint != self._last_disc_fingerprint) or force_refresh
            tracks = self._cached_cd_tracks
            total_time = self._cached_cd_total_time

            if drive_code == 4:
                is_blank = bool(udev_info and udev_info.get("media_state") == "blank")
                is_pure_data_udev = bool(
                    (
                        mountpoint
                        and (udev_info is None or udev_info.get("audio_tracks", 0) == 0)
                    )
                    or (
                        udev_info
                        and udev_info.get("has_media")
                        and udev_info.get("audio_tracks", 0) == 0
                        and (udev_info.get("data_tracks", 0) > 0 or udev_info.get("fs_usage") == "filesystem")
                    )
                )

                if is_blank or is_pure_data_udev:
                    self._cached_cd_tracks = []
                    self._cached_cd_total_time = "00:00"
                    self._probed_disc_fingerprint = fingerprint
                    tracks = []
                    total_time = "00:00"
                elif force_refresh or disc_changed or self._probed_disc_fingerprint != fingerprint:
                    # Avoid interrupting active disc playback unless forced or disc physically changed
                    if not (self.is_playing and self._current_source in ("cd", "disc_data") and not force_refresh and not disc_changed):
                        t_tracks, t_time = read_audio_cd_toc(device)
                        self._probed_disc_fingerprint = fingerprint
                        if t_tracks:
                            tracks = t_tracks
                            total_time = t_time
                            self._cached_cd_tracks = tracks
                            self._cached_cd_total_time = total_time
                        else:
                            tracks = []
                            total_time = "00:00"
                            self._cached_cd_tracks = []
                            self._cached_cd_total_time = "00:00"
            elif drive_code in (1, 2, 3):
                self._cached_cd_tracks = []
                self._cached_cd_total_time = "00:00"
                self._loaded_disc_mountpoint = None
                self._loaded_disc_fingerprint = None
                self._probed_disc_fingerprint = None
                tracks = []
                total_time = "00:00"

            disc_type = self._classify_disc(drive_code, udev_info, mountpoint, tracks)
            self._last_drive_code = drive_code
            self._last_disc_fingerprint = fingerprint
            self._last_udev_info = udev_info
            self._last_disc_type = disc_type

            GLib.idle_add(
                self._apply_poll_results,
                device,
                drive_code,
                mountpoint,
                tracks,
                total_time,
                udev_info,
                disc_type,
                fingerprint,
                disc_changed,
            )
        except Exception:
            pass
        finally:
            self._poll_in_progress = False

    def _apply_poll_results(
        self,
        device,
        drive_code,
        mountpoint,
        tracks,
        total_time,
        udev_info=None,
        disc_type="unknown",
        fingerprint=None,
        disc_changed=False,
    ):
        """Safely updates UI on the GTK main thread from background poll worker."""
        if not device:
            self.device = None
            self.current_mountpoint = None
            return False

        self.device = device
        self.current_mountpoint = mountpoint
        self._last_disc_type = disc_type
        self._sync_tray_buttons()

        # Poll faster while drive is spinning up / udev is probing (0.05ms db read, zero laser I/O)
        self._set_poll_interval(500 if disc_type == "loading" else 1500)

        # If playing from the disc and the disc was removed/ejected/swapped, stop playback immediately
        if (
            self.is_playing
            and self._current_source in ("cd", "disc_data")
            and (
                disc_type in ("empty", "tray_open", "loading", "blank")
                or (disc_changed and fingerprint != self._loaded_disc_fingerprint and self._loaded_disc_fingerprint is not None)
            )
        ):
            self.stop_playback(silent=False)

        badge_override = {
            "loading": ("Loading Disc...", "badge-blue"),
            "blank": ("Blank Disc", "badge-yellow"),
            "audio": ("Audio CD", "badge-green"),
            "mixed": ("Mixed-Mode CD", "badge-green"),
            "data": ("Data Disc", "badge-green"),
            "video_dvd": ("Video DVD", "badge-blue"),
            "empty": ("No Disc Inserted", "badge-yellow"),
            "tray_open": ("Tray Open", "badge-orange"),
        }
        status_text, badge_class = badge_override.get(
            disc_type, DRIVE_STATUS_MAP.get(drive_code, ("Unknown", "badge-gray"))
        )
        self.lbl_disc_badge.set_text(status_text)
        self._set_badge_class(self.lbl_disc_badge, badge_class)
        if disc_type == "loading":
            self.lbl_disc_badge.add_css_class("badge-pulse")
            self.visualizer.set_loading(True)
        else:
            self.lbl_disc_badge.remove_css_class("badge-pulse")
            self.visualizer.set_loading(False)
        if hasattr(self.btn_refresh, "_icon_widget") and self.btn_refresh._icon_widget is not None:
            self.btn_refresh._icon_widget.remove_css_class("spin-icon")

        media_kind = (udev_info or {}).get("media_kind", "Optical Disc")
        fs_label = (udev_info or {}).get("fs_label", "") or (
            os.path.basename(self.current_mountpoint.rstrip("/")) if self.current_mountpoint else ""
        )
        fs_type = (udev_info or {}).get("fs_type", "")

        if disc_type == "loading":
            self.lbl_disc_info.set_markup(
                f"<b>Spinning up {GLib.markup_escape_text(media_kind)}...</b> Reading disc contents, please wait."
            )
            self.btn_open_mount.set_sensitive(False)
            self.btn_backup_iso.set_sensitive(False)
            if self._current_source in ("cd", "disc_data"):
                self._current_source = "cd"
                self._clear_music_browser("Reading disc, please wait...")
        elif disc_type == "tray_open":
            self.lbl_disc_info.set_markup("<b>Drive Tray is Open.</b> Insert a disc and close the tray.")
            self.btn_open_mount.set_sensitive(False)
            self.btn_backup_iso.set_sensitive(False)
            if self._current_source in ("cd", "disc_data"):
                self._current_source = "cd"
                self._clear_music_browser("Tray open - Insert a disc")
        elif disc_type == "empty":
            self.lbl_disc_info.set_markup("<b>Drive is Empty.</b> Insert an Audio CD or play songs from your laptop library.")
            self.btn_open_mount.set_sensitive(False)
            self.btn_backup_iso.set_sensitive(False)
            if self._current_source in ("cd", "disc_data"):
                self._auto_load_local_library()
                if self._current_source in ("cd", "disc_data") and not self.tracks:
                    self._clear_music_browser("Drive is empty — click 'My Music' or 'Open Folder' to play local songs")
        elif disc_type == "blank":
            self.lbl_disc_info.set_markup(
                f"<b>Disc:</b> <span color='#e0af68'>Blank {GLib.markup_escape_text(media_kind)}</span> | Ready to burn data or audio."
            )
            self.btn_open_mount.set_sensitive(False)
            self.btn_backup_iso.set_sensitive(False)
            if self._current_source in ("cd", "disc_data"):
                self._current_source = "cd"
                self._clear_music_browser("Blank recordable disc inserted — no playable tracks")
        elif disc_type in ("audio", "mixed"):
            self.btn_backup_iso.set_sensitive(True)
            disc_heading = "Mixed-Mode CD" if disc_type == "mixed" else "Audio CD (CD-DA)"
            extra = " + Data" if disc_type == "mixed" else ""
            self.lbl_disc_info.set_markup(
                f"<b>Disc:</b> <span color='#7aa2f7'>{disc_heading}</span> | "
                f"<span color='#9ece6a'><b>{len(tracks)} Tracks ({GLib.markup_escape_text(total_time)}){extra}</b></span>"
            )
            if disc_type == "mixed":
                _set_btn_text(
                    self.btn_open_mount,
                    "Browse Files" if self.current_mountpoint else "Mount Disc",
                    "folder-open-symbolic" if self.current_mountpoint else "drive-optical-symbolic",
                )
                self.btn_open_mount.set_sensitive(True)
            else:
                self.btn_open_mount.set_sensitive(False)
            if self._current_source == "cd":
                self._loaded_disc_fingerprint = fingerprint
                self._load_audio_cd_tracks(tracks, total_time)
        elif disc_type == "video_dvd":
            self.btn_backup_iso.set_sensitive(True)
            label_txt = f" ({GLib.markup_escape_text(fs_label)})" if fs_label else ""
            esc_mp = GLib.markup_escape_text(self.current_mountpoint)
            self.lbl_disc_info.set_markup(
                f"<b>Disc:</b> <span color='#7aa2f7'>Video DVD{label_txt}</span> | Mounted at <tt>{esc_mp}</tt>"
            )
            _set_btn_text(self.btn_open_mount, "Browse Files", "folder-open-symbolic")
            self.btn_open_mount.set_sensitive(True)
            if self._current_source in ("cd", "disc_data"):
                self._loaded_disc_mountpoint = self.current_mountpoint
                self._loaded_disc_fingerprint = fingerprint
                self._clear_music_browser("Video DVD detected — click 'Browse Files' or play via mpv dvd://")
        elif disc_type == "data":
            self.btn_backup_iso.set_sensitive(True)
            meta_parts = [GLib.markup_escape_text(media_kind)]
            if fs_label:
                meta_parts.append(f"<b>{GLib.markup_escape_text(fs_label)}</b>")
            if fs_type:
                meta_parts.append(GLib.markup_escape_text(fs_type.upper()))
            meta_str = " • ".join(meta_parts)

            if self.current_mountpoint:
                esc_mp = GLib.markup_escape_text(self.current_mountpoint)
                self.lbl_disc_info.set_markup(
                    f"<b>Disc:</b> {meta_str} | Mounted at <tt>{esc_mp}</tt>"
                )
                _set_btn_text(self.btn_open_mount, "Browse Files", "folder-open-symbolic")
                self.btn_open_mount.set_sensitive(True)
                if self._current_source in ("cd", "disc_data") and (
                    self._loaded_disc_mountpoint != self.current_mountpoint
                    or self._loaded_disc_fingerprint != fingerprint
                ):
                    self._loaded_disc_mountpoint = self.current_mountpoint
                    self._loaded_disc_fingerprint = fingerprint
                    self._scan_data_cd_music(self.current_mountpoint, source="disc_data")
            else:
                self.lbl_disc_info.set_markup(f"<b>Disc:</b> {meta_str} | Mounting...")
                _set_btn_text(self.btn_open_mount, "Mount Disc", "drive-optical-symbolic")
                self.btn_open_mount.set_sensitive(True)
                if udev_info and udev_info.get("fs_usage") == "filesystem":
                    self._auto_mount_disc(device, fingerprint)
                if self._current_source in ("cd", "disc_data"):
                    self._loaded_disc_mountpoint = None
                    if fingerprint in self._auto_mounted_fingerprints:
                        self.lbl_disc_info.set_markup(f"<b>Disc:</b> {meta_str} | Ready to mount")
                        self._clear_music_browser("Data disc detected — click 'Mount Disc' to load audio files")
                    else:
                        self._clear_music_browser("Mounting data disc to load audio files...")
        else:
            esc_dev = GLib.markup_escape_text(device)
            self.lbl_disc_info.set_markup(
                f"<b>Device:</b> <tt>{esc_dev}</tt> | Unable to identify disc status (check permissions or media)."
            )
            self.btn_open_mount.set_sensitive(False)
            self.btn_backup_iso.set_sensitive(False)

        return False

    def _get_linux_mountpoint_for(self, device):
        if not device:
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
        except Exception:
            pass
        return None

    def _get_linux_mountpoint(self):
        return self._get_linux_mountpoint_for(self.device)

    # ---------------- Music Browser Implementation ----------------

    def _clear_music_browser(self, message):
        self.tracks = []
        self._track_rows = {}
        self.lbl_music_summary.set_text("No Tracks")
        self._set_badge_class(self.lbl_music_summary, "badge-gray")
        self.btn_play_album.set_sensitive(False)
        self.btn_open_ext_mpv.set_sensitive(False)
        self.btn_rip_all.set_sensitive(False)

        while True:
            child = self.track_list_box.get_first_child()
            if not child:
                break
            self.track_list_box.remove(child)

        lbl = Gtk.Label(label=f"<i>{GLib.markup_escape_text(message)}</i>")
        lbl.set_use_markup(True)
        lbl.set_margin_top(14)
        lbl.set_margin_bottom(14)
        self.track_list_box.append(lbl)

    def _load_audio_cd_tracks(self, tracks, total_time):
        if not tracks:
            self._clear_music_browser("Reading Audio CD tracks...")
            return

        if self.tracks == tracks and self.total_disc_time == total_time:
            return

        self.tracks = tracks
        self.total_disc_time = total_time
        self.lbl_music_summary.set_text(f"{len(tracks)} Tracks • {total_time} Total")
        self._set_badge_class(self.lbl_music_summary, "badge-green")
        self.btn_play_album.set_sensitive(True)
        self.btn_open_ext_mpv.set_sensitive(True)
        self.btn_rip_all.set_sensitive(True)

        self._populate_track_list()

    def _on_pick_local_folder(self, btn):
        if hasattr(Gtk, "FileDialog"):
            dialog = Gtk.FileDialog()
            dialog.set_title("Select Folder with Music Files")
            dialog.select_folder(self, None, self._on_folder_selected)
        else:
            # Fallback for GTK < 4.10 (e.g. Ubuntu 22.04 LTS)
            dialog = Gtk.FileChooserNative.new(
                "Select Folder with Music Files",
                self,
                Gtk.FileChooserAction.SELECT_FOLDER,
                "_Open",
                "_Cancel"
            )
            dialog.connect("response", self._on_legacy_folder_selected)
            dialog.show()

    def _on_legacy_folder_selected(self, dialog, response_id):
        if response_id == Gtk.ResponseType.ACCEPT:
            folder_file = dialog.get_file()
            if folder_file:
                path = folder_file.get_path()
                if path:
                    self._scan_data_cd_music(path)
        dialog.destroy()

    def _on_folder_selected(self, dialog, result):
        try:
            folder = dialog.select_folder_finish(result)
            if folder:
                self._scan_data_cd_music(folder.get_path())
        except Exception as e:
            self.log(f"Folder selection canceled: {e}")

    def _scan_data_cd_music(self, folder_dir, source="folder"):
        """Asynchronously scans local directories or mounted data discs without blocking the UI."""
        self._current_source = source
        self.lbl_music_summary.set_text("Scanning disc..." if source == "disc_data" else "Scanning folder...")
        self._set_badge_class(self.lbl_music_summary, "badge-blue")

        def scan_task():
            audio_exts = (".mp3", ".flac", ".wav", ".ogg", ".opus", ".m4a", ".aac", ".wma")
            found_files = []
            try:
                for root, dirs, files in os.walk(folder_dir):
                    dirs.sort(key=str.lower)
                    for f in sorted(files, key=str.lower):
                        if f.lower().endswith(audio_exts):
                            full_p = os.path.join(root, f)
                            try:
                                size_mb = os.path.getsize(full_p) / (1024 * 1024)
                                dur_str = f"{size_mb:.1f} MB"
                            except Exception:
                                dur_str = "Audio"
                            found_files.append((f, full_p, dur_str))
            except Exception:
                pass

            if not found_files:
                msg = "No audio files found on disc" if source == "disc_data" else "No audio files found in folder"
                GLib.idle_add(self._clear_music_browser, msg)
                return

            scanned_tracks = []
            for idx, (fname, fpath, size_str) in enumerate(found_files, start=1):
                scanned_tracks.append({
                    'track': idx,
                    'title': fname,
                    'file_path': fpath,
                    'duration': size_str,
                    'is_data_file': True
                })

            GLib.idle_add(self._apply_scanned_tracks, scanned_tracks, folder_dir, source)

        threading.Thread(target=scan_task, daemon=True).start()

    def _apply_scanned_tracks(self, tracks, folder_dir, source="folder"):
        self.tracks = tracks
        label = f"{len(tracks)} Audio Files (Disc)" if source == "disc_data" else f"{len(tracks)} Audio Files"
        self.lbl_music_summary.set_text(label)
        self._set_badge_class(self.lbl_music_summary, "badge-green" if source == "disc_data" else "badge-blue")
        self.btn_play_album.set_sensitive(True)
        self.btn_open_ext_mpv.set_sensitive(True)
        self.btn_rip_all.set_sensitive(False)
        self._populate_track_list()
        self.log(f"Loaded {len(tracks)} tracks from {os.path.basename(folder_dir)}.")
        return False

    def _update_active_track_row(self):
        for num, row in self._track_rows.items():
            if num == self.current_track_idx and self.is_playing:
                row.add_css_class("track-row-active")
            else:
                row.remove_css_class("track-row-active")

    def _populate_track_list(self):
        self._track_rows = {}
        while True:
            child = self.track_list_box.get_first_child()
            if not child:
                break
            self.track_list_box.remove(child)

        q = getattr(self, "_search_query", "")
        shown = 0
        for track_info in self.tracks:
            trk_num = track_info['track']
            raw_title = track_info['title']
            stem, ext = os.path.splitext(raw_title) if track_info.get('is_data_file') else (raw_title, "")
            display_title = stem.replace("_", " ") if track_info.get('is_data_file') else raw_title
            fmt_label = ext.lstrip(".").upper() if ext else "CD"
            if q and q not in display_title.lower() and q not in raw_title.lower():
                continue
            shown += 1
            dur = track_info.get('duration', '00:00')

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("track-row")
            if trk_num == self.current_track_idx and self.is_playing:
                row.add_css_class("track-row-active")
            self._track_rows[trk_num] = row

            num_lbl = Gtk.Label(label=f"{trk_num:02d}")
            num_lbl.add_css_class("time-lbl")
            row.append(num_lbl)

            title_lbl = Gtk.Label(label=f"<b>{GLib.markup_escape_text(display_title)}</b>")
            title_lbl.set_use_markup(True)
            title_lbl.set_hexpand(True)
            title_lbl.set_xalign(0)
            title_lbl.set_ellipsize(3)  # Pango.EllipsizeMode.END
            title_lbl.set_tooltip_text(raw_title)
            row.append(title_lbl)

            fmt_lbl = Gtk.Label(label=fmt_label)
            fmt_lbl.add_css_class("fmt-pill")
            row.append(fmt_lbl)

            dur_lbl = Gtk.Label(label=GLib.markup_escape_text(dur))
            dur_lbl.add_css_class("time-lbl")
            dur_lbl.set_xalign(1)
            row.append(dur_lbl)

            btn_play = _make_icon_btn(
                "media-playback-start-symbolic",
                "Play",
                ["action-btn", "btn-success"],
                lambda b, num=trk_num: self.play_track(num),
            )
            row.append(btn_play)

            if not track_info.get('is_data_file') and CURRENT_OS == "Linux":
                btn_rip = _make_icon_btn(
                    "document-save-symbolic",
                    "Rip",
                    ["action-btn", "btn-secondary"],
                    lambda b, num=trk_num: self.rip_single_track(num),
                )
                row.append(btn_rip)

            self.track_list_box.append(row)

        if shown == 0 and self.tracks:
            lbl = Gtk.Label(label=f"<i>No tracks match \"{GLib.markup_escape_text(q)}\"</i>")
            lbl.set_use_markup(True)
            lbl.set_margin_top(14)
            lbl.set_margin_bottom(14)
            self.track_list_box.append(lbl)

    # ---------------- Music Playback Controls ----------------

    def _is_direct_file_track(self, track_info):
        return bool(track_info.get('is_data_file') or track_info.get('file_path', '').lower().endswith('.aiff'))

    def _find_track_pos(self, track_num):
        for idx, t in enumerate(self.tracks):
            if t['track'] == track_num:
                return idx
        return None

    def play_track(self, track_num):
        if not self.tracks:
            self.log("No tracks available to play.")
            return

        track_pos = self._find_track_pos(track_num)
        if track_pos is None:
            return
        track_info = self.tracks[track_pos]

        if not shutil.which("mpv"):
            self.log("Error: 'mpv' is not installed or not found in PATH.")
            return

        is_direct_file = self._is_direct_file_track(track_info)
        if not is_direct_file and not self.device:
            self.log("Error: No optical drive available for CD playback.")
            return

        # 1. Stop any currently running playback FIRST
        self.stop_playback(silent=True)

        # 2. Assign fresh generation token for this new track
        self._play_generation += 1
        current_gen = self._play_generation

        self.current_track_idx = track_num
        self.user_stopped = False
        self.is_playing = True
        self.is_paused = False

        title = track_info['title']
        dur = track_info.get('duration', '')
        stem, ext = os.path.splitext(title) if is_direct_file else (title, "")
        display_title = stem.replace("_", " ") if is_direct_file else title
        fmt_label = ext.lstrip(".").upper() if ext else "CD"

        self._cur_time = 0.0
        self._tot_time = float(track_info.get('duration_sec') or 0) if not is_direct_file else 0.0
        self.lbl_time_cur.set_text("0:00")
        self.lbl_time_tot.set_text(self._fmt_sec(self._tot_time))
        self._updating_seek_scale = True
        self.seek_scale.set_value(0)
        self._updating_seek_scale = False

        self.log(f"Playing #{track_num:02d} - {display_title} ({dur})...")
        self.lbl_now_playing.set_text(display_title)
        self.lbl_np_sub.set_text(f"Track #{track_num:02d} • Playing through system audio")
        self.lbl_now_fmt.set_text(fmt_label)
        self.lbl_now_fmt.set_visible(True)
        self._set_play_pause_icon(True)
        self.visualizer.set_playing(True)
        self.vis_box.add_css_class("visualizer-card-active")
        self._update_active_track_row()

        if CURRENT_OS != "Windows" and os.path.exists(IPC_SOCK_PATH):
            try:
                os.remove(IPC_SOCK_PATH)
            except OSError:
                pass

        device_snapshot = self.device
        next_cdda_track = None
        if not is_direct_file and track_pos + 1 < len(self.tracks):
            next_t = self.tracks[track_pos + 1]
            if not self._is_direct_file_track(next_t) and not next_t.get('is_data'):
                next_cdda_track = next_t['track']

        def run_player(my_gen, my_track_info, my_device, my_next_track):
            env = os.environ.copy()
            ao_args = get_mpv_ao_args()

            if self._is_direct_file_track(my_track_info):
                target = my_track_info.get('file_path') or my_track_info.get('title')
                cmd = [
                    "mpv",
                    "--no-terminal",
                    "--no-video",
                    f"--volume={self._volume}",
                ] + ao_args + [
                    f"--input-ipc-server={IPC_SOCK_PATH}",
                    target
                ]
            else:
                dev_arg = format_cdda_device(my_device)
                cmd = [
                    "mpv",
                    "--no-terminal",
                    "--no-video",
                    f"--volume={self._volume}",
                ] + ao_args + [
                    f"--input-ipc-server={IPC_SOCK_PATH}",
                    f"--cdda-device={dev_arg}",
                    f"--start=#{track_num}",
                ]
                if my_next_track is not None:
                    cmd.append(f"--end=#{my_next_track}")
                cmd.append("cdda://")

            start_t = time.time()
            proc = None
            try:
                proc = subprocess.Popen(
                    cmd,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                with self._proc_lock:
                    if self._play_generation == my_gen:
                        self.mpv_process = proc
                    else:
                        proc.terminate()
                        return
                proc.wait()
            except Exception as e:
                if self._play_generation == my_gen:
                    GLib.idle_add(self.log, f"Player error: {e}")
                    GLib.idle_add(self._apply_playback_stopped_ui, False)
                return

            if self._play_generation != my_gen:
                return  # Obsolete thread from a skipped track

            with self._proc_lock:
                if self.mpv_process is proc:
                    self.mpv_process = None

            elapsed = time.time() - start_t
            returncode = proc.returncode if proc else 0

            if not self.user_stopped and self._play_generation == my_gen:
                if elapsed > 2.0 and returncode == 0:
                    GLib.idle_add(self._on_track_finished)
                else:
                    msg = f"Playback ended (exit code {returncode})."
                    GLib.idle_add(self.log, msg)
                    GLib.idle_add(self._apply_playback_stopped_ui, False)

        threading.Thread(
            target=run_player,
            args=(current_gen, track_info, device_snapshot, next_cdda_track),
            daemon=True,
        ).start()

    def launch_external_mpv(self):
        if not self.tracks:
            return
        if not shutil.which("mpv"):
            self.log("Error: 'mpv' is not installed or not found in PATH.")
            return
        track_num = self.current_track_idx if self.current_track_idx is not None else self.tracks[0]['track']
        track_info = next((t for t in self.tracks if t['track'] == track_num), self.tracks[0])
        is_direct_file = self._is_direct_file_track(track_info)
        if not is_direct_file and not self.device:
            self.log("Error: No optical drive available for external playback.")
            return
        self.stop_playback(silent=False)
        title = track_info['title']
        self.log(f"Launching external MPV window: {title}...")

        ao_args = get_mpv_ao_args()
        if is_direct_file:
            target = track_info.get('file_path') or track_info.get('title')
            cmd = [
                "mpv",
                "--player-operation-mode=pseudo-gui"
            ] + ao_args + [
                f"--title=OptiWave Player - {title}",
                target
            ]
        else:
            dev_arg = format_cdda_device(self.device)
            cmd = [
                "mpv",
                "--player-operation-mode=pseudo-gui"
            ] + ao_args + [
                f"--cdda-device={dev_arg}",
                f"--start=#{track_info['track']}",
                f"--title=OptiWave Player - Track {track_info['track']:02d}",
                "cdda://"
            ]
        try:
            subprocess.Popen(cmd, env=os.environ.copy())
        except Exception as e:
            self.log(f"Error launching external MPV: {e}")

    def _on_track_finished(self):
        if self.is_playing and self.current_track_idx is not None and not self.user_stopped:
            if self._repeat_mode == "one":
                self.play_track(self.current_track_idx)
                return False
            if self._shuffle_on and len(self.tracks) > 1:
                choices = [t['track'] for t in self.tracks if t['track'] != self.current_track_idx]
                self.play_track(random.choice(choices))
                return False
            pos = self._find_track_pos(self.current_track_idx)
            if pos is not None and pos + 1 < len(self.tracks):
                self.play_track(self.tracks[pos + 1]['track'])
            elif self._repeat_mode == "all" and self.tracks:
                self.play_track(self.tracks[0]['track'])
            else:
                self.stop_playback(silent=False)
                self.log("Reached end of queue.")
        return False

    def play_next_track(self):
        if not self.tracks:
            return
        if self._shuffle_on and len(self.tracks) > 1 and self.current_track_idx is not None:
            choices = [t['track'] for t in self.tracks if t['track'] != self.current_track_idx]
            self.play_track(random.choice(choices))
            return
        if self.current_track_idx is None:
            self.play_track(self.tracks[0]['track'])
            return
        pos = self._find_track_pos(self.current_track_idx)
        if pos is None or pos + 1 >= len(self.tracks):
            self.play_track(self.tracks[0]['track'])
        else:
            self.play_track(self.tracks[pos + 1]['track'])

    def play_prev_track(self):
        if not self.tracks:
            return
        if self._cur_time > 4.0 and (self.is_playing or self.is_paused):
            self._cur_time = 0.0
            threading.Thread(target=lambda: self._send_ipc(["set_property", "time-pos", 0]), daemon=True).start()
            return
        if self.current_track_idx is None:
            self.play_track(self.tracks[-1]['track'])
            return
        pos = self._find_track_pos(self.current_track_idx)
        if pos is None or pos - 1 < 0:
            self.play_track(self.tracks[-1]['track'])
        else:
            self.play_track(self.tracks[pos - 1]['track'])

    def _send_ipc(self, command_list):
        """Sends command to mpv over IPC socket/pipe with strict timeout to prevent UI freezes."""
        if CURRENT_OS == "Windows":
            try:
                with open(IPC_SOCK_PATH, "r+b", buffering=0) as pipe:
                    pipe.write(json.dumps({"command": command_list}).encode() + b"\n")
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
                    s.sendall(json.dumps({"command": command_list}).encode() + b"\n")
                    res = s.recv(4096)
                    if res:
                        line = res.split(b"\n")[0]
                        return json.loads(line.decode("utf-8"))
                    return None
            except Exception:
                return None

    def toggle_pause(self):
        with self._proc_lock:
            proc = self.mpv_process
        if not proc or proc.poll() is not None:
            if self.tracks:
                self.play_track(self.current_track_idx if self.current_track_idx is not None else self.tracks[0]['track'])
            return

        res = self._send_ipc(["cycle", "pause"])
        if res is not None:
            if self.is_paused:
                self.is_paused = False
                self._set_play_pause_icon(True)
                self.lbl_np_sub.set_text("Playing through system audio")
                self.visualizer.set_playing(True)
                self.vis_box.add_css_class("visualizer-card-active")
                self.log("Playback resumed.")
            else:
                self.is_paused = True
                self._set_play_pause_icon(False)
                self.lbl_np_sub.set_text("Paused")
                self.visualizer.set_playing(False)
                self.vis_box.remove_css_class("visualizer-card-active")
                self.log("Playback paused.")
        elif proc.poll() is not None:
            self.play_track(self.current_track_idx if self.current_track_idx is not None else self.tracks[0]['track'])
        else:
            self.log("Audio engine is still initializing, please try again in a moment.")

    def stop_playback(self, silent=False, wait=True):
        """Stops playback immediately; optionally terminates mpv asynchronously to keep UI instant."""
        with self._proc_lock:
            self._play_generation += 1
            self.user_stopped = True
            self.is_playing = False
            self.is_paused = False
            proc = self.mpv_process
            self.mpv_process = None

        def _terminate_proc():
            if proc and proc.poll() is None:
                self._send_ipc(["quit"])
                try:
                    proc.wait(timeout=0.15)
                except subprocess.TimeoutExpired:
                    try:
                        proc.terminate()
                        proc.wait(timeout=0.15)
                    except subprocess.TimeoutExpired:
                        try:
                            proc.kill()
                            proc.wait(timeout=0.1)
                        except Exception:
                            pass
                    except Exception:
                        pass
            if CURRENT_OS != "Windows" and os.path.exists(IPC_SOCK_PATH):
                try:
                    os.remove(IPC_SOCK_PATH)
                except OSError:
                    pass

        if wait:
            _terminate_proc()
        else:
            threading.Thread(target=_terminate_proc, daemon=True).start()

        if not silent:
            GLib.idle_add(self._apply_playback_stopped_ui, True)

    def _apply_playback_stopped_ui(self, log_stopped=True):
        self.is_playing = False
        self.is_paused = False
        self._cur_time = 0.0
        self._tot_time = 0.0
        self._set_play_pause_icon(False)
        self.lbl_now_playing.set_text("Ready to play")
        self.lbl_np_sub.set_text("Pick any song below, open a folder, or insert an Audio CD")
        self.lbl_now_fmt.set_visible(False)
        self.lbl_time_cur.set_text("0:00")
        self.lbl_time_tot.set_text("0:00")
        self._updating_seek_scale = True
        self.seek_scale.set_value(0)
        self._updating_seek_scale = False
        self.visualizer.set_playing(False)
        self.vis_box.remove_css_class("visualizer-card-active")
        self._update_active_track_row()
        if log_stopped:
            self.log("Playback stopped.")
        return False

    # ---------------- Ripping Handlers ----------------

    def rip_single_track(self, track_num):
        if not self.device:
            self.log("Cannot rip: no optical drive detected.")
            return
        if not shutil.which("cdparanoia"):
            self.log("Cannot rip: 'cdparanoia' is not installed.")
            return
        device = self.device

        def task():
            dest_dir = os.path.expanduser("~/Downloads/Audio_CD_Tracks")
            os.makedirs(dest_dir, exist_ok=True)
            out_file = os.path.join(dest_dir, f"track_{track_num:02d}.wav")
            self.log(f"Ripping Track #{track_num:02d} to WAV via cdparanoia...")

            cmd = ["cdparanoia", "-d", device, str(track_num), out_file]
            try:
                res = subprocess.run(cmd, capture_output=True, text=True)
                if res.returncode == 0 and os.path.exists(out_file):
                    self.log(f"Track #{track_num:02d} saved to {out_file}!")
                else:
                    self.log(f"Rip failed (cdparanoia returncode {res.returncode}).")
            except Exception as e:
                self.log(f"Rip error: {e}")

        threading.Thread(target=task, daemon=True).start()

    def _on_rip_all_clicked(self, btn):
        if not self.device:
            self.log("Cannot rip: no optical drive detected.")
            return
        if not shutil.which("cdparanoia"):
            self.log("Cannot rip: 'cdparanoia' is not installed.")
            return
        device = self.device

        def task():
            dest_dir = os.path.expanduser("~/Downloads/Audio_CD_Album")
            os.makedirs(dest_dir, exist_ok=True)
            self.log(f"Ripping full CD to {dest_dir}...")

            cmd = ["cdparanoia", "-B", "-d", device]
            try:
                res = subprocess.run(cmd, cwd=dest_dir, capture_output=True, text=True)
                if res.returncode == 0:
                    self.log("Album extraction complete! Files saved in ~/Downloads/Audio_CD_Album")
                else:
                    self.log(f"Album extraction failed (cdparanoia returncode {res.returncode}).")
            except Exception as e:
                self.log(f"Extraction error: {e}")

        threading.Thread(target=task, daemon=True).start()

    # ---------------- Hardware Tray Controls ----------------

    def _on_open_or_mount_clicked(self, btn):
        device = self.device
        mountpoint = self.current_mountpoint

        def task():
            if mountpoint:
                self.log(f"Opening file manager at {mountpoint}...")
                open_file_manager(mountpoint)
                return
            elif CURRENT_OS == "Linux":
                if not device:
                    self.log("No optical drive detected to mount.")
                    return
                self.log(f"Mounting {device} via udisksctl...")
                try:
                    res = subprocess.run(
                        ["udisksctl", "mount", "-b", device],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    if res.returncode == 0:
                        self.log(f"Mounted successfully: {res.stdout.strip()}")
                    else:
                        self.log(f"Mount failed: {res.stderr.strip()}")
                except Exception as e:
                    self.log(f"Mount error: {e}")
            GLib.idle_add(self.refresh_all)

        threading.Thread(target=task, daemon=True).start()

    _DISC_DETECTED_TYPES = ("audio", "mixed", "data", "video_dvd", "blank")

    def _sync_tray_buttons(self):
        """Enables 'Eject Tray' only when a disc is detected and 'Open Tray' only when the drive is empty."""
        has_drive = bool(self._drive_present and self.device)
        disc_type = self._last_disc_type
        self.btn_eject.set_sensitive(has_drive and disc_type in self._DISC_DETECTED_TYPES)
        self.btn_open_tray.set_sensitive(has_drive and disc_type == "empty")

    def _finish_tray_action(self):
        self._sync_tray_buttons()
        return False

    def _run_open_or_eject(self, action_label, done_label):
        device = self.device
        # Instant UI feedback before starting hardware IO
        self.btn_eject.set_sensitive(False)
        self.btn_open_tray.set_sensitive(False)
        self.lbl_disc_badge.set_text(f"{action_label}...")
        self._set_badge_class(self.lbl_disc_badge, "badge-orange")
        if self._current_source in ("cd", "disc_data"):
            self._apply_playback_stopped_ui(log_stopped=False)
            self._current_source = "cd"
            self._clear_music_browser(f"{action_label}...")
        self.log(f"{action_label} drive tray...")

        def task():
            try:
                # Stop mpv first so open file handles on a mounted disc are released promptly
                self.stop_playback(silent=True, wait=True)
                ok, err = OpticalHardware.open_tray(device)
                if ok:
                    self.log(done_label)
                else:
                    self.log(f"{action_label} failed: {err or 'drive busy or inaccessible'}")
            finally:
                GLib.idle_add(self._finish_tray_action)
                GLib.idle_add(self._schedule_debounced_poll)

        threading.Thread(target=task, daemon=True).start()

    def _on_eject_clicked(self, btn):
        if not (self._drive_present and self.device and self._last_disc_type in self._DISC_DETECTED_TYPES):
            return
        self._run_open_or_eject("Ejecting", "Tray ejected.")

    def _on_open_tray_clicked(self, btn):
        if not (self._drive_present and self.device and self._last_disc_type == "empty"):
            return
        self._run_open_or_eject("Opening tray", "Tray opened.")

    def _on_backup_iso_clicked(self, btn):
        device = self.device

        def task():
            if CURRENT_OS == "Windows":
                self.log("ISO raw disc imaging on Windows requires dedicated tools (e.g. ImgBurn).")
                return
            if not device:
                self.log("Cannot back up ISO: no optical drive detected.")
                return

            dest_dir = os.path.expanduser("~/Downloads")
            os.makedirs(dest_dir, exist_ok=True)
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            iso_path = os.path.join(dest_dir, f"Disc_Backup_{timestamp}.iso")
            self.log(f"Creating ISO backup to {iso_path}...")

            try:
                cmd = ["dd", f"if={device}", f"of={iso_path}", "bs=2048", "status=progress"]
                proc = subprocess.Popen(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL)
                last_log = 0.0
                buf = bytearray()
                while True:
                    chunk = proc.stderr.read(256)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    while b"\r" in buf or b"\n" in buf:
                        sep_r = buf.find(b"\r")
                        sep_n = buf.find(b"\n")
                        seps = [s for s in (sep_r, sep_n) if s != -1]
                        idx = min(seps)
                        line = buf[:idx].decode("utf-8", errors="replace").strip()
                        del buf[:idx + 1]
                        now = time.time()
                        if ("bytes" in line or "records" in line) and (now - last_log >= 1.0):
                            last_log = now
                            self.log(f"Backup progress: {line}")
                proc.wait()
                if proc.returncode == 0:
                    self.log(f"ISO backup created successfully at {iso_path}!")
                else:
                    self.log(f"Backup completed with errors (exit code {proc.returncode}).")
            except Exception as e:
                self.log(f"Backup failed: {e}")

        threading.Thread(target=task, daemon=True).start()

    def _set_badge_class(self, widget, new_class):
        for c in ["badge-green", "badge-yellow", "badge-orange", "badge-blue", "badge-gray", "badge-red"]:
            widget.remove_css_class(c)
        widget.add_css_class(new_class)


class CDManagerApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.github.optiwave.player")

    def do_activate(self):
        win = self.props.active_window
        if not win:
            win = CDDriveManagerWindow(self)
        win.present()


def main():
    if not HAS_GTK4:
        print("=" * 68)
        print(" [OptiWave] Native GTK4 desktop libraries are not installed.")
        print(f" Reason: {GTK_ERROR}")
        print("=" * 68)
        print(" -> Automatically launching OptiWave Universal Web Edition...")
        print(" -> Runs with zero dependencies on Windows, macOS, and Linux!")
        print("=" * 68)
        try:
            from optiwave_web import main as run_web
            return int(run_web() or 0)
        except Exception as e:
            print(f"[!] Error launching web player: {e}")
            return 1

    app = CDManagerApp()
    return app.run(sys.argv)

if __name__ == "__main__":
    sys.exit(main())
