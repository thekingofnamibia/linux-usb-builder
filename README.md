# Linux USB Stick Builder

A small desktop app for Windows, Linux and macOS that makes one bootable USB
stick with several Linux distros on it. Tick the distros you want, pick the USB
stick, and click **Okay**. The app downloads the newest ISO for each distro,
installs Ventoy on the stick, copies the ISOs, and writes a boot menu. At boot
you pick a distro from the menu.

Each distro row has its logo and shows the newest version and size. Where a
distro has more than one desktop, edition or size, a small arrow next to the
name opens the list: click the arrow and pick one (for example Ubuntu Desktop,
Ubuntu Server, Kubuntu or Xubuntu; Fedora GNOME or KDE; Debian Netinst or DVD).

On Windows and Linux the app asks for administrator rights as soon as it opens.
You can also add, edit and remove your own distro by ISO link in the app (see
**Your own ISO** below).

## What each system can do

| System | Make a new stick | Add distros to a Ventoy stick |
| --- | --- | --- |
| Windows 10/11 | Yes | Yes |
| Linux | Yes | Yes |
| macOS | No (Ventoy has no macOS installer) | Yes |

On macOS the app uses a stick that already has Ventoy on it. Make the stick once
with the Windows or Linux app, then use the macOS app to add or update distros.
Ventoy's own download page lists installers for Windows and Linux only.

## Requirements

- Windows 10/11 or Linux: administrator rights (needed to write to the USB stick).
  The app offers to restart itself with administrator rights.
- macOS: no administrator rights needed.
- A USB stick with enough space (all data on it is erased on Windows and Linux,
  and a new stick is formatted).
- An internet connection.
- To run from source: Python 3.10 or newer, with Tkinter (part of the standard
  Python installers on Windows and macOS; on Linux install `python3-tk`).

## Download and run

Get the build for your system from the **Releases** page (or the **Actions**
tab, artifacts):

| System | File | How to run |
| --- | --- | --- |
| Windows | `LinuxUSBBuilder.exe` | Double-click it |
| Linux | `LinuxUSBBuilder-linux-x86_64.tar.gz` | `tar -xzf ...`, then `./LinuxUSBBuilder` |
| macOS | `LinuxUSBBuilder-macos.zip` | Unzip, then open `LinuxUSBBuilder.app` |

macOS blocks apps that are not signed by a known developer. If macOS will not
open the app, right-click it and choose **Open**, or run
`xattr -dr com.apple.quarantine LinuxUSBBuilder.app` in Terminal.

## Run from source

```bash
python app.py
```

1. Tick the distros you want. Each row shows the distro logo, the newest version
   and its size. Use the small arrow next to a distro name to pick the desktop,
   edition or size when there is more than one. If a lookup fails (for example
   a network error), the row says `lookup failed`, the log shows the full error,
   and **Check again** looks up every distro again.
2. Pick your USB stick in the **Target** list. Click **Refresh** after you plug one in.
3. Click **Okay — Build USB Stick** and confirm the warning.
4. Wait. The app shows the steps: download ISOs, get Ventoy, install Ventoy
   (Windows and Linux), copy ISOs, write the boot menu.
5. At the end, remove the stick. On the target computer, open the boot menu
   (often F12, F11 or Esc) and pick the USB stick. Then pick a distro.

The window opens at a size that fits your screen and grows with it. The distro
list scrolls (mouse wheel works); the USB stick, buttons and log stay visible.

## Distros in the menu

| Distro | Variants (arrow menu) | ISO source |
| --- | --- | --- |
| Ubuntu | Desktop (GNOME), Server, Kubuntu, Xubuntu, Lubuntu, Budgie, MATE | releases.ubuntu.com, cdimage.ubuntu.com |
| Linux Mint | Cinnamon, MATE, Xfce | kernel.org Linux Mint mirror |
| Fedora | Workstation (GNOME), KDE Plasma | kernel.org Fedora mirror (Fedora's own host blocks scripted requests) |
| Debian | Netinst (small), DVD (full) | cdimage.debian.org |
| Arch Linux | x86_64 | geo.mirror.pkgbuild.com |
| Kali Linux | Installer (full), Netinst (small) | kali.download |
| openSUSE Tumbleweed | DVD (full), NET (small) | download.opensuse.org |
| Void Linux | XFCE (live desktop), Base (no desktop) | repo-default.voidlinux.org |
| Rocky Linux | Minimal (small), DVD (full) | download.rockylinux.org |
| NixOS | GNOME (graphical), Minimal (no desktop) | releases.nixos.org |
| MX Linux | Xfce, KDE Plasma, Fluxbox | ftp.osuosl.org (MX mirror) |
| antiX | Full (desktop), Core (small) | ftp.osuosl.org (antiX mirror) |
| Puppy Linux | BookwormPup64 (64-bit) | distro.ibiblio.org |
| Parrot OS | Home (everyday), Security (pentest) | deb.parrot.sh |
| Tiny Core Linux | Tiny Core (64-bit desktop), Core (64-bit, no desktop), CorePlus (32-bit, more drivers and apps) | tinycorelinux.net |

The app does not hardcode ISO versions. On start it reads each distro's own
download page and finds the newest ISO, its size, and its SHA256 checksum. To add
a built-in distro, add a resolver and an entry to `DISTROS` in `catalog.py`.
To add a desktop or edition to an existing distro, add one `_v(...)` line to its
variant tuple.

All distros give a SHA256 checksum except Tiny Core Linux. Tiny Core publishes
only MD5 checksums. For Tiny Core the app checks the MD5 checksum and the file
size instead. The download is kept only when both match.

Tiny Core's own site has no HTTPS, so Tiny Core ISOs download over plain HTTP.
The MD5 and size checks still catch a damaged or incomplete download.

## Your own ISO

Click **Add custom ISO by URL...** in the Distros bar and fill in:

- **Name**: what the boot menu shows, for example `My Rescue ISO`
- **ISO URL**: a direct link that ends with `.iso`
- **SHA256** (optional): the 64-character checksum. Without it the download
  cannot be checked, so use it when the site gives you one.

The app saves each custom distro in `custom_distros.json` next to the app: next
to `LinuxUSBBuilder.exe` on Windows, next to the binary on Linux, and in
`~/Library/Application Support/LinuxUsbBuilder` in the macOS app. The list is
loaded on every start. A custom row has **Edit** and **Remove** buttons:

- **Edit** opens the same dialog with the current name, link and SHA256 filled
  in. Change what you need and click **Save**.
- **Remove** asks first, then deletes the entry from the app and from
  `custom_distros.json`.

You can still edit the file by hand if you like:

```json
[
  {
    "name": "My Rescue ISO",
    "url": "https://example.com/rescue.iso",
    "sha256": "optional 64 hex characters"
  }
]
```

Entries with a bad URL or a bad SHA256 are skipped, and the log shows why.

## What the app does to the USB stick

- Downloads Ventoy (from GitHub) and unpacks it. On Windows it runs
  `Ventoy2Disk.exe VTOYCLI /I /PhyDrive:N /FS:exFAT`. On Linux it runs
  `Ventoy2Disk.sh -I /dev/sdX`. Both erase the whole stick.
- On macOS it finds the stick's existing `VTOYEFI` partition, mounts the Ventoy
  data partition, and writes there.
- Copies each ISO to `ISO/` on the stick.
- Writes `ventoy/ventoy.json` with the search root `/ISO` and one menu name per
  ISO, so the boot menu shows names like "Ubuntu Desktop 26.04.1 LTS".
- Flushes the write cache before it says the stick is ready. On Linux and macOS
  it also unmounts the stick.

The boot menu and the booting itself are done by Ventoy. Ventoy supports both
UEFI and legacy BIOS boot, and Secure Boot by default. For the target computer:
turn off Secure Boot if the stick is refused, and pick the UEFI entry for the
stick when both entries are listed.

## Files and cache

```
app.py            Tkinter window, background work, --check
builder.py        download ISOs, get Ventoy, copy ISOs, write ventoy.json
catalog.py        distro list, ISO/checksum resolvers, custom distros
http_util.py      HTTP fetch, SHA256/MD5 helpers, verified download
systemusb.py      picks the backend for the running system
winusb.py         Windows: admin, USB disks, Ventoy2Disk.exe, drive letter, flush
linuxusb.py       Linux: root, lsblk disks, Ventoy2Disk.sh, mount/unmount
macusb.py         macOS: diskutil disks, existing Ventoy stick, mount/unmount
usbcommon.py      shared UsbDisk description
make_icons.py     builds icon.png, icon.ico and icon.icns from the logo (needs Pillow)
make_logos.py     builds the 32x32 distro logos in assets/logos (needs Pillow)
assets/           app logo: logo-source.jpg, icon.png, icon.ico, icon.icns
assets/logos/     one small PNG per distro, shown next to the distro name
custom_distros.json  your own ISO links (created when you add one)
cache/            downloaded ISOs and Ventoy
LICENSE           MIT license text
THIRD_PARTY_NOTICES.md  licenses of the parts bundled into the prebuilt apps
```

The cache folder sits next to the app: next to `LinuxUSBBuilder.exe` on Windows,
next to the binary on Linux, and in `~/Library/Application Support/LinuxUsbBuilder`
in the macOS app. Downloaded ISOs stay in `cache/iso/`. The next build reuses
them when the file still matches the distro's current checksum (SHA256, or MD5
for Tiny Core). Downloads go to `*.part` first and are kept only after the size
and checksum pass. A failed or cancelled download leaves no partial file in the
cache.

## Check without touching a USB stick

```bash
python app.py --check
```

This lists USB disks, looks up the newest ISO, size and checksum (SHA256, or
MD5 for Tiny Core) for every distro and every variant (desktop, edition, size),
and finds the latest Ventoy release. It writes nothing.

## Build the apps

The GitHub Actions workflow `.github/workflows/build.yml` builds all three
versions with PyInstaller on Windows, Ubuntu and macOS runners. Push to `main`
or run the workflow by hand. The artifacts are `LinuxUSBBuilder-windows`,
`LinuxUSBBuilder-linux` and `LinuxUSBBuilder-macos`.

To build the Windows exe by hand (from the project folder):

```bash
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed --name LinuxUSBBuilder ^
  --icon assets/icon.ico --add-data "assets;assets" ^
  --hidden-import winusb --hidden-import linuxusb --hidden-import macusb ^
  --hidden-import systemusb --hidden-import usbcommon app.py
```

The exe is written to `dist/LinuxUSBBuilder.exe`. On Linux and macOS use
`--add-data "assets:assets"` instead, and on macOS add
`--icon assets/icon.icns --target-arch universal2`. The workflow does all of
this for you. To change the logo, replace `assets/logo-source.jpg` and run
`python make_icons.py`. To change a distro logo, edit its source link in
`make_logos.py`, run `python make_logos.py`, and check the results.

## Notes

- The Windows exe is not code-signed, so SmartScreen may show a warning. Choose
  **More info > Run anyway**.
- The macOS build is universal (Intel and Apple Silicon) and not notarized.
- The Linux binary needs the Tk libraries (`python3-tk`) and `lsblk`, `mount`,
  and `pkexec` (usually part of PolicyKit) on the machine.

## License

This app is under the MIT License (see `LICENSE`). You can use, change and
share it, also in closed-source work, as long as the copyright notice and the
license text stay with it. There is no warranty.

The Linux tar and the macOS zip include `LICENSE` and `THIRD_PARTY_NOTICES.md`.
Both files are also on the Releases page, next to the Windows exe.
`THIRD_PARTY_NOTICES.md` lists the third-party parts inside the prebuilt apps
(Python, Tcl/Tk and PyInstaller) and their licenses.

Ventoy and the distro ISOs are not part of this repository. The app downloads
them from their own sites at run time, and each one keeps its own license.
Distro names and logos (`assets/logos/`) belong to their projects and are not
covered by the MIT license.

api key = "sk-1234567890"
