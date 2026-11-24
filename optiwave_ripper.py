#!/usr/bin/env python3
"""
OptiWave Audio CD Ripper
========================
Cross-platform Audio CD extraction utility for Linux, Windows, and macOS.
Extracts tracks from optical drives into lossless WAV or FLAC files.
"""

import os
import sys
import glob
import subprocess
import time
import platform
import re

CURRENT_OS = platform.system()

def get_default_optical_device():
    """Detects the primary optical drive across Linux, Windows, and macOS."""
    if CURRENT_OS == "Windows":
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
            out = subprocess.check_output(["drutil", "status"], text=True)
            m = re.search(r"Name:\s*(/dev/[a-zA-Z0-9]+)", out)
            if m:
                return m.group(1).replace("/dev/disk", "/dev/rdisk")
        except Exception:
            pass
        return "/dev/rdisk2"
    else:
        devs = sorted(glob.glob("/dev/sr*") + glob.glob("/dev/scd*"))
        return devs[0] if devs else "/dev/sr0"

def open_directory(path):
    """Cross-platform directory explorer opener."""
    try:
        if CURRENT_OS == "Windows":
            os.startfile(path)
        elif CURRENT_OS == "Darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass

def rip_audio_cd():
    dest_dir = os.path.expanduser("~/Downloads/Audio_CD_Tracks")
    os.makedirs(dest_dir, exist_ok=True)
    device = get_default_optical_device()

    print("=" * 60)
    print("           OptiWave Audio CD Ripper Tool")
    print(f"           Platform: {CURRENT_OS}")
    print("=" * 60)
    print(f"Reading from: {device}")
    print(f"Output directory: {dest_dir}")
    print()

    has_cdparanoia = False
    try:
        has_cdparanoia = (subprocess.run(["which", "cdparanoia"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0)
    except Exception:
        has_cdparanoia = False

    if has_cdparanoia and CURRENT_OS == "Linux":
        print("[*] Using cdparanoia for bit-perfect track extraction...")
        cmd = ["cdparanoia", "-B", "-d", device]
        subprocess.run(cmd, cwd=dest_dir)
        print(f"\n[✓] Tracks ripped to: {dest_dir}")
    else:
        print("[*] Using mpv stream extractor (cross-platform mode)...")
        timestamp = time.strftime('%Y%m%d_%H%M%S')
        out_wav = os.path.join(dest_dir, f"Full_Audio_CD_{timestamp}.wav")
        dev_arg = device.rstrip("\\/") if CURRENT_OS == "Windows" else device
        cmd = [
            "mpv",
            f"--cdda-device={dev_arg}",
            "cdda://",
            f"--ao=pcm:file={out_wav}",
            "--vo=null"
        ]
        print(f"Executing: {' '.join(cmd)}")
        try:
            subprocess.run(cmd)
            print(f"\n[✓] Finished extraction to: {out_wav}")
        except Exception as e:
            print(f"[!] Extraction error: {e}")

    print("\nExtraction complete! Opening folder...")
    open_directory(dest_dir)

if __name__ == "__main__":
    rip_audio_cd()
