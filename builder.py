"""Build a multi-ISO bootable USB stick: download ISOs, install Ventoy, copy ISOs."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import systemusb
from catalog import Distro, IsoInfo, Variant, resolve_distro
from http_util import (
    Cancelled,
    DownloadError,
    download_file,
    fetch_text,
    final_url,
    md5_file,
    sha256_file,
    sha_from_text,
)
from usbcommon import UsbDisk, same_disk


def _app_dir() -> Path:
    """Folder for the download cache. Next to the app, or the user data folder on macOS."""
    if getattr(sys, "frozen", False):
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "LinuxUsbBuilder"
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CACHE_DIR = _app_dir() / "cache"
ISO_CACHE = CACHE_DIR / "iso"
VENTOY_CACHE = CACHE_DIR / "ventoy"
CUSTOM_DISTROS_FILE = _app_dir() / "custom_distros.json"

USB_OVERHEAD_BYTES = 256 * 1024 * 1024  # boot loader and filesystem need some space
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

Log = Callable[[str], None]
Status = Callable[[str], None]
Progress = Callable[[float], None]


class BuildError(Exception):
    """A build step failed and the message is safe to show to the user."""


def format_size(size: float) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    return f"{value:.1f} TB"


# ---------------------------------------------------------------- Ventoy


@dataclass(frozen=True)
class VentoyRelease:
    version: str
    archive_name: str
    archive_url: str
    sha256: str


def resolve_ventoy(suffix: str | None = None) -> VentoyRelease:
    """Find the latest Ventoy release for this system on GitHub."""
    suffix = suffix or systemusb.ventoy_suffix()
    page = final_url("https://github.com/ventoy/Ventoy/releases/latest")
    match = re.search(r"/tag/v?([\d.]+)$", page)
    if not match:
        raise BuildError("Could not find the latest Ventoy release.")
    version = match.group(1)
    archive_name = f"ventoy-{version}-{suffix}"
    base = f"https://github.com/ventoy/Ventoy/releases/download/v{version}/"
    sha = sha_from_text(fetch_text(base + "sha256.txt"), archive_name)
    return VentoyRelease(version, archive_name, base + archive_name, sha)


def _extract_archive(archive: Path, root: Path) -> None:
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    root_resolved = root.resolve()
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                target = (root / member.filename).resolve()
                if root_resolved not in target.parents and target != root_resolved:
                    raise BuildError("The Ventoy archive has an unsafe path.")
            zf.extractall(root)
        return
    with tarfile.open(archive) as tf:
        for member in tf.getmembers():
            target = (root / member.name).resolve()
            if root_resolved not in target.parents and target != root_resolved:
                raise BuildError("The Ventoy archive has an unsafe path.")
        try:
            tf.extractall(root, filter="data")
        except TypeError:
            tf.extractall(root)


def ensure_ventoy(log: Log, status: Status, progress: Progress, cancel: threading.Event) -> Path:
    """Download and unpack Ventoy for this system. Returns the unpacked folder."""
    try:
        release = resolve_ventoy()
    except BuildError:
        raise
    except Exception as exc:
        raise BuildError(f"Could not look up the Ventoy release: {exc}") from exc

    root = VENTOY_CACHE / release.archive_name
    ready = root / ".ready"
    if ready.exists():
        log(f"Ventoy {release.version} is already downloaded.")
        return root

    VENTOY_CACHE.mkdir(parents=True, exist_ok=True)
    archive = VENTOY_CACHE / "archives" / release.archive_name
    have_archive = False
    if archive.exists():
        try:
            have_archive = sha256_file(archive) == release.sha256
        except OSError:
            have_archive = False
    if not have_archive:
        status(f"Downloading Ventoy {release.version} ...")

        def on_bytes(done: int, total: int) -> None:
            progress(100.0 * done / total if total else 0.0)

        try:
            download_file(release.archive_url, archive, release.sha256, on_bytes, cancel)
        except Cancelled:
            raise
        except Exception as exc:
            raise BuildError(f"Download of Ventoy failed: {exc}") from exc

    try:
        _extract_archive(archive, root)
    except BuildError:
        raise
    except Exception as exc:
        raise BuildError(f"Could not unpack the Ventoy archive: {exc}") from exc
    ready.write_text(release.archive_name, encoding="utf-8")
    log(f"Ventoy {release.version} is ready.")
    return root


# ---------------------------------------------------------------- ISO cache


def _marker_path(iso_path: Path) -> Path:
    return iso_path.with_name(iso_path.name + ".verified.json")


def _save_marker(iso_path: Path, info: IsoInfo) -> None:
    try:
        _marker_path(iso_path).write_text(
            json.dumps({"sha256": info.sha256, "md5": info.md5, "size": iso_path.stat().st_size}),
            encoding="utf-8",
        )
    except OSError:
        pass


def _expected_digest(info: IsoInfo) -> tuple[str, str]:
    """The one checksum to check for this ISO: SHA256 when given, else MD5, else none."""
    if info.sha256:
        return "sha256", info.sha256
    if info.md5:
        return "md5", info.md5
    return "", ""


def cached_iso(info: IsoInfo) -> Path | None:
    """Return the cached ISO when it exists and was already verified for this checksum."""
    path = ISO_CACHE / info.filename
    if not path.exists():
        return None
    marker = _marker_path(path)
    if not marker.exists():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if (
            data.get("sha256") == info.sha256
            and data.get("md5", "") == info.md5
            and data.get("size") == path.stat().st_size
        ):
            return path
    except (OSError, ValueError):
        pass
    return None


def ensure_iso(info: IsoInfo, log: Log, status: Status, progress: Progress, cancel: threading.Event) -> Path:
    """Return a verified local copy of the ISO, downloading it when needed."""
    path = ISO_CACHE / info.filename
    if cached_iso(info):
        log(f"{info.filename} is already downloaded.")
        return path

    ISO_CACHE.mkdir(parents=True, exist_ok=True)
    # Most distros give a SHA256. Tiny Core gives only an MD5. Custom ISOs may give neither.
    digest_kind, expected = _expected_digest(info)
    if path.exists():
        status(f"Checking the cached copy of {info.filename} ...")
        intact = False
        try:
            if digest_kind == "sha256":
                actual = sha256_file(path)
            elif digest_kind == "md5":
                actual = md5_file(path)
            else:
                actual = ""
            intact = bool(expected) and path.stat().st_size == info.size and actual == expected
        except OSError:
            intact = False
        if intact:
            _save_marker(path, info)
            log(f"{info.filename} is already downloaded and verified.")
            return path
        log(f"The cached copy of {info.filename} is damaged. Downloading it again.")
        path.unlink(missing_ok=True)

    status(f"Downloading {info.filename} ...")
    if not digest_kind:
        log(f"No checksum was given for {info.filename}. The checksum check is skipped for this file.")

    def on_bytes(done: int, total: int) -> None:
        progress(100.0 * done / total if total else 0.0)

    try:
        # Pass only the chosen checksum, so an extra unused hash never blocks the download.
        download_file(
            info.url,
            path,
            info.sha256 if digest_kind == "sha256" else None,
            on_bytes,
            cancel,
            expected_md5=info.md5 if digest_kind == "md5" else None,
        )
    except Cancelled:
        raise
    except DownloadError as exc:
        raise BuildError(f"Download of {info.filename} failed: {exc}") from exc
    except Exception as exc:
        raise BuildError(f"Download of {info.filename} failed: {exc}") from exc
    _save_marker(path, info)
    if digest_kind == "sha256":
        log(f"Downloaded {info.filename} and checked its SHA256.")
    elif digest_kind == "md5":
        log(f"Downloaded {info.filename} and checked its MD5.")
    else:
        log(f"Downloaded {info.filename}. Its checksum was not checked.")
    return path


# ---------------------------------------------------------------- USB copy


def _wait_for_volume(disk: UsbDisk, log: Log, status: Status) -> Path:
    status("Waiting for the USB stick to be ready ...")
    deadline = time.monotonic() + 60
    last_error = ""
    while time.monotonic() < deadline:
        try:
            root = systemusb.find_or_mount_root(disk)
            if root is not None:
                return root
        except Exception as exc:
            last_error = str(exc)
        time.sleep(1.0)
    message = "The USB stick did not come back after Ventoy was installed."
    if last_error:
        message += f" Last error: {last_error}"
    raise BuildError(message)


def copy_iso(
    src: Path,
    iso_dir: Path,
    log: Log,
    status: Status,
    progress: Progress,
    cancel: threading.Event,
) -> Path:
    """Copy one ISO to the USB stick and report progress in percent."""
    dst = iso_dir / src.name
    total = src.stat().st_size
    part = dst.with_name(dst.name + ".part")
    status(f"Copying {src.name} to the USB stick ...")
    done = 0
    last = time.monotonic()
    try:
        with open(src, "rb") as source, open(part, "wb") as target:
            while True:
                if cancel.is_set():
                    raise Cancelled()
                buf = source.read(4 * 1024 * 1024)
                if not buf:
                    break
                target.write(buf)
                done += len(buf)
                now = time.monotonic()
                if now - last > 0.25 or done == total:
                    last = now
                    progress(100.0 * done / total if total else 0.0)
            target.flush()
            os.fsync(target.fileno())
        if done != total:
            raise BuildError(f"The copy of {src.name} stopped early.")
        part.replace(dst)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    progress(100.0)
    log(f"Copied {src.name} to the USB stick.")
    return dst


def write_boot_menu(usb_root: Path, infos: list[IsoInfo], log: Log) -> None:
    """Write ventoy/ventoy.json so the boot menu shows short, clear distro names."""
    config = {
        "control": [{"VTOY_DEFAULT_SEARCH_ROOT": "/ISO"}],
        "menu_alias": [
            {"image": f"/ISO/{info.filename}", "alias": info.menu_label} for info in infos
        ],
    }
    folder = usb_root / "ventoy"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ventoy.json").write_text(
        json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    log("Wrote the boot menu (ventoy/ventoy.json).")


# ---------------------------------------------------------------- Build


def build_usb(
    disk: UsbDisk,
    selections: list[tuple[Distro, Variant]],
    known: dict[str, IsoInfo],
    log: Log,
    status: Status,
    progress: Progress,
    cancel: threading.Event,
) -> list[IsoInfo]:
    """Download the chosen distro variants and turn disk into a Ventoy stick. Returns the ISO list."""
    if not selections:
        raise BuildError("Choose at least one distro.")
    if not systemusb.supported():
        raise BuildError(f"This operating system is not supported: {sys.platform}")

    status("Looking up the newest ISO files ...")
    infos: list[IsoInfo] = []
    for distro, variant in selections:
        info = known.get(distro.id)
        if info is None:
            try:
                info = resolve_distro(distro, variant)
            except Exception as exc:
                raise BuildError(
                    f"Could not find the newest {distro.name} ({variant.label}) ISO ({exc}). "
                    "Check the internet connection and try again."
                ) from exc
            log(f"{distro.name} — {variant.label}: {info.filename} ({format_size(info.size)})")
        infos.append(info)

    current = [item for item in systemusb.list_usb_disks() if same_disk(item, disk)]
    if not current:
        raise BuildError("The selected USB stick is no longer connected. Reconnect it, click Refresh, and try again.")
    disk = current[0]

    total = sum(info.size for info in infos)
    if total > disk.size - USB_OVERHEAD_BYTES:
        raise BuildError(
            f"The selected ISOs need {format_size(total)}, but the USB stick only has "
            f"{format_size(disk.size)}. Pick fewer distros or use a bigger stick."
        )

    missing = sum(info.size for info in infos if cached_iso(info) is None)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(CACHE_DIR).free
    if missing > free:
        raise BuildError(
            f"The download cache needs {format_size(missing)} more space, but only "
            f"{format_size(free)} is free on this computer."
        )
    log(f"{len(infos)} ISO(s) selected, total {format_size(total)}.")

    can_install = systemusb.can_install_ventoy()
    steps = 5 if can_install else 4

    # Download the ISO files.
    paths: list[Path] = []
    for index, info in enumerate(infos, 1):
        status(f"Step 1 of {steps} — ISO {index} of {len(infos)}: checking {info.filename} ...")

        def iso_status(text: str, position: int = index) -> None:
            status(f"Step 1 of {steps} — ISO {position} of {len(infos)}: {text}")

        paths.append(ensure_iso(info, log, iso_status, progress, cancel))
    if cancel.is_set():
        raise Cancelled()

    if can_install:
        # Get Ventoy.
        def ventoy_status(text: str) -> None:
            status(f"Step 2 of {steps} — {text}")

        ventoy_root = ensure_ventoy(log, ventoy_status, progress, cancel)
        if cancel.is_set():
            raise Cancelled()

        # Install Ventoy on the USB stick (erases it).
        def install_status(text: str) -> None:
            status(f"Step 3 of {steps} — {text}")

        try:
            systemusb.install_ventoy(ventoy_root, disk, log, install_status, progress)
        except BuildError:
            raise
        except Exception as exc:
            raise BuildError(str(exc)) from exc

        def wait_status(text: str) -> None:
            status(f"Step 3 of {steps} — {text}")

        usb_root = _wait_for_volume(disk, log, wait_status)
        copy_step = 4
    else:
        # macOS: Ventoy cannot be installed here, so use the one already on the stick.
        log("This system cannot install Ventoy. Looking for Ventoy on the USB stick ...")
        status(f"Step 2 of {steps} — looking for Ventoy on the USB stick ...")
        try:
            usb_root = systemusb.find_or_mount_root(disk)
        except Exception as exc:
            raise BuildError(str(exc)) from exc
        if usb_root is None:
            raise BuildError(
                "This USB stick does not have Ventoy on it. macOS cannot install Ventoy. "
                "Make the stick once with the Windows or Linux app, then use this app to add distros."
            )
        log(f"Found Ventoy on the USB stick ({usb_root}).")
        copy_step = 3

    usb_free = shutil.disk_usage(usb_root).free
    if usb_free < total + 32 * 1024 * 1024:
        raise BuildError(
            f"The USB stick shows only {format_size(usb_free)} free after formatting, "
            f"but the ISOs need {format_size(total)}."
        )

    # Copy the ISOs to the USB stick.
    iso_dir = usb_root / "ISO"
    iso_dir.mkdir(exist_ok=True)
    for index, (info, src) in enumerate(zip(infos, paths), 1):
        def copy_status(text: str, position: int = index) -> None:
            status(f"Step {copy_step} of {steps} — ISO {position} of {len(infos)}: {text}")

        copy_iso(src, iso_dir, log, copy_status, progress, cancel)

    # Write the menu and flush the USB stick.
    status(f"Step {copy_step + 1} of {steps} — writing the boot menu ...")
    write_boot_menu(usb_root, infos, log)
    progress(100.0)
    try:
        systemusb.finish_usb(disk, usb_root)
    except Exception as exc:
        log(f"Could not flush or unmount the USB stick cleanly: {exc}")
    log("Saved all data to the USB stick. It is safe to remove it now.")
    return infos
