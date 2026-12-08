import sys

from PySide6.QtWidgets import QApplication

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
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
