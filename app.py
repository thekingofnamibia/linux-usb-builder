"""Linux USB Stick Builder.

Pick distros (and their desktop or edition), pick a USB stick, click Okay. The
app downloads the ISOs, installs Ventoy on the stick (Windows and Linux), copies
the ISOs, and writes a boot menu.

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
from catalog import DISTROS, CustomEntry, Distro, IsoInfo, Variant, resolve_distro


def resource_path(*parts: str) -> Path:
    """Path of a bundled file (assets, ...) in source runs and in PyInstaller builds."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base.joinpath(*parts)


def font_family() -> str:
    if sys.platform == "win32":
        return "Segoe UI"
    if sys.platform == "darwin":
        return "Helvetica Neue"
    return "DejaVu Sans"


def mono_family() -> str:
    if sys.platform == "win32":
        return "Consolas"
    if sys.platform == "darwin":
        return "Menlo"
    return "DejaVu Sans Mono"


class Lookup:
    """State of one distro's newest-ISO lookup.

    `token` is the number of the newest lookup for this distro (from one counter
    for the whole app). A late answer with an old token is dropped, so an answer
    for an earlier click or edit cannot win.
    """

    __slots__ = ("token", "pending", "failed", "info")

    def __init__(self) -> None:
        self.token = 0
        self.pending = False
        self.failed = False
        self.info: IsoInfo | None = None


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.queue: queue.Queue = queue.Queue()
        self.lookups: dict[str, Lookup] = {}
        self.lookup_seq = 0
        self.distros: list[Distro] = []
        self.disk_vars: dict[str, tk.BooleanVar] = {}
        self.row_status: dict[str, ttk.Label] = {}
        self.row_frames: dict[str, ttk.Frame] = {}
        self.variant_choice: dict[str, Variant] = {}
        self.variant_panels: dict[str, tuple[ttk.Frame, tk.StringVar]] = {}
        self.variant_open: dict[str, bool] = {}
        self.arrow_buttons: dict[str, ttk.Button] = {}
        self.custom_entries: dict[str, CustomEntry] = {}
        self.custom_rows: list[ttk.Frame] = []
        self.logo_images: dict[str, object] = {}
        self.disks: list = []
        self.busy = False
        self.cancel_event = threading.Event()
        self._last_progress_push = 0.0
        self._icon = None
        self._header_icon = None

        self.can_install_ventoy = systemusb.supported() and systemusb.can_install_ventoy()

        root.title("Linux USB Stick Builder")
        self._setup_style()
        self._fit_window()
        self._build_ui()
        self._set_window_icon()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._load_distros()
        self._refresh_drives()
        root.after(100, self._poll)

    # ------------------------------------------------------------ window setup

    def _setup_style(self) -> None:
        family = font_family()
        style = ttk.Style(self.root)
        style.configure("Title.TLabel", font=(family, 18, "bold"))
        style.configure("Subtitle.TLabel", font=(family, 10), foreground="#555555")
        style.configure("Section.TLabelframe.Label", font=(family, 10, "bold"))
        style.configure("Distro.TCheckbutton", font=(family, 11))
        style.configure("Desc.TLabel", font=(family, 9), foreground="#777777")
        style.configure("Info.TLabel", font=(family, 10), foreground="#555555")
        style.configure("Hint.TLabel", font=(family, 9), foreground="#666666")
        style.configure("Note.TLabel", font=(family, 10), foreground="#8a5a00")
        style.configure("Arrow.TButton", padding=(6, 0, 6, 0))
        style.configure("Okay.TButton", font=(family, 11, "bold"), padding=(14, 8))
        style.configure("Variant.TRadiobutton", font=(family, 10))

    def _fit_window(self) -> None:
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(1040, max(880, screen_w - 80))
        height = min(980, max(600, screen_h - 90))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 20)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(880, min(700, height))

    def _build_ui(self) -> None:
        frame = ttk.Frame(self.root, padding=20)
        frame.pack(fill="both", expand=True)

        # Header with logo
        header = ttk.Frame(frame)
        header.pack(fill="x")
        icon_png = resource_path("assets", "icon.png")
        if icon_png.exists():
            try:
                full = tk.PhotoImage(file=str(icon_png))
                self._header_icon = full.subsample(8, 8)
                ttk.Label(header, image=self._header_icon).pack(side="left", padx=(0, 14))
            except Exception:
                pass
        title_box = ttk.Frame(header)
        title_box.pack(side="left", fill="x", expand=True)
        ttk.Label(title_box, text="Linux USB Stick Builder", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            title_box,
            text="Pick the distros you want, pick a USB stick, then click Okay. "
            "The app downloads the ISOs and makes the stick bootable with a menu.",
            style="Subtitle.TLabel",
            wraplength=900,
        ).pack(anchor="w", pady=(3, 0))

        if systemusb.supported() and not self.can_install_ventoy:
            ttk.Label(
                frame,
                text="On this system Ventoy cannot be installed. Use a USB stick that already has "
                "Ventoy on it (made once with the Windows or Linux app). This app adds or updates "
                "the distros on it.",
                style="Note.TLabel",
                wraplength=900,
            ).pack(anchor="w", pady=(12, 0))

        # Fixed blocks at the bottom, so a small screen only shrinks the distro list.
        log_box = ttk.LabelFrame(frame, text=" Log ", padding=6)
        log_box.pack(side="bottom", fill="x", pady=(14, 0))
        log_scroll = ttk.Scrollbar(log_box, orient="vertical")
        self.log_text = tk.Text(
            log_box,
            height=5,
            wrap="word",
            state="disabled",
            relief="flat",
            background="#f7f7f7",
            font=(mono_family(), 9),
            yscrollcommand=log_scroll.set,
        )
        log_scroll.configure(command=self.log_text.yview)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

        if systemusb.supported() and systemusb.needs_admin() and not systemusb.is_admin():
            banner = ttk.Frame(frame, padding=(0, 10, 0, 0))
            banner.pack(side="bottom", fill="x")
            ttk.Label(
                banner,
                text="This app needs administrator rights to write to the USB stick.",
                style="Note.TLabel",
            ).pack(side="left")
            ttk.Button(banner, text="Restart as administrator", command=self._restart_as_admin).pack(side="right")

        buttons = ttk.Frame(frame)
        buttons.pack(side="bottom", fill="x", pady=(12, 0))
        self.okay_btn = ttk.Button(
            buttons, text="Okay — Build USB Stick", command=self._on_okay, style="Okay.TButton", width=26
        )
        self.okay_btn.pack(side="left")
        self.cancel_btn = ttk.Button(buttons, text="Cancel", command=self._on_cancel, state="disabled", width=12)
        self.cancel_btn.pack(side="left", padx=(10, 0))

        status_box = ttk.Frame(frame)
        status_box.pack(side="bottom", fill="x", pady=(12, 0))
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(status_box, textvariable=self.status_var, wraplength=900).pack(anchor="w", pady=(0, 5))
        self.progress = ttk.Progressbar(status_box, mode="determinate", maximum=100.0)
        self.progress.pack(fill="x")

        # 2. USB stick
        target_title = (
            " 2 · Choose USB stick (all data on it will be erased) "
            if self.can_install_ventoy
            else " 2 · Choose USB stick (must have Ventoy on it; ISOs with the same name are replaced) "
        )
        drive_box = ttk.LabelFrame(frame, text=target_title, padding=(12, 8, 12, 10))
        drive_box.pack(side="bottom", fill="x", pady=(14, 0))
        row = ttk.Frame(drive_box)
        row.pack(fill="x")
        ttk.Label(row, text="Target:").pack(side="left")
        self.drive_var = tk.StringVar()
        self.drive_combo = ttk.Combobox(row, textvariable=self.drive_var, state="readonly", width=64)
        self.drive_combo.pack(side="left", padx=8, fill="x", expand=True)
        self.drive_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_summary())
        ttk.Button(row, text="Refresh", command=self._refresh_drives).pack(side="left")
        self.summary_var = tk.StringVar(value="Looking for USB sticks ...")
        ttk.Label(drive_box, textvariable=self.summary_var, style="Info.TLabel", wraplength=900).pack(
            anchor="w", pady=(8, 0)
        )

        # 1. Distros (expands to fill the room that is left)
        distro_box = ttk.LabelFrame(frame, text=" 1 · Choose distros ", padding=(12, 8, 12, 10))
        distro_box.pack(side="top", fill="both", expand=True, pady=(16, 0))

        bar = ttk.Frame(distro_box)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Label(
            bar,
            text="Tick a distro. Use the arrow next to the name to pick the desktop, edition or size.",
            style="Hint.TLabel",
        ).pack(side="left")
        ttk.Button(bar, text="Add custom ISO by URL...", command=self._open_custom_dialog).pack(side="right")
        self.recheck_btn = ttk.Button(bar, text="Check again", command=self._recheck_all)
        self.recheck_btn.pack(side="right", padx=(0, 8))

        list_holder = ttk.Frame(distro_box)
        list_holder.pack(fill="both", expand=True)
        canvas = tk.Canvas(
            list_holder,
            highlightthickness=1,
            highlightbackground="#d0d0d0",
            background="#ffffff",
            height=300,
        )
        scroll = ttk.Scrollbar(list_holder, orient="vertical", command=canvas.yview)
        self.list_inner = ttk.Frame(canvas, padding=(2, 4))
        self.list_inner.configure(style="Card.TFrame")
        ttk.Style(self.root).configure("Card.TFrame", background="#ffffff")
        self.list_inner.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.list_inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._distro_canvas = canvas

        def on_wheel(event) -> None:
            pointer_x, pointer_y = self.root.winfo_pointerxy()
            under = self.root.winfo_containing(pointer_x, pointer_y)
            if under is None or not str(under).startswith(str(canvas)):
                return
            if getattr(event, "num", None) == 4:
                step = -1
            elif getattr(event, "num", None) == 5:
                step = 1
            else:
                step = -1 if event.delta > 0 else 1
            canvas.yview_scroll(step, "units")

        self.root.bind_all("<MouseWheel>", on_wheel, add="+")
        self.root.bind_all("<Button-4>", on_wheel, add="+")
        self.root.bind_all("<Button-5>", on_wheel, add="+")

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

    def _load_logo(self, key: str):
        if key in self.logo_images:
            return self.logo_images[key]
        image = None
        path = resource_path("assets", "logos", f"{key}.png")
        if path.exists():
            try:
                image = tk.PhotoImage(file=str(path))
            except Exception:
                image = None
        self.logo_images[key] = image
        return image

    # ------------------------------------------------------------ distro rows

    def distro_by_id(self, distro_id: str) -> Distro | None:
        for distro in self.distros:
            if distro.id == distro_id:
                return distro
        return None

    def _load_distros(self) -> None:
        for distro in DISTROS:
            self.distros.append(distro)
            self._add_distro_row(distro)
        self._reload_custom(set())
        for distro in DISTROS:
            self._start_resolve(distro, distro.default_variant)
        self._update_summary()

    def _add_distro_row(self, distro: Distro, checked: bool = False) -> ttk.Frame:
        outer = ttk.Frame(self.list_inner, padding=(8, 6, 10, 6), style="Card.TFrame")
        outer.pack(fill="x")
        outer.columnconfigure(1, weight=1)

        logo_key = "custom" if distro.id.startswith("custom-") else distro.id
        logo = self._load_logo(logo_key)
        logo_label = ttk.Label(outer, image=logo, style="Card.TLabel") if logo is not None else ttk.Label(outer, text="    ", style="Card.TLabel")
        logo_label.grid(row=0, column=0, rowspan=2, sticky="n", padx=(0, 12), pady=(2, 0))

        top = ttk.Frame(outer, style="Card.TFrame")
        top.grid(row=0, column=1, sticky="w")
        var = tk.BooleanVar(value=checked)
        check = ttk.Checkbutton(
            top, text=distro.name, variable=var, command=self._update_summary, style="Distro.TCheckbutton"
        )
        check.pack(side="left")
        if len(distro.variants) > 1:
            arrow = ttk.Button(
                top,
                text="▸",
                width=2,
                takefocus=False,
                command=lambda: self._toggle_variants(distro.id),
                style="Arrow.TButton",
            )
            arrow.pack(side="left", padx=(8, 0))
            self.arrow_buttons[distro.id] = arrow

        info_label = ttk.Label(outer, text="looking up the newest ISO ...", style="Info.TLabel")
        info_label.grid(row=0, column=2, sticky="e", padx=(12, 0))

        if distro.id.startswith("custom-"):
            actions = ttk.Frame(outer, style="Card.TFrame")
            actions.grid(row=0, column=3, sticky="e", padx=(12, 0))
            ttk.Button(
                actions, text="Edit", width=5, takefocus=False, command=lambda: self._edit_custom(distro.id)
            ).pack(side="left")
            ttk.Button(
                actions, text="Remove", width=8, takefocus=False, command=lambda: self._remove_custom(distro.id)
            ).pack(side="left", padx=(6, 0))

        desc_text = distro.description
        if len(distro.variants) > 1:
            desc_text += "  Click the arrow to pick one."
        ttk.Label(outer, text=desc_text, style="Desc.TLabel", background="#ffffff", wraplength=820, justify="left").grid(
            row=1, column=1, columnspan=3, sticky="w", pady=(1, 0)
        )

        self.disk_vars[distro.id] = var
        self.row_status[distro.id] = info_label
        self.row_frames[distro.id] = outer
        self.variant_choice[distro.id] = distro.default_variant
        self.lookups[distro.id] = Lookup()
        return outer

    def _toggle_variants(self, distro_id: str) -> None:
        distro = self.distro_by_id(distro_id)
        if distro is None or len(distro.variants) < 2:
            return
        if distro_id not in self.variant_panels:
            outer = self.row_frames[distro_id]
            panel = ttk.Frame(outer, padding=(2, 8, 0, 2), style="Card.TFrame")
            panel.grid(row=2, column=1, columnspan=3, sticky="w")
            var = tk.StringVar(value=self.variant_choice[distro_id].id)
            for index, variant in enumerate(distro.variants):
                radio = ttk.Radiobutton(
                    panel,
                    text=variant.label,
                    value=variant.id,
                    variable=var,
                    command=lambda chosen=variant: self._select_variant(distro_id, chosen),
                    style="Variant.TRadiobutton",
                )
                radio.grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 26), pady=2)
            self.variant_panels[distro_id] = (panel, var)
            self.variant_open[distro_id] = True
            self._set_arrow(distro_id, True)
            return
        panel, _var = self.variant_panels[distro_id]
        is_open = not self.variant_open.get(distro_id, False)
        self.variant_open[distro_id] = is_open
        if is_open:
            panel.grid()
        else:
            panel.grid_remove()
        self._set_arrow(distro_id, is_open)

    def _set_arrow(self, distro_id: str, is_open: bool) -> None:
        arrow = self.arrow_buttons.get(distro_id)
        if arrow is not None:
            arrow.configure(text="▾" if is_open else "▸")

    def _close_variant_panel(self, distro_id: str, variant: Variant) -> None:
        if distro_id in self.variant_panels:
            panel, var = self.variant_panels[distro_id]
            var.set(variant.id)
            panel.grid_remove()
            self.variant_open[distro_id] = False
            self._set_arrow(distro_id, False)

    def _select_variant(self, distro_id: str, variant: Variant) -> None:
        distro = self.distro_by_id(distro_id)
        if distro is None:
            return
        current = self.variant_choice.get(distro_id)
        lookup = self.lookups.get(distro_id)
        if current is not None and current.id == variant.id and not (lookup is not None and lookup.failed):
            # Same choice again: close the list and keep the result. After a failed
            # lookup it tries again instead.
            self._close_variant_panel(distro_id, variant)
            return
        self.variant_choice[distro_id] = variant
        self._close_variant_panel(distro_id, variant)
        label = self.row_status.get(distro_id)
        if label is not None:
            label.configure(text=f"{variant.label} · looking up ...", foreground="#555555")
        self._start_resolve(distro, variant)
        self._update_summary()

    # ------------------------------------------------------------ custom ISOs

    def _open_custom_dialog(self, old_entry: CustomEntry | None = None) -> None:
        editing = old_entry is not None
        dialog = tk.Toplevel(self.root)
        dialog.title("Edit custom ISO" if editing else "Add custom ISO")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=18)
        body.pack(fill="both", expand=True)

        ttk.Label(
            body,
            text="Edit your custom ISO" if editing else "Add your own ISO by URL",
            font=(font_family(), 11, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            body,
            text="It is saved in custom_distros.json next to the app, so it stays in the list.",
            foreground="#666666",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 12))

        ttk.Label(body, text="Name:").grid(row=2, column=0, sticky="w", pady=5)
        name_var = tk.StringVar(value=old_entry.name if old_entry else "")
        name_entry = ttk.Entry(body, textvariable=name_var, width=58)
        name_entry.grid(row=2, column=1, sticky="we", padx=(10, 0), pady=5)

        ttk.Label(body, text="ISO URL:").grid(row=3, column=0, sticky="w", pady=5)
        url_var = tk.StringVar(value=old_entry.url if old_entry else "")
        url_entry = ttk.Entry(body, textvariable=url_var, width=58)
        url_entry.grid(row=3, column=1, sticky="we", padx=(10, 0), pady=5)

        ttk.Label(body, text="SHA256 (optional):").grid(row=4, column=0, sticky="w", pady=5)
        sha_var = tk.StringVar(value=old_entry.sha256 if old_entry else "")
        ttk.Entry(body, textvariable=sha_var, width=58).grid(row=4, column=1, sticky="we", padx=(10, 0), pady=5)

        ttk.Label(
            body,
            text="The URL must end with .iso. A SHA256 is strongly recommended.\n"
            "Without it, the app cannot check that the download is complete and correct.",
            foreground="#777777",
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 12))

        def submit(_event=None) -> None:
            try:
                entry = catalog.validate_custom(name_var.get(), url_var.get(), sha_var.get())
            except ValueError as exc:
                messagebox.showwarning("Check the entry", str(exc), parent=dialog)
                return
            checked = self._checked_custom_urls()
            try:
                if old_entry is not None:
                    catalog.update_custom_entry(builder.CUSTOM_DISTROS_FILE, old_entry, entry)
                    checked.discard(old_entry.url)
                else:
                    catalog.add_custom_entry(builder.CUSTOM_DISTROS_FILE, entry)
                checked.add(entry.url)
            except (OSError, LookupError) as exc:
                messagebox.showerror("Could not save", f"Could not save custom_distros.json: {exc}", parent=dialog)
                return
            self._append_log(("Updated" if editing else "Added") + f" custom ISO '{entry.name}': {entry.url}")
            self._reload_custom(checked)
            dialog.destroy()

        buttons = ttk.Frame(body)
        buttons.grid(row=6, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Save" if editing else "Add", command=submit).pack(side="left")
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="left", padx=(8, 0))
        dialog.bind("<Return>", submit)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 3
        dialog.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        name_entry.focus_set()

    def _checked_custom_urls(self) -> set[str]:
        urls: set[str] = set()
        for distro_id, entry in self.custom_entries.items():
            var = self.disk_vars.get(distro_id)
            if var is not None and var.get():
                urls.add(entry.url)
        return urls

    def _edit_custom(self, distro_id: str) -> None:
        entry = self.custom_entries.get(distro_id)
        if entry is not None:
            self._open_custom_dialog(old_entry=entry)

    def _remove_custom(self, distro_id: str) -> None:
        entry = self.custom_entries.get(distro_id)
        if entry is None:
            return
        if not messagebox.askyesno(
            "Remove custom ISO?",
            f"Remove '{entry.name}' from the app and from custom_distros.json?",
        ):
            return
        checked = self._checked_custom_urls()
        checked.discard(entry.url)
        try:
            catalog.remove_custom_entry(builder.CUSTOM_DISTROS_FILE, entry)
        except (OSError, LookupError) as exc:
            messagebox.showerror("Could not remove", str(exc))
            return
        self._append_log(f"Removed custom ISO '{entry.name}'.")
        self._reload_custom(checked)

    def _reload_custom(self, checked_urls: set[str]) -> None:
        for row in self.custom_rows:
            row.destroy()
        self.custom_rows = []
        for distro_id in [key for key in list(self.disk_vars) if key.startswith("custom-")]:
            self.disk_vars.pop(distro_id, None)
            self.row_status.pop(distro_id, None)
            self.row_frames.pop(distro_id, None)
            self.variant_choice.pop(distro_id, None)
            self.lookups.pop(distro_id, None)
        self.custom_entries = {}
        self.distros = [distro for distro in self.distros if not distro.id.startswith("custom-")]
        pairs, problems = catalog.load_custom(builder.CUSTOM_DISTROS_FILE)
        for problem in problems:
            self._append_log(f"Custom distro problem: {problem}")
        for distro, entry in pairs:
            self.distros.append(distro)
            self.custom_entries[distro.id] = entry
            row = self._add_distro_row(distro, checked=entry.url in checked_urls)
            self.custom_rows.append(row)
            self._start_resolve(distro, distro.default_variant)
        self._update_summary()

    # ------------------------------------------------------------ background lookups

    def _recheck_all(self) -> None:
        """Look up every distro again. Useful after a network error or for a new release."""
        if self.busy:
            return
        for distro in self.distros:
            variant = self.variant_choice[distro.id]
            label = self.row_status.get(distro.id)
            if label is not None:
                label.configure(text="looking up the newest ISO ...", foreground="#555555")
            self._start_resolve(distro, variant)
        self._append_log("Checking the distro links again.")
        self._update_summary()

    def _start_resolve(self, distro: Distro, variant: Variant) -> None:
        lookup = self.lookups.setdefault(distro.id, Lookup())
        self.lookup_seq += 1
        lookup.token = self.lookup_seq
        lookup.pending = True
        lookup.failed = False
        lookup.info = None
        token = lookup.token
        threading.Thread(target=self._resolve_one, args=(distro, variant, token), daemon=True).start()

    def _resolve_one(self, distro: Distro, variant: Variant, token: int) -> None:
        try:
            info = resolve_distro(distro, variant)
            self.queue.put(("resolved", distro.id, variant.id, token, info, None))
        except Exception as exc:
            self.queue.put(("resolved", distro.id, variant.id, token, None, f"{type(exc).__name__}: {exc}"))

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
            known = failed = pending = 0
            total = 0
            for distro in chosen:
                lookup = self.lookups.get(distro.id)
                if lookup is None or lookup.pending:
                    pending += 1
                elif lookup.failed:
                    failed += 1
                elif lookup.info is not None:
                    known += 1
                    total += lookup.info.size
            text = f"{len(chosen)} selected"
            if known:
                text += f" · about {builder.format_size(total)} to download"
            if pending:
                text += " · checking the rest ..."
            if failed:
                text += f" · {failed} lookup{'s' if failed != 1 else ''} failed"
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
        selections = [
            (distro, self.variant_choice[distro.id])
            for distro in self.distros
            if self.disk_vars[distro.id].get()
        ]
        if not selections:
            messagebox.showinfo("Pick a distro", "Tick at least one distro in the list.")
            return
        disk = self._selected_disk()
        if disk is None:
            messagebox.showinfo("Pick a USB stick", "No USB stick is selected. Plug one in, click Refresh, then pick it.")
            return

        total = 0
        all_known = True
        for distro, _variant in selections:
            lookup = self.lookups.get(distro.id)
            info = lookup.info if lookup is not None else None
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
        chosen_lines = []
        for distro, variant in selections[:12]:
            line = f"  - {distro.name}"
            if len(distro.variants) > 1:
                line += f" — {variant.label}"
            chosen_lines.append(line)
        if len(selections) > 12:
            chosen_lines.append(f"  ... and {len(selections) - 12} more")
        chosen_text = "\n".join(chosen_lines)

        if self.can_install_ventoy:
            warning = (
                f"This will ERASE the whole USB stick:\n\n    {disk.label}\n\n"
                "All files on it will be lost.\n\n"
                f"The app installs the boot loader and copies these {len(selections)} ISO file(s) ({size_text}):\n\n"
                f"{chosen_text}\n\nContinue?"
            )
        else:
            warning = (
                f"This writes the chosen ISOs to the Ventoy USB stick:\n\n    {disk.label}\n\n"
                "The stick must already have Ventoy on it. Files on it with the same name are replaced.\n\n"
                f"Add {len(selections)} ISO file(s) ({size_text}):\n\n{chosen_text}\n\nContinue?"
            )
        if not messagebox.askokcancel(
            "Erase the USB stick?" if self.can_install_ventoy else "Write to the USB stick?",
            warning,
            icon="warning",
            default="cancel",
        ):
            return
        self._start_build(disk, selections)

    def _on_close(self) -> None:
        if self.busy and not messagebox.askyesno(
            "Close while building?",
            "A build is still running. If you close now, the USB stick may be left partly written.\n\n"
            "Close anyway?",
            icon="warning",
            default="no",
        ):
            return
        self.root.destroy()

    def _on_cancel(self) -> None:
        if not self.busy:
            return
        self.cancel_event.set()
        self.cancel_btn.configure(state="disabled")
        self.status_var.set("Cancelling after the current step ...")

    def _start_build(self, disk, selections: list[tuple[Distro, Variant]]) -> None:
        self.busy = True
        self.cancel_event.clear()
        self.okay_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal", text="Cancel")
        self.recheck_btn.configure(state="disabled")
        self.progress["value"] = 0
        self._append_log(f"Starting build on {disk.label}.")
        # Take the lookup results here on the window thread; lookups keep changing
        # in the background while the build runs.
        known = {distro_id: lookup.info for distro_id, lookup in self.lookups.items() if lookup.info is not None}
        threading.Thread(target=self._build_worker, args=(disk, selections, known), daemon=True).start()

    def _build_worker(self, disk, selections: list[tuple[Distro, Variant]], known: dict[str, IsoInfo]) -> None:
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
            infos = builder.build_usb(disk, selections, known, log, status, progress, self.cancel_event)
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
            distro_id, variant_id, token, info, error = payload, rest[0], rest[1], rest[2], rest[3]
            chosen = self.variant_choice.get(distro_id)
            label = self.row_status.get(distro_id)
            lookup = self.lookups.get(distro_id)
            if (
                chosen is None
                or label is None
                or lookup is None
                or chosen.id != variant_id
                or lookup.token != token
            ):
                return  # a late answer for a variant, row or lookup that is no longer current
            lookup.pending = False
            distro = self.distro_by_id(distro_id)
            if info is not None:
                lookup.info = info
                parts = []
                if distro is not None and len(distro.variants) > 1:
                    parts.append(chosen.label)
                if info.version:
                    parts.append(info.version)
                parts.append(builder.format_size(info.size))
                label.configure(text="  ·  ".join(parts), foreground="#2e6b2e")
            else:
                # Keep the row short; the full error goes to the log.
                lookup.info = None
                lookup.failed = True
                label.configure(text="lookup failed", foreground="#a33")
                name = distro.name if distro is not None else distro_id
                self._append_log(f"Lookup failed for {name} ({chosen.label}): {error}")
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
        self.recheck_btn.configure(state="normal")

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

    custom_pairs, custom_problems = catalog.load_custom(builder.CUSTOM_DISTROS_FILE)
    custom_distros = [distro for distro, _entry in custom_pairs]
    emit("")
    emit("== Custom distros ==")
    emit(f"file: {builder.CUSTOM_DISTROS_FILE}")
    for problem in custom_problems:
        emit(f"[warn] {problem}")
    if not custom_distros:
        emit("none")
    all_distros = [*DISTROS, *custom_distros]

    emit("")
    emit("== Distros and variants ==")
    pairs: list[tuple[Distro, Variant]] = []
    for distro in all_distros:
        for variant in distro.variants:
            pairs.append((distro, variant))

    def one(pair: tuple[Distro, Variant]):
        distro, variant = pair
        try:
            return distro, variant, resolve_distro(distro, variant), None
        except Exception as exc:
            return distro, variant, None, f"{type(exc).__name__}: {exc}"

    ok = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(one, pair) for pair in pairs]
        for future in as_completed(futures):
            distro, variant, info, error = future.result()
            if info is not None:
                ok += 1
                emit(f"[ok] {distro.name} | {variant.label} -> {info.menu_label}")
                if info.sha256:
                    checksum = f"sha256 {info.sha256[:12]}..."
                elif info.md5:
                    checksum = f"md5 {info.md5[:12]}..."
                else:
                    checksum = "no checksum"
                emit(f"     {info.filename}  {builder.format_size(info.size)}  {checksum}")
                emit(f"     {info.url}")
            else:
                emit(f"[FAIL] {distro.id} | {variant.id}: {error}")
    emit("")
    emit(f"{ok}/{len(pairs)} variants resolved across {len(all_distros)} distros.")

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

    ok_all = ok == len(pairs) and ventoy_ok and systemusb.supported()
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
    return 0 if ok_all else 1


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
