"""Pick the USB backend for the current operating system."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable

from usbcommon import UsbDisk, same_disk  # noqa: F401  (same_disk is re-exported for builder)

if sys.platform == "win32":
    import winusb as _backend
elif sys.platform.startswith("linux"):
    import linuxusb as _backend
elif sys.platform == "darwin":
    import macusb as _backend
else:
    _backend = None


def _pick():
    if _backend is None:
        raise RuntimeError(f"This operating system is not supported: {sys.platform}")
    return _backend


def platform_name() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "macos"
    return sys.platform


def supported() -> bool:
    return _backend is not None


def needs_admin() -> bool:
    return bool(_pick().needs_admin())


def is_admin() -> bool:
    return bool(_pick().is_admin())


def relaunch_as_admin() -> bool:
    return bool(_pick().relaunch_as_admin())


def can_install_ventoy() -> bool:
    return bool(_pick().can_install_ventoy())


def ventoy_suffix() -> str:
    return str(_pick().ventoy_suffix())


def list_usb_disks() -> list[UsbDisk]:
    return _pick().list_usb_disks()


def install_ventoy(
    ventoy_root: Path,
    disk: UsbDisk,
    log: Callable[[str], None],
    status: Callable[[str], None],
    progress: Callable[[float], None],
) -> None:
    _pick().install_ventoy(ventoy_root, disk, log, status, progress)


def find_or_mount_root(disk: UsbDisk) -> Path | None:
    return _pick().find_or_mount_root(disk)


def finish_usb(disk: UsbDisk, root: Path) -> bool:
    return bool(_pick().finish_usb(disk, root))
