"""Safe removable USB disk detection and block device helpers."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from dataclasses import dataclass, field
from typing import Iterable


SYSTEM_MOUNTPOINTS = frozenset(
    {
        "/",
        "/boot",
        "/boot/efi",
        "/efi",
        "/home",
        "/var/home",
        "/sysroot",
        "/ostree",
        "/usr",
        "/var",
        "/etc",
        "/opt",
        "/srv",
        "/snap",
        "[SWAP]",
    }
)

INTERNAL_TRANSPORTS = frozenset({"sata", "nvme", "ata", "sas", "virtio", "scsi", "iscsi", "fc"})
VIRTUAL_DISK_PREFIXES = ("zram", "ram", "loop", "dm-", "md", "sr", "fd", "nbd")


@dataclass(frozen=True)
class UsbDrive:
    """Represents a detected removable USB block device."""

    path: str
    name: str
    size_bytes: int
    vendor: str = ""
    model: str = ""
    tran: str = ""
    rm: bool = False
    hotplug: bool = False
    mountpoints: tuple[str, ...] = field(default_factory=tuple)

    @property
    def friendly_name(self) -> str:
        parts = [p for p in (self.vendor.strip(), self.model.strip()) if p]
        if not parts:
            return "USB Flash Drive"
        # Avoid repeating vendor when model already starts with vendor
        if len(parts) == 2 and parts[1].lower().startswith(parts[0].lower()):
            return parts[1]
        return " ".join(parts)

    @property
    def display_label(self) -> str:
        return f"{self.friendly_name} — {format_bytes(self.size_bytes)} ({self.path})"


def format_bytes(num_bytes: int) -> str:
    """Format a byte count using decimal SI units matching GNOME Disks / KDE Partition Manager."""
    if num_bytes < 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(num_bytes)
    for unit in units:
        if value < 1000.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1000.0
    return f"{num_bytes} B"


def partition_path(disk_path: str, part_num: int) -> str:
    """Return the Linux partition device node for a given whole-disk path."""
    if disk_path and disk_path[-1].isdigit():
        return f"{disk_path}p{part_num}"
    return f"{disk_path}{part_num}"


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return False


def _collect_mountpoints(node: dict) -> list[str]:
    """Recursively collect all active mountpoints for a block device and its descendants."""
    mounts: list[str] = []
    mps = node.get("mountpoints")
    if isinstance(mps, list):
        for mp in mps:
            if mp:
                mounts.append(str(mp))
    elif node.get("mountpoint"):
        mounts.append(str(node["mountpoint"]))

    for child in node.get("children") or []:
        mounts.extend(_collect_mountpoints(child))
    return mounts


def _has_system_mount(mountpoints: Iterable[str]) -> bool:
    for mp in mountpoints:
        if (
            mp in SYSTEM_MOUNTPOINTS
            or mp.startswith("/boot/")
            or mp.startswith("/sysroot/")
            or mp.startswith("/ostree/")
        ):
            return True
    return False


def _resolve_backing_disks(source_dev: str) -> set[str]:
    """Return all underlying whole-disk names backing `source_dev` (supports Btrfs, LUKS, LVM, RAID)."""
    names: set[str] = set()
    if not source_dev.startswith("/dev/"):
        return names

    # Primary: `lsblk -s -r -no NAME,TYPE` walks the full inverse dependency tree
    # (works reliably across Fedora's default LUKS + Btrfs and LVM setups).
    try:
        res = subprocess.run(
            ["lsblk", "-s", "-r", "-no", "NAME,TYPE", source_dev],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            for line in res.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1].lower() == "disk":
                    names.add(parts[0])
            if names:
                return names
    except OSError:
        return names

    # Fallback: walk PKNAME chain manually
    current = source_dev
    for _ in range(8):
        try:
            pk = subprocess.run(
                ["lsblk", "-no", "PKNAME", current],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError:
            break
        lines = [ln.strip() for ln in pk.stdout.splitlines() if ln.strip()]
        if not lines:
            base = os.path.basename(os.path.realpath(current))
            if base:
                names.add(base)
            break
        parent = lines[0]
        names.add(parent)
        current = f"/dev/{parent}"

    return names


def _get_root_disk_names() -> set[str]:
    """Return the top-level disk name(s) hosting system roots so we never touch the OS disk."""
    names: set[str] = set()
    # Check both `/` and `/sysroot` (Fedora Atomic / Silverblue / Kinoite) + `/boot`
    for target in ("/", "/sysroot", "/boot", "/boot/efi"):
        try:
            res = subprocess.run(
                ["findmnt", "-n", "-o", "SOURCE", target],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError:
            break
        src = res.stdout.strip()
        if not src:
            continue
        # Strip Btrfs subvolume suffix like /dev/nvme0n1p3[/root] or /dev/mapper/luks-xxx[/home]
        if "[" in src:
            src = src.split("[", 1)[0]
        if src.startswith("/dev/"):
            names.update(_resolve_backing_disks(src))
    return names


def _run_lsblk_json() -> list[dict]:
    """Run lsblk in JSON mode, falling back to older column names if needed."""
    column_sets = (
        "NAME,PATH,SIZE,MODEL,VENDOR,TRAN,RM,HOTPLUG,RO,TYPE,MOUNTPOINTS",
        "NAME,PATH,SIZE,MODEL,VENDOR,TRAN,RM,HOTPLUG,RO,TYPE,MOUNTPOINT",
    )
    last_err = ""
    for cols in column_sets:
        res = subprocess.run(
            ["lsblk", "-J", "-b", "-o", cols],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            return data.get("blockdevices") or []
        last_err = res.stderr.strip()
    raise RuntimeError(f"Failed to query block devices via lsblk: {last_err}")


def parse_usb_drives(
    blockdevices: list[dict],
    root_disk_names: set[str] | None = None,
) -> list[UsbDrive]:
    """Filter parsed lsblk JSON devices down to safe, writable USB/removable disks."""
    protected = root_disk_names or set()
    drives: list[UsbDrive] = []

    for dev in blockdevices:
        dev_type = str(dev.get("type") or "").lower()
        if dev_type != "disk":
            continue

        name = str(dev.get("name") or "").strip()
        path = str(dev.get("path") or (f"/dev/{name}" if name else "")).strip()
        if not name or not path:
            continue

        # Explicitly reject virtual/RAM/swap disks (e.g. Fedora's default zram0 swap disk)
        if name.startswith(VIRTUAL_DISK_PREFIXES):
            continue

        if name in protected:
            continue

        # Skip read-only devices (e.g. write-protected SD cards)
        if _as_bool(dev.get("ro")):
            continue

        try:
            size_bytes = int(dev.get("size") or 0)
        except (TypeError, ValueError):
            size_bytes = 0
        if size_bytes <= 0:
            continue

        tran = str(dev.get("tran") or "").strip().lower()
        rm = _as_bool(dev.get("rm"))
        hotplug = _as_bool(dev.get("hotplug"))

        # Accept USB drives (even enclosures where rm=False) and removable MMC/SD cards,
        # while strictly rejecting internal SATA/NVMe/SAS/virtio drives.
        is_usb = tran == "usb"
        is_removable_non_internal = rm and tran not in INTERNAL_TRANSPORTS
        if not (is_usb or is_removable_non_internal):
            continue

        mountpoints = _collect_mountpoints(dev)
        if _has_system_mount(mountpoints):
            continue

        drives.append(
            UsbDrive(
                path=path,
                name=name,
                size_bytes=size_bytes,
                vendor=str(dev.get("vendor") or "").strip(),
                model=str(dev.get("model") or "").strip(),
                tran=tran,
                rm=rm,
                hotplug=hotplug,
                mountpoints=tuple(mountpoints),
            )
        )

    return drives


def list_usb_drives() -> list[UsbDrive]:
    """Detect all safe, writable removable USB drives currently attached."""
    blockdevices = _run_lsblk_json()
    root_disks = _get_root_disk_names()
    return parse_usb_drives(blockdevices, root_disk_names=root_disks)


def get_block_device_size(device_path: str) -> int:
    """Return the exact size in bytes of a block device."""
    res = subprocess.run(
        ["blockdev", "--getsize64", device_path],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0 and res.stdout.strip().isdigit():
        return int(res.stdout.strip())

    res2 = subprocess.run(
        ["lsblk", "-b", "-dn", "-o", "SIZE", device_path],
        capture_output=True,
        text=True,
        check=False,
    )
    if res2.returncode == 0 and res2.stdout.strip().isdigit():
        return int(res2.stdout.strip())
    raise RuntimeError(f"Could not determine size of {device_path}")


def is_safe_target_device(device_path: str, allow_loop: bool = False) -> tuple[bool, str]:
    """Validate that `device_path` is a safe removable USB disk before wiping it."""
    if not device_path or not device_path.startswith("/dev/"):
        return False, f"Invalid device path: {device_path}"

    real_path = os.path.realpath(device_path)
    if not real_path.startswith("/dev/"):
        return False, f"Device path resolves outside /dev: {real_path}"

    try:
        st = os.stat(real_path)
    except OSError as exc:
        return False, f"Device does not exist: {exc}"

    if not stat.S_ISBLK(st.st_mode):
        return False, f"{real_path} is not a block device."

    base = os.path.basename(real_path)
    if allow_loop and base.startswith("loop"):
        return True, "Allowed loopback test device"

    usb_drives = list_usb_drives()
    allowed_paths = {os.path.realpath(d.path) for d in usb_drives}
    if real_path not in allowed_paths:
        return (
            False,
            f"Refusing to write to {real_path}: it is not detected as a safe removable USB drive.",
        )

    return True, "Verified removable USB drive"
