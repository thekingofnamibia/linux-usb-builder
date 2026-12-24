"""List of Linux distros and the logic that finds each one's current ISO."""

from __future__ import annotations

import datetime
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlsplit

from http_util import fetch_text, final_url, head_size, sha_from_text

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
    sha256: str  # "" when the distro entry has no checksum (custom ISOs only)

    @property
    def menu_label(self) -> str:
        return f"{self.distro.name} {self.version}".strip()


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


def _ubuntu_flavour(flavour: str, label_suffix: str = " LTS"):
    """Resolver for Ubuntu flavours on cdimage.ubuntu.com (Kubuntu, Xubuntu, ...)."""

    def resolve(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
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


def _void(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    base = "https://repo-default.voidlinux.org/live/current/"
    isos = _matching(_hrefs(fetch(base)), r"void-live-x86_64-\d{8}-xfce\.iso")
    if not isos:
        raise LookupError("No Void Linux live ISO found")
    filename, stamp = _latest_versioned(isos, r"void-live-x86_64-(\d{8})-xfce\.iso")
    version = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
    sha = sha_from_text(fetch(base + "sha256sum.txt"), filename)
    return _info(distro, version, filename, base + filename, sha, head)


def _rocky(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
    base = "https://download.rockylinux.org/pub/rocky/"
    majors = sorted(_matching(_hrefs(fetch(base)), r"\d+/"), key=_nums, reverse=True)
    for major in majors:
        folder = base + major + "isos/x86_64/"
        try:
            links = _hrefs(fetch(folder))
        except Exception:
            continue
        isos = _matching(links, r"Rocky-[\d.]+-\d{8}\.\d+-x86_64-minimal\.iso")
        if not isos:
            continue
        filename, version = _latest_versioned(isos, r"Rocky-([\d.]+)-\d{8}\.\d+-x86_64-minimal\.iso")
        sha = sha_from_text(fetch(folder + "CHECKSUM"), filename)
        return _info(distro, version, filename, folder + filename, sha, head)
    raise LookupError("No Rocky Linux minimal ISO found")


def _nixos(distro: Distro, fetch: FetchText, head: HeadSize) -> IsoInfo:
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
        channel_url = f"https://channels.nixos.org/nixos-{channel}/latest-nixos-graphical-x86_64-linux.iso"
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
        "kubuntu",
        "Kubuntu",
        "Ubuntu LTS with the KDE Plasma desktop.",
        "https://kubuntu.org/",
        _ubuntu_flavour("kubuntu"),
    ),
    Distro(
        "xubuntu",
        "Xubuntu",
        "Ubuntu LTS with the Xfce desktop. Light on old computers.",
        "https://xubuntu.org/",
        _ubuntu_flavour("xubuntu"),
    ),
    Distro(
        "lubuntu",
        "Lubuntu",
        "Ubuntu LTS with the LXQt desktop. Very light.",
        "https://lubuntu.me/",
        _ubuntu_flavour("lubuntu"),
    ),
    Distro(
        "ubuntu-budgie",
        "Ubuntu Budgie",
        "Ubuntu LTS with the Budgie desktop.",
        "https://ubuntubudgie.org/",
        _ubuntu_flavour("ubuntu-budgie"),
    ),
    Distro(
        "ubuntu-mate",
        "Ubuntu MATE",
        "Ubuntu LTS with the MATE desktop. Classic layout.",
        "https://ubuntu-mate.org/",
        _ubuntu_flavour("ubuntu-mate"),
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
    Distro(
        "void",
        "Void Linux",
        "Independent rolling release with the Xfce live desktop.",
        "https://voidlinux.org/",
        _void,
    ),
    Distro(
        "rocky",
        "Rocky Linux Minimal",
        "Server Linux that follows Red Hat Enterprise Linux. Text installer.",
        "https://rockylinux.org/",
        _rocky,
    ),
    Distro(
        "nixos",
        "NixOS GNOME",
        "Declarative Linux distribution. GNOME live desktop.",
        "https://nixos.org/",
        _nixos,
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


def load_custom_entries(path: Path) -> tuple[list[CustomEntry], list[str]]:
    """Read custom_distros.json. Returns the good entries and a list of problems."""
    if not path.exists():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [], [f"Could not read {path.name}: {exc}"]
    if isinstance(data, dict):
        data = data.get("distros", [])
    if not isinstance(data, list):
        return [], [f"{path.name} must contain a list of distros."]
    entries: list[CustomEntry] = []
    problems: list[str] = []
    for index, item in enumerate(data):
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
    """Add one entry to custom_distros.json, keeping the other good entries."""
    entries, _problems = load_custom_entries(path)
    entries.append(entry)
    payload = []
    for item in entries:
        row = {"name": item.name, "url": item.url}
        if item.sha256:
            row["sha256"] = item.sha256
        payload.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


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

    return Distro(
        id=f"custom-{index}",
        name=entry.name,
        description=f"Custom ISO from {host}",
        homepage=entry.url,
        resolver=resolve,
    )


def load_custom_distros(path: Path) -> tuple[list[Distro], list[str]]:
    """Return the custom distros from custom_distros.json and any problems found."""
    entries, problems = load_custom_entries(path)
    return [custom_distro(entry, index) for index, entry in enumerate(entries)], problems
