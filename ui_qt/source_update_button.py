from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox, QPushButton

from core.settings import SETTINGS
from core.source_updates import SourceUpdater
from ui_qt.jobs import Task


class SourceUpdateButton(QPushButton):
    def __init__(self, window):
        super().__init__("Проверить обновления")
        self.window = window
        self.updater = SourceUpdater(Path(__file__).resolve().parents[1])
        self.revision = None
        self.applying = False
        self.clicked.connect(self.on_click)
        QTimer.singleShot(800, self.check_on_launch)

    def check_on_launch(self):
        if not SETTINGS.get("disable_update_check") and self.isEnabled() and self.window.isVisible():
            self.check(manual=False)

    def on_click(self):
        if self.revision:
            self.apply()
        else:
            self.check(manual=True)

    def check(self, manual):
        self.setEnabled(False)
        self.setText("Проверяю…")

        def checked(revision):
            self.revision = revision
            self.reset_button()
            if revision:
                self.window.statusBar().showMessage(f"Доступно обновление · {revision[:7]}", 6000)
            elif manual and self.window.isVisible():
                QMessageBox.information(self.window, "Обновление", "Установлена актуальная версия.")

        def failed(message):
            self.reset_button()
            if manual and self.window.isVisible():
                QMessageBox.information(self.window, "Обновление", message)
            else:
                self.setToolTip(message)

        Task(self.updater.check, checked, failed).start()

    def reset_button(self):
        self.setText("Обновить" if self.revision else "Проверить обновления")
        self.setProperty("accent", bool(self.revision))
        self.style().unpolish(self)
        self.style().polish(self)
        self.setToolTip(f"Версия {self.revision[:7]}" if self.revision else "")
        self.setEnabled(True)

    def apply(self):
        window = self.window
        if window.montage_window is not None and window.montage_window.isVisible():
            QMessageBox.information(window, "Обновление", "Закройте окно видеомонтажа перед обновлением.")
            return
        if (any(batch.worker is not None for batch in window.batches) or window.tags.busy
                or window.tags.has_unsaved() or window.image_editor.busy
                or window.image_editor.state != window.image_editor.saved_state
                or window.gif_editor.has_unsaved()):
            QMessageBox.information(window, "Обновление",
                                    "Завершите обработку файлов и сохраните изменения.")
            return
        self.applying = True
        self.setEnabled(False)
        window.stack.setEnabled(False)
        self.setText("Обновляю…")

        def updated(_):
            self.applying = False
            window.restart_after_update = True
            window.close()

        def failed(message):
            self.applying = False
            self.revision = None
            window.stack.setEnabled(True)
            self.reset_button()
            QMessageBox.warning(window, "Не удалось обновить", message)

        Task(lambda: self.updater.apply(self.revision), updated, failed).start()
