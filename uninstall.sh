#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    exec sudo bash "$0" "$@"
fi

echo "==> Removing Win11 USB Maker..."
rm -rf /usr/local/lib/win11-usb-maker
rm -f /usr/local/bin/win11-usb-maker
rm -f /usr/local/share/applications/win11-usb-maker.desktop
rm -f /usr/local/share/applications/com.win11usbmaker.app.desktop
rm -f /usr/local/share/metainfo/com.win11usbmaker.app.metainfo.xml
rm -f /usr/local/share/icons/hicolor/scalable/apps/win11-usb-maker.svg
rm -f /usr/local/share/icons/hicolor/128x128/apps/win11-usb-maker.png
rm -f /usr/share/polkit-1/actions/com.win11usbmaker.policy

if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/local/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/local/share/applications >/dev/null 2>&1 || true
fi

echo "Win11 USB Maker has been uninstalled."
