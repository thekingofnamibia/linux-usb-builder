"""Windows helpers: admin rights, USB disk list, Ventoy install, cache flush."""

from __future__ import annotations

import ctypes
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from usbcommon import UsbDisk

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

Log = Callable[[str], None]
Status = Callable[[str], None]
Progress = Callable[[float], None]


def needs_admin() -> bool:
    return True


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    """Restart this app with administrator rights. True when the UAC prompt was shown."""
    script = Path(sys.argv[0]).resolve()
    if getattr(sys, "frozen", False):
        exe = str(script)
        args = sys.argv[1:]
    else:
        exe = sys.executable
        args = [str(script), *sys.argv[1:]]
    params = subprocess.list2cmdline(args)
    result = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, str(script.parent), 1)
    return result > 32


def can_install_ventoy() -> bool:
    return True


def ventoy_suffix() -> str:
    return "windows.zip"


def _run_powershell(script: str, timeout: int = 120) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8-sig") as handle:
        handle.write("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n$ErrorActionPreference = 'Stop'\n")
        handle.write(script)
        script_path = Path(handle.name)
    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    finally:
        script_path.unlink(missing_ok=True)
    if proc.returncode != 0:
        message = (proc.stderr or proc.stdout).strip() or f"PowerShell failed with code {proc.returncode}."
        raise RuntimeError(message)
    return proc.stdout.strip()


_LIST_SCRIPT = r"""
$rows = @()
foreach ($disk in @(Get-Disk | Where-Object { $_.BusType -eq 'USB' })) {
    $letter = ''
    foreach ($p in @(Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue)) {
        if ($p.DriveLetter) { $letter = [string]$p.DriveLetter; break }
    }
    $rows += [pscustomobject]@{
        number = [int]$disk.Number
        model  = [string]$disk.FriendlyName
        size   = [int64]$disk.Size
        drive  = $letter
    }
}
ConvertTo-Json -InputObject @($rows) -Compress
"""


def list_usb_disks() -> list[UsbDisk]:
    """List the USB disks that are connected right now."""
    text = _run_powershell(_LIST_SCRIPT)
    if not text:
        return []
    data = json.loads(text)
    if isinstance(data, dict):
        data = [data]
    disks = [
        UsbDisk(
            number=int(row["number"]),
            model=str(row["model"]).strip(),
            size=int(row["size"]),
            drive=str(row.get("drive") or ""),
            device="",
        )
        for row in data
    ]
    disks.sort(key=lambda disk: (disk.drive == "", disk.number))
    return disks


_VOLUME_SCRIPT = r"""
$n = __DISK__
$parts = @(Get-Partition -DiskNumber $n -ErrorAction SilentlyContinue | Where-Object { $_.Size -gt 100MB } | Sort-Object Size -Descending)
if ($parts.Count -eq 0) { exit 0 }
$target = $parts[0]
if (-not $target.DriveLetter -and __ASSIGN__) {
    $used = @(Get-Partition | Where-Object { $_.DriveLetter } | ForEach-Object { [string]$_.DriveLetter })
    $free = @('Z','Y','X','W','V','U','T','S','R','Q','P','O','N','M') | Where-Object { $used -notcontains $_ } | Select-Object -First 1
    if ($free) {
        Set-Partition -DiskNumber $n -PartitionNumber $target.PartitionNumber -NewDriveLetter $free
        Start-Sleep -Milliseconds 700
        $target = Get-Partition -DiskNumber $n -PartitionNumber $target.PartitionNumber
    }
}
if ($target.DriveLetter) { Write-Output ([string]$target.DriveLetter) }
"""


def data_volume_for_disk(disk_number: int, assign: bool = True) -> str | None:
    """Return the drive letter of the big (data) partition on a disk. Assigns one if needed."""
    script = _VOLUME_SCRIPT.replace("__DISK__", str(int(disk_number))).replace(
        "__ASSIGN__", "$true" if assign else "$false"
    )
    text = _run_powershell(script, timeout=60)
    letter = text.strip()[:1]
    return letter if letter.isalpha() else None


def install_ventoy(ventoy_root: Path, disk: UsbDisk, log: Log, status: Status, progress: Progress) -> None:
    """Install Ventoy on a physical disk. This erases the whole disk."""
    exe = ventoy_root / "Ventoy2Disk.exe"
    if not exe.exists():
        found = next(ventoy_root.rglob("Ventoy2Disk.exe"), None)
        if found is None:
            raise RuntimeError("Ventoy2Disk.exe is missing from the Ventoy archive.")
        exe = found

    work = Path(tempfile.mkdtemp(prefix="ventoy-cli-"))
    cmd = [str(exe), "VTOYCLI", "/I", f"/PhyDrive:{disk.number}", "/FS:exFAT"]
    log(f"Running Ventoy2Disk.exe {' '.join(cmd[1:])}")
    status("Installing the boot loader. This erases the USB stick ...")
    done_file = work / "cli_done.txt"
    percent_file = work / "cli_percent.txt"
    log_file = work / "cli_log.txt"
    result: str | None = None
    try:
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(work),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError as exc:
            raise RuntimeError(f"Could not start Ventoy2Disk.exe: {exc}") from exc

        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            if done_file.exists():
                text = done_file.read_text(encoding="utf-8", errors="ignore").strip()
                if text in ("0", "1"):
                    result = text
                    break
            if percent_file.exists():
                try:
                    value = float(percent_file.read_text(encoding="utf-8", errors="ignore").strip())
                    progress(max(0.0, min(100.0, value)))
                except ValueError:
                    pass
            if proc.poll() is not None:
                time.sleep(0.7)
                if done_file.exists():
                    text = done_file.read_text(encoding="utf-8", errors="ignore").strip()
                    if text in ("0", "1"):
                        result = text
                break
            time.sleep(0.3)

        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()

        if result == "0":
            progress(100.0)
            log("Ventoy was installed on the USB stick.")
            return

        details = ""
        if log_file.exists():
            lines = [
                line.strip()
                for line in log_file.read_text(encoding="utf-8", errors="replace").splitlines()
                if line.strip()
            ]
            if lines:
                details = " Log: " + " | ".join(lines[-6:])
        if result is None:
            raise RuntimeError("Ventoy did not finish. It may have been blocked or closed early." + details)
        raise RuntimeError("Ventoy could not be installed on the USB stick." + details)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def find_or_mount_root(disk: UsbDisk) -> Path | None:
    """Return the drive root of the Ventoy data partition, assigning a letter if needed."""
    letter = data_volume_for_disk(disk.number, assign=True)
    if not letter:
        return None
    root = Path(f"{letter}:/")
    return root if root.exists() else None


def flush_volume(letter: str) -> bool:
    """Ask Windows to write all cached data to the USB stick."""
    clean = letter.strip().rstrip(":").upper()[:1]
    if not clean.isalpha():
        return False
    try:
        _run_powershell(f"Write-VolumeCache -DriveLetter '{clean}'", timeout=300)
        return True
    except Exception:
        return False


def finish_usb(disk: UsbDisk, root: Path) -> bool:
    letter = root.drive.rstrip(":\\/")
    return flush_volume(letter)
