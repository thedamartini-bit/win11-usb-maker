#!/usr/bin/python3
"""Privileged backend worker that creates a bootable Windows 11 USB stick.

Invoked by the GTK frontend via `pkexec`, emitting newline-delimited JSON
events on stdout for real-time progress reporting.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

# Support running either as `python3 -m win11_usb_maker.writer` or as a standalone script
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from win11_usb_maker import format_install_hint, get_distro_name
from win11_usb_maker.disks import (
    format_bytes,
    get_block_device_size,
    is_safe_target_device,
    partition_path,
)

FAT32_MAX_FILE_BYTES = (4 * 1024 * 1024 * 1024) - 1  # 4 GiB - 1 byte
MBR_MAX_DISK_BYTES = 2 * 1024 * 1024 * 1024 * 1024  # 2 TiB
WIM_SPLIT_CHUNK_MIB = 3800
COPY_BUFFER_BYTES = 4 * 1024 * 1024  # 4 MiB
MIN_ISO_SIZE_BYTES = 100 * 1024 * 1024  # 100 MB sanity threshold for real Win11 ISOs


class WriterError(Exception):
    """Expected user-facing operational error."""


class CancelledError(Exception):
    """Raised when the operation is cancelled by the user."""


@dataclass
class IsoAnalysis:
    total_bytes: int
    files: list[tuple[str, int]]  # (relative_posix_path, size_bytes)
    oversized_files: list[tuple[str, int]]
    install_wim_rel: str | None
    boot_wim_rel: str
    efi_boot_rel: str


class CancelState:
    def __init__(self) -> None:
        self.cancelled = False
        self._lock = threading.Lock()
        self._active_proc: subprocess.Popen | None = None

    def request_cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            proc = self._active_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def set_proc(self, proc: subprocess.Popen | None) -> None:
        with self._lock:
            self._active_proc = proc

    def check(self) -> None:
        if self.cancelled:
            raise CancelledError("Operation cancelled by user.")


def emit(event_type: str, **payload: object) -> None:
    """Emit a single JSON event line to stdout."""
    data = {"type": event_type, **payload}
    print(json.dumps(data, ensure_ascii=False), flush=True)


def emit_progress(percent: float, stage: str, detail: str = "") -> None:
    clamped = max(0.0, min(100.0, float(percent)))
    emit("progress", percent=round(clamped, 1), stage=stage, detail=detail)


def emit_log(message: str) -> None:
    emit("log", message=message)


def _find_tool(*candidates: str) -> str | None:
    for name in candidates:
        path = shutil.which(name)
        if path:
            return path
        for sbin in ("/usr/sbin", "/sbin", "/usr/bin", "/bin"):
            full = os.path.join(sbin, name)
            if os.path.isfile(full) and os.access(full, os.X_OK):
                return full
    return None


def _run_cmd(
    cmd: list[str],
    cancel: CancelState,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    cancel.check()
    emit_log(f"$ {' '.join(cmd)}")
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    cancel.set_proc(proc)
    try:
        stdout, stderr = proc.communicate()
    finally:
        cancel.set_proc(None)

    cancel.check()
    if check and proc.returncode != 0:
        err = (stderr or stdout or "").strip()
        raise WriterError(f"Command failed ({os.path.basename(cmd[0])}): {err}")
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _decode_mount_path(raw: str) -> str:
    return raw.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n").replace("\\134", "\\")


def _get_active_mounts_for_device(device_path: str) -> list[tuple[str, str]]:
    """Return list of (source_dev, mountpoint) currently mounted for `device_path` or its partitions."""
    real_dev = os.path.realpath(device_path)
    pattern = re.compile(rf"^{re.escape(real_dev)}(p?\d+)?$")
    matches: list[tuple[str, str]] = []
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 2:
                    continue
                src, target = parts[0], _decode_mount_path(parts[1])
                if src.startswith("/dev/"):
                    real_src = os.path.realpath(src)
                    if pattern.match(real_src):
                        matches.append((real_src, target))
    except OSError:
        pass
    return matches


def _unmount_device_partitions(device_path: str, cancel: CancelState) -> None:
    """Unmount all mounted partitions belonging to `device_path`."""
    umount_bin = _find_tool("umount") or "umount"
    for attempt in range(3):
        mounts = _get_active_mounts_for_device(device_path)
        if not mounts:
            return
        # Unmount deepest paths first
        mounts.sort(key=lambda item: len(item[1]), reverse=True)
        for _src, target in mounts:
            emit_log(f"Unmounting {target}")
            res = _run_cmd([umount_bin, target], cancel, check=False)
            if res.returncode != 0:
                time.sleep(0.5)
        time.sleep(0.3)

    remaining = _get_active_mounts_for_device(device_path)
    if remaining:
        targets = ", ".join(t for _, t in remaining)
        raise WriterError(
            f"Could not unmount USB drive ({targets}). Close any open file manager windows using this USB drive and try again."
        )


def _safe_umount_dir(mount_dir: str | None) -> None:
    if not mount_dir or not os.path.isdir(mount_dir):
        return
    umount_bin = _find_tool("umount") or "umount"
    for _ in range(3):
        res = subprocess.run([umount_bin, mount_dir], capture_output=True, text=True, check=False)
        if res.returncode == 0 or "not mounted" in (res.stderr or "").lower():
            break
        time.sleep(0.5)


def _analyze_windows_iso(iso_mount: str) -> IsoAnalysis:
    """Walk the mounted ISO and verify it is a valid Windows installation image."""
    files: list[tuple[str, int]] = []
    oversized: list[tuple[str, int]] = []
    total_bytes = 0
    lower_map: dict[str, str] = {}

    for root, _dirs, filenames in os.walk(iso_mount):
        for fname in filenames:
            full_path = os.path.join(root, fname)
            rel_path = os.path.relpath(full_path, iso_mount)
            posix_rel = rel_path.replace(os.sep, "/")
            try:
                size = os.path.getsize(full_path)
            except OSError:
                continue
            files.append((posix_rel, size))
            total_bytes += size
            lower_map[posix_rel.lower()] = posix_rel
            if size > FAT32_MAX_FILE_BYTES:
                oversized.append((posix_rel, size))

    efi_boot = (
        lower_map.get("efi/boot/bootx64.efi")
        or lower_map.get("efi/boot/bootaa64.efi")
        or lower_map.get("efi/boot/bootia32.efi")
    )
    boot_wim = lower_map.get("sources/boot.wim")
    install_wim = lower_map.get("sources/install.wim")
    install_esd = lower_map.get("sources/install.esd")
    install_swm = lower_map.get("sources/install.swm")

    if not efi_boot or not boot_wim or not (install_wim or install_esd or install_swm):
        raise WriterError(
            "This ISO does not look like a valid Windows 11 installation image "
            "(missing EFI bootloader or Windows install files). "
            "Please select an official Windows 11 ISO from Microsoft."
        )

    return IsoAnalysis(
        total_bytes=total_bytes,
        files=files,
        oversized_files=oversized,
        install_wim_rel=install_wim,
        boot_wim_rel=boot_wim,
        efi_boot_rel=efi_boot,
    )


def _choose_strategy(
    analysis: IsoAnalysis,
    wimlib_bin: str | None,
    mkfs_ntfs_bin: str | None,
) -> str:
    """Choose the best UEFI + Secure Boot compatible partition/copy strategy."""
    if not analysis.oversized_files:
        return "single_fat32_direct"

    oversized_lower = {p.lower() for p, _ in analysis.oversized_files}
    if oversized_lower == {"sources/install.wim"} and wimlib_bin:
        return "single_fat32_wimsplit"

    if mkfs_ntfs_bin:
        return "dual_fat32_ntfs"

    raise WriterError(
        "This Windows 11 ISO contains a file larger than 4 GB (install.wim), "
        "which requires wimlib (recommended) or NTFS tools. "
        f"Install on {get_distro_name()} with: {format_install_hint('wim')}"
    )


def _wait_for_block_node(dev_path: str, timeout_sec: float = 12.0) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if os.path.exists(dev_path):
            try:
                if os.path.getsize(dev_path) >= 0:
                    return
            except OSError:
                return
        time.sleep(0.2)
    raise WriterError(f"Partition {dev_path} did not appear after partitioning.")


def _copy_files(
    iso_mount: str,
    dest_mount: str,
    files: list[tuple[str, int]],
    cancel: CancelState,
    pct_start: float,
    pct_end: float,
    stage: str,
    copied_offset: int = 0,
    total_expected: int = 0,
) -> int:
    """Copy files from ISO to target mount in chunks with live byte-level progress."""
    batch_total = sum(sz for _, sz in files)
    grand_total = total_expected or batch_total or 1
    copied_in_batch = 0
    last_emit = 0.0

    for rel_path, _size in files:
        cancel.check()
        src_path = os.path.join(iso_mount, rel_path)
        dst_path = os.path.join(dest_mount, rel_path)
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)

        with open(src_path, "rb") as fsrc, open(dst_path, "wb") as fdst:
            while True:
                cancel.check()
                buf = fsrc.read(COPY_BUFFER_BYTES)
                if not buf:
                    break
                fdst.write(buf)
                copied_in_batch += len(buf)

                now = time.monotonic()
                if now - last_emit >= 0.15:
                    frac = (copied_in_batch / batch_total) if batch_total > 0 else 1.0
                    pct = pct_start + (pct_end - pct_start) * frac
                    done_bytes = copied_offset + copied_in_batch
                    emit_progress(
                        pct,
                        stage,
                        f"{format_bytes(done_bytes)} / {format_bytes(grand_total)}",
                    )
                    last_emit = now

    done_bytes = copied_offset + copied_in_batch
    emit_progress(
        pct_end,
        stage,
        f"{format_bytes(done_bytes)} / {format_bytes(grand_total)}",
    )
    return copied_in_batch


def _split_install_wim(
    wimlib_bin: str,
    src_wim: str,
    dst_swm: str,
    cancel: CancelState,
    pct_start: float,
    pct_end: float,
) -> None:
    """Split >4 GiB sources/install.wim into FAT32-friendly .swm chunks with live progress."""
    cancel.check()
    os.makedirs(os.path.dirname(dst_swm), exist_ok=True)
    if os.path.basename(wimlib_bin) == "wimsplit":
        cmd = [wimlib_bin, src_wim, dst_swm, str(WIM_SPLIT_CHUNK_MIB)]
    else:
        cmd = [wimlib_bin, "split", src_wim, dst_swm, str(WIM_SPLIT_CHUNK_MIB)]

    emit_log(f"$ {' '.join(cmd)}")
    emit_progress(pct_start, "Splitting large Windows image for FAT32…", "0%")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
    )
    cancel.set_proc(proc)
    pct_re = re.compile(r"(\d{1,3})%")
    tail_lines: list[str] = []
    buf = b""
    last_pct = -1

    try:
        assert proc.stdout is not None
        while True:
            cancel.check()
            chunk = proc.stdout.read(256)
            if not chunk:
                break
            buf += chunk
            parts = re.split(rb"[\r\n]+", buf)
            buf = parts.pop()
            for raw_line in parts:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                tail_lines.append(line)
                if len(tail_lines) > 20:
                    tail_lines.pop(0)
                m = pct_re.search(line)
                if m:
                    wim_pct = min(100, int(m.group(1)))
                    if wim_pct != last_pct:
                        last_pct = wim_pct
                        overall = pct_start + (pct_end - pct_start) * (wim_pct / 100.0)
                        emit_progress(
                            overall,
                            "Splitting large Windows image for FAT32…",
                            f"{wim_pct}%",
                        )
        rc = proc.wait()
    finally:
        cancel.set_proc(None)

    cancel.check()
    if rc != 0:
        err = " | ".join(tail_lines[-5:]) if tail_lines else f"exit code {rc}"
        raise WriterError(f"Failed to split install.wim: {err}")

    emit_progress(pct_end, "Splitting large Windows image for FAT32…", "100%")


def _get_dirty_kb() -> int:
    dirty = 0
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("Dirty:") or line.startswith("Writeback:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        dirty += int(parts[1])
    except OSError:
        pass
    return dirty


def _sync_with_progress(cancel: CancelState, pct_start: float, pct_end: float) -> None:
    """Flush kernel page cache to USB while updating progress so the UI never looks frozen."""
    initial_dirty = max(_get_dirty_kb(), 1)
    done_event = threading.Event()
    sync_err: list[BaseException] = []

    def _do_sync() -> None:
        try:
            os.sync()
        except BaseException as exc:  # pragma: no cover
            sync_err.append(exc)
        finally:
            done_event.set()

    t = threading.Thread(target=_do_sync, daemon=True)
    t.start()

    while not done_event.is_set():
        cancel.check()
        remaining = _get_dirty_kb()
        frac = 1.0 - min(1.0, remaining / initial_dirty)
        pct = pct_start + (pct_end - pct_start) * frac
        detail = (
            f"Writing remaining {format_bytes(remaining * 1024)} to USB — do not unplug"
            if remaining > 512
            else "Finishing disk writes — do not unplug"
        )
        emit_progress(pct, "Finalizing USB drive…", detail)
        done_event.wait(0.35)

    if sync_err:
        raise WriterError(f"Failed while flushing data to USB: {sync_err[0]}")
    emit_progress(pct_end, "Finalizing USB drive…", "All writes flushed")


def _verify_usb_boot_files(boot_mount: str, data_mount: str | None) -> None:
    """Confirm critical UEFI boot and Windows install files exist on the USB drive."""
    def _exists_ci(root: str, rel_parts: tuple[str, ...]) -> bool:
        cur = root
        for part in rel_parts:
            try:
                entries = os.listdir(cur)
            except OSError:
                return False
            matched = next((e for e in entries if e.lower() == part.lower()), None)
            if matched is None:
                return False
            cur = os.path.join(cur, matched)
        return os.path.isfile(cur)

    has_efi = (
        _exists_ci(boot_mount, ("efi", "boot", "bootx64.efi"))
        or _exists_ci(boot_mount, ("efi", "boot", "bootaa64.efi"))
        or _exists_ci(boot_mount, ("efi", "boot", "bootia32.efi"))
    )
    has_boot_wim = _exists_ci(boot_mount, ("sources", "boot.wim"))
    install_root = data_mount or boot_mount
    has_install = (
        _exists_ci(install_root, ("sources", "install.swm"))
        or _exists_ci(install_root, ("sources", "install.wim"))
        or _exists_ci(install_root, ("sources", "install.esd"))
    )

    if not (has_efi and has_boot_wim and has_install):
        raise WriterError(
            "Verification failed: expected Windows boot files were not found on the USB drive."
        )


def create_windows11_usb(
    iso_path: str,
    device_path: str,
    cancel: CancelState,
    allow_loop: bool = False,
    allow_test_iso: bool = False,
) -> None:
    """End-to-end creation of a bootable Windows 11 USB stick."""
    if os.geteuid() != 0:
        raise WriterError("Root privileges are required to write to a USB drive.")

    parted_bin = _find_tool("parted")
    mkfs_vfat_bin = _find_tool("mkfs.vfat", "mkfs.fat")
    mkfs_ntfs_bin = _find_tool("mkfs.ntfs")
    wimlib_bin = _find_tool("wimlib-imagex", "wimsplit")
    wipefs_bin = _find_tool("wipefs")
    mount_bin = _find_tool("mount")
    partprobe_bin = _find_tool("partprobe")
    udevadm_bin = _find_tool("udevadm")
    blockdev_bin = _find_tool("blockdev")

    missing = [
        name
        for name, path in (
            ("parted", parted_bin),
            ("dosfstools (mkfs.vfat)", mkfs_vfat_bin),
            ("util-linux (wipefs)", wipefs_bin),
            ("mount", mount_bin),
        )
        if not path
    ]
    if missing:
        raise WriterError(
            f"Missing required system tool(s): {', '.join(missing)}. "
            f"Install them with: {format_install_hint('all')}"
        )

    assert parted_bin and mkfs_vfat_bin and wipefs_bin and mount_bin

    emit_progress(1, "Checking ISO image and USB drive…")

    iso_real = os.path.realpath(iso_path)
    if not os.path.isfile(iso_real):
        raise WriterError(f"ISO file not found: {iso_path}")

    iso_size = os.path.getsize(iso_real)
    if not allow_test_iso and iso_size < MIN_ISO_SIZE_BYTES:
        raise WriterError(
            f"Selected file is too small ({format_bytes(iso_size)}) to be a Windows 11 ISO."
        )

    safe, reason = is_safe_target_device(device_path, allow_loop=allow_loop)
    if not safe:
        raise WriterError(reason)

    dev_real = os.path.realpath(device_path)
    disk_size = get_block_device_size(dev_real)
    emit_log(f"Target device: {dev_real} ({format_bytes(disk_size)})")
    emit_log(f"Source ISO: {iso_real} ({format_bytes(iso_size)})")

    iso_mount: str | None = None
    boot_mount: str | None = None
    data_mount: str | None = None

    try:
        # 1. Mount ISO read-only and inspect BEFORE wiping the USB stick
        emit_progress(3, "Inspecting Windows 11 ISO…")
        iso_mount = tempfile.mkdtemp(prefix="win11-iso-")
        _run_cmd([mount_bin, "-o", "loop,ro", iso_real, iso_mount], cancel)

        analysis = _analyze_windows_iso(iso_mount)
        strategy = _choose_strategy(analysis, wimlib_bin, mkfs_ntfs_bin)
        emit_log(
            f"ISO verified: {len(analysis.files)} files, {format_bytes(analysis.total_bytes)}; "
            f"strategy={strategy}"
        )

        # Verify USB capacity before touching anything on the drive
        if strategy == "dual_fat32_ntfs":
            boot_files = [
                (p, sz)
                for p, sz in analysis.files
                if not p.lower().startswith("sources/install.")
            ]
            boot_bytes = sum(sz for _, sz in boot_files)
            boot_part_mib = max(1200, math.ceil(boot_bytes / (1024 * 1024)) + 384)
            needed_bytes = (boot_part_mib * 1024 * 1024) + analysis.total_bytes + (256 * 1024 * 1024)
        else:
            boot_files = []
            boot_part_mib = 0
            needed_bytes = analysis.total_bytes + (128 * 1024 * 1024)

        if disk_size < needed_bytes:
            raise WriterError(
                f"USB drive is too small ({format_bytes(disk_size)}). "
                f"This Windows 11 ISO needs at least {format_bytes(needed_bytes)}."
            )

        # 2. Unmount any active partitions on the USB drive
        emit_progress(6, "Unmounting USB drive…")
        _unmount_device_partitions(dev_real, cancel)

        # 3. Wipe old signatures & partition table
        emit_progress(9, "Formatting USB drive…", "Clearing old partition table")
        _run_cmd([wipefs_bin, "-a", dev_real], cancel)
        with open(dev_real, "r+b", buffering=0) as raw_disk:
            raw_disk.write(b"\x00" * (1024 * 1024))
            raw_disk.flush()

        use_gpt = disk_size > MBR_MAX_DISK_BYTES
        label_type = "gpt" if use_gpt else "msdos"
        _run_cmd([parted_bin, "-s", dev_real, "mklabel", label_type], cancel)

        part1 = partition_path(dev_real, 1)
        part2 = partition_path(dev_real, 2)

        if strategy == "dual_fat32_ntfs":
            _run_cmd(
                [parted_bin, "-s", dev_real, "mkpart", "primary", "fat32", "1MiB", f"{boot_part_mib}MiB"],
                cancel,
            )
            _run_cmd(
                [parted_bin, "-s", dev_real, "mkpart", "primary", "ntfs", f"{boot_part_mib}MiB", "100%"],
                cancel,
            )
        else:
            _run_cmd(
                [parted_bin, "-s", dev_real, "mkpart", "primary", "fat32", "1MiB", "100%"],
                cancel,
            )

        if use_gpt:
            _run_cmd([parted_bin, "-s", dev_real, "set", "1", "msftdata", "on"], cancel)
        else:
            _run_cmd([parted_bin, "-s", dev_real, "set", "1", "boot", "on"], cancel)
            _run_cmd([parted_bin, "-s", dev_real, "set", "1", "lba", "on"], cancel)

        # Refresh kernel partition table
        if partprobe_bin:
            _run_cmd([partprobe_bin, dev_real], cancel, check=False)
        elif blockdev_bin:
            _run_cmd([blockdev_bin, "--rereadpt", dev_real], cancel, check=False)
        if udevadm_bin:
            _run_cmd([udevadm_bin, "settle", "--timeout=15"], cancel, check=False)

        _wait_for_block_node(part1)
        if strategy == "dual_fat32_ntfs":
            _wait_for_block_node(part2)

        # 4. Format filesystem(s)
        emit_progress(13, "Formatting USB drive…", "Creating FAT32 filesystem")
        vol_label = "WIN11_BOOT" if strategy == "dual_fat32_ntfs" else "WIN11"
        _run_cmd([mkfs_vfat_bin, "-F", "32", "-n", vol_label, part1], cancel)

        if strategy == "dual_fat32_ntfs":
            assert mkfs_ntfs_bin
            emit_progress(15, "Formatting USB drive…", "Creating NTFS data partition")
            _run_cmd([mkfs_ntfs_bin, "-f", "-L", "WIN11_DATA", part2], cancel)

        if udevadm_bin:
            _run_cmd([udevadm_bin, "settle", "--timeout=10"], cancel, check=False)
        # Defend against desktop automounters (KDE Solid / GNOME udisks2 / Nemo) grabbing the new partition
        time.sleep(0.5)
        _unmount_device_partitions(dev_real, cancel)

        # 5. Mount USB partition(s) and copy Windows 11 files
        boot_mount = tempfile.mkdtemp(prefix="win11-usb-boot-")
        mount_vfat_cmd = [mount_bin, "-t", "vfat", "-o", "utf8,shortname=mixed", part1, boot_mount]
        res_vfat = _run_cmd(mount_vfat_cmd, cancel, check=False)
        if res_vfat.returncode != 0:
            # Retry once in case a desktop automounter grabbed the partition between settle and mount
            time.sleep(0.5)
            _unmount_device_partitions(dev_real, cancel)
            _run_cmd(mount_vfat_cmd, cancel)

        if strategy == "single_fat32_direct":
            _copy_files(
                iso_mount,
                boot_mount,
                analysis.files,
                cancel,
                pct_start=16.0,
                pct_end=90.0,
                stage="Copying Windows 11 files…",
                total_expected=analysis.total_bytes,
            )

        elif strategy == "single_fat32_wimsplit":
            assert wimlib_bin and analysis.install_wim_rel
            wim_rel_lower = analysis.install_wim_rel.lower()
            regular_files = [(p, sz) for p, sz in analysis.files if p.lower() != wim_rel_lower]
            wim_size = next(sz for p, sz in analysis.files if p.lower() == wim_rel_lower)
            regular_bytes = sum(sz for _, sz in regular_files)

            # Proportion progress bar cleanly between regular copy and WIM splitting
            copy_span = 74.0  # 16% -> 90%
            reg_share = copy_span * (regular_bytes / max(analysis.total_bytes, 1))
            reg_share = max(8.0, min(copy_span - 15.0, reg_share))
            split_start = 16.0 + reg_share

            _copy_files(
                iso_mount,
                boot_mount,
                regular_files,
                cancel,
                pct_start=16.0,
                pct_end=split_start,
                stage="Copying Windows 11 files…",
                total_expected=analysis.total_bytes,
            )

            src_wim = os.path.join(iso_mount, analysis.install_wim_rel)
            dst_swm = os.path.join(boot_mount, os.path.dirname(analysis.install_wim_rel), "install.swm")
            _split_install_wim(
                wimlib_bin,
                src_wim,
                dst_swm,
                cancel,
                pct_start=split_start,
                pct_end=90.0,
            )

        elif strategy == "dual_fat32_ntfs":
            data_mount = tempfile.mkdtemp(prefix="win11-usb-data-")
            res_ntfs = _run_cmd([mount_bin, part2, data_mount], cancel, check=False)
            if res_ntfs.returncode != 0:
                _unmount_device_partitions(dev_real, cancel)
                # Fall back to Linux kernel native ntfs3 driver (available on Fedora without ntfs-3g)
                res_ntfs3 = _run_cmd([mount_bin, "-t", "ntfs3", part2, data_mount], cancel, check=False)
                if res_ntfs3.returncode != 0:
                    err = (res_ntfs3.stderr or res_ntfs.stderr or "").strip()
                    raise WriterError(f"Command failed (mount NTFS): {err}")

            boot_bytes = sum(sz for _, sz in boot_files)
            grand_total = boot_bytes + analysis.total_bytes
            boot_end = 16.0 + 74.0 * (boot_bytes / max(grand_total, 1))

            copied = _copy_files(
                iso_mount,
                boot_mount,
                boot_files,
                cancel,
                pct_start=16.0,
                pct_end=boot_end,
                stage="Copying UEFI boot files…",
                copied_offset=0,
                total_expected=grand_total,
            )
            _copy_files(
                iso_mount,
                data_mount,
                analysis.files,
                cancel,
                pct_start=boot_end,
                pct_end=90.0,
                stage="Copying Windows 11 installation image…",
                copied_offset=copied,
                total_expected=grand_total,
            )

        # 6. Verify files and flush buffers safely
        emit_progress(91, "Verifying boot files…")
        _verify_usb_boot_files(boot_mount, data_mount)

        _sync_with_progress(cancel, pct_start=92.0, pct_end=99.0)

        # 7. Clean unmount before declaring safe to remove
        emit_progress(99, "Ejecting cleanly…")
        _safe_umount_dir(data_mount)
        data_mount = _cleanup_dir(data_mount)
        _safe_umount_dir(boot_mount)
        boot_mount = _cleanup_dir(boot_mount)
        _safe_umount_dir(iso_mount)
        iso_mount = _cleanup_dir(iso_mount)
        _unmount_device_partitions(dev_real, cancel)

        emit_progress(100, "Complete!", "Bootable Windows 11 USB is ready.")
        emit(
            "done",
            message="Your bootable Windows 11 USB drive is ready! You can safely unplug it now.",
            strategy=strategy,
        )

    finally:
        _safe_umount_dir(data_mount)
        _cleanup_dir(data_mount)
        _safe_umount_dir(boot_mount)
        _cleanup_dir(boot_mount)
        _safe_umount_dir(iso_mount)
        _cleanup_dir(iso_mount)


def _cleanup_dir(path: str | None) -> None:
    if path and os.path.isdir(path):
        try:
            os.rmdir(path)
        except OSError:
            pass
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a bootable Windows 11 USB stick.")
    parser.add_argument("--iso", required=True, help="Path to the Windows 11 .iso file")
    parser.add_argument("--device", required=True, help="Target USB block device (e.g. /dev/sdb)")
    parser.add_argument(
        "--allow-loop",
        action="store_true",
        help=argparse.SUPPRESS,  # Automated testing only
    )
    parser.add_argument(
        "--allow-test-iso",
        action="store_true",
        help=argparse.SUPPRESS,  # Automated testing only
    )
    args = parser.parse_args(argv)

    cancel = CancelState()

    def _handle_signal(_signum: int, _frame: object) -> None:
        cancel.request_cancel()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    # Allow an unprivileged parent GUI (across pkexec) to trigger clean cancellation
    # by writing "cancel\n" to stdin without needing permission to signal root.
    if not sys.stdin.isatty():
        def _watch_stdin() -> None:
            try:
                for line in sys.stdin:
                    if line.strip().lower() == "cancel":
                        cancel.request_cancel()
                        break
            except OSError:
                pass

        threading.Thread(target=_watch_stdin, daemon=True).start()

    try:
        create_windows11_usb(
            iso_path=args.iso,
            device_path=args.device,
            cancel=cancel,
            allow_loop=args.allow_loop,
            allow_test_iso=args.allow_test_iso,
        )
        return 0
    except CancelledError as exc:
        emit("cancelled", message=str(exc))
        return 130
    except WriterError as exc:
        emit("error", message=str(exc))
        return 1
    except Exception as exc:  # pragma: no cover
        emit("error", message=f"Unexpected error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
