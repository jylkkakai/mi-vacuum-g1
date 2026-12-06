"""Desktop control panel for the Mi Robot Vacuum-Mop Essential (Windows, Linux, macOS)."""
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from vacuum_backend import (CHARGE, DIRECTIONS, FAN, MODE, MOP, STATE, WATER, FastRemote, Vacuum, load_config,
                            save_config)
from vacuum_cli import LOG, MIN_BATTERY
from platform_util import font, open_file
from vacuum_schedule import (DAY_NAMES, DAYS, SCHEDULER_NAME, add_schedule, describe, list_schedules,
                             remove_schedule)

REFRESH_MS = 10_000

BG = "#f4f5f7"
CARD = "#ffffff"
TEXT = "#1f2328"
MUTED = "#6b7280"
ACCENT = "#ff6900"
OK = "#1a7f37"
WARN = "#b45309"
BAD = "#c62828"


class RemoteDriver:
    """Sends remote-control steps on its own thread, fire-and-forget, so driving never waits for replies.

    Each command is one step (~25 cm or ~10°); holding a key resends at an even pace.
    "back" is special: the firmware treats it as "leave dock / turn around", so it is sent once.
    """

    # The vacuum queues steps and executes them in order: sending faster than it completes them builds a
    # backlog (it keeps moving after release); sending slower makes it jerky. Tunable in the Remote tab.
    DEFAULT_PACE = {"forward": 350, "turn": 300}

    def __init__(self, app):
        self.app = app
        self.queue = queue.Queue()
        self.held = None
        self.job = None
        self.pace = {**self.DEFAULT_PACE, **load_config().get("remote_pace", {})}
        threading.Thread(target=self._loop, daemon=True).start()

    def interval(self, direction):
        return int(self.pace["forward" if direction == "forward" else "turn"])

    def set_pace(self, kind, ms):
        self.pace[kind] = int(ms)
        cfg = load_config()
        cfg["remote_pace"] = dict(self.pace)
        save_config(cfg)

    def _loop(self):
        fast = None
        while True:
            d = self.queue.get()
            while not self.queue.empty():  # only the newest command matters
                d = self.queue.get_nowait()
            # Never touch Tk from this thread: report through the app's results queue instead.
            try:
                cfg = load_config()
                if fast is None or fast.ip != cfg["ip"]:
                    fast = FastRemote(cfg["ip"], cfg["token"])
                fast.send(DIRECTIONS[d], repeat=3 if d == "stop" else 1)
                self.app.results.put(("remote", True, d, None))
            except Exception as local_err:
                fast = None
                try:  # fall back to the normal (slower, cloud-capable) path
                    Vacuum().remote(d)
                    self.app.results.put(("remote", True, d, None))
                except Exception:
                    self.app.results.put(("remote", False, local_err, None))

    def press(self, direction):
        if direction == "back":  # single maneuver: leave dock / turn around
            self.release(send_stop=False)
            self.queue.put("back")
            return
        if self.held == direction:
            return
        self.release(send_stop=False)
        self.held = direction
        self._tick()

    def _tick(self):
        if self.held:
            self.queue.put(self.held)
            self.job = self.app.after(self.interval(self.held), self._tick)

    def release(self, send_stop=True):
        if self.job:
            self.app.after_cancel(self.job)
            self.job = None
        if self.held:
            self.held = None
            if send_stop:
                self.queue.put("stop")

    def stop_now(self):
        self.release(send_stop=False)
        self.queue.put("stop")

    def stop_sync(self):
        """On close: send stop directly so it really goes out before the window disappears."""
        self.release(send_stop=False)
        try:
            cfg = load_config()
            FastRemote(cfg["ip"], cfg["token"]).send(DIRECTIONS["stop"], repeat=3)
        except Exception:
            try:
                Vacuum().remote("stop")
            except Exception:
                pass


class VacuumApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Robot Vacuum")
        self.configure(bg=BG)
        self.minsize(460, 640)
        self.tasks = queue.Queue()
        self.results = queue.Queue()
        self.busy = False
        self.vacuum = None
        self._style()
        self._build()
        threading.Thread(target=self._worker, daemon=True).start()
        self.after(100, self._poll_results)
        self.refresh()

    # ------------------------------------------------------------------ UI
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=TEXT, font=font(10))
        s.configure("Card.TFrame", background=CARD)
        s.configure("Card.TLabel", background=CARD, foreground=TEXT)
        s.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=font(9))
        s.configure("Title.TLabel", background=BG, foreground=TEXT, font=font(16, True))
        s.configure("Head.TLabel", background=CARD, foreground=MUTED, font=font(9, True))
        s.configure("Big.TLabel", background=CARD, foreground=TEXT, font=font(20, True))
        s.configure("Value.TLabel", background=CARD, foreground=TEXT, font=font(10, True))
        s.configure("Status.TLabel", background=BG, foreground=MUTED, font=font(9))
        s.configure("Action.TButton", font=font(10, True), padding=(10, 8))
        s.configure("Primary.TButton", font=font(10, True), padding=(10, 8),
                    background=ACCENT, foreground="white", bordercolor=ACCENT)
        s.map("Primary.TButton", background=[("active", "#e65f00"), ("disabled", "#f3b48a")])
        s.configure("Small.TButton", font=font(9), padding=(6, 2))
        for name, color in (("Ok", OK), ("Warn", WARN), ("Bad", BAD)):
            s.configure(f"{name}.Horizontal.TProgressbar", troughcolor="#e5e7eb", background=color,
                        bordercolor="#e5e7eb", lightcolor=color, darkcolor=color)

    def _card(self, parent, title):
        outer = ttk.Frame(parent, style="Card.TFrame", padding=14)
        outer.pack(fill="x", pady=(0, 10))
        ttk.Label(outer, text=title.upper(), style="Head.TLabel").pack(anchor="w", pady=(0, 8))
        return outer

    def _row(self, parent, label):
        f = ttk.Frame(parent, style="Card.TFrame")
        f.pack(fill="x", pady=2)
        ttk.Label(f, text=label, style="Card.TLabel").pack(side="left")
        v = ttk.Label(f, text="–", style="Value.TLabel")
        v.pack(side="right")
        return v

    def _build(self):
        root = ttk.Frame(self, padding=16)
        root.pack(fill="both", expand=True)

        head = ttk.Frame(root)
        head.pack(fill="x", pady=(0, 12))
        ttk.Label(head, text="Robot Vacuum", style="Title.TLabel").pack(side="left")
        ttk.Button(head, text="⟳ Refresh", style="Small.TButton", command=self.refresh).pack(side="right")

        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, pady=(0, 8))
        main = ttk.Frame(nb, padding=(0, 10, 0, 0))
        extra = ttk.Frame(nb, padding=(0, 10, 0, 0))
        mapf = ttk.Frame(nb, padding=(0, 10, 0, 0))
        remotef = ttk.Frame(nb, padding=(0, 10, 0, 0))
        nb.add(main, text="  Control  ")
        nb.add(remotef, text="  Remote  ")
        nb.add(mapf, text="  Map  ")
        self.remote_tab = remotef
        self.remote = RemoteDriver(self)
        self._build_remote(remotef)
        nb.add(extra, text="  Schedule & settings  ")
        self.nb, self.map_tab = nb, mapf
        self._build_map(mapf)
        self._build_extra(extra)
        self._build_main(main, root)
        nb.bind("<<NotebookTabChanged>>", self._tab_changed)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<FocusOut>", lambda e: self.after(150, self._check_focus))

    def _tab_changed(self, _event=None):
        self.remote.release()  # never keep driving when leaving the Remote tab
        if self.nb.select() == str(self.map_tab):
            self.load_map()

    def _check_focus(self):
        if self.focus_displayof() is None:  # window lost focus -> stop driving
            self.remote.release()

    def _on_close(self):
        self.remote.stop_sync()
        self.destroy()

    # ------------------------------------------------------------------ remote control
    def _build_remote(self, parent):
        c = self._card(parent, "Remote control")
        ttk.Label(c, text="Hold ▲ ◀ ▶ – or the arrow keys while this tab is open – to drive.\n"
                          "↶ (or ↓) backs out and turns around once – e.g. to leave the dock.\n"
                          "Release, press Space, or click outside the window to stop.",
                  style="Muted.TLabel", justify="left").pack(anchor="w", pady=(0, 12))
        pad = ttk.Frame(c, style="Card.TFrame")
        pad.pack(pady=(0, 6))
        layout = (("▲", "forward", 0, 1), ("◀", "left", 1, 0), ("■", "stop", 1, 1),
                  ("▶", "right", 1, 2), ("↶", "back", 2, 1))
        for text, d, r, col in layout:
            b = tk.Button(pad, text=text, width=5, height=2, font=font(16, True), relief="flat",
                          bg=BAD if d == "stop" else "#e5e7eb", fg="white" if d == "stop" else TEXT,
                          activebackground="#d1d5db", cursor="hand2")
            b.grid(row=r, column=col, padx=4, pady=4)
            if d == "stop":
                b.config(command=self.remote.stop_now)
            elif d == "back":
                b.config(command=lambda: self.remote.press("back"))
            else:
                b.bind("<ButtonPress-1>", lambda e, d=d: self.remote.press(d))
                b.bind("<ButtonRelease-1>", lambda e: self.remote.release())
                b.bind("<Leave>", lambda e: self.remote.release())
        self.remote_lbl = ttk.Label(c, text="Idle", style="Muted.TLabel")
        self.remote_lbl.pack(anchor="center", pady=(6, 0))

        # Pace tuning: time between steps while a direction is held
        tune = ttk.Frame(c, style="Card.TFrame")
        tune.pack(fill="x", pady=(14, 0))
        ttk.Label(tune, text="STEP PACE (ms between steps while holding)", style="Head.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))
        for row, (kind, label) in enumerate((("forward", "Forward"), ("turn", "Turning")), start=1):
            ttk.Label(tune, text=label, style="Card.TLabel", width=9).grid(row=row, column=0, sticky="w")
            val = ttk.Label(tune, text=f"{self.remote.pace[kind]} ms", style="Value.TLabel", width=7)
            val.grid(row=row, column=2, sticky="e")
            scale = ttk.Scale(tune, from_=100, to=800, value=self.remote.pace[kind])
            scale.grid(row=row, column=1, sticky="ew", padx=8, pady=2)

            def changed(v, kind=kind, val=val):
                ms = int(round(float(v) / 25) * 25)
                val.config(text=f"{ms} ms")
                self.remote.set_pace(kind, ms)
            scale.config(command=changed)
        tune.columnconfigure(1, weight=1)
        ttk.Label(c, text="Keeps moving after you let go → increase (slower). Jerky with pauses → decrease.",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        ttk.Label(c, text="Tip: take the vacuum off the dock first. While it is cleaning, remote commands "
                          "may be ignored.", style="Muted.TLabel", wraplength=400, justify="left").pack(anchor="w", pady=(10, 0))

        keys = {"Up": "forward", "Left": "left", "Right": "right"}
        for key, d in keys.items():
            self.bind(f"<KeyPress-{key}>", lambda e, d=d: self._remote_key(d))
            self.bind(f"<KeyRelease-{key}>", lambda e: self._remote_key_release())
        # Down = one-shot turn-around; ignore key auto-repeat so it is only sent once per press.
        self.bind("<KeyPress-Down>", lambda e: self._remote_back_key())
        self.bind("<KeyRelease-Down>", lambda e: setattr(self, "_down_held", False))
        self.bind("<space>", lambda e: self.remote.stop_now() if self._remote_active() else None)

    def _remote_active(self):
        if self.nb.select() != str(self.remote_tab):
            return False
        focus = self.focus_get()
        return not isinstance(focus, (ttk.Combobox, ttk.Entry, tk.Entry, tk.Listbox))

    def _remote_key(self, d):
        if self._remote_active():
            if getattr(self, "_key_release_job", None):
                self.after_cancel(self._key_release_job)  # key auto-repeat, keep driving
                self._key_release_job = None
            self.remote.press(d)
            return "break"

    def _remote_back_key(self):
        if self._remote_active() and not getattr(self, "_down_held", False):
            self._down_held = True
            self.remote.press("back")
        return "break" if self._remote_active() else None

    def _remote_key_release(self):
        # Delay slightly: auto-repeat on some systems sends release+press pairs while a key is held.
        self._key_release_job = self.after(60, self.remote.release)

    # ------------------------------------------------------------------ control tab
    def _build_main(self, main, root):
        # Status
        c = self._card(main, "Status")
        self.state_lbl = ttk.Label(c, text="Connecting…", style="Big.TLabel")
        self.state_lbl.pack(anchor="w")
        self.error_lbl = ttk.Label(c, text="", style="Muted.TLabel")
        self.error_lbl.pack(anchor="w", pady=(0, 8))
        bf = ttk.Frame(c, style="Card.TFrame")
        bf.pack(fill="x")
        ttk.Label(bf, text="Battery", style="Card.TLabel").pack(side="left")
        self.batt_lbl = ttk.Label(bf, text="–", style="Value.TLabel")
        self.batt_lbl.pack(side="right")
        self.batt_bar = ttk.Progressbar(c, maximum=100, style="Ok.Horizontal.TProgressbar")
        self.batt_bar.pack(fill="x", pady=(4, 6))
        self.charge_lbl = self._row(c, "Charging")
        self.mode_lbl = self._row(c, "Mode")
        self.mop_lbl = self._row(c, "Mop")

        # Controls
        c = self._card(main, "Controls")
        grid = ttk.Frame(c, style="Card.TFrame")
        grid.pack(fill="x")
        self.buttons = []
        for i, (text, action, style) in enumerate((
                ("▶  Start", "start", "Primary.TButton"), ("❚❚  Pause", "stop", "Action.TButton"),
                ("⌂  Dock", "home", "Action.TButton"), ("🔊  Find", "find", "Action.TButton"))):
            b = ttk.Button(grid, text=text, style=style, command=lambda a=action: self.do_action(a))
            b.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
            grid.columnconfigure(i, weight=1)
            self.buttons.append(b)

        sf = ttk.Frame(c, style="Card.TFrame")
        sf.pack(fill="x", pady=(12, 0))
        ttk.Label(sf, text="Suction", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.fan_var = tk.StringVar()
        self.fan_box = ttk.Combobox(sf, textvariable=self.fan_var, values=list(FAN.values()), state="readonly", width=12)
        self.fan_box.grid(row=0, column=1, sticky="e")
        self.fan_box.bind("<<ComboboxSelected>>", lambda e: self.do_set("fan_speed", FAN, self.fan_var.get()))
        ttk.Label(sf, text="Water level", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.water_var = tk.StringVar()
        self.water_box = ttk.Combobox(sf, textvariable=self.water_var, values=list(WATER.values()),
                                      state="readonly", width=12)
        self.water_box.grid(row=1, column=1, sticky="e", pady=(6, 0))
        self.water_box.bind("<<ComboboxSelected>>", lambda e: self.do_set("water_level", WATER, self.water_var.get()))
        sf.columnconfigure(0, weight=1)

        # Statistics
        c = self._card(main, "Cleaning")
        self.last_lbl = self._row(c, "Last clean")
        self.total_lbl = self._row(c, "Total")

        # Maintenance
        c = self._card(main, "Maintenance")
        self.wear = {}
        for key, label, action in (("filter", "Filter", "reset_filter"),
                                   ("main_brush", "Main brush", "reset_main_brush"),
                                   ("side_brush", "Side brush", "reset_side_brush")):
            f = ttk.Frame(c, style="Card.TFrame")
            f.pack(fill="x", pady=3)
            ttk.Label(f, text=label, style="Card.TLabel", width=11).pack(side="left")
            bar = ttk.Progressbar(f, maximum=100, style="Ok.Horizontal.TProgressbar")
            bar.pack(side="left", fill="x", expand=True, padx=8)
            pct = ttk.Label(f, text="–", style="Value.TLabel", width=12)
            pct.pack(side="left")
            ttk.Button(f, text="Reset", style="Small.TButton",
                       command=lambda a=action, l=label: self.confirm_reset(a, l)).pack(side="right")
            self.wear[key] = (bar, pct)

        self.status_lbl = ttk.Label(root, text="", style="Status.TLabel")
        self.status_lbl.pack(anchor="w")

    # ------------------------------------------------------------------ map
    MAP_COLORS = {1: "#3b82f6", 2: "#f59e0b", 3: "#a855f7", 4: "#dc2626"}
    # Meanings confirmed by the user against real cleans (type 3 lies under the path and is never visible).
    MAP_LABELS = {1: "Cleaned", 2: "Edge / obstacle", 3: "Route", 4: "Bump"}

    def _build_map(self, parent):
        c = self._card(parent, "Latest cleaning path")
        top = ttk.Frame(c, style="Card.TFrame")
        top.pack(fill="x", pady=(0, 6))
        self.map_info = ttk.Label(top, text="Open this tab to load the map.", style="Muted.TLabel")
        self.map_info.pack(side="left")
        ttk.Button(top, text="⟳ Reload map", style="Small.TButton", command=self.load_map).pack(side="right")
        ttk.Button(top, text="⟲ Rotate", style="Small.TButton", command=self.rotate_map).pack(side="right", padx=6)
        self.map_rotation = load_config().get("map_rotation", 180)
        self.map_canvas = tk.Canvas(c, bg="#f9fafb", height=420, highlightthickness=1,
                                    highlightbackground="#e5e7eb")
        self.map_canvas.pack(fill="both", expand=True)
        self.map_canvas.bind("<Configure>", lambda e: self._draw_map())
        legend = ttk.Frame(c, style="Card.TFrame")
        legend.pack(fill="x", pady=(8, 0))
        for t, color in self.MAP_COLORS.items():
            sw = tk.Canvas(legend, width=12, height=12, bg=CARD, highlightthickness=0)
            sw.create_rectangle(1, 1, 11, 11, fill=color, outline="")
            sw.pack(side="left")
            ttk.Label(legend, text=f" {self.MAP_LABELS[t]}   ", style="Muted.TLabel").pack(side="left")
        sw = tk.Canvas(legend, width=12, height=12, bg=CARD, highlightthickness=0)
        sw.create_oval(1, 1, 11, 11, fill=OK, outline="")
        sw.pack(side="left")
        ttk.Label(legend, text=" Start / dock", style="Muted.TLabel").pack(side="left")
        ttk.Label(c, text="The vacuum maps by wheel and gyro dead reckoning, so the map can drift or look "
                          "skewed after it gets stuck or its wheels slip.",
                  style="Muted.TLabel", wraplength=460, justify="left").pack(anchor="w", pady=(6, 0))
        self.map_counts = ttk.Label(c, text="", style="Muted.TLabel")
        self.map_counts.pack(anchor="w")
        self.map_points = []
        self._map_loading = False

    def load_map(self):
        if self._map_loading:
            return
        self._map_loading = True
        self.map_info.config(text="Loading map from Xiaomi cloud…")
        self._submit("map", lambda v: v.map_points())

    def _show_map(self, ok, result):
        self._map_loading = False
        if not ok:
            self.map_info.config(text=str(result)[:120])
            return
        start, self.map_points = result
        when = time.strftime("%d.%m. %H:%M", time.localtime(start))
        self.map_info.config(text=f"{len(self.map_points)} points since {when} · updated {time.strftime('%H:%M:%S')}")
        counts = {t: sum(1 for p in self.map_points if p[2] == t) for t in self.MAP_COLORS}
        self.map_counts.config(text="Points per type: " + "  ·  ".join(f"{t}: {n}" for t, n in counts.items()))
        self._draw_map()

    def rotate_map(self):
        self.map_rotation = (self.map_rotation + 90) % 360
        cfg = load_config()
        cfg["map_rotation"] = self.map_rotation
        save_config(cfg)
        self._draw_map()

    def _rotate(self, x, y):
        """Rotate a map point around the dock (128, 128) by the chosen angle (counter-clockwise)."""
        dx, dy = x - 128, y - 128
        r = self.map_rotation
        if r == 90:
            dx, dy = -dy, dx
        elif r == 180:
            dx, dy = -dx, -dy
        elif r == 270:
            dx, dy = dy, -dx
        return 128 + dx, 128 + dy

    def _draw_map(self):
        cv = self.map_canvas
        cv.delete("all")
        pts = [(*self._rotate(x, y), t) for x, y, t in self.map_points]
        if not pts:
            cv.create_text(cv.winfo_width() // 2, cv.winfo_height() // 2, text="No path recorded yet",
                           fill=MUTED, font=font(11))
            return
        xs = [p[0] for p in pts] + [128]
        ys = [p[1] for p in pts] + [128]
        minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
        w, h = max(cv.winfo_width(), 50), max(cv.winfo_height(), 50)
        pad = 20
        cell = max(2, min((w - 2 * pad) / (maxx - minx + 1), (h - 2 * pad) / (maxy - miny + 1)))
        ox = (w - cell * (maxx - minx + 1)) / 2
        oy = (h - cell * (maxy - miny + 1)) / 2

        def pos(x, y):  # y grows upwards on the map
            return ox + (x - minx) * cell, oy + (maxy - y) * cell

        for t in (3, 1, 2, 4):  # draw area first, obstacles last
            color = self.MAP_COLORS.get(t, "#9ca3af")
            for x, y, typ in pts:
                if typ == t:
                    px, py = pos(x, y)
                    cv.create_rectangle(px, py, px + cell, py + cell, fill=color, outline="")
        line = []
        for x, y, _ in pts:
            px, py = pos(x, y)
            line += [px + cell / 2, py + cell / 2]
        if len(line) >= 4:
            cv.create_line(*line, fill="#1f2937", width=1)
        px, py = pos(128, 128)
        r = max(cell * 0.6, 5)
        cv.create_oval(px + cell / 2 - r, py + cell / 2 - r, px + cell / 2 + r, py + cell / 2 + r,
                       fill=OK, outline="white", width=2)

    def _build_extra(self, parent):
        # Scheduled cleaning
        c = self._card(parent, "Scheduled cleaning")
        ttk.Label(c, text=f"Runs via {SCHEDULER_NAME}, also when this app is closed (computer must be on).\n"
                          f"A scheduled run only starts if the vacuum is docked with ≥{MIN_BATTERY}% battery.",
                  style="Muted.TLabel", justify="left").pack(anchor="w", pady=(0, 8))
        self.sched_list = tk.Listbox(c, height=5, activestyle="none", relief="flat", highlightthickness=1,
                                     highlightbackground="#e5e7eb", font=font(10))
        self.sched_list.pack(fill="x")
        ttk.Button(c, text="Remove selected", style="Small.TButton",
                   command=self.remove_schedule).pack(anchor="e", pady=(6, 10))

        ttk.Label(c, text="New schedule", style="Value.TLabel").pack(anchor="w")
        df = ttk.Frame(c, style="Card.TFrame")
        df.pack(fill="x", pady=(4, 4))
        self.day_vars = {}
        for d in DAYS:
            var = tk.BooleanVar(value=d in DAYS[:5])
            tk.Checkbutton(df, text=DAY_NAMES[d], variable=var, bg=CARD, activebackground=CARD,
                           font=font(9)).pack(side="left")
            self.day_vars[d] = var
        tf = ttk.Frame(c, style="Card.TFrame")
        tf.pack(fill="x")
        ttk.Label(tf, text="Time (HH:MM)", style="Card.TLabel").pack(side="left")
        self.time_var = tk.StringVar(value="10:00")
        ttk.Entry(tf, textvariable=self.time_var, width=7).pack(side="left", padx=8)
        ttk.Button(tf, text="Add schedule", style="Small.TButton", command=self.add_schedule).pack(side="right")
        self._load_schedules()

        # Settings
        c = self._card(parent, "Settings")
        self.local_only_var = tk.BooleanVar(value=load_config().get("local_only", False))
        tk.Checkbutton(c, text="Local-only mode (never use Xiaomi's cloud)", variable=self.local_only_var,
                       bg=CARD, activebackground=CARD, font=font(10),
                       command=self.toggle_local_only).pack(anchor="w")
        ttk.Label(c, text="The app then only talks to the vacuum over your home network. To also stop the\n"
                          "vacuum itself from contacting Xiaomi, enable the \"Vacuum\" parental-control\n"
                          "profile on your router.", style="Muted.TLabel", justify="left").pack(anchor="w", pady=(4, 0))
        ttk.Button(c, text="Open log", style="Small.TButton", command=self.open_log).pack(anchor="e", pady=(8, 0))

    def _load_schedules(self):
        self.sched_list.delete(0, "end")
        self._sched_ids = []
        for s in list_schedules():
            self.sched_list.insert("end", "  " + describe(s))
            self._sched_ids.append(s["id"])
        if not self._sched_ids:
            self.sched_list.insert("end", "  No schedules yet")

    def add_schedule(self):
        days = [d for d, v in self.day_vars.items() if v.get()]
        try:
            add_schedule(days, self.time_var.get())
        except Exception as e:
            messagebox.showerror("Robot Vacuum", f"Could not add schedule:\n{e}")
            return
        self._load_schedules()
        self.status_lbl.config(text="Schedule added ✓")

    def remove_schedule(self):
        sel = self.sched_list.curselection()
        if not sel or not self._sched_ids:
            return
        sid = self._sched_ids[sel[0]]
        try:
            remove_schedule(sid)
        except Exception as e:
            messagebox.showerror("Robot Vacuum", f"Could not remove schedule:\n{e}")
            return
        self._load_schedules()
        self.status_lbl.config(text="Schedule removed ✓")

    def toggle_local_only(self):
        enabled = self.local_only_var.get()
        self._submit("Local-only " + ("on" if enabled else "off"), lambda v: v.set_local_only(enabled))

    def open_log(self):
        if LOG.exists():
            open_file(LOG)
        else:
            messagebox.showinfo("Robot Vacuum", "No log entries yet.")

    # ------------------------------------------------------------------ background work
    def _worker(self):
        while True:
            kind, fn = self.tasks.get()
            try:
                if self.vacuum is None:
                    self.vacuum = Vacuum()
                result = fn(self.vacuum)
                self.results.put((kind, True, result, self.vacuum.channel))
            except Exception as e:
                self.results.put((kind, False, e, getattr(self.vacuum, "channel", None)))

    def _submit(self, kind, fn):
        self.busy = True
        self.tasks.put((kind, fn))

    def _poll_results(self):
        try:
            while True:
                kind, ok, result, channel = self.results.get_nowait()
                if kind == "remote":
                    if ok:
                        self.remote_lbl.config(text="Stopped" if result == "stop" else f"Driving: {result}",
                                               foreground=MUTED)
                    else:
                        self.remote_lbl.config(text=f"Remote failed: {result}"[:90], foreground=BAD)
                    continue
                self.busy = not self.tasks.empty()
                if kind == "status":
                    self._show_status(ok, result, channel)
                    if ok and result.get("state") == 2 and self.nb.select() == str(self.map_tab):
                        self.load_map()  # live update while cleaning
                elif kind == "map":
                    self._show_map(ok, result)
                else:
                    if ok:
                        self.status_lbl.config(text=f"{kind} ✓  via {channel}")
                    else:
                        messagebox.showerror("Robot Vacuum", f"{kind} failed:\n{result}")
                    self.refresh(delay=1500)
        except queue.Empty:
            pass
        self.after(150, self._poll_results)

    # ------------------------------------------------------------------ actions
    def refresh(self, delay=0):
        if getattr(self, "_refresh_job", None):
            self.after_cancel(self._refresh_job)
        self._refresh_job = self.after(delay, self._do_refresh)

    def _do_refresh(self):
        if not self.busy:
            self._submit("status", lambda v: v.status())
        self._refresh_job = self.after(REFRESH_MS, self._do_refresh)

    def do_action(self, action):
        names = {"start": "Start", "stop": "Pause", "home": "Dock", "find": "Find"}
        self.status_lbl.config(text=f"Sending {names.get(action, action)}…")
        self._submit(names.get(action, action), lambda v: v.action(action))

    def do_set(self, prop, mapping, label):
        value = next(k for k, v in mapping.items() if v == label)
        self.status_lbl.config(text=f"Setting {label}…")
        self._submit(f"Set {label}", lambda v: v.set(prop, value))

    def confirm_reset(self, action, label):
        if messagebox.askyesno("Reset wear counter",
                               f"Reset the {label.lower()} counter to 100%?\n\nOnly do this after replacing or "
                               f"cleaning the {label.lower()}."):
            self.status_lbl.config(text=f"Resetting {label.lower()}…")
            self._submit(f"Reset {label.lower()}", lambda v: v.action(action))

    # ------------------------------------------------------------------ rendering
    def _show_status(self, ok, s, channel):
        stamp = time.strftime("%H:%M:%S")
        if not ok:
            self.state_lbl.config(text="Offline")
            self.error_lbl.config(text=str(s)[:160], foreground=BAD)
            self.status_lbl.config(text=f"● Not connected · {stamp}")
            return

        state = s.get("state")
        self.state_lbl.config(text=STATE.get(state, f"State {state}"),
                              foreground=BAD if state == 4 else TEXT)
        err = s.get("error_code")
        self.error_lbl.config(text="No errors" if not err else f"Error code {err}",
                              foreground=MUTED if not err else BAD)

        batt = s.get("battery") or 0
        self.batt_lbl.config(text=f"{batt}%")
        self.batt_bar.config(value=batt, style=self._bar_style(batt, 20, 40))
        self.charge_lbl.config(text=CHARGE.get(s.get("charge_state"), "–"))
        self.mode_lbl.config(text=MODE.get(s.get("operating_mode"), "–"))
        self.mop_lbl.config(text=MOP.get(s.get("mop_state"), "–"))

        if self.focus_get() not in (self.fan_box, self.water_box):
            self.fan_var.set(FAN.get(s.get("fan_speed"), ""))
            self.water_var.set(WATER.get(s.get("water_level"), ""))

        # The vacuum reports area in 0.01 m² units (312 = 3.12 m²) and time in minutes.
        self.last_lbl.config(text=f"{(s.get('clean_area') or 0) / 100:.1f} m² · {s.get('clean_time') or 0} min")
        self.total_lbl.config(text=f"{s.get('total_clean_count') or 0} cleans · "
                                   f"{(s.get('total_clean_area') or 0) / 100:.1f} m² · "
                                   f"{s.get('total_clean_time') or 0} min")

        for key in ("filter", "main_brush", "side_brush"):
            level = s.get(f"{key}_life_level")
            minutes = s.get(f"{key}_time_left")
            bar, pct = self.wear[key]
            bar.config(value=level or 0, style=self._bar_style(level or 0, 10, 30))
            hours = f" · {round(minutes / 60)} h" if minutes is not None else ""
            pct.config(text=f"{level}%{hours}" if level is not None else "–")

        dot = "🟢" if channel == "Local" else "🟡"
        self.status_lbl.config(text=f"{dot} Connected via {channel} · updated {stamp}")

    @staticmethod
    def _bar_style(value, bad, warn):
        if value <= bad:
            return "Bad.Horizontal.TProgressbar"
        if value <= warn:
            return "Warn.Horizontal.TProgressbar"
        return "Ok.Horizontal.TProgressbar"


if __name__ == "__main__":
    VacuumApp().mainloop()
