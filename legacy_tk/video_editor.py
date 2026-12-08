import io
import hashlib
from array import array
import json
import math
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
from uuid import uuid4
from PIL import Image, ImageTk
from core.editor_icons import toolbar_icon
from core.montage_shortcuts import (
    SHORTCUT_DEFAULTS, SHORTCUT_GROUPS, SHORTCUT_LABELS, load_shortcuts, shortcut_from_event, shortcut_label,
)
from core.timeline_model import (
    Clip, EditError, ENCODERS, EXPORT_PRESETS, Project, clip_art, export_range, preview_size, render_args,
    slice_clip,
)
from legacy_tk.ui_theme import COLORS

try:
    import av
except ImportError:
    av = None


TRACK_TOP = 32
TRACK_HEIGHT = 48
CLIP_HEIGHT = 42


class DarkDialog(simpledialog.Dialog):
    def __init__(self, parent, title, editor):
        tk.Toplevel.__init__(self, parent)
        self.withdraw()
        self.parent, self.result = parent, None
        self.title(title)
        self.configure(bg=ttk.Style(self).lookup("TFrame", "background"))
        self.transient(parent)
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        self.initial_focus = self.body(body) or self
        buttons = ttk.Frame(self, padding=(12, 0, 12, 12))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Отмена", command=self.cancel).pack(side="right")
        ttk.Button(buttons, text="Экспорт", command=self.ok,
                   style="Montage.Export.TButton").pack(side="right", padx=8)
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.update_idletasks()
        self.geometry(f"+{parent.winfo_rootx()+40}+{parent.winfo_rooty()+40}")
        self.deiconify()
        if editor.dark_titlebar:
            editor.dark_titlebar(self)
        if not self.winfo_viewable():
            self.wait_visibility()
        self.grab_set()
        self.initial_focus.focus_set()
        self.wait_window()


class ExportDialog(DarkDialog):
    def __init__(self, editor):
        self.editor = editor
        self.duration = editor.duration()
        super().__init__(editor.winfo_toplevel(), "Экспорт", editor)

    def body(self, frame):
        saved = self.editor.settings.get("montage_export", {})
        definitions = [
            ("profile", "Пресет", "Свой", ("Свой", *EXPORT_PRESETS)),
            ("format", "Формат", "MP4", ("MP4", "MP3", "WAV", "GIF")),
            ("size", "Размер", self.editor.size.get(), ("854x480", "1280x720", "1920x1080", "1080x1920")),
            ("fps", "Кадров/с", self.editor.fps.get(), ("24", "25", "30", "60")),
            ("encoder", "Кодировщик", "ПО · H.264", tuple(ENCODERS)),
            ("mode", "Качество / битрейт", "CRF", ("CRF", "Битрейт")),
            ("quality", "CRF / CQ / QP", "20", None),
            ("bitrate", "Видео, кбит/с", "6000", None),
            ("preset", "Скорость кодирования", "medium", ("fast", "medium", "slow")),
            ("audio_rate", "Аудио, кбит/с", "192", ("96", "128", "160", "192", "256", "320")),
            ("in", "In, с", f"{self.editor.edit_range()[0]:.6f}", None),
            ("out", "Out, с", f"{self.editor.edit_range()[1]:.6f}", None),
        ]
        self.fields, self.widgets = {}, {}
        advanced = []
        toggle = ttk.Label(frame, text="Дополнительно", foreground=COLORS["link"], cursor="hand2", takefocus=True)
        toggle.grid(row=4, column=0, columnspan=3, sticky="w", pady=6)
        def reveal(_event):
            expanded = not advanced[0].winfo_manager()
            for item in advanced:
                item.grid() if expanded else item.grid_remove()
            toggle.configure(text="Скрыть дополнительные настройки" if expanded else "Дополнительно")
            return "break"
        toggle.bind("<Button-1>", reveal)
        toggle.bind("<space>", reveal)
        self.estimate = ttk.Label(frame)
        self.estimate.grid(row=14, column=0, columnspan=3, sticky="w")
        for index, (key, label, default, choices) in enumerate(definitions):
            parent = frame
            extra = 2 <= index < 10
            row = {"in": 2, "out": 3}.get(key, index+3 if extra else index)
            caption = ttk.Label(parent, text=label)
            caption.grid(row=row, column=0, sticky="w", padx=5, pady=3)
            value = default if key in ("in", "out", "profile") else str(saved.get(key, default))
            if choices and value not in choices:
                value = default
            variable = tk.StringVar(frame, value=value)
            widget = (ttk.Combobox(parent, values=choices, textvariable=variable, state="readonly")
                      if choices else ttk.Entry(parent, textvariable=variable))
            widget.grid(row=row, column=1, sticky="ew", padx=5)
            self.fields[key], self.widgets[key] = variable, widget
            if extra:
                for item in (caption, widget):
                    item.grid_remove()
                    advanced.append(item)
            if key in ("in", "out"):
                cursor = ttk.Button(frame, image=self.editor.icon_image("seek"), width=0,
                                    style="Montage.Compact.TButton",
                                    command=lambda v=variable: v.set(f"{self.editor.cursor:.6f}"))
                cursor.grid(row=row, column=2)
                ToolTip(cursor, "С курсора")
        self.widgets["profile"].bind("<<ComboboxSelected>>", self.apply_profile)
        for key in ("format", "mode"):
            self.widgets[key].bind("<<ComboboxSelected>>", self.update_fields)
        self.update_fields()
        for value in self.fields.values():
            value.trace_add("write", self.update_estimate)
        self.update_estimate()
        return self.widgets["profile"]

    def update_estimate(self, *_):
        try:
            f = {key: value.get() for key, value in self.fields.items()}
            seconds = float(f["out"].replace(",", "."))-float(f["in"].replace(",", "."))
            bitrate = {"WAV":1536, "MP3":int(f["audio_rate"])}.get(f["format"])
            if f["format"] == "MP4" and f["mode"] == "Битрейт":
                bitrate = int(f["bitrate"])+int(f["audio_rate"])
            text = f"Примерно {seconds*bitrate/8000:.2f} МБ" if bitrate and seconds > 0 else (
                "Размер зависит от содержимого кадров.")
        except ValueError:
            text = ""
        self.estimate.configure(text=text)

    def apply_profile(self, _event):
        profile = EXPORT_PRESETS.get(self.fields["profile"].get())
        if profile:
            self.fields["format"].set("MP4")
            for key, value in zip(("size", "fps", "mode", "quality", "bitrate", "preset", "audio_rate"), profile):
                self.fields[key].set(value)
        self.update_fields()

    def update_fields(self, _event=None):
        format = self.fields["format"].get()
        video = format == "MP4"
        for key in ("size", "fps", "encoder", "mode", "preset", "audio_rate"):
            enabled = (format in ("MP4", "MP3") if key == "audio_rate" else
                       format in ("MP4", "GIF") if key in ("size", "fps") else video)
            self.widgets[key].configure(state="readonly" if enabled else "disabled")
        for key in ("quality", "bitrate"):
            active = (key == "quality") == (self.fields["mode"].get() == "CRF")
            self.widgets[key].configure(state="normal" if video and active else "disabled")

    def validate(self):
        values = {key: var.get() for key, var in self.fields.items()}
        try:
            start, end = (float(values[key].replace(",", ".")) for key in ("in", "out"))
            if not (0 <= start < end <= self.duration+0.000001):
                raise ValueError
            if values["format"] == "MP4" and end-start < 1/int(values["fps"])-0.000001:
                raise ValueError
            key = "quality" if values["mode"] == "CRF" else "bitrate"
            if values["format"] == "MP4":
                number = int(values[key])
                lo, hi = (1, 51) if key == "quality" else (100, 100000)
                if not lo <= number <= hi:
                    raise ValueError
                values[key] = number
            values.update({"in": start, "out": min(end, self.duration)})
        except ValueError:
            messagebox.showwarning("Экспорт", "Проверь диапазон (для MP4 минимум один кадр), "
                                   "качество 1–51 и битрейт 100–100 000 кбит/с.", parent=self)
            return False
        self.result = values
        return True


class ToolTip:
    def __init__(self, widget, text):
        self.widget, self.text = widget, text
        self.window = self.job = None
        widget.bind("<Enter>", self.schedule, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<Destroy>", "<Unmap>"):
            widget.bind(event, self.hide, add="+")

    def schedule(self, _event):
        self.hide()
        if not self.text:
            return
        self.job = self.widget.after(550, self.show)

    def show(self):
        self.job = None
        self.window = window = tk.Toplevel(self.widget)
        window.wm_overrideredirect(True)
        window.wm_geometry(f"+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty()+self.widget.winfo_height()+5}")
        ttk.Label(window, text=self.text, padding=(8, 5), relief="solid").pack()

    def hide(self, _event=None):
        if self.job is not None:
            self.widget.after_cancel(self.job)
            self.job = None
        if self.window is not None:
            if self.window.winfo_exists():
                self.window.destroy()
            self.window = None


class ShortcutDialog(tk.Toplevel):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.draft = editor.shortcuts.copy()
        self.title("Быстрые клавиши монтажа")
        self.transient(editor.winfo_toplevel())
        self.configure(bg=COLORS["window"])
        self.geometry("650x560")
        self.minsize(580, 420)
        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Быстрые клавиши", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        search_row = ttk.Frame(body)
        search_row.pack(fill="x", pady=(10, 8))
        ttk.Label(search_row, text="Поиск").pack(side="left", padx=(0, 8))
        self.query = tk.StringVar(self)
        search = ttk.Entry(search_row, textvariable=self.query)
        search.pack(side="left", fill="x", expand=True)
        table = ttk.Frame(body)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=("main", "alternate"), selectmode="browse", height=7)
        self.tree.heading("#0", text="Команда", anchor="w")
        self.tree.column("#0", width=290, minwidth=230)
        for column, label in (("main", "Основная"), ("alternate", "Дополнительная")):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=128, minwidth=118, stretch=False, anchor="center")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        edit = ttk.Frame(body)
        edit.pack(fill="x", pady=(10, 4))
        self.edit_buttons = []
        for index, label in enumerate(("Основная…", "Дополнительная…")):
            button = ttk.Button(edit, text=label, command=lambda slot=index: self.capture(slot))
            button.pack(side="left", padx=(0, 6))
            self.edit_buttons.append(button)
        reset = ttk.Button(edit, text="Сбросить команду", command=self.reset_command)
        reset.pack(side="left")
        self.edit_buttons.append(reset)
        ttk.Label(body, text="Двойной щелчок по сочетанию открывает запись.",
                  foreground=COLORS["hint"]).pack(anchor="w")
        ttk.Label(body, text="Alt + перетаскивание копирует клип.",
                  foreground=COLORS["hint"]).pack(anchor="w", pady=(2, 8))
        self.status = ttk.Label(body, wraplength=530, foreground=COLORS["warning"])
        self.status.pack(fill="x")
        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(10, 0), side="bottom")
        ttk.Button(footer, text="Сбросить все", command=self.reset_all).pack(side="left")
        ttk.Button(footer, text="Применить", command=self.apply).pack(side="right")
        ttk.Button(footer, text="Отмена", command=self.destroy).pack(side="right", padx=8)
        self.tree.bind("<<TreeviewSelect>>", self.update_buttons)
        self.tree.bind("<Double-Button-1>", self.double_click)
        self.bind("<Escape>", lambda _: self.destroy())
        self.query.trace_add("write", lambda *_: self.refresh())
        self.refresh()
        self.wait_visibility()
        self.grab_set()
        search.focus_set()
        if editor.dark_titlebar:
            editor.dark_titlebar(self)

    def selected(self):
        return next((name for name in self.tree.selection() if name in self.draft), None)

    def refresh(self):
        selected = self.selected()
        self.tree.delete(*self.tree.get_children())
        query = self.query.get().strip().casefold()
        for group, rows in SHORTCUT_GROUPS:
            matches = []
            for name, label, _ in rows:
                values = tuple(map(shortcut_label, self.draft[name]))
                if query in " ".join((group, label, *values)).casefold():
                    matches.append((name, label, values))
            if matches:
                parent = self.tree.insert("", "end", text=group, open=True)
                for name, label, values in matches:
                    self.tree.insert(parent, "end", iid=name, text=label, values=values)
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self.tree.see(selected)
        self.update_buttons()

    def update_buttons(self, _event=None):
        for button in self.edit_buttons:
            button.state(["!disabled"] if self.selected() else ["disabled"])

    def double_click(self, event):
        name = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if name in self.draft and column in ("#1", "#2"):
            self.tree.selection_set(name)
            self.capture(int(column[1:]) - 1)
            return "break"

    def assign(self, name, pair):
        other = {key: command for command, keys in self.draft.items()
                 if command != name for key in keys if key}
        for chord in filter(None, pair):
            if chord in other:
                return f"«{shortcut_label(chord)}» уже используется командой «{SHORTCUT_LABELS[other[chord]]}»."
        self.draft[name] = pair
        self.status.configure(text="")
        self.refresh()
        return ""

    def capture(self, slot):
        name = self.selected()
        if not name:
            return
        window = tk.Toplevel(self)
        window.title("Назначить сочетание")
        window.transient(self)
        window.configure(bg=COLORS["window"])
        body = ttk.Frame(window, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=SHORTCUT_LABELS[name], font=("Segoe UI", 12, "bold")).pack(anchor="w")
        prompt = ttk.Label(body, text="Нажмите клавишу или сочетание с Ctrl и Shift.",
                           wraplength=365, width=48)
        prompt.pack(anchor="w", pady=(6, 12))

        def finish():
            window.destroy()
            self.grab_set()
            self.tree.focus_set()

        def choose(chord):
            pair = list(self.draft[name])
            if chord and chord == pair[1 - slot]:
                pair[1 - slot] = ""
            pair[slot] = chord
            conflict = self.assign(name, tuple(pair))
            if conflict:
                prompt.configure(text=conflict, foreground=COLORS["warning"])
            else:
                finish()

        def record(event):
            if event.keysym in ("Tab", "ISO_Left_Tab", "Return"):
                return
            if event.keysym == "Escape":
                finish()
            else:
                chord = shortcut_from_event(event)
                if chord:
                    choose(chord)
            return "break"

        actions = ttk.Frame(body)
        actions.pack(fill="x")
        ttk.Button(actions, text="Снять назначение", command=lambda: choose("")).pack(side="left")
        ttk.Button(actions, text="Отмена", command=finish).pack(side="right")
        window.bind("<KeyPress>", record)
        window.protocol("WM_DELETE_WINDOW", finish)
        window.wait_visibility()
        window.grab_set()
        prompt.focus_set()

    def reset_command(self):
        name = self.selected()
        if name:
            self.status.configure(text=self.assign(name, SHORTCUT_DEFAULTS[name]))

    def reset_all(self):
        if messagebox.askyesno("Сбросить сочетания", "Восстановить исходные сочетания всех команд?", parent=self):
            self.draft = SHORTCUT_DEFAULTS.copy()
            self.status.configure(text="")
            self.refresh()

    def apply(self):
        if self.editor.apply_shortcuts(self.draft):
            self.destroy()
        else:
            self.status.configure(text="Не удалось сохранить сочетания. Повторите попытку.")


class Editor(ttk.Frame):
    win_size = (1280, 820)
    min_size = (900, 650)

    def __init__(self, root, back, ensure, find, probe, settings=None, save_settings=None, dark_titlebar=None):
        super().__init__(root, padding=8)
        self.ensure, self.find, self.probe = ensure, find, probe
        self.settings = settings if settings is not None else {}
        self.save_settings = save_settings
        self.dark_titlebar = dark_titlebar
        self.export_task = None
        self.export_queue = []
        self.proxy_paths = {}
        self.proxy_jobs = set()
        self.status_job = None
        self.toolbar_images = {}
        self.export_lock = threading.Lock()
        self.bind("<Destroy>", self.destroy_editor, add="+")
        self.project = Project()
        self.selected = None
        self.cursor = 0
        self.results = queue.Queue()
        self.playback = None
        self.monitor_drag = None
        self.frame_results = queue.Queue()
        self.frame_cache = OrderedDict()
        self.ffmpeg_check = {}
        self.frame_key = None
        self.frame_busy = False
        self.frame_job = None
        self.drag = None
        self.clipboard = []
        self.source_ranges = {}
        self.layout_settings = self.settings.get("montage_layout", {})
        self.track_height = 64 if self.layout_settings.get("tracks") == 64 else TRACK_HEIGHT
        self.ripple = tk.BooleanVar(value=False)
        self.crossfade = tk.BooleanVar(value=False)
        self.edit_mode = tk.StringVar(value="overlay")
        self.reverse_job = None
        self.alt_copy = False
        self.marked = set()
        self.box_start = None
        self.zoom = 1.0
        self.ratio = 1.0
        self.snap = tk.BooleanVar(value=True)
        self.art_pool = ThreadPoolExecutor(max_workers=2)
        self.art = OrderedDict()
        self.hover_clip = None
        self.snap_line = None
        self.visible_art = []
        self.art_pending = {}
        self.art_job = None
        self.decode_pool = ThreadPoolExecutor(max_workers=1)
        self.decode_source = None
        self.draw_job = None
        self.dirty = False
        self.autosave_owned = False
        self.base_title = root.title()
        root.protocol("WM_DELETE_WINDOW", self.close_window)
        self.scrubbing = False
        self.project_path = None
        self.autosave_path = Path(os.environ.get("APPDATA") or Path.home()) / "Converter" / "montage-autosave.json"
        self.log_dir = self.autosave_path.parent / "logs"
        top = self.row()
        self.exit_button = self.button(top, "← Меню", back)
        self.size = tk.StringVar(value="1280x720")
        self.fps = tk.StringVar(value="30")
        last_export = self.settings.get("montage_export", {})
        self.size.set(last_export.get("size", self.size.get()))
        self.fps.set(last_export.get("fps", self.fps.get()))
        self.format_button = self.menu_button(top, "", [])
        format_menu = tk.Menu(self.format_button, tearoff=False)
        self.format_button.configure(menu=format_menu)
        for label, variable, values in (
                ("Размер", self.size, ("1280x720", "1920x1080", "1080x1920", "854x480")),
                ("Кадров/с", self.fps, ("24", "25", "30", "60"))):
            submenu = tk.Menu(format_menu, tearoff=False)
            for value in values:
                submenu.add_radiobutton(label=value.replace("x", "×"), variable=variable, value=value)
            format_menu.add_cascade(label=label, menu=submenu)
        self.update_format()
        style = ttk.Style(self)
        style.configure("Montage.Compact.TButton", padding=(6, 4))
        style.configure("Montage.Export.TButton", background=COLORS["accent"], foreground=COLORS["accent_ink"],
                        bordercolor=COLORS["accent"], lightcolor=COLORS["accent"], darkcolor=COLORS["accent"],
                        padding=(12, 5))
        style.map("Montage.Export.TButton",
                  background=[("disabled", COLORS["disabled"]), ("pressed", COLORS["disabled_text"]), ("active", COLORS["accent_pressed"])],
                  foreground=[("disabled", COLORS["accent_hover"])])
        self.export_btn = self.button(top, "Экспорт…", self.export, style="Montage.Export.TButton")
        ttk.Separator(top, orient="vertical").pack(side="left", fill="y", padx=6)
        self.button(top, "Клавиши…", self.open_shortcut_settings)
        self.button(top, "", self.undo, "Отменить", icon="undo")
        self.button(top, "", self.redo, "Повторить", icon="redo")
        self.menu_button(top, "Проект ▾", [
            ("Открыть проект…", self.open_project),
            ("Недавние проекты…", self.open_recent),
            ("Собрать проект в папку…", self.collect_project),
            ("Сохранить", self.save_project),
            ("Сохранить как…", lambda: self.save_project(True)),
        ])
        self.panes = ttk.Panedwindow(self, orient="vertical")
        self.panes.pack(fill="both", expand=True, pady=(4, 0))
        upper = ttk.Frame(self.panes)
        self.panes.add(upper, weight=3)
        self.upper_panes = ttk.Panedwindow(upper, orient="horizontal")
        self.upper_panes.pack(fill="both", expand=True)
        self.inspector = ttk.Frame(self.upper_panes, width=320, padding=(8, 0, 0, 0))
        self.inspector.pack_propagate(False)
        self.inspector_hint = ttk.Label(self.inspector, text="Выбери клип")
        self.inspector_hint.pack(anchor="nw", pady=8)
        self.inspector_key = None
        monitor_panel = ttk.Frame(self.upper_panes)
        self.upper_panes.add(monitor_panel, weight=1)
        self.upper_panes.add(self.inspector, weight=0)
        controls = ttk.Frame(monitor_panel, padding=(0, 4))
        controls.pack(side="bottom", fill="x")
        self.button(controls, "", lambda: self.set_cursor(0), "В начало", icon="first")
        self.button(controls, "", lambda: self.step(-1), "Предыдущий кадр", icon="previous")
        self.preview_btn = self.button(controls, "", self.preview, "Воспроизвести / пауза", icon="play")
        self.button(controls, "", lambda: self.step(1), "Следующий кадр", icon="next")
        self.button(controls, "", lambda: self.set_cursor(self.duration()), "В конец", icon="last")
        self.play_time = ttk.Label(controls, text="00:00:00 / 00:00:00", width=22, font=("Consolas", 10))
        self.play_time.pack(side="left", padx=8)
        self.button(controls, "Вписать таймлайн", self.fit_timeline)
        self.loop = tk.BooleanVar(value=False)
        loop_button = ttk.Checkbutton(controls, image=self.icon_image("loop"), variable=self.loop,
                                     style="Montage.Snap.Toolbutton")
        loop_button.pack(side="right", padx=4)
        ToolTip(loop_button, "Циклическое воспроизведение")
        self.monitor_volume = tk.IntVar(value=100)
        self.volume_button = self.menu_button(controls, "Звук 100%", [
            (f"{level}%", lambda v=level: self.set_monitor_volume(v)) for level in (0, 25, 50, 75, 100)
        ])
        self.level_meter = ttk.Progressbar(controls, maximum=100, length=64)
        ttk.Style(self).configure("Montage.Horizontal.TProgressbar", thickness=4)
        self.level_meter.configure(style="Montage.Horizontal.TProgressbar")
        ToolTip(self.level_meter, "Пиковый уровень звука")
        self.monitor = tk.Canvas(monitor_panel, height=390, bg=COLORS["monitor"], highlightthickness=0)
        self.monitor.pack(fill="both", expand=True)
        self.monitor.bind("<Configure>", lambda _: self.paint_frame())
        self.monitor.bind("<Button-1>", self.monitor_press)
        self.monitor.bind("<Double-Button-1>", self.edit_monitor_title)
        self.monitor.bind("<B1-Motion>", self.monitor_move)
        self.monitor.bind("<ButtonRelease-1>", self.monitor_release)
        self.monitor.bind("<MouseWheel>", self.monitor_scale)
        self.bind("<Unmap>", lambda _: self.stop_playback(), add="+")
        self.frame_image = None
        lower = ttk.Frame(self.panes)
        self.panes.add(lower, weight=2)
        for pane in (self.panes, self.upper_panes):
            pane.bind("<ButtonRelease-1>", lambda _: self.after_idle(self.save_layout), add="+")
        self.bind("<Map>", self.restore_layout, add="+")
        files = ttk.Frame(lower, width=220)
        files.pack(side="left", fill="y", padx=(0, 10))
        files.pack_propagate(False)
        ttk.Label(files, text="Файлы проекта").pack(anchor="w")
        file_tools = self.row(files)
        self.button(file_tools, "", self.import_files, "Добавить файлы…", icon="add")
        self.button(file_tools, "", self.remove_media, "Убрать файл из проекта", icon="delete")
        self.button(file_tools, "", self.relink_media, "Перепривязать исходный файл…", icon="relink")
        self.button(file_tools, "Прокси", self.make_proxies, "Создать лёгкую копию для предпросмотра")
        self.bin = ttk.Treeview(files, columns=("duration",), selectmode="extended",
                                height=5, style="Montage.Media.Treeview")
        ttk.Style(self).configure("Montage.Media.Treeview", rowheight=32)
        self.bin.heading("#0", text="Файл")
        self.bin.heading("duration", text="Время")
        self.bin.column("#0", width=159, minwidth=65)
        self.bin.column("duration", width=53, minwidth=45, stretch=False)
        self.bin.tag_configure("missing", foreground=COLORS["missing_text"])
        self.bin_photos = {}
        self.bin_tip = ToolTip(self.bin, "")
        self.bin_hover = ""
        self.bin.bind("<Motion>", self.hover_media, add="+")
        self.bin.bind("<Leave>", lambda _: setattr(self, "bin_hover", ""), add="+")
        self.bin.pack(fill="both", expand=True, pady=4)
        self.bin_empty = ttk.Label(self.bin, text="Перетащи файлы сюда", anchor="center")
        self.bin_empty.place(relx=.5, rely=.5, anchor="center")
        self.bin.bind("<Double-Button-1>", self.source_dialog)
        self.bin.bind("<ButtonPress-1>", self.bin_press, add="+")
        self.bin.bind("<B1-Motion>", self.bin_motion, add="+")
        self.bin.bind("<ButtonRelease-1>", self.bin_drop, add="+")
        if hasattr(self.bin, "drop_target_register"):
            from tkinterdnd2 import DND_FILES
            for target in (self.bin, self.bin_empty, self.monitor):
                target.drop_target_register(DND_FILES)
                target.dnd_bind("<<Drop>>", self.drop_files)
        timeline = ttk.Frame(lower)
        timeline.pack(side="left", fill="both", expand=True)
        add = self.row(timeline)
        add_button = self.menu_button(add, "+ На таймлайн ▾", [])
        add_menu = tk.Menu(add_button, tearoff=False, postcommand=lambda: self.build_add_menu(add_menu))
        add_button.configure(menu=add_menu)
        area = self.row(timeline)
        area.pack_configure(expand=True, fill="both")
        self.canvas = tk.Canvas(area, bg=COLORS["timeline"], highlightthickness=0, height=150)
        self.track_headers = tk.Canvas(area, width=106, bg=COLORS["track_header"], highlightthickness=0)
        self.track_headers.bind("<Button-1>", self.click_track_flag)
        scroll = ttk.Scrollbar(area, command=self.canvas.yview)
        scroll.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=lambda first, last: (scroll.set(first, last), self.track_headers.yview_moveto(first)))
        horizontal = ttk.Scrollbar(area, orient="horizontal", command=self.scroll_horizontal)
        horizontal.pack(side="bottom", fill="x")
        self.canvas.configure(xscrollcommand=horizontal.set)
        self.track_headers.pack(side="left", fill="y")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<Button-3>", self.clip_menu)
        self.canvas.bind("<B1-Motion>", self.motion)
        self.canvas.bind("<ButtonRelease-1>", self.release_clip)
        self.canvas.bind("<Control-MouseWheel>", self.zoom_at)
        self.canvas.bind("<Shift-MouseWheel>", self.scroll_timeline)
        for widget in (self.canvas, self.track_headers):
            widget.bind("<MouseWheel>", self.scroll_tracks)
        self.canvas.bind("<Motion>", self.hover_timeline)
        self.canvas.bind("<Leave>", self.clear_timeline_hover)
        bar = self.row(timeline)
        self.time = tk.StringVar(value="00:00:00")
        self.time_dirty = False
        time_entry = ttk.Entry(bar, width=11, textvariable=self.time, font=("Consolas", 10))
        time_entry.pack(side="left", padx=(0, 5))
        self.time.trace_add("write", self.mark_time_dirty)
        time_entry.bind("<Return>", self.commit_time)
        time_entry.bind("<FocusOut>", self.commit_time)
        ToolTip(time_entry, "Таймкод · минуты:секунды:кадр")
        self.button(bar, "", self.split, "Разрезать клип", icon="cut")
        self.button(bar, "", self.remove, "Удалить клип · Delete", icon="delete")
        self.button(bar, "", self.edit_effects, "Эффекты выбранного клипа", icon="effects")
        self.button(bar, "", self.add_title, "Добавить титр", icon="title")
        snap_button = ttk.Checkbutton(bar, image=self.icon_image("snap"), variable=self.snap,
                                      style="Montage.Snap.Toolbutton")
        ttk.Style(self).map("Montage.Snap.Toolbutton",
                            background=[("selected", COLORS["toggle"])])
        snap_button.pack(side="left", padx=3)
        ToolTip(snap_button, "Привязка · N")
        self.menu_button(bar, "⋯", [
            ("Разрезать все", lambda: self.split(all_tracks=True)),
            ("Разгруппировать", self.ungroup),
            ("Удалить со сдвигом", lambda: self.remove(ripple=True)),
            ("Удалить пустое место", self.close_gap),
            ("Маркер · M", self.toggle_marker),
            ("Отметить In · I", lambda: self.set_edit_point("in")),
            ("Отметить Out · O", lambda: self.set_edit_point("out")),
            ("Сбросить In/Out", self.clear_edit_points),
            ("Импорт субтитров SRT…", self.import_srt),
            ("Автосубтитры Whisper…", self.auto_subtitles),
        ])
        self.menu_button(add, "Монтаж ▾", [
            ("Наложение", lambda: self.set_edit_mode("overlay")),
            ("Вставка", lambda: self.set_edit_mode("insert")),
            ("Перезапись", lambda: self.set_edit_mode("overwrite")),
            ("Переключить ripple", lambda: self.toggle_edit_flag(self.ripple, "Ripple")),
            ("Автокроссфейд", lambda: self.toggle_edit_flag(self.crossfade, "Автокроссфейд")),
        ])
        self.menu_button(add, "Дорожки ▾", [
            ("+ Видео", lambda: self.add_track("V")),
            ("+ Звук", lambda: self.add_track("A")),
            ("Компактные / высокие", self.toggle_track_height),
        ])
        self.track_headers.bind("<Button-3>", self.track_menu)
        self.status = ttk.Label(self)
        self.bind("<Configure>", self.wrap_status, add="+")
        footer = ttk.Frame(self, height=32)
        footer.pack(fill="x", pady=(8, 0))
        footer.pack_propagate(False)
        self.status.configure(font=("Segoe UI", 10))
        self.status.pack(in_=footer, side="left", fill="x", expand=True)
        self.export_row = ttk.Frame(footer, width=248)
        self.footer = footer
        self.export_progress = ttk.Progressbar(self.export_row, maximum=100, mode="determinate")
        self.export_progress.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.cancel_btn = self.button(self.export_row, "Отмена", self.cancel_export)
        self.show_output = self.button(footer, "Показать в папке", self.reveal_output)
        self.show_output.pack_forget()
        self.size.trace_add("write", self.format_changed)
        self.fps.trace_add("write", self.format_changed)
        self.shortcut_actions = {
            "preview": self.preview, "reverse": self.reverse_preview,
            "stop": self.stop_playback, "forward": self.play_forward,
            "prev_frame": lambda: self.step(-1), "next_frame": lambda: self.step(1),
            "prev_second": lambda: self.step(-1, True), "next_second": lambda: self.step(1, True),
            "start": lambda: self.set_cursor(0), "end": lambda: self.set_cursor(self.duration()),
            "split": self.split, "remove": lambda: self.remove(ripple=self.ripple.get()),
            "trim_left": lambda: self.trim_at_cursor(True), "trim_right": lambda: self.trim_at_cursor(False),
            "copy": self.copy_clips, "paste": self.paste_clips, "duplicate": self.duplicate_clips,
            "undo": self.undo, "redo": self.redo, "snap": lambda: self.snap.set(not self.snap.get()),
            "marker": self.toggle_marker, "in": lambda: self.set_edit_point("in"),
            "out": lambda: self.set_edit_point("out"), "save": self.save_project,
            "settings": self.open_shortcut_settings,
        }
        self.set_shortcuts(load_shortcuts(self.settings.get("montage_shortcuts")))
        self.shortcut_tag = f"MontageKeys:{self}"
        self.bind_class(self.shortcut_tag, "<KeyPress>", self.dispatch_shortcut)
        self.shortcut_map_binding = root.bind("<Map>", self.enable_shortcuts, add="+")
        self.after_idle(self.offer_recovery)

    def row(self, parent=None):
        row = ttk.Frame(self if parent is None else parent)
        row.pack(fill="x", pady=3)
        return row

    def icon_image(self, name):
        if name not in self.toolbar_images:
            self.toolbar_images[name] = ImageTk.PhotoImage(toolbar_icon(name, COLORS["icon"]), master=self)
        return self.toolbar_images[name]

    def button(self, row, label, fn, tip=None, icon=None, style="TButton"):
        options = {"image": self.icon_image(icon), "width": 0} if icon else {}
        if icon and style == "TButton":
            style = "Montage.Compact.TButton"
        b = ttk.Button(row, text=label, command=fn, style=style, **options)
        b.pack(side="left", padx=2)
        if tip:
            ToolTip(b, tip)
        return b

    def menu_button(self, row, label, actions):
        if label == "⋯":
            button = self.button(row, "", lambda: menu.tk_popup(button.winfo_rootx(),
                                 button.winfo_rooty()+button.winfo_height()), "Другие команды", icon="more")
        else:
            button = ttk.Menubutton(row, text=label.removesuffix(" ▾"))
            button.pack(side="left", padx=2)
        menu = tk.Menu(button, tearoff=False)
        for text, action in actions:
            menu.add_command(label=text, command=action)
        if label != "⋯":
            button.configure(menu=menu)
        return button

    def wrap_status(self, event):
        if event.widget is self:
            self.status.configure(wraplength=max(100, event.width-24))

    def show_status(self, text, persistent=False):
        if self.status_job is not None:
            self.after_cancel(self.status_job)
            self.status_job = None
        self.status.configure(text=text)

        if not persistent:
            self.status_job = self.after(5000, self.hide_status)

    def hide_status(self):
        self.status_job = None
        self.status.configure(text="")

    def field(self, row, label, initial, on_edit=None):
        ttk.Label(row, text=label).pack(side="left", padx=(5, 1))
        v = tk.StringVar(value=initial)
        entry = ttk.Entry(row, width=6, textvariable=v)
        entry.pack(side="left")
        if on_edit:
            entry.bind("<Return>", lambda _: (on_edit(), "break")[1])
            entry.bind("<FocusOut>", lambda _: on_edit())
        return v

    def compatible_ffmpeg(self, notify=True):
        executable = self.find()
        if not executable:
            return False
        if executable not in self.ffmpeg_check:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                result = subprocess.run([executable, "-version"], capture_output=True, text=True,
                                        errors="replace", timeout=5, creationflags=flags, check=True)
                version = re.search(r"^ffmpeg version\s+n?(\d+)\.(\d+)", result.stdout)
                if version and tuple(map(int, version.groups())) < (4, 4):
                    error = f"Установлен FFmpeg {version[1]}.{version[2]}. Для монтажа нужен FFmpeg 4.4 или новее."
                else:
                    check = subprocess.run([executable, "-v", "error", "-f", "lavfi", "-i", "anullsrc",
                                            "-af", "amix=inputs=1:normalize=0,alimiter=latency=1",
                                            "-t", "0.01", "-f", "null", "-"], capture_output=True,
                                           timeout=5, creationflags=flags)
                    error = ("Сборка FFmpeg не поддерживает amix/normalize или alimiter/latency. "
                             "Установи актуальную полную сборку FFmpeg.") if check.returncode else ""
            except (OSError, subprocess.SubprocessError) as exc:
                error = f"Не удалось проверить FFmpeg: {exc}"
            self.ffmpeg_check[executable] = error
        error = self.ffmpeg_check[executable]
        if error:
            if notify:
                messagebox.showwarning("FFmpeg", error)
            else:
                self.show_status(error)
        return not error

    def log_file(self, operation):
        self.log_dir.mkdir(parents=True, exist_ok=True)
        return self.log_dir / f"{operation}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:8]}.log"

    def choice(self, row, options):
        v = tk.StringVar(value=options[0])
        ttk.Combobox(row, textvariable=v, values=options, state="readonly",
                     width=max(map(len, options))+1).pack(side="left", padx=4)
        return v

    def import_files(self):
        self.import_paths(filedialog.askopenfilenames(title="Файлы проекта"))

    def drop_files(self, event):
        self.import_paths(self.tk.splitlist(event.data))
        return "copy"

    def media_info(self, path):
        if Path(path).suffix.lower() in {".png", ".jpg", ".jpeg"}:
            with Image.open(path) as image:
                image.verify()
                width, height = image.size
            return {"dur": 5, "video": True, "audio": False, "still": True, "w": width, "h": height}
        return self.probe(path)

    def import_paths(self, paths):
        if not paths or not self.ensure() or not self.compatible_ffmpeg():
            return
        failed = []
        for path in paths:
            if path in self.project.media:
                continue
            try:
                info = self.media_info(path)
            except OSError:
                info = {}
            if info.get("dur", 0) <= 0 or not (info.get("video") or info.get("audio")):
                failed.append(os.path.basename(path))
                continue
            self.project.add_media(path, info)
            self.insert_media(path, info)
            self.bin.selection_add(path)
        if failed:
            messagebox.showwarning("Не удалось прочитать", "\n".join(failed))
        self.autosave()

    def bin_press(self, event):
        self.bin_origin = event.x_root, event.y_root
        self.bin.focus_set()
        item = self.bin.identify_row(event.y)
        if not event.state & 5 and item in self.bin.selection():
            return "break"

    def bin_motion(self, _event):
        if getattr(self, "bin_origin", None):
            return "break"

    def bin_drop(self, event):
        origin = getattr(self, "bin_origin", None)
        self.bin_origin = None
        if not origin or abs(origin[0]-event.x_root)+abs(origin[1]-event.y_root) < 8:
            return
        x = event.x_root-self.canvas.winfo_rootx()
        y = event.y_root-self.canvas.winfo_rooty()
        if 0 <= x < self.canvas.winfo_width() and 0 <= y < self.canvas.winfo_height():
            track = self.track_at(self.canvas.canvasy(y))
            lane = track[1] if track else 1
            start = max(0, (self.canvas.canvasx(x)-56)/self.ratio)
            self.add("VA", lane=lane, start=start)
            return "break"

    def hover_media(self, event):
        item = self.bin.identify_row(event.y)
        if item == self.bin_hover:
            return
        self.bin_hover = item
        self.bin_tip.hide()
        if item:
            info = self.project.media[item]
            kind = "Изображение" if info.get("still") else "Видео" if info.get("video") else "Аудио"
            self.bin_tip.text = f"{Path(item).name} · {kind}"
            self.bin_tip.schedule(event)

    def insert_media(self, path, info):
        missing = not Path(path).is_file()
        still = info.get("still")
        kind = "Фото" if still else "Видео" if info.get("video") else "Аудио"
        self.bin.insert("", "end", iid=path, text=Path(path).name,
                        values=(f"{info['dur']:.1f} с",), tags=("missing",) if missing else ())
        self.bin.item(path, image=self.icon_image("title" if still else "play" if kind == "Видео" else "effects"))
        self.bin_empty.place_forget()
        self.update_media_art(path)

    def update_media_art(self, path):
        if not Path(path).is_file() or path in self.bin_photos:
            return
        kind = "V" if self.project.media[path].get("video") else "A"
        image = self.get_art((path, kind, 0, .25 if kind == "V" else min(5, self.project.media[path]["dur"])))
        if image is not None:
            photo = ImageTk.PhotoImage(image.resize((38, 24)), master=self.bin)
            self.bin_photos[path] = photo
            self.bin.item(path, image=photo)

    def refresh_bin(self):
        self.bin.delete(*self.bin.get_children())
        self.bin_photos.clear()
        for path, info in self.project.media.items():
            self.insert_media(path, info)
        if not self.project.media:
            self.bin_empty.place(relx=.5, rely=.5, anchor="center")

    def remove_media(self):
        try:
            self.project.remove_media(set(self.bin.selection()))
        except EditError as error:
            return self.show_status(str(error))
        self.refresh_bin()
        self.autosave()

    def relink_media(self):
        selection = self.bin.selection()
        if len(selection) != 1:
            return self.show_status("Выбери один файл для перепривязки.")
        old = selection[0]
        path = filedialog.askopenfilename(title="Выбери исходный файл")
        if not path or path == old:
            return
        if path in self.project.media:
            return messagebox.showwarning("Перепривязка", "Этот файл уже добавлен в проект.")
        try:
            info = self.media_info(path)
        except OSError:
            info = {}
        try:
            self.project.relink_media(old, path, info)
        except EditError as error:
            return messagebox.showwarning("Перепривязка", str(error))
        self.refresh_bin()
        self.select(None)
        self.autosave()

    def make_proxies(self):
        if not self.ensure():
            return
        paths = [p for p in self.bin.selection()
                 if self.project.media[p].get("video") and not self.project.media[p].get("still") and Path(p).is_file()
                 and p not in self.proxy_jobs]
        if not paths:
            return self.show_status("Выбери видео для создания прокси.")
        ffmpeg = self.find()
        folder = self.autosave_path.parent/"proxies"
        results = queue.Queue()
        self.proxy_jobs.update(paths)
        self.show_status("Создание прокси…", persistent=True)
        def create():
            for path in paths:
                temporary = None
                try:
                    stat = Path(path).stat()
                    key = hashlib.sha256(f"{path}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()[:24]
                    folder.mkdir(parents=True, exist_ok=True)
                    target = folder/f"{key}.mp4"
                    if not target.is_file():
                        temporary = folder/f"{key}-{uuid4().hex}.mp4"
                        subprocess.run([ffmpeg, "-y", "-v", "error", "-i", path, "-map", "0:V:0", "-an",
                                        "-vf", "scale=960:540:force_original_aspect_ratio=decrease:force_divisible_by=2,fps=30",
                                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", str(temporary)],
                                       check=True, capture_output=True,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        temporary.replace(target)
                    results.put((path, str(target), None))
                except (OSError, subprocess.SubprocessError) as exc:
                    results.put((path, None, str(exc)))
                finally:
                    if temporary:
                        temporary.unlink(missing_ok=True)
        pending = set(paths)
        def check():
            while True:
                try:
                    path, target, error = results.get_nowait()
                except queue.Empty:
                    break
                pending.discard(path)
                self.proxy_jobs.discard(path)
                if target and path in self.project.media:
                    self.proxy_paths[path] = target
                if error:
                    self.show_status(f"Ошибка прокси: {error}")
            if pending:
                self.after(150, check)
            else:
                self.frame_key = None
                self.request_frame()
                self.show_status("Прокси готовы для предпросмотра.")
        threading.Thread(target=create, daemon=True).start()
        self.after(150, check)

    def preview_clip(self, clip):
        path = self.proxy_paths.get(clip.path)
        if clip.kind == "V" and path and not clip.crop and Path(path).is_file():
            return replace(clip, path=path)
        return clip

    def add(self, mode, lane=None, start=None):
        try:
            lane = 1 if lane is None else lane
            if lane < 1:
                raise ValueError
        except ValueError:
            return self.show_status("Введи номер дорожки от 1.")
        selection = self.bin.selection()
        if not selection:
            return self.show_status("Выбери один или несколько файлов проекта.")
        additions = self.run_edit(self.project.source_clips, selection, mode, lane, start, self.source_ranges)
        if additions:
            self.place_clips(additions)

    def source_dialog(self, event):
        path = self.bin.identify_row(event.y)
        if not path or not Path(path).is_file():
            return
        self.bin.selection_set(path)
        info = self.project.media[path]
        window = tk.Toplevel(self)
        window.title(Path(path).name)
        window.transient(self.winfo_toplevel())
        window.grab_set()
        first, last = self.source_ranges.get(path, (0, info["dur"]))
        row = self.row(window)
        fields = [self.field(row, name, f"{value:.3f}") for name, value in (("In, с", first), ("Out, с", last))]
        player = None

        def bounds():
            try:
                begin, end = (float(field.get().replace(",", ".")) for field in fields)
                if 0 <= begin < end <= info["dur"]+.001:
                    return begin, min(end, info["dur"])
            except ValueError:
                pass
            messagebox.showwarning("Диапазон", "Укажи In и Out в пределах исходника.", parent=window)

        def stop():
            if player is not None and player.poll() is None:
                player.terminate()

        def watch():
            nonlocal player
            selection = bounds()
            if selection is None:
                return
            executable = self.find()
            sibling = Path(executable).with_name("ffplay.exe") if executable else None
            ffplay = str(sibling) if sibling and sibling.is_file() else shutil.which("ffplay")
            if not ffplay:
                return messagebox.showwarning("Предпросмотр", "Не найден ffplay.", parent=window)
            stop()
            begin, end = selection
            try:
                player = subprocess.Popen([ffplay, "-autoexit", "-ss", str(begin), "-t", str(end-begin), path],
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as exc:
                messagebox.showerror("Предпросмотр", str(exc), parent=window)

        def insert():
            selection = bounds()
            if selection is not None:
                self.source_ranges[path] = selection
                self.add("VA", start=self.cursor)
                window.destroy()

        window.bind("<Destroy>", lambda event: stop() if event.widget is window else None)
        row = self.row(window)
        self.button(row, "Предпросмотр", watch)
        self.button(row, "Вставить у курсора", insert)

    def place_clips(self, additions, mode=None):
        placed = self.run_edit(self.project.place_clips, additions, mode or self.edit_mode.get(), self.ripple.get())
        if placed:
            self.select_placed(placed)

    def select_placed(self, placed):
        self.marked = set(placed)
        self.select(placed[-1], keep=True)
        self.finish_edit()


    def copy_clips(self):
        if self.marked:
            self.clipboard = [self.project.clips[i] for i in sorted(self.marked)]

    def paste_clips(self):
        if self.clipboard:
            if any(c.path not in self.project.media and not c.title for c in self.clipboard):
                return self.show_status("Исходники скопированных клипов отсутствуют в проекте.")
            self.place_clips(self.project.copied_at(self.clipboard, self.cursor))

    def duplicate_clips(self):
        selected = [self.project.clips[i] for i in sorted(self.marked)]
        if selected:
            self.place_clips(self.project.copied_at(selected, max(c.end for c in selected)), mode="overlay")

    def trim_at_cursor(self, left):
        if self.run_edit(self.project.trim_at_cursor, left, self.cursor, self.marked, self.ripple.get()):
            self.select(self.selected, keep=True)
            self.finish_edit()

    def clip_menu(self, event):
        index = next((int(tag[4:]) for tag in self.canvas.gettags("current")
                      if tag.startswith("clip")), None)
        if index is None:
            return
        self.select(index)
        menu = tk.Menu(self.canvas, tearoff=False)
        for label, action in (
                ("Разрезать по курсору", self.split), ("Удалить", self.remove),
                ("Удалить со сдвигом", lambda: self.remove(ripple=True)),
                ("Разгруппировать", self.ungroup), ("Эффекты", self.edit_effects),
                ("Отделить звук", self.detach_audio)):
            menu.add_command(label=label, command=action)
        transitions = tk.Menu(menu, tearoff=False)
        for label, mode in (("Нет", ""), ("Диссолв", "dissolve"), ("Слайд", "slide"), ("Через чёрный", "black")):
            transitions.add_command(label=label, command=lambda m=mode: self.change_effect("transition", m))
        menu.add_cascade(label="Переход из предыдущего клипа (внахлёст)", menu=transitions)
        menu.add_command(label="◆ Ключ в позиции курсора", command=self.add_timeline_key)
        menu.add_command(label="Удалить ключ в позиции курсора", command=lambda: self.add_timeline_key(True))
        menu.tk_popup(event.x_root, event.y_root)

    def detach_audio(self):
        if self.selected is None:
            return
        try:
            placed = self.project.detach_audio(self.selected)
        except EditError as error:
            return self.show_status(str(error))
        if placed:
            self.select_placed(placed)
        else:
            self.finish_edit()
            self.draw()

    def set_edit_mode(self, mode):
        self.edit_mode.set(mode)
        self.show_status({"overlay":"Наложение", "insert":"Вставка", "overwrite":"Перезапись"}[mode])

    def toggle_edit_flag(self, variable, label):
        variable.set(not variable.get())
        self.show_status(f"{label} · {'вкл.' if variable.get() else 'выкл.'}")
        self.draw()
        self.autosave()

    def edit_range(self):
        return self.project.edit_range()

    def set_edit_point(self, which):
        self.project.set_edit_point(which, self.cursor)
        self.draw()
        self.autosave()

    def clear_edit_points(self):
        self.project.clear_edit_points()
        self.draw()
        self.autosave()

    def toggle_marker(self):
        self.project.toggle_marker(self.cursor, int(self.fps.get()))
        self.draw()
        self.autosave()

    def select(self, index, keep=False):
        if not keep:
            self.marked = set() if index is None else set(self.project.members(index, self.project.clips))
        self.selected = index
        self.sync_inspector()
        self.draw()
        self.paint_frame()

    def draw(self):
        if self.draw_job is not None:
            self.after_cancel(self.draw_job)
            self.draw_job = None
        self.refresh_timecode()
        self.request_frame()
        cv = self.canvas
        cv.delete("all")
        self.track_headers.delete("all")
        self.visible_art.clear()
        width = max(100, cv.winfo_width()-68)*self.zoom
        end = max([1, self.cursor] + [c.end for c in self.project.clips])
        if self.drag:
            end, lanes = self.drag[5:7]
        else:
            lanes = []
            for kind in ("V", "A"):
                lanes.extend(self.project.lanes(kind))
        self.ratio = width/end
        self.lanes, self.visible_end = lanes, end
        rightmost = max((56+c.end*self.ratio for c in self.project.clips), default=0)
        extent = max(width+68, rightmost+12)
        rows = list(self.track_rows(lanes))
        bottom = max(cv.winfo_height(), sum(height for _, _, height in rows)+TRACK_TOP)
        cv.create_rectangle(0, 0, extent, TRACK_TOP, fill=COLORS["ruler"], outline="")
        self.track_headers.create_rectangle(0, 0, 106, bottom, fill=COLORS["track_even"], outline="")
        self.track_headers.create_text(10, 15, anchor="w", text="Дорожки", fill=COLORS["header_text"])
        fps = int(self.fps.get())
        raw = max(1, 86/self.ratio*fps)
        power = 10**math.floor(math.log10(raw))
        step = next(int(n*power) for n in (1, 2, 5, 10) if n*power >= raw)
        subdivision = next(n for n in (5, 4, 2, 1) if step % n == 0)
        minor = step//subdivision
        for frame in range(0, int(end*fps)+1, minor):
            x = 56+frame/fps*self.ratio
            major = frame % step == 0
            cv.create_line(x, TRACK_TOP-(10 if major else 5), x, TRACK_TOP,
                           fill=COLORS["tick"] if major else COLORS["tick_minor"])
            if major:
                seconds, subframe = divmod(frame, fps)
                minutes, seconds = divmod(seconds, 60)
                cv.create_text(x+4, 12, text=f"{minutes:02}:{seconds:02}:{subframe:02}",
                               fill=COLORS["icon"], anchor="w", font=("Consolas", 10), tags="ruler_label")
        enabled = self.project.audible_tracks()
        missing = {c.path for c in self.project.clips if not c.title and not os.path.isfile(c.path)}
        for row, (track_id, top, height) in enumerate(rows):
            kind, lane = track_id
            y = top+3
            shade = COLORS["track_even"] if row % 2 == 0 else COLORS["track_odd"]
            for canvas, end_x in ((cv, extent), (self.track_headers, 106)):
                canvas.create_rectangle(0, top, end_x, top+height, fill=shade, outline="")
                canvas.create_line(0, top+height-1, end_x, top+height-1, fill=COLORS["divider"])
            self.draw_track_header(track_id, top if height >= 40 else top-10)
            clip_height = min(CLIP_HEIGHT, height-5)
            track = [(i, c) for i, c in enumerate(self.project.clips) if (c.kind, c.lane) == track_id]
            for i, c in track:
                x = 56 + c.start*self.ratio
                right = x + max(2, c.length*self.ratio)
                tag = f"clip{i}"
                overlap = any(j != i and c.start < other.end-1e-6 and other.start < c.end-1e-6
                              for j, other in track)
                color = COLORS["overlap"] if overlap else COLORS["video"] if kind=="V" else COLORS["audio"]
                if track_id not in enabled:
                    color = COLORS["muted"]
                if c.path in missing:
                    color = COLORS["missing"]
                cv.create_rectangle(x, y, right, y+clip_height, fill=color,
                                    outline="white" if i in self.marked else COLORS["timeline"], tags=tag)
                if right-x >= 18:
                    cv.create_rectangle(x+1, y+1, right-1, y+16, fill=COLORS["clip_header"], stipple="gray50",
                                        outline="", tags=tag)
                if c.path not in missing and not self.drag and right-x >= 18 and height >= 46:
                    self.draw_art(c, x+1, y+17, right-1, tag)
                if c.kind == "A" and right-x >= 25 and height >= 46:
                    points = [(0, c.volume), *((t-c.effect_offset, v) for prop, t, v in c.keys
                                               if prop == "volume" and c.effect_offset < t < c.effect_offset+c.length)]
                    points.sort()
                    points.append((c.length, points[-1][1]))
                    coords = [coordinate for t, v in points for coordinate in
                              (x+t*self.ratio, y+40-min(400, v)**.5)]
                    cv.create_line(*coords, fill=COLORS["volume"], tags=tag)
                badges = []
                if c.path in missing:
                    badges.append("Нет файла")
                if c.speed != 1:
                    badges.append(f"{c.speed:g}×")
                if c.reverse:
                    badges.append("реверс")
                if c.muted or "M" in self.project.track_flags.get(track_id, ()):
                    badges.append("mute")
                name = c.title or os.path.basename(c.path)
                title = " · ".join([*badges, name])
                limit = max(0, int((right-x-16)/8))
                if limit:
                    title = title if len(title) <= limit else title[:limit-1]+"…"
                    cv.create_text(x+8, y+8, text=title, anchor="w", font=("Segoe UI", 10),
                                   fill="white", tags=tag)
                for at in {t for _, t, _ in c.keys}:
                    offset = at-c.effect_offset
                    if 0 <= offset < c.length:
                        px, py = x+offset*self.ratio, y+clip_height-7
                        cv.create_polygon(px, py-5, px+5, py, px, py+5, px-5, py,
                                          fill=COLORS["keyframe"], tags=(tag, f"key:{at}"))
                if right-x >= 18 and (i in self.marked or i == self.hover_clip):
                    for edge, handle in ((x+4, "left"), (right-4, "right")):
                        cv.create_rectangle(edge-3, y+5, edge+3, y+clip_height-5, fill=COLORS["trim"],
                                            outline="", tags=(tag, handle))
                if right-x >= 32 and (i in self.marked or i == self.hover_clip):
                    for handle, point in (("fade_in", x+max(10, min(right-x-12, c.fade_in*self.ratio))),
                                          ("fade_out", right-max(10, min(right-x-12, c.fade_out*self.ratio)))):
                        cv.create_oval(point-4, y+1, point+4, y+9, fill=COLORS["fade"], outline=COLORS["fade_border"],
                                       tags=(tag, handle))
        for value, label, color in [(m, "◆", COLORS["marker"]) for m in self.project.markers]+[
                (self.project.in_point, "In", COLORS["range"]), (self.project.out_point, "Out", COLORS["range"])]:
            if value is not None:
                marker_x = 56+value*self.ratio
                cv.create_line(marker_x, TRACK_TOP-12, marker_x, bottom, fill=color, dash=(3, 5), state="disabled")
                cv.create_text(marker_x+3, TRACK_TOP-7, text=label, fill=color, anchor="w", state="disabled")
        if self.snap_line is not None and self.drag:
            guide = 56+self.snap_line*self.ratio
            cv.create_line(guide, 0, guide, bottom, fill=COLORS["snap"], dash=(4, 3), state="disabled")
        x = 56+self.cursor*self.ratio
        cv.create_line(x, 0, x, bottom, fill=COLORS["playhead"], state="disabled", tags="playhead")
        cv.create_polygon(x-6, 0, x+6, 0, x, 9, fill=COLORS["playhead"], state="disabled", tags="playhead_head")
        self.update_ruler_labels(x)
        cv.configure(scrollregion=(0, 0, extent, bottom))
        self.track_headers.configure(scrollregion=(0, 0, 106, bottom))
        self.track_headers.yview_moveto(cv.yview()[0])

    def hover_timeline(self, _event):
        index = next((int(tag[4:]) for tag in self.canvas.gettags("current")
                      if tag.startswith("clip")), None)
        if index != self.hover_clip and not self.drag and not self.box_start:
            self.hover_clip = index
            self.draw()

    def clear_timeline_hover(self, _event):
        if self.hover_clip is not None:
            self.hover_clip = None
            if not self.drag and not self.box_start:
                self.draw()

    def click(self, event):
        self.stop_playback()
        self.canvas.focus_set()
        self.scrubbing = self.canvas.canvasy(event.y) < TRACK_TOP
        if self.scrubbing:
            self.scrub(event)
            return
        tags = self.canvas.gettags("current")
        for tag in tags:
            if tag.startswith("clip"):
                index = int(tag[4:])
                key = next((t for t in tags if t.startswith("key:")), None)
                if key:
                    c = self.project.clips[index]
                    self.select(index)
                    self.set_cursor(c.start+float(key[4:])-c.effect_offset)
                    return
                members = set(self.project.members(index, self.project.clips))
                if event.state & 4:
                    self.marked.symmetric_difference_update(members)
                elif event.state & 1:
                    self.marked.update(members)
                elif index not in self.marked:
                    self.marked = members
                self.select(index if index in self.marked else next(iter(self.marked), None), keep=True)
                if index not in self.marked:
                    return
                mode = "left" if "left" in tags else "right" if "right" in tags else "move"
                if "fade_in" in tags or "fade_out" in tags:
                    mode = "fade_in" if "fade_in" in tags else "fade_out"
                selected = sorted(self.marked) if mode == "move" else sorted(members)
                if self.editable(selected):
                    self.alt_copy = False
                    if mode == "move" and event.state & 0x20000:
                        original = self.project.duplicate_for_drag(selected)
                        index = len(original)+selected.index(index)
                        selected = list(range(len(original), len(self.project.clips)))
                        self.marked = set(selected)
                        self.selected = index
                        self.alt_copy = original
                    self.drag = (index, self.canvas.canvasx(event.x), mode, self.project.clips.copy(), self.ratio,
                                 self.visible_end, self.lanes, selected)
                return
        if not event.state & 5:
            self.select(None)
        self.box_start = (self.canvas.canvasx(event.x), self.canvas.canvasy(event.y))

    def motion(self, event):
        if self.scrubbing:
            self.scrub(event)
        if self.box_start:
            self.canvas.delete("selection_box")
            self.canvas.create_rectangle(*self.box_start, self.canvas.canvasx(event.x),
                                         self.canvas.canvasy(event.y), outline=COLORS["marquee"],
                                         dash=(4, 2), tags="selection_box")
        if self.drag is None:
            return
        index, x, mode, before, ratio, _, lanes, members = self.drag
        clip = before[index]
        self.snap_line = None
        delta = (self.canvas.canvasx(event.x)-x)/ratio
        if mode not in ("fade_in", "fade_out") and abs(delta*ratio) >= 1:
            delta = self.snap_delta(clip, delta, mode, before, members)
        target = self.track_at(self.canvas.canvasy(event.y), lanes) if mode == "move" else None
        actual = self.project.drag_clips(index, mode, before, members, delta, int(self.fps.get()), target)
        if abs(actual-delta) > 1e-6:
            self.snap_line = None
        self.schedule_draw()

    def release_clip(self, event):
        self.scrubbing = False
        self.snap_line = None
        if self.box_start:
            x, y = self.box_start
            self.box_start = None
            right, bottom = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
            if abs(x-right)+abs(y-bottom) > 4:
                for item in self.canvas.find_overlapping(min(x,right), min(y,bottom), max(x,right), max(y,bottom)):
                    for tag in self.canvas.gettags(item):
                        if tag.startswith("clip"):
                            self.marked.update(self.project.members(int(tag[4:]), self.project.clips))
            self.select(next(iter(self.marked), None), keep=True)
        if self.drag:
            before = self.drag[3]
            self.drag = None
            if self.alt_copy is not False:
                original = self.alt_copy
                self.alt_copy = False
                if before == self.project.clips:
                    self.project.restore_clips(original)
                    self.select(None)
                    return
                before = original
            self.commit(before)
            self.draw()

    def scrub(self, event):
        self.set_cursor(max(0, min(self.visible_end, (self.canvas.canvasx(event.x)-56)/self.ratio)))

    def zoom_at(self, event):
        if self.drag or not event.delta:
            return "break"
        anchor = (self.canvas.canvasx(event.x)-56)/self.ratio
        self.zoom = min(64, max(1, self.zoom * 1.25**(event.delta/120)))
        self.draw()
        width = max(100, self.canvas.winfo_width()-68)*self.zoom+68
        self.canvas.xview_moveto(max(0, 56+anchor*self.ratio-event.x)/width)
        self.draw()
        return "break"

    def scroll_horizontal(self, *args):
        self.canvas.xview(*args)
        self.draw()

    def scroll_tracks(self, event):
        self.canvas.yview_scroll(-int(event.delta/120)*2, "units")
        return "break"

    def schedule_draw(self):
        if self.draw_job is None:
            self.draw_job = self.after_idle(self.draw)

    def scroll_timeline(self, event):
        self.scroll_horizontal("scroll", -int(event.delta/120)*3, "units")
        return "break"

    def snap_delta(self, clip, delta, mode, clips, members):
        if not self.snap.get():
            return delta
        targets = [self.cursor]
        for i, other in enumerate(clips):
            if i not in members:
                targets.extend((other.start, other.end))
        edges = (clip.start, clip.end) if mode == "move" else (
            clip.start if mode == "left" else clip.end,)
        offsets = [target-(edge+delta) for edge in edges for target in targets]
        index = min(range(len(offsets)), key=lambda i: abs(offsets[i]))
        offset = offsets[index]
        if abs(offset)*self.ratio <= 8:
            self.snap_line = targets[index % len(targets)]
            return delta+offset
        fps = int(self.fps.get())
        self.snap_line = round((edges[0]+delta)*fps)/fps
        return self.snap_line-edges[0]

    def draw_track_header(self, track, top):
        canvas = self.track_headers
        kind, lane = track
        flags = self.project.track_flags.get(track, ())
        canvas.create_text(7, top+24, text=f"{kind}{lane}", anchor="w", fill=COLORS["track_text"])
        for x, flag in ((36, "M"), (59, "S"), (82, "L")):
            canvas.create_rectangle(x, top+13, x+19, top+34,
                                    fill=COLORS["flag_on"] if flag in flags else COLORS["flag_off"],
                                    outline=COLORS["flag_border"])
            if flag == "L":
                canvas.create_image(x+10, top+24, image=self.icon_image("lock"))
            else:
                canvas.create_text(x+10, top+24, text=flag, fill=COLORS["flag_text"])

    def track_rows(self, lanes):
        top = TRACK_TOP
        for track in lanes:
            height = 28 if track in self.project.collapsed_tracks else self.track_height
            yield track, top, height
            top += height

    def track_at(self, y, lanes=None):
        return next((track for track, top, height in self.track_rows(self.lanes if lanes is None else lanes)
                     if top <= y < top+height), None)

    def click_track_flag(self, event):
        track = self.track_at(self.track_headers.canvasy(event.y))
        if track:
            for x, flag in ((36, "M"), (59, "S"), (82, "L")):
                if x <= event.x <= x+19:
                    self.toggle_track(track, flag, flag not in self.project.track_flags.get(track, ()))
                    break

    def add_track(self, kind):
        self.project.add_track(kind)
        self.draw()
        self.autosave()

    def toggle_track_height(self):
        self.track_height = 64 if self.track_height == TRACK_HEIGHT else TRACK_HEIGHT
        self.save_layout()
        self.draw()
        self.autosave()

    def track_menu(self, event):
        track = self.track_at(self.track_headers.canvasy(event.y))
        if not track:
            return

        def collapse():
            self.project.toggle_collapsed(track)
            self.draw()
            self.autosave()

        def delete():
            try:
                members = self.project.deletable_track(track)
            except EditError as error:
                return self.show_status(str(error))
            if members and not messagebox.askyesno("Удалить дорожку", "Удалить дорожку и её клипы?"):
                return
            changed = self.project.delete_track(track)
            self.select(None)
            if changed:
                self.finish_edit()
            else:
                self.autosave()

        menu = tk.Menu(self.track_headers, tearoff=False)
        menu.add_command(label="Свернуть / развернуть", command=collapse)
        menu.add_command(label="Удалить дорожку", command=delete)
        menu.tk_popup(event.x_root, event.y_root)

    def toggle_track(self, track, flag, enabled):
        self.stop_playback()
        self.project.toggle_track(track, flag, enabled)
        self.draw()
        self.autosave()


    def output_clips(self):
        return self.project.output_clips(self.crossfade.get())

    def editable(self, indices):
        try:
            self.project.require_editable(indices)
        except EditError as error:
            self.show_status(str(error))
            return False
        return True

    def draw_art(self, clip, x, y, right, tag):
        if clip.title:
            return
        left_edge = max(x, self.canvas.canvasx(0))
        right_edge = min(right, self.canvas.canvasx(self.canvas.winfo_width()))
        if right_edge <= left_edge:
            return
        if clip.kind == "A":
            source = max(0, clip.media_duration-clip.source-clip.length*clip.speed) if clip.reverse else clip.source
            key = (clip.path, "A", round(source, 4), round(clip.length*clip.speed, 4))
            image = self.get_art(key)
            if image is not None:
                if clip.reverse:
                    image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                width = right-x
                region = (image.width*(left_edge-x)/width, 0,
                          image.width*(right_edge-x)/width, image.height)
                image = image.transform((max(1, round(right_edge-left_edge)), 24),
                                        Image.Transform.EXTENT, region, Image.Resampling.BILINEAR)
                self.place_art(image, left_edge, y, tag)
            return
        # Sample successive timeline positions, starting with the first visible tile.
        frames = max(1, math.ceil(72/self.ratio*int(self.fps.get())))
        interval = frames/int(self.fps.get())
        tile = interval*self.ratio
        first = max(0, int((left_edge-x)//tile))
        last = math.ceil((right_edge-x)/tile)
        for i in range(first, last):
            offset = 0 if clip.freeze or clip.still else i*interval*clip.speed
            source = (max(0, clip.media_duration-clip.source-offset-.05)
                      if clip.reverse else clip.source+offset)
            key = (clip.path, "V", round(source, 4), .25)
            image = self.get_art(key)
            if image is not None:
                left = x+i*tile
                start, end = max(left_edge, left), min(right_edge, left+tile)
                region = (image.width*(start-left)/tile, 0,
                          image.width*(end-left)/tile, image.height)
                image = image.transform((max(1, round(end-start)), 24),
                                        Image.Transform.EXTENT, region, Image.Resampling.BILINEAR)
                self.place_art(image, start, y, tag)

    def place_art(self, image, x, y, tag):
        photo = ImageTk.PhotoImage(image, master=self.canvas)
        self.visible_art.append(photo)
        self.canvas.create_image(x, y, image=photo, anchor="nw", tags=tag)

    def get_art(self, key):
        if key in self.art:
            self.art.move_to_end(key)
            return self.art[key]
        if key not in self.art_pending and len(self.art_pending) < 12:
            ffmpeg = self.find()
            if ffmpeg:
                self.art_pending[key] = self.art_pool.submit(clip_art, ffmpeg, *key)
                if self.art_job is None:
                    self.art_job = self.after(100, self.collect_art)
        return None

    def collect_art(self):
        self.art_job = None
        changed = False
        for key, future in list(self.art_pending.items()):
            if future.done():
                del self.art_pending[key]
                try:
                    image = future.result()
                except (OSError, subprocess.SubprocessError):
                    image = None
                self.art[key] = image
                if len(self.art) > 512:
                    self.art.popitem(last=False)
                changed = True
        if changed:
            for path in self.project.media:
                self.update_media_art(path)
            self.draw()
        if self.art_pending and self.art_job is None:
            self.art_job = self.after(100, self.collect_art)

    def duration(self):
        return self.project.duration()

    def set_cursor(self, time):
        self.stop_playback()
        self.update_cursor(time)

    def update_ruler_labels(self, playhead):
        for item in self.canvas.find_withtag("ruler_label"):
            x, _ = self.canvas.coords(item)
            self.canvas.itemconfigure(item, state="hidden" if x-8 <= playhead <= x+77 else "normal")

    def update_cursor(self, time):
        self.cursor = max(0, min(time, self.duration()))
        self.refresh_timecode()
        x = 56+self.cursor*self.ratio
        coords = self.canvas.coords("playhead")
        if coords:
            shift = x-coords[0]
            self.canvas.move("playhead", shift, 0)
            self.canvas.move("playhead_head", shift, 0)
            self.update_ruler_labels(x)
        if self.playback is not None:
            left = self.canvas.canvasx(0)
            width = self.canvas.winfo_width()
            if x < left or x > left+width-24:
                region = self.canvas.cget("scrollregion").split()
                if len(region) == 4:
                    self.canvas.xview_moveto(max(0, x-width*.18)/max(1, float(region[2])))
                    self.schedule_draw()
        else:
            self.request_frame()

    def step(self, direction, seconds=False):
        self.set_cursor(self.cursor + direction*(1 if seconds else 1/int(self.fps.get())))

    def enable_shortcuts(self, event):
        widget = event.widget
        if widget is self:
            self.canvas.focus_set()
        if widget is not self and not str(widget).startswith(f"{self}."):
            return
        if widget.winfo_toplevel() is not self.winfo_toplevel():
            return
        tags = widget.bindtags()
        if self.shortcut_tag not in tags:
            widget.bindtags((tags[0], self.shortcut_tag, *tags[1:]))

    def dispatch_shortcut(self, event):
        chord = shortcut_from_event(event)
        name = self.shortcut_commands.get(chord)
        if not name or not self.winfo_ismapped() or self.grab_current() is not None:
            return
        if isinstance(event.widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text, tk.Spinbox, ttk.Spinbox)):
            function_key = chord.rsplit("+", 1)[-1].startswith("F") and len(chord) > 1
            if not (name == "save" and chord == "Ctrl+s" or
                    name in ("save", "settings") and function_key):
                return
        self.shortcut_actions[name]()
        return "break"

    def set_shortcuts(self, bindings):
        self.shortcuts = bindings.copy()
        self.shortcut_commands = {chord: name for name, pair in bindings.items() for chord in pair if chord}

    def apply_shortcuts(self, bindings):
        previous = self.settings.get("montage_shortcuts")
        self.settings["montage_shortcuts"] = bindings.copy()
        if self.save_settings and not self.save_settings():
            if previous is None:
                self.settings.pop("montage_shortcuts")
            else:
                self.settings["montage_shortcuts"] = previous
            return False
        self.set_shortcuts(bindings)
        return True

    def open_shortcut_settings(self):
        self.stop_playback()
        ShortcutDialog(self)


    def run_edit(self, operation, *args):
        try:
            return operation(*args)
        except EditError as error:
            self.show_status(str(error))
            return None

    def finish_edit(self):
        self.stop_playback()
        self.autosave()

    def commit(self, before):
        if self.project.commit(before):
            self.finish_edit()

    def undo(self):
        if self.project.undo():
            self.select(None)
            self.autosave()

    def redo(self):
        if self.project.redo():
            self.select(None)
            self.autosave()


    def ungroup(self):
        if self.run_edit(self.project.ungroup, self.selected):
            self.finish_edit()
            self.draw()

    def format_timecode(self, seconds):
        fps = int(self.fps.get())
        whole, frame = divmod(max(0, math.floor(seconds*fps+1e-6)), fps)
        minutes, seconds = divmod(whole, 60)
        return f"{minutes:02}:{seconds:02}:{frame:02}"

    def refresh_timecode(self):
        current = self.format_timecode(self.cursor)
        if not self.time_dirty and self.time.get() != current:
            self.time.set(current)
            self.time_dirty = False
        self.play_time.configure(text=f"{current} / {self.format_timecode(self.duration())}")

    def mark_time_dirty(self, *_):
        self.time_dirty = True

    def commit_time(self, event):
        if self.time_dirty and not self.seek():
            self.time_dirty = False
            self.refresh_timecode()
        if event.keysym == "Return":
            self.canvas.focus_set()
            return "break"

    def seek(self):
        if not self.time_dirty:
            return True
        fps = int(self.fps.get())
        try:
            minutes, seconds, frame = map(int, self.time.get().strip().split(":"))
            if not (minutes >= 0 and 0 <= seconds < 60 and 0 <= frame < fps):
                raise ValueError
        except ValueError:
            self.show_status(f"Введи таймкод в формате мм:сс:кадр. Кадр — от 0 до {fps-1}.")
            return False
        self.time_dirty = False
        self.set_cursor(minutes*60+seconds+frame/fps)
        return True

    def update_format(self):
        self.format_button.configure(text=f"{self.size.get().replace('x', '×')} · {self.fps.get()}")

    def format_changed(self, *_):
        self.stop_playback()
        self.update_format()
        self.draw()
        self.autosave()

    def fit_timeline(self):
        self.zoom = 1
        self.canvas.xview_moveto(0)
        self.draw()

    def build_add_menu(self, menu):
        menu.delete(0, "end")
        for label, mode in (("Видео + звук", "VA"), ("Только видео", "V"), ("Только звук", "A")):
            submenu = tk.Menu(menu, tearoff=False)
            menu.add_cascade(label=label, menu=submenu)
            kind = "A" if mode == "A" else "V"
            for lane in sorted({number for track, number in self.lanes if track == kind} | {1}):
                placement = tk.Menu(submenu, tearoff=False)
                submenu.add_cascade(label=f"{kind}{lane}", menu=placement)
                placement.add_command(label="На курсор", command=lambda m=mode, n=lane:
                                      self.add(m, lane=n, start=self.cursor))
                placement.add_command(label="В конец дорожки", command=lambda m=mode, n=lane:
                                      self.add(m, lane=n))

    def set_monitor_volume(self, level):
        self.monitor_volume.set(level)
        self.volume_button.configure(text=f"Звук {level}%")
        if self.playback is not None:
            self.stop_playback()
            self.preview()

    def split(self, all_tracks=False):
        if not all_tracks and self.selected is None:
            return
        if not self.seek():
            return
        try:
            selected = self.project.split(self.cursor, self.selected, all_tracks)
        except EditError as error:
            return self.show_status(str(error))
        self.select(selected)
        self.finish_edit()

    def remove(self, ripple=False):
        if self.run_edit(self.project.remove, self.marked, ripple):
            self.select(None)
            self.finish_edit()

    def close_gap(self):
        left = self.run_edit(self.project.close_gap, self.cursor)
        if left is not None:
            self.set_cursor(left)
            self.finish_edit()


    def sync_inspector(self):
        if self.selected is None:
            if self.inspector_key is not None:
                for widget in self.inspector.winfo_children():
                    widget.destroy()
                ttk.Label(self.inspector, text="Выбери клип").pack(anchor="nw", pady=8)
            self.inspector_key = None
            return
        clip = self.project.clips[self.selected]
        key = self.selected, clip.kind, bool(clip.title), clip.path
        if key == self.inspector_key:
            for name, variable in self.inspector_transform.items():
                value = getattr(clip, name)
                if str(variable.get()) != str(value):
                    variable.set(value)
            return
        self.inspector_key = key
        self.inspector_transform = {}
        for widget in self.inspector.winfo_children():
            widget.destroy()
        ttk.Label(self.inspector, text="Инспектор").pack(anchor="w", pady=(0, 4))
        tabs = ttk.Notebook(self.inspector)
        tabs.pack(fill="x")

        def section(name):
            frame = ttk.Frame(tabs, padding=5)
            tabs.add(frame, text=name)
            return frame

        def control(parent, label, name, limits=None, choices=None):
            row = self.row(parent)
            row.columnconfigure(0, minsize=112)
            row.columnconfigure(1, weight=1)
            row.columnconfigure(2, minsize=48)
            v = getattr(clip, name)
            if isinstance(v, bool):
                variable = tk.BooleanVar(row, value=v)
                ttk.Checkbutton(row, text=label, variable=variable,
                                command=lambda: self.change_effect(name, variable.get())).grid(row=0, column=0, columnspan=3, sticky="w")
                return
            ttk.Label(row, text=label, wraplength=110).grid(row=0, column=0, sticky="w")
            if choices:
                by_label = dict(choices)
                variable = tk.StringVar(row, value=next((k for k, item in choices if item == v), choices[0][0]))
                widget = ttk.Combobox(row, textvariable=variable, values=list(by_label), state="readonly", width=13)
                widget.bind("<<ComboboxSelected>>", lambda _: self.change_effect(name, by_label[variable.get()]))
            elif limits:
                variable = tk.DoubleVar(row, value=v)
                widget = ttk.Scale(row, variable=variable, from_=limits[0], to=limits[1], length=100)
                def display(value):
                    return f"{float(value):.2f}".rstrip("0").rstrip(".")
                readout = ttk.Label(row, text=display(v), anchor="e")
                readout.grid(row=0, column=2, sticky="ew")
                variable.trace_add("write", lambda *_: readout.configure(text=display(variable.get())))
                def set_scale(value):
                    value = round(min(limits[1], max(limits[0], value)), 2)
                    variable.set(value)
                    self.change_effect(name, value)
                    return "break"
                def wheel(event):
                    step = max(.01, (limits[1]-limits[0])/(1000 if event.state & 1 else 100))
                    return set_scale(variable.get()+step*event.delta/120)
                widget.bind("<MouseWheel>", wheel)
                widget.bind("<Double-Button-1>", lambda _: set_scale(getattr(Clip, name)))
                ToolTip(widget, "Колесо меняет значение · Shift — точнее · двойной клик — сброс")
                for event in ("<ButtonRelease-1>", "<KeyRelease>"):
                    widget.bind(event, lambda _: self.change_effect(name, round(variable.get(), 2)))
            else:
                variable = tk.StringVar(row, value=str(v))
                widget = ttk.Entry(row, textvariable=variable, width=16)
                def commit(_event):
                    if widget.winfo_exists():
                        self.change_effect(name, variable.get())
                widget.bind("<Return>", commit)
                widget.bind("<FocusOut>", commit)
            widget.grid(row=0, column=1, columnspan=1 if limits else 2, sticky="ew", padx=(4, 0))
            if name in ("scale", "x", "y"):
                self.inspector_transform[name] = variable

        if clip.kind == "V":
            transform = section("Трансформ")
            for label, name in (("X", "x"), ("Y", "y")):
                control(transform, label, name)
            control(transform, "Размер, %", "scale", (1, 200))
            if not clip.title:
                control(transform, "Заполнить кадр", "cover")
                control(transform, "Поворот", "rotate", choices=[(f"{i}°", i) for i in (0, 90, 180, 270)])
                control(transform, "Отражение", "flip", choices=[
                    ("Нет", ""), ("По горизонтали", "h"), ("По вертикали", "v"), ("По обеим осям", "hv")])
                tools = self.row(transform)
                self.button(tools, "Обрезка…", self.edit_crop)
                if clip.still:
                    control(transform, "Ken Burns", "ken_burns")
                color = section("Цвет")
                for label, name, limits in (("Яркость", "brightness", (-1, 1)), ("Контраст", "contrast", (0, 3)),
                    ("Насыщенность", "saturation", (0, 3)), ("Гамма", "gamma", (.1, 4)),
                    ("Размытие", "blur", (0, 20)), ("Резкость", "sharpen", (0, 3))):
                    control(color, label, name, limits)
                control(color, "Размытый фон", "blur_background")
                control(color, "Виньетка", "vignette")
                if not clip.still:
                    control(color, "Стабилизация", "stabilize")
                self.button(self.row(color), "LUT…", self.choose_lut)
                self.button(self.row(color), "Хромакей…", self.choose_chroma)
        effects = section("Эффекты")
        if not clip.title:
            control(effects, "Начало, с", "start")
        control(effects, "Появление, с", "fade_in", (0, max(1, clip.length)))
        control(effects, "Затухание, с", "fade_out", (0, max(1, clip.length)))
        if not (clip.title or clip.still):
            control(effects, "Скорость", "speed", (.25, 4))
            control(effects, "Реверс", "reverse")
        if clip.kind == "V":
            control(effects, "Прозрачность", "opacity", (0, 1))
            if not (clip.title or clip.still):
                control(effects, "Стоп-кадр", "freeze")
        audio_indices = [i for i in self.project.members(self.selected, self.project.clips) if self.project.clips[i].kind == "A"]
        if audio_indices:
            sound = section("Звук")
            visual_clip = clip
            clip = self.project.clips[audio_indices[0]]
            for label, name, limits in (("Громкость, %", "volume", (0, 400)), ("Усиление, dB", "gain_db", (-60, 24))):
                control(sound, label, name, limits)
            control(sound, "Нормализация", "normalize")
            control(sound, "Mute", "muted")
            control(sound, "Голос для ducking", "duck")
            clip = visual_clip
        if clip.title:
            title = section("Текст")
            for label, name in (("Текст", "title"), ("Размер", "font_size"),
                                ("Начало, с", "start"), ("Длительность, с", "length")):
                control(title, label, name)
            self.button(self.row(title), "Цвет…", self.choose_title_color)
            self.button(self.row(title), "Шрифт…", self.choose_title_font)
            style = section("Стиль титра")
            control(style, "Выравнивание", "align", choices=[("Слева", "left"), ("Центр", "center"), ("Справа", "right")])
            control(style, "Контур, px", "outline")
            control(style, "Тень, px", "shadow")
            control(style, "Подложка", "text_box")
            control(style, "Анимация появления", "title_motion")
            self.menu_button(self.row(style), "Пресет", [
                ("Чистый", lambda: self.title_preset(0,0,False)),
                ("Контур и тень", lambda: self.title_preset(3,3,False)),
                ("Подложка", lambda: self.title_preset(0,0,True)),
            ])
            tabs.select(title)

    def choose_title_color(self):
        _, color = colorchooser.askcolor(parent=self.winfo_toplevel(), title="Цвет титра")
        if color:
            self.change_effect("color", color)

    def add_timeline_key(self, remove=False):
        if self.selected is not None and self.run_edit(self.project.set_key, self.selected, self.cursor, remove):
            self.draw()
            self.finish_edit()

    def choose_lut(self):
        file = filedialog.askopenfilename(filetypes=[("3D LUT", "*.cube *.3dl")])
        if file:
            self.change_effect("lut", file)
        elif self.selected is not None and self.project.clips[self.selected].lut and messagebox.askyesno(
                "LUT", "Снять LUT?"):
            self.change_effect("lut", "")

    def choose_chroma(self):
        _, color = colorchooser.askcolor(parent=self.winfo_toplevel(), title="Цвет хромакея")
        if color:
            self.change_effect("chroma", color)
        elif self.selected is not None and self.project.clips[self.selected].chroma and messagebox.askyesno(
                "Хромакей", "Выключить хромакей?"):
            self.change_effect("chroma", "")

    def title_preset(self, outline, shadow, box):
        if self.selected is None or not self.editable([self.selected]):
            return
        before = self.project.clips.copy()
        self.project.set_clip(self.selected, before[self.selected], outline=outline, shadow=shadow, text_box=box)
        self.inspector_key = None
        self.select(self.selected, keep=True)
        self.commit(before)

    def edit_monitor_title(self, event):
        for index in sorted(range(len(self.project.clips)), key=lambda i: self.project.clips[i].lane, reverse=True):
            c = self.project.clips[index]
            if not c.title or not c.start <= self.cursor < c.end:
                continue
            width, height = map(int, self.size.get().split("x"))
            factor = getattr(self, "monitor_factor", 1)
            center = self.monitor.winfo_width()/2+c.x*factor
            center += {"left": -.35, "right": .35}.get(c.align, 0)*width*factor
            y = self.monitor.winfo_height()/2+c.y*factor
            if abs(event.x-center) > max(18, len(c.title)*c.font_size*factor*.35) or abs(event.y-y) > max(18, c.font_size*factor):
                continue
            self.select(index)
            value = simpledialog.askstring("Титр", "Текст титра", initialvalue=c.title, parent=self)
            if value and value.strip():
                self.change_effect("title", value)
                self.inspector_key = None
                self.sync_inspector()
            return "break"

    def import_srt(self):
        path = filedialog.askopenfilename(filetypes=[("SRT", "*.srt")])
        if not path:
            return
        try:
            raw = Path(path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            return messagebox.showerror("Импорт SRT", str(exc))
        self.insert_srt(raw)

    def auto_subtitles(self):
        import importlib.util
        if importlib.util.find_spec("whisper") is None:
            return messagebox.showinfo("Whisper", "Для автосубтитров установи openai-whisper в Python редактора.")
        clips = self.output_clips()
        if getattr(self, "caption_job", None) is not None:
            return self.show_status("Распознавание уже запущено.")
        if not any(c.kind == "A" and not c.muted for c in clips) or not self.ensure():
            return self.show_status("Для автосубтитров нужна звуковая дорожка.")
        identity = self.project.clips.copy(), self.project_path
        ffmpeg, duration = self.find(), self.duration()
        results = queue.Queue()
        self.caption_job = results
        self.show_status("Whisper распознаёт речь. При первом запуске загружается модель…", persistent=True)

        def recognize():
            try:
                import whisper
                with tempfile.TemporaryDirectory() as folder:
                    track = Path(folder)/"audio.wav"
                    args = render_args(clips, "1280x720", 30, duration=duration, stream="audio",
                                       export_options={"format": "WAV"})
                    subprocess.run([ffmpeg, *args, "-ac", "1", "-ar", "16000", str(track)], check=True, capture_output=True,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    import wave
                    import numpy as np
                    with wave.open(str(track), "rb") as wav:
                        audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
                    audio = audio.astype(np.float32)/32768
                    model = whisper.load_model("base")
                    captions = model.transcribe(audio, fp16=False)["segments"]
                    whisper.utils.get_writer("srt", folder)({"segments": captions}, str(track), {})
                    results.put((track.with_suffix(".srt").read_text(encoding="utf-8"), None))
            except Exception as exc:
                results.put(("", str(exc)))

        def poll():
            try:
                raw, error = results.get_nowait()
            except queue.Empty:
                self.after(200, poll)
                return
            self.caption_job = None
            if error:
                self.show_status(f"Ошибка Whisper: {error}")
            elif identity != (self.project.clips, self.project_path):
                self.show_status("Проект изменился во время распознавания. Запусти его заново.")
            else:
                self.insert_srt(raw)
                self.show_status("Распознавание завершено.")
        threading.Thread(target=recognize, daemon=True).start()
        self.after(200, poll)

    def insert_srt(self, raw):
        font = Path(os.environ.get("WINDIR", "C:/Windows"))/"Fonts"/"arial.ttf"
        height = int(self.size.get().split("x")[1])
        placed = self.run_edit(self.project.add_subtitles, raw, height, str(font) if font.exists() else "")
        if placed:
            self.select_placed(placed)

    def remember_project(self, path):
        path = str(Path(path).resolve())
        recent = self.settings.get("montage_recent", [])
        self.settings["montage_recent"] = [path]+[name for name in recent if name != path][:9]
        if self.save_settings:
            self.save_settings()

    def open_recent(self):
        window = tk.Toplevel(self)
        window.title("Недавние проекты")
        for path in self.settings.get("montage_recent", []):
            def load(name=path):
                if self.dirty and not messagebox.askyesno("Открыть проект", "Заменить текущий проект?", parent=window):
                    return
                window.destroy()
                self.load_project(name)
            self.button(self.row(window), path, load)
        if not self.settings.get("montage_recent"):
            ttk.Label(window, text="Пока нет сохранённых проектов.", padding=8).pack()

    def collect_project(self):
        directory = filedialog.askdirectory(title="Куда собрать проект")
        if not directory:
            return
        paths = list(dict.fromkeys([*self.project.media, *(name for c in self.project.clips for name in (c.font, c.lut) if name)]))
        missing = [path for path in paths if not Path(path).is_file()]
        if missing:
            return self.show_status(f"Сначала перепривяжи файл: {missing[0]}")
        snapshot = self.project_data()
        self.show_status("Сборка копии проекта…", persistent=True)
        result = queue.Queue()
        def copy():
            try:
                folder = Path(tempfile.mkdtemp(prefix="Монтаж-", dir=directory))
                media = folder/"Медиа"
                media.mkdir()
                mapping = {}
                for index, name in enumerate(paths, 1):
                    target = media/f"{index:03d}-{Path(name).name}"
                    shutil.copy2(name, target)
                    mapping[name] = str(target.relative_to(folder))
                snapshot["media"] = {mapping[name]: info for name, info in snapshot["media"].items()}
                for clip in snapshot["clips"]:
                    for field in ("path", "font", "lut"):
                        clip[field] = mapping.get(clip[field], clip[field])
                project = folder/"Проект.json"
                project.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
                result.put(("Готово", str(project)))
            except OSError as exc:
                result.put(("Ошибка сборки", str(exc)))
        def check():
            try:
                status, text = result.get_nowait()
            except queue.Empty:
                self.after(150, check)
            else:
                self.show_status(f"{status}: {text}")
        threading.Thread(target=copy, daemon=True).start()
        self.after(150, check)

    def choose_title_font(self):
        path = filedialog.askopenfilename(filetypes=[("Шрифты", "*.ttf *.otf *.ttc")])
        if path:
            self.change_effect("font", path)

    def edit_crop(self):
        clip = self.project.clips[self.selected]
        dialog = tk.Toplevel(self)
        dialog.title("Обрезка кадра")
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        info = self.project.media.get(clip.path, {})
        defaults = clip.crop.split(":") if clip.crop else (info.get("w") or 0, info.get("h") or 0, 0, 0)
        values = []
        for label, default in zip(("Ширина", "Высота", "Слева", "Сверху"), defaults):
            values.append(self.field(self.row(dialog), label, str(default)))
        def save():
            data = [v.get().strip() for v in values]
            if not all(v.isdecimal() for v in data) or min(map(int, data[:2])) < 1:
                return messagebox.showwarning("Обрезка кадра", "Укажи размеры и отступы в пикселях.", parent=dialog)
            width, height, left, top = map(int, data)
            if ((info.get("w") and left+width > info["w"]) or
                    (info.get("h") and top+height > info["h"])):
                return messagebox.showwarning("Обрезка кадра", "Область выходит за границы кадра.", parent=dialog)
            self.change_effect("crop", ":".join(data))
            dialog.destroy()
        buttons = self.row(dialog)
        self.button(buttons, "Сохранить", save)
        def reset():
            self.change_effect("crop", "")
            dialog.destroy()
        self.button(buttons, "Сбросить", reset)

    def edit_effects(self):
        if self.selected is None:
            self.show_status("Выбери клип, чтобы открыть инспектор.")
        else:
            self.sync_inspector()

    def change_effect(self, name, value):
        if self.run_edit(self.project.change_effect, self.selected, name, value, self.marked, self.cursor):
            self.select(self.selected, keep=True)
            self.finish_edit()

    def add_title(self):
        self.stop_playback()
        font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf"
        self.select(self.project.add_title(self.cursor, str(font) if font.is_file() else ""))
        self.finish_edit()

    def project_data(self):
        data = self.project.to_data()
        data.update(size=self.size.get(), fps=self.fps.get(), cursor=self.cursor)
        data["montage"].update(height=self.track_height, crossfade=self.crossfade.get())
        return data

    def write_project(self, path, autosave=False):
        data = self.project_data()
        if autosave:
            data["project_path"] = self.project_path
        path = Path(path)
        if not autosave:
            base = path.resolve().parent
            def relative(name):
                if not name:
                    return name
                try:
                    return os.path.relpath(name, base)
                except ValueError:
                    return os.path.abspath(name)
            data["media"] = {relative(name): info for name, info in self.project.media.items()}
            for clip in data["clips"]:
                clip["path"] = relative(clip["path"])
                clip["font"] = relative(clip["font"])
                clip["lut"] = relative(clip["lut"])
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             delete=False) as file:
                temporary = Path(file.name)
                json.dump(data, file, ensure_ascii=False, indent=2)
            temporary.replace(path)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)

    def autosave(self):
        if getattr(self, "loading_project", False) or not (self.project.media or self.project.clips or self.project_path or self.dirty):
            return
        self.set_dirty(True)
        try:
            self.write_project(self.autosave_path, autosave=True)
            self.autosave_owned = True
        except OSError as exc:
            self.show_status(f"Автосохранение не удалось: {exc}")

    def save_project(self, save_as=False):
        path = None if save_as else self.project_path
        if not path:
            path = filedialog.asksaveasfilename(defaultextension=".json",
                                                filetypes=[("Проект монтажа", "*.json")])
        if path:
            try:
                self.write_project(path)
            except OSError as exc:
                return messagebox.showerror("Сохранение проекта", str(exc))
            self.project_path = path
            self.remember_project(path)
            self.show_status(f"Проект сохранён: {Path(path).name}")
            self.set_dirty(False)
            self.clear_autosave()
        return bool(path)

    def set_dirty(self, dirty):
        self.dirty = dirty
        title = Path(self.project_path).name if self.project_path else self.base_title
        self.winfo_toplevel().title(title + (" *" if dirty else ""))

    def clear_autosave(self):
        if self.autosave_owned:
            try:
                self.autosave_path.unlink(missing_ok=True)
            except OSError as exc:
                self.show_status(f"Не удалось удалить автосохранение: {exc}")
            else:
                self.autosave_owned = False

    def restore_layout(self, event):
        if event.widget is self:
            def apply():
                height = self.panes.winfo_height()
                width = self.upper_panes.winfo_width()
                if height > 240 and "sash" in self.layout_settings:
                    self.panes.sashpos(0, max(120, min(height-120, self.layout_settings["sash"])))
                if width > 500:
                    inspector = self.layout_settings.get("inspector", 320)
                    self.upper_panes.sashpos(0, max(260, width-max(200, inspector)))
            self.after_idle(apply)

    def save_layout(self):
        if not self.winfo_ismapped():
            return
        self.layout_settings = {"sash": self.panes.sashpos(0),
                                "inspector": self.upper_panes.winfo_width()-self.upper_panes.sashpos(0),
                                "tracks": self.track_height}
        self.settings["montage_layout"] = self.layout_settings
        if self.save_settings:
            self.save_settings()

    def close_window(self):
        if self.dirty:
            answer = messagebox.askyesnocancel("Закрыть редактор", "Сохранить изменения проекта?",
                                               parent=self.winfo_toplevel())
            if answer is None or (answer and not self.save_project()):
                return
        self.save_layout()
        self.clear_autosave()
        self.winfo_toplevel().destroy()

    def destroy_editor(self, event):
        if event.widget is not self:
            return
        self.cancel_export(refresh=False)
        if self.export_task and "worker" in self.export_task:
            self.export_task["worker"].join(timeout=.5)
        self.stop_playback(refresh=False)
        self.art_pool.shutdown(wait=False, cancel_futures=True)
        self.decode_pool.submit(self.close_decoder)
        self.decode_pool.shutdown(wait=False)

    def open_project(self):
        path = filedialog.askopenfilename(filetypes=[("Проект монтажа", "*.json")])
        if path and (not (self.project.clips or self.project.media) or messagebox.askyesno(
                "Открыть проект", "Заменить текущий проект? Сохрани его перед открытием, если он ещё нужен.")):
            self.load_project(path)

    def offer_recovery(self):
        try:
            data = json.loads(self.autosave_path.read_text(encoding="utf-8"))
            project = data.get("project_path")
            if project and Path(project).is_file() and Path(project).stat().st_mtime_ns >= self.autosave_path.stat().st_mtime_ns:
                return
        except (OSError, ValueError, TypeError, AttributeError):
            return
        self.autosave_owned = True
        if messagebox.askyesno("Восстановление проекта", "Открыть последнее автосохранение?"):
            self.load_project(self.autosave_path, recovery=True)
        else:
            self.clear_autosave()

    def load_project(self, path, recovery=False):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            project = Project.from_data(data, Path(path).resolve().parent)
            montage = data.get("montage", {})
            size, fps, cursor = data["size"], data["fps"], float(data["cursor"])
            width, height = map(int, size.split("x"))
            if min(width, height, int(fps)) < 1 or not math.isfinite(cursor):
                raise ValueError("Некорректные настройки проекта.")
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            return messagebox.showerror("Открытие проекта", str(exc))
        self.loading_project = True
        try:
            self.project = project
            self.track_height = 64 if self.layout_settings.get("tracks", montage.get("height")) == 64 else TRACK_HEIGHT
            self.crossfade.set(bool(montage.get("crossfade")))
            self.source_ranges.clear()
            self.clipboard.clear()
            self.project_path = data.get("project_path") if recovery else str(path)
            self.refresh_bin()
            self.size.set(size)
            self.fps.set(fps)
            self.set_cursor(cursor)
            self.select(None)
        finally:
            self.loading_project = False
        self.set_dirty(recovery)
        if not recovery:
            self.clear_autosave()
            self.remember_project(path)

    def request_frame(self):
        if self.playback is not None:
            return
        size = self.size.get()
        active = tuple(self.preview_clip(slice_clip(c, self.cursor-c.start, max(.05, min(.25, c.end-self.cursor)), 0))
                       for c in self.output_clips() if c.kind == "V" and c.start <= self.cursor < c.end)
        key = (size, active)
        if key == self.frame_key:
            return
        self.frame_key = key
        if self.frame_job is not None:
            self.after_cancel(self.frame_job)
            self.frame_job = None
        if not active:
            self.frame_image = None
            self.paint_frame()
        elif key in self.frame_cache:
            self.frame_cache.move_to_end(key)
            self.frame_image = self.frame_cache[key]
            self.paint_frame()
        elif not self.frame_busy:
            self.frame_job = self.after(40, self.start_frame)

    def paint_frame(self):
        self.monitor.delete("all")
        self.monitor_bounds = None
        x, y = self.monitor.winfo_width() / 2, self.monitor.winfo_height() / 2
        if self.frame_image is None:
            hint = ("Перетащи видео из файлов проекта на таймлайн" if not self.project.clips
                    else "Поставь курсор на видеоклип для просмотра")
            self.monitor.create_text(x, y, text=hint, fill=COLORS["hint"],
                                     width=max(100, int(2*x)-40), justify="center")
            return
        image = self.frame_image.copy()
        image.thumbnail((max(1, int(2*x)), max(1, int(2*y))))
        width, height = map(int, self.size.get().split("x"))
        self.monitor_factor = min(image.width/width, image.height/height)
        self.monitor_photo = ImageTk.PhotoImage(image, master=self.monitor)
        self.monitor.create_image(x, y, image=self.monitor_photo)
        if self.playback is not None or self.selected is None:
            return
        clip = self.project.clips[self.selected]
        if clip.kind != "V" or not clip.start <= self.cursor < clip.end:
            return
        w, h = width*clip.scale/100, height*clip.scale/100
        if not (clip.cover or clip.title):
            info = self.project.media.get(clip.path, {})
            sw, sh = info.get("w") or width, info.get("h") or height
            if clip.crop:
                sw, sh = map(int, clip.crop.split(":")[:2])
            if clip.rotate in (90, 270):
                sw, sh = sh, sw
            fit = min(w/sw, h/sh)
            w, h = sw*fit, sh*fit
        factor = self.monitor_factor
        cx, cy = x+clip.x*factor, y+clip.y*factor
        left, right = cx-w*factor/2, cx+w*factor/2
        top, bottom = cy-h*factor/2, cy+h*factor/2
        corners = ((left, top), (right, top), (left, bottom), (right, bottom))
        self.monitor_bounds = cx, cy, corners
        self.monitor.create_rectangle(left, top, right, bottom, outline=COLORS["transform"])
        for px, py in corners:
            self.monitor.create_rectangle(px-4, py-4, px+4, py+4, fill=COLORS["handle"], outline=COLORS["handle_border"])

    def start_frame(self):
        self.frame_job = None
        key = self.frame_key
        ffmpeg = self.find()
        if not ffmpeg or not key[1] or not self.compatible_ffmpeg(notify=False):
            return
        self.frame_busy = True
        self.decode_pool.submit(self.render_frame, ffmpeg, key)
        self.after(30, self.check_frame)

    def close_decoder(self):
        if self.decode_source is not None:
            self.decode_source[1].close()
            self.decode_source = None

    def decode_preview_frame(self, size, clips):
        if len(clips) != 1:
            return None
        clip = clips[0]
        if (clip.title or clip.crop or clip.cover or clip.rotate or clip.flip or
                clip.fade_in or clip.fade_out or clip.reverse or clip.opacity != 1 or clip.keys or
                clip.ken_burns or clip.blur_background or clip.chroma or clip.stabilize or clip.vignette or clip.lut or
                clip.transition_duration or
                (clip.brightness, clip.contrast, clip.saturation, clip.gamma, clip.blur, clip.sharpen) != (0,1,1,1,0,0)):
            return None
        if clip.still:
            with Image.open(clip.path) as source:
                image = source.convert("RGB")
        elif av is not None:
            if self.decode_source is None or self.decode_source[0] != clip.path:
                self.close_decoder()
                self.decode_source = clip.path, av.open(clip.path)
            container = self.decode_source[1]
            stream = next((stream for stream in container.streams.video
                           if not int(stream.disposition) & 1024), None)
            if stream is None or stream.metadata.get("rotate"):
                return None
            tick = int(clip.source/stream.time_base)+(stream.start_time or 0)
            container.seek(tick, stream=stream, backward=True)
            previous = None
            for frame in container.decode(stream):
                if frame.pts is not None and frame.pts >= tick:
                    previous = frame
                    break
                previous = frame
            if previous is None:
                return None
            image = previous.to_image()
        else:
            return None
        width, height = preview_size(size)
        original_width, original_height = map(int, size.split("x"))
        zoom = min(width/image.width, height/image.height)*clip.scale/100
        image = image.resize((max(1, round(image.width*zoom)), max(1, round(image.height*zoom))),
                             Image.Resampling.BILINEAR)
        canvas = Image.new("RGB", (width, height))
        canvas.paste(image, ((width-image.width)//2+round(clip.x*width/original_width),
                             (height-image.height)//2+round(clip.y*height/original_height)))
        return canvas

    def render_frame(self, ffmpeg, key):
        size, clips = key
        try:
            image = self.decode_preview_frame(size, clips)
        except (OSError, ValueError, AttributeError, RuntimeError):
            self.close_decoder()
            image = None
        if image is not None:
            self.frame_results.put((key, image, None))
            return
        args = render_args(clips, size, "24", preview=True)
        args = args[:args.index("-c:v")]
        error = None
        try:
            result = subprocess.run([ffmpeg, *args, "-frames:v", "1", "-f", "image2pipe",
                                     "-c:v", "mjpeg", "pipe:1"], capture_output=True, timeout=10,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            image = Image.open(io.BytesIO(result.stdout)).copy() if result.returncode == 0 else None
            if result.returncode:
                log = self.log_file("frame")
                log.write_bytes(result.stderr)
                error = str(log)
        except (OSError, subprocess.TimeoutExpired) as exc:
            image = None
            error = str(exc)
        self.frame_results.put((key, image, error))

    def check_frame(self):
        try:
            key, image, error = self.frame_results.get_nowait()
        except queue.Empty:
            self.after(30, self.check_frame)
            return
        self.frame_busy = False
        if image is not None:
            self.frame_cache[key] = image
            self.frame_cache.move_to_end(key)
            if len(self.frame_cache) > 48:
                self.frame_cache.popitem(last=False)
        if self.playback is not None:
            return
        if key == self.frame_key:
            self.frame_image = image
            self.paint_frame()
            if error:
                self.show_status(f"Ошибка кадра. Подробности: {error}", persistent=True)
        elif self.frame_key and self.frame_key[1] and self.frame_key not in self.frame_cache:
            self.start_frame()

    def monitor_clip(self):
        if self.selected is None or self.project.clips[self.selected].kind != "V":
            return None
        clip = self.project.clips[self.selected]
        if not (clip.start <= self.cursor < clip.end) or not self.editable([self.selected]):
            return None
        return clip

    def monitor_press(self, event):
        self.monitor.focus_set()
        self.stop_playback()
        clip = self.monitor_clip()
        if clip and self.monitor_bounds:
            cx, cy, corners = self.monitor_bounds
            corner = next(((x, y) for x, y in corners
                           if abs(event.x-x) <= 8 and abs(event.y-y) <= 8), None)
            self.monitor_drag = (self.selected, event.x, event.y, self.monitor_factor,
                                 (cx, cy, *corner) if corner else None, self.project.clips.copy())

    def monitor_move(self, event):
        if self.monitor_drag is None:
            return
        i, x, y, factor, handle, before = self.monitor_drag
        clip = before[i]
        if handle:
            cx, cy, px, py = handle
            vx, vy = px-cx, py-cy
            ratio = 1+((event.x-x)*vx+(event.y-y)*vy)/max(1, vx*vx+vy*vy)
            self.project.set_clip(i, clip, scale=min(200, max(1, clip.scale*ratio)))
        else:
            self.project.set_clip(i, clip, x=clip.x+round((event.x-x)/factor),
                                    y=clip.y+round((event.y-y)/factor))
        self.select(i, keep=True)

    def monitor_release(self, _event):
        if self.monitor_drag:
            self.commit(self.monitor_drag[-1])
            self.monitor_drag = None

    def monitor_scale(self, event):
        self.stop_playback()
        clip = self.monitor_clip()
        if clip:
            before = self.project.clips.copy()
            scale = min(200, max(1, clip.scale*1.1**(event.delta/120)))
            self.project.set_clip(self.selected, clip, scale=scale)
            self.select(self.selected, keep=True)
            self.commit(before)
        return "break"

    def play_forward(self):
        if self.playback is None:
            self.stop_playback()
            self.preview()

    def reverse_preview(self):
        self.stop_playback()
        if not self.project.clips:
            return
        start, end = self.edit_range() if self.loop.get() else (0, self.duration())
        if not start < self.cursor <= end:
            self.update_cursor(end)

        def tick():
            self.reverse_job = None
            position = self.cursor-1/int(self.fps.get())
            if position < start:
                if not self.loop.get():
                    self.update_cursor(start)
                    return
                position = max(start, end-1/int(self.fps.get()))
            self.update_cursor(position)
            self.reverse_job = self.after(round(1000/int(self.fps.get())), tick)

        self.reverse_job = self.after(0, tick)

    def preview(self):
        if self.playback is not None or self.reverse_job is not None:
            self.stop_playback()
            return
        if not self.project.clips or not self.seek() or not self.ensure() or not self.compatible_ffmpeg():
            return
        first, duration = self.edit_range() if self.loop.get() else (0, self.duration())
        if not first <= self.cursor < duration:
            self.set_cursor(first)
        ffmpeg = self.find()
        clips = [self.preview_clip(c) for c in export_range(self.output_clips(), self.cursor, duration)]
        has_audio = any(c.kind == "A" for c in clips)
        sibling = Path(ffmpeg).with_name("ffplay.exe" if os.name == "nt" else "ffplay")
        player = str(sibling) if sibling.is_file() else shutil.which("ffplay")
        if has_audio and not player:
            return messagebox.showwarning("Предпросмотр", "Для звука нужен ffplay из комплекта FFmpeg.")
        size = self.size.get()
        fps = min(30, int(self.fps.get()))
        remaining = duration-self.cursor
        video_args = render_args(clips, size, fps, preview=True, duration=remaining, stream="video")
        audio_args = render_args(clips, size, fps, duration=remaining, stream="audio") if has_audio else None
        stop = threading.Event()
        self.audio_peaks = queue.Queue(maxsize=1)
        frames = queue.Queue(maxsize=3)
        dimensions = preview_size(size)
        self.playback = (stop, frames, self.cursor, fps, dimensions)
        self.frame_key = None
        self.preview_btn.configure(image=self.icon_image("pause"))
        self.level_meter.pack(side="left", padx=8)
        self.show_status("Запуск предпросмотра…")
        threading.Thread(target=self.stream_preview, args=(ffmpeg, player, video_args, audio_args,
                         stop, frames, fps, self.monitor_volume.get(), dimensions, self.audio_peaks), daemon=True).start()
        self.check_playback(stop)

    def stream_preview(self, ffmpeg, player, video_args, audio_args, stop, frames, fps, volume, dimensions, peaks):
        frame_bytes = dimensions[0]*dimensions[1]*3
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        processes = []
        error = None
        log = None
        log_path = None
        try:
            log_path = self.log_file("preview")
            log = log_path.open("wb")
            video = subprocess.Popen([ffmpeg, *video_args], stdout=subprocess.PIPE,
                                     stderr=log, creationflags=flags)
            processes.append(video)
            start = None
            index = 0
            while not stop.is_set():
                raw = video.stdout.read(frame_bytes)
                if len(raw) != frame_bytes:
                    if video.wait() and not stop.is_set():
                        error = "FFmpeg не смог воспроизвести проект."
                    break
                if start is None and not stop.is_set():
                    if audio_args:
                        audio = subprocess.Popen([ffmpeg, *audio_args], stdout=subprocess.PIPE,
                                                 stderr=log, creationflags=flags)
                        processes.append(audio)
                        sound = subprocess.Popen([player, "-loglevel", "error", "-nodisp", "-autoexit",
                                                  "-volume", str(volume), "-probesize", "32", "-analyzeduration", "1",
                                                  "-f", "s16le", "-sample_rate", "48000",
                                                  "-ch_layout", "stereo", "-i", "pipe:0"],
                                                 stdin=subprocess.PIPE, stderr=log,
                                                 creationflags=flags)
                        processes.append(sound)
                        threading.Thread(target=self.pump_audio, args=(audio.stdout, sound.stdin, stop, peaks, volume),
                                         daemon=True).start()
                    start = time.monotonic()
                if stop.is_set() or stop.wait(max(0, start+index/fps-time.monotonic())):
                    break
                if frames.full():
                    try:
                        frames.get_nowait()
                    except queue.Empty:
                        pass
                frames.put_nowait((index, raw))
                index += 1
            if start is not None and error is None:
                stop.wait(max(0, start+index/fps-time.monotonic()))
        except OSError as exc:
            error = str(exc)
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.kill()
                process.wait()
                if process.stdout:
                    process.stdout.close()
            if log is not None:
                log.close()
                try:
                    if log_path.stat().st_size:
                        error = f"{error or 'Ошибка воспроизведения.'} Лог: {log_path}"
                    else:
                        log_path.unlink()
                except OSError:
                    pass
            while not stop.is_set():
                try:
                    frames.put((None, error), timeout=.05)
                    break
                except queue.Full:
                    continue

    def check_playback(self, stop):
        if self.playback is None or self.playback[0] is not stop:
            return
        _, frames, start, fps, dimensions = self.playback
        try:
            level = self.audio_peaks.get_nowait()
        except queue.Empty:
            level = self.level_meter["value"]*.94
        self.level_meter.configure(value=level)
        try:
            index, raw = frames.get_nowait()
        except queue.Empty:
            self.after(12, self.check_playback, stop)
            return
        if index is None:
            self.stop_playback()
            if raw:
                self.show_status(raw)
            elif self.loop.get():
                self.set_cursor(self.edit_range()[0])
                self.preview()
            else:
                self.set_cursor(self.duration())
            return
        self.frame_image = Image.frombytes("RGB", dimensions, raw)
        self.paint_frame()
        self.update_cursor(start+index/fps)
        self.after(12, self.check_playback, stop)

    def stop_playback(self, refresh=True):
        if self.reverse_job is not None:
            self.after_cancel(self.reverse_job)
            self.reverse_job = None
        if self.playback is None:
            return
        self.playback[0].set()
        self.playback = None
        if refresh:
            self.level_meter.configure(value=0)
            self.level_meter.pack_forget()
            self.preview_btn.configure(image=self.icon_image("play"))
            self.frame_key = None
            self.request_frame()

    @staticmethod
    def pump_audio(source, destination, stop, peaks, volume):
        try:
            while not stop.is_set():
                chunk = source.read(3840)
                if not chunk:
                    break
                destination.write(chunk)
                destination.flush()
                amplitude = max(map(abs, array("h", chunk)), default=0)/32768
                try:
                    peaks.get_nowait()
                except queue.Empty:
                    pass
                peaks.put_nowait(100*math.sqrt(amplitude*volume/100))
        except (OSError, ValueError):
            pass
        finally:
            try:
                destination.close()
            except OSError:
                pass

    def export(self):
        if (not self.project.clips or not self.ensure()
                or not self.compatible_ffmpeg()):
            return
        self.stop_playback()
        options = ExportDialog(self).result
        if not options:
            return
        extension = "."+options["format"].lower()
        dst = filedialog.asksaveasfilename(defaultextension=extension,
                                           filetypes=[(options["format"], "*"+extension)])
        if not dst:
            return
        if Path(dst).suffix.lower() != extension:
            dst = str(Path(dst).with_suffix(extension))
            if Path(dst).exists() and not messagebox.askyesno("Экспорт", f"Заменить файл {Path(dst).name}?"):
                return
        if any(os.path.exists(dst) and os.path.samefile(dst, p) for p in self.project.media if os.path.exists(p)):
            return messagebox.showwarning("Экспорт", "Выбери имя, отличное от исходного файла.")
        if self.project_path and Path(dst).resolve() == Path(self.project_path).resolve():
            return messagebox.showwarning("Экспорт", "Выбери имя, отличное от файла проекта.")
        previous = self.settings.get("montage_export", {})
        saved = {k: v for k, v in options.items() if k not in ("in", "out", "profile")}
        if options["format"] != "MP4":
            for key in ("size", "fps"):
                saved[key] = previous.get(key, saved[key])
        self.settings["montage_export"] = saved
        if self.save_settings:
            self.save_settings()
        start, end = options["in"], options["out"]
        clips = export_range(self.output_clips(), start, end)
        duration = end-start
        stream = "audio" if options["format"] in ("MP3", "WAV") else None
        args = [self.find(), "-progress", "pipe:1", "-nostats",
                *render_args(clips, options["size"], options["fps"], duration=duration,
                             stream=stream, export_options=options)]
        if self.export_task:
            if dst == self.export_task["destination"] or any(job[1] == dst for job in self.export_queue):
                return self.show_status("Этот путь уже занят заданием экспорта.")
            self.export_queue.append((args, dst, options, duration))
            return self.show_status(f"Добавлено в очередь. Ожидают: {len(self.export_queue)}")
        self.start_export(args, dst, options, duration)

    def start_export(self, args, dst, options, duration):
        task = {"stop": False, "process": None, "published": False, "destination": dst}
        self.export_task = task
        self.cancel_btn.state(["!disabled"])
        self.export_progress.configure(value=0)
        self.export_row.pack(side="right", ipadx=8)
        self.show_status(f"Экспорт {options['format']}…", persistent=True)
        task["worker"] = threading.Thread(target=self.write_movie, args=(args, dst, task, options), daemon=True)
        task["worker"].start()
        self.after(100, self.check_export, duration)

    def cancel_export(self, refresh=True):
        task = self.export_task
        if task is None:
            return
        with self.export_lock:
            if task["published"]:
                return
            task["stop"] = True
            process = task["process"]
            if process is not None and process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    pass
        if refresh:
            self.cancel_btn.state(["disabled"])
            self.show_status("Отмена экспорта…", persistent=True)

    def write_movie(self, args, dst, task, options):
        tmp = None
        log_path = None
        result = ("error", "Не удалось запустить FFmpeg.")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            with tempfile.NamedTemporaryFile(dir=os.path.dirname(dst), suffix=Path(dst).suffix,
                                             delete=False) as file:
                tmp = file.name
            log_path = self.log_file("export")
            with log_path.open("w+b") as errors:
                with self.export_lock:
                    if task["stop"]:
                        return
                    process = subprocess.Popen(args+[tmp], stdout=subprocess.PIPE, stderr=errors,
                                               text=True, encoding="utf-8", errors="replace",
                                               creationflags=flags)
                    task["process"] = process
                with process:
                    for line in process.stdout:
                        key, _, value = line.strip().partition("=")
                        if key == "out_time_us" and value.lstrip("-").isdigit():
                            self.results.put(("progress", int(value)/1_000_000))
                    code = process.wait()
                with self.export_lock:
                    if task["stop"]:
                        return
                    if not code and os.path.getsize(tmp):
                        os.replace(tmp, dst)
                        task["published"] = True
                        result = ("done", dst)
                    else:
                        errors.seek(0, os.SEEK_END)
                        errors.seek(max(0, errors.tell()-3500))
                        details = errors.read().decode("utf-8", "replace").strip()
                        hardware = options["format"] == "MP4" and ENCODERS[options["encoder"]] != "libx264"
                        message = ("Аппаратное кодирование могло не запуститься. "
                                   "Проверь поддержку выбранного кодировщика или выбери ПО · H.264.\n\n"
                                   if hardware else "")
                        result = ("error", message + (details or f"Код FFmpeg: {code}") +
                                  f"\n\nПолный лог: {log_path}")
        except OSError as exc:
            result = ("error", str(exc))
        finally:
            if log_path and (task["stop"] or task["published"]):
                try:
                    if log_path.stat().st_size == 0:
                        log_path.unlink()
                except OSError:
                    pass
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError as exc:
                    result = ("error", str(exc))
            self.results.put(("cancelled", None) if task["stop"] else result)

    def check_export(self, duration):
        while True:
            try:
                status, value = self.results.get_nowait()
            except queue.Empty:
                self.after(100, self.check_export, duration)
                return
            if status != "progress":
                break
            self.export_progress.configure(value=min(99.9, max(0, value/duration*100)))
        self.export_task = None
        self.export_row.pack_forget()
        self.export_btn.state(["!disabled"])
        if status == "done":
            self.latest_output = value
            self.show_output.pack(side="right", padx=8)
            self.show_status(f"Готово: {value}")
        elif status == "cancelled":
            self.show_status("Экспорт отменён.")
        else:
            self.show_status("Ошибка экспорта.")
            messagebox.showerror("Экспорт", value)
        if self.export_task is None and self.export_queue:
            self.start_export(*self.export_queue.pop(0))

    def reveal_output(self):
        path = getattr(self, "latest_output", None)
        if path:
            try:
                if os.name == "nt":
                    subprocess.Popen(["explorer.exe", f"/select,{os.path.normpath(path)}"])
                else:
                    subprocess.Popen(["xdg-open", str(Path(path).parent)])
            except OSError as exc:
                self.show_status(str(exc))
