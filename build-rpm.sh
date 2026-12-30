#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_NAME="win11-usb-maker"
VERSION="1.1.0"
SPEC_FILE="${SCRIPT_DIR}/packaging/fedora/${PKG_NAME}.spec"

if ! command -v rpmbuild >/dev/null 2>&1; then
    echo "Error: 'rpmbuild' not found. Install it on Fedora with:" >&2
    echo "  sudo dnf install rpm-build desktop-file-utils appstream" >&2
    exit 1
fi

TOPDIR="$(mktemp -d)"
STAGE_DIR="${TOPDIR}/${PKG_NAME}-${VERSION}"
trap 'rm -rf "${TOPDIR}"' EXIT

mkdir -p \
    "${TOPDIR}/BUILD" \
    "${TOPDIR}/BUILDROOT" \
    "${TOPDIR}/RPMS" \
    "${TOPDIR}/SOURCES" \
    "${TOPDIR}/SPECS" \
    "${TOPDIR}/SRPMS" \
    "${TOPDIR}/TMP" \
    "${STAGE_DIR}"

cp -a \
    "${SCRIPT_DIR}/README.md" \
    "${SCRIPT_DIR}/win11-usb-maker" \
    "${SCRIPT_DIR}/win11_usb_maker" \
    "${SCRIPT_DIR}/data" \
    "${SCRIPT_DIR}/tests" \
    "${STAGE_DIR}/"

# Exclude any bytecode caches from source tarball
find "${STAGE_DIR}" -name "__pycache__" -type d -exec rm -rf {} +
find "${STAGE_DIR}" -name "*.pyc" -delete

tar -czf "${TOPDIR}/SOURCES/${PKG_NAME}-${VERSION}.tar.gz" -C "${TOPDIR}" "${PKG_NAME}-${VERSION}"
cp "${SPEC_FILE}" "${TOPDIR}/SPECS/${PKG_NAME}.spec"

rpmbuild \
    --define "_topdir ${TOPDIR}" \
    --define "_tmppath ${TOPDIR}/TMP" \
    -ba "${TOPDIR}/SPECS/${PKG_NAME}.spec"

mkdir -p "${SCRIPT_DIR}/dist"
rm -f "${SCRIPT_DIR}/dist/${PKG_NAME}-${VERSION}-"*.rpm
cp "${TOPDIR}/RPMS/noarch/${PKG_NAME}-${VERSION}-"*.noarch.rpm "${SCRIPT_DIR}/dist/"
cp "${TOPDIR}/SRPMS/${PKG_NAME}-${VERSION}-"*.src.rpm "${SCRIPT_DIR}/dist/"

echo ""
echo "Built Fedora packages in ${SCRIPT_DIR}/dist/:"
ls -lh "${SCRIPT_DIR}/dist/${PKG_NAME}-${VERSION}-"*.rpm
