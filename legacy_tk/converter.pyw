"""Конвертер изображений, видео и аудио + редактор тегов музыки + загрузка по ссылке.
Зависимости: pip install pillow
Опционально:
  tkinterdnd2  — перетаскивание файлов
  pillow-heif  — HEIC
  mutagen      — редактор тегов музыки (как Mp3tag)
  yt-dlp       — аудио со страниц YouTube, SoundCloud и т.п. (прямые ссылки работают и без него)
Для видео/аудио нужен ffmpeg (ищется сам: рядом с файлом, в PATH, реестре, WinGet и т.д.).
"""
import io
import os
import re
import sys
import threading
import tkinter as tk
from functools import partial
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from core.images import Image
except ImportError:
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror("Ошибка", "Установи Pillow:\n\npip install pillow")
    raise SystemExit

try:
    from PIL import ImageTk
except Exception:
    ImageTk = None

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    HAS_DND = True
except Exception:
    HAS_DND = False

from core.download import (
    Stopped, default_downloads, dl_audio, dl_image, err_text, fetch_image_bytes, have_ytdlp, parse_urls,
)
from core.catalog import CONVERSIONS
from core.ffmpeg import ensure_ffmpeg as resolve_ffmpeg
from core.ffmpeg import find_ffmpeg, probe
from core.images import IMG_FORMATS, IMG_IN
from core.job import Job
from core.media import AUD_FORMATS, SIZES
from core.preview import PW, build_cover_preview, load_preview
from core.settings import SETTINGS, load_settings, save_settings
from core.tags import (
    HAS_MUTAGEN, KEEP, TAG_EXT, TAG_FIELDS, TAG_KEYS, cover_bytes, img_mime,
    name_from_tags, pattern_to_regex, read_cover, read_tags, write_tags,
)
from core.util import human, plural, unique_path
from legacy_tk.ui_theme import COLORS

BG, SURFACE, SURFACE2, HOVER = (COLORS[k] for k in ("window", "surface", "surface_raised", "hover"))
ACCENT, ACCENT_H, ACCENT_D = (COLORS[k] for k in ("accent", "accent_hover", "accent_pressed"))
TEXT, MUTED = COLORS["text"], COLORS["muted_text"]
BORDER, OK, WARN = COLORS["border"], COLORS["ok"], COLORS["warning"]
FONT = ("Segoe UI", 10)
FONT_B = ("Segoe UI", 10, "bold")


def setup_style(root):
    root.configure(bg=BG)
    root.option_add("*TCombobox*Listbox.background", SURFACE2)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", FONT)
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=BG, foreground=TEXT, font=FONT)
    s.configure("TFrame", background=BG)
    s.configure("TLabel", background=BG, foreground=TEXT)
    s.configure("TCombobox", fieldbackground=SURFACE2, background=SURFACE2, foreground=TEXT,
                arrowcolor=TEXT, bordercolor=SURFACE2, lightcolor=SURFACE2, darkcolor=SURFACE2,
                selectbackground=SURFACE2, selectforeground=TEXT, padding=4)
    s.map("TCombobox", fieldbackground=[("readonly", SURFACE2)], foreground=[("readonly", TEXT)],
          selectbackground=[("readonly", SURFACE2)], selectforeground=[("readonly", TEXT)],
          background=[("active", HOVER)], bordercolor=[("focus", ACCENT)])
    s.configure("TEntry", fieldbackground=SURFACE2, foreground=TEXT, insertcolor=TEXT,
                bordercolor=SURFACE2, lightcolor=SURFACE2, darkcolor=SURFACE2, padding=4)
    s.map("TEntry", bordercolor=[("focus", ACCENT)],
          fieldbackground=[("disabled", SURFACE)], foreground=[("disabled", MUTED)])
    s.configure("Horizontal.TScale", background=ACCENT, troughcolor=SURFACE2, bordercolor=BG,
                lightcolor=ACCENT, darkcolor=ACCENT, gripcount=0)
    s.map("Horizontal.TScale", background=[("active", ACCENT_H)])
    s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=SURFACE2,
                bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT, thickness=4)
    s.configure("Vertical.TScrollbar", background=SURFACE2, troughcolor=SURFACE, bordercolor=SURFACE,
                arrowcolor=MUTED, lightcolor=SURFACE2, darkcolor=SURFACE2)
    s.map("Vertical.TScrollbar", background=[("active", HOVER)])
    s.configure("Horizontal.TScrollbar", background=SURFACE2, troughcolor=SURFACE, bordercolor=SURFACE,
                arrowcolor=MUTED, lightcolor=SURFACE2, darkcolor=SURFACE2)
    s.map("Horizontal.TScrollbar", background=[("active", HOVER)])
    for n in ("TButton", "TMenubutton"):
        s.configure(n, background=SURFACE2, foreground=TEXT, bordercolor=SURFACE2, lightcolor=SURFACE2,
                    darkcolor=SURFACE2, focuscolor=SURFACE2, relief="flat", padding=(8, 5))
        s.map(n, background=[("pressed", ACCENT), ("active", HOVER)])
    s.configure("TCheckbutton", background=BG, foreground=TEXT)
    s.configure("Sash", sashthickness=5, gripcount=0, background=BG)
    s.configure("TNotebook", background=BG, bordercolor=BG, lightcolor=BG, darkcolor=BG, tabmargins=(0, 0, 0, 0))
    s.configure("TNotebook.Tab", background=SURFACE, foreground=MUTED, bordercolor=SURFACE,
                lightcolor=SURFACE, darkcolor=SURFACE, padding=(10, 4))
    s.map("TNotebook.Tab", background=[("selected", SURFACE2)], foreground=[("selected", TEXT)])
    s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    s.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=TEXT,
                bordercolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE, rowheight=28, borderwidth=0)
    s.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", "#ffffff")])
    s.configure("Treeview.Heading", background=SURFACE2, foreground=TEXT, relief="flat", padding=4,
                bordercolor=SURFACE2, lightcolor=SURFACE2, darkcolor=SURFACE2)
    s.map("Treeview.Heading", background=[("active", HOVER)])


def dark_titlebar(root):
    try:
        import ctypes
        root.update()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        val = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4)
    except Exception:
        pass


class Tooltip:
    """Всплывающая подсказка при наведении."""
    def __init__(self, widget, text):
        self.w, self.text, self.tip, self.job = widget, text, None, None
        widget.bind("<Enter>", self.schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<Button-1>", self.hide, add="+")

    def schedule(self, _=None):
        self.hide()
        self.job = self.w.after(500, self.show)

    def show(self):
        x, y = self.w.winfo_rootx() + 8, self.w.winfo_rooty() + self.w.winfo_height() + 6
        self.tip = tk.Toplevel(self.w)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg=SURFACE2, fg=TEXT, font=("Segoe UI", 9), padx=8, pady=4,
                 highlightthickness=1, highlightbackground=BORDER).pack()

    def hide(self, _=None):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


class Btn(tk.Label):
    """Плоская кнопка: hover, нажатие, фокус с клавиатуры (Tab, Enter, Пробел), подсказка."""
    def __init__(self, master, text, command, accent=False, tip=None, **kw):
        self.base = ACCENT if accent else SURFACE2
        self.hov = ACCENT_H if accent else HOVER
        self.press = ACCENT_D if accent else SURFACE
        self.fg = "#ffffff" if accent else TEXT
        self.cmd, self.enabled = command, True
        super().__init__(master, text=text, bg=self.base, fg=self.fg,
                         font=("Segoe UI", 10, "bold") if accent else FONT, padx=14, pady=6,
                         cursor="hand2", takefocus=True, highlightthickness=1,
                         highlightbackground=self.base, highlightcolor=TEXT, **kw)
        self.bind("<Enter>", lambda e: self.enabled and self.config(bg=self.hov, highlightbackground=self.hov))
        self.bind("<Leave>", lambda e: self.paint_idle())
        self.bind("<ButtonPress-1>", lambda e: self.enabled and self.config(bg=self.press))
        self.bind("<ButtonRelease-1>", self.on_release)
        for k in ("<Return>", "<space>"):
            self.bind(k, lambda e: self.enabled and self.cmd())
        if tip:
            Tooltip(self, tip)

    def paint_idle(self):
        c = self.base if self.enabled else SURFACE
        self.config(bg=c, highlightbackground=c)

    def on_release(self, e):
        if not self.enabled:
            return
        inside = 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height()
        self.config(bg=self.hov if inside else self.base)
        if inside:
            self.cmd()

    def set_enabled(self, v):
        self.enabled = v
        self.config(fg=self.fg if v else MUTED, cursor="hand2" if v else "arrow")
        self.paint_idle()


class Card(tk.Frame):
    """Большая кнопка-карточка для стартового экрана: рамка-акцент при наведении, управление с клавиатуры."""
    def __init__(self, master, icon, title, sub, command, compact=False):
        super().__init__(master, bg=SURFACE, cursor="hand2", padx=14, pady=10 if compact else 18,
                         highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
                         takefocus=True)
        self.cmd = command
        ic = tk.Label(self, text=icon, font=("Segoe UI Emoji", 18 if compact else 28), bg=SURFACE, fg=ACCENT)
        t = tk.Label(self, text=title, font=("Segoe UI", 11 if compact else 12, "bold"), bg=SURFACE, fg=TEXT)
        sb = tk.Label(self, text=sub, font=("Segoe UI", 8), bg=SURFACE, fg=MUTED, justify="center")
        self.items = [ic, t, sb]
        if compact:
            ic.grid(row=0, column=0, rowspan=2, padx=(0, 12))
            t.grid(row=0, column=1, sticky="w")
            sb.grid(row=1, column=1, sticky="w")
            sb.config(justify="left")
        else:
            ic.pack()
            t.pack(pady=(4, 0))
            sb.pack(pady=(2, 0))
        for w in [self] + self.items:
            w.bind("<Enter>", lambda e: self.paint(SURFACE2, ACCENT))
            w.bind("<Leave>", lambda e: self.paint(SURFACE, BORDER))
            w.bind("<Button-1>", lambda e: self.cmd())
        self.bind("<FocusIn>", lambda e: self.paint(SURFACE2, ACCENT))
        self.bind("<FocusOut>", lambda e: self.paint(SURFACE, BORDER))
        for k in ("<Return>", "<space>"):
            self.bind(k, lambda e: self.cmd())

    def paint(self, c, border):
        self.config(bg=c, highlightbackground=border)
        for w in self.items:
            w.config(bg=c)


class Slider(tk.Canvas):
    """Простой плоский ползунок 1–100, связан с IntVar."""
    def __init__(self, master, var, width=150):
        super().__init__(master, width=width, height=22, bg=BG, highlightthickness=0, cursor="hand2")
        self.var, self.w = var, width
        self.bind("<Button-1>", self.set_x)
        self.bind("<B1-Motion>", self.set_x)
        var.trace_add("write", lambda *a: self.draw())
        self.draw()

    def draw(self):
        self.delete("all")
        try:
            v = max(1, min(100, int(self.var.get())))
        except Exception:
            v = 1
        x = 8 + (self.w - 16) * (v - 1) / 99
        self.create_line(8, 11, self.w - 8, 11, fill=SURFACE2, width=4, capstyle="round")
        self.create_line(8, 11, x, 11, fill=ACCENT, width=4, capstyle="round")
        self.create_oval(x - 7, 4, x + 7, 18, fill=TEXT, outline="")

    def set_x(self, e):
        v = round(1 + (e.x - 8) / (self.w - 16) * 99)
        self.var.set(max(1, min(100, v)))


def separator(master, pady=0):
    f = tk.Frame(master, bg=BORDER, height=1)
    f.pack(fill="x", pady=pady)
    return f


def ask_string(root, title, prompt, initial=""):
    """Маленький диалог ввода строки в тёмной теме."""
    d = tk.Toplevel(root)
    d.title(title)
    d.configure(bg=BG)
    d.transient(root)
    d.resizable(False, False)
    res = {"v": None}
    tk.Label(d, text=prompt, bg=BG, fg=TEXT, font=FONT).pack(padx=16, pady=(14, 6), anchor="w")
    var = tk.StringVar(value=initial)
    e = ttk.Entry(d, textvariable=var, width=58)
    e.pack(padx=16, ipady=2)
    row = tk.Frame(d, bg=BG)
    row.pack(pady=12, padx=16, anchor="e")

    def ok(*_):
        res["v"] = var.get().strip()
        d.destroy()

    Btn(row, "Отмена", d.destroy).pack(side="left", padx=(0, 6))
    Btn(row, "OK", ok, accent=True).pack(side="left")
    e.bind("<Return>", ok)
    d.bind("<Escape>", lambda ev: d.destroy())
    d.update_idletasks()
    x = root.winfo_rootx() + (root.winfo_width() - d.winfo_width()) // 2
    y = root.winfo_rooty() + (root.winfo_height() - d.winfo_height()) // 3
    d.geometry(f"+{max(x, 0)}+{max(y, 0)}")
    dark_titlebar(d)
    d.grab_set()
    e.focus_set()
    e.selection_range(0, "end")
    d.wait_window()
    return res["v"]




def select_ffmpeg():
    if messagebox.askyesno("ffmpeg не найден", "Не удалось найти ffmpeg.\nУказать ffmpeg.exe вручную?"):
        return filedialog.askopenfilename(title="Выбери ffmpeg.exe",
                                           filetypes=[("ffmpeg", "ffmpeg.exe"), ("Все", "*.*")])
    return None


def ensure_ffmpeg():
    return resolve_ffmpeg(select_ffmpeg)


class Panel(tk.Frame):
    def __init__(self, master, root, name, title, formats, in_ext, convert, estimator,
                 default, default_q, media, on_back, extra=None):
        super().__init__(master, bg=BG)
        self.root, self.name, self.formats, self.in_ext = root, name, formats, in_ext
        self.convert, self.estimator, self.media, self.extra = convert, estimator, media, extra
        self._cv_key = None
        self.files, self.job = [], Job()
        self.pv_path, self.pv_cache, self.photo = None, {}, None
        self.est_gen, self._est_job, self._save_job = 0, None, None

        cfg = SETTINGS.get(name, {})
        self.fmt = tk.StringVar(value=cfg.get("fmt") if cfg.get("fmt") in formats else default)
        try:
            q0 = max(1, min(100, int(cfg.get("q", default_q))))
        except Exception:
            q0 = default_q
        self.q = tk.IntVar(value=q0)
        self.out = tk.StringVar(value=cfg.get("out", ""))
        self.cover = tk.StringVar(value=cfg.get("cover", ""))
        self.size = tk.StringVar(value=cfg.get("size") if cfg.get("size") in SIZES else "1280×720")

        head = tk.Frame(self, bg=BG, padx=10, pady=8)
        head.pack(fill="x")
        Btn(head, "←", on_back).pack(side="left")
        tk.Label(head, text=title, bg=BG, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(side="left", padx=10)
        ttk.Combobox(head, textvariable=self.fmt, values=list(formats), width=7,
                     state="readonly").pack(side="right")
        tk.Label(head, text="конвертировать в", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="right", padx=6)
        self.on_back = on_back
        self.root.bind("<Control-o>", lambda e: self.winfo_ismapped() and self.add(), add="+")
        self.root.bind("<Escape>", lambda e: self.winfo_ismapped() and not self.stopbtn.enabled
                       and self.on_back(), add="+")

        mid = tk.Frame(self, bg=SURFACE, padx=2, pady=2)
        mid.pack(fill="both", expand=True, padx=10, pady=(10, 0))
        mid.columnconfigure(0, weight=1)
        mid.rowconfigure(0, weight=1)
        lw = tk.Frame(mid, bg=SURFACE)
        lw.grid(row=0, column=0, sticky="nsew")
        self.lb = tk.Listbox(lw, selectmode="extended", activestyle="none", bg=SURFACE, fg=TEXT,
                             selectbackground=ACCENT, selectforeground="#ffffff", bd=0,
                             highlightthickness=0, font=FONT, exportselection=False)
        sb = ttk.Scrollbar(lw, command=self.lb.yview)
        self.lb.config(yscrollcommand=sb.set)
        self.lb.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=4)
        sb.pack(side="right", fill="y")
        self.lb.bind("<Delete>", lambda e: self.remove_selected())
        self.lb.bind("<Control-a>", lambda e: (self.lb.select_set(0, "end"), "break")[1])
        self.lb.bind("<Button-1>", self.on_lb_click)
        self.lb.bind("<<ListboxSelect>>", self.update_preview)
        hint = ("Перетащи файлы сюда\nили нажми, чтобы выбрать" if HAS_DND
                else "Нажми, чтобы выбрать файлы")
        self.hint = tk.Label(self.lb, text=hint, bg=SURFACE, fg=MUTED, font=("Segoe UI", 11),
                             cursor="hand2", justify="center")
        self.hint.bind("<Button-1>", lambda e: self.add())
        if HAS_DND:
            self.lb.drop_target_register(DND_FILES)
            self.lb.dnd_bind("<<Drop>>", lambda e: self.add_paths(self.root.tk.splitlist(e.data)))

        self.pv = tk.Frame(mid, bg=SURFACE, width=PW + 16)
        self.pv.pack_propagate(False)
        self.pv.grid(row=0, column=1, sticky="ns")
        self.pv_cap = tk.Label(self.pv, bg=SURFACE, fg=MUTED, font=("Segoe UI", 8), wraplength=PW, pady=6)
        self.pv_cap.pack(side="bottom")
        self.pv_img = tk.Label(self.pv, bg=SURFACE, fg=MUTED, font=("Segoe UI", 20))
        self.pv_img.pack(fill="both", expand=True)

        self.info = tk.Label(self, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9), anchor="w")
        self.info.pack(fill="x", padx=12, pady=(6, 0))

        tools = tk.Frame(self, bg=BG, padx=10, pady=6)
        tools.pack(fill="x")
        Btn(tools, "Добавить", self.add, tip="Ctrl+O").pack(side="left")
        self.clear_btn = Btn(tools, "Очистить", self.clear)
        self.clear_btn.pack(side="left", padx=6)
        self.qval = tk.StringVar()
        tk.Label(tools, textvariable=self.qval, bg=BG, fg=TEXT, width=4, anchor="e",
                 font=FONT_B).pack(side="right")
        Slider(tools, self.q).pack(side="right", padx=6)
        tk.Label(tools, text="Качество звука" if extra else "Качество", bg=BG, fg=MUTED).pack(side="right", padx=(10, 0))
        self.q.trace_add("write", lambda *a: self.qval.set(f"{self.q.get()}%"))
        self.qval.set(f"{self.q.get()}%")

        if extra == "cover":
            cv = tk.Frame(self, bg=BG, padx=10)
            cv.pack(fill="x", pady=(0, 6))
            tk.Label(cv, text="Картинка", bg=BG, fg=MUTED).pack(side="left", padx=(0, 6))
            ttk.Entry(cv, textvariable=self.cover).pack(side="left", fill="x", expand=True, ipady=2)
            Btn(cv, "Выбрать", self.pick_cover).pack(side="left", padx=(6, 0))
            ttk.Combobox(cv, textvariable=self.size, values=list(SIZES), width=10,
                         state="readonly").pack(side="left", padx=(6, 0))

        outrow = tk.Frame(self, bg=BG, padx=10)
        outrow.pack(fill="x")
        tk.Label(outrow, text="Сохранять в", bg=BG, fg=MUTED).pack(side="left", padx=(0, 8))
        oe = ttk.Entry(outrow, textvariable=self.out)
        oe.pack(side="left", fill="x", expand=True, ipady=2)
        Tooltip(oe, "Пусто — рядом с исходным файлом")
        Btn(outrow, "Папка…", self.pick_out).pack(side="left", padx=(6, 0))

        bot = tk.Frame(self, bg=BG, padx=10, pady=12)
        bot.pack(fill="x")
        self.btn = Btn(bot, "Конвертировать", self.start, accent=True)
        self.btn.pack(side="left")
        self.status = tk.Label(bot, text="", anchor="e", bg=BG, fg=MUTED, font=FONT_B)
        self.status.pack(side="right")
        self.runbox = tk.Frame(bot, bg=BG)
        self.stopbtn = Btn(self.runbox, "Стоп", self.do_stop)
        self.stopbtn.pack(side="left", padx=(8, 0))
        self.stopbtn.set_enabled(False)
        self.pb = ttk.Progressbar(self.runbox, maximum=1000)
        self.pb.pack(side="left", padx=10, fill="x", expand=True)

        self.fmt.trace_add("write", self.on_opts)
        self.q.trace_add("write", self.on_opts)
        self.out.trace_add("write", lambda *a: self.schedule_save())
        self.cover.trace_add("write", self.on_opts)
        self.size.trace_add("write", self.on_opts)
        self.refresh()

    # --- настройки / оценка размера ---
    def on_opts(self, *a):
        self.schedule_save()
        self.schedule_est()
        if self.extra:
            self.update_preview()

    def schedule_save(self):
        if self._save_job:
            self.after_cancel(self._save_job)
        self._save_job = self.after(500, self.save_cfg)

    def save_cfg(self):
        SETTINGS[self.name] = {"fmt": self.fmt.get(), "q": self.q.get(), "out": self.out.get(),
                              "cover": self.cover.get(), "size": self.size.get()}
        save_settings()

    def schedule_est(self):
        if self._est_job:
            self.after_cancel(self._est_job)
        self._est_job = self.after(400, self.run_est)

    def run_est(self):
        self.est_gen += 1
        gen = self.est_gen
        n = len(self.files)
        if not n:
            self.info.config(text="")
            return
        base = f"{n} {plural(n)}"
        self.info.config(text=base + " · считаю размер…")
        files, key, q = list(self.files), self.fmt.get(), self.q.get()

        def job():
            try:
                total = self.estimator(files, key, q, lambda: gen == self.est_gen)
            except Exception:
                total = None
            if gen != self.est_gen:
                return
            txt = base + (f" · после конвертации ≈ {human(total)}" if total else "")
            self.root.after(0, self.info.config, {"text": txt})
        threading.Thread(target=job, daemon=True).start()

    # --- список файлов ---
    def refresh(self):
        self.lb.delete(0, "end")
        for f in self.files:
            self.lb.insert("end", "  " + os.path.basename(f))
        if self.files:
            self.hint.place_forget()
        else:
            self.hint.place(relx=.5, rely=.5, anchor="center")
        self.btn.set_enabled(bool(self.files))
        self.clear_btn.set_enabled(bool(self.files))
        if self.files or self.extra:
            self.pv.grid()
            self.update_preview()
        else:
            self.pv.grid_remove()
            self.pv_path = None
        self.schedule_est()

    def collect(self, paths):
        for p in paths:
            if os.path.isdir(p):
                self.collect(os.path.join(p, n) for n in sorted(os.listdir(p)))
            elif os.path.isfile(p) and p not in self.files and p.lower().endswith(self.in_ext):
                self.files.append(p)

    def add_paths(self, paths):
        self.collect(paths)
        self.refresh()

    def add(self):
        ft = " ".join("*" + e for e in self.in_ext)
        self.add_paths(filedialog.askopenfilenames(filetypes=[("Файлы", ft), ("Все", "*.*")]))

    def on_lb_click(self, e):
        """Клик по пустому месту списка открывает выбор файлов."""
        if not self.files:
            self.add()
            return "break"
        last = self.lb.bbox(len(self.files) - 1)
        if last and e.y > last[1] + last[3]:
            self.add()
            return "break"

    def remove_selected(self):
        for i in reversed(self.lb.curselection()):
            del self.files[i]
        self.refresh()

    def clear(self):
        self.files.clear()
        self.refresh()

    def pick_out(self):
        d = filedialog.askdirectory()
        if d:
            self.out.set(d)

    # --- превью ---
    def pick_cover(self):
        ft = " ".join("*" + e for e in IMG_IN)
        p = filedialog.askopenfilename(filetypes=[("Изображения", ft), ("Все", "*.*")])
        if p:
            self.cover.set(p)

    def update_preview(self, *_):
        if self.extra:
            key = (self.cover.get().strip(), self.size.get())
            if key != self._cv_key:
                self._cv_key = key
                im, cap = build_cover_preview(*key)
                self.pv_path = "__cover__"
                self.set_preview("__cover__", im, cap)
            return
        if not self.files:
            return
        sel = self.lb.curselection()
        idx = sel[0] if sel and sel[0] < len(self.files) else 0
        path = self.files[idx]
        if path == self.pv_path:
            return
        self.pv_path = path
        if path in self.pv_cache:
            self.set_preview(path, *self.pv_cache[path])
            return
        self.pv_img.config(image="", text="…")
        self.pv_cap.config(text="")
        threading.Thread(target=self.pv_job, args=(path,), daemon=True).start()

    def pv_job(self, path):
        try:
            res = load_preview(path)
        except Exception:
            res = (None, "", False)
        self.pv_cache[path] = res
        self.root.after(0, self.set_preview, path, *res)

    def set_preview(self, path, im, cap, audio=False):
        if path != self.pv_path:
            return
        if im is not None and ImageTk:
            self.photo = ImageTk.PhotoImage(im)
            self.pv_img.config(image=self.photo, text="")
        else:
            self.photo = None
            self.pv_img.config(image="", text="♪" if audio else "нет превью")
        self.pv_cap.config(text=cap)

    # --- конвертация ---
    def do_stop(self):
        self.job.cancel()

    def start(self):
        if not self.files or not self.btn.enabled:
            return
        if self.media and not find_ffmpeg():
            if not ensure_ffmpeg():
                return
            self.schedule_est()
        key, quality = self.fmt.get(), self.q.get()
        convert = self.convert
        if self.extra == "cover":
            convert = partial(convert, size=SIZES[self.size.get()], cover=self.cover.get().strip())
        self.job = Job()
        self.btn.set_enabled(False)
        self.stopbtn.set_enabled(True)
        self.pb.config(value=0)
        self.runbox.pack(side="left", fill="x", expand=True)
        threading.Thread(target=self.work, daemon=True, args=(
            list(self.files), self.out.get().strip(), key, quality, convert, self.job,
        )).start()

    def work(self, files, outdir, key, quality, convert, job):
        ext = self.formats[key][0]
        n, errors = len(files), []
        for i, src in enumerate(files):
            if job.stop:
                break
            self.root.after(0, self.status.config, {"text": f"{i + 1} из {n}", "fg": MUTED})
            prog = lambda f, i=i: self.root.after(0, self.pb.config, {"value": (i + f) / n * 1000})
            try:
                d = outdir or os.path.dirname(src)
                os.makedirs(d, exist_ok=True)
                name = os.path.splitext(os.path.basename(src))[0] + ext
                convert(src, unique_path(os.path.join(d, name)), key, quality, job, prog)
            except Exception as ex:
                errors.append(f"{os.path.basename(src)}: {ex}")
            prog(1.0)
        self.root.after(0, self.done, errors)

    def done(self, errors):
        self.btn.set_enabled(bool(self.files))
        self.stopbtn.set_enabled(False)
        self.runbox.pack_forget()
        self.status.config(text="Остановлено" if self.job.stop else ("Есть ошибки" if errors else "Готово"),
                           fg=WARN if errors else (MUTED if self.job.stop else OK))
        if errors:
            messagebox.showwarning("Ошибки", "\n".join(errors[:10]))


# ---------- скачивание по ссылке ----------
class DownloadPanel(tk.Frame):
    MODES = {"Изображения": "img", "Аудио": "aud"}

    def __init__(self, master, root, on_back):
        super().__init__(master, bg=BG)
        self.root = root
        self.job, self.running = Job(), False
        self._save_job = None
        cfg = SETTINGS.get("dl", {})
        self.mode_name = tk.StringVar(value=cfg.get("mode") if cfg.get("mode") in self.MODES else "Изображения")
        self.last = {"img": cfg.get("fmt_img") if cfg.get("fmt_img") in IMG_FORMATS else "PNG",
                     "aud": cfg.get("fmt_aud") if cfg.get("fmt_aud") in AUD_FORMATS else "MP3"}
        try:
            q0 = max(1, min(100, int(cfg.get("q", 85))))
        except Exception:
            q0 = 85
        self.q = tk.IntVar(value=q0)
        self.out = tk.StringVar(value=cfg.get("out") or default_downloads())
        self.formats = IMG_FORMATS
        self.fmt = tk.StringVar()

        head = tk.Frame(self, bg=BG, padx=10, pady=8)
        head.pack(fill="x")
        Btn(head, "←", on_back).pack(side="left")
        tk.Label(head, text="Скачать по ссылке", bg=BG, fg=TEXT,
                 font=("Segoe UI", 12, "bold")).pack(side="left", padx=10)
        self.fmt_cb = ttk.Combobox(head, textvariable=self.fmt, values=list(IMG_FORMATS), width=7,
                                   state="readonly")
        self.fmt_cb.pack(side="right")
        tk.Label(head, text="в формат", bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(side="right", padx=6)
        mode_cb = ttk.Combobox(head, textvariable=self.mode_name, values=list(self.MODES), width=12,
                               state="readonly")
        mode_cb.pack(side="right")
        self.root.bind("<Escape>", lambda e: self.winfo_ismapped() and not self.running and on_back(), add="+")

        box = tk.Frame(self, bg=SURFACE, padx=2, pady=2)
        box.pack(fill="both", expand=True, padx=10, pady=(10, 0))
        self.txt = tk.Text(box, height=6, bg=SURFACE, fg=TEXT, insertbackground=TEXT,
                           selectbackground=ACCENT, selectforeground="#ffffff", bd=0,
                           highlightthickness=0, font=FONT, wrap="none", undo=True, padx=8, pady=6)
        sb = ttk.Scrollbar(box, command=self.txt.yview)
        self.txt.config(yscrollcommand=sb.set)
        self.txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.hint = tk.Label(self.txt, text="", bg=SURFACE, fg=MUTED, font=FONT, justify="center")
        self.hint.bind("<Button-1>", lambda e: self.txt.focus_set())
        for ev in ("<FocusIn>", "<FocusOut>", "<KeyRelease>", "<<Paste>>", "<<Cut>>"):
            self.txt.bind(ev, lambda e: self.after_idle(self.upd_hint))

        tools = tk.Frame(self, bg=BG, padx=10, pady=6)
        tools.pack(fill="x")
        Btn(tools, "Вставить", self.paste, tip="Ctrl+V").pack(side="left")
        Btn(tools, "Очистить", self.clear).pack(side="left", padx=6)
        qv = tk.Label(tools, text=f"{self.q.get()}%", bg=BG, fg=TEXT, width=4, anchor="e", font=FONT_B)
        qv.pack(side="right")
        Slider(tools, self.q).pack(side="right", padx=6)
        tk.Label(tools, text="Качество", bg=BG, fg=MUTED).pack(side="right", padx=(10, 0))
        self.q.trace_add("write", lambda *a: qv.config(text=f"{self.q.get()}%"))

        qf = tk.Frame(self, bg=SURFACE, padx=2, pady=2)
        qf.pack(fill="x", padx=10)
        self.tree = ttk.Treeview(qf, columns=("url", "status"), show="headings", height=5,
                                 selectmode="browse")
        self.tree.heading("url", text="Ссылка")
        self.tree.heading("status", text="Статус")
        self.tree.column("url", width=380, anchor="w", stretch=True)
        self.tree.column("status", width=210, anchor="w", stretch=False)
        self.tree.pack(fill="x")

        outrow = tk.Frame(self, bg=BG, padx=10, pady=8)
        outrow.pack(fill="x")
        ttk.Entry(outrow, textvariable=self.out).pack(side="left", fill="x", expand=True, ipady=2)
        Btn(outrow, "Папка…", self.pick_out).pack(side="left", padx=(6, 0))

        bot = tk.Frame(self, bg=BG, padx=10, pady=4)
        bot.pack(fill="x", pady=(0, 6))
        self.btn = Btn(bot, "Скачать", self.start, accent=True)
        self.btn.pack(side="left")
        self.stopbtn = Btn(bot, "Стоп", self.do_stop)
        self.stopbtn.pack(side="left", padx=6)
        self.stopbtn.set_enabled(False)
        self.status = tk.Label(bot, text="", width=16, anchor="e", bg=BG, fg=MUTED)
        self.status.pack(side="right")
        self.pb = ttk.Progressbar(bot, maximum=1000)
        self.pb.pack(side="left", padx=8, fill="x", expand=True)

        mode_cb.bind("<<ComboboxSelected>>", self.on_mode)
        self.fmt.trace_add("write", self.on_fmt)
        self.q.trace_add("write", lambda *a: self.schedule_save())
        self.out.trace_add("write", lambda *a: self.schedule_save())
        self.on_mode()

    def mode(self):
        return self.MODES.get(self.mode_name.get(), "img")

    def on_mode(self, *_):
        m = self.mode()
        self.formats = IMG_FORMATS if m == "img" else AUD_FORMATS
        self.fmt_cb.config(values=list(self.formats))
        self.fmt.set(self.last[m])
        if m == "img":
            self.hint.config(text="Вставь ссылки на картинки — по одной на строке\n"
                                  "(можно и на страницу: возьму её главную картинку)")
        else:
            txt = "Вставь ссылки на аудио или видео — по одной на строке"
            if not have_ytdlp():
                txt += "\nПрямые ссылки на файлы работают сразу,\nдля YouTube и т.п. нужен: pip install yt-dlp"
            self.hint.config(text=txt)
        self.upd_hint()
        self.schedule_save()

    def on_fmt(self, *_):
        v = self.fmt.get()
        if v in self.formats:
            self.last[self.mode()] = v
        self.schedule_save()

    def schedule_save(self):
        if self._save_job:
            self.after_cancel(self._save_job)
        self._save_job = self.after(500, self.save_cfg)

    def save_cfg(self):
        SETTINGS["dl"] = {"mode": self.mode_name.get(), "fmt_img": self.last["img"],
                          "fmt_aud": self.last["aud"], "q": self.q.get(), "out": self.out.get()}
        save_settings()

    def upd_hint(self):
        empty = not self.txt.get("1.0", "end").strip()
        try:
            focused = self.focus_get() is self.txt
        except Exception:
            focused = False
        if empty and not focused:
            self.hint.place(relx=.5, rely=.5, anchor="center")
        else:
            self.hint.place_forget()

    def paste(self):
        try:
            s = self.root.clipboard_get()
        except tk.TclError:
            return
        cur = self.txt.get("1.0", "end").strip()
        self.txt.insert("end", ("\n" if cur else "") + s.strip() + "\n")
        self.upd_hint()

    def clear(self):
        if self.running:
            return
        self.txt.delete("1.0", "end")
        self.tree.delete(*self.tree.get_children())
        self.pb.config(value=0)
        self.status.config(text="")
        self.upd_hint()

    def pick_out(self):
        d = filedialog.askdirectory()
        if d:
            self.out.set(d)

    def parse_urls(self):
        return parse_urls(self.txt.get("1.0", "end"))

    def do_stop(self):
        self.job.cancel()

    def start(self):
        if self.running:
            return
        urls = self.parse_urls()
        if not urls:
            self.status.config(text="нет ссылок")
            return
        mode = self.mode()
        if mode == "aud" and not ensure_ffmpeg():
            return
        self.job, self.running = Job(), True
        self.btn.set_enabled(False)
        self.stopbtn.set_enabled(True)
        self.pb.config(value=0)
        self.tree.delete(*self.tree.get_children())
        for i, u in enumerate(urls):
            self.tree.insert("", "end", iid=str(i), values=(u, "в очереди"))
        threading.Thread(target=self.work, daemon=True, args=(
            urls, mode, self.fmt.get(), self.q.get(), self.out.get().strip() or default_downloads(), self.job,
        )).start()

    def set_row(self, i, text):
        iid = str(i)
        if self.tree.exists(iid):
            self.tree.set(iid, "status", text)

    def work(self, urls, mode, key, quality, outdir, job):
        n, bad = len(urls), 0
        for i, url in enumerate(urls):
            if job.stop:
                break
            self.root.after(0, self.status.config, {"text": f"{i + 1}/{n}"})
            self.root.after(0, self.set_row, i, "скачиваю…")
            prog = lambda f, i=i: self.root.after(0, self.pb.config, {"value": (i + f) / n * 1000})
            setst = lambda t, i=i: self.root.after(0, self.set_row, i, t)
            try:
                os.makedirs(outdir, exist_ok=True)
                if mode == "img":
                    dst = dl_image(url, outdir, key, quality, job, prog)
                else:
                    dst = dl_audio(url, outdir, key, quality, job, prog, setst)
                self.root.after(0, self.set_row, i, "✓ " + os.path.basename(dst))
            except Stopped:
                self.root.after(0, self.set_row, i, "остановлено")
                break
            except Exception as ex:
                bad += 1
                self.root.after(0, self.set_row, i, "✗ " + err_text(ex))
            prog(1.0)
        self.root.after(0, self.done, bad)

    def done(self, bad):
        self.running = False
        self.btn.set_enabled(True)
        self.stopbtn.set_enabled(False)
        if self.job.stop:
            self.status.config(text="Остановлено")
        else:
            self.status.config(text="Готово" + (f" (ошибок: {bad})" if bad else ""))


# ---------- редактор тегов ----------
class TagPanel(tk.Frame):
    win_size, min_size, CV = (980, 700), (920, 660), 130

    def __init__(self, master, root, on_back):
        super().__init__(master, bg=BG)
        self.root, self.on_back = root, on_back
        self.items, self.by_uid, self.next_uid = [], {}, 1
        self.vars, self.entries = {}, {}
        self._loading, self.saving, self.photo = False, False, None
        self.sort_col, self.sort_rev = None, False
        self.pattern = tk.StringVar(value=SETTINGS.get("tag_pattern", "%artist% - %title%"))

        head = tk.Frame(self, bg=BG, padx=10, pady=8)
        head.pack(fill="x")
        Btn(head, "←", self.back).pack(side="left")
        tk.Label(head, text="Теги музыки", bg=BG, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(side="left", padx=10)
        tk.Label(head, text="mp3 · flac · ogg · opus · m4a", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="right")

        # нижние панели (упаковываем до основной области)
        bot = tk.Frame(self, bg=BG, padx=10, pady=10)
        bot.pack(side="bottom", fill="x")
        self.save_btn = Btn(bot, "Сохранить изменения", self.save, accent=True)
        self.save_btn.pack(side="left")
        self.status = tk.Label(bot, text="", bg=BG, fg=MUTED, anchor="w")
        self.status.pack(side="left", padx=12, fill="x", expand=True)
        tk.Label(self, text="Плейсхолдеры: %artist% %title% %album% %albumartist% %tracknumber% "
                            "%discnumber% %date% %genre% %composer% %comment%",
                 bg=BG, fg=MUTED, font=("Segoe UI", 8), anchor="w").pack(side="bottom", fill="x", padx=12)
        pat = tk.Frame(self, bg=BG, padx=10)
        pat.pack(side="bottom", fill="x")
        tk.Label(pat, text="Шаблон", bg=BG, fg=MUTED).pack(side="left", padx=(0, 6))
        ttk.Entry(pat, textvariable=self.pattern).pack(side="left", fill="x", expand=True, ipady=2)
        Btn(pat, "Имя файла → теги", self.name_to_tags).pack(side="left", padx=(6, 0))
        Btn(pat, "Теги → имя файла", self.tags_to_name).pack(side="left", padx=(6, 0))

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=10)
        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        lw = tk.Frame(left, bg=SURFACE, padx=2, pady=2)
        lw.pack(fill="both", expand=True)
        cols = [("file", "Файл", 200), ("title", "Название", 140), ("artist", "Исполнитель", 120),
                ("album", "Альбом", 110), ("date", "Год", 50), ("tracknumber", "№", 40)]
        self.tree = ttk.Treeview(lw, columns=[c[0] for c in cols], show="headings", selectmode="extended")
        for c, t, w in cols:
            self.tree.heading(c, text=t, command=lambda c=c: self.sort_by(c))
            self.tree.column(c, width=w, anchor="w", stretch=c not in ("date", "tracknumber"))
        sb = ttk.Scrollbar(lw, command=self.tree.yview)
        self.tree.config(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<Control-a>", self.select_all)
        self.tree.bind("<Control-s>", lambda e: self.save())
        hint = "Нажми сюда или перетащи файлы" if HAS_DND else "Нажми сюда, чтобы выбрать файлы"
        self.hint = tk.Label(self.tree, text=hint, bg=SURFACE, fg=MUTED, font=FONT, cursor="hand2")
        self.hint.bind("<Button-1>", lambda e: self.add())
        self.hint.place(relx=.5, rely=.5, anchor="center")
        if HAS_DND:
            self.tree.drop_target_register(DND_FILES)
            self.tree.dnd_bind("<<Drop>>", lambda e: self.add_paths(self.root.tk.splitlist(e.data)))

        tools = tk.Frame(left, bg=BG, pady=6)
        tools.pack(fill="x")
        Btn(tools, "Добавить", self.add).pack(side="left")
        Btn(tools, "Убрать", self.remove_selected).pack(side="left", padx=6)
        Btn(tools, "Очистить", self.clear).pack(side="left")

        rf = tk.Frame(body, bg=BG)
        rf.pack(side="left", fill="y", padx=(12, 0))
        self.tech = tk.Label(rf, text="", bg=BG, fg=MUTED, font=("Segoe UI", 8), anchor="w",
                             justify="left", wraplength=320)
        self.tech.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        for r, (k, label) in enumerate(TAG_FIELDS, start=1):
            tk.Label(rf, text=label, bg=BG, fg=MUTED, anchor="w").grid(row=r, column=0, sticky="w",
                                                                         padx=(0, 8), pady=2)
            v = tk.StringVar()
            self.vars[k] = v
            e = ttk.Entry(rf, textvariable=v, width=30)
            e.grid(row=r, column=1, sticky="ew", pady=2)
            e.bind("<FocusIn>", lambda ev, k=k: self.on_focus(k))
            e.bind("<Control-s>", lambda ev: self.save())
            e.state(["disabled"])
            self.entries[k] = e
            v.trace_add("write", lambda *a, k=k: self.on_field(k))
        rf.columnconfigure(1, weight=1)

        cvf = tk.Frame(rf, bg=BG)
        cvf.grid(row=len(TAG_FIELDS) + 1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        box = tk.Frame(cvf, bg=SURFACE, width=self.CV, height=self.CV)
        box.pack_propagate(False)
        box.pack(side="left")
        self.cv_img = tk.Label(box, bg=SURFACE, fg=MUTED, font=("Segoe UI", 9))
        self.cv_img.pack(fill="both", expand=True)
        bt = tk.Frame(cvf, bg=BG)
        bt.pack(side="left", fill="x", expand=True, padx=(10, 0))
        for text, cmd in (("Заменить…", self.cover_replace), ("Из ссылки…", self.cover_url),
                          ("Убрать", self.cover_remove), ("Сохранить…", self.cover_save)):
            Btn(bt, text, cmd).pack(fill="x", pady=2)
        self.cv_cap = tk.Label(rf, text="", bg=BG, fg=MUTED, font=("Segoe UI", 8), anchor="w")
        self.cv_cap.grid(row=len(TAG_FIELDS) + 2, column=0, columnspan=2, sticky="w", pady=(4, 0))

    # --- служебное ---
    def back(self):
        if any(it["dirty"] for it in self.items) and not messagebox.askyesno(
                "Несохранённые изменения", "Есть несохранённые изменения.\nВыйти без сохранения?"):
            return
        self.on_back()

    def selected_items(self):
        sel = set(self.tree.selection())
        return [it for it in self.items if str(it["uid"]) in sel]

    def row_values(self, it):
        t = it["tags"]
        return (("● " if it["dirty"] else "") + os.path.basename(it["path"]),
                t.get("title", ""), t.get("artist", ""), t.get("album", ""),
                t.get("date", ""), t.get("tracknumber", ""))

    def refresh_row(self, it):
        iid = str(it["uid"])
        if self.tree.exists(iid):
            self.tree.item(iid, values=self.row_values(it))

    def refresh_all(self, keep_sel=True):
        sel = self.tree.selection() if keep_sel else ()
        self.tree.delete(*self.tree.get_children())
        for it in self.items:
            self.tree.insert("", "end", iid=str(it["uid"]), values=self.row_values(it))
        keep = [s for s in sel if self.tree.exists(s)]
        if keep:
            self.tree.selection_set(keep)
        if self.items:
            self.hint.place_forget()
        else:
            self.hint.place(relx=.5, rely=.5, anchor="center")
        self.update_summary()

    def update_summary(self):
        if self.saving:
            return
        n = len(self.items)
        d = sum(1 for it in self.items if it["dirty"])
        self.status.config(text=(f"{n} {plural(n)}" + (f" · изменено: {d}" if d else "")) if n else "")

    def update_dirty(self, it):
        it["dirty"] = it["cover_op"] is not None or any(
            it["tags"].get(k, "") != it["orig"].get(k, "") for k in TAG_KEYS)

    def select_all(self, e=None):
        self.tree.selection_set(self.tree.get_children())
        return "break"

    # --- добавление файлов ---
    def _collect(self, paths, out):
        for p in paths:
            if os.path.isdir(p):
                self._collect([os.path.join(p, n) for n in sorted(os.listdir(p))], out)
            elif os.path.isfile(p) and p.lower().endswith(TAG_EXT):
                out.append(p)

    def add(self):
        ft = " ".join("*" + e for e in TAG_EXT)
        self.add_paths(filedialog.askopenfilenames(filetypes=[("Музыка", ft), ("Все", "*.*")]))

    def add_paths(self, paths):
        found = []
        self._collect(list(paths), found)
        have = {it["path"] for it in self.items}
        new = [p for p in dict.fromkeys(found) if p not in have]
        if not new:
            return
        self.status.config(text=f"Читаю теги… ({len(new)})")
        threading.Thread(target=self.load_job, args=(new,), daemon=True).start()

    def load_job(self, paths):
        res, errors = [], []
        for p in paths:
            try:
                res.append((p, read_tags(p)))
            except Exception as ex:
                errors.append(f"{os.path.basename(p)}: {ex}")
        self.root.after(0, self.loaded, res, errors)

    def loaded(self, res, errors):
        for p, d in res:
            it = {"uid": self.next_uid, "path": p, "tags": d["tags"], "orig": dict(d["tags"]),
                  "info": d["info"], "dirty": False, "cover_op": None}
            self.next_uid += 1
            self.items.append(it)
            self.by_uid[it["uid"]] = it
        self.refresh_all()
        if errors:
            messagebox.showwarning("Не удалось прочитать", "\n".join(errors[:10]))

    def remove_selected(self):
        sel = {it["uid"] for it in self.selected_items()}
        if not sel:
            return
        self.items = [it for it in self.items if it["uid"] not in sel]
        for u in sel:
            self.by_uid.pop(u, None)
        self.refresh_all(keep_sel=False)
        self.on_select()

    def clear(self):
        if any(it["dirty"] for it in self.items) and not messagebox.askyesno(
                "Несохранённые изменения", "Есть несохранённые изменения.\nВсё равно очистить список?"):
            return
        self.items, self.by_uid = [], {}
        self.refresh_all(keep_sel=False)
        self.on_select()

    def sort_by(self, col):
        self.sort_rev = (self.sort_col == col and not self.sort_rev)
        self.sort_col = col

        def key(it):
            if col == "file":
                return os.path.basename(it["path"]).lower()
            v = it["tags"].get(col, "")
            if col in ("tracknumber", "date"):
                m = re.match(r"\d+", v)
                return (0, int(m.group())) if m else (1, 0)
            return v.lower()
        self.items.sort(key=key, reverse=self.sort_rev)
        self.refresh_all()

    # --- форма ---
    def on_select(self, *_):
        self.load_form()
        self.update_cover()

    def load_form(self):
        sel = self.selected_items()
        self._loading = True
        try:
            for k in TAG_KEYS:
                vals = {it["tags"].get(k, "") for it in sel}
                self.vars[k].set("" if not vals else (next(iter(vals)) if len(vals) == 1 else KEEP))
        finally:
            self._loading = False
        for e in self.entries.values():
            e.state(["!disabled"] if sel else ["disabled"])
        if len(sel) == 1:
            self.tech.config(text=sel[0]["info"])
        elif sel:
            self.tech.config(text=f"Выбрано файлов: {len(sel)}. «{KEEP}» — значения у файлов разные.")
        else:
            self.tech.config(text="")

    def on_focus(self, k):
        if self.vars[k].get() == KEEP:
            e = self.entries[k]
            e.after_idle(lambda: e.selection_range(0, "end"))

    def on_field(self, k):
        if self._loading:
            return
        v = self.vars[k].get()
        if v == KEEP:
            return
        for it in self.selected_items():
            it["tags"][k] = v
            self.update_dirty(it)
            self.refresh_row(it)
        self.update_summary()

    # --- обложка ---
    def cover_of(self, it):
        op = it["cover_op"]
        if op:
            return op[1] if op[0] == "set" else None
        if "cover_disk" not in it:
            try:
                it["cover_disk"] = read_cover(it["path"])
            except Exception:
                it["cover_disk"] = None
        return it["cover_disk"]

    def update_cover(self):
        sel = self.selected_items()
        self.photo = None
        self.cv_img.config(image="", text="нет обложки" if sel else "")
        if not sel:
            self.cv_cap.config(text="")
            return
        it = sel[0]
        data = self.cover_of(it)
        cap = []
        if data:
            try:
                with Image.open(io.BytesIO(data)) as src:
                    w, h = src.size
                    pic = src.convert("RGB")
                pic.thumbnail((self.CV, self.CV))
                if ImageTk:
                    self.photo = ImageTk.PhotoImage(pic)
                    self.cv_img.config(image=self.photo, text="")
                cap.append(f"{w}×{h}")
            except Exception:
                self.cv_img.config(image="", text="не удалось показать")
        if it["cover_op"]:
            cap.append("будет заменена" if it["cover_op"][0] == "set" else "будет удалена")
        if len(sel) > 1:
            cap.append(f"показана у первого из {len(sel)}")
        self.cv_cap.config(text=" · ".join(cap))

    def apply_cover(self, sel, op):
        for it in sel:
            it["cover_op"] = op
            self.update_dirty(it)
            self.refresh_row(it)
        self.update_cover()
        self.update_summary()

    def cover_replace(self):
        sel = self.selected_items()
        if not sel:
            return
        ft = " ".join("*" + e for e in IMG_IN)
        p = filedialog.askopenfilename(filetypes=[("Изображения", ft), ("Все", "*.*")])
        if not p:
            return
        try:
            with open(p, "rb") as f:
                data = cover_bytes(f.read())
        except Exception as ex:
            messagebox.showerror("Ошибка", f"Не удалось открыть картинку:\n{ex}")
            return
        self.apply_cover(sel, ("set", data))

    def cover_url(self):
        sel = self.selected_items()
        if not sel:
            return
        init = ""
        try:
            clip = self.root.clipboard_get().strip()
            if re.match(r"^https?://\S+$", clip, re.I):
                init = clip
        except Exception:
            pass
        url = ask_string(self.root, "Обложка по ссылке", "Ссылка на картинку:", init)
        if not url:
            return
        self.status.config(text="Скачиваю обложку…")

        def job():
            try:
                data = cover_bytes(fetch_image_bytes(url))
            except Exception as ex:
                self.root.after(0, self.cover_fail, err_text(ex))
                return
            self.root.after(0, self.cover_ok, sel, data)
        threading.Thread(target=job, daemon=True).start()

    def cover_ok(self, sel, data):
        self.apply_cover([it for it in sel if it["uid"] in self.by_uid], ("set", data))
        self.update_summary()

    def cover_fail(self, msg):
        self.update_summary()
        messagebox.showerror("Обложка", msg)

    def cover_remove(self):
        sel = self.selected_items()
        if sel:
            self.apply_cover(sel, ("del",))

    def cover_save(self):
        sel = self.selected_items()
        if not sel:
            return
        data = self.cover_of(sel[0])
        if not data:
            messagebox.showinfo("Обложка", "У выбранного файла нет обложки.")
            return
        ext = ".png" if img_mime(data) == "image/png" else ".jpg"
        p = filedialog.asksaveasfilename(defaultextension=ext, initialfile="cover" + ext,
                                         filetypes=[("Изображение", "*" + ext)])
        if p:
            with open(p, "wb") as f:
                f.write(data)

    # --- шаблоны ---
    def targets(self):
        return self.selected_items() or list(self.items)

    def remember_pattern(self):
        SETTINGS["tag_pattern"] = self.pattern.get()
        save_settings()

    def name_to_tags(self):
        pat = self.pattern.get().strip()
        if not pat or not self.items:
            return
        self.remember_pattern()
        rx = pattern_to_regex(pat)
        hit = miss = 0
        for it in self.targets():
            stem = os.path.splitext(os.path.basename(it["path"]))[0]
            m = rx.match(stem)
            if not m:
                miss += 1
                continue
            for k, v in m.groupdict().items():
                it["tags"][k] = v.strip()
            hit += 1
            self.update_dirty(it)
            self.refresh_row(it)
        self.load_form()
        self.update_summary()
        self.status.config(text=f"Из имён файлов заполнено: {hit}" + (f" · не подошло: {miss}" if miss else ""))

    def tags_to_name(self):
        pat = self.pattern.get().strip()
        if not pat or not self.items:
            return
        self.remember_pattern()
        done = skipped = 0
        errors = []
        for it in self.targets():
            stem = name_from_tags(pat, it["tags"])
            if stem is None:
                skipped += 1
                continue
            old = it["path"]
            new = os.path.join(os.path.dirname(old), stem + os.path.splitext(old)[1])
            if os.path.normcase(new) == os.path.normcase(old):
                continue
            target = unique_path(new)
            try:
                os.rename(old, target)
            except OSError as ex:
                errors.append(f"{os.path.basename(old)}: {ex}")
                continue
            it["path"] = target
            done += 1
            self.refresh_row(it)
        self.update_summary()
        self.status.config(text=f"Переименовано: {done}" + (f" · пропущено (пустые поля): {skipped}" if skipped else ""))
        if errors:
            messagebox.showwarning("Ошибки", "\n".join(errors[:10]))

    # --- сохранение ---
    def save(self):
        if self.saving:
            return
        todo = []
        for it in self.items:
            if not it["dirty"]:
                continue
            changes = {k: it["tags"].get(k, "") for k in TAG_KEYS
                       if it["tags"].get(k, "") != it["orig"].get(k, "")}
            todo.append((it, changes, it["cover_op"]))
        if not todo:
            self.status.config(text="Нет изменений")
            return
        self.saving = True
        self.save_btn.set_enabled(False)
        threading.Thread(target=self.save_job, args=(todo,), daemon=True).start()

    def save_job(self, todo):
        ok, errors, n = [], [], len(todo)
        for i, (it, changes, cover_op) in enumerate(todo):
            self.root.after(0, self.status.config, {"text": f"Сохранение {i + 1}/{n}…"})
            try:
                bad = write_tags(it["path"], changes, cover_op)
                ok.append((it, changes, bad, cover_op))
            except Exception as ex:
                errors.append(f"{os.path.basename(it['path'])}: {ex}")
        self.root.after(0, self.saved, ok, errors)

    def saved(self, ok, errors):
        self.saving = False
        self.save_btn.set_enabled(True)
        labels = dict(TAG_FIELDS)
        for it, changes, bad, cover_op in ok:
            new_orig = dict(it["orig"])
            for k in changes:
                if k in bad:
                    it["tags"][k] = it["orig"].get(k, "")
                    errors.append(f"{os.path.basename(it['path'])}: поле «{labels[k]}» не принято форматом")
                else:
                    new_orig[k] = it["tags"].get(k, "")
            it["orig"] = new_orig
            if it["cover_op"] is cover_op:
                it["cover_op"] = None
            it.pop("cover_disk", None)
            self.update_dirty(it)
            self.refresh_row(it)
        self.load_form()
        self.update_cover()
        self.status.config(text=f"Сохранено файлов: {len(ok)}")
        if errors:
            messagebox.showwarning("Ошибки", "\n".join(errors[:10]))


# ---------- приложение ----------
class App:
    def __init__(self, root):
        self.root, self.panels, self.current, self.cur_size = root, {}, None, None
        self.menu = self.build_menu()
        self.show(self.menu)

    def build_menu(self):
        f = tk.Frame(self.root, bg=BG)
        box = tk.Frame(f, bg=BG)
        box.place(relx=.5, rely=.5, anchor="center")
        tk.Label(box, text="Конвертер", bg=BG, fg=TEXT, font=("Segoe UI", 24, "bold")).pack()
        tk.Label(box, text="Что будем делать?", bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(pady=(0, 20))
        row = tk.Frame(box, bg=BG)
        row.pack()
        cards = [("🖼", "Изображения", "PNG · JPG · WEBP\nICO · PDF · BMP", "img"),
                 ("🎬", "Видео", "MP4 · MKV · WEBM\nMOV · AVI · GIF", "vid"),
                 ("🎵", "Аудио", "MP3 · OGG · WAV\nFLAC · M4A", "aud")]
        for i, (ic, t, sub, kind) in enumerate(cards):
            Card(row, ic, t, sub, lambda k=kind: self.open(k)).grid(row=0, column=i, padx=6, sticky="nsew")
        row.columnconfigure((0, 1, 2), uniform="c")
        sec = tk.Frame(box, bg=BG)
        sec.pack(fill="x", padx=6, pady=(22, 8))
        tk.Label(sec, text="ОСОБЫЕ РЕЖИМЫ", bg=BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        tk.Frame(sec, bg=BORDER, height=1).pack(side="left", fill="x", expand=True, padx=(10, 0), pady=1)
        row2 = tk.Frame(box, bg=BG)
        row2.pack(fill="x", padx=6)
        special = [("🎞", "Видео → Аудио", "достать звук из видео", "v2a"),
                   ("📻", "Аудио → Видео", "звук + твоя картинка", "a2v"),
                   ("🔗", "Скачать по ссылке", "картинки и аудио\nв нужном формате", "dl"),
                   ("🏷", "Теги музыки", "как в Mp3tag: название,\nисполнитель, обложка…", "tags")]
        for i, (ic, t, sub, kind) in enumerate(special):
            Card(row2, ic, t, sub, lambda k=kind: self.open(k), compact=True).grid(
                row=i // 2, column=i % 2, padx=(0, 12) if i % 2 == 0 else 0,
                pady=(0, 10) if i < 2 else 0, sticky="nsew")
        row2.columnconfigure((0, 1), uniform="s", weight=1)
        Card(box, "✂", "Видеомонтаж", "обрезка, склейка и экспорт", lambda: self.open("edit"),
             compact=True).pack(fill="x", padx=6, pady=(12, 0))
        keys = ["img", "vid", "aud", "v2a", "a2v", "dl", "tags", "edit"]
        for n, kind in enumerate(keys, 1):
            self.root.bind(str(n), lambda e, k=kind: self.current is self.menu
                           and not isinstance(e.widget, (tk.Entry, ttk.Entry, tk.Text)) and self.open(k))
        return f

    def open(self, kind):
        if kind == "tags" and not HAS_MUTAGEN:
            messagebox.showinfo("Нужен mutagen", "Для работы с тегами установи mutagen:\n\npip install mutagen")
            return
        if kind not in self.panels:
            back = lambda: self.show(self.menu)
            if kind == "edit":
                from legacy_tk.video_editor import Editor
                self.panels[kind] = Editor(self.root, back, ensure_ffmpeg, find_ffmpeg, probe,
                                           SETTINGS, save_settings, dark_titlebar)
            elif kind == "tags":
                self.panels[kind] = TagPanel(self.root, self.root, back)
            elif kind == "dl":
                self.panels[kind] = DownloadPanel(self.root, self.root, back)
            else:
                title, formats, in_ext, conv, est, default, dq, media, extra = CONVERSIONS[kind]
                self.panels[kind] = Panel(self.root, self.root, kind, title, formats, in_ext, conv, est,
                                          default, dq, media, back, extra=extra)
        self.show(self.panels[kind])

    def show(self, w):
        if self.current:
            self.current.pack_forget()
        size = getattr(w, "win_size", (660, 580))
        self.root.minsize(*getattr(w, "min_size", (600, 540)))
        if size != self.cur_size:
            self.root.geometry(f"{size[0]}x{size[1]}")
            self.cur_size = size
        w.pack(fill="both", expand=True)
        self.current = w


if __name__ == "__main__":
    load_settings()
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    root.title("Конвертер")
    root.geometry("660x580")
    root.minsize(600, 540)
    setup_style(root)
    App(root)
    dark_titlebar(root)
    root.mainloop()
