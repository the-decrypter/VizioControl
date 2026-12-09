import asyncio
import ctypes
import logging
import queue
import sys
import tkinter as tk
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, font, messagebox, simpledialog, ttk
from cryptography.fernet import Fernet

from vizaio import AppConfig, VizioAuthError, VizioConnectionError, VizioError
from vizaio.errors import VizioBusyError
from vizaio.discovery import discover

from viziocontrol import DISPLAY_URL, OWNER, PROJECT_URL, VERSION, smartcast, updates
from viziocontrol.profiles import Profile, Profiles, tv_address
from viziocontrol.accounts import Account, AccountError, SessionExpired

INK = "#f2f7ff"
MUTED = "#a5b9d3"
PAPER = "#152238"
BACKGROUND = "#0a1325"
BORDER = "#2c4264"
ACCENT = "#09dafa"
SELECTED = "#173d62"
TRACK = "#1e3454"
GREEN = "#6ee7bb"
DISPLAY_FONT = "Segoe UI Variable Display"
BODY_FONT = "Segoe UI Variable Text"

PAGES = ("Remote", "Inputs & apps", "TV Effects", "TVs", "Account", "Settings")
NAV_LABELS = {"Remote": "⌁   Remote", "Inputs & apps": "▤   Inputs and apps", "TV Effects": "✦   TV Effects",
              "TVs": "▣   TVs", "Account": "◉   Account", "Settings": "⚙   Settings"}
KEYBOARD = {"Up": "UP", "Down": "DOWN", "Left": "LEFT", "Right": "RIGHT",
            "Return": "OK", "BackSpace": "BACK", "Home": "SMARTCAST"}
TITLES = {**{page: page for page in PAGES}, "Inputs & apps": "Inputs and apps"}


class ControlPanel:
    def __init__(self, root, profiles):
        self.root = root
        self.profiles = profiles
        self.account = Account()
        self.account_busy = False
        self.account_note = tk.StringVar(value="Sign in to manage encrypted TV backups.")
        self.account_mode = "login"
        self.account_identity = None
        self.password_reset = None
        self.supporter_note = tk.StringVar(value="")
        self.sync_key = None
        self.effect = None
        self.effect_target = None
        self.effect_status = tk.StringVar(value="Ready")
        self.tone_frequency = tk.IntVar(value=440)
        self.tone_volume = tk.IntVar(value=8)
        self.tone_continuous = tk.BooleanVar(value=False)
        self.tv_jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="smartcast")
        self.update_jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="updates")
        self.events = queue.SimpleQueue()
        self.pending_commands = 0
        self.polling_profile = None
        self.update_busy = False
        self.installing = False
        self.release = None
        self.update_message = "Automatic checks use GitHub Releases."
        self.profile = next((p for p in profiles.devices if p.address == profiles.active),
                            next(iter(profiles.devices), None))
        self.connection = "Connecting" if self.profile else "No TV selected"
        self.telemetry = None
        self.navigation = {}
        self.page = ""
        self.status = tk.StringVar(value=profiles.notice or "Ready")
        self.device_text = tk.StringVar()
        self.state_text = tk.StringVar()
        self.metrics = {key: tk.StringVar(value="—") for key in ("Power", "Volume", "Current input")}
        self.root.title(f"VizioControl {VERSION}")
        icon = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "VizioControl.ico"
        if icon.exists():
            self.root.iconbitmap(str(icon))
        assets = Path(__file__).resolve().parent / "assets"
        self.brand_small = tk.PhotoImage(file=assets / "logo-small.png")
        self.brand_large = tk.PhotoImage(file=assets / "logo.png")
        self.root.minsize(900, 660)
        self.root.geometry("1060x720")
        self.root.configure(background=PAPER)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.configure_styles()
        self.build_shell()
        self.show("Remote" if self.profile else "TVs")
        self.render_device()
        self.root.bind_all("<KeyPress>", self.shortcut, add="+")
        self.root.after(50, self.dispatch)
        if self.profile:
            self.root.after(250, self.refresh_state)
        if self.profiles.auto_updates:
            self.root.after(1600, self.check_for_updates)
        if self.account.file.is_file() and self.account.sync_file.is_file():
            self.root.after(300, self.resume_cloud_pairings)
        self.root.after(20000, self.poll)

    def startup(self):
        overlay = tk.Canvas(self.root, bg="#0d1935", highlightthickness=0)
        overlay.place(x=0, y=0, relwidth=1, relheight=1)
        def draw(event):
            w, h = event.width, event.height
            overlay.delete("all")
            for index in range(32):
                y = index * h / 32
                blue = 49 + index
                overlay.create_rectangle(0, y, w, (index + 1) * h / 32 + 1,
                                         fill=f"#0d{(24 + index // 2):02x}{blue:02x}", width=0)
            overlay.create_image(w / 2, h / 2 - 64, image=self.brand_large)
            overlay.create_text(w / 2, h / 2 + 15, text="VizioControl", fill=INK,
                                font=(DISPLAY_FONT, 32, "bold"))
            overlay.create_text(w / 2, h / 2 + 60, text="Starting your remote…", fill=MUTED, font=(BODY_FONT, 12))
            overlay.create_line(w / 2 - 70, h / 2 + 91, w / 2 + 70, h / 2 + 91, fill=BORDER, width=2)
            overlay.create_line(w / 2 - 70, h / 2 + 91, w / 2 - 18, h / 2 + 91, fill=ACCENT, width=2)
        overlay.bind("<Configure>", draw)
        overlay.bind("<Button-1>", lambda _: overlay.destroy())
        self.root.after(660, lambda: overlay.destroy() if overlay.winfo_exists() else None)

    def configure_styles(self):
        font.nametofont("TkDefaultFont").configure(family=BODY_FONT, size=10)
        font.nametofont("TkTextFont").configure(family=BODY_FONT, size=10)
        font.nametofont("TkHeadingFont").configure(family=DISPLAY_FONT, size=10, weight="bold")
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TButton", background=PAPER, foreground=INK, bordercolor=BORDER,
                        lightcolor=PAPER, darkcolor=PAPER, padding=(12, 8))
        style.map("TButton", background=[("pressed", SELECTED), ("active", TRACK)],
                  bordercolor=[("focus", ACCENT)], foreground=[("disabled", "#748193")])
        style.configure("Primary.TButton", background=ACCENT, foreground=BACKGROUND,
                        bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT)
        style.map("Primary.TButton", background=[("disabled", TRACK), ("active", "#84eeff")],
                  foreground=[("disabled", MUTED)], bordercolor=[("focus", INK)])
        style.configure("Nav.TButton", anchor="w", padding=(14, 12), borderwidth=0,
                        background="#101d34", foreground=MUTED)
        style.configure("Selected.Nav.TButton", anchor="w", padding=(14, 11),
                        borderwidth=0, background=SELECTED, foreground=ACCENT)
        style.configure("TEntry", padding=6, foreground=INK, insertcolor=INK, fieldbackground=BACKGROUND, bordercolor=BORDER)
        self.root.option_add("*TCombobox*Listbox.background", PAPER)
        self.root.option_add("*TCombobox*Listbox.foreground", INK)
        style.configure("TCombobox", padding=6, fieldbackground=PAPER, bordercolor=BORDER,
                        background=TRACK, arrowcolor=INK)
        style.map("TCombobox", fieldbackground=[("readonly", PAPER)], foreground=[("readonly", INK)])
        style.configure("TCheckbutton", background=PAPER, foreground=INK, padding=3)
        style.map("TCheckbutton", background=[("active", PAPER)])
        style.configure("Treeview", rowheight=32, background=PAPER, fieldbackground=PAPER,
                        foreground=INK, bordercolor=BORDER)
        style.configure("Treeview.Heading", background=TRACK, foreground=INK, relief="flat")
        style.map("Treeview", background=[("selected", SELECTED)], foreground=[("selected", INK)])

    def label(self, parent, text="", *, size=10, bold=False, fg=INK, bg=PAPER, variable=None, wrap=0):
        return tk.Label(parent, text=text, textvariable=variable, font=(DISPLAY_FONT if size >= 13 else BODY_FONT, size, "bold" if bold else "normal"),
                        fg=fg, bg=bg, anchor="w", justify="left", highlightthickness=0, wraplength=wrap)

    def button(self, parent, text, callback, *, primary=False, enabled=True, width=None):
        widget = ttk.Button(parent, text=text, command=callback, style="Primary.TButton" if primary else "TButton", width=width)
        if not enabled:
            widget.state(["disabled"])
        return widget

    def build_shell(self):
        self.root.columnconfigure(1, weight=1)
        self.root.rowconfigure(0, weight=1)
        rail = tk.Frame(self.root, bg="#101d34", width=204, highlightbackground=BORDER, highlightthickness=1)
        rail.grid(row=0, column=0, sticky="nsew")
        rail.pack_propagate(False)
        brand = tk.Frame(rail, bg="#101d34")
        brand.pack(fill="x", padx=16, pady=(22, 24))
        tk.Label(brand, image=self.brand_small, bg="#101d34", borderwidth=0).pack(side="left", padx=(0, 9))
        self.label(brand, "VizioControl", size=15, bold=True, bg="#101d34").pack(side="left")
        for name in PAGES:
            item = ttk.Button(rail, text=NAV_LABELS[name], style="Nav.TButton", command=lambda page=name: self.show(page))
            item.pack(fill="x", padx=11, pady=2)
            self.navigation[name] = item
        self.label(rail, f"VizioControl {VERSION}", size=9, fg=MUTED, bg="#101d34").pack(side="bottom", fill="x", padx=20, pady=18)

        main = tk.Frame(self.root, bg=BACKGROUND, padx=26, pady=19)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)
        header = tk.Frame(main, bg=BACKGROUND)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        self.heading = self.label(header, size=30, bold=True, bg=BACKGROUND)
        self.heading.pack(side="left")
        device = tk.Frame(header, bg=PAPER, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=7)
        device.pack(side="right", anchor="e")
        self.device_label = self.label(device, bold=True, variable=self.device_text, wrap=230)
        self.device_label.pack(anchor="e")
        self.state_label = self.label(device, size=9, fg=MUTED, variable=self.state_text)
        self.state_label.pack(anchor="e")
        self.body = tk.Frame(main, bg=BACKGROUND)
        self.body.grid(row=2, column=0, sticky="nsew")
        footer = tk.Frame(self.root, bg=PAPER, highlightbackground=BORDER, highlightthickness=1)
        footer.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.label(footer, size=9, fg=MUTED, variable=self.status).pack(fill="x", padx=15, pady=7)

    def card(self, parent, title, row, column, *, span=1, padx=(0, 0), pady=(0, 0)):
        frame = tk.Frame(parent, bg=PAPER, padx=17, pady=13, highlightthickness=1, highlightbackground=BORDER)
        frame.grid(row=row, column=column, columnspan=span, sticky="new", padx=padx, pady=pady)
        self.label(frame, title, size=13, bold=True).pack(fill="x", pady=(0, 8))
        return frame

    def two_columns(self):
        for column in range(2):
            self.body.columnconfigure(column, weight=1, uniform="cards")

    def show(self, page):
        animate = bool(self.page and self.page != page)
        self.page = page
        self.heading.configure(text=TITLES[page])
        for name, widget in self.navigation.items():
            widget.configure(style="Selected.Nav.TButton" if name == page else "Nav.TButton")
        for item in self.body.winfo_children():
            item.destroy()
        for column in range(2):
            self.body.columnconfigure(column, weight=0, uniform="")
        pages = {"Remote": self.remote_page, "Inputs & apps": self.sources_page,
                 "TV Effects": self.effects_page, "TVs": self.devices_page,
                 "Account": self.account_page, "Settings": self.settings_page}
        pages[page]()
        if animate:
            motion = ctypes.c_int()
            if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(motion), 0) and motion.value:
                for delay, offset in ((0, 7), (16, 4), (32, 2), (48, 1), (64, 0)):
                    self.root.after(delay, lambda x=offset: self.body.grid_configure(padx=(x, 0)))

    def render_device(self):
        self.device_text.set(self.profile.name if self.profile else "No TV selected")
        self.state_text.set(self.connection if self.profile else "")
        self.state_label.configure(fg=GREEN if self.connection == "Connected" else MUTED)
        self.metrics["Power"].set(("On" if self.telemetry.power else "Standby") if self.telemetry else "—")
        if self.telemetry and self.telemetry.volume is not None:
            muted = " (muted)" if self.telemetry.muted else ""
            self.metrics["Volume"].set(f"{self.telemetry.volume}{muted}")
        else:
            self.metrics["Volume"].set("Muted" if self.telemetry and self.telemetry.muted else "—")
        self.metrics["Current input"].set((self.telemetry.active_input or "—") if self.telemetry else "—")

    def remote_page(self):
        if not self.profile:
            self.body.columnconfigure(0, weight=1)
            card = self.card(self.body, "Pair a TV to get started", 0, 0)
            self.label(card, "Turn on your SmartCast TV and connect it to the same network as this PC.", fg=MUTED).pack(fill="x")
            self.button(card, "Open TVs", lambda: self.show("TVs"), primary=True).pack(anchor="w", pady=(12, 0))
            return
        self.two_columns()
        overview = tk.Frame(self.body, bg=BORDER, padx=1, pady=1)
        overview.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 13))
        for column, (name, value) in enumerate(self.metrics.items()):
            overview.columnconfigure(column, weight=1, uniform="status")
            block = tk.Frame(overview, bg=PAPER, padx=15, pady=9)
            block.grid(row=0, column=column, sticky="nsew", padx=(0, 1 if column < 2 else 0))
            self.label(block, name, size=9, fg=MUTED).pack(anchor="w")
            self.label(block, bold=True, variable=value, wrap=195).pack(anchor="w")
        navigation = self.card(self.body, "Navigation", 1, 0, padx=(0, 7))
        pad = tk.Frame(navigation, bg=PAPER)
        pad.pack(fill="x")
        for column in range(3):
            pad.columnconfigure(column, weight=1, uniform="keys")
        for row, entries in enumerate(((None, ("Up", "UP"), None), (("Left", "LEFT"), ("OK", "OK"), ("Right", "RIGHT")),
                                       (None, ("Down", "DOWN"), None), (("Back", "BACK"), ("Home", "SMARTCAST"), ("Menu", "MENU")))):
            for column, entry in enumerate(entries):
                if entry:
                    label, key = entry
                    self.button(pad, label, lambda k=key: self.send_key(k), primary=key == "OK").grid(
                        row=row, column=column, sticky="ew", padx=3, pady=3)
        self.label(navigation, "Keyboard    Arrow keys · Enter · Backspace · Home", size=9, fg=MUTED, wrap=290).pack(
            fill="x", pady=(9, 0))

        right = tk.Frame(self.body, bg=BACKGROUND)
        right.grid(row=1, column=1, sticky="new", padx=(7, 0))
        right.columnconfigure(0, weight=1)
        power = self.card(right, "Power and sound", 0, 0, pady=(0, 12))
        self.command_row(power, (("Power on", "POW_ON"), ("Power off", "POW_OFF")))
        self.command_row(power, (("Volume −", "VOL_DOWN"), ("Mute", "MUTE_TOGGLE"), ("Volume +", "VOL_UP")))
        media = self.card(right, "Playback", 1, 0)
        self.command_row(media, (("Rewind", "SEEK_BACK"), ("Play", "PLAY"), ("Pause", "PAUSE"), ("Forward", "SEEK_FWD")))
        channels = self.card(self.body, "Channels", 2, 0, padx=(0, 7), pady=(12, 0))
        self.command_row(channels, (("Channel −", "CH_DOWN"), ("Guide", "GUIDE"), ("Channel +", "CH_UP")))
        actions = tk.Frame(self.body, bg=BACKGROUND)
        actions.grid(row=2, column=1, sticky="se", padx=(7, 0), pady=(12, 0))
        self.button(actions, "Refresh status", self.refresh_state).pack(side="right")

    def command_row(self, parent, controls):
        row = tk.Frame(parent, bg=PAPER)
        row.pack(fill="x", pady=2)
        for index, (label, key) in enumerate(controls):
            row.columnconfigure(index, weight=1, uniform="keys")
            self.button(row, label, lambda k=key: self.send_key(k)).grid(row=0, column=index, sticky="ew", padx=2)

    def shortcut(self, event):
        if self.page != "Remote" or not self.profile or event.keysym not in KEYBOARD:
            return
        if isinstance(event.widget, (ttk.Entry, ttk.Combobox, tk.Entry)) or event.widget.winfo_toplevel() != self.root:
            return
        if event.keysym == "Return" and isinstance(event.widget, ttk.Button):
            return
        if event.state & (0x4 | 0x8 | 0x20000):
            return
        self.send_key(KEYBOARD[event.keysym])
        return "break"

    def sources_page(self):
        self.two_columns()
        inputs = self.card(self.body, "TV inputs", 0, 0, padx=(0, 7))
        self.inputs = ttk.Combobox(inputs, state="disabled")
        self.inputs.pack(fill="x", pady=(0, 6))
        self.input_records = []
        row = tk.Frame(inputs, bg=PAPER)
        row.pack(fill="x")
        self.switch_button = self.button(row, "Switch input", self.switch_input, primary=True, enabled=False)
        self.switch_button.pack(side="left")
        self.button(row, "Refresh", self.load_inputs, enabled=bool(self.profile)).pack(side="right")
        apps = self.card(self.body, "SmartCast apps", 0, 1, padx=(7, 0))
        self.apps = ttk.Combobox(apps, state="disabled")
        self.apps.pack(fill="x", pady=(0, 6))
        row = tk.Frame(apps, bg=PAPER)
        row.pack(fill="x")
        self.launch_button = self.button(row, "Launch app", self.launch_app, primary=True, enabled=False)
        self.launch_button.pack(side="left")
        self.button(row, "Load apps", self.load_apps, enabled=bool(self.profile)).pack(side="right")
        self.label(apps, "Available apps depend on the TV model, firmware and region.", fg=MUTED, size=9, wrap=295).pack(
            fill="x", pady=(10, 0))
        display = self.card(self.body, "Ambient display", 1, 0, span=2, pady=(14, 0))
        self.label(display, "Slate coast  ·  Clock or focus timer", fg=MUTED).pack(anchor="w")
        row = tk.Frame(display, bg=PAPER)
        row.pack(fill="x", pady=(10, 0))
        for label, duration in (("Show clock", 0), ("25 min focus", 25), ("5 min break", 5)):
            self.button(row, label, lambda m=duration: self.launch_display(m),
                        enabled=bool(self.profile)).pack(side="left", padx=(0, 6))
        self.button(row, "Preview", lambda: webbrowser.open(DISPLAY_URL)).pack(side="right")
        self.button(display, "Custom focus timer…", self.custom_timer, enabled=bool(self.profile)).pack(anchor="w", pady=(8, 0))
        if self.profile:
            self.load_inputs()
        else:
            self.status.set("Select a paired TV to use inputs and apps.")

    def effects_page(self):
        self.two_columns()
        scare = self.card(self.body, "Scare Mode", 0, 0, padx=(0, 7))
        self.label(scare, "A five-second blackout, a fictional update, and a green terminal reveal.",
                   fg=MUTED, wrap=275).pack(fill="x")
        self.effect_actions(scare, "scare")
        tone = self.card(self.body, "Noisy Machine", 0, 1, padx=(7, 0))
        self.label(tone, "Press Play tone on the TV. The screen goes black during playback. Press OK or Back to stop.",
                   fg=MUTED, wrap=275).pack(fill="x")
        for label, variable, minimum, maximum in (
            ("Frequency · Hz", self.tone_frequency, 80, 2000),
            ("Volume · %", self.tone_volume, 0, 25),
        ):
            slider = tk.Scale(tone, label=label, variable=variable, from_=minimum, to=maximum,
                              orient="horizontal", background=PAPER, foreground=INK,
                              activebackground=ACCENT, troughcolor=TRACK, highlightthickness=0,
                              relief="flat", borderwidth=1)
            slider.pack(fill="x", pady=(6, 0))
        ttk.Checkbutton(tone, text="Play continuously", variable=self.tone_continuous).pack(anchor="w", pady=(6, 0))
        self.effect_actions(tone, "tone")
        session = self.card(self.body, "TV session", 1, 0, span=2, pady=(14, 0))
        self.label(session, variable=self.effect_status, fg=MUTED, wrap=525).pack(fill="x", pady=(0, 7))
        self.button(session, "Stop on TV", self.stop_effect).pack(anchor="w")

    def effect_actions(self, parent, mode):
        row = tk.Frame(parent, bg=PAPER)
        row.pack(fill="x", pady=(12, 0))
        self.button(row, "Open on TV", lambda: self.launch_effect(mode), primary=True,
                    enabled=bool(self.profile)).pack(side="left")
        self.button(row, "Preview on PC", lambda: webbrowser.open(self.effect_url(mode))).pack(side="left", padx=6)

    def effect_url(self, mode):
        url = f"{DISPLAY_URL}modes.html?mode={mode}"
        if mode == "tone":
            url += f"&hz={self.tone_frequency.get()}&volume={self.tone_volume.get()}"
            if self.tone_continuous.get():
                url += "&duration=continuous"
        return url

    def launch_effect(self, mode):
        profile = self.profile
        if not profile:
            return
        if self.effect_target and profile != self.effect_target:
            self.stop_effect()
        url = self.effect_url(mode)
        config = AppConfig(app_id="17", name_space=4, message=url)

        async def open_effect(tv):
            if not await tv.get_power_state():
                return False
            await tv.launch_app_config(config)
            return True

        def launched(opened):
            if not opened:
                self.effect_status.set("Turn on the TV before starting an effect.")
                return
            self.effect = url
            self.effect_target = profile
            self.effect_status.set(f"Opened on {profile.name}. Exit or Home on the TV also ends the effect.")

        self.on_tv(open_effect, launched, "Opening TV effect…")

    def stop_effect(self):
        profile, url = self.effect_target, self.effect
        if not profile:
            self.effect_status.set("No TV effect is running.")
            return

        async def stop():
            async with smartcast.television(profile.address, profile.token) as tv:
                if await tv.get_power_state():
                    current = await tv.get_current_app_config()
                    if current and current.app_id == "17" and (not current.message or current.message == url):
                        await tv.send_key("SMARTCAST")

        def done(_):
            if self.effect == url and self.effect_target == profile:
                self.effect = self.effect_target = None
                self.effect_status.set("TV effect stopped.")

        self.submit(self.tv_jobs, lambda: asyncio.run(stop()), done)

    def custom_timer(self):
        def available(supporter):
            if not supporter:
                self.status.set("Custom timers are available with Community Pro in Account.")
                return
            minutes = simpledialog.askinteger("Focus timer", "Minutes", minvalue=1, maxvalue=180, parent=self.root)
            if minutes:
                self.launch_display(minutes)
        self.account_job(self.account.has_supporter, available)

    def launch_display(self, minutes):
        url = DISPLAY_URL + (f"#{minutes}" if minutes else "")
        config = AppConfig(app_id="17", name_space=4, message=url)
        self.on_tv(lambda tv: tv.launch_app_config(config),
                   lambda _: self.status.set("Ambient display requested. Press Home on the TV to exit."),
                   "Opening the ambient display…")

    def load_inputs(self):
        combo = self.inputs

        def loaded(records):
            if not combo.winfo_exists():
                return
            self.input_records = records
            labels = [f"{item.meta_name} ({item.name})" if item.meta_name and item.meta_name != item.name else item.name
                      for item in records]
            combo.configure(values=labels, state="readonly" if labels else "disabled")
            if labels:
                combo.current(next((n for n, item in enumerate(records) if item.is_current), 0))
                self.switch_button.state(["!disabled"])
            else:
                combo.set("")
                self.switch_button.state(["disabled"])
            self.status.set("Inputs updated." if labels else "The TV reported no inputs.")

        self.on_tv(lambda tv: tv.get_inputs(), loaded, "Loading inputs…")

    def switch_input(self):
        choice = self.inputs.current()
        if choice >= 0:
            item = self.input_records[choice]
            def finished(confirmed):
                self.refresh_state(quiet=True)
                self.status.set(f"Switched to {item.name}." if confirmed else "The TV has not confirmed the new input yet.")
            self.on_tv(lambda tv: smartcast.select_input(tv, item), finished, f"Switching to {item.name}…")

    def load_apps(self):
        combo = self.apps

        def loaded(records):
            if not combo.winfo_exists():
                return
            names = sorted({item.name for item in records}, key=str.casefold)
            combo.configure(values=names, state="readonly" if names else "disabled")
            if names:
                combo.current(0)
                self.launch_button.state(["!disabled"])
            else:
                combo.set("")
                self.launch_button.state(["disabled"])
            self.status.set(f"{len(names)} apps available." if names else "No catalog apps are available for this TV.")

        self.on_tv(lambda tv: tv.list_available_apps(), loaded, "Loading the SmartCast app catalog…")

    def launch_app(self):
        name = self.apps.get()
        if name:
            self.on_tv(lambda tv: tv.launch_app(name),
                       lambda _: self.status.set(f"Sent launch request for {name}."), f"Opening {name}…")

    def devices_page(self):
        self.two_columns()
        saved = self.card(self.body, "Saved TVs", 0, 0, padx=(0, 7))
        self.saved_list = self.device_list(saved, height=5)
        for n, item in enumerate(self.profiles.devices):
            active = " •" if self.profile and item.address == self.profile.address else ""
            self.saved_list.insert("", "end", iid=str(n), values=(item.name + active, item.address))
            if active:
                self.saved_list.selection_set(str(n))
        self.saved_list.bind("<Double-1>", lambda _: self.use_saved())
        row = tk.Frame(saved, bg=PAPER)
        row.pack(fill="x", pady=(8, 0))
        self.button(row, "Use TV", self.use_saved, primary=True, enabled=bool(self.profiles.devices)).pack(side="left")
        self.button(row, "Forget", self.forget_tv, enabled=bool(self.profiles.devices)).pack(side="right")
        self.button(saved, "Read TV details", self.show_tv_info, enabled=bool(self.profile)).pack(anchor="w", pady=(10, 0))
        self.details = self.label(saved, "", size=9, fg=MUTED, wrap=280)
        self.details.pack(fill="x", pady=(7, 0))

        pairing = self.card(self.body, "Pair a TV", 0, 1, padx=(7, 0))
        self.label(pairing, "Name").pack(fill="x")
        self.tv_name = ttk.Entry(pairing)
        self.tv_name.pack(fill="x", pady=(2, 8))
        self.label(pairing, "TV IPv4 address").pack(fill="x")
        self.tv_host = ttk.Entry(pairing)
        self.tv_host.pack(fill="x", pady=(2, 8))
        self.pair_button = self.button(pairing, "Request PIN", self.request_pin, primary=True)
        self.pair_button.pack(anchor="w")
        self.label(pairing, "Enter the address manually or select a TV below.", size=9, fg=MUTED, wrap=280).pack(
            fill="x", pady=(9, 0))
        ttk.Separator(pairing).pack(fill="x", pady=10)
        search = tk.Frame(pairing, bg=PAPER)
        search.pack(fill="x", pady=(0, 7))
        self.label(search, "TVs on this network", bold=True).pack(side="left")
        self.search_button = self.button(search, "Find TVs", self.discover_tvs)
        self.search_button.pack(side="right")
        self.found_list = self.device_list(pairing, height=4)
        self.found_list.bind("<<TreeviewSelect>>", self.fill_pair_form)

    def device_list(self, parent, height):
        container = tk.Frame(parent, bg=PAPER)
        container.pack(fill="x")
        tree = ttk.Treeview(container, columns=("name", "address"), show="headings", height=height, selectmode="browse")
        tree.heading("name", text="Name", anchor="w")
        tree.heading("address", text="Address", anchor="w")
        tree.column("name", width=145, minwidth=65)
        tree.column("address", width=127, minwidth=110)
        scroll = ttk.Scrollbar(container, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="x", expand=True)
        return tree

    def selected_profile(self):
        selected = self.saved_list.selection()
        return self.profiles.devices[int(selected[0])] if selected else None

    def use_saved(self):
        if profile := self.selected_profile():
            previous = self.profiles.active
            self.profiles.active = profile.address
            try:
                self.profiles.save()
            except OSError as exc:
                self.profiles.active = previous
                self.report_error(exc)
                return
            self.activate(profile)

    def forget_tv(self):
        if not (profile := self.selected_profile()):
            return
        if not messagebox.askyesno("Forget TV", f"Remove the saved pairing for {profile.name} on this PC?", parent=self.root):
            return
        old_devices, old_active = self.profiles.devices, self.profiles.active
        active_profile = self.profile
        self.profiles.devices = [item for item in old_devices if item.address != profile.address]
        if active_profile and active_profile.address == profile.address:
            active_profile = next(iter(self.profiles.devices), None)
        self.profiles.active = active_profile.address if active_profile else ""
        try:
            self.profiles.save()
        except OSError as exc:
            self.profiles.devices, self.profiles.active = old_devices, old_active
            self.report_error(exc)
            return
        self.activate(active_profile, page="TVs")

    def activate(self, profile, page="Remote"):
        self.profile = profile
        self.telemetry = None
        self.connection = "Connecting" if profile else "No TV selected"
        self.render_device()
        self.show(page)
        if profile:
            self.refresh_state()
        else:
            self.status.set("No TV selected.")

    def fill_pair_form(self, _event):
        if selected := self.found_list.selection():
            name, address = self.found_list.item(selected[0], "values")
            self.set_pair_form(name, address)

    def set_pair_form(self, name, address):
        for entry, value in ((self.tv_name, name), (self.tv_host, address)):
            entry.delete(0, "end")
            entry.insert(0, value)

    def discover_tvs(self):
        button, tree = self.search_button, self.found_list
        button.state(["disabled"])
        self.status.set("Looking for SmartCast TVs on this network…")

        def found(devices):
            if not tree.winfo_exists():
                return
            tree.delete(*tree.get_children())
            seen = set()
            for item in devices:
                try:
                    address = tv_address(item.host)
                except ValueError:
                    continue
                if address not in seen:
                    seen.add(address)
                    tree.insert("", "end", values=((item.name or item.model or "VIZIO TV")[:45], address))
            self.status.set(f"Found {len(seen)} device(s)." if seen else "No TVs found. Enter the TV's address manually.")

        self.submit(self.tv_jobs, lambda: asyncio.run(discover(timeout=4)), found,
                    final=lambda: self.enable(button))

    def request_pin(self):
        try:
            address = tv_address(self.tv_host.get())
        except ValueError as exc:
            self.status.set(str(exc))
            return
        existing = next((item for item in self.profiles.devices if item.address == address), None)
        name = self.tv_name.get().strip()[:45] or (existing.name if existing else "VIZIO TV")
        device_id = self.profiles.device_id
        button = self.pair_button
        button.state(["disabled"])
        self.status.set(f"Requesting a PIN from {name}…")

        def cancel(done="Pairing canceled."):
            self.submit(self.tv_jobs, lambda: asyncio.run(smartcast.cancel_pair(address, device_id)),
                        lambda _: self.status.set(done), error=lambda _: self.status.set(done),
                        final=lambda: self.enable(button))

        def challenge_ready(challenge):
            if not button.winfo_exists():
                cancel()
                return
            pin = simpledialog.askstring("Pair VizioControl", f"Enter the PIN shown on {name}.", parent=self.root)
            if pin is None:
                cancel()
                return
            pin = pin.strip()
            if not (pin.isascii() and pin.isdecimal() and 4 <= len(pin) <= 8):
                cancel("The PIN must contain only the digits shown on the TV. Request a new PIN.")
                return

            def paired(token):
                profile = Profile(name, address, token)
                self.profiles.set_device(profile)
                self.activate(profile)
                if self.sync_key and not self.account_busy:
                    self.sync_pairings()

            def rejected(exc):
                self.submit(self.tv_jobs, lambda: asyncio.run(smartcast.cancel_pair(address, device_id)),
                            lambda _: None, error=lambda _: None)
                self.report_error(exc, pairing=True)

            self.status.set("Confirming pairing…")
            self.submit(self.tv_jobs, lambda: asyncio.run(smartcast.finish_pair(address, device_id, challenge, pin)),
                        paired, error=rejected, final=lambda: self.enable(button))

        def begin_failed(exc):
            self.report_error(exc, pairing=True)
            self.enable(button)

        self.submit(self.tv_jobs, lambda: asyncio.run(smartcast.begin_pair(address, device_id)),
                    challenge_ready, error=begin_failed)

    def show_tv_info(self):
        label = self.details
        profile = self.profile

        def loaded(values):
            if label.winfo_exists():
                model, firmware = values
                label.configure(text=f"Model  {model}\nFirmware  {firmware}\nAddress  {profile.address}")
                self.status.set("TV details updated.")

        self.on_tv(smartcast.device_info, loaded, "Reading TV details…")

    def account_page(self):
        self.body.columnconfigure(0, weight=1)
        panel = self.card(self.body, "Manage account" if self.account_identity else "Account", 0, 0)
        self.label(panel, variable=self.account_note, fg=MUTED).pack(anchor="w", pady=(0, 8))
        if not self.account_identity and self.account.file.is_file() and self.account_mode == "login" and not self.account_busy:
            self.account_note.set("Checking your saved sign-in…")
            self.account_job(self.account_summary, self.account_ready, failure=self.account_problem)
        if not self.account_identity or self.account_mode == "password":
            self.account_form(panel)
            return
        row = tk.Frame(panel, bg=PAPER)
        row.pack(fill="x")
        self.button(row, "Set or change password", lambda: self.show_account_mode("password")).pack(side="left")
        self.button(row, "Sign out", lambda: self.account_job(self.account.sign_out, self.account_logout)).pack(side="left", padx=6)
        backup = self.card(self.body, "Pairing backup", 1, 0, pady=(12, 0))
        self.label(backup, "Back up paired TVs to your account. Keep the recovery key to restore on another PC.",
                   fg=MUTED, wrap=590).pack(anchor="w")
        row = tk.Frame(backup, bg=PAPER)
        row.pack(fill="x", pady=(10, 0))
        for label, callback in (("Save a new key", self.save_recovery_key),
                                ("Back up TVs", lambda: self.cloud_backup(False)),
                                ("Restore TVs", lambda: self.cloud_backup(True))):
            self.button(row, label, callback).pack(side="left", padx=(0, 6))
        self.button(row, "Disable auto backup" if self.sync_key else "Enable auto backup", self.enable_sync).pack(side="left")
        community = self.card(self.body, "Community Pro", 2, 0, pady=(12, 0))
        self.label(community, variable=self.supporter_note, fg=MUTED).pack(anchor="w")
        self.label(community, "Unlock custom timers by sharing the project. Optional donations go directly to Direct Relief.",
                   fg=MUTED, wrap=620).pack(anchor="w")
        row = tk.Frame(community, bg=PAPER)
        row.pack(fill="x", pady=(8, 0))
        self.button(row, "Donate to Direct Relief", lambda: webbrowser.open("https://www.directrelief.org/donate")).pack(side="left")
        self.button(row, "Copy project link", self.copy_link).pack(side="left", padx=6)
        self.button(row, "I shared the project", lambda: self.activate_supporter("sharing")).pack(side="left")
        self.button(row, "I donated", lambda: self.activate_supporter("donation")).pack(side="left", padx=6)

    def activate_supporter(self, route):
        def claim():
            self.account.claim_supporter(route)
            return self.account_summary()
        self.account_job(claim, self.account_ready)

    def show_account_mode(self, mode):
        self.account_mode = mode
        self.show("Account")

    def account_form(self, panel):
        mode = self.account_mode
        fields = {
            "login": ("Email", "Password"),
            "create": ("Email", "Password", "Confirm password"),
            "password": ("Current password (if set)", "New password", "Confirm password"),
            "recover": ("Email",),
            "reset": ("Recovery code", "New password", "Confirm password"),
        }[mode]
        entries = {}
        for name in fields:
            self.label(panel, name).pack(anchor="w")
            entry = ttk.Entry(panel, show="" if name in {"Email", "Recovery code"} else "•", width=36)
            entry.pack(anchor="w", pady=(2, 7))
            entries[name] = entry

        def submit():
            values = {name: entry.get() for name, entry in entries.items()}
            password = values.get("New password", values.get("Password", ""))
            if "Confirm password" in values and values["Confirm password"] != password:
                self.account_note.set("The passwords don’t match.")
                return
            if mode == "recover":
                email = values["Email"].strip()
                def sent(token):
                    self.password_reset = (email, token)
                    self.account_note.set("If an account exists for this email, a recovery code is on its way.")
                    if self.page == "Account":
                        self.show_account_mode("reset")
                self.account_job(lambda: self.account.request_password_reset(email), sent, failure=self.account_problem)
                return

            def work():
                if mode == "password":
                    self.account.update_password(password, values["Current password (if set)"])
                elif mode == "reset":
                    email, token = self.password_reset
                    self.account.reset_password(email, token, values["Recovery code"], password)
                else:
                    self.account.password_login(values["Email"], password, create=mode == "create")
                return self.account_summary()
            self.account_job(work, self.account_ready, failure=self.account_problem)

        action = {"login": "Log in", "create": "Create account", "password": "Save password",
                  "recover": "Send recovery code", "reset": "Reset password and log in"}[mode]
        self.button(panel, action, submit, primary=True).pack(anchor="w", pady=(2, 6))
        alternate = "create" if mode == "login" else "login"
        other = "Create an account" if mode == "login" else "Back"
        self.button(panel, other, lambda: self.show_account_mode(alternate)).pack(anchor="w")
        if mode in {"login", "create", "reset"}:
            label = "Request a new code" if mode == "reset" else "Forgot password?"
            self.button(panel, label, lambda: self.show_account_mode("recover")).pack(anchor="w", pady=(6, 0))
        for entry in entries.values():
            entry.bind("<Return>", lambda _: submit())

    def account_problem(self, error):
        if isinstance(error, SessionExpired):
            self.account.clear_session()
            self.account_identity = self.sync_key = None
            self.account_mode = "login"
            if self.page == "Account":
                self.show("Account")
        self.account_note.set(str(error) if isinstance(error, AccountError) else "Could not contact Appwrite.")

    def account_ready(self, result):
        email, backup, active, count, sync_key = result
        self.account_identity = email
        self.password_reset = None
        self.sync_key = sync_key
        self.account_mode = "login"
        self.account_note.set(f"Signed in as {email} · " + ("TV backup saved" if backup else "No TV backup yet"))
        total = f"{count:,} supporter accounts" if count is not None else "Supporter count unavailable"
        self.supporter_note.set(f"{'Pro active' if active else 'Free account'} · {total}")
        if self.page == "Account":
            self.show("Account")

    def account_logout(self, _):
        self.account_identity = self.sync_key = None
        self.account_note.set("Signed out on this PC.")
        if self.page == "Account":
            self.show_account_mode("login")

    def copy_link(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(PROJECT_URL)
        self.status.set("Project link copied.")

    def account_summary(self):
        user = self.account.call("GET", "")
        preferences = self.account.call("GET", "/prefs")
        try:
            count = self.account.supporter_count()
        except Exception:
            count = None
        return (user["email"], bool(preferences.get("tvBackup")),
                preferences.get("supporter") in {"sharing", "donation"}, count,
                self.account.sync_settings(user["email"]))

    def account_job(self, operation, success, *, failure=None):
        if self.account_busy:
            self.status.set("An account request is already running.")
            return
        self.account_busy = True
        self.status.set("Contacting the account service…")

        def done(result):
            self.account_busy = False
            self.status.set("Account request completed.")
            success(result)

        def failed(error):
            self.account_busy = False
            self.status.set(str(error) if isinstance(error, AccountError) else "Could not complete the account request.")
            if failure:
                failure(error)

        self.submit(self.update_jobs, operation, done, error=failed)

    def enable_sync(self):
        if self.sync_key:
            self.account.sync_file.unlink(missing_ok=True)
            self.sync_key = None
            self.show("Account")
            self.status.set("Automatic backup turned off.")
            return
        path = filedialog.askopenfilename(parent=self.root, title="Choose your saved recovery key",
                                          filetypes=[("Recovery key", "*.key")])
        if not path:
            return
        try:
            with Path(path).open("rb") as file:
                key = file.read(64).strip()
            Fernet(key)
        except (OSError, ValueError):
            self.status.set("This file does not contain a valid recovery key.")
            return
        if self.profiles.devices:
            self.sync_pairings(key)
        else:
            identity = self.account_identity
            def work():
                devices = self.account.restore(key)
                self.account.save_sync_settings(identity, key)
                return devices
            def restored(devices):
                self.sync_key = key
                self.restore_devices(devices)
            self.account_job(work, restored, failure=self.account_problem)

    def resume_cloud_pairings(self):
        def work():
            summary = self.account_summary()
            key = summary[-1]
            return summary, self.account.restore(key) if key and not self.profiles.devices else []
        def loaded(result):
            summary, devices = result
            self.account_ready(summary)
            if devices and not self.profiles.devices:
                self.profiles.set_device(devices[0])
                for device in devices[1:]:
                    self.profiles.set_device(device)
                self.activate(devices[0])
                self.status.set("Restored your saved TV pairing from Appwrite.")
        self.account_job(work, loaded, failure=self.account_problem)

    def sync_pairings(self, key=None):
        key = key or self.sync_key
        devices = list(self.profiles.devices)
        if not key or not devices:
            return
        def work():
            self.account.backup(devices, self.profiles.device_id, key)
            self.account.save_sync_settings(self.account_identity, key)
            return self.account_summary()
        self.account_job(work, self.account_ready, failure=self.account_problem)

    def save_recovery_key(self):
        path = filedialog.asksaveasfilename(parent=self.root, initialfile="VizioControl-recovery.key",
                                            title="Save a new recovery key", defaultextension=".key")
        if path:
            try:
                with Path(path).open("xb") as file:
                    file.write(Fernet.generate_key())
                self.status.set("Recovery key saved. Keep it somewhere private.")
            except OSError:
                self.status.set("Choose a new writable file for the recovery key.")

    def cloud_backup(self, restore):
        if not restore and not self.profiles.devices:
            self.status.set("Pair a TV before creating a backup.")
            return
        path = filedialog.askopenfilename(parent=self.root, title="Select your VizioControl recovery key",
                                          filetypes=[("Recovery key", "*.key")])
        if not path:
            return
        try:
            with Path(path).open("rb") as file:
                key = file.read(64).strip()
            Fernet(key)
        except (ValueError, OSError):
            self.status.set("This file does not contain a valid recovery key.")
            return
        if restore:
            self.account_job(lambda: self.account.restore(key), self.restore_devices)
        else:
            devices = list(self.profiles.devices)
            self.account_job(lambda: self.account.backup(devices, self.profiles.device_id, key),
                             lambda _: self.account_note.set("Encrypted TV backup saved."))

    def restore_devices(self, recovered):
        if not messagebox.askyesno("Restore pairings", f"Merge {len(recovered)} saved TVs into this PC? Matching addresses will be replaced.", parent=self.root):
            return
        old = self.profiles.devices
        combined = {p.address: p for p in old}
        combined.update({p.address: p for p in recovered})
        self.profiles.devices = list(combined.values())
        try:
            self.profiles.save()
        except OSError:
            self.profiles.devices = old
            raise
        active = self.profile.address if self.profile else self.profiles.active
        self.activate(combined.get(active) or next(iter(combined.values()), None), page="TVs")
        self.status.set(f"Restored {len(recovered)} saved TVs.")

    def settings_page(self):
        self.body.columnconfigure(0, weight=1)
        settings = self.card(self.body, "Software updates", 0, 0, pady=(0, 12))
        self.automatic = tk.BooleanVar(value=self.profiles.auto_updates)
        ttk.Checkbutton(settings, text="Automatically install verified updates at startup", variable=self.automatic,
                        command=self.toggle_updates).pack(anchor="w")
        self.update_detail = self.label(settings, self.update_message, fg=MUTED, wrap=665)
        self.update_detail.pack(fill="x", pady=(5, 9))
        actions = tk.Frame(settings, bg=PAPER)
        actions.pack(fill="x")
        self.check_button = self.button(actions, "Check now", lambda: self.check_for_updates(manual=True), enabled=not self.update_busy)
        self.check_button.pack(side="left")
        update_label = "Install and restart" if getattr(sys, "frozen", False) else "Open release"
        self.install_button = self.button(actions, update_label, self.install_update, primary=True,
                                          enabled=bool(self.release) and not self.update_busy)
        self.install_button.pack(side="left", padx=8)
        about = self.card(self.body, "About", 1, 0)
        self.label(about, f"VizioControl {VERSION}", bold=True).pack(fill="x")
        self.label(about, f"Created by The Decrypter (@{OWNER})", fg=MUTED).pack(fill="x", pady=(3, 0))
        self.label(about, "An independent Windows remote for compatible VIZIO SmartCast TVs.", fg=MUTED, wrap=650).pack(
            fill="x", pady=(3, 10))
        self.button(about, "View project on GitHub", lambda: webbrowser.open(PROJECT_URL)).pack(anchor="w")

    def toggle_updates(self):
        previous = self.profiles.auto_updates
        self.profiles.auto_updates = self.automatic.get()
        try:
            self.profiles.save()
        except OSError as exc:
            self.profiles.auto_updates = previous
            self.automatic.set(previous)
            self.report_error(exc)

    def update_ui(self, message):
        self.update_message = message
        if self.page == "Settings":
            self.update_detail.configure(text=message)
            self.check_button.state(["disabled" if self.update_busy else "!disabled"])
            self.install_button.state(["!disabled" if self.release and not self.update_busy else "disabled"])

    def check_for_updates(self, manual=False):
        if self.update_busy:
            return
        self.update_busy = True
        self.update_ui("Checking GitHub Releases…")

        def loaded(release):
            self.update_busy = False
            self.release = release
            message = f"Version {release.tag.removeprefix('v')} is available." if release else "You are up to date."
            self.update_ui(message)
            if release and not manual and self.profiles.auto_updates and getattr(sys, "frozen", False):
                self.install_update()
                return
            if manual or release:
                self.status.set(message + (" Open Settings to update." if release and self.page != "Settings" else ""))

        def failed(_error):
            self.update_busy = False
            self.update_ui("Could not check for updates. Try again later.")
            if manual:
                self.status.set(self.update_message)

        self.submit(self.update_jobs, updates.check, loaded, error=failed)

    def install_update(self):
        release = self.release
        if not release or self.update_busy:
            return
        if not getattr(sys, "frozen", False):
            webbrowser.open(f"{PROJECT_URL}/releases/tag/{release.tag}")
            return
        self.update_busy = self.installing = True
        self.update_ui("Downloading and verifying the update…")
        self.status.set(self.update_message)

        def installed(helper):
            updates.start(helper, release)
            self.close(force=True)

        def failed(error):
            self.update_busy = self.installing = False
            reason = str(error) if isinstance(error, OSError) and error.errno is None else "Try again later."
            self.update_ui(f"Could not install the update. {reason}")
            self.status.set(self.update_message)

        self.submit(self.update_jobs, lambda: updates.stage(release), installed, error=failed)

    def refresh_state(self, quiet=False):
        profile = self.profile
        if not profile or self.polling_profile is profile:
            return
        self.polling_profile = profile

        def loaded(state):
            self.telemetry = state
            self.connection = "Connected"
            self.render_device()
            if not quiet:
                self.status.set("TV status updated.")

        def finished():
            if self.polling_profile is profile:
                self.polling_profile = None

        self.on_tv(smartcast.state, loaded, "" if quiet else "Reading TV status…", final=finished, quiet=quiet)

    def poll(self):
        if not self.pending_commands:
            self.refresh_state(quiet=True)
        self.root.after(20000, self.poll)

    def send_key(self, key):
        if not self.profile or self.pending_commands >= 12:
            return
        self.pending_commands += 1

        def finished():
            self.pending_commands -= 1
            if self.pending_commands == 0 and self.connection == "Connected" and (
                key.startswith(("MUTE", "VOL", "POW"))
            ):
                self.refresh_state(quiet=True)

        self.on_tv(lambda tv: tv.send_key(key), lambda _: self.status.set("Command sent."), "", final=finished)

    def on_tv(self, operation, success, message, *, final=None, quiet=False):
        profile = self.profile
        if not profile:
            return
        if message:
            self.status.set(message)

        async def run():
            async with smartcast.television(profile.address, profile.token) as tv:
                return await operation(tv)

        def completed(value):
            if self.profile is profile:
                self.connection = "Connected"
                self.render_device()
                success(value)

        def failed(error):
            if self.profile is not profile:
                return
            if isinstance(error, (VizioConnectionError, VizioAuthError)):
                self.connection = "Pairing required" if isinstance(error, VizioAuthError) else "TV unavailable"
                self.telemetry = None
                self.render_device()
            if not quiet:
                self.report_error(error)

        self.submit(self.tv_jobs, lambda: asyncio.run(run()), completed, error=failed, final=final)

    def submit(self, executor, job, success, *, error=None, final=None):
        future = executor.submit(job)
        future.add_done_callback(lambda done: self.events.put((done, success, error or self.report_error, final)))

    def dispatch(self):
        while not self.events.empty():
            future, success, error, final = self.events.get()
            try:
                success(future.result())
            except Exception as exc:
                error(exc)
            finally:
                if final:
                    final()
        if self.root.winfo_exists():
            self.root.after(50, self.dispatch)

    def enable(self, button):
        if button.winfo_exists():
            button.state(["!disabled"])

    def report_error(self, error, pairing=False):
        if isinstance(error, VizioBusyError):
            message = "The TV is busy. Dismiss any pairing dialog, wait a moment and try again."
        elif isinstance(error, VizioAuthError):
            message = "Pairing was refused. Check the TV PIN and try again." if pairing else "Pair this TV again from TVs."
        elif isinstance(error, VizioConnectionError):
            message = "TV unavailable. Check its power, address and network."
        elif isinstance(error, VizioError):
            message = "The TV could not complete this request."
        elif isinstance(error, OSError):
            message = "VizioControl could not save the local settings."
        else:
            logging.getLogger(__name__).error("Operation failed with %s", type(error).__name__)
            message = "The request could not be completed."
        self.status.set(message)

    def close(self, force=False):
        if self.installing and not force:
            self.status.set("The update is being prepared. VizioControl will restart shortly.")
            return
        self.tv_jobs.shutdown(wait=False, cancel_futures=True)
        self.update_jobs.shutdown(wait=False, cancel_futures=True)
        self.root.quit()


def verify_install():
    root = tk.Tk()
    root.withdraw()
    root.update_idletasks()
    root.destroy()


def main():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    mutex = kernel.CreateMutexW(None, 0, "Local\\VizioControl-d4a08708")
    already_running = ctypes.get_last_error() == 183
    try:
        root = tk.Tk()
        if already_running:
            root.withdraw()
            messagebox.showinfo("VizioControl", "VizioControl is already running.", parent=root)
        else:
            panel = ControlPanel(root, Profiles())
            panel.startup()
            root.mainloop()
        root.destroy()
    finally:
        if mutex:
            kernel.CloseHandle(mutex)
