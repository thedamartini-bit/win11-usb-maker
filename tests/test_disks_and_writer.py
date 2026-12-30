"""Unit tests for USB drive filtering, distro detection, ISO analysis, strategy selection, and file copying."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from win11_usb_maker import (
    format_install_hint,
    get_distro_name,
    is_fedora_like,
    read_os_release,
)
from win11_usb_maker.disks import (
    format_bytes,
    parse_usb_drives,
    partition_path,
)
from win11_usb_maker.writer import (
    FAT32_MAX_FILE_BYTES,
    CancelState,
    CancelledError,
    IsoAnalysis,
    WriterError,
    _analyze_windows_iso,
    _choose_strategy,
    _copy_files,
    _verify_usb_boot_files,
)


class DistroDetectionTests(unittest.TestCase):
    def test_fedora_os_release_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            os_rel = Path(tmp) / "os-release"
            os_rel.write_text(
                'NAME="Fedora Linux"\n'
                'VERSION="45 (KDE Plasma Desktop Edition)"\n'
                "ID=fedora\n"
                "VERSION_ID=45\n",
                encoding="utf-8",
            )
            parsed = read_os_release(os_rel)
            self.assertTrue(is_fedora_like(parsed))
            self.assertEqual(get_distro_name(parsed), "Fedora")
            self.assertIn("dnf install wimlib-utils", format_install_hint("wim", parsed))
            self.assertIn("ntfsprogs", format_install_hint("all", parsed))
            self.assertIn("dnf install polkit", format_install_hint("polkit", parsed))

    def test_mint_os_release_detection(self) -> None:
        parsed = {
            "NAME": "Linux Mint",
            "ID": "linuxmint",
            "ID_LIKE": "ubuntu debian",
        }
        self.assertFalse(is_fedora_like(parsed))
        self.assertEqual(get_distro_name(parsed), "Linux Mint")
        self.assertIn("apt install wimtools", format_install_hint("wim", parsed))


class DiskDetectionTests(unittest.TestCase):
    def test_filters_only_safe_usb_drives(self) -> None:
        sample = [
            # Fedora zram swap disk — MUST be excluded
            {
                "name": "zram0",
                "path": "/dev/zram0",
                "size": 8589934592,
                "model": None,
                "vendor": None,
                "tran": None,
                "rm": True,
                "hotplug": False,
                "ro": False,
                "type": "disk",
                "mountpoints": ["[SWAP]"],
            },
            # Internal NVMe OS disk with LUKS + Btrfs (Fedora default) — MUST be excluded
            {
                "name": "nvme0n1",
                "path": "/dev/nvme0n1",
                "size": 512000000000,
                "model": "Samsung SSD 980",
                "vendor": None,
                "tran": "nvme",
                "rm": False,
                "hotplug": False,
                "ro": False,
                "type": "disk",
                "children": [
                    {"name": "nvme0n1p1", "mountpoints": ["/boot/efi"]},
                    {"name": "nvme0n1p2", "mountpoints": ["/boot"]},
                    {
                        "name": "nvme0n1p3",
                        "children": [
                            {
                                "name": "luks-root",
                                "mountpoints": ["/home", "/"],
                            }
                        ],
                    },
                ],
            },
            # Internal SATA drive with hotplug=True — MUST be excluded
            {
                "name": "sda",
                "path": "/dev/sda",
                "size": 1000000000000,
                "model": "WD Blue",
                "vendor": "ATA",
                "tran": "sata",
                "rm": False,
                "hotplug": True,
                "ro": False,
                "type": "disk",
                "children": [{"name": "sda1", "mountpoints": ["/home"]}],
            },
            # Standard USB thumb drive — MUST be included
            {
                "name": "sdb",
                "path": "/dev/sdb",
                "size": 31000000000,
                "model": "SanDisk Ultra",
                "vendor": "SanDisk",
                "tran": "usb",
                "rm": True,
                "hotplug": True,
                "ro": False,
                "type": "disk",
                "children": [{"name": "sdb1", "mountpoints": ["/run/media/user/MYUSB"]}],
            },
            # USB external enclosure reporting rm=False — MUST be included
            {
                "name": "sdc",
                "path": "/dev/sdc",
                "size": 128000000000,
                "model": "Extreme Portable",
                "vendor": "SanDisk",
                "tran": "usb",
                "rm": False,
                "hotplug": True,
                "ro": False,
                "type": "disk",
                "children": [],
            },
            # Read-only USB stick — MUST be excluded
            {
                "name": "sdd",
                "path": "/dev/sdd",
                "size": 16000000000,
                "model": "Locked Stick",
                "vendor": "Generic",
                "tran": "usb",
                "rm": True,
                "hotplug": True,
                "ro": True,
                "type": "disk",
            },
            # USB drive booted as Fedora Atomic / Silverblue live OS (/sysroot) — MUST be excluded
            {
                "name": "sde",
                "path": "/dev/sde",
                "size": 32000000000,
                "model": "Fedora Live",
                "vendor": "Kingston",
                "tran": "usb",
                "rm": True,
                "hotplug": True,
                "ro": False,
                "type": "disk",
                "children": [
                    {
                        "name": "sde1",
                        "children": [{"name": "luks-sysroot", "mountpoints": ["/sysroot"]}],
                    }
                ],
            },
            # Loopback device — MUST be excluded
            {
                "name": "loop0",
                "path": "/dev/loop0",
                "size": 6000000000,
                "tran": None,
                "rm": False,
                "hotplug": False,
                "ro": True,
                "type": "loop",
            },
        ]

        drives = parse_usb_drives(sample, root_disk_names={"nvme0n1"})
        self.assertEqual([d.path for d in drives], ["/dev/sdb", "/dev/sdc"])
        self.assertEqual(drives[0].friendly_name, "SanDisk Ultra")
        self.assertEqual(drives[0].display_label, "SanDisk Ultra — 31.0 GB (/dev/sdb)")
        self.assertEqual(drives[1].friendly_name, "SanDisk Extreme Portable")

    def test_partition_path(self) -> None:
        self.assertEqual(partition_path("/dev/sdb", 1), "/dev/sdb1")
        self.assertEqual(partition_path("/dev/sdb", 2), "/dev/sdb2")
        self.assertEqual(partition_path("/dev/mmcblk0", 1), "/dev/mmcblk0p1")
        self.assertEqual(partition_path("/dev/loop4", 1), "/dev/loop4p1")

    def test_format_bytes(self) -> None:
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1500), "1.5 KB")
        self.assertEqual(format_bytes(6_400_000_000), "6.4 GB")


class IsoAndStrategyTests(unittest.TestCase):
    def _create_mock_iso_tree(self, root: Path, mixed_case: bool = True) -> None:
        efi = root / ("EFI/Boot/BOOTX64.EFI" if mixed_case else "efi/boot/bootx64.efi")
        boot_wim = root / ("Sources/boot.wim" if mixed_case else "sources/boot.wim")
        install_wim = root / ("Sources/Install.wim" if mixed_case else "sources/install.wim")
        setup_exe = root / "setup.exe"

        for fpath, content in (
            (efi, b"EFI_STUB" * 16),
            (boot_wim, b"BOOT_WIM" * 64),
            (install_wim, b"INSTALL_WIM" * 128),
            (setup_exe, b"SETUP_EXE" * 8),
        ):
            fpath.parent.mkdir(parents=True, exist_ok=True)
            fpath.write_bytes(content)

    def test_analyze_valid_windows_iso_case_insensitive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._create_mock_iso_tree(root, mixed_case=True)
            analysis = _analyze_windows_iso(str(root))
            self.assertEqual(len(analysis.files), 4)
            self.assertEqual(analysis.oversized_files, [])
            self.assertIsNotNone(analysis.install_wim_rel)

    def test_analyze_rejects_non_windows_iso(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "casper").mkdir()
            (root / "casper/vmlinuz").write_bytes(b"linux-kernel")
            with self.assertRaises(WriterError):
                _analyze_windows_iso(str(root))

    def test_strategy_selection(self) -> None:
        small = IsoAnalysis(
            total_bytes=3_000_000_000,
            files=[("sources/install.wim", 2_500_000_000)],
            oversized_files=[],
            install_wim_rel="sources/install.wim",
            boot_wim_rel="sources/boot.wim",
            efi_boot_rel="efi/boot/bootx64.efi",
        )
        self.assertEqual(_choose_strategy(small, None, None), "single_fat32_direct")

        big_wim = IsoAnalysis(
            total_bytes=6_000_000_000,
            files=[("sources/install.wim", FAT32_MAX_FILE_BYTES + 1000)],
            oversized_files=[("sources/install.wim", FAT32_MAX_FILE_BYTES + 1000)],
            install_wim_rel="sources/install.wim",
            boot_wim_rel="sources/boot.wim",
            efi_boot_rel="efi/boot/bootx64.efi",
        )
        self.assertEqual(
            _choose_strategy(big_wim, "/usr/bin/wimlib-imagex", "/usr/bin/mkfs.ntfs"),
            "single_fat32_wimsplit",
        )
        self.assertEqual(
            _choose_strategy(big_wim, None, "/usr/bin/mkfs.ntfs"),
            "dual_fat32_ntfs",
        )
        with self.assertRaises(WriterError):
            _choose_strategy(big_wim, None, None)

        big_esd = IsoAnalysis(
            total_bytes=5_500_000_000,
            files=[("sources/install.esd", FAT32_MAX_FILE_BYTES + 1000)],
            oversized_files=[("sources/install.esd", FAT32_MAX_FILE_BYTES + 1000)],
            install_wim_rel=None,
            boot_wim_rel="sources/boot.wim",
            efi_boot_rel="efi/boot/bootx64.efi",
        )
        self.assertEqual(
            _choose_strategy(big_esd, "/usr/bin/wimlib-imagex", "/usr/bin/mkfs.ntfs"),
            "dual_fat32_ntfs",
        )

    def test_copy_and_verify_files(self) -> None:
        with tempfile.TemporaryDirectory() as src_tmp, tempfile.TemporaryDirectory() as dst_tmp:
            src = Path(src_tmp)
            dst = Path(dst_tmp)
            self._create_mock_iso_tree(src, mixed_case=True)
            analysis = _analyze_windows_iso(str(src))
            cancel = CancelState()

            copied = _copy_files(
                str(src),
                str(dst),
                analysis.files,
                cancel,
                pct_start=10.0,
                pct_end=90.0,
                stage="Copying…",
                total_expected=analysis.total_bytes,
            )
            self.assertEqual(copied, analysis.total_bytes)
            _verify_usb_boot_files(str(dst), None)

    def test_copy_respects_cancellation(self) -> None:
        with tempfile.TemporaryDirectory() as src_tmp, tempfile.TemporaryDirectory() as dst_tmp:
            src = Path(src_tmp)
            (src / "big.bin").write_bytes(b"A" * 1024)
            cancel = CancelState()
            cancel.request_cancel()
            with self.assertRaises(CancelledError):
                _copy_files(str(src), dst_tmp, [("big.bin", 1024)], cancel, 0, 100, "Copying")


if __name__ == "__main__":
    unittest.main()
