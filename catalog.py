"""List of Linux distros, their variants (desktop / edition), and custom ISOs."""

from __future__ import annotations

import datetime
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlsplit

from http_util import fetch_text, final_url, head_size, md5_from_text, sha_from_text

FetchText = Callable[[str], str]
HeadSize = Callable[[str], int]


@dataclass(frozen=True)
class Distro:
    id: str
    name: str
    description: str
    homepage: str
    variants: tuple["Variant", ...]

    @property
    def default_variant(self) -> "Variant":
        return self.variants[0]


@dataclass(frozen=True)
class Variant:
    id: str
    label: str  # shown in the arrow list, for example "KDE Plasma"
    resolver: Callable[[Distro, FetchText, HeadSize], "IsoInfo"]
    menu_name: str = ""  # name shown in the boot menu; "" = the distro name


@dataclass(frozen=True)
class IsoInfo:
    distro: Distro
    version: str
    filename: str
    url: str
    size: int
    sha256: str  # "" when there is no SHA256 (Tiny Core uses MD5 only, custom ISOs may have neither)
    md5: str = ""  # used only when sha256 is empty and the distro publishes MD5 (Tiny Core)
    menu_name: str = ""  # set by resolve_distro from the chosen variant

    @property
    def menu_label(self) -> str:
        return f"{self.menu_name or self.distro.name} {self.version}".strip()


def resolve_distro(distro: Distro, variant: Variant | None = None) -> IsoInfo:
    """Look up the newest ISO for this distro variant on the distro's own download site."""
    chosen = variant or distro.default_variant
    info = chosen.resolver(distro, fetch_text, head_size)
    return replace(info, menu_name=chosen.menu_name or distro.name)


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


def _info(
    distro: Distro, version: str, filename: str, url: str, sha256: str, head: HeadSize, md5: str = ""
) -> IsoInfo:
    return IsoInfo(
        distro=distro,
        version=version,
        filename=filename,
        url=url,
        size=head(url),
        sha256=sha256,
        md5=md5,
    )


# ---------------------------------------------------------------- Resolvers


def _ubuntu(flavor: str, label_suffix: str = ""):
    """Ubuntu LTS releases on releases.ubuntu.com. flavor is "desktop" or "live-server"."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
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

    return resolver


def _ubuntu_flavour(flavour: str, label_suffix: str = " LTS"):
    """Ubuntu flavours on cdimage.ubuntu.com (Kubuntu, Xubuntu, ...)."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = f"https://cdimage.ubuntu.com/{flavour}/releases/"
        folders = sorted(_matching(_hrefs(fetch(base)), r"\d{2}\.04(?:\.\d+)?/"), key=_nums, reverse=True)
        for folder in folders:
            if "release/" not in _hrefs(fetch(base + folder)):
                continue
            listing = base + folder + "release/"
            isos = _matching(
                _hrefs(fetch(listing)), rf"{re.escape(flavour)}-[\d.]+-desktop-amd64\.iso"
            )
            if not isos:
                continue
            filename, version = _latest_versioned(
                isos, rf"{re.escape(flavour)}-([\d.]+)-desktop-amd64\.iso"
            )
            version += label_suffix
            sha = sha_from_text(fetch(listing + "SHA256SUMS"), filename)
            return _info(distro, version, filename, listing + filename, sha, head)
        raise LookupError(f"No {flavour} ISO folder found")

    return resolver


def _mint(edition: str):
    """Linux Mint editions on the kernel.org mirror. edition: cinnamon, mate or xfce."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = "https://mirrors.edge.kernel.org/linuxmint/stable/"
        rx = rf"linuxmint-([\d.]+)-{re.escape(edition)}-64bit\.iso"
        folders = sorted(_matching(_hrefs(fetch(base)), r"\d+\.\d+/"), key=_nums, reverse=True)
        for folder in folders:
            isos = _matching(_hrefs(fetch(base + folder)), rx)
            if not isos:
                continue
            filename, version = _latest_versioned(isos, rx)
            sha = sha_from_text(fetch(base + folder + "sha256sum.txt"), filename)
            return _info(distro, version, filename, base + folder + filename, sha, head)
        raise LookupError("No Linux Mint ISO folder found")

    return resolver


def _fedora(live_prefix: str):
    """Fedora editions on the kernel.org mirror. live_prefix: "Workstation-Live" or "KDE-Desktop-Live"."""
    family = live_prefix.split("-")[0]

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        # Fedora's own download host blocks scripted requests with a bot check, so use the kernel.org mirror.
        base = "https://mirrors.edge.kernel.org/fedora/releases/"
        rx = rf"Fedora-{re.escape(live_prefix)}-([\d.]+)-[\d.]+\.x86_64\.iso"
        releases = sorted(_matching(_hrefs(fetch(base)), r"\d+/"), key=_nums, reverse=True)
        for release in releases:
            folder = f"{release}Workstation/x86_64/iso/" if family == "Workstation" else f"{release}{family}/x86_64/iso/"
            try:
                links = _hrefs(fetch(base + folder))
            except Exception:
                continue
            isos = _matching(links, rf"Fedora-{re.escape(live_prefix)}-[\d.]+-[\d.]+\.x86_64\.iso")
            checksums = [link for link in links if link.endswith("-CHECKSUM") and family in link]
            if not isos or not checksums:
                continue
            filename, version = _latest_versioned(isos, rx)
            sha = sha_from_text(fetch(base + folder + checksums[0]), filename)
            return _info(distro, version, filename, base + folder + filename, sha, head)
        raise LookupError("No Fedora ISO folder found")

    return resolver


def _debian(kind: str):
    """Debian stable ISO. kind: "netinst" (small) or "dvd" (full offline)."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        if kind == "dvd":
            base = "https://cdimage.debian.org/debian-cd/current/amd64/iso-dvd/"
            rx = r"debian-([\d.]+)-amd64-DVD-1\.iso"
        else:
            base = "https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/"
            rx = r"debian-([\d.]+)-amd64-netinst\.iso"
        isos = _matching(_hrefs(fetch(base)), rx)
        if not isos:
            raise LookupError("No Debian ISO found")
        filename, version = _latest_versioned(isos, rx)
        sha = sha_from_text(fetch(base + "SHA256SUMS"), filename)
        return _info(distro, version, filename, base + filename, sha, head)

    return resolver


def _arch(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    base = "https://geo.mirror.pkgbuild.com/iso/latest/"
    isos = _matching(_hrefs(fetch(base)), r"archlinux-\d{4}\.\d{2}\.\d{2}-x86_64\.iso")
    if not isos:
        raise LookupError("No Arch Linux ISO found")
    filename, version = _latest_versioned(isos, r"archlinux-([\d.]+)-x86_64\.iso")
    sha = sha_from_text(fetch(base + "sha256sums.txt"), filename)
    return _info(distro, version, filename, base + filename, sha, head)


def _kali(kind: str):
    """Kali installer ISO. kind: "full" or "netinst". The live ISO is only a torrent on the mirror."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = "https://kali.download/base-images/current/"
        suffix = "-netinst" if kind == "netinst" else ""
        rx = rf"kali-linux-([\d.]+)-installer{suffix}-amd64\.iso"
        isos = _matching(_hrefs(fetch(base)), rx)
        if not isos:
            raise LookupError("No Kali Linux installer ISO found")
        filename, version = _latest_versioned(isos, rx)
        sha = sha_from_text(fetch(base + "SHA256SUMS"), filename)
        return _info(distro, version, filename, base + filename, sha, head)

    return resolver


def _opensuse(edition: str):
    """openSUSE Tumbleweed. edition: "DVD" (full) or "NET" (small)."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = "https://download.opensuse.org/tumbleweed/iso/"
        text = fetch(base + f"openSUSE-Tumbleweed-{edition}-x86_64-Current.iso.sha256").strip()
        match = re.match(r"([0-9a-fA-F]{64})\s+(\S+)", text)
        if not match:
            raise LookupError("Could not read the openSUSE checksum file")
        sha, filename = match.group(1).lower(), match.group(2)
        snapshot = re.search(r"Snapshot(\d{4})(\d{2})(\d{2})", filename)
        version = f"{snapshot.group(1)}-{snapshot.group(2)}-{snapshot.group(3)}" if snapshot else "Current"
        return _info(distro, version, filename, base + filename, sha, head)

    return resolver


def _void(edition: str):
    """Void Linux live ISO on the official current folder. edition: "xfce" or "base"."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = "https://repo-default.voidlinux.org/live/current/"
        rx = rf"void-live-x86_64-(\d{{8}})-{re.escape(edition)}\.iso"
        isos = _matching(_hrefs(fetch(base)), rx)
        if not isos:
            raise LookupError("No Void Linux live ISO found")
        filename, stamp = _latest_versioned(isos, rx)
        version = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
        sha = sha_from_text(fetch(base + "sha256sum.txt"), filename)
        return _info(distro, version, filename, base + filename, sha, head)

    return resolver


def _rocky(kind: str):
    """Rocky Linux ISO. kind: "minimal" (small) or "dvd1" (full offline)."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = "https://download.rockylinux.org/pub/rocky/"
        rx = rf"Rocky-([\d.]+)-\d{{8}}\.\d+-x86_64-{re.escape(kind)}\.iso"
        majors = sorted(_matching(_hrefs(fetch(base)), r"\d+/"), key=_nums, reverse=True)
        for major in majors:
            folder = base + major + "isos/x86_64/"
            try:
                links = _hrefs(fetch(folder))
            except Exception:
                continue
            isos = _matching(links, rx)
            if not isos:
                continue
            filename, version = _latest_versioned(isos, rx)
            sha = sha_from_text(fetch(folder + "CHECKSUM"), filename)
            return _info(distro, version, filename, folder + filename, sha, head)
        raise LookupError("No Rocky Linux ISO found")

    return resolver


def _nixos(image: str):
    """NixOS stable release channel. image: "graphical" or "minimal"."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        # NixOS has no "latest" folder listing. Use the stable release channel for this date.
        today = datetime.date.today()
        year, month = today.year, today.month
        this_year, last_year = f"{year % 100:02d}", f"{(year - 1) % 100:02d}"
        if month >= 12:
            candidates = [f"{this_year}.11", f"{this_year}.05"]
        elif month >= 6:
            candidates = [f"{this_year}.05", f"{last_year}.11"]
        else:
            candidates = [f"{last_year}.11", f"{last_year}.05"]
        for channel in candidates:
            channel_url = f"https://channels.nixos.org/nixos-{channel}/latest-nixos-{image}-x86_64-linux.iso"
            try:
                url = final_url(channel_url)
            except Exception:
                continue
            filename = url.rsplit("/", 1)[-1]
            if not filename.endswith(".iso"):
                continue
            try:
                text = fetch(url + ".sha256")
            except Exception:
                continue
            match = re.match(r"([0-9a-fA-F]{64})\s+(\S+)", text.strip())
            if not match:
                continue
            return _info(distro, channel, filename, url, match.group(1).lower(), head)
        raise LookupError("No NixOS release channel found")

    return resolver


def _puppy(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    """Puppy Linux BookwormPup64 (Debian-based, 64-bit) on the Puppy ibiblio mirror."""
    base = "https://distro.ibiblio.org/puppylinux/puppy-bookwormpup/BookwormPup64/"
    rx = r"BookwormPup64_([\d.]+)\.iso"
    folders = sorted(_matching(_hrefs(fetch(base)), r"[\d.]+/"), key=_nums, reverse=True)
    for folder in folders:
        links = _hrefs(fetch(base + folder))
        isos = _matching(links, rx)
        if not isos:
            continue
        filename, version = _latest_versioned(isos, rx)
        sha = ""
        checksum_name = filename + "-checksum.txt"
        if checksum_name in links:
            try:
                sha = sha_from_text(fetch(base + folder + checksum_name), filename)
            except Exception:
                sha = ""
        return _info(distro, version, filename, base + folder + filename, sha, head)
    raise LookupError("No Puppy Linux ISO found")


def _parrot(edition: str):
    """Parrot OS. edition: "home" (everyday) or "security" (pentest)."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = "https://deb.parrot.sh/parrot/iso/"
        rx = rf"Parrot-{re.escape(edition)}-([\d.]+)_amd64\.iso"
        folders = sorted(_matching(_hrefs(fetch(base)), r"\d+(?:\.\d+)*/"), key=_nums, reverse=True)
        for folder in folders:
            links = _hrefs(fetch(base + folder))
            isos = _matching(links, rx)
            if not isos:
                continue
            filename, version = _latest_versioned(isos, rx)
            sha = ""
            if "signed-hashes.txt" in links:
                try:
                    sha = sha_from_text(fetch(base + folder + "signed-hashes.txt"), filename)
                except Exception:
                    sha = ""
            return _info(distro, version, filename, base + folder + filename, sha, head)
        raise LookupError("No Parrot OS ISO found")

    return resolver


def _mx(folder: str):
    """MX Linux on the OSU Open Source Lab mirror. folder: "Xfce", "KDE" or "Fluxbox"."""
    token = "fluxbox" if folder == "Fluxbox" else folder

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = f"https://ftp.osuosl.org/pub/mxlinux-iso/MX/Final/{folder}/"
        rx = rf"MX-([\d.]+)_{re.escape(token)}_x64\.iso"
        isos = _matching(_hrefs(fetch(base)), rx)
        if not isos:
            raise LookupError("No MX Linux ISO found")
        filename, version = _latest_versioned(isos, rx)
        sha = sha_from_text(fetch(base + filename + ".sha256"), filename)
        return _info(distro, version, filename, base + filename, sha, head)

    return resolver


def _antix(kind: str):
    """antiX on the OSU Open Source Lab mirror. kind: "full" (desktop) or "core" (small)."""

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        base = "https://ftp.osuosl.org/pub/mxlinux-iso/ANTIX/Final/"
        rx = rf"antiX-([\d.]+)_x64-{re.escape(kind)}\.iso"
        folders = sorted(_matching(_hrefs(fetch(base)), r"antiX-[\d.]+/"), key=_nums, reverse=True)
        for folder in folders:
            links = _hrefs(fetch(base + folder))
            isos = _matching(links, rx)
            if not isos:
                continue
            filename, version = _latest_versioned(isos, rx)
            sha = sha_from_text(fetch(base + folder + filename + ".sha256"), filename)
            return _info(distro, version, filename, base + folder + filename, sha, head)
        raise LookupError("No antiX ISO found")

    return resolver


def _tinycore(folder: str, prefix: str):
    """Tiny Core Linux ISO on tinycorelinux.net.

    folder: "x86_64" or "x86". prefix: "TinyCorePure64", "CorePure64" or "CorePlus".
    Tiny Core publishes only MD5 checksums (.md5.txt), so the MD5 is used here.
    """
    root = "http://tinycorelinux.net/"

    def resolver(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        # The site has no folder index for releases. downloads.html links to each one
        # (for example "17.x/x86/release/Core-current.iso"). Pick the highest version.
        landing = fetch(root + "downloads.html")
        found = re.findall(r'href="(\d+\.x)/(?:x86|x86_64)/release/', landing)
        releases = sorted(set(found), key=_nums, reverse=True)
        rx = rf"{re.escape(prefix)}-([\d.]+)\.iso"
        for release in releases:
            base = f"{root}{release}/{folder}/release/"
            try:
                links = _hrefs(fetch(base))
            except Exception:
                continue
            isos = _matching(links, rx)
            if not isos:
                continue
            filename, version = _latest_versioned(isos, rx)
            try:
                md5 = md5_from_text(fetch(base + filename + ".md5.txt"), filename)
            except Exception:
                continue
            return _info(distro, version, filename, base + filename, "", head, md5=md5)
        raise LookupError("No Tiny Core Linux ISO found")

    return resolver


# ---------------------------------------------------------------- Catalog


def _v(variant_id: str, label: str, resolver, menu_name: str = "") -> Variant:
    return Variant(id=variant_id, label=label, resolver=resolver, menu_name=menu_name)


DISTROS: list[Distro] = [
    Distro(
        "ubuntu",
        "Ubuntu",
        "Ubuntu LTS family: desktop, server and official flavours.",
        "https://ubuntu.com/desktop",
        (
            _v("desktop", "Desktop (GNOME)", _ubuntu("desktop", " LTS"), "Ubuntu Desktop"),
            _v("server", "Server (no desktop)", _ubuntu("live-server"), "Ubuntu Server"),
            _v("kubuntu", "Kubuntu (KDE Plasma)", _ubuntu_flavour("kubuntu"), "Kubuntu"),
            _v("xubuntu", "Xubuntu (Xfce)", _ubuntu_flavour("xubuntu"), "Xubuntu"),
            _v("lubuntu", "Lubuntu (LXQt)", _ubuntu_flavour("lubuntu"), "Lubuntu"),
            _v("budgie", "Ubuntu Budgie", _ubuntu_flavour("ubuntu-budgie"), "Ubuntu Budgie"),
            _v("mate", "Ubuntu MATE", _ubuntu_flavour("ubuntu-mate"), "Ubuntu MATE"),
        ),
    ),
    Distro(
        "mint",
        "Linux Mint",
        "Ubuntu-based desktop that feels like Windows.",
        "https://linuxmint.com/",
        (
            _v("cinnamon", "Cinnamon", _mint("cinnamon"), "Linux Mint Cinnamon"),
            _v("mate", "MATE", _mint("mate"), "Linux Mint MATE"),
            _v("xfce", "Xfce", _mint("xfce"), "Linux Mint Xfce"),
        ),
    ),
    Distro(
        "fedora",
        "Fedora",
        "Fast release cycle. Workstation with GNOME, or the KDE edition.",
        "https://fedoraproject.org/workstation/",
        (
            _v("gnome", "Workstation (GNOME)", _fedora("Workstation-Live"), "Fedora Workstation"),
            _v("kde", "KDE Plasma", _fedora("KDE-Desktop-Live"), "Fedora KDE"),
        ),
    ),
    Distro(
        "debian",
        "Debian",
        "Stable Linux for servers and desktops.",
        "https://www.debian.org/",
        (
            _v("netinst", "Netinst (small)", _debian("netinst"), "Debian Netinst"),
            _v("dvd", "DVD (full offline)", _debian("dvd"), "Debian DVD"),
        ),
    ),
    Distro(
        "arch",
        "Arch Linux",
        "Rolling release. Install from the command line.",
        "https://archlinux.org/",
        (_v("x86_64", "x86_64", _arch),),
    ),
    Distro(
        "kali",
        "Kali Linux",
        "Security and penetration testing tools.",
        "https://www.kali.org/",
        (
            _v("full", "Installer (full offline)", _kali("full"), "Kali Linux Installer"),
            _v("netinst", "Netinst (small)", _kali("netinst"), "Kali Linux Netinst"),
        ),
    ),
    Distro(
        "opensuse",
        "openSUSE Tumbleweed",
        "Rolling release with KDE or GNOME.",
        "https://www.opensuse.org/",
        (
            _v("dvd", "DVD (full offline)", _opensuse("DVD"), "openSUSE Tumbleweed DVD"),
            _v("net", "NET (small)", _opensuse("NET"), "openSUSE Tumbleweed NET"),
        ),
    ),
    Distro(
        "void",
        "Void Linux",
        "Independent rolling release.",
        "https://voidlinux.org/",
        (
            _v("xfce", "XFCE (live desktop)", _void("xfce"), "Void Linux XFCE"),
            _v("base", "Base (live, no desktop)", _void("base"), "Void Linux Base"),
        ),
    ),
    Distro(
        "rocky",
        "Rocky Linux",
        "Server Linux that follows Red Hat Enterprise Linux.",
        "https://rockylinux.org/",
        (
            _v("minimal", "Minimal (small)", _rocky("minimal"), "Rocky Linux Minimal"),
            _v("dvd", "DVD (full offline)", _rocky("dvd1"), "Rocky Linux DVD"),
        ),
    ),
    Distro(
        "nixos",
        "NixOS",
        "Declarative Linux distribution.",
        "https://nixos.org/",
        (
            _v("gnome", "GNOME (graphical)", _nixos("graphical"), "NixOS GNOME"),
            _v("minimal", "Minimal (no desktop)", _nixos("minimal"), "NixOS Minimal"),
        ),
    ),
    Distro(
        "mx",
        "MX Linux",
        "Light Debian-based desktop with Xfce or KDE.",
        "https://mxlinux.org/",
        (
            _v("xfce", "Xfce (light)", _mx("Xfce"), "MX Linux Xfce"),
            _v("kde", "KDE Plasma", _mx("KDE"), "MX Linux KDE"),
            _v("fluxbox", "Fluxbox (very light)", _mx("Fluxbox"), "MX Linux Fluxbox"),
        ),
    ),
    Distro(
        "antix",
        "antiX",
        "Very light Debian-based system for old computers. No systemd.",
        "https://antixlinux.com/",
        (
            _v("full", "Full (desktop)", _antix("full"), "antiX Full"),
            _v("core", "Core (small, no desktop apps)", _antix("core"), "antiX Core"),
        ),
    ),
    Distro(
        "puppy",
        "Puppy Linux",
        "Very small and fast. Runs from RAM. BookwormPup64 is Debian-based.",
        "https://puppylinux-woof-ce.github.io/",
        (_v("bookwormpup64", "BookwormPup64 (64-bit)", _puppy, "Puppy Linux"),),
    ),
    Distro(
        "parrot",
        "Parrot OS",
        "Security and privacy desktop. Home for daily use, Security for pentest.",
        "https://parrotsec.org/",
        (
            _v("home", "Home (everyday)", _parrot("home"), "Parrot OS Home"),
            _v("security", "Security (pentest tools)", _parrot("security"), "Parrot OS Security"),
        ),
    ),
    Distro(
        "tinycore",
        "Tiny Core Linux",
        "Very small: Core about 26 MB (no desktop), Tiny Core 44 MB (small desktop), CorePlus 289 MB (32-bit).",
        "http://tinycorelinux.net/",
        (
            _v("tinycore", "Tiny Core (64-bit desktop)", _tinycore("x86_64", "TinyCorePure64"), "Tiny Core"),
            _v("core", "Core (64-bit, no desktop)", _tinycore("x86_64", "CorePure64"), "Tiny Core (Core, no desktop)"),
            _v("coreplus", "CorePlus (32-bit, more drivers and apps)", _tinycore("x86", "CorePlus"), "Tiny Core (CorePlus)"),
        ),
    ),
]


# ---------------------------------------------------------------- Custom distros
#
# Users add their own ISO by URL. The app saves them in custom_distros.json next
# to the app, in this form:
#
#   [
#     {"name": "My Distro", "url": "https://example.com/my-distro.iso"},
#     {"name": "Other", "url": "https://example.com/other.iso", "sha256": "..."}
#   ]


@dataclass(frozen=True)
class CustomEntry:
    name: str
    url: str
    sha256: str = ""


def _url_filename(url: str) -> str:
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1])


def validate_custom(name: str, url: str, sha256: str = "") -> CustomEntry:
    """Check one custom distro entry. Raises ValueError with a message for the user."""
    name = name.strip()
    url = url.strip()
    sha = sha256.strip().lower()
    if not name:
        raise ValueError("Enter a name for the distro.")
    if len(name) > 60:
        raise ValueError("The name is too long. Use 60 characters or less.")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("The URL must start with http:// or https://.")
    if not _url_filename(url).lower().endswith(".iso"):
        raise ValueError("The URL must point to an .iso file.")
    if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError("The SHA256 must be 64 hex characters, or leave it empty.")
    return CustomEntry(name=name, url=url, sha256=sha)


def _read_raw(path: Path) -> list:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("distros", [])
    return list(data) if isinstance(data, list) else []


def _write_raw(path: Path, items: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _entry_dict(entry: CustomEntry) -> dict:
    row = {"name": entry.name, "url": entry.url}
    if entry.sha256:
        row["sha256"] = entry.sha256
    return row


def _matches(item: dict, entry: CustomEntry) -> bool:
    return (
        str(item.get("name", "")).strip() == entry.name
        and str(item.get("url", "")).strip() == entry.url
        and str(item.get("sha256", "") or "").strip().lower() == entry.sha256
    )


def load_custom_entries(path: Path) -> tuple[list[CustomEntry], list[str]]:
    """Read custom_distros.json. Returns the good entries and a list of problems."""
    items = _read_raw(path)
    if not path.exists():
        return [], []
    if not isinstance(items, list):
        return [], [f"{path.name} must contain a list of distros."]
    entries: list[CustomEntry] = []
    problems: list[str] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            problems.append(f"{path.name}: entry {index + 1} is not an object.")
            continue
        try:
            entries.append(
                validate_custom(
                    str(item.get("name", "")),
                    str(item.get("url", "")),
                    str(item.get("sha256", "") or ""),
                )
            )
        except ValueError as exc:
            problems.append(f"{path.name}: entry {index + 1}: {exc}")
    return entries, problems


def add_custom_entry(path: Path, entry: CustomEntry) -> None:
    items = _read_raw(path)
    items.append(_entry_dict(entry))
    _write_raw(path, items)


def update_custom_entry(path: Path, old: CustomEntry, new: CustomEntry) -> None:
    items = _read_raw(path)
    for index, item in enumerate(items):
        if isinstance(item, dict) and _matches(item, old):
            items[index] = _entry_dict(new)
            break
    else:
        raise LookupError("The custom distro was not found in custom_distros.json.")
    _write_raw(path, items)


def remove_custom_entry(path: Path, entry: CustomEntry) -> None:
    items = _read_raw(path)
    kept = [item for item in items if not (isinstance(item, dict) and _matches(item, entry))]
    if len(kept) == len(items):
        raise LookupError("The custom distro was not found in custom_distros.json.")
    _write_raw(path, kept)


def custom_distro(entry: CustomEntry, index: int) -> Distro:
    host = urlsplit(entry.url).hostname or "custom"
    filename = _url_filename(entry.url)

    def resolve(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
        return IsoInfo(
            distro=distro,
            version="",
            filename=filename,
            url=entry.url,
            size=head(entry.url),
            sha256=entry.sha256,
        )

    variant = Variant(id="custom", label="Custom ISO", resolver=resolve)
    return Distro(
        id=f"custom-{index}",
        name=entry.name,
        description=f"Custom ISO from {host}",
        homepage=entry.url,
        variants=(variant,),
    )


def load_custom(path: Path) -> tuple[list[tuple[Distro, CustomEntry]], list[str]]:
    """Return (distro, entry) pairs from custom_distros.json and any problems found."""
    entries, problems = load_custom_entries(path)
    return [(custom_distro(entry, index), entry) for index, entry in enumerate(entries)], problems


def load_custom_distros(path: Path) -> tuple[list[Distro], list[str]]:
    """Return only the custom distros and any problems found."""
    pairs, problems = load_custom(path)
    return [distro for distro, _entry in pairs], problems
