"""macOS helpers.

Ventoy has no macOS installer, so this backend does not install Ventoy. It works
with a USB stick that already has Ventoy on it (made once with the Windows or
Linux app): it lists external disks, mounts the Ventoy data partition, and
unmounts the stick at the end.
"""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
from pathlib import Path
from typing import Callable

from usbcommon import UsbDisk

Log = Callable[[str], None]
Status = Callable[[str], None]
Progress = Callable[[float], None]


def needs_admin() -> bool:
    return False


def is_admin() -> bool:
    return True


def relaunch_as_admin() -> bool:
    return False


def can_install_ventoy() -> bool:
    return False


def ventoy_suffix() -> str:
    return "linux.tar.gz"


def _run(cmd: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout)


def _plist(cmd: list[str]) -> dict:
    proc = _run(cmd)
    if proc.returncode != 0:
        message = proc.stderr.decode("utf-8", "replace").strip() or f"{cmd[0]} failed."
        raise RuntimeError(message)
    try:
        return plistlib.loads(proc.stdout)
    except Exception as exc:
        raise RuntimeError(f"Could not read the output of {cmd[0]}.") from exc


def _partition_info(ident: str) -> dict:
    info = _plist(["diskutil", "info", "-plist", ident])
    return {
        "identifier": str(info.get("DeviceIdentifier", ident)),
        "node": str(info.get("DeviceNode", f"/dev/{ident}")),
        "size": int(info.get("TotalSize") or info.get("Size") or 0),
        "volume": str(info.get("VolumeName", "") or ""),
        "mount": str(info.get("MountPoint", "") or ""),
        "content": str(info.get("Content", "") or ""),
    }


def _external_entries() -> list[dict]:
    data = _plist(["diskutil", "list", "-plist", "external"])
    return list(data.get("AllDisksAndPartitions") or [])


def _parts(entry: dict) -> list[dict]:
    idents = [str(part.get("DeviceIdentifier")) for part in (entry.get("Partitions") or []) if part.get("DeviceIdentifier")]
    return [_partition_info(ident) for ident in idents]


def list_usb_disks() -> list[UsbDisk]:
    """List external physical disks, skipping any disk that holds the system."""
    disks: list[UsbDisk] = []
    for index, entry in enumerate(_external_entries()):
        ident = str(entry.get("DeviceIdentifier", ""))
        if not re.fullmatch(r"disk\d+", ident):
            continue
        parts = _parts(entry)
        if any(part["mount"] == "/" for part in parts):
            continue
        info = _plist(["diskutil", "info", "-plist", ident])
        model = str(info.get("MediaName") or info.get("DeviceNode") or ident).strip()
        size = int(info.get("TotalSize") or info.get("Size") or entry.get("Size") or 0)
        drive = next((part["mount"] for part in parts if part["mount"]), "")
        disks.append(UsbDisk(number=index, model=model, size=size, drive=drive, device=f"/dev/{ident}"))
    return disks


def _ventoy_partitions(disk: UsbDisk) -> tuple[dict, dict] | None:
    """Return (boot partition, data partition) when the disk has Ventoy on it."""
    for entry in _external_entries():
        if f"/dev/{entry.get('DeviceIdentifier', '')}" != disk.device:
            continue
        parts = _parts(entry)
        boot = next((part for part in parts if "VTOYEFI" in part["volume"].upper()), None)
        if boot is None:
            return None
        data = [part for part in parts if part is not boot and part["size"] > 100 * 1024 * 1024]
        if not data:
            return None
        return boot, max(data, key=lambda part: part["size"])
    return None


def find_or_mount_root(disk: UsbDisk) -> Path | None:
    """Mount the Ventoy data partition and return its mount point. None when the disk has no Ventoy."""
    found = _ventoy_partitions(disk)
    if found is None:
        return None
    _boot, data = found
    if data["mount"]:
        return Path(data["mount"])
    proc = _run(["diskutil", "mount", data["node"]], timeout=120)
    if proc.returncode != 0:
        message = proc.stderr.decode("utf-8", "replace").strip() or "Could not mount the Ventoy data partition."
        raise RuntimeError(message)
    info = _plist(["diskutil", "info", "-plist", data["identifier"]])
    mount = str(info.get("MountPoint", "") or "")
    return Path(mount) if mount else None


def install_ventoy(ventoy_root: Path, disk: UsbDisk, log: Log, status: Status, progress: Progress) -> None:
    raise RuntimeError("Ventoy cannot be installed from macOS.")


def finish_usb(disk: UsbDisk, root: Path) -> bool:
    """Write all data to the USB stick and unmount it."""
    try:
        os.sync()
    except (AttributeError, OSError):
        pass
    proc = _run(["diskutil", "unmountDisk", disk.device], timeout=300)
    if proc.returncode != 0:
        proc = _run(["diskutil", "unmount", str(root)], timeout=120)
    return proc.returncode == 0
