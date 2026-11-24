#!/usr/bin/env python3
"""
OptiWave - Optical Disc Manager & Universal Music Player
=========================================================
A modern, cross-platform graphical audio player and optical disc utility
with real-time animated eye-candy spectrum visualizer and spinning disc.

Engineered with asynchronous non-blocking hardware polling and thread-safe
UI dispatch to ensure 100% responsiveness without glitches or freezes.

Supports Linux (CachyOS/Arch, Ubuntu, Fedora), Windows, and macOS.
"""

import sys
import os
import glob
import subprocess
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
CDROMCLOSETRAY     = 0x5319
CDROMREADTOCHDR    = 0x5305
CDROMREADTOCENTRY  = 0x5306
CD_MSF             = 0x02

IPC_SOCK_PATH = "/tmp/cachyos_cd_mpv.sock" if CURRENT_OS != "Windows" else r"\\.\pipe\cachyos_cd_mpv"

DRIVE_STATUS_MAP = {
    0: ("Unknown", "badge-gray"),
    1: ("No Disc Inserted", "badge-yellow"),
    2: ("Tray Open", "badge-orange"),
    3: ("Drive Busy / Loading", "badge-blue"),
    4: ("Disc Detected", "badge-green")
}

CSS_DATA = """
scrollbar slider {
    min-width: 6px;
    min-height: 6px;
}

window {
    background-color: #12131a;
    color: #c0caf5;
}

headerbar {
    background-color: #16161e;
    border-bottom: 1px solid #24283b;
    color: #c0caf5;
}

.card {
    background-color: #1a1b26;
    border: 1px solid #292e42;
    border-radius: 12px;
    padding: 14px;
    margin: 5px;
}

.visualizer-card {
    background-color: #13141f;
    border: 1px solid #414868;
    border-radius: 14px;
    padding: 10px;
    margin: 6px;
}

.title-large {
    font-size: 15pt;
    font-weight: 800;
    color: #7aa2f7;
}

.title-medium {
    font-size: 12pt;
    font-weight: 700;
    color: #bb9af7;
}

.subtitle {
    font-size: 9.5pt;
    color: #7982a9;
}

.badge {
    border-radius: 6px;
    padding: 3px 9px;
    font-size: 9pt;
    font-weight: bold;
}

.badge-green {
    background-color: rgba(158, 206, 106, 0.2);
    color: #9ece6a;
    border: 1px solid #9ece6a;
}

.badge-yellow {
    background-color: rgba(224, 175, 104, 0.2);
    color: #e0af68;
    border: 1px solid #e0af68;
}

.badge-orange {
    background-color: rgba(255, 158, 100, 0.2);
    color: #ff9e64;
    border: 1px solid #ff9e64;
}

.badge-blue {
    background-color: rgba(122, 162, 247, 0.2);
    color: #7aa2f7;
    border: 1px solid #7aa2f7;
}

.badge-gray {
    background-color: rgba(121, 130, 169, 0.2);
    color: #7982a9;
    border: 1px solid #7982a9;
}

.badge-red {
    background-color: rgba(247, 118, 142, 0.2);
    color: #f7768e;
    border: 1px solid #f7768e;
}

.action-btn {
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 600;
    font-size: 10pt;
    transition: all 180ms ease-in-out;
}

.action-btn:hover {
    filter: brightness(1.15);
}

.btn-primary {
    background-color: #7aa2f7;
    color: #1a1b26;
    border: none;
}

.btn-secondary {
    background-color: #24283b;
    color: #c0caf5;
    border: 1px solid #414868;
}

.btn-warning {
    background-color: rgba(255, 158, 100, 0.25);
    color: #ff9e64;
    border: 1px solid #ff9e64;
}

.btn-success {
    background-color: rgba(158, 206, 106, 0.25);
    color: #9ece6a;
    border: 1px solid #9ece6a;
}

.btn-fix {
    background-color: #bb9af7;
    color: #1a1b26;
    font-weight: 700;
}

.track-row {
    background-color: #161722;
    border: 1px solid #24283b;
    border-radius: 8px;
    padding: 6px 10px;
    margin-bottom: 2px;
}

.track-row:hover {
    background-color: #1e2030;
    border-color: #7aa2f7;
}

.track-row-active {
    background-color: rgba(122, 162, 247, 0.15);
    border: 1px solid #7aa2f7;
}

.player-bar {
    background-color: #161722;
    border: 1px solid #292e42;
    border-radius: 10px;
    padding: 10px 14px;
    margin-top: 6px;
}

.status-log {
    background-color: #12131a;
    border-radius: 8px;
    padding: 8px;
    font-family: monospace;
    font-size: 8.5pt;
    color: #9ece6a;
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
                aiff_files = sorted(glob.glob(os.path.join(vol, "*.aiff")) + glob.glob(os.path.join(vol, "*.cda")))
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

    # Windows CD-DA inspection
    if CURRENT_OS == "Windows":
        try:
            drive = device if device else "D:\\"
            cda_files = sorted(glob.glob(os.path.join(drive, "*.cda")))
            for idx, cda in enumerate(cda_files, start=1):
                tracks.append({
                    'track': idx,
                    'title': f"Track {idx:02d}",
                    'file_path': cda,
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

            for i in range(len(raw_offsets) - 1):
                trk_num, start_f, is_data = raw_offsets[i]
                _, next_f, _ = raw_offsets[i+1]
                dur_f = max(0, next_f - start_f)
                tracks.append({
                    'track': trk_num,
                    'title': f"Track {trk_num:02d}",
                    'start': frames_to_str(start_f),
                    'duration': frames_to_str(dur_f),
                    'duration_sec': dur_f // 75,
                    'is_data': is_data
                })
            return tracks, frames_to_str(total_frames)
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

        for dev in candidates:
            real_dev = os.path.realpath(dev)
            base_name = os.path.basename(real_dev)
            syspath = f"/sys/class/block/{base_name}"
            vendor, model = "Generic", "Optical Drive"
            if os.path.exists(syspath):
                v_path = f"{syspath}/device/vendor"
                m_path = f"{syspath}/device/model"
                if os.path.exists(v_path):
                    try:
                        vendor = open(v_path).read().strip()
                    except Exception:
                        pass
                if os.path.exists(m_path):
                    try:
                        model = open(m_path).read().strip()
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
    def eject(device_path):
        if CURRENT_OS == "Linux":
            if device_path:
                subprocess.run(["eject", device_path], capture_output=True)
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

    @staticmethod
    def close_tray(device_path):
        if CURRENT_OS == "Linux":
            if device_path:
                subprocess.run(["eject", "-t", device_path], capture_output=True)
            else:
                subprocess.run(["eject", "-t"], capture_output=True)
        elif CURRENT_OS == "Windows":
            try:
                import ctypes
                ctypes.windll.winmm.mciSendStringW("set cdaudio door closed", None, 0, None)
            except Exception:
                pass
        elif CURRENT_OS == "Darwin":
            subprocess.run(["drutil", "tray", "close"], capture_output=True)


# ==============================================================================
# Eye-Candy Visualizer Widget (Cairo Canvas)
# ==============================================================================

class EyeCandyVisualizer(Gtk.DrawingArea):
    """Animated canvas displaying a rotating holographic CD & neon equalizer spectrum."""

    def __init__(self):
        super().__init__()
        self.set_content_width(700)
        self.set_content_height(140)
        self.set_draw_func(self._on_draw)

        self.disc_angle = 0.0
        self.is_playing = False
        self.num_bars = 28
        self.bar_heights = [4.0] * self.num_bars
        self.peak_caps = [4.0] * self.num_bars

        GLib.timeout_add(33, self._on_anim_frame)

    def set_playing(self, playing):
        self.is_playing = playing

    def _on_anim_frame(self):
        try:
            if self.is_playing:
                self.disc_angle = (self.disc_angle + 0.04) % (2 * math.pi)

                t = time.time()
                for i in range(self.num_bars):
                    h1 = math.sin(t * 7.5 + i * 0.45) * 35.0
                    h2 = math.cos(t * 11.2 - i * 0.3) * 25.0
                    h3 = math.sin(t * 3.1 + i * 0.8) * 20.0
                    target = max(6.0, 38.0 + h1 + h2 + h3 + random.uniform(-4, 4))
                    target = min(target, 100.0)

                    self.bar_heights[i] += (target - self.bar_heights[i]) * 0.35

                    if self.bar_heights[i] > self.peak_caps[i]:
                        self.peak_caps[i] = self.bar_heights[i]
                    else:
                        self.peak_caps[i] = max(4.0, self.peak_caps[i] - 1.8)
            else:
                self.disc_angle = (self.disc_angle + 0.005) % (2 * math.pi)
                for i in range(self.num_bars):
                    self.bar_heights[i] = max(4.0, self.bar_heights[i] * 0.85)
                    self.peak_caps[i] = max(4.0, self.peak_caps[i] - 2.5)

            self.queue_draw()
        except Exception:
            pass
        return True

    def _on_draw(self, area, cr, width, height):
        # 1. Dark Neon Background Canvas
        cr.set_source_rgb(0.08, 0.09, 0.13)
        cr.paint()

        # 2. Spinning Holographic Compact Disc (Left)
        cd_cx = 85
        cd_cy = height / 2
        cd_r = min(height / 2 - 8, 60)

        cr.save()
        cr.translate(cd_cx, cd_cy)
        cr.rotate(self.disc_angle)

        # Outer metallic rim
        cr.set_source_rgb(0.24, 0.27, 0.38)
        cr.arc(0, 0, cd_r, 0, 2 * math.pi)
        cr.fill()

        # Holographic iridescent track layer
        pat_irid = cairo.RadialGradient(0, 0, cd_r * 0.3, 0, 0, cd_r)
        pat_irid.add_color_stop_rgb(0.0, 0.16, 0.18, 0.28)
        pat_irid.add_color_stop_rgb(0.4, 0.25, 0.45, 0.65)
        pat_irid.add_color_stop_rgb(0.7, 0.50, 0.30, 0.65)
        pat_irid.add_color_stop_rgb(1.0, 0.20, 0.22, 0.35)
        cr.set_source(pat_irid)
        cr.arc(0, 0, cd_r * 0.94, 0, 2 * math.pi)
        cr.fill()

        # Grooves / Data Tracks
        for r_ratio in [0.85, 0.72, 0.58]:
            cr.set_source_rgba(0.5, 0.6, 0.9, 0.2)
            cr.set_line_width(1.0)
            cr.arc(0, 0, cd_r * r_ratio, 0, 2 * math.pi)
            cr.stroke()

        # Holographic Refraction Beams (4 spinning rays)
        for rot in [0, math.pi / 2, math.pi, 3 * math.pi / 2]:
            cr.save()
            cr.rotate(rot)
            beam_pat = cairo.LinearGradient(0, 0, cd_r * 0.9, 0)
            beam_pat.add_color_stop_rgba(0.0, 0.48, 0.75, 1.0, 0.0)
            beam_pat.add_color_stop_rgba(0.5, 0.73, 0.60, 0.97, 0.35)
            beam_pat.add_color_stop_rgba(1.0, 0.97, 0.46, 0.55, 0.0)
            cr.set_source(beam_pat)
            cr.rectangle(0, -6, cd_r * 0.9, 12)
            cr.fill()
            cr.restore()

        # Inner clear plastic ring
        cr.set_source_rgb(0.12, 0.14, 0.20)
        cr.arc(0, 0, cd_r * 0.38, 0, 2 * math.pi)
        cr.fill()

        # Center disc label
        cr.set_source_rgb(0.48, 0.64, 0.97)
        cr.arc(0, 0, cd_r * 0.28, 0, 2 * math.pi)
        cr.fill()

        # Spindle hole
        cr.set_source_rgb(0.08, 0.09, 0.13)
        cr.arc(0, 0, cd_r * 0.12, 0, 2 * math.pi)
        cr.fill()

        cr.restore()

        # 3. Neon Audio Spectrum Equalizer (Right)
        start_x = 175
        avail_w = width - start_x - 18
        bar_w = max(4.0, (avail_w / self.num_bars) - 5)
        base_y = height - 16

        for i in range(self.num_bars):
            bx = start_x + i * (bar_w + 5)
            bh = self.bar_heights[i]
            by = base_y - bh

            grad = cairo.LinearGradient(bx, base_y, bx, by)
            grad.add_color_stop_rgb(0.0, 0.25, 0.65, 0.97)   # Electric Cyan
            grad.add_color_stop_rgb(0.55, 0.73, 0.60, 0.97)  # Neon Purple
            grad.add_color_stop_rgb(1.0, 0.97, 0.46, 0.55)   # Hot Pink

            cr.set_source(grad)
            cr.rectangle(bx, by, bar_w, bh)
            cr.fill()

            peak_y = base_y - self.peak_caps[i]
            cr.set_source_rgba(0.97, 0.98, 1.0, 0.9)
            cr.rectangle(bx, peak_y - 3, bar_w, 2.5)
            cr.fill()


# ==============================================================================
# Main Application Window
# ==============================================================================

class CDDriveManagerWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="OptiWave - Optical Disc & Music Player")
        self.set_default_size(760, 880)

        self.device = "/dev/sr0" if CURRENT_OS == "Linux" else None
        self.current_mountpoint = None

        # Playback Engine State
        self.mpv_process = None
        self.is_playing = False
        self.is_paused = False
        self.user_stopped = False
        self.current_track_idx = None
        self.tracks = []
        self.total_disc_time = "00:00"

        # Concurrency & Non-Blocking Poller State
        self._poll_in_progress = False
        self._last_drive_code = None
        self._current_source = "cd"  # "cd" or "folder"
        self._cached_cd_tracks = []
        self._cached_cd_total_time = "00:00"
        self._play_generation = 0

        self._build_ui()
        self._load_css()

        # Non-blocking periodic hardware polling every 2.5s
        GLib.timeout_add(2500, self._periodic_poll)
        self.refresh_all()

    def _load_css(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS_DATA.encode('utf-8'))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _build_ui(self):
        header = Gtk.HeaderBar()
        self.set_titlebar(header)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        t_main = Gtk.Label(label="OptiWave")
        t_main.add_css_class("title-medium")
        title_box.append(t_main)
        header.set_title_widget(title_box)

        btn_open_folder = Gtk.Button(label="📁 Open Folder")
        btn_open_folder.add_css_class("action-btn")
        btn_open_folder.add_css_class("btn-secondary")
        btn_open_folder.connect("clicked", self._on_pick_local_folder)
        header.pack_start(btn_open_folder)

        btn_refresh = Gtk.Button(label="⟳ Refresh")
        btn_refresh.add_css_class("action-btn")
        btn_refresh.add_css_class("btn-secondary")
        btn_refresh.connect("clicked", lambda b: self.refresh_all())
        header.pack_end(btn_refresh)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_child(scroller)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        main_box.set_margin_top(10)
        main_box.set_margin_bottom(12)
        main_box.set_margin_start(14)
        main_box.set_margin_end(14)
        scroller.set_child(main_box)

        # 1. 🌟 EYE-CANDY VISUALIZER CARD (Embedded Spectrum & Spinning Disc)
        vis_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        vis_box.add_css_class("visualizer-card")
        main_box.append(vis_box)

        self.visualizer = EyeCandyVisualizer()
        vis_box.append(self.visualizer)

        # 2. Drive & Disc Status Card
        disc_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        disc_card.add_css_class("card")
        main_box.append(disc_card)

        disc_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        disc_card.append(disc_header)

        disc_title = Gtk.Label(label="Optical Drive & Media")
        disc_title.add_css_class("title-medium")
        disc_header.append(disc_title)

        self.lbl_disc_badge = Gtk.Label(label="Checking...")
        self.lbl_disc_badge.add_css_class("badge")
        self.lbl_disc_badge.add_css_class("badge-gray")
        disc_header.append(self.lbl_disc_badge)

        self.lbl_disc_info = Gtk.Label()
        self.lbl_disc_info.set_xalign(0)
        self.lbl_disc_info.set_wrap(True)
        disc_card.append(self.lbl_disc_info)

        drive_btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        drive_btn_box.set_homogeneous(True)
        disc_card.append(drive_btn_box)

        self.btn_open_mount = Gtk.Button(label="📁 Mount & Open")
        self.btn_open_mount.add_css_class("action-btn")
        self.btn_open_mount.add_css_class("btn-primary")
        self.btn_open_mount.connect("clicked", self._on_open_or_mount_clicked)
        drive_btn_box.append(self.btn_open_mount)

        self.btn_eject = Gtk.Button(label="⏏ Eject Tray")
        self.btn_eject.add_css_class("action-btn")
        self.btn_eject.add_css_class("btn-warning")
        self.btn_eject.connect("clicked", self._on_eject_clicked)
        drive_btn_box.append(self.btn_eject)

        self.btn_close_tray = Gtk.Button(label="⤓ Close Tray")
        self.btn_close_tray.add_css_class("action-btn")
        self.btn_close_tray.add_css_class("btn-secondary")
        self.btn_close_tray.connect("clicked", self._on_close_tray_clicked)
        drive_btn_box.append(self.btn_close_tray)

        self.btn_backup_iso = Gtk.Button(label="💾 Backup ISO")
        self.btn_backup_iso.add_css_class("action-btn")
        self.btn_backup_iso.add_css_class("btn-secondary")
        self.btn_backup_iso.connect("clicked", self._on_backup_iso_clicked)
        drive_btn_box.append(self.btn_backup_iso)

        # 3. 🎵 IN-APP MUSIC BROWSER CARD
        self.music_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.music_card.add_css_class("card")
        main_box.append(self.music_card)

        music_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.music_card.append(music_header)

        music_title = Gtk.Label(label="🎵 Music Tracks")
        music_title.add_css_class("title-large")
        music_header.append(music_title)

        self.lbl_music_summary = Gtk.Label(label="No tracks loaded")
        self.lbl_music_summary.add_css_class("badge")
        self.lbl_music_summary.add_css_class("badge-blue")
        music_header.append(self.lbl_music_summary)

        album_actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.music_card.append(album_actions_box)

        self.btn_play_album = Gtk.Button(label="▶ Play Entire Album")
        self.btn_play_album.add_css_class("action-btn")
        self.btn_play_album.add_css_class("btn-success")
        self.btn_play_album.connect("clicked", lambda b: self.play_track(1))
        album_actions_box.append(self.btn_play_album)

        self.btn_open_ext_mpv = Gtk.Button(label="📺 Open External Window")
        self.btn_open_ext_mpv.add_css_class("action-btn")
        self.btn_open_ext_mpv.add_css_class("btn-primary")
        self.btn_open_ext_mpv.connect("clicked", lambda b: self.launch_external_mpv())
        album_actions_box.append(self.btn_open_ext_mpv)

        self.btn_rip_all = Gtk.Button(label="⬇ Rip All Tracks")
        self.btn_rip_all.add_css_class("action-btn")
        self.btn_rip_all.add_css_class("btn-secondary")
        self.btn_rip_all.connect("clicked", self._on_rip_all_clicked)
        album_actions_box.append(self.btn_rip_all)

        # Interactive Track List Box
        self.track_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.music_card.append(self.track_list_box)

        # Player Controls Bar
        self.player_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.player_bar.add_css_class("player-bar")
        self.music_card.append(self.player_bar)

        self.lbl_now_playing = Gtk.Label()
        self.lbl_now_playing.set_xalign(0)
        self.lbl_now_playing.set_markup("<b>Now Playing:</b> <span color='#7982a9'>Stopped</span>")
        self.player_bar.append(self.lbl_now_playing)

        player_ctrls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.player_bar.append(player_ctrls)

        self.btn_prev = Gtk.Button(label="⏮ Previous")
        self.btn_prev.add_css_class("action-btn")
        self.btn_prev.add_css_class("btn-secondary")
        self.btn_prev.connect("clicked", lambda b: self.play_prev_track())
        player_ctrls.append(self.btn_prev)

        self.btn_play_pause = Gtk.Button(label="▶ Play")
        self.btn_play_pause.add_css_class("action-btn")
        self.btn_play_pause.add_css_class("btn-primary")
        self.btn_play_pause.connect("clicked", lambda b: self.toggle_pause())
        player_ctrls.append(self.btn_play_pause)

        self.btn_stop = Gtk.Button(label="⏹ Stop")
        self.btn_stop.add_css_class("action-btn")
        self.btn_stop.add_css_class("btn-warning")
        self.btn_stop.connect("clicked", lambda b: self.stop_playback())
        player_ctrls.append(self.btn_stop)

        self.btn_next = Gtk.Button(label="⏭ Next")
        self.btn_next.add_css_class("action-btn")
        self.btn_next.add_css_class("btn-secondary")
        self.btn_next.connect("clicked", lambda b: self.play_next_track())
        player_ctrls.append(self.btn_next)

        # 4. Diagnostics Card (Linux specific)
        if CURRENT_OS == "Linux":
            diag_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            diag_card.add_css_class("card")
            main_box.append(diag_card)

            diag_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            diag_card.append(diag_header)

            diag_title = Gtk.Label(label="CachyOS System Diagnostics")
            diag_title.add_css_class("title-medium")
            diag_header.append(diag_title)

            self.lbl_diag_badge = Gtk.Label(label="Checking...")
            self.lbl_diag_badge.add_css_class("badge")
            self.lbl_diag_badge.add_css_class("badge-blue")
            diag_header.append(self.lbl_diag_badge)

            self.lbl_diag_details = Gtk.Label()
            self.lbl_diag_details.set_xalign(0)
            diag_card.append(self.lbl_diag_details)

            self.btn_apply_fix = Gtk.Button(label="⚡ Apply Optical Drive System Fixes")
            self.btn_apply_fix.add_css_class("action-btn")
            self.btn_apply_fix.add_css_class("btn-fix")
            self.btn_apply_fix.connect("clicked", self._on_apply_fixes_clicked)
            diag_card.append(self.btn_apply_fix)

        # 5. Activity Log
        log_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        log_card.add_css_class("card")
        main_box.append(log_card)

        log_title = Gtk.Label(label="Live Activity Log")
        log_title.add_css_class("subtitle")
        log_title.set_xalign(0)
        log_card.append(log_title)

        self.lbl_log = Gtk.Label(label=f"Application ready on {CURRENT_OS}.")
        self.lbl_log.add_css_class("status-log")
        self.lbl_log.set_xalign(0)
        self.lbl_log.set_wrap(True)
        log_card.append(self.lbl_log)

    def log(self, text):
        """Thread-safe UI logging."""
        timestamp = time.strftime("%H:%M:%S")
        msg = f"[{timestamp}] {text}"
        GLib.idle_add(self._apply_log_ui, msg)

    def _apply_log_ui(self, msg):
        self.lbl_log.set_text(msg)
        return False

    def _periodic_poll(self):
        """Timer callback running on UI thread - delegates hardware IO to async worker."""
        if self._poll_in_progress:
            return True

        # Avoid interrupting CDDA laser playback with status ioctls
        if self.is_playing and self._current_source == "cd":
            return True

        self._poll_in_progress = True
        threading.Thread(target=self._async_poll_worker, kwargs={'force_refresh': False}, daemon=True).start()
        return True


    def detect_hardware(self):
        devs = OpticalHardware.detect_devices()
        self._on_devices_detected(devs)

    def poll_drive_status(self):
        self._async_poll_worker(force_refresh=True)

    def check_diagnostics(self):
        self._async_check_diagnostics()

    def refresh_all(self):
        """Initiates a full asynchronous hardware scan and diagnostics check."""
        self._current_source = "cd"
        self.lbl_disc_badge.set_text("Scanning...")
        self._set_badge_class(self.lbl_disc_badge, "badge-blue")

        def bg_refresh():
            devs = OpticalHardware.detect_devices()
            GLib.idle_add(self._on_devices_detected, devs)
            self._async_poll_worker(force_refresh=True)
            if CURRENT_OS == "Linux":
                self._async_check_diagnostics()

        threading.Thread(target=bg_refresh, daemon=True).start()

    def _on_devices_detected(self, devs):
        if not devs:
            self.device = None
            self.lbl_disc_badge.set_text("No Drive Found")
            self._set_badge_class(self.lbl_disc_badge, "badge-red")
            self.lbl_disc_info.set_markup(
                f"<span color='#f7768e'>No optical drive detected on this {CURRENT_OS} system.</span>\n"
                "You can still use <b>'📁 Open Folder'</b> to browse and play music files!"
            )
            return False

        self.device = devs[0]["path"]
        label = devs[0]["label"]
        self.lbl_disc_info.set_markup(f"<b>Device:</b> {label} | <b>Platform:</b> {CURRENT_OS}")
        return False

    def _async_poll_worker(self, force_refresh=False):
        """Background thread worker for drive status, mountpoints, and TOC reading."""
        try:
            device = self.device
            if not device and CURRENT_OS == "Linux":
                devs = OpticalHardware.detect_devices()
                if devs:
                    device = devs[0]["path"]

            if not device:
                GLib.idle_add(self._apply_poll_results, None, 0, None, [], "00:00")
                return

            drive_code = 0
            mountpoint = None

            if CURRENT_OS == "Linux" and HAS_FCNTL and os.path.exists(device):
                fd = None
                try:
                    fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
                    try:
                        drive_code = fcntl.ioctl(fd, CDROM_DRIVE_STATUS, 0x7fffffff)
                    except Exception:
                        drive_code = 4  # Fallback: assume ready if open succeeded
                except Exception:
                    drive_code = 0
                finally:
                    if fd is not None:
                        try:
                            os.close(fd)
                        except Exception:
                            pass
                mountpoint = self._get_linux_mountpoint_for(device)
            elif CURRENT_OS == "Windows":
                drive_code = 4 if device and os.path.exists(device) else 1
            elif CURRENT_OS == "Darwin":
                drive_code = 4
            else:
                drive_code = 0

            tracks = self._cached_cd_tracks
            total_time = self._cached_cd_total_time

            if drive_code == 4:
                # Re-read TOC only when needed or forced
                if not tracks or force_refresh or self._last_drive_code in (1, 2):
                    t_tracks, t_time = read_audio_cd_toc(device)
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
            elif drive_code in (1, 2):
                self._cached_cd_tracks = []
                self._cached_cd_total_time = "00:00"
                tracks = []
                total_time = "00:00"

            self._last_drive_code = drive_code
            GLib.idle_add(self._apply_poll_results, device, drive_code, mountpoint, tracks, total_time)
        except Exception:
            pass
        finally:
            self._poll_in_progress = False

    def _apply_poll_results(self, device, drive_code, mountpoint, tracks, total_time):
        """Safely updates UI on the GTK main thread from background poll worker."""
        if device:
            self.device = device
        self.current_mountpoint = mountpoint

        status_text, badge_class = DRIVE_STATUS_MAP.get(drive_code, ("Unknown", "badge-gray"))
        self.lbl_disc_badge.set_text(status_text)
        self._set_badge_class(self.lbl_disc_badge, badge_class)

        if drive_code == 2:  # Tray Open
            self.lbl_disc_info.set_markup("<b>Drive Tray is Open.</b> Insert a disc and click 'Close Tray'.")
            self.btn_open_mount.set_sensitive(False)
            self.btn_backup_iso.set_sensitive(False)
            if self._current_source == "cd":
                self._clear_music_browser("Tray open - Insert a disc")
        elif drive_code == 1:  # No Disc
            self.lbl_disc_info.set_markup("<b>Drive is Empty.</b> Insert an Audio CD or Data disc to listen.")
            self.btn_open_mount.set_sensitive(False)
            self.btn_backup_iso.set_sensitive(False)
            if self._current_source == "cd":
                self._clear_music_browser("Drive is empty")
        elif drive_code == 4:  # Disc Detected
            self.btn_backup_iso.set_sensitive(True)

            if tracks:
                self.lbl_disc_info.set_markup(
                    f"<b>Disc:</b> <span color='#7aa2f7'>Audio CD (CD-DA)</span> | "
                    f"<span color='#9ece6a'><b>{len(tracks)} Tracks ({total_time})</b></span>"
                )
                self.btn_open_mount.set_sensitive(False)
                if self._current_source == "cd":
                    self._load_audio_cd_tracks(tracks, total_time)
            else:
                if self.current_mountpoint:
                    self.lbl_disc_info.set_markup(f"<b>Disc:</b> Data Disc | Mounted at <tt>{self.current_mountpoint}</tt>")
                    self.btn_open_mount.set_label("📂 Browse Files")
                    self.btn_open_mount.set_sensitive(True)
                    if self._current_source == "cd":
                        self._scan_data_cd_music(self.current_mountpoint)
                else:
                    self.lbl_disc_info.set_markup("<b>Disc:</b> Data Disc | Ready to mount")
                    self.btn_open_mount.set_label("📁 Mount Disc")
                    self.btn_open_mount.set_sensitive(True)

        return False

    def _get_linux_mountpoint_for(self, device):
        if not device:
            return None
        try:
            with open("/proc/mounts", "r") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and (parts[0] == device or parts[0] == "/dev/cdrom" or parts[0] == "/dev/sr0"):
                        return parts[1]
        except Exception:
            pass
        return None

    def _get_linux_mountpoint(self):
        return self._get_linux_mountpoint_for(self.device)

    # ---------------- Music Browser Implementation ----------------

    def _clear_music_browser(self, message):
        self.tracks = []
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

        lbl = Gtk.Label(label=f"<i>{message}</i>")
        lbl.set_use_markup(True)
        lbl.set_margin_top(14)
        lbl.set_margin_bottom(14)
        self.track_list_box.append(lbl)

    def _load_audio_cd_tracks(self, tracks, total_time):
        if not tracks:
            self._clear_music_browser("Reading Audio CD tracks...")
            return

        if len(self.tracks) == len(tracks) and self.total_disc_time == total_time:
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

    def _scan_data_cd_music(self, folder_dir):
        """Asynchronously scans local directories without blocking the UI."""
        self._current_source = "folder"
        self.lbl_music_summary.set_text("Scanning folder...")
        self._set_badge_class(self.lbl_music_summary, "badge-blue")

        def scan_task():
            audio_exts = (".mp3", ".flac", ".wav", ".ogg", ".opus", ".m4a", ".aac", ".wma")
            found_files = []
            try:
                for root, dirs, files in os.walk(folder_dir):
                    for f in files:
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
                GLib.idle_add(self._clear_music_browser, "No audio files found in folder")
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

            GLib.idle_add(self._apply_scanned_tracks, scanned_tracks, folder_dir)

        threading.Thread(target=scan_task, daemon=True).start()

    def _apply_scanned_tracks(self, tracks, folder_dir):
        self.tracks = tracks
        self.lbl_music_summary.set_text(f"{len(tracks)} Audio Files")
        self._set_badge_class(self.lbl_music_summary, "badge-blue")
        self.btn_play_album.set_sensitive(True)
        self.btn_open_ext_mpv.set_sensitive(True)
        self.btn_rip_all.set_sensitive(False)
        self._populate_track_list()
        self.log(f"Loaded {len(tracks)} tracks from {os.path.basename(folder_dir)}.")
        return False

    def _populate_track_list(self):
        while True:
            child = self.track_list_box.get_first_child()
            if not child:
                break
            self.track_list_box.remove(child)

        for track_info in self.tracks:
            trk_num = track_info['track']
            title = track_info['title']
            dur = track_info.get('duration', '00:00')

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("track-row")
            if trk_num == self.current_track_idx and self.is_playing:
                row.add_css_class("track-row-active")

            num_badge = Gtk.Label(label=f"#{trk_num:02d}")
            num_badge.add_css_class("badge")
            num_badge.add_css_class("badge-blue")
            row.append(num_badge)

            title_lbl = Gtk.Label(label=f"<b>{title}</b>")
            title_lbl.set_use_markup(True)
            title_lbl.set_hexpand(True)
            title_lbl.set_xalign(0)
            row.append(title_lbl)

            dur_lbl = Gtk.Label(label=f"<tt>{dur}</tt>")
            dur_lbl.set_use_markup(True)
            dur_lbl.set_margin_end(10)
            row.append(dur_lbl)

            btn_play = Gtk.Button(label="▶ Play")
            btn_play.add_css_class("action-btn")
            btn_play.add_css_class("btn-success")
            btn_play.connect("clicked", lambda b, num=trk_num: self.play_track(num))
            row.append(btn_play)

            if not track_info.get('is_data_file') and CURRENT_OS == "Linux":
                btn_rip = Gtk.Button(label="⬇ Rip")
                btn_rip.add_css_class("action-btn")
                btn_rip.add_css_class("btn-secondary")
                btn_rip.connect("clicked", lambda b, num=trk_num: self.rip_single_track(num))
                row.append(btn_rip)

            self.track_list_box.append(row)

    # ---------------- Music Playback Controls ----------------

    def play_track(self, track_num):
        if not self.tracks:
            self.log("No tracks available to play.")
            return

        track_info = next((t for t in self.tracks if t['track'] == track_num), None)
        if not track_info:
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

        self.log(f"Playing #{track_num:02d} - {title} ({dur})...")
        self.lbl_now_playing.set_markup(
            f"<b>Now Playing:</b> <span color='#7aa2f7'><b>#{track_num:02d} - {title}</b> ({dur})</span>"
        )
        self.btn_play_pause.set_label("⏸ Pause")
        self.visualizer.set_playing(True)

        if CURRENT_OS != "Windows" and os.path.exists(IPC_SOCK_PATH):
            try:
                os.remove(IPC_SOCK_PATH)
            except Exception:
                pass

        def run_player(my_gen, my_track_info):
            env = os.environ.copy()
            ao_args = get_mpv_ao_args()

            if my_track_info.get('is_data_file') or my_track_info.get('file_path', '').endswith(('.aiff', '.cda')):
                target = my_track_info.get('file_path') or my_track_info.get('title')
                cmd = [
                    "mpv",
                    "--no-terminal",
                    "--no-video"
                ] + ao_args + [
                    f"--input-ipc-server={IPC_SOCK_PATH}",
                    target
                ]
            else:
                dev_arg = format_cdda_device(self.device)
                cmd = [
                    "mpv",
                    "--no-terminal",
                    "--no-video"
                ] + ao_args + [
                    f"--input-ipc-server={IPC_SOCK_PATH}",
                    f"--cdda-device={dev_arg}",
                    f"--cdda-span-a={track_num}",
                    "cdda://"
                ]

            start_t = time.time()
            proc = None
            try:
                proc = subprocess.Popen(cmd, env=env)
                if self._play_generation == my_gen:
                    self.mpv_process = proc
                proc.wait()
            except Exception as e:
                if self._play_generation == my_gen:
                    GLib.idle_add(self.log, f"Player error: {e}")

            if self._play_generation != my_gen:
                return  # Obsolete thread from a skipped track

            elapsed = time.time() - start_t
            returncode = proc.returncode if proc else 0

            if not self.user_stopped and self._play_generation == my_gen:
                if elapsed > 2.0 and returncode == 0:
                    GLib.idle_add(self._on_track_finished)
                elif elapsed <= 1.0:
                    GLib.idle_add(self.log, f"Playback ended (exit code {returncode}).")
                    GLib.idle_add(self.visualizer.set_playing, False)

        threading.Thread(target=run_player, args=(current_gen, track_info), daemon=True).start()

    def launch_external_mpv(self):
        if not self.tracks:
            return
        track_num = self.current_track_idx if self.current_track_idx else 1
        track_info = next((t for t in self.tracks if t['track'] == track_num), self.tracks[0])
        self.stop_playback(silent=True)
        title = track_info['title']
        self.log(f"Launching external MPV window: {title}...")

        ao_args = get_mpv_ao_args()
        if track_info.get('is_data_file') or track_info.get('file_path', '').endswith(('.aiff', '.cda')):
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
                f"--cdda-span-a={track_num}",
                f"--title=OptiWave Player - Track {track_num:02d}",
                "cdda://"
            ]
        subprocess.Popen(cmd, env=os.environ.copy())

    def _on_track_finished(self):
        if self.is_playing and self.current_track_idx is not None and not self.user_stopped:
            next_idx = self.current_track_idx + 1
            if next_idx <= len(self.tracks):
                self.play_track(next_idx)
            else:
                self.stop_playback(silent=True)
                self.log("Reached end of album.")

    def play_next_track(self):
        if self.current_track_idx is not None:
            next_idx = self.current_track_idx + 1
            if next_idx <= len(self.tracks):
                self.play_track(next_idx)
            else:
                self.play_track(1)

    def play_prev_track(self):
        if self.current_track_idx is not None:
            prev_idx = self.current_track_idx - 1
            if prev_idx >= 1:
                self.play_track(prev_idx)
            else:
                self.play_track(len(self.tracks))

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
            if not os.path.exists(IPC_SOCK_PATH):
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
        if not self.mpv_process or self.mpv_process.poll() is not None:
            if self.tracks:
                self.play_track(self.current_track_idx or 1)
            return

        res = self._send_ipc(["cycle", "pause"])
        if res:
            if self.is_paused:
                self.is_paused = False
                self.btn_play_pause.set_label("⏸ Pause")
                self.visualizer.set_playing(True)
                self.log("Playback resumed.")
            else:
                self.is_paused = True
                self.btn_play_pause.set_label("▶ Resume")
                self.visualizer.set_playing(False)
                self.log("Playback paused.")
        else:
            self.play_track(self.current_track_idx or 1)

    def stop_playback(self, silent=False):
        """Stops playback and safely schedules UI updates."""
        self._play_generation += 1
        self.user_stopped = True
        self.is_playing = False
        self.is_paused = False

        self._send_ipc(["quit"])

        proc = self.mpv_process
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=0.1)
            except Exception:
                pass
            self.mpv_process = None

        if CURRENT_OS != "Windows" and os.path.exists(IPC_SOCK_PATH):
            try:
                os.remove(IPC_SOCK_PATH)
            except Exception:
                pass

        if not silent:
            GLib.idle_add(self._apply_playback_stopped_ui)

    def _apply_playback_stopped_ui(self):
        self.btn_play_pause.set_label("▶ Play")
        self.lbl_now_playing.set_markup("<b>Now Playing:</b> <span color='#7982a9'>Stopped</span>")
        self.visualizer.set_playing(False)
        self.log("Playback stopped.")
        return False

    # ---------------- Ripping Handlers ----------------

    def rip_single_track(self, track_num):
        def task():
            dest_dir = os.path.expanduser("~/Downloads/Audio_CD_Tracks")
            os.makedirs(dest_dir, exist_ok=True)
            out_file = os.path.join(dest_dir, f"track_{track_num:02d}.wav")
            self.log(f"Ripping Track #{track_num:02d} to WAV via cdparanoia...")

            cmd = ["cdparanoia", "-d", self.device, str(track_num), out_file]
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
        def task():
            dest_dir = os.path.expanduser("~/Downloads/Audio_CD_Album")
            os.makedirs(dest_dir, exist_ok=True)
            self.log(f"Ripping full CD to {dest_dir}...")

            cmd = ["cdparanoia", "-B", "-d", self.device]
            try:
                subprocess.run(cmd, cwd=dest_dir)
                self.log("Album extraction complete! Files saved in ~/Downloads/Audio_CD_Album")
            except Exception as e:
                self.log(f"Extraction error: {e}")

        threading.Thread(target=task, daemon=True).start()

    # ---------------- Hardware Tray Controls ----------------

    def _on_open_or_mount_clicked(self, btn):
        def task():
            if self.current_mountpoint:
                self.log(f"Opening file manager at {self.current_mountpoint}...")
                open_file_manager(self.current_mountpoint)
            elif CURRENT_OS == "Linux":
                self.log(f"Mounting {self.device} via udisksctl...")
                try:
                    res = subprocess.run(["udisksctl", "mount", "-b", self.device], capture_output=True, text=True)
                    if res.returncode == 0:
                        self.log(f"Mounted successfully: {res.stdout.strip()}")
                        time.sleep(0.5)
                        mp = self._get_linux_mountpoint()
                        if mp:
                            open_file_manager(mp)
                    else:
                        self.log(f"Mount failed: {res.stderr.strip()}")
                except Exception as e:
                    self.log(f"Mount error: {e}")
            GLib.idle_add(self.refresh_all)

        threading.Thread(target=task, daemon=True).start()

    def _on_eject_clicked(self, btn):
        def task():
            self.stop_playback(silent=True)
            self.log("Ejecting drive tray...")
            if CURRENT_OS == "Linux" and self.current_mountpoint:
                subprocess.run(["udisksctl", "unmount", "-b", self.device], capture_output=True)

            OpticalHardware.eject(self.device)
            self.log("Tray eject command issued.")
            GLib.idle_add(self.refresh_all)

        threading.Thread(target=task, daemon=True).start()

    def _on_close_tray_clicked(self, btn):
        def task():
            self.log("Closing tray...")
            OpticalHardware.close_tray(self.device)
            time.sleep(1.2)
            GLib.idle_add(self.refresh_all)

        threading.Thread(target=task, daemon=True).start()

    def _on_backup_iso_clicked(self, btn):
        def task():
            if CURRENT_OS == "Windows":
                self.log("ISO raw disc imaging on Windows requires dedicated tools (e.g. ImgBurn).")
                return

            dest_dir = os.path.expanduser("~/Downloads")
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            iso_path = os.path.join(dest_dir, f"Disc_Backup_{timestamp}.iso")
            self.log(f"Creating ISO backup to {iso_path}...")

            try:
                cmd = ["dd", f"if={self.device}", f"of={iso_path}", "bs=2048", "status=progress"]
                proc = subprocess.Popen(cmd, stderr=subprocess.PIPE, text=True, bufsize=1)
                last_log = 0.0
                while True:
                    line = proc.stderr.readline()
                    if not line and proc.poll() is not None:
                        break
                    now = time.time()
                    if ("bytes" in line or "records" in line) and (now - last_log >= 1.0):
                        last_log = now
                        self.log(f"Backup progress: {line.strip()}")
                proc.wait()
                if proc.returncode == 0:
                    self.log(f"ISO backup created successfully at {iso_path}!")
                else:
                    self.log("Backup completed with errors.")
            except Exception as e:
                self.log(f"Backup failed: {e}")

        threading.Thread(target=task, daemon=True).start()

    # ---------------- System Diagnostics (Asynchronous) ----------------

    def _async_check_diagnostics(self):
        """Asynchronously checks CachyOS system configuration without blocking UI."""
        issues = []
        fixed = []

        try:
            user = os.environ.get("USER", "rambo999")
            groups_out = subprocess.check_output(["id", "-Gn", user], text=True)
            if "optical" in groups_out.split():
                fixed.append(f"User '{user}' is in 'optical' group")
            else:
                issues.append(f"User '{user}' is NOT in 'optical' group")
        except Exception:
            pass

        poll_path = "/sys/block/sr0/events_poll_msecs"
        if os.path.exists(poll_path):
            try:
                val = open(poll_path).read().strip()
                if val == "2000":
                    fixed.append("Kernel media polling active (2000ms)")
                elif val in ["0", "-1"]:
                    issues.append("Media change polling is inactive")
            except Exception:
                pass

        udev_rule = "/etc/udev/rules.d/60-cachyos-optical-drive.rules"
        if os.path.exists(udev_rule):
            fixed.append("CachyOS optical udev rule active")
        else:
            issues.append("Udev rule not installed yet")

        try:
            pac = subprocess.run(["pacman", "-Qi", "audiocd-kio"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if pac.returncode == 0:
                fixed.append("audiocd-kio installed (KDE Dolphin support)")
            else:
                issues.append("audiocd-kio missing (run system fix to install)")
        except Exception:
            pass

        GLib.idle_add(self._apply_diagnostics_ui, issues, fixed)

    def _apply_diagnostics_ui(self, issues, fixed):
        if not issues:
            self.lbl_diag_badge.set_text("System Optimized")
            self._set_badge_class(self.lbl_diag_badge, "badge-green")
            markup = "<span color='#9ece6a'><b>All CachyOS optical drive optimizations are in place!</b></span>\n"
            markup += "\n".join([f"✓ {item}" for item in fixed])
            self.btn_apply_fix.set_label("✓ System Configured (Re-run Anytime)")
        else:
            self.lbl_diag_badge.set_text(f"{len(issues)} Issues Found")
            self._set_badge_class(self.lbl_diag_badge, "badge-orange")
            markup = "<span color='#e0af68'><b>Recommended Fixes:</b></span>\n"
            markup += "\n".join([f"⚠ <span color='#ff757f'>{item}</span>" for item in issues])
            if fixed:
                markup += "\n\n<b>Already Configured:</b>\n" + "\n".join([f"✓ {item}" for item in fixed])
            self.btn_apply_fix.set_label("⚡ Click to Apply System Fixes (Root Required)")

        self.lbl_diag_details.set_markup(markup)
        return False

    def _set_badge_class(self, widget, new_class):
        for c in ["badge-green", "badge-yellow", "badge-orange", "badge-blue", "badge-gray", "badge-red"]:
            widget.remove_css_class(c)
        widget.add_css_class(new_class)

    def _on_apply_fixes_clicked(self, btn):
        def task():
            script_dir = os.path.dirname(os.path.abspath(__file__))
            fix_script = os.path.join(script_dir, "optiwave_setup.sh")

            self.log("Launching Optical Drive Fix Script in terminal...")
            if os.path.exists("/usr/bin/konsole"):
                subprocess.Popen(["konsole", "-e", "bash", fix_script])
            elif os.path.exists("/usr/bin/alacritty"):
                subprocess.Popen(["alacritty", "-e", "bash", fix_script])
            else:
                subprocess.Popen(["pkexec", "bash", fix_script])

            time.sleep(3)
            GLib.idle_add(self.refresh_all)

        threading.Thread(target=task, daemon=True).start()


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
            return run_web()
        except Exception as e:
            print(f"[!] Error launching web player: {e}")
            return 1

    app = CDManagerApp()
    return app.run(sys.argv)

if __name__ == "__main__":
    sys.exit(main())
