import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QStackedWidget,
    QStatusBar, QTabWidget, QVBoxLayout, QWidget,
)

from core.catalog import CONVERSIONS
from core.settings import SETTINGS, save_settings
from ui_qt.anim import FadeStack, fade_in, stagger
from ui_qt.convert import ConvertPage
from ui_qt.download_page import DownloadPage
from ui_qt.discord_presence import ACTIVITY_SENT, DiscordPresence, can_manage_custom_status
from ui_qt.gif_editor import GifEditor, dropped_gif
from ui_qt.image_editor import ImageEditor
from ui_qt.converter_tabs import ConverterTabs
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
    ("gif_editor", "Редактор GIF"),
)
PAGE_KEYS = {kind: (index + 1) % 10 for index, (kind, _) in enumerate(PAGES) if kind != "gif_editor"}
DISCORD_ACTIVITIES = {
    "img": "Конвертирует изображения",
    "vid": "Конвертирует видео",
    "aud": "Конвертирует аудио",
    "v2a": "Извлекает аудио из видео",
    "a2v": "Преобразует аудио в видео",
    "dl": "Скачивает по ссылке",
    "tags": "Редактирует теги музыки",
    "edit": "Монтирует видео",
    "image_editor": "Редактирует изображения",
    "lossless": "Сжимает файлы",
    "gif_editor": "Редактирует GIF",
}


class NavigationCard(QFrame):
    activated = Signal()

    def __init__(self, title, number=None, parent=None):
        super().__init__(parent)
        self.setObjectName("navigationCard")
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setMinimumHeight(72)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 12, 16, 12)
        caption = QLabel(title)
        caption.setObjectName("cardTitle")
        caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(caption, 1)
        if number is not None:
            self.setAccessibleDescription(f"Клавиша {number}")
            key = QLabel(str(number))
            key.setObjectName("cardKey")
            key.setAlignment(Qt.AlignmentFlag.AlignCenter)
            key.setFixedSize(24, 24)
            key.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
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
        self.setAcceptDrops(True)
        self.resize(820, 600)
        self.setMinimumSize(580, 490)
        self.closing_after_batch = False
        self.restart_after_update = False
        self.montage_window = None
        self.stack = FadeStack()
        self.setCentralWidget(self.stack)
        self.pages = {}
        self.batches = []
        self.discord_presence = DiscordPresence()
        self.can_manage_discord_status = can_manage_custom_status()
        self.menu = self.build_menu()
        self.stack.addWidget(self.menu)
        for kind, title in PAGES:
            if kind == "edit":
                continue
            if kind in ("vid", "aud"):
                self.pages[kind] = self.pages["img"]
                continue
            page = self.build_page(kind, title)
            self.pages[kind] = page
            self.stack.addWidget(page)

        self.back_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.back_shortcut.activated.connect(self.show_menu)
        self.open_shortcuts = []
        self.discord_admin_shortcut = None
        if self.can_manage_discord_status:
            self.discord_admin_shortcut = QShortcut(self)
            self.discord_admin_shortcut.setKeys([QKeySequence("H"), QKeySequence("Р")])
            self.discord_admin_shortcut.setAutoRepeat(False)
            self.discord_admin_shortcut.activated.connect(self.toggle_discord_admin)
        for kind, number in PAGE_KEYS.items():
            shortcut = QShortcut(QKeySequence(str(number)), self)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(lambda page=kind: self.open_page(page))
            self.open_shortcuts.append(shortcut)
        self.stack.currentChanged.connect(self.update_shortcuts)
        self.stack.currentChanged.connect(self.update_discord_activity)
        self.converters.currentChanged.connect(self.update_discord_activity)
        self.update_shortcuts()
        self.update_discord_activity()
        self.discord_status_animation = QPropertyAnimation(self.discord_status, b"maximumHeight", self)
        self.discord_status_animation.setDuration(240)
        self.discord_status_animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self.discord_notice_timer = QTimer(self, interval=2000, singleShot=True)
        self.discord_notice_timer.timeout.connect(lambda: self.animate_discord_status(0))
        self.discord_status_timer = QTimer(self, interval=150)
        self.discord_status_timer.timeout.connect(self.update_discord_status)
        self.discord_status_timer.start()
        restore_geometry(self, "qt_converter_geometry")

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_intro_done", False):
            self._intro_done = True
            stagger(list(self.cards.values()))

    def dragEnterEvent(self, event):
        if self.gif_editor.can_open_source() and dropped_gif(event) is not None:
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        path = dropped_gif(event)
        if path is None or not self.gif_editor.can_open_source():
            super().dropEvent(event)
            return
        current = self.stack.currentWidget()
        if current not in (self.menu, self.pages["gif_editor"]):
            self.show_menu()
            if self.stack.currentWidget() is not self.menu:
                return
        event.acceptProposedAction()
        self.open_page("gif_editor")
        self.gif_editor.open_source(path)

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
        for index, (kind, title) in enumerate(page for page in PAGES if page[0] in PAGE_KEYS):
            card = NavigationCard(title, PAGE_KEYS[kind])
            card.activated.connect(lambda page=kind: self.open_page(page))
            self.cards[kind] = card
            row, column = divmod(index, 2)
            grid.addWidget(card, row, column)
        body.addLayout(grid)
        footer = QHBoxLayout()
        self.gif_menu_button = QPushButton(dict(PAGES)["gif_editor"], objectName="gifMenuButton")
        self.gif_menu_button.clicked.connect(lambda: self.open_page("gif_editor"))
        footer.addWidget(self.gif_menu_button)
        footer.addStretch()
        self.disable_update_check = QCheckBox("Не проверять обновления автоматически")
        self.disable_update_check.setChecked(bool(SETTINGS.get("disable_update_check", False)))
        self.disable_update_check.toggled.connect(self.set_update_check_disabled)
        footer.addWidget(self.disable_update_check)
        body.addLayout(footer)
        self.discord_checkbox = QCheckBox("Показывать активность в Discord")
        self.discord_checkbox.setChecked(bool(SETTINGS.get("discord_presence", False)))
        self.discord_checkbox.toggled.connect(self.set_discord_enabled)
        discord_row = QHBoxLayout()
        discord_row.addWidget(self.discord_checkbox)
        discord_row.addStretch()
        if self.can_manage_discord_status:
            self.discord_admin = QPushButton("Админ-меню")
            self.discord_admin.clicked.connect(self.open_discord_admin)
            discord_row.addWidget(self.discord_admin)
            self.discord_admin.setHidden(bool(SETTINGS.get("discord_admin_hidden", False)))
        discord_controls = QVBoxLayout()
        discord_controls.setSpacing(0)
        discord_controls.addLayout(discord_row)
        self.discord_status = QLabel(objectName="imageSecondary", wordWrap=True)
        self.discord_status.setContentsMargins(0, 4, 0, 0)
        self.discord_status.setMaximumHeight(0)
        discord_controls.addWidget(self.discord_status)
        body.addLayout(discord_controls)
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

    def set_discord_enabled(self, enabled):
        SETTINGS["discord_presence"] = enabled
        self.report_saved(save_settings())
        self.update_discord_activity()
        self.update_discord_status()

    def open_discord_admin(self):
        if not self.can_manage_discord_status or self.discord_admin.isHidden():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Админ-меню Discord")
        layout = QVBoxLayout(dialog)
        label = QLabel("Свой статус Discord")
        status = QLineEdit(str(SETTINGS.get("discord_custom_status") or ""))
        status.setMaxLength(128)
        status.setPlaceholderText("Автоматический статус")
        label.setBuddy(status)
        layout.addWidget(label)
        layout.addWidget(status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        auto = buttons.addButton("Автоматический статус", QDialogButtonBox.ButtonRole.ResetRole)
        auto.clicked.connect(status.clear)
        auto.clicked.connect(dialog.accept)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        status.selectAll()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            SETTINGS["discord_custom_status"] = status.text().strip()
            self.report_saved(save_settings())
            self.update_discord_activity()

    def toggle_discord_admin(self):
        if not self.can_manage_discord_status:
            return
        hidden = not self.discord_admin.isHidden()
        self.discord_admin.setHidden(hidden)
        SETTINGS["discord_admin_hidden"] = hidden
        self.report_saved(save_settings())

    def update_discord_status(self):
        status = self.discord_presence.status if self.discord_checkbox.isChecked() else ""
        if status == self.discord_status.text():
            return
        self.discord_notice_timer.stop()
        self.discord_status.setText(status)
        height = self.discord_status.heightForWidth(self.discord_status.width()) if status else 0
        self.animate_discord_status(height)
        if status == ACTIVITY_SENT:
            self.discord_notice_timer.start()

    def animate_discord_status(self, height):
        animation = self.discord_status_animation
        animation.stop()
        animation.setStartValue(self.discord_status.maximumHeight())
        animation.setEndValue(height)
        animation.start()

    def update_discord_activity(self, *_):
        current = self.stack.currentWidget()
        custom = SETTINGS.get("discord_custom_status")
        if not self.discord_checkbox.isChecked():
            details = None
        elif self.can_manage_discord_status and isinstance(custom, str) and custom.strip():
            details = custom.strip()[:128]
        elif self.montage_window is not None:
            details = DISCORD_ACTIVITIES["edit"]
        elif current is self.pages["img"]:
            details = DISCORD_ACTIVITIES[self.converters.currentWidget().kind]
        else:
            kind = next((kind for kind, page in self.pages.items() if page is current), None)
            details = DISCORD_ACTIVITIES.get(kind, "Находится в главном меню")
        self.discord_presence.set_activity(details)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "menu_content"):
            return
        width, height = event.size().toTuple()
        extra_width = max(0, width - 820)
        self.menu_content.setMaximumWidth(min(1200, 740 + extra_width * 2 // 3))
        rows = (len(self.cards) + 1) // 2
        card_height = min(100, 72 + extra_width // 22, max(42, (height - 150 - 12 * (rows - 1)) // rows))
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
        if kind == "gif_editor":
            layout.setSpacing(12)
            self.gif_editor = GifEditor(page)
            self.gif_editor.batch.finished.connect(self.close_after_batch)
            self.batches.append(self.gif_editor.batch)
            layout.addWidget(self.gif_editor, 1)
            return page
        if kind == "img":
            header.itemAt(1).widget().setText("Конвертер")
            layout.setContentsMargins(8, 8, 8, 8)
            layout.setSpacing(6)
            self.converters = ConverterTabs()
            for index in range(self.converters.count()):
                batch = self.converters.widget(index).batch
                batch.finished.connect(self.close_after_batch)
                self.batches.append(batch)
            layout.addWidget(self.converters, 1)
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
        if kind in ("img", "vid", "aud"):
            self.converters.setCurrentIndex(("img", "vid", "aud").index(kind))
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
        self.update_discord_activity()

    def montage_closed(self, *_):
        self.montage_window = None
        self.update_discord_activity()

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
        if kind == "img":
            kind = self.converters.currentWidget().kind
        if kind == "tags" and not self.tags.can_leave():
            return
        if kind == "image_editor" and not self.image_editor.can_leave():
            return
        if kind == "gif_editor" and not self.gif_editor.can_leave():
            return
        if kind:
            self.stack.setCurrentWidget(self.menu)
            button = self.gif_menu_button if kind == "gif_editor" else self.cards[kind]
            button.setFocus()

    def update_shortcuts(self):
        on_menu = self.stack.currentWidget() is self.menu
        if self.discord_admin_shortcut is not None:
            self.discord_admin_shortcut.setEnabled(on_menu)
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
        if not self.closing_after_batch and not self.gif_editor.can_discard():
            self.open_page("gif_editor")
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
