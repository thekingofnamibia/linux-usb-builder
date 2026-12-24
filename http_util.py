"""Small HTTP helpers built on the Python standard library."""

from __future__ import annotations

import hashlib
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

USER_AGENT = "Mozilla/5.0 (compatible; LinuxUsbBuilder/1.0)"
TIMEOUT = 60
CHUNK = 1024 * 1024

ProgressCB = Callable[[int, int], None]


class Cancelled(Exception):
    """The user stopped the build."""


class DownloadError(Exception):
    """A download failed or did not match its checksum."""


def _request(url: str, method: str = "GET", headers: dict[str, str] | None = None) -> urllib.request.Request:
    req = urllib.request.Request(url, method=method)
    req.add_header("User-Agent", USER_AGENT)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    return req


def fetch_text(url: str) -> str:
    with urllib.request.urlopen(_request(url), timeout=TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


def final_url(url: str) -> str:
    with urllib.request.urlopen(_request(url), timeout=TIMEOUT) as resp:
        return resp.geturl()


def head_size(url: str) -> int:
    """Return the size of a remote file in bytes."""
    try:
        with urllib.request.urlopen(_request(url, method="HEAD"), timeout=TIMEOUT) as resp:
            size = resp.headers.get("Content-Length")
            if size and size.isdigit():
                return int(size)
    except urllib.error.HTTPError as exc:
        if exc.code not in (403, 405):
            raise
    req = _request(url, headers={"Range": "bytes=0-0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        match = re.search(r"/(\d+)\s*$", resp.headers.get("Content-Range", ""))
        if match:
            return int(match.group(1))
        size = resp.headers.get("Content-Length")
        if size and size.isdigit():
            return int(size)
    raise LookupError(f"Could not read the file size for {url}")


def sha256_file(path: Path, progress: ProgressCB | None = None) -> str:
    total = path.stat().st_size
    digest = hashlib.sha256()
    done = 0
    last = time.monotonic()
    with open(path, "rb") as handle:
        while True:
            buf = handle.read(CHUNK * 4)
            if not buf:
                break
            digest.update(buf)
            done += len(buf)
            now = time.monotonic()
            if progress and now - last > 0.2:
                last = now
                progress(done, total)
    return digest.hexdigest()


def md5_file(path: Path, progress: ProgressCB | None = None) -> str:
    """MD5 hash of a file on disk. Used for distros that publish only MD5 checksums."""
    total = path.stat().st_size
    digest = hashlib.md5()
    done = 0
    last = time.monotonic()
    with open(path, "rb") as handle:
        while True:
            buf = handle.read(CHUNK * 4)
            if not buf:
                break
            digest.update(buf)
            done += len(buf)
            now = time.monotonic()
            if progress and now - last > 0.2:
                last = now
                progress(done, total)
    return digest.hexdigest()


def md5_from_text(text: str, filename: str) -> str:
    """Find the MD5 for filename in a checksum text file ("<hash>  name" or "<hash> *name")."""
    for raw in text.splitlines():
        line = raw.strip()
        match = re.match(r"^([0-9a-fA-F]{32})\s+\*?(.+)$", line)
        if match and match.group(2).strip() == filename:
            return match.group(1).lower()
    raise LookupError(f"No MD5 checksum found for {filename}")


def sha_from_text(text: str, filename: str) -> str:
    """Find the SHA256 for filename in a checksum text file.

    Supports the coreutils style ("<hash> *name" or "<hash>  name")
    and the Fedora style ("SHA256 (name) = <hash>").
    """
    for raw in text.splitlines():
        line = raw.strip()
        match = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if match and match.group(2).strip() == filename:
            return match.group(1).lower()
        match = re.match(r"^SHA256 \((.+)\) = ([0-9a-fA-F]{64})$", line)
        if match and match.group(1).strip() == filename:
            return match.group(2).lower()
    raise LookupError(f"No SHA256 checksum found for {filename}")


def download_file(
    url: str,
    dest: Path,
    expected_sha256: str | None = None,
    progress: ProgressCB | None = None,
    cancel: threading.Event | None = None,
    expected_md5: str | None = None,
) -> None:
    """Download url to dest, checking the SHA256 or MD5 and the size before keeping it."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256()
    md5_digest = hashlib.md5() if expected_md5 else None
    done = 0
    total = 0
    try:
        with urllib.request.urlopen(_request(url), timeout=TIMEOUT) as resp, open(part, "wb") as handle:
            total = int(resp.headers.get("Content-Length") or 0)
            last = time.monotonic()
            if progress:
                progress(0, total)
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                buf = resp.read(CHUNK)
                if not buf:
                    break
                handle.write(buf)
                digest.update(buf)
                if md5_digest is not None:
                    md5_digest.update(buf)
                done += len(buf)
                now = time.monotonic()
                if progress and (now - last > 0.2 or done == total):
                    last = now
                    progress(done, total)
            handle.flush()
            os.fsync(handle.fileno())
        if total and done != total:
            raise DownloadError(f"Download is incomplete ({done} of {total} bytes).")
        if expected_sha256 and digest.hexdigest().lower() != expected_sha256.lower():
            raise DownloadError("The SHA256 checksum does not match. The download is corrupt or incomplete.")
        if md5_digest is not None and md5_digest.hexdigest().lower() != expected_md5.lower():
            raise DownloadError("The MD5 checksum does not match. The download is corrupt or incomplete.")
        part.replace(dest)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
