"""Установка компонентов конвертера в Windows."""

import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.request import urlopen
from zipfile import ZipFile


FOLDER = Path(__file__).resolve().parent
PROJECT = FOLDER.parent
VENV = PROJECT / ".venv"
PYTHON = VENV / "Scripts" / "python.exe"
PYTHONW = PYTHON.with_name("pythonw.exe")
MEDIA = PROJECT / "media"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
FFMPEG_FILES = ("ffmpeg.exe", "ffplay.exe", "ffprobe.exe")
NO_WINDOW = subprocess.CREATE_NO_WINDOW
PACKAGES = {
    "pillow": "PIL",
    "tkinterdnd2": "tkinterdnd2",
    "pillow-heif": "pillow_heif",
    "mutagen": "mutagen",
    "av": "av",
    "yt-dlp": "yt_dlp",
    "openai-whisper": "whisper",
}
COMPONENTS = (
    ("pillow", "Конвертация изображений (обязательно)", True, "≈ 7 МБ"),
    ("tkinterdnd2", "Перетаскивание файлов из Проводника", True, "≈ 1 МБ"),
    ("pillow-heif", "Фотографии HEIC", True, "≈ 7 МБ"),
    ("mutagen", "Редактор тегов музыки", True, "< 1 МБ"),
    ("ffmpeg", "Видео, аудио и монтаж (FFmpeg и FFplay)", True, "≈ 113 МБ"),
    ("av", "Предпросмотр видео (PyAV)", True, "≈ 30 МБ"),
    ("yt-dlp", "Загрузка с поддерживаемых сайтов (yt-dlp)", False, "≈ 3 МБ"),
    ("openai-whisper", "Автосубтитры (Whisper)", False, "≈ 200–300 МБ"),
)


def run(command, **kwargs):
    return subprocess.run(command, cwd=FOLDER, creationflags=NO_WINDOW, **kwargs)


def check_components():
    python = PYTHON if PYTHON.is_file() else Path(sys.executable).with_name("python.exe")
    probe = """
import importlib.util
import json
import sys

modules = json.loads(sys.argv[1])
found = [key for key, module in modules.items() if importlib.util.find_spec(module)]
if 'tkinterdnd2' in found:
    try:
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()
        root.withdraw()
        root.destroy()
    except Exception:
        found.remove('tkinterdnd2')
print(json.dumps(found))
"""
    result = run([python, "-c", probe, json.dumps(PACKAGES)], capture_output=True,
                 text=True, timeout=30, check=True)
    installed = set(json.loads(result.stdout))
    if ffmpeg_ready():
        installed.add("ffmpeg")
    return installed


def can_run(executable):
    try:
        return run([executable, "-version"], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=8).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ffmpeg_ready():
    candidates = []
    settings = Path(os.environ.get("APPDATA", Path.home())) / "Converter" / "settings.json"
    try:
        configured = json.loads(settings.read_text(encoding="utf-8")).get("ffmpeg")
        if configured:
            candidates.append(Path(configured))
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    candidates.extend((MEDIA / "ffmpeg.exe", FOLDER / "ffmpeg.exe"))
    in_path = shutil.which("ffmpeg.exe")
    if in_path:
        candidates.append(Path(in_path))
    winget = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Microsoft" / "WinGet"
    candidates.append(winget / "Links" / "ffmpeg.exe")
    candidates.extend((winget / "Packages").glob("*FFmpeg*/**/bin/ffmpeg.exe"))
    candidates.extend((Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
                       Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe")))
    ffmpeg = next((path for path in candidates if path.is_file()), None)
    if not ffmpeg or not can_run(ffmpeg):
        return False
    player = Path(ffmpeg).with_name("ffplay.exe")
    ffplay = player if player.is_file() else shutil.which("ffplay.exe")
    return bool(ffplay and can_run(ffplay))


def install_ffmpeg(progress):
    progress("Скачиваю FFmpeg…")
    with tempfile.TemporaryDirectory(prefix="converter-ffmpeg-") as directory:
        staging = Path(directory)
        archive = staging / "ffmpeg.zip"
        with urlopen(FFMPEG_URL, timeout=60) as response, archive.open("wb") as target:
            shutil.copyfileobj(response, target)
        progress("Распаковываю FFmpeg…")
        with ZipFile(archive) as bundle:
            members = {Path(name).name: name for name in bundle.namelist()
                       if Path(name).parent.name == "bin"}
            for name in FFMPEG_FILES:
                with bundle.open(members[name]) as source, (staging / name).open("wb") as target:
                    shutil.copyfileobj(source, target)
        MEDIA.mkdir(exist_ok=True)
        for name in FFMPEG_FILES:
            shutil.copyfile(staging / name, MEDIA / name)


def install(selected, progress):
    if not PYTHON.is_file() or not PYTHONW.is_file():
        progress("Создаю окружение Python…")
        run([Path(sys.executable).with_name("python.exe"), "-m", "venv",
             "--system-site-packages", VENV], check=True)

    installed = check_components()
    missing = [key for key in PACKAGES if key in selected and key not in installed]
    log_path = FOLDER / "converter-install.log"
    if missing:
        progress("Устанавливаю пакеты Python…")
        with log_path.open("wb") as log:
            result = run([PYTHON, "-m", "pip", "install", "--no-cache-dir", *missing],
                         stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError(f"Ошибка установки пакетов. Подробности в {log_path.name}.")
        if "tkinterdnd2" in missing and "tkinterdnd2" not in check_components():
            progress("Переустанавливаю библиотеку перетаскивания…")
            with log_path.open("ab") as log:
                run([PYTHON, "-m", "pip", "install", "--no-cache-dir",
                     "--force-reinstall", "tkinterdnd2"],
                    stdout=log, stderr=subprocess.STDOUT, check=True)

    if "ffmpeg" in selected and "ffmpeg" not in installed:
        install_ffmpeg(progress)

    installed = check_components()
    remaining = [label for key, label, _, _ in COMPONENTS
                 if key in selected and key not in installed]
    if remaining:
        raise RuntimeError("Не удалось подключить: " + ", ".join(remaining))

    (FOLDER / "Start-Converter.cmd").write_text(
        '@echo off\n'
        'set "CONVERTER_TK_PYTHON=%~dp0..\\.venv\\Scripts\\pythonw.exe"\n'
        '"%~dp0..\\.venv\\Scripts\\python.exe" -c "import tkinter, PIL" >nul 2>nul\n'
        'if errorlevel 1 set "CONVERTER_TK_PYTHON=%~dp0..\\.venv-pyside6\\Scripts\\pythonw.exe"\n'
        'start "" "%CONVERTER_TK_PYTHON%" "%~dp0converter.pyw"\n',
        encoding="ascii",
    )
    return installed


class SetupWindow:
    def __init__(self, root):
        self.root = root
        self.results = queue.Queue()
        self.installed = set()
        self.busy = False
        self.checked = False
        self.rows = {}

        root.title("Установка конвертера")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        panel = ttk.Frame(root, padding=20)
        panel.grid(sticky="nsew")
        ttk.Label(panel, text="Компоненты конвертера",
                  font=("Segoe UI", 16, "bold")).grid(columnspan=3, sticky="w", pady=(0, 12))
        ttk.Label(panel, text="Скачивание").grid(row=1, column=1, sticky="e")
        ttk.Label(panel, text="Статус").grid(row=1, column=2, sticky="e")

        for row, (key, label, default, download_size) in enumerate(COMPONENTS, start=2):
            selected = tk.BooleanVar(value=default)
            box = ttk.Checkbutton(panel, text=label, variable=selected)
            box.grid(row=row, column=0, sticky="w", pady=4)
            ttk.Label(panel, text=download_size).grid(row=row, column=1, padx=(16, 0), sticky="e")
            state = ttk.Label(panel, width=17, anchor="e", text="Проверяю…")
            state.grid(row=row, column=2, padx=(12, 0), sticky="e")
            self.rows[key] = (selected, box, state)

        ttk.Label(panel, text="Размеры примерные и зависят от версии Python и уже установленных пакетов. "
                  "Модель Whisper скачивается при первом создании субтитров.",
                  wraplength=480).grid(columnspan=3, sticky="w", pady=(8, 0))
        self.status = ttk.Label(panel, wraplength=480)
        self.status.grid(columnspan=3, sticky="w", pady=(12, 8))
        buttons = ttk.Frame(panel)
        buttons.grid(columnspan=3, sticky="e")
        self.refresh = ttk.Button(buttons, text="Проверить снова", command=self.check)
        self.refresh.pack(side="left", padx=(0, 8))
        self.install_button = ttk.Button(buttons, text="Установить выбранное",
                                         command=self.install_selected)
        self.install_button.pack(side="left", padx=(0, 8))
        self.launch = ttk.Button(buttons, text="Открыть конвертер", command=self.open_converter)
        self.launch.pack(side="left")
        self.check()
        root.after(100, self.poll)

    def update_controls(self):
        for key, (selected, box, state) in self.rows.items():
            present = key in self.installed
            if present:
                selected.set(True)
            box.configure(state="disabled" if self.busy or present or key == "pillow" else "normal")
            if self.checked:
                state.configure(text="Установлено" if present else "Не установлено")
        self.refresh.configure(state="disabled" if self.busy else "normal")
        self.install_button.configure(state="normal" if self.checked and not self.busy else "disabled")
        ready = "pillow" in self.installed and not self.busy
        self.launch.configure(state="normal" if ready else "disabled")

    def start_job(self, action, status, done):
        self.busy = True
        self.status.configure(text=status)
        self.update_controls()

        def worker():
            try:
                self.results.put(("done", (action(), done)))
            except Exception as error:
                self.results.put(("error", str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def check(self):
        self.start_job(check_components, "Проверяю установленные компоненты…",
                       "Отметьте компоненты, которые хотите добавить.")

    def install_selected(self):
        selected = {key for key, (var, _, _) in self.rows.items() if var.get()}
        if ("openai-whisper" in selected - self.installed
                and "ffmpeg" not in selected | self.installed):
            messagebox.showinfo("Автосубтитры", "Для автосубтитров также отметьте FFmpeg.")
            return
        self.start_job(lambda: install(selected, self.report_progress), "Подготовка…",
                       "Готово. Для следующих запусков используйте Start-Converter.cmd.")

    def report_progress(self, message):
        self.results.put(("progress", message))

    def poll(self):
        while not self.results.empty():
            event, result = self.results.get_nowait()
            if event == "progress":
                self.status.configure(text=result)
                continue
            self.busy = False
            if event == "done":
                self.installed, message = result
                self.checked = True
                self.status.configure(text=message)
            else:
                self.status.configure(text="Проверьте ошибку и повторите проверку.")
                messagebox.showerror("Ошибка установки", result, parent=self.root)
            self.update_controls()
        self.root.after(100, self.poll)

    def open_converter(self):
        python = PYTHONW if PYTHONW.is_file() else sys.executable
        try:
            subprocess.Popen([python, FOLDER / "converter.pyw"], cwd=FOLDER,
                             creationflags=NO_WINDOW)
        except OSError as error:
            messagebox.showerror("Ошибка запуска", str(error), parent=self.root)

    def close(self):
        if self.busy:
            self.status.configure(text="Дождитесь завершения текущей операции.")
        else:
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    if not all(path.is_file() for path in (FOLDER / "converter.pyw", FOLDER / "ui_theme.py",
                                          FOLDER / "video_editor.py", PROJECT / "core" / "__init__.py")):
        root.withdraw()
        messagebox.showerror("Файлы конвертера",
                             "Проверьте файлы Tkinter в legacy_tk и папку core рядом с legacy_tk.")
        root.destroy()
    else:
        SetupWindow(root)
        root.mainloop()
