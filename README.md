# Linux USB Stick Builder

A small desktop app for Windows, Linux and macOS that makes one bootable USB
stick with several Linux distros on it. Tick the distros you want, pick the USB
stick, and click **Okay**. The app downloads the newest ISO for each distro,
installs Ventoy on the stick, copies the ISOs, and writes a boot menu. At boot
you pick a distro from the menu.

On Windows and Linux the app asks for administrator rights as soon as it opens.
You can also add your own distro by ISO link (see **Your own ISO** below).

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

1. Tick the distros you want. Each row shows the newest version and its size.
2. Pick your USB stick in the **Target** list. Click **Refresh** after you plug one in.
3. Click **Okay — Build USB Stick** and confirm the warning.
4. Wait. The app shows the steps: download ISOs, get Ventoy, install Ventoy
   (Windows and Linux), copy ISOs, write the boot menu.
5. At the end, remove the stick. On the target computer, open the boot menu
   (often F12, F11 or Esc) and pick the USB stick. Then pick a distro.

## Distros in the menu

| Distro | ISO source |
| --- | --- |
| Ubuntu Desktop (LTS, GNOME) | releases.ubuntu.com |
| Ubuntu Server (LTS) | releases.ubuntu.com |
| Kubuntu | cdimage.ubuntu.com |
| Xubuntu | cdimage.ubuntu.com |
| Lubuntu | cdimage.ubuntu.com |
| Ubuntu Budgie | cdimage.ubuntu.com |
| Ubuntu MATE | cdimage.ubuntu.com |
| Linux Mint Cinnamon | kernel.org Linux Mint mirror |
| Fedora Workstation | kernel.org Fedora mirror (Fedora's own host blocks scripted requests) |
| Debian Netinst | cdimage.debian.org |
| Arch Linux | geo.mirror.pkgbuild.com |
| Kali Linux Installer | kali.download |
| openSUSE Tumbleweed | download.opensuse.org |
| Void Linux (XFCE live) | repo-default.voidlinux.org |
| Rocky Linux Minimal | download.rockylinux.org |
| NixOS GNOME | channels.nixos.org |

The app does not hardcode ISO versions. On start it reads each distro's own
download page and finds the newest ISO, its size, and its SHA256 checksum. To add
a built-in distro, add a resolver and an entry to `DISTROS` in `catalog.py`.

## Your own ISO

Click **Add custom ISO by URL...** in the Distros bar and fill in:

- **Name**: what the boot menu shows, for example `My Rescue ISO`
- **ISO URL**: a direct link that ends with `.iso`
- **SHA256** (optional): the 64-character checksum. Without it the download
  cannot be checked, so use it when the site gives you one.

The app saves each custom distro in `custom_distros.json` next to the app: next
to `LinuxUSBBuilder.exe` on Windows, next to the binary on Linux, and in
`~/Library/Application Support/LinuxUsbBuilder` in the macOS app. The list is
loaded on every start. You can also edit the file by hand:

```json
[
  {
    "name": "My Rescue ISO",
    "url": "https://example.com/rescue.iso",
    "sha256": "optional 64 hex characters"
  }
]
```

Entries with a bad URL or a bad SHA256 are skipped, and the log shows why. To
remove a custom distro, delete its entry from the file and restart the app.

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
http_util.py      HTTP fetch, SHA256 helpers, verified download
systemusb.py      picks the backend for the running system
winusb.py         Windows: admin, USB disks, Ventoy2Disk.exe, drive letter, flush
linuxusb.py       Linux: root, lsblk disks, Ventoy2Disk.sh, mount/unmount
macusb.py         macOS: diskutil disks, existing Ventoy stick, mount/unmount
usbcommon.py      shared UsbDisk description
make_icons.py     builds icon.png, icon.ico and icon.icns from the logo (needs Pillow)
assets/           app logo: logo-source.jpg, icon.png, icon.ico, icon.icns
custom_distros.json  your own ISO links (created when you add one)
cache/            downloaded ISOs and Ventoy
```

The cache folder sits next to the app: next to `LinuxUSBBuilder.exe` on Windows,
next to the binary on Linux, and in `~/Library/Application Support/LinuxUsbBuilder`
in the macOS app. Downloaded ISOs stay in `cache/iso/`. The next build reuses
them when the file still matches the distro's current SHA256. Downloads go to
`*.part` first and are kept only after the size and SHA256 pass. A failed or
cancelled download leaves no partial file in the cache.

## Check without touching a USB stick

```bash
python app.py --check
```

This lists USB disks, looks up every distro's current ISO and checksum, and
finds the latest Ventoy release. It writes nothing.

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
`python make_icons.py`.

## Notes

- The Windows exe is not code-signed, so SmartScreen may show a warning. Choose
  **More info > Run anyway**.
- The macOS build is universal (Intel and Apple Silicon) and not notarized.
- The Linux binary needs the Tk libraries (`python3-tk`) and `lsblk`, `mount`,
  and `pkexec` (usually part of PolicyKit) on the machine.
