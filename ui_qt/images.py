import os
from itertools import count
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QSizePolicy,
    QStyle, QVBoxLayout, QWidget,
)

from core.images import IMG_IN
from core.settings import SETTINGS, save_settings
from core.util import human
from ui_qt.anim import SmoothProgressBar
from ui_qt.image_workers import ThumbnailWorker, Worker
from ui_qt.conversion_controls import DropArea, FormatButtons, QualitySlider
from ui_qt.reveal_output import reveal_output, reveal_output_checkbox


FORMATS = ("PNG", "JPG", "WEBP", "ICO", "PDF", "BMP")
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
DEFAULT_ICO_SIZES = (16, 32, 48, 256)
THUMBNAIL_SIZE = 38


class ImageRow(QWidget):
    def __init__(self, path, size):
        super().__init__()
        self.path = path
        self.name = Path(path).name
        self.thumbnail = QLabel()
        self.thumbnail.setFixedSize(THUMBNAIL_SIZE, THUMBNAIL_SIZE)
        self.thumbnail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_icon(self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon))
        self.caption = QLabel(self.name)
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.caption.setToolTip(path)
        size_label = QLabel(human(size), objectName="imageSecondary")
        size_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.remove = QPushButton("×", objectName="imageRemove")
        self.remove.setAccessibleName(f"Удалить {self.name}")
        self.remove.setToolTip("Удалить из списка")
        self.remove.setFixedSize(28, 27)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(12)
        layout.addWidget(self.thumbnail)
        layout.addWidget(self.caption, 1)
        layout.addWidget(size_label)
        layout.addWidget(self.remove)

    def set_icon(self, icon):
        self.thumbnail.setPixmap(icon.pixmap(self.thumbnail.size()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.caption.width()
        self.caption.setText(self.caption.fontMetrics().elidedText(self.name, Qt.TextElideMode.ElideRight, width))


class ImagesPanel(QWidget):
    save_finished = Signal(bool)
    batch_finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self.errors = []
        self.rows = {}
        self.known_paths = set()
        self.identifiers = count()
        stored = SETTINGS.get("img")
        self.options = dict(stored) if isinstance(stored, dict) else {}
        stored_sizes = SETTINGS.get("img_ico_sizes")
        selected_sizes = stored_sizes if isinstance(stored_sizes, (list, tuple)) else DEFAULT_ICO_SIZES

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.drop = DropArea("Перетащите изображения", IMG_IN)
        self.drop.files_dropped.connect(self.add_files)
        self.drop.browse_requested.connect(self.choose_files)
        layout.addWidget(self.drop)

        self.files = QListWidget(objectName="imageFiles")
        self.files.setAccessibleName("Изображения для конвертации")
        self.files.setUniformItemSizes(True)
        self.files.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files.setMinimumHeight(82)
        layout.addWidget(self.files, 1)

        self.options_widget = QWidget()
        options_layout = QVBoxLayout(self.options_widget)
        options_layout.setContentsMargins(0, 0, 0, 0)
        options_layout.setSpacing(8)
        format_row = QHBoxLayout()
        format_row.addWidget(QLabel("Формат", objectName="imageFieldLabel"))
        self.formats = FormatButtons(FORMATS)
        saved_format = self.options.get("fmt")
        self.formats.setCurrentText(saved_format if saved_format in FORMATS else "PNG")
        format_row.addWidget(self.formats, 1)
        options_layout.addLayout(format_row)

        self.quality_row = QWidget()
        quality_layout = QHBoxLayout(self.quality_row)
        quality_layout.setContentsMargins(0, 0, 0, 0)
        quality_layout.addWidget(QLabel("Качество", objectName="imageFieldLabel"))
        self.quality = QualitySlider()
        try:
            quality = int(self.options.get("q", 90))
        except (ValueError, TypeError, OverflowError):
            quality = 90
        self.quality.setValue(quality)
        quality_layout.addWidget(self.quality, 1)
        options_layout.addWidget(self.quality_row)

        self.ico_row = QWidget()
        ico_layout = QHBoxLayout(self.ico_row)
        ico_layout.setContentsMargins(0, 0, 0, 0)
        ico_layout.addWidget(QLabel("Размеры, px", objectName="imageFieldLabel"))
        self.sizes = {}
        for size in ICO_SIZES:
            choice = QCheckBox(str(size))
            choice.setChecked(size in selected_sizes)
            choice.toggled.connect(self.persist)
            self.sizes[size] = choice
            ico_layout.addWidget(choice)
        ico_layout.addStretch()
        options_layout.addWidget(self.ico_row)

        folder_row = QHBoxLayout()
        folder_label = QLabel("&Папка", objectName="imageFieldLabel")
        self.folder = QLineEdit()
        self.folder.setAccessibleName("Папка сохранения")
        self.folder.setPlaceholderText("Рядом с исходными файлами")
        saved_folder = self.options.get("out")
        if isinstance(saved_folder, str):
            self.folder.setText(saved_folder)
        folder_label.setBuddy(self.folder)
        folder_row.addWidget(folder_label)
        folder_row.addWidget(self.folder, 1)
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self.choose_folder)
        folder_row.addWidget(browse)
        options_layout.addLayout(folder_row)
        self.reveal_file = reveal_output_checkbox(self.options)
        self.reveal_file.toggled.connect(self.persist)
        options_layout.addWidget(self.reveal_file)
        layout.addWidget(self.options_widget)

        bottom = QHBoxLayout()
        self.start_button = QPushButton("Конвертировать")
        self.start_button.setProperty("accent", True)
        self.start_button.clicked.connect(self.start)
        self.stop_button = QPushButton("Стоп")
        self.stop_button.clicked.connect(self.cancel)
        self.progress = SmoothProgressBar()
        self.progress.setAccessibleName("Прогресс конвертации")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.status = QLabel(objectName="imageSecondary")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.error_button = QPushButton("Ошибки…")
        self.error_button.clicked.connect(self.show_errors)
        for widget in (self.start_button, self.stop_button, self.error_button):
            bottom.addWidget(widget)
        bottom.addWidget(self.status, 1)
        layout.addWidget(self.progress)
        layout.addLayout(bottom)
        for widget in (self.stop_button, self.progress, self.error_button):
            widget.hide()

        self.formats.currentTextChanged.connect(self.persist)
        self.quality.valueChanged.connect(self.persist)
        self.folder.editingFinished.connect(self.persist)
        self.refresh_options()

    def selected_format(self):
        return self.formats.currentText()

    def selected_sizes(self):
        return tuple(size for size, choice in self.sizes.items() if choice.isChecked())

    def refresh_options(self):
        fmt = self.selected_format()
        self.quality_row.setVisible(fmt in ("JPG", "WEBP"))
        self.ico_row.setVisible(fmt == "ICO")
        self.start_button.setEnabled(
            self.worker is None and bool(self.rows) and (fmt != "ICO" or bool(self.selected_sizes()))
        )

    def persist(self):
        self.options.update(fmt=self.selected_format(), q=self.quality.value(), out=self.folder.text())
        self.options["reveal_file"] = self.reveal_file.isChecked()
        SETTINGS["img"] = self.options.copy()
        SETTINGS["img_ico_sizes"] = list(self.selected_sizes())
        self.save_finished.emit(save_settings())
        self.refresh_options()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку сохранения", self.folder.text())
        if folder:
            self.folder.setText(folder)
            self.persist()

    def choose_files(self):
        patterns = " ".join(f"*{extension}" for extension in IMG_IN)
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите изображения", "", f"Изображения ({patterns})")
        self.add_files(paths)

    @Slot(list)
    def add_files(self, paths):
        if self.worker is not None:
            return
        thumbnails = []
        for source in paths:
            path = Path(os.path.abspath(source))
            key = os.path.normcase(path)
            if key in self.known_paths or path.suffix.lower() not in IMG_IN or not path.is_file():
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            identifier = next(self.identifiers)
            row = ImageRow(str(path), size)
            row.remove.clicked.connect(lambda checked=False, row_id=identifier: self.remove_file(row_id))
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, THUMBNAIL_SIZE + 8))
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{path.name}, {human(size)}")
            self.files.addItem(item)
            self.files.setItemWidget(item, row)
            self.rows[identifier] = (item, row)
            self.known_paths.add(key)
            thumbnails.append((identifier, str(path)))
        if thumbnails:
            worker = ThumbnailWorker(thumbnails, THUMBNAIL_SIZE)
            worker.s.ready.connect(self.set_thumbnail, Qt.ConnectionType.QueuedConnection)
            QThreadPool.globalInstance().start(worker)
        self.refresh_options()

    @Slot(int, QImage)
    def set_thumbnail(self, identifier, image):
        if identifier in self.rows:
            self.rows[identifier][1].set_icon(QIcon(QPixmap.fromImage(image)))

    def remove_file(self, identifier):
        item, row = self.rows.pop(identifier)
        self.known_paths.remove(os.path.normcase(row.path))
        self.files.takeItem(self.files.row(item))
        self.refresh_options()

    def start(self):
        if not self.start_button.isEnabled():
            return
        fmt = self.selected_format()
        files = [row.path for _, row in self.rows.values()]
        self.worker = Worker(files, fmt, self.quality.value(), self.folder.text().strip(),
                             ico_sizes=self.selected_sizes() if fmt == "ICO" else None)
        self.worker.s.progress.connect(self.update_progress, Qt.ConnectionType.QueuedConnection)
        self.worker.s.done.connect(self.finish, Qt.ConnectionType.QueuedConnection)
        self.errors = []
        self.error_button.hide()
        self.status.setText("Конвертация…")
        self.status.setToolTip("")
        self.progress.setRange(0, len(files))
        self.progress.setValue(0)
        self.progress.show()
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        self.set_busy(True)
        QThreadPool.globalInstance().start(self.worker)

    def set_busy(self, busy):
        for widget in (self.drop, self.files, self.options_widget):
            widget.setEnabled(not busy)
        self.refresh_options()

    def cancel(self):
        if self.worker is not None:
            self.worker.job.cancel()
            self.stop_button.setEnabled(False)
            self.status.setText("Останавливаю…")

    @Slot(int, str)
    def update_progress(self, index, filename):
        self.progress.setValue(index)
        if not self.worker.job.stop:
            message = f"{index} из {self.progress.maximum()} · {filename}"
            self.status.setText(message)
            self.status.setToolTip(message)

    @Slot(list, object)
    def finish(self, errors, last_output_path):
        stopped = self.worker.job.stop
        self.worker = None
        self.errors = errors
        success = max(0, self.progress.value()) - len(errors)
        result = "Остановлено" if stopped else "Готово"
        if errors:
            result += f" · Ошибок: {len(errors)}"
        self.status.setText(f"{result} · Файлов: {success}")
        if self.reveal_file.isChecked() and last_output_path is not None and not stopped:
            try:
                reveal_output(last_output_path)
            except OSError:
                self.status.setText(self.status.text() + " · Не удалось открыть папку")
        self.status.setToolTip("")
        self.stop_button.hide()
        self.error_button.setVisible(bool(errors))
        self.set_busy(False)
        self.batch_finished.emit()

    def show_errors(self):
        dialog = QMessageBox(QMessageBox.Icon.Warning, "Ошибки конвертации",
                             f"Не удалось обработать файлов: {len(self.errors)}", parent=self)
        details = "\n\n".join(f"{filename}\n{error}" for filename, error in self.errors)
        dialog.setDetailedText(details)
        dialog.exec()
