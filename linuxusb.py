"""Linux helpers: root check, USB disk list, Ventoy install, mount and unmount."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

from usbcommon import UsbDisk

Log = Callable[[str], None]
Status = Callable[[str], None]
Progress = Callable[[float], None]

# Mount points that belong to the running system. A disk with one of these is not offered.
_SYSTEM_MOUNTS = {"/", "/boot", "/boot/efi", "/home", "/usr", "/var"}


def needs_admin() -> bool:
    return True


def is_admin() -> bool:
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


def relaunch_as_admin() -> bool:
    """Restart the app as root through pkexec. This shows the desktop password prompt."""
    if shutil.which("pkexec") is None:
        return False
    if getattr(sys, "frozen", False):
        exe, args = sys.executable, sys.argv[1:]
    else:
        exe, args = sys.executable, [str(Path(sys.argv[0]).resolve()), *sys.argv[1:]]
    env_args = ["env"]
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR"):
        if key in os.environ:
            env_args.append(f"{key}={os.environ[key]}")
    try:
        subprocess.Popen(
            ["pkexec", *env_args, exe, *args],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False


def can_install_ventoy() -> bool:
    return True


def ventoy_suffix() -> str:
    return "linux.tar.gz"


def _run(cmd: list[str], timeout: int = 120, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, **kwargs)


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _lsblk(args: list[str]) -> list[dict]:
    proc = _run(
        [
            "lsblk",
            "-J",
            "-b",
            "-o",
            "NAME,PATH,SIZE,MODEL,TRAN,RM,TYPE,MOUNTPOINT,FSTYPE",
            *args,
        ],
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "lsblk failed")
    try:
        return json.loads(proc.stdout or "{}").get("blockdevices") or []
    except ValueError as exc:
        raise RuntimeError("Could not read the output of lsblk.") from exc


def _walk(node: dict):
    yield node
    for child in node.get("children") or []:
        yield from _walk(child)


def list_usb_disks() -> list[UsbDisk]:
    """List USB disks. Disks that hold the running system are skipped."""
    disks: list[UsbDisk] = []
    for index, top in enumerate(_lsblk([])):
        if top.get("type") != "disk":
            continue
        transport = str(top.get("tran") or "").lower()
        removable = str(top.get("rm", "")).lower() in ("1", "true")
        if transport != "usb" and not removable:
            continue
        nodes = list(_walk(top))
        mounts = {str(node.get("mountpoint") or "") for node in nodes[1:]}
        if mounts & _SYSTEM_MOUNTS or any(node.get("fstype") == "swap" for node in nodes[1:]):
            continue
        drive = ""
        for node in nodes[1:]:
            if node.get("mountpoint"):
                drive = str(node["mountpoint"])
                break
        model = str(top.get("model") or "").strip() or str(top.get("name") or "USB disk")
        device = str(top.get("path") or f"/dev/{top.get('name')}")
        disks.append(UsbDisk(number=index, model=model, size=_int(top.get("size")), drive=drive, device=device))
    return disks


def install_ventoy(ventoy_root: Path, disk: UsbDisk, log: Log, status: Status, progress: Progress) -> None:
    """Install Ventoy on a whole disk device. This erases the disk."""
    script = next(ventoy_root.rglob("Ventoy2Disk.sh"), None)
    if script is None:
        raise RuntimeError("Ventoy2Disk.sh is missing from the Ventoy archive.")
    if not is_admin():
        raise RuntimeError("Root rights are needed to install Ventoy. Start the app with pkexec or sudo.")
    cmd = ["sh", script.name, "-I", disk.device]
    log(f"Running {' '.join(cmd)}")
    status("Installing the boot loader. This erases the USB stick ...")
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(script.parent),
            input=b"y\ny\ny\n",
            capture_output=True,
            timeout=900,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Ventoy install timed out.") from exc
    output = (proc.stdout or b"").decode("utf-8", "replace") + (proc.stderr or b"").decode("utf-8", "replace")
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    for line in lines[-8:]:
        log(f"  {line}")
    if proc.returncode != 0 or "successfully finished" not in output:
        detail = " | ".join(lines[-6:])
        raise RuntimeError("Ventoy could not be installed on the USB stick." + (f" Log: {detail}" if detail else ""))
    progress(100.0)
    log("Ventoy was installed on the USB stick.")


def _partitions_for(device: str) -> list[dict]:
    name = Path(device).name
    for top in _lsblk([]):
        if top.get("path") == device or top.get("name") == name:
            return [node for node in (top.get("children") or []) if node.get("type") == "part"]
    return []


def find_or_mount_root(disk: UsbDisk) -> Path | None:
    """Mount the big (Ventoy data) partition and return its mount point. None when not ready."""
    parts = _partitions_for(disk.device)
    big = [part for part in parts if _int(part.get("size")) > 100 * 1024 * 1024]
    if not big:
        return None
    part = max(big, key=lambda item: _int(item.get("size")))
    if part.get("mountpoint"):
        return Path(str(part["mountpoint"]))
    part_path = str(part.get("path") or f"/dev/{part.get('name')}")
    if not Path(part_path).exists():
        return None
    if not is_admin():
        raise RuntimeError("Root rights are needed to mount the USB stick.")
    mount_dir = Path(tempfile.gettempdir()) / f"linux-usb-builder-{part.get('name')}"
    mount_dir.mkdir(parents=True, exist_ok=True)
    proc = _run(["mount", part_path, str(mount_dir)], timeout=120)
    if proc.returncode != 0:
        # A desktop automounter may have mounted the partition in the meantime.
        for item in _partitions_for(disk.device):
            if item.get("mountpoint"):
                return Path(str(item["mountpoint"]))
        raise RuntimeError(proc.stderr.strip() or f"Could not mount {part_path}.")
    return mount_dir


def finish_usb(disk: UsbDisk, root: Path) -> bool:
    """Write all data to the USB stick and unmount it."""
    try:
        os.sync()
    except (AttributeError, OSError):
        pass
    proc = _run(["umount", str(root)], timeout=300)
    if proc.returncode == 0 and str(root).startswith(str(Path(tempfile.gettempdir()))):
        try:
            root.rmdir()
        except OSError:
            pass
    return proc.returncode == 0
