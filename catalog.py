"""List of Linux distros and the logic that finds each one's current ISO."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from http_util import fetch_text, head_size, sha_from_text

FetchText = Callable[[str], str]
HeadSize = Callable[[str], int]


@dataclass(frozen=True)
class Distro:
    id: str
    name: str
    description: str
    homepage: str
    resolver: Callable[["Distro", FetchText, HeadSize], "IsoInfo"]


@dataclass(frozen=True)
class IsoInfo:
    distro: Distro
    version: str
    filename: str
    url: str
    size: int
    sha256: str

    @property
    def menu_label(self) -> str:
        return f"{self.distro.name} {self.version}"


def resolve_distro(distro: Distro) -> IsoInfo:
    """Look up the newest ISO for this distro on the distro's own download site."""
    return distro.resolver(distro, fetch_text, head_size)


def _hrefs(html: str) -> list[str]:
    return re.findall(r'href="([^"]+)"', html)


def _nums(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text))


def _matching(items: list[str], pattern: str) -> list[str]:
    rx = re.compile(pattern)
    return [item for item in items if rx.fullmatch(item)]


def _latest_versioned(files: list[str], pattern: str) -> tuple[str, str]:
    """Pick the file with the highest version number. pattern must capture the version in group 1."""
    rx = re.compile(pattern)
    best: tuple[tuple[int, ...], str, str] | None = None
    for name in files:
        match = rx.fullmatch(name)
        if not match:
            continue
        version = match.group(1)
        key = _nums(version)
        if best is None or key > best[0]:
            best = (key, name, version)
    if best is None:
        raise LookupError("No matching ISO found")
    return best[1], best[2]


def _info(distro: Distro, version: str, filename: str, url: str, sha256: str, head: HeadSize) -> IsoInfo:
    return IsoInfo(
        distro=distro,
        version=version,
        filename=filename,
        url=url,
        size=head(url),
        sha256=sha256,
    )


def _ubuntu(flavor: str, label_suffix: str = ""):
    """Resolver for Ubuntu LTS releases. flavor is "desktop" or "live-server"."""

    def resolve(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = "https://releases.ubuntu.com/"
        folders = sorted(_matching(_hrefs(fetch(base)), r"\d{2}\.04(?:\.\d+)?/"), key=_nums, reverse=True)
        for folder in folders:
            links = _hrefs(fetch(base + folder))
            isos = _matching(links, rf"ubuntu-[\d.]+-{re.escape(flavor)}-amd64\.iso")
            if not isos:
                continue
            filename, version = _latest_versioned(isos, rf"ubuntu-([\d.]+)-{re.escape(flavor)}-amd64\.iso")
            version += label_suffix
            url = base + folder + filename
            sha = sha_from_text(fetch(base + folder + "SHA256SUMS"), filename)
            return _info(distro, version, filename, url, sha, head)
        raise LookupError("No Ubuntu ISO folder found")

    return resolve


def _mint(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    base = "https://mirrors.edge.kernel.org/linuxmint/stable/"
    folders = sorted(_matching(_hrefs(fetch(base)), r"\d+\.\d+/"), key=_nums, reverse=True)
    for folder in folders:
        isos = _matching(_hrefs(fetch(base + folder)), r"linuxmint-[\d.]+-cinnamon-64bit\.iso")
        if not isos:
            continue
        filename, version = _latest_versioned(isos, r"linuxmint-([\d.]+)-cinnamon-64bit\.iso")
        sha = sha_from_text(fetch(base + folder + "sha256sum.txt"), filename)
        return _info(distro, version, filename, base + folder + filename, sha, head)
    raise LookupError("No Linux Mint ISO folder found")


def _fedora(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    # Fedora's own download host blocks scripted requests with a bot check, so use the kernel.org mirror.
    base = "https://mirrors.edge.kernel.org/fedora/releases/"
    releases = sorted(_matching(_hrefs(fetch(base)), r"\d+/"), key=_nums, reverse=True)
    for release in releases:
        folder = f"{release}Workstation/x86_64/iso/"
        links = _hrefs(fetch(base + folder))
        isos = _matching(links, r"Fedora-Workstation-Live-[\d.]+-[\d.]+\.x86_64\.iso")
        checksums = _matching(links, r"Fedora-Workstation-.*-CHECKSUM")
        if not isos or not checksums:
            continue
        filename, version = _latest_versioned(isos, r"Fedora-Workstation-Live-([\d.]+)-[\d.]+\.x86_64\.iso")
        sha = sha_from_text(fetch(base + folder + checksums[0]), filename)
        return _info(distro, version, filename, base + folder + filename, sha, head)
    raise LookupError("No Fedora Workstation ISO folder found")


def _debian(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    base = "https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/"
    isos = _matching(_hrefs(fetch(base)), r"debian-[\d.]+-amd64-netinst\.iso")
    if not isos:
        raise LookupError("No Debian netinst ISO found")
    filename, version = _latest_versioned(isos, r"debian-([\d.]+)-amd64-netinst\.iso")
    sha = sha_from_text(fetch(base + "SHA256SUMS"), filename)
    return _info(distro, version, filename, base + filename, sha, head)


def _arch(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    base = "https://geo.mirror.pkgbuild.com/iso/latest/"
    isos = _matching(_hrefs(fetch(base)), r"archlinux-\d{4}\.\d{2}\.\d{2}-x86_64\.iso")
    if not isos:
        raise LookupError("No Arch Linux ISO found")
    filename, version = _latest_versioned(isos, r"archlinux-([\d.]+)-x86_64\.iso")
    sha = sha_from_text(fetch(base + "sha256sums.txt"), filename)
    return _info(distro, version, filename, base + filename, sha, head)


def _kali(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    # The Kali mirror lists the full installer ISO. The live ISO is only a torrent there.
    base = "https://kali.download/base-images/current/"
    isos = _matching(_hrefs(fetch(base)), r"kali-linux-[\d.]+-installer-amd64\.iso")
    if not isos:
        raise LookupError("No Kali Linux installer ISO found")
    filename, version = _latest_versioned(isos, r"kali-linux-([\d.]+)-installer-amd64\.iso")
    sha = sha_from_text(fetch(base + "SHA256SUMS"), filename)
    return _info(distro, version, filename, base + filename, sha, head)


def _opensuse(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    base = "https://download.opensuse.org/tumbleweed/iso/"
    text = fetch(base + "openSUSE-Tumbleweed-DVD-x86_64-Current.iso.sha256").strip()
    match = re.match(r"([0-9a-fA-F]{64})\s+(\S+)", text)
    if not match:
        raise LookupError("Could not read the openSUSE checksum file")
    sha, filename = match.group(1).lower(), match.group(2)
    snapshot = re.search(r"Snapshot(\d{4})(\d{2})(\d{2})", filename)
    version = f"{snapshot.group(1)}-{snapshot.group(2)}-{snapshot.group(3)}" if snapshot else "Current"
    return _info(distro, version, filename, base + filename, sha, head)


DISTROS: list[Distro] = [
    Distro(
        "ubuntu",
        "Ubuntu Desktop",
        "Ubuntu LTS with the GNOME desktop. A good first Linux.",
        "https://ubuntu.com/desktop",
        _ubuntu("desktop", " LTS"),
    ),
    Distro(
        "ubuntu-server",
        "Ubuntu Server",
        "Ubuntu LTS for servers. No desktop, text installer.",
        "https://ubuntu.com/server",
        _ubuntu("live-server"),
    ),
    Distro(
        "mint",
        "Linux Mint Cinnamon",
        "Ubuntu-based desktop that feels like Windows.",
        "https://linuxmint.com/",
        _mint,
    ),
    Distro(
        "fedora",
        "Fedora Workstation",
        "Newest GNOME desktop. Fast release cycle.",
        "https://fedoraproject.org/workstation/",
        _fedora,
    ),
    Distro(
        "debian",
        "Debian Netinst",
        "Small installer. Downloads packages during setup.",
        "https://www.debian.org/",
        _debian,
    ),
    Distro(
        "arch",
        "Arch Linux",
        "Rolling release. Install from the command line.",
        "https://archlinux.org/",
        _arch,
    ),
    Distro(
        "kali",
        "Kali Linux Installer",
        "Security and penetration testing tools. Full offline installer.",
        "https://www.kali.org/",
        _kali,
    ),
    Distro(
        "opensuse",
        "openSUSE Tumbleweed",
        "Rolling release with KDE or GNOME.",
        "https://www.opensuse.org/",
        _opensuse,
    ),
]
