"""Shared USB disk description used by all operating system backends."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class UsbDisk:
    number: int       # disk index (Windows physical disk number, Linux/macOS list index)
    model: str
    size: int         # bytes
    drive: str        # drive letter (Windows) or mount point (Linux/macOS), or ""
    device: str       # whole-disk path on Linux/macOS (/dev/sdb, /dev/disk4), "" on Windows

    @property
    def label(self) -> str:
        if self.device:
            where = f"{self.device} — "
        elif self.drive:
            where = f"{self.drive}: "
        else:
            where = ""
        return f"{where}{self.model} — {self.size / 1e9:.1f} GB"


def same_disk(first: UsbDisk, second: UsbDisk) -> bool:
    """True when both describe the same physical disk."""
    if first.device or second.device:
        return first.device == second.device
    return first.number == second.number
