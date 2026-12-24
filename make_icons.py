"""Build the app icon files from assets/logo-source.jpg.

Run:  python make_icons.py        (needs Pillow)
Writes assets/icon.png, assets/icon.ico and assets/icon.icns.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"

ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]

# ICNS chunk types and pixel sizes. Each chunk holds a PNG image.
ICNS_CHUNKS = [
    ("icp4", 16),
    ("icp5", 32),
    ("icp6", 64),
    ("ic07", 128),
    ("ic08", 256),
    ("ic09", 512),
    ("ic10", 1024),
    ("ic11", 32),
    ("ic12", 64),
    ("ic13", 256),
    ("ic14", 512),
]


def main() -> None:
    source = Image.open(ASSETS / "logo-source.jpg").convert("RGBA")

    source.resize((512, 512), Image.LANCZOS).save(ASSETS / "icon.png")

    icon = source.resize((256, 256), Image.LANCZOS)
    icon.save(ASSETS / "icon.ico", format="ICO", sizes=[(size, size) for size in ICO_SIZES])

    chunks: list[bytes] = []
    for kind, size in ICNS_CHUNKS:
        buf = io.BytesIO()
        source.resize((size, size), Image.LANCZOS).save(buf, format="PNG")
        data = buf.getvalue()
        chunks.append(kind.encode("ascii") + struct.pack(">I", len(data) + 8) + data)
    payload = b"icns" + struct.pack(">I", 8 + sum(len(chunk) for chunk in chunks)) + b"".join(chunks)
    (ASSETS / "icon.icns").write_bytes(payload)

    for name in ("icon.png", "icon.ico", "icon.icns"):
        print(f"{name}: {(ASSETS / name).stat().st_size} bytes")


if __name__ == "__main__":
    main()
