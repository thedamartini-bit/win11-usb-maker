#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_NAME="win11-usb-maker"
VERSION="1.1.0"
ARCH="all"
BUILD_ROOT="$(mktemp -d)"
PKG_DIR="${BUILD_ROOT}/${PKG_NAME}_${VERSION}_${ARCH}"

trap 'rm -rf "${BUILD_ROOT}"' EXIT

mkdir -p \
    "${PKG_DIR}/DEBIAN" \
    "${PKG_DIR}/usr/bin" \
    "${PKG_DIR}/usr/lib/${PKG_NAME}/win11_usb_maker" \
    "${PKG_DIR}/usr/lib/${PKG_NAME}/data" \
    "${PKG_DIR}/usr/share/applications" \
    "${PKG_DIR}/usr/share/metainfo" \
    "${PKG_DIR}/usr/share/icons/hicolor/scalable/apps" \
    "${PKG_DIR}/usr/share/icons/hicolor/128x128/apps" \
    "${PKG_DIR}/usr/share/polkit-1/actions"

install -m 644 "${SCRIPT_DIR}/win11_usb_maker/__init__.py" "${PKG_DIR}/usr/lib/${PKG_NAME}/win11_usb_maker/__init__.py"
install -m 644 "${SCRIPT_DIR}/win11_usb_maker/disks.py" "${PKG_DIR}/usr/lib/${PKG_NAME}/win11_usb_maker/disks.py"
install -m 644 "${SCRIPT_DIR}/win11_usb_maker/app.py" "${PKG_DIR}/usr/lib/${PKG_NAME}/win11_usb_maker/app.py"
install -m 755 "${SCRIPT_DIR}/win11_usb_maker/writer.py" "${PKG_DIR}/usr/lib/${PKG_NAME}/win11_usb_maker/writer.py"
install -m 644 "${SCRIPT_DIR}/data/win11-usb-maker.svg" "${PKG_DIR}/usr/lib/${PKG_NAME}/data/win11-usb-maker.svg"
install -m 644 "${SCRIPT_DIR}/data/win11-usb-maker.png" "${PKG_DIR}/usr/lib/${PKG_NAME}/data/win11-usb-maker.png"

install -m 755 "${SCRIPT_DIR}/win11-usb-maker" "${PKG_DIR}/usr/bin/win11-usb-maker"
install -m 644 "${SCRIPT_DIR}/data/win11-usb-maker.desktop" "${PKG_DIR}/usr/share/applications/com.win11usbmaker.app.desktop"
install -m 644 "${SCRIPT_DIR}/data/com.win11usbmaker.app.metainfo.xml" "${PKG_DIR}/usr/share/metainfo/com.win11usbmaker.app.metainfo.xml"
install -m 644 "${SCRIPT_DIR}/data/win11-usb-maker.svg" "${PKG_DIR}/usr/share/icons/hicolor/scalable/apps/win11-usb-maker.svg"
install -m 644 "${SCRIPT_DIR}/data/win11-usb-maker.png" "${PKG_DIR}/usr/share/icons/hicolor/128x128/apps/win11-usb-maker.png"
install -m 644 "${SCRIPT_DIR}/data/com.win11usbmaker.policy" "${PKG_DIR}/usr/share/polkit-1/actions/com.win11usbmaker.policy"

cat > "${PKG_DIR}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Maintainer: Win11 USB Maker <noreply@localhost>
Depends: python3, python3-gi, gir1.2-gtk-3.0, parted, dosfstools, wimtools, ntfs-3g, pkexec | policykit-1
Description: Simple Windows 11 Bootable USB Creator for Linux Mint
 Pick a Windows 11 ISO image, choose your USB thumb drive, and click one
 button to create a UEFI & Secure Boot compatible Windows 11 installer USB.
 Automatically handles install.wim files larger than 4 GB.
EOF

cat > "${PKG_DIR}/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 755 "${PKG_DIR}/DEBIAN/postinst"

mkdir -p "${SCRIPT_DIR}/dist"
OUT_DEB="${SCRIPT_DIR}/dist/${PKG_NAME}_${VERSION}_${ARCH}.deb"
dpkg-deb --build --root-owner-group "${PKG_DIR}" "${OUT_DEB}"
echo "Built Debian/Linux Mint package: ${OUT_DEB}"
