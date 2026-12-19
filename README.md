# Win11 USB Maker for Linux Mint

A small, native Linux Mint desktop app to turn an official Windows 11 `.iso` file into a UEFI & Secure Boot compatible bootable USB thumb drive in 3 simple steps:

1. **Select** your Windows 11 `.iso` file
2. **Select** your USB thumb drive (internal system drives are hidden automatically)
3. **Click** **Make Bootable Windows USB**

## Why not `dd` or Mint's built-in USB Image Writer?

Windows 11 ISO images are not hybrid-bootable (`dd` won't boot on most PCs), and their `sources/install.wim` file is over **4 GB**, which exceeds FAT32's file-size limit.

**Win11 USB Maker** handles all of this automatically:
- Verifies the ISO contains valid Windows 11 UEFI boot and install files *before* erasing your USB drive.
- Creates a clean FAT32 bootable partition and automatically splits `sources/install.wim` into FAT32-friendly `.swm` chunks using `wimlib-imagex` (preserving 100% Microsoft-signed **UEFI + Secure Boot** compatibility).
- Automatically falls back to a dual-partition `FAT32 (BOOT) + NTFS (DATA)` layout if an ISO contains an un-splittable >4 GB file (e.g., an oversized `.esd`) or if `wimtools` is absent.
- Flushes all cached writes cleanly before reporting the stick is safe to unplug.

## Install on Linux Mint

### Option 1: Double-click `.deb` package (easiest)
Double-click `dist/win11-usb-maker_1.0.0_all.deb` in Linux Mint's file manager (GDebi) and click **Install Package**, or run:

```bash
sudo apt install ./dist/win11-usb-maker_1.0.0_all.deb
```

### Option 2: Run the install script
```bash
./install.sh
```

Then open **Win11 USB Maker** from the Linux Mint **Menu → System** (or run `win11-usb-maker`).

### Option 3: Run directly without installing
Make sure `wimtools`, `parted`, and `dosfstools` are installed (`sudo apt install wimtools parted dosfstools`), then run:

```bash
./win11-usb-maker
```

## Uninstall

If installed via `.deb`:
```bash
sudo apt remove win11-usb-maker
```

If installed via `./install.sh`:
```bash
./uninstall.sh
```
