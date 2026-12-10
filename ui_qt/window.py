import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QStackedWidget,
    QStatusBar, QTabWidget, QVBoxLayout, QWidget,
)

from core.catalog import CONVERSIONS
from core.settings import SETTINGS, save_settings
from ui_qt.anim import FadeStack, fade_in, stagger
from ui_qt.convert import ConvertPage
from ui_qt.download_page import DownloadPage
from ui_qt.image_editor import ImageEditor
from ui_qt.images import ImagesPanel
from ui_qt.montage_editor import MontageWindow
from ui_qt.tags_page import TagsPage
from ui_qt.source_update_button import SourceUpdateButton
from ui_qt.window_geometry import restore_geometry, save_geometry


PAGES = (
    *((kind, config.title) for kind, config in CONVERSIONS.items()),
    ("dl", "Скачать по ссылке"),
    ("tags", "Теги музыки"),
    ("edit", "Видеомонтаж"),
    ("image_editor", "Редактор изображений"),
    ("lossless", "Сжатие файлов"),
)


class NavigationCard(QFrame):
    activated = Signal()

    def __init__(self, title, number, parent=None):
        super().__init__(parent)
        self.setObjectName("navigationCard")
        self.setAccessibleName(title)
        self.setAccessibleDescription(f"Клавиша {number}")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMinimumHeight(72)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 12, 16, 12)
        caption = QLabel(title)
        caption.setObjectName("cardTitle")
        key = QLabel(str(number))
        key.setObjectName("cardKey")
        key.setAlignment(Qt.AlignmentFlag.AlignCenter)
        key.setFixedSize(24, 24)
        for label in (caption, key):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(caption, 1)
        layout.addWidget(key)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            event.accept()
            self.activated.emit()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            event.accept()
            if not event.isAutoRepeat():
                self.activated.emit()
        else:
            super().keyPressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Fluxyy")
        self.resize(820, 600)
        self.setMinimumSize(580, 490)
        self.closing_after_batch = False
        self.restart_after_update = False
        self.montage_window = None
        self.stack = FadeStack()
        self.setCentralWidget(self.stack)
        self.pages = {}
        self.batches = []
        self.menu = self.build_menu()
        self.stack.addWidget(self.menu)
        for kind, title in PAGES:
            if kind == "edit":
                continue
            page = self.build_page(kind, title)
            self.pages[kind] = page
            self.stack.addWidget(page)

        self.back_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.back_shortcut.activated.connect(self.show_menu)
        self.open_shortcuts = []
        for number, (kind, _) in enumerate(PAGES, start=1):
            shortcut = QShortcut(QKeySequence(str(number % 10)), self)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(lambda page=kind: self.open_page(page))
            self.open_shortcuts.append(shortcut)
        self.stack.currentChanged.connect(self.update_shortcuts)
        self.update_shortcuts()
        restore_geometry(self, "qt_converter_geometry")

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_intro_done", False):
            self._intro_done = True
            stagger(list(self.cards.values()))

    def build_menu(self):
        page = QWidget(objectName="page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.addStretch()
        content = QWidget()
        content.setMaximumWidth(740)
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(22)
        header = QHBoxLayout()
        header.addWidget(QLabel("Fluxyy", objectName="pageTitle"))
        header.addStretch()
        self.update_button = SourceUpdateButton(self)
        header.addWidget(self.update_button)
        body.addLayout(header)
        grid = QGridLayout()
        grid.setSpacing(12)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.cards = {}
        for index, (kind, title) in enumerate(PAGES):
            card = NavigationCard(title, (index + 1) % 10)
            card.activated.connect(lambda page=kind: self.open_page(page))
            self.cards[kind] = card
            row, column = divmod(index, 2)
            grid.addWidget(card, row, column)
        body.addLayout(grid)
        self.disable_update_check = QCheckBox("Не проверять обновления автоматически")
        self.disable_update_check.setChecked(bool(SETTINGS.get("disable_update_check", False)))
        self.disable_update_check.toggled.connect(self.set_update_check_disabled)
        body.addWidget(self.disable_update_check, alignment=Qt.AlignmentFlag.AlignRight)
        self.menu_content = content
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addStretch()
        row.addWidget(content, 1)
        row.addStretch()
        layout.addLayout(row)
        layout.addStretch()
        return page

    def set_update_check_disabled(self, disabled):
        SETTINGS["disable_update_check"] = disabled
        self.report_saved(save_settings())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "menu_content"):
            return
        width, height = event.size().toTuple()
        extra_width = max(0, width - 820)
        self.menu_content.setMaximumWidth(min(1200, 740 + extra_width * 2 // 3))
        rows = (len(PAGES) + 1) // 2
        card_height = min(100, 72 + extra_width // 22, max(62, (height - 158) // rows))
        for card in self.cards.values():
            card.setMinimumHeight(card_height)

    def build_page(self, kind, title):
        page = QWidget(objectName="page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(24)
        header = QHBoxLayout()
        back = QPushButton("←", objectName="backButton")
        back.setAccessibleName("В меню")
        back.clicked.connect(self.show_menu)
        header.addWidget(back)
        header.addWidget(QLabel(title, objectName="pageTitle"))
        header.addStretch()
        layout.addLayout(header)
        if kind == "image_editor":
            layout.setContentsMargins(12, 10, 12, 10)
            layout.setSpacing(8)
            self.image_editor = ImageEditor(page)
            layout.addWidget(self.image_editor, 1)
            return page
        if kind == "img":
            layout.setSpacing(14)
            self.images = ImagesPanel(page)
            self.images.save_finished.connect(self.report_saved)
            self.images.batch_finished.connect(self.close_after_batch)
            self.batches.append(self.images)
            layout.addWidget(self.images, 1)
            return page
        if kind in CONVERSIONS or kind == "dl":
            if kind in CONVERSIONS:
                layout.setSpacing(14)
            content = DownloadPage(page) if kind == "dl" else ConvertPage(kind, page)
            content.save_finished.connect(self.report_saved)
            content.batch.finished.connect(self.close_after_batch)
            self.batches.append(content.batch)
            layout.addWidget(content, 1)
            return page
        if kind == "tags":
            self.tags = TagsPage(page)
            self.tags.save_finished.connect(self.report_saved)
            layout.addWidget(self.tags, 1)
            return page
        if kind == "lossless":
            layout.setSpacing(14)
            hint = QLabel("Сохраняются только файлы, которые стали меньше.", objectName="imageSecondary")
            layout.addWidget(hint)
            tabs = QTabWidget(objectName="compressionTabs")
            for mode, name in (("lossless_video", "Видео"), ("lossless_audio", "Аудио")):
                content = ConvertPage(mode, tabs)
                content.save_finished.connect(self.report_saved)
                content.batch.finished.connect(self.close_after_batch)
                self.batches.append(content.batch)
                tabs.addTab(content, name)
            tabs.currentChanged.connect(lambda _i, t=tabs: fade_in(t.currentWidget(), slide=0, duration=180))
            layout.addWidget(tabs, 1)
            return page
        layout.addStretch()
        return page

    def open_page(self, kind):
        if kind == "edit":
            self.open_montage()
            return
        page = self.pages[kind]
        self.stack.setCurrentWidget(page)
        page.findChild(QPushButton, "backButton").setFocus()

    def open_montage(self):
        if self.montage_window is None:
            self.montage_window = MontageWindow()
            self.montage_window.menuBar().addAction("Редактор Tkinter…", self.open_legacy_montage)
            self.montage_window.destroyed.connect(self.montage_closed)
        self.montage_window.show()
        self.montage_window.raise_()
        self.montage_window.activateWindow()

    def montage_closed(self, *_):
        self.montage_window = None

    def open_legacy_montage(self):
        app_dir = Path(__file__).resolve().parents[1]
        script = app_dir / "legacy_tk" / "montage.pyw"
        interpreter = Path(sys.executable)
        if sys.platform == "win32":
            windowed = interpreter.with_name("pythonw.exe")
            if windowed.is_file():
                interpreter = windowed
        try:
            if not script.is_file():
                raise FileNotFoundError(f"Файл {script.name} не найден")
            subprocess.Popen([str(interpreter), str(script)], cwd=app_dir)
        except OSError as exc:
            QMessageBox.warning(self, "Видеомонтаж", f"Не удалось открыть редактор.\n{exc}")

    def show_menu(self):
        current = self.stack.currentWidget()
        kind = next((name for name, page in self.pages.items() if page is current), None)
        if kind == "tags" and not self.tags.can_leave():
            return
        if kind == "image_editor" and not self.image_editor.can_leave():
            return
        if kind:
            self.stack.setCurrentWidget(self.menu)
            self.cards[kind].setFocus()

    def update_shortcuts(self):
        on_menu = self.stack.currentWidget() is self.menu
        self.back_shortcut.setEnabled(not on_menu)
        for shortcut in self.open_shortcuts:
            shortcut.setEnabled(on_menu)

    def report_saved(self, saved):
        if not saved:
            status = self.statusBar()
            status.showMessage("Не удалось сохранить настройки")
            status.show()
        elif status := self.findChild(QStatusBar):
            status.clearMessage()
            status.hide()

    def closeEvent(self, event):
        if self.update_button.applying:
            event.ignore()
            return
        if self.image_editor.busy:
            self.open_page("image_editor")
            event.ignore()
            return
        if not self.closing_after_batch and not self.image_editor.can_discard():
            event.ignore()
            return
        if not self.closing_after_batch and not self.tags.can_leave(closing=True):
            event.ignore()
            return
        running = [batch for batch in self.batches if batch.worker is not None]
        if running:
            self.closing_after_batch = True
            self.stack.setEnabled(False)
            for batch in running:
                batch.cancel()
            event.ignore()
            return
        self.closing_after_batch = False
        if self.focusWidget() is not None:
            self.focusWidget().clearFocus()
        save_geometry(self, "qt_converter_geometry")
        super().closeEvent(event)

    def close_after_batch(self):
        if self.closing_after_batch and all(batch.worker is None for batch in self.batches):
            self.close()
