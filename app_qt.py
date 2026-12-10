import os
import subprocess
import sys
import traceback
from pathlib import Path

from core.crash_log import crash_diagnostic


def report_runtime_exception(exc_type, error, frames):
    if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
        message = crash_diagnostic(exc_type, error, frames, "Работа приложения")
        if sys.stderr:
            print(message, file=sys.stderr)
    sys.__excepthook__(exc_type, error, frames)


def write_startup_status(path, content):
    if path:
        try:
            status = Path(path)
            pending = status.with_suffix(".tmp")
            pending.write_text(content, encoding="utf-8")
            pending.replace(status)
        except OSError:
            pass


def main(startup_status=None):
    try:
        from core.settings import load_settings
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication, QMessageBox
        from ui_qt.anim import GlowInstaller
        from ui_qt.theme import COLORS, make_qss
        from ui_qt.window import MainWindow
    except (ImportError, OSError) as error:
        message = ("Откройте Start-Converter-Qt.cmd в папке проекта, "
                   f"чтобы проверить Python и зависимости.\n\n{error}\n"
                   + crash_diagnostic(type(error), error, error.__traceback__, "Загрузка зависимостей"))
        if startup_status:
            write_startup_status(startup_status, message)
            return 1
        try:
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("Конвертер не запустился", message, parent=root)
            root.destroy()
        except Exception:
            print(message, file=sys.stderr)
        return 1

    if sys.platform == "win32":
        from ctypes import windll

        windll.shell32.SetCurrentProcessExplicitAppUserModelID("Fluxyy.Converter.Qt")

    app = QApplication(sys.argv)
    app.setApplicationName("Конвертер")
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parent / "ui_qt" / "fluxyy-monogram.png")))
    app.setStyleSheet(make_qss(COLORS))
    load_settings()
    glow = GlowInstaller(app)  # плавный hover/pressed у кнопок и карточек
    window = MainWindow()
    app.aboutToQuit.connect(window.discord_presence.close)
    window.setWindowOpacity(0.0)
    window.show()
    from PySide6.QtCore import QEasingCurve, QPropertyAnimation
    intro = QPropertyAnimation(window, b"windowOpacity", window)
    intro.setDuration(260)
    intro.setStartValue(0.0)
    intro.setEndValue(1.0)
    intro.setEasingCurve(QEasingCurve.Type.OutCubic)
    intro.start()
    if startup_status:
        app.processEvents()
        write_startup_status(startup_status, "ready")
    sys.excepthook = report_runtime_exception
    result = app.exec()
    if window.restart_after_update:
        script = Path(__file__).resolve()
        try:
            subprocess.Popen([sys.executable, str(script), *sys.argv[1:]], cwd=script.parent)
        except OSError as error:
            QMessageBox.information(None, "Обновление",
                                    f"Обновление установлено. Откройте конвертер снова.\n{error}")
    return result


if __name__ == "__main__":
    startup_status = os.environ.pop("CONVERTER_STARTUP_STATUS", None)
    try:
        sys.exit(main(startup_status))
    except Exception as error:
        diagnostic = crash_diagnostic(type(error), error, error.__traceback__, "Запуск или завершение")
        write_startup_status(startup_status, f"{traceback.format_exc()}\n{diagnostic}")
        if sys.stderr:
            print(diagnostic, file=sys.stderr)
        raise
