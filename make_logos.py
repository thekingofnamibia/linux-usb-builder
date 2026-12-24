"""Build the small distro logo icons in assets/logos/ from each distro's own site.

Run:  python make_logos.py        (needs Pillow and an internet connection)
Each icon is a 32x32 PNG with transparent padding, used next to the distro name.
The logos are trademarks of their projects.
"""

from __future__ import annotations

import io
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
OUT = ASSETS / "logos"
SIZE = 32

# name: (url, crop box in the source image or None; crop is left, top, right, bottom in pixels)
SOURCES: dict[str, tuple[str, tuple[int, int, int, int] | None]] = {
    "ubuntu": ("https://assets.ubuntu.com/v1/29985a98-ubuntu-logo32.png", None),
    "mint": ("https://linuxmint.com/favicon.ico", None),
    "fedora": ("https://fedoraproject.org/favicon.ico", None),
    "debian": ("https://www.debian.org/favicon.ico", None),
    # The Arch logo on archlinux.org is a wordmark (600x199). The "A" mark is at x 23..173, y 17..182.
    # Stop at x 173 to leave out the small TM mark next to it.
    "arch": ("https://archlinux.org/static/logos/archlinux-logo-dark-90dpi.png", (23, 17, 173, 182)),
    "kali": ("https://www.kali.org/favicon.ico", None),
    "opensuse": ("https://www.opensuse.org/favicon.ico", None),
    # The round Void mark reads better at small sizes than the wordmark.
    "void": ("https://voidlinux.org/assets/img/favicon.png", None),
    "rocky": ("https://rockylinux.org/favicon.png", None),
    "nixos": ("https://nixos.org/favicon.ico", None),
    "mx": ("https://github.com/MX-Linux.png", None),
    "antix": ("https://antixlinux.com/wp-content/uploads/2017/03/logo_antiX-100x100.png", None),
    "puppy": ("https://distro.ibiblio.org/puppylinux/puppy-bookwormpup/puppylogo96.png", None),
    "parrot": ("https://parrotsec.org/favicon.png", None),
    # Tiny Core's logo is the wordmark "tiny core". The disc that forms the "o" is the mark.
    "tinycore": ("http://tinycorelinux.net/images/logo.png", (32, 0, 75, 58)),
}

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LinuxUsbBuilder/1.1"}


def fit_icon(source: Image.Image, crop: tuple[int, int, int, int] | None) -> Image.Image:
    image = source.convert("RGBA")
    if crop is not None:
        image = image.crop(crop)
    image.thumbnail((SIZE - 2, SIZE - 2), Image.LANCZOS)
    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    canvas.alpha_composite(image, ((SIZE - image.width) // 2, (SIZE - image.height) // 2))
    return canvas


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (url, crop) in SOURCES.items():
        source = Image.open(io.BytesIO(fetch(url)))
        icon = fit_icon(source, crop)
        icon.save(OUT / f"{name}.png")
        print(f"{name}.png: {source.size} -> {icon.size}")

    # Generic icon for custom ISOs: the app logo.
    app_logo = Image.open(ASSETS / "icon.png")
    fit_icon(app_logo, None).save(OUT / "custom.png")
    print("custom.png: from assets/icon.png")


if __name__ == "__main__":
    main()
