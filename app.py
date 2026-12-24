"""Linux USB Stick Builder.

Pick distros, pick a USB stick, click Okay. The app downloads the ISOs, installs
Ventoy on the stick (Windows and Linux), copies the ISOs, and writes a boot menu.

Run:  python app.py
Check the distro links and USB list without building:  python app.py --check
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError:  # headless systems: the --check mode still works
    tk = None  # type: ignore[assignment]
    messagebox = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]

import builder
import catalog
import systemusb
from catalog import DISTROS, Distro, IsoInfo, resolve_distro


def resource_path(*parts: str) -> Path:
    """Path of a bundled file (assets, ...) in source runs and in PyInstaller builds."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base.joinpath(*parts)


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.queue: queue.Queue = queue.Queue()
        self.infos: dict[str, IsoInfo] = {}
        self.distros: list[Distro] = []
        self.disk_vars: dict[str, tk.BooleanVar] = {}
        self.row_status: dict[str, ttk.Label] = {}
        self.disks: list = []
        self.busy = False
        self.cancel_event = threading.Event()
        self._last_progress_push = 0.0
        self._icon = None
        self._header_icon = None

        self.can_install_ventoy = systemusb.supported() and systemusb.can_install_ventoy()

        root.title("Linux USB Stick Builder")
        root.geometry("840x820")
        root.minsize(720, 680)
        self._build_ui()
        self._set_window_icon()
        self._load_distros()
        self._refresh_drives()
        root.after(100, self._poll)

    # ------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        frame = ttk.Frame(self.root, padding=16)
        frame.pack(fill="both", expand=True)

        header = ttk.Frame(frame)
        header.pack(fill="x")
        icon_png = resource_path("assets", "icon.png")
        if icon_png.exists():
            try:
                full = tk.PhotoImage(file=str(icon_png))
                self._header_icon = full.subsample(4, 4)
                ttk.Label(header, image=self._header_icon).pack(side="left", padx=(0, 12))
            except Exception:
                pass
        title_box = ttk.Frame(header)
        title_box.pack(side="left", fill="x", expand=True)
        ttk.Label(title_box, text="Linux USB Stick Builder", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(
            title_box,
            text="Pick the distros you want, pick a USB stick, then click Okay. "
            "The app downloads the ISOs and makes the stick bootable with a menu.",
            wraplength=620,
        ).pack(anchor="w", pady=(2, 0))

        if systemusb.supported() and not self.can_install_ventoy:
            ttk.Label(
                frame,
                text="On this system Ventoy cannot be installed. Use a USB stick that already has "
                "Ventoy on it (made once with the Windows or Linux app). This app adds or updates "
                "the distros on it.",
                wraplength=760,
                foreground="#8a5a00",
            ).pack(anchor="w", pady=(10, 0))

        list_wrap = ttk.LabelFrame(frame, text="Distros", padding=8)
        list_wrap.pack(fill="both", expand=True, pady=(12, 0))

        list_bar = ttk.Frame(list_wrap)
        list_bar.pack(fill="x", pady=(0, 6))
        ttk.Button(list_bar, text="Add custom ISO by URL...", command=self._open_custom_dialog).pack(side="right")
        ttk.Label(
            list_bar,
            text="Use your own ISO? Add its link. Custom ISOs are saved in custom_distros.json next to the app.",
            foreground="#666666",
        ).pack(side="left")

        canvas = tk.Canvas(list_wrap, highlightthickness=0, height=250)
        scroll = ttk.Scrollbar(list_wrap, orient="vertical", command=canvas.yview)
        self.list_inner = ttk.Frame(canvas)
        self.list_inner.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.list_inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        target_title = (
            "USB stick (all data on it will be erased)"
            if self.can_install_ventoy
            else "USB stick (must have Ventoy on it; ISOs with the same name are replaced)"
        )
        drive_box = ttk.LabelFrame(frame, text=target_title, padding=8)
        drive_box.pack(fill="x", pady=(10, 0))
        row = ttk.Frame(drive_box)
        row.pack(fill="x")
        ttk.Label(row, text="Target:").pack(side="left")
        self.drive_var = tk.StringVar()
        self.drive_combo = ttk.Combobox(row, textvariable=self.drive_var, state="readonly", width=64)
        self.drive_combo.pack(side="left", padx=8, fill="x", expand=True)
        self.drive_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_summary())
        ttk.Button(row, text="Refresh", command=self._refresh_drives).pack(side="left")
        self.summary_var = tk.StringVar(value="Looking for USB sticks ...")
        ttk.Label(drive_box, textvariable=self.summary_var, foreground="#444444", wraplength=760).pack(
            anchor="w", pady=(6, 0)
        )

        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(frame, textvariable=self.status_var, wraplength=760).pack(anchor="w", pady=(12, 4))
        self.progress = ttk.Progressbar(frame, mode="determinate", maximum=100.0)
        self.progress.pack(fill="x")

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(10, 0))
        self.okay_btn = ttk.Button(buttons, text="Okay — Build USB Stick", command=self._on_okay, width=26)
        self.okay_btn.pack(side="left")
        self.cancel_btn = ttk.Button(buttons, text="Cancel", command=self._on_cancel, state="disabled", width=12)
        self.cancel_btn.pack(side="left", padx=(8, 0))

        if systemusb.supported() and systemusb.needs_admin() and not systemusb.is_admin():
            banner = ttk.Frame(frame, padding=(0, 8, 0, 0))
            banner.pack(fill="x")
            ttk.Label(
                banner,
                text="This app needs administrator rights to write to the USB stick.",
                foreground="#a33",
            ).pack(side="left")
            ttk.Button(banner, text="Restart as administrator", command=self._restart_as_admin).pack(side="right")

        log_box = ttk.LabelFrame(frame, text="Log", padding=4)
        log_box.pack(fill="both", expand=True, pady=(10, 0))
        log_scroll = ttk.Scrollbar(log_box, orient="vertical")
        self.log_text = tk.Text(
            log_box,
            height=6,
            wrap="word",
            state="disabled",
            relief="flat",
            background="#f7f7f7",
            font=("Consolas", 9),
            yscrollcommand=log_scroll.set,
        )
        log_scroll.configure(command=self.log_text.yview)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

    def _set_window_icon(self) -> None:
        png = resource_path("assets", "icon.png")
        if png.exists():
            try:
                self._icon = tk.PhotoImage(file=str(png))
                self.root.iconphoto(True, self._icon)
            except Exception:
                self._icon = None
        if sys.platform == "win32":
            ico = resource_path("assets", "icon.ico")
            if ico.exists():
                try:
                    self.root.iconbitmap(default=str(ico))
                except Exception:
                    pass

    # ------------------------------------------------------------ distro rows

    def _load_distros(self) -> None:
        custom, problems = catalog.load_custom_distros(builder.CUSTOM_DISTROS_FILE)
        for problem in problems:
            self._append_log(f"Custom distro problem: {problem}")
        self.distros = [*DISTROS, *custom]
        for distro in self.distros:
            self._add_distro_row(distro)
        self._update_summary()
        for distro in self.distros:
            self._start_resolve(distro)

    def _add_distro_row(self, distro: Distro, checked: bool = False) -> None:
        row = ttk.Frame(self.list_inner, padding=(2, 4))
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)
        var = tk.BooleanVar(value=checked)
        check = ttk.Checkbutton(row, text=distro.name, variable=var, command=self._update_summary)
        check.grid(row=0, column=0, sticky="w")
        info_label = ttk.Label(row, text="looking up the newest ISO ...", foreground="#666666")
        info_label.grid(row=0, column=1, sticky="e")
        ttk.Label(row, text=distro.description, foreground="#777777", font=("Segoe UI", 9)).grid(
            row=1, column=0, columnspan=2, sticky="w", padx=(24, 0)
        )
        self.disk_vars[distro.id] = var
        self.row_status[distro.id] = info_label

    def _open_custom_dialog(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Add custom ISO")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=16)
        body.pack(fill="both", expand=True)

        ttk.Label(body, text="Add your own ISO by URL", font=("Segoe UI", 11, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(
            body,
            text="It is saved in custom_distros.json next to the app, so it stays in the list.",
            foreground="#666666",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 10))

        ttk.Label(body, text="Name:").grid(row=2, column=0, sticky="w", pady=4)
        name_var = tk.StringVar()
        name_entry = ttk.Entry(body, textvariable=name_var, width=56)
        name_entry.grid(row=2, column=1, sticky="we", padx=(8, 0), pady=4)

        ttk.Label(body, text="ISO URL:").grid(row=3, column=0, sticky="w", pady=4)
        url_var = tk.StringVar()
        url_entry = ttk.Entry(body, textvariable=url_var, width=56)
        url_entry.grid(row=3, column=1, sticky="we", padx=(8, 0), pady=4)

        ttk.Label(body, text="SHA256 (optional):").grid(row=4, column=0, sticky="w", pady=4)
        sha_var = tk.StringVar()
        ttk.Entry(body, textvariable=sha_var, width=56).grid(row=4, column=1, sticky="we", padx=(8, 0), pady=4)

        ttk.Label(
            body,
            text="The URL must end with .iso. A SHA256 is strongly recommended.\n"
            "Without it, the app cannot check that the download is complete and correct.",
            foreground="#777777",
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(6, 10))

        def submit(_event=None) -> None:
            try:
                entry = catalog.validate_custom(name_var.get(), url_var.get(), sha_var.get())
            except ValueError as exc:
                messagebox.showwarning("Check the entry", str(exc), parent=dialog)
                return
            try:
                catalog.add_custom_entry(builder.CUSTOM_DISTROS_FILE, entry)
            except OSError as exc:
                messagebox.showerror("Could not save", f"Could not save custom_distros.json: {exc}", parent=dialog)
                return
            index = sum(1 for item in self.distros if item.id.startswith("custom-"))
            distro = catalog.custom_distro(entry, index)
            self.distros.append(distro)
            self._add_distro_row(distro, checked=True)
            self._start_resolve(distro)
            self._update_summary()
            self._append_log(f"Added custom ISO '{entry.name}': {entry.url}")
            dialog.destroy()

        buttons = ttk.Frame(body)
        buttons.grid(row=6, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Add", command=submit).pack(side="left")
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="left", padx=(8, 0))
        dialog.bind("<Return>", submit)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 3
        dialog.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        name_entry.focus_set()

    # ------------------------------------------------------------ background lookups

    def _start_resolve(self, distro: Distro) -> None:
        threading.Thread(target=self._resolve_one, args=(distro,), daemon=True).start()

    def _resolve_one(self, distro: Distro) -> None:
        try:
            info = resolve_distro(distro)
            self.queue.put(("resolved", distro.id, info, None))
        except Exception as exc:
            self.queue.put(("resolved", distro.id, None, f"{type(exc).__name__}: {exc}"))

    def _refresh_drives(self) -> None:
        if not systemusb.supported():
            self.summary_var.set(f"Writing USB sticks is not supported on this system ({sys.platform}).")
            return
        threading.Thread(target=self._list_disks, daemon=True).start()

    def _list_disks(self) -> None:
        try:
            self.queue.put(("drives", systemusb.list_usb_disks(), None))
        except Exception as exc:
            self.queue.put(("drives", [], str(exc)))

    # ------------------------------------------------------------ actions

    def _restart_as_admin(self) -> None:
        if not systemusb.relaunch_as_admin():
            messagebox.showerror(
                "Restart failed",
                "Could not show the administrator prompt.\n\n"
                "Start the app as administrator: on Windows right-click it and choose "
                "'Run as administrator'; on Linux start it with pkexec or sudo.",
            )
            return
        self.root.destroy()

    def _selected_disk(self):
        label = self.drive_var.get()
        for disk in self.disks:
            if disk.label == label:
                return disk
        return None

    def _update_summary(self) -> None:
        chosen = [distro for distro in self.distros if self.disk_vars[distro.id].get()]
        disk = self._selected_disk()
        if not chosen:
            text = "No distros selected yet."
        else:
            known = [self.infos[d.id] for d in chosen if d.id in self.infos]
            total = sum(info.size for info in known)
            text = f"{len(chosen)} distro(s) selected"
            if known:
                text += f" · about {builder.format_size(total)} to download"
            if len(known) < len(chosen):
                text += " · some lookups still running"
        if disk:
            text += f" · USB stick capacity {builder.format_size(disk.size)}"
        self.summary_var.set(text)

    def _on_okay(self) -> None:
        if self.busy:
            return
        if not systemusb.supported():
            messagebox.showerror("Not supported", f"Writing a bootable USB stick is not supported on this system ({sys.platform}).")
            return
        if systemusb.needs_admin() and not systemusb.is_admin():
            if messagebox.askyesno(
                "Administrator rights needed",
                "This app needs administrator rights to write to the USB stick.\n\nRestart the app as administrator?",
            ):
                self._restart_as_admin()
            return
        distros = [distro for distro in self.distros if self.disk_vars[distro.id].get()]
        if not distros:
            messagebox.showinfo("Pick a distro", "Tick at least one distro in the list.")
            return
        disk = self._selected_disk()
        if disk is None:
            messagebox.showinfo("Pick a USB stick", "No USB stick is selected. Plug one in, click Refresh, then pick it.")
            return

        total = 0
        all_known = True
        for distro in distros:
            info = self.infos.get(distro.id)
            if info is None:
                all_known = False
            else:
                total += info.size
        if all_known and total > disk.size - builder.USB_OVERHEAD_BYTES:
            messagebox.showwarning(
                "USB stick is too small",
                f"The selected ISOs need {builder.format_size(total)}. "
                f"The USB stick only has {builder.format_size(disk.size)}.",
            )
            return

        size_text = builder.format_size(total) if all_known and total else "size will be checked when the build starts"
        if self.can_install_ventoy:
            warning = (
                f"This will ERASE the whole USB stick:\n\n    {disk.label}\n\n"
                "All files on it will be lost.\n\n"
                f"Then the app installs the boot loader and copies {len(distros)} ISO file(s) ({size_text}).\n\n"
                "Continue?"
            )
        else:
            warning = (
                f"This writes the chosen ISOs to the Ventoy USB stick:\n\n    {disk.label}\n\n"
                "The stick must already have Ventoy on it. Files on it with the same name are replaced.\n\n"
                f"Add {len(distros)} ISO file(s) ({size_text}).\n\nContinue?"
            )
        if not messagebox.askokcancel(
            "Erase the USB stick?" if self.can_install_ventoy else "Write to the USB stick?",
            warning,
            icon="warning",
            default="cancel",
        ):
            return
        self._start_build(disk, distros)

    def _on_cancel(self) -> None:
        if not self.busy:
            return
        self.cancel_event.set()
        self.cancel_btn.configure(state="disabled")
        self.status_var.set("Cancelling after the current step ...")

    def _start_build(self, disk, distros: list[Distro]) -> None:
        self.busy = True
        self.cancel_event.clear()
        self.okay_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal", text="Cancel")
        self.progress["value"] = 0
        self._append_log(f"Starting build on {disk.label}.")
        threading.Thread(target=self._build_worker, args=(disk, distros), daemon=True).start()

    def _build_worker(self, disk, distros: list[Distro]) -> None:
        def log(message: str) -> None:
            self.queue.put(("log", message))

        def status(message: str) -> None:
            self.queue.put(("status", message))

        def progress(value: float) -> None:
            now = time.monotonic()
            if now - self._last_progress_push >= 0.1 or value >= 100:
                self._last_progress_push = now
                self.queue.put(("progress", value))

        try:
            infos = builder.build_usb(disk, distros, dict(self.infos), log, status, progress, self.cancel_event)
            self.queue.put(("done", infos))
        except builder.Cancelled:
            self.queue.put(("cancelled", None))
        except Exception as exc:
            self.queue.put(("error", str(exc)))

    # ------------------------------------------------------------ queue

    def _poll(self) -> None:
        try:
            while True:
                event = self.queue.get_nowait()
                self._handle(event)
        except queue.Empty:
            pass
        try:
            if self.root.winfo_exists():
                self.root.after(100, self._poll)
        except tk.TclError:
            pass

    def _handle(self, event: tuple) -> None:
        kind, payload, *rest = event
        if kind == "resolved":
            distro_id, info, error = payload, rest[0], rest[1]
            label = self.row_status[distro_id]
            if info is not None:
                self.infos[distro_id] = info
                text = f"{builder.format_size(info.size)}"
                if info.version:
                    text = f"{info.version}  ·  {text}"
                label.configure(text=text, foreground="#2e6b2e")
            else:
                short = (error or "lookup failed")[:70]
                label.configure(text=f"lookup failed: {short}", foreground="#a33")
            self._update_summary()
        elif kind == "drives":
            disks, error = payload, rest[0]
            self.disks = disks
            labels = [disk.label for disk in disks]
            self.drive_combo["values"] = labels
            if self.drive_var.get() not in labels:
                self.drive_var.set(labels[0] if labels else "")
            if error:
                self._append_log(f"Could not list USB sticks: {error}")
            self._update_summary()
        elif kind == "log":
            self._append_log(payload)
        elif kind == "status":
            self.status_var.set(payload)
        elif kind == "progress":
            self.progress["value"] = max(0.0, min(100.0, float(payload)))
        elif kind == "done":
            self._finish()
            self.progress["value"] = 100
            self.status_var.set("USB stick is ready.")
            messagebox.showinfo(
                "USB stick ready",
                "The USB stick is ready.\n\n"
                "1. Restart the computer.\n"
                "2. Open the boot menu (often F12, F11 or Esc at power-on).\n"
                "3. Pick the USB stick.\n"
                "4. Pick a distro from the menu.\n\n"
                "If the stick does not boot, turn off Secure Boot or pick the UEFI entry for the stick.",
            )
            self._refresh_drives()
        elif kind == "error":
            self._finish()
            self.status_var.set("Build failed.")
            self._append_log(f"ERROR: {payload}")
            messagebox.showerror("Build failed", str(payload))
            self._refresh_drives()
        elif kind == "cancelled":
            self._finish()
            self.status_var.set("Cancelled.")
            self._append_log("Build cancelled by the user.")
            messagebox.showinfo("Cancelled", "The build was cancelled. The USB stick may be empty or partly written.")
            self._refresh_drives()

    def _finish(self) -> None:
        self.busy = False
        self.okay_btn.configure(state="normal")
        self.cancel_btn.configure(state="disabled", text="Cancel")

    def _append_log(self, text: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")


# ---------------------------------------------------------------- --check


def run_check() -> int:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    lines: list[str] = []

    def emit(line: str = "") -> None:
        lines.append(line)

    emit("== Environment ==")
    emit(f"platform: {systemusb.platform_name()} ({sys.platform})")
    emit(f"supported: {systemusb.supported()}")
    if systemusb.supported():
        emit(f"admin: {systemusb.is_admin()} | needs admin: {systemusb.needs_admin()}")
        emit(f"can install Ventoy: {systemusb.can_install_ventoy()}")
        try:
            disks = systemusb.list_usb_disks()
            if not disks:
                emit("usb disks: none connected")
            for disk in disks:
                emit(f"usb disk: {disk.label}")
        except Exception as exc:
            emit(f"usb disk list failed: {exc}")

    custom_distros, custom_problems = catalog.load_custom_distros(builder.CUSTOM_DISTROS_FILE)
    emit("")
    emit("== Custom distros ==")
    emit(f"file: {builder.CUSTOM_DISTROS_FILE}")
    for problem in custom_problems:
        emit(f"[warn] {problem}")
    if not custom_distros:
        emit("none")
    all_distros = [*DISTROS, *custom_distros]

    emit("")
    emit("== Distros ==")

    def one(distro: Distro):
        try:
            return distro.id, resolve_distro(distro), None
        except Exception as exc:
            return distro.id, None, f"{type(exc).__name__}: {exc}"

    ok = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(one, distro) for distro in all_distros]
        for future in as_completed(futures):
            distro_id, info, error = future.result()
            if info is not None:
                ok += 1
                emit(f"[ok] {info.menu_label}")
                emit(f"     {info.filename}  {builder.format_size(info.size)}  sha256 {info.sha256[:12] or '(none)'}...")
                emit(f"     {info.url}")
            else:
                emit(f"[FAIL] {distro_id}: {error}")
    emit("")
    emit(f"{ok}/{len(all_distros)} distros resolved.")

    emit("")
    emit("== Ventoy ==")
    ventoy_ok = False
    if systemusb.supported() and not systemusb.can_install_ventoy():
        emit("[skip] This system cannot install Ventoy. An existing Ventoy stick is required.")
        ventoy_ok = True
    else:
        try:
            release = builder.resolve_ventoy()
            emit(f"[ok] Ventoy {release.version}  {release.archive_name}  sha256 {release.sha256[:12]}...")
            ventoy_ok = True
        except Exception as exc:
            emit(f"[FAIL] Ventoy: {type(exc).__name__}: {exc}")

    ok = ok == len(all_distros) and ventoy_ok and systemusb.supported()
    report = "\n".join(lines)
    if sys.stdout is not None:
        print(report)
    else:
        # Windowed build has no console. Write the report to a file instead.
        try:
            builder.CACHE_DIR.mkdir(parents=True, exist_ok=True)
            (builder.CACHE_DIR / "check-report.txt").write_text(report + "\n", encoding="utf-8")
        except OSError:
            pass
    return 0 if ok else 1


def main() -> int:
    if "--check" in sys.argv[1:]:
        return run_check()
    if systemusb.supported() and systemusb.needs_admin() and not systemusb.is_admin():
        # Ask for administrator rights first. If the user says no, the window still
        # opens and shows a button to restart as administrator.
        if systemusb.relaunch_as_admin():
            return 0
    if tk is None:
        sys.stderr.write("Tkinter is missing. Install the Tk package for Python (for example python3-tk) and try again.\n")
        return 2
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
