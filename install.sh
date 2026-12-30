#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "${EUID}" -ne 0 ]]; then
    echo "Installing Win11 USB Maker requires administrator privileges..."
    exec sudo bash "$0" "$@"
fi

install_deps() {
    if command -v dnf >/dev/null 2>&1; then
        echo "==> Installing system dependencies for Fedora (via dnf)..."
        dnf install -y \
            python3 \
            python3-gobject \
            gtk3 \
            parted \
            dosfstools \
            wimlib-utils \
            ntfsprogs \
            ntfs-3g \
            polkit \
            util-linux \
            hicolor-icon-theme
    elif command -v apt-get >/dev/null 2>&1; then
        echo "==> Installing system dependencies for Debian / Linux Mint (via apt)..."
        apt-get update -qq
        apt-get install -y \
            python3 \
            python3-gi \
            gir1.2-gtk-3.0 \
            parted \
            dosfstools \
            wimtools \
            ntfs-3g

        # Ensure pkexec is present (package name varies across Mint 21/22 & Debian/Ubuntu)
        if ! command -v pkexec >/dev/null 2>&1; then
            apt-get install -y pkexec || apt-get install -y policykit-1
        fi
    else
        echo "Warning: Neither dnf nor apt-get was found." >&2
        echo "Please make sure python3, PyGObject (GTK 3), parted, dosfstools, wimlib, ntfsprogs, and polkit are installed." >&2
    fi
}

install_deps

echo "==> Installing Win11 USB Maker files..."
INSTALL_LIB="/usr/local/lib/win11-usb-maker"
rm -rf "${INSTALL_LIB}"
mkdir -p "${INSTALL_LIB}/win11_usb_maker" "${INSTALL_LIB}/data"

install -m 644 "${SCRIPT_DIR}/win11_usb_maker/__init__.py" "${INSTALL_LIB}/win11_usb_maker/__init__.py"
install -m 644 "${SCRIPT_DIR}/win11_usb_maker/disks.py" "${INSTALL_LIB}/win11_usb_maker/disks.py"
install -m 644 "${SCRIPT_DIR}/win11_usb_maker/app.py" "${INSTALL_LIB}/win11_usb_maker/app.py"
install -m 755 "${SCRIPT_DIR}/win11_usb_maker/writer.py" "${INSTALL_LIB}/win11_usb_maker/writer.py"
install -m 644 "${SCRIPT_DIR}/data/win11-usb-maker.svg" "${INSTALL_LIB}/data/win11-usb-maker.svg"
install -m 644 "${SCRIPT_DIR}/data/win11-usb-maker.png" "${INSTALL_LIB}/data/win11-usb-maker.png"

install -m 755 "${SCRIPT_DIR}/win11-usb-maker" "/usr/local/bin/win11-usb-maker"
rm -f "/usr/local/share/applications/win11-usb-maker.desktop"
install -Dm 644 "${SCRIPT_DIR}/data/win11-usb-maker.desktop" "/usr/local/share/applications/com.win11usbmaker.app.desktop"
install -Dm 644 "${SCRIPT_DIR}/data/com.win11usbmaker.app.metainfo.xml" "/usr/local/share/metainfo/com.win11usbmaker.app.metainfo.xml"
install -Dm 644 "${SCRIPT_DIR}/data/win11-usb-maker.svg" "/usr/local/share/icons/hicolor/scalable/apps/win11-usb-maker.svg"
install -Dm 644 "${SCRIPT_DIR}/data/win11-usb-maker.png" "/usr/local/share/icons/hicolor/128x128/apps/win11-usb-maker.png"
install -Dm 644 "${SCRIPT_DIR}/data/com.win11usbmaker.policy" "/usr/share/polkit-1/actions/com.win11usbmaker.policy"

# Restore SELinux file contexts on Fedora / RHEL systems if enabled
if command -v restorecon >/dev/null 2>&1; then
    restorecon -RF \
        "${INSTALL_LIB}" \
        "/usr/local/bin/win11-usb-maker" \
        "/usr/local/share/applications/com.win11usbmaker.app.desktop" \
        "/usr/local/share/metainfo/com.win11usbmaker.app.metainfo.xml" \
        "/usr/share/polkit-1/actions/com.win11usbmaker.policy" >/dev/null 2>&1 || true
fi

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/local/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/local/share/applications >/dev/null 2>&1 || true
fi

echo ""
echo "Done! You can now launch 'Win11 USB Maker' from your application menu"
echo "or by running: win11-usb-maker"
