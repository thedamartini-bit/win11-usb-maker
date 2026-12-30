# Win11 USB Maker (Fedora & Linux Mint)

A lightweight, native Linux desktop app to turn an official Windows 11 `.iso` file into a **UEFI & Secure Boot** compatible bootable USB thumb drive in 3 simple steps:

1. **Select** your Windows 11 `.iso` file (uses the native KDE Dolphin / GNOME file picker via XDG Desktop Portal)
2. **Select** your USB thumb drive (internal system drives — including Btrfs, LUKS, LVM, zram, and Fedora Atomic `/sysroot` — are hidden automatically)
3. **Click** **Make Bootable Windows USB**

## Why not `dd` or built-in ISO writers?

Windows 11 ISO images are not hybrid-bootable (`dd` and Fedora Media Writer won't produce a bootable Windows 11 installer on most PCs), and their `sources/install.wim` file is over **4 GB**, which exceeds FAT32's file-size limit.

**Win11 USB Maker** handles all of this automatically:
- Verifies the ISO contains valid Windows 11 UEFI boot and install files *before* erasing your USB drive.
- Creates a clean FAT32 bootable partition and automatically splits `sources/install.wim` into FAT32-friendly `.swm` chunks using `wimlib-imagex` (preserving 100% Microsoft-signed **UEFI + Secure Boot** compatibility).
- Automatically falls back to a dual-partition `FAT32 (BOOT) + NTFS (DATA)` layout (with native Linux `ntfs3` or `ntfs-3g` support) if an ISO contains an un-splittable >4 GB file (e.g., an oversized `.esd`) or if `wimlib-utils` is absent.
- Flushes all cached writes cleanly and safely unmounts before reporting the stick is ready to unplug.
- Native Wayland & X11 support for **Fedora Workstation (GNOME)**, **Fedora KDE Plasma**, and **Linux Mint**.

---

## Install on Fedora Linux

### Option 1: Install the native `.rpm` package (recommended)
Double-click `dist/win11-usb-maker-1.1.0-1.*.noarch.rpm` in **KDE Discover** or **GNOME Software**, or install via `dnf`:

```bash
sudo dnf install ./dist/win11-usb-maker-1.1.0-1.*.noarch.rpm
```

To rebuild the `.rpm` package yourself on Fedora:
```bash
sudo dnf install rpm-build desktop-file-utils appstream
./build-rpm.sh
```

### Option 2: Run the install script
```bash
./install.sh
```
This automatically detects Fedora, installs dependencies via `dnf` (`python3-gobject`, `gtk3`, `parted`, `dosfstools`, `wimlib-utils`, `ntfsprogs`, `polkit`), installs the Polkit policy & AppStream metadata, and restores SELinux contexts.

### Option 3: Run directly without installing
Make sure the Fedora runtime tools are installed:
```bash
sudo dnf install python3-gobject gtk3 parted dosfstools wimlib-utils ntfsprogs polkit
./win11-usb-maker
```

Then open **Win11 USB Maker** from your Fedora application launcher (**System → Win11 USB Maker**) or run `win11-usb-maker` (or `win11-usb-maker ~/Downloads/Win11.iso`).

### Uninstall on Fedora
If installed via `.rpm`:
```bash
sudo dnf remove win11-usb-maker
```

If installed via `./install.sh`:
```bash
./uninstall.sh
```

---

## Install on Linux Mint / Debian / Ubuntu

### Option 1: `.deb` package
```bash
sudo apt install ./dist/win11-usb-maker_*.deb
```
To rebuild the `.deb` package: `./build-deb.sh`.

### Option 2: Install script
```bash
./install.sh
```

### Option 3: Run directly without installing
```bash
sudo apt install python3-gi gir1.2-gtk-3.0 parted dosfstools wimtools ntfs-3g
./win11-usb-maker
```
