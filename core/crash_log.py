import os
import platform
import sys
import tempfile
import threading
import traceback
from datetime import datetime
from pathlib import Path


def write_crash_log(exc_type, error, frames, phase):
    now = datetime.now().astimezone()
    qt = sys.modules.get("PySide6.QtCore")
    report = (
        f"Fluxyy crash report\nВремя: {now.isoformat()}\n"
        f"Этап: {phase}\nОС: {platform.platform()} ({platform.machine()})\n"
        f"Python: {sys.version}\nИнтерпретатор: {sys.executable}\n"
        f"Qt: {qt.qVersion() if qt else 'не загружен'}\n"
        f"Папка Fluxyy: {Path(__file__).resolve().parents[1]}\n"
        f"PID: {os.getpid()}\nПоток: {threading.current_thread().name}\n\n"
        + "".join(traceback.format_exception(exc_type, error, frames))
    )
    local = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
    for folder in (local / "Fluxyy" / "crash-logs", Path(tempfile.gettempdir()) / "Fluxyy-crash-logs"):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False,
                                             prefix=now.strftime("crash-%Y%m%d-%H%M%S-"), suffix=".log") as log:
                log.write(report)
                return Path(log.name)
        except OSError:
            continue
    return None


def crash_diagnostic(exc_type, error, frames, phase):
    path = write_crash_log(exc_type, error, frames, phase)
    if path:
        return f"Отчёт о сбое: {path}"
    return "Не удалось записать отчёт о сбое."
