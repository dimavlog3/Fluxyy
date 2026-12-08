import subprocess
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from core.settings import load_settings
from ui_qt.theme import COLORS, make_qss
from ui_qt.window import MainWindow


def main():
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
