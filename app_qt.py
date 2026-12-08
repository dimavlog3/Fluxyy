import subprocess
import sys
from pathlib import Path

from core.settings import load_settings


def main():
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        from ui_qt.theme import COLORS, make_qss
        from ui_qt.window import MainWindow
    except (ImportError, OSError) as error:
        message = ("Откройте Start-Converter-Qt.cmd в папке проекта, "
                   f"чтобы проверить Python и зависимости.\n\n{error}")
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

    app = QApplication(sys.argv)
    app.setApplicationName("Конвертер")
    app.setStyleSheet(make_qss(COLORS))
    load_settings()
    window = MainWindow()
    window.show()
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
    sys.exit(main())
