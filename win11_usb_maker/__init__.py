"""Win11 USB Maker — Simple bootable Windows 11 USB creator for Fedora & Linux."""

from __future__ import annotations

import os
from pathlib import Path

__version__ = "1.1.0"
APP_NAME = "Win11 USB Maker"
APP_ID = "com.win11usbmaker.app"


def read_os_release(path: str | Path = "/etc/os-release") -> dict[str, str]:
    """Parse key=value pairs from an os-release file."""
    info: dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                info[key.strip()] = value
    except OSError:
        pass
    return info


def is_fedora_like(os_release: dict[str, str] | None = None) -> bool:
    """Return True on Fedora, RHEL, CentOS, Rocky, AlmaLinux, or Nobara."""
    info = os_release if os_release is not None else read_os_release()
    distro_id = info.get("ID", "").lower()
    id_like = info.get("ID_LIKE", "").lower().split()
    rpm_family = {"fedora", "rhel", "centos", "rocky", "almalinux", "nobara", "bazzite"}
    return distro_id in rpm_family or any(tok in rpm_family for tok in id_like)


def get_distro_name(os_release: dict[str, str] | None = None) -> str:
    """Return a clean human-readable distro name (e.g. 'Fedora', 'Linux Mint', 'Linux')."""
    info = os_release if os_release is not None else read_os_release()
    distro_id = info.get("ID", "").lower()
    if distro_id == "fedora":
        return "Fedora"
    name = info.get("NAME") or info.get("PRETTY_NAME") or "Linux"
    return name.strip() or "Linux"


def format_install_hint(kind: str, os_release: dict[str, str] | None = None) -> str:
    """Return the native package install command for the current distribution."""
    fedora = is_fedora_like(os_release)
    if fedora:
        commands = {
            "wim": "sudo dnf install wimlib-utils",
            "all": "sudo dnf install parted dosfstools wimlib-utils ntfsprogs",
            "polkit": "sudo dnf install polkit",
        }
    else:
        commands = {
            "wim": "sudo apt install wimtools",
            "all": "sudo apt install parted dosfstools wimtools ntfs-3g",
            "polkit": "sudo apt install pkexec",
        }
    return commands.get(kind, commands["all"])


def is_wayland_session() -> bool:
    """Return True if the current desktop session is running on Wayland."""
    return (
        os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
        or bool(os.environ.get("WAYLAND_DISPLAY"))
    )
