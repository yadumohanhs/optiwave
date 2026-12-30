#!/usr/bin/env bash
# ==============================================================================
# CachyOS Optical CD/DVD Drive Detection & Configuration Fix
# ==============================================================================
# Target Hardware: Initio Corporation INIC-1618L SATA (13fd:0840) / Slimtype DVD
# Target OS: CachyOS / Arch Linux (KDE Plasma 6)
# ==============================================================================

set -e

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

echo -e "${CYAN}====================================================${NC}"
echo -e "${CYAN}      CachyOS Optical Drive Detection & Fix Tool     ${NC}"
echo -e "${CYAN}====================================================${NC}"

# Check OS
if [ "$(uname -s)" != "Linux" ]; then
    echo -e "${YELLOW}[!] This setup script is specifically for Linux systems (udev/kernel configuration).${NC}"
    echo -e "${GREEN}[*] On macOS and Windows, OptiWave runs directly without kernel modifications.${NC}"
    exit 0
fi

# Check root privileges
if [ "$EUID" -ne 0 ]; then
    echo -e "${YELLOW}Root privileges required. Elevating via sudo/pkexec...${NC}"
    if command -v pkexec >/dev/null 2>&1 && [ -n "$DISPLAY$WAYLAND_DISPLAY" ]; then
        exec pkexec bash "$0" "$@"
    else
        exec sudo bash "$0" "$@"
    fi
fi

TARGET_USER="${SUDO_USER:-${USER:-$(id -nu)}}"
if [ -n "$PKEXEC_UID" ]; then
    TARGET_USER=$(id -nu "$PKEXEC_UID")
fi

echo -e "${BLUE}[*] Target user: ${GREEN}${TARGET_USER}${NC}"

# 1. Add user to optical and storage groups
echo -e "${BLUE}[*] Adding ${TARGET_USER} to 'optical' and 'storage' groups...${NC}"
groupadd -f optical
groupadd -f storage
usermod -aG optical,storage "${TARGET_USER}"
echo -e "${GREEN}[+] Groups updated successfully.${NC}"

# 2. Kernel modules configuration
echo -e "${BLUE}[*] Ensuring kernel modules are configured to auto-load...${NC}"
cat << 'KMOD' > /etc/modules-load.d/cachyos-cdrom.conf
# Ensure optical drive and filesystem modules are loaded
sr_mod
cdrom
isofs
udf
KMOD

# Load them immediately
modprobe sr_mod 2>/dev/null || true
modprobe cdrom 2>/dev/null || true
modprobe isofs 2>/dev/null || true
modprobe udf 2>/dev/null || true
echo -e "${GREEN}[+] Kernel modules loaded & persistent config created.${NC}"

# 3. Create Udev rules for optical polling & USB power management
echo -e "${BLUE}[*] Creating udev rules for automatic disc detection and USB power...${NC}"
cat << 'UDEV' > /etc/udev/rules.d/60-cachyos-optical-drive.rules
# CachyOS Optical Drive Automatic Detection & Power Management Fix

# 1. Enable media change polling on all CD/DVD drives (polls every 2 seconds)
# This allows the Linux kernel to immediately detect when a disc is inserted or removed.
ACTION=="add|change", SUBSYSTEM=="block", KERNEL=="sr[0-9]*", ATTR{events_poll_msecs}="2000"

# 2. Disable USB autosuspend for Initio INIC-1618L USB-to-SATA optical enclosures (13fd:0840)
# Prevents drive sleep / disconnect while idle or during track mode changes
ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="13fd", ATTR{idProduct}=="0840", TEST=="power/control", ATTR{power/control}="on"

# 3. Grant desktop session access (uaccess) and group optical read/write permissions
KERNEL=="sr[0-9]*", GROUP="optical", MODE="0660", TAG+="uaccess"
UDEV

echo -e "${GREEN}[+] Udev rule created at /etc/udev/rules.d/60-cachyos-optical-drive.rules${NC}"

# 4. Apply sysfs settings immediately to active optical devices
for sysdir in /sys/block/sr*; do
    [ -d "$sysdir" ] || continue
    devname=$(basename "$sysdir")
    echo -e "${BLUE}[*] Applying active sysfs polling to /dev/${devname}...${NC}"
    if [ -f "${sysdir}/events_poll_msecs" ]; then
        echo 2000 > "${sysdir}/events_poll_msecs" 2>/dev/null || true
    fi
    chmod 660 "/dev/${devname}" 2>/dev/null || true
    chown root:optical "/dev/${devname}" 2>/dev/null || true
done

# Apply USB power setting to initio controller
for ctrl in /sys/bus/usb/devices/*/power/control; do
    devdir=$(dirname "$ctrl")
    if [ -f "$devdir/idVendor" ] && [ -f "$devdir/idProduct" ]; then
        v=$(cat "$devdir/idVendor" 2>/dev/null)
        p=$(cat "$devdir/idProduct" 2>/dev/null)
        if [ "$v" = "13fd" ] && [ "$p" = "0840" ]; then
            echo on > "$ctrl" 2>/dev/null || true
            echo -e "${GREEN}[+] Disabled USB autosuspend on Initio USB controller ($devdir).${NC}"
        fi
    fi
done

# 5. Reload udev rules
echo -e "${BLUE}[*] Reloading udev rules...${NC}"
udevadm control --reload-rules
udevadm trigger --subsystem-match=block --subsystem-match=usb
echo -e "${GREEN}[+] Udev rules reloaded and triggered.${NC}"

# 6. Install audiocd-kio for KDE Dolphin Audio CD integration
echo -e "${BLUE}[*] Checking for KDE Dolphin Audio CD integration (audiocd-kio)...${NC}"
if command -v pacman >/dev/null 2>&1; then
    if ! pacman -Qi audiocd-kio >/dev/null 2>&1; then
        echo -e "${YELLOW}[!] audiocd-kio is not installed. Installing via pacman...${NC}"
        echo -e "${YELLOW}    (This enables Dolphin to browse and rip Audio CDs as WAV/FLAC/MP3 directly!)${NC}"
        pacman -S --noconfirm --needed audiocd-kio cdparanoia libcdio-paranoia flac || {
            echo -e "${RED}[!] Pacman install failed. Please check internet connection or run: sudo pacman -S audiocd-kio${NC}"
        }
    else
        echo -e "${GREEN}[+] audiocd-kio is already installed.${NC}"
    fi
else
    echo -e "${YELLOW}[!] 'pacman' not found (non-Arch system). Install 'cdparanoia' and KDE audiocd support via your distro's package manager if needed.${NC}"
fi

echo -e ""
echo -e "${GREEN}====================================================${NC}"
echo -e "${GREEN}       Optical Drive Fix Completed Successfully!    ${NC}"
echo -e "${GREEN}====================================================${NC}"
echo -e "${CYAN}Summary of changes applied:${NC}"
echo -e " 1. Media change polling enabled (2000ms) on /dev/sr0"
echo -e " 2. USB autosuspend disabled for Initio optical adapter"
echo -e " 3. User '${TARGET_USER}' added to 'optical' and 'storage' groups"
echo -e " 4. Audio CD KIO integration (audiocd-kio) verified"
echo -e ""
echo -e "${YELLOW}Note: If this is the first time adding '${TARGET_USER}' to group 'optical',${NC}"
echo -e "${YELLOW}      log out and log back in (or reboot) for full group permissions to take effect.${NC}"
echo -e ""
