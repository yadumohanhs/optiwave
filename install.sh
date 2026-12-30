#!/usr/bin/env bash
# Installs or removes the OptiWave desktop launcher and icons for the current user (Linux).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
APP_DIR="${DATA_HOME}/applications"
ICON_SVG_DIR="${DATA_HOME}/icons/hicolor/scalable/apps"
ICON_PNG_DIR="${DATA_HOME}/icons/hicolor/512x512/apps"

refresh_caches() {
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -f -t "${DATA_HOME}/icons/hicolor" >/dev/null 2>&1 || true
    fi
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "${APP_DIR}" >/dev/null 2>&1 || true
    fi
}

if [[ "${1:-}" == "--uninstall" ]]; then
    rm -f "${APP_DIR}/optiwave.desktop" \
          "${ICON_SVG_DIR}/optiwave.svg" \
          "${ICON_PNG_DIR}/optiwave.png"
    refresh_caches
    echo "[✓] OptiWave desktop launcher and icons removed."
    exit 0
fi

if [[ "$(uname -s)" != "Linux" ]]; then
    echo "[!] Desktop launcher installation is only supported on Linux."
    exit 0
fi

mkdir -p "${APP_DIR}" "${ICON_SVG_DIR}" "${ICON_PNG_DIR}"

cp "${SCRIPT_DIR}/icons/optiwave.svg" "${ICON_SVG_DIR}/optiwave.svg"
cp "${SCRIPT_DIR}/icons/optiwave.png" "${ICON_PNG_DIR}/optiwave.png"

sed \
    -e "s|^Exec=.*|Exec=${SCRIPT_DIR}/run.sh|" \
    "${SCRIPT_DIR}/optiwave.desktop" > "${APP_DIR}/optiwave.desktop"
echo "Path=${SCRIPT_DIR}" >> "${APP_DIR}/optiwave.desktop"
chmod +x "${APP_DIR}/optiwave.desktop"

refresh_caches

echo "[✓] OptiWave installed to your application menu."
echo "    Launcher: ${APP_DIR}/optiwave.desktop"
echo "    Icons:    ${ICON_SVG_DIR}/optiwave.svg"
echo "              ${ICON_PNG_DIR}/optiwave.png"
echo ""
echo "To remove later, run: ./install.sh --uninstall"
