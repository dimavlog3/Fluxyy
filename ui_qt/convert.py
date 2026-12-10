import os
import tempfile
from functools import partial
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from PIL.ImageQt import ImageQt

from core.catalog import CONVERSIONS, LOSSLESS
from core.download import Stopped
from core.media import SIZES
from core.preview import build_cover_preview, load_preview
from core.util import human, plural, unique_path
from ui_qt.conversion_controls import DropArea
from ui_qt.file_table import FileTable, choose_files, collect_files, locate_ffmpeg
from ui_qt.jobs import BatchControls, BatchOutput, BatchSkipped, Task
from ui_qt.options import OptionsForm


def convert_file(source, job, progress, status, *, options, fmt, quality, folder, extension, suffix=""):
    source = Path(source)
    directory = Path(folder) if folder else source.parent
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".converter-", dir=directory) as work_dir:
        temporary = Path(work_dir, "output" + extension)
        options(source, temporary, fmt, quality, job, progress)
        if job.stop:
            raise Stopped()
        if suffix:
            source_size, result_size = source.stat().st_size, temporary.stat().st_size
            if result_size >= source_size:
                raise BatchSkipped("Размер не уменьшился")
        stem = source.stem + suffix
        while True:
            target = Path(unique_path(directory / (stem + extension)))
            try:
                target.touch(exist_ok=False)
            except FileExistsError:
                continue
            try:
                os.replace(temporary, target)
            except OSError:
                target.unlink(missing_ok=True)
                raise
            label = (f"{target.name} · −{100 * (1 - result_size / source_size):.1f}%"
                     if suffix else target.name)
            return BatchOutput(target, label)


class ConvertPage(QWidget):
    save_finished = Signal(bool)

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.lossless = kind in LOSSLESS
        self.cfg = LOSSLESS[kind] if self.lossless else CONVERSIONS[kind]
        self.sources = []
        self.preview_token = 0
        self.estimate_cancel = Event()
        self.estimate_timer = QTimer(self, singleShot=True, interval=350)
        self.estimate_timer.timeout.connect(self.estimate)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        title = "Перетащите аудиофайлы" if kind in ("aud", "a2v", "lossless_audio") else "Перетащите видеофайлы"
        self.drop = DropArea(title, self.cfg.extensions, accept_folders=True)
        self.drop.browse_requested.connect(self.choose_sources)
        self.drop.files_dropped.connect(self.add_paths)
        layout.addWidget(self.drop)
        tools = QHBoxLayout()
        self.remove = QPushButton("Убрать")
        self.remove.clicked.connect(self.remove_selected)
        self.clear = QPushButton("Очистить")
        self.clear.clicked.connect(self.clear_files)
        self.estimate_label = QLabel(objectName="imageSecondary")
        for button in (self.remove, self.clear):
            tools.addWidget(button)
        tools.addWidget(self.estimate_label, 1)
        center = QHBoxLayout()
        self.table = FileTable(["Файл", "Статус"])
        self.table.setColumnWidth(0, 220)
        self.table.paths_dropped.connect(self.add_paths)
        self.table.itemSelectionChanged.connect(self.selection_changed)
        self.table.setMinimumHeight(90)
        center.addWidget(self.table, 1)
        self.preview_panel = QWidget()
        preview = QVBoxLayout(self.preview_panel)
        preview.setContentsMargins(0, 0, 0, 0)
        self.picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.picture.setFixedSize(200, 88 if self.cfg.extra == "cover" else 140)
        self.caption = QLabel(objectName="imageSecondary", wordWrap=True)
        self.caption.setFixedWidth(200)
        preview.addWidget(self.picture)
        preview.addWidget(self.caption)
        preview.addStretch()
        center.addWidget(self.preview_panel)
        layout.addLayout(center, 1)
        layout.addLayout(tools)
        self.options = OptionsForm(kind, self)
        self.options.save_finished.connect(self.options_changed)
        layout.addWidget(self.options)
        self.batch = BatchControls("Сжать" if self.lossless else "Конвертировать")
        self.batch.start_button.clicked.connect(self.start)
        self.batch.finished.connect(self.refresh_controls)
        layout.addWidget(self.batch)
        self.refresh_controls()
        self.update_preview()

    def choose_sources(self):
        self.add_paths(choose_files(self, self.cfg.title, self.cfg.extensions))

    def add_paths(self, paths):
        if self.batch.worker is not None:
            return
        known = {os.path.normcase(path) for path in self.sources}
        for path in collect_files(paths, self.cfg.extensions):
            if os.path.normcase(path) not in known:
                row = self.table.rowCount()
                self.sources.append(path)
                self.table.insertRow(row)
                self.table.set_value(row, 0, Path(path).name, path)
                self.table.set_value(row, 1, "")
        self.refresh_controls()
        self.options_changed()

    def remove_selected(self):
        for row in reversed(self.table.selected_rows()):
            del self.sources[row]
            self.table.removeRow(row)
        self.refresh_controls()
        self.options_changed()

    def clear_files(self):
        self.sources.clear()
        self.table.setRowCount(0)
        self.refresh_controls()
        self.options_changed()

    def selection_changed(self):
        self.refresh_controls()
        self.update_preview()

    def options_changed(self, saved=None):
        if saved is not None:
            self.save_finished.emit(saved)
        self.estimate_cancel.set()
        self.estimate_timer.start()
        self.update_preview()

    def refresh_controls(self):
        idle = self.batch.worker is None
        for widget in (self.drop, self.options, self.table):
            widget.setEnabled(idle)
        self.remove.setEnabled(idle and bool(self.table.selected_rows()))
        self.clear.setEnabled(idle and bool(self.sources))
        self.batch.start_button.setEnabled(idle and bool(self.sources))

    def estimate(self):
        files = tuple(self.sources)
        base = f"{len(files)} {plural(len(files))}" if files else ""
        self.estimate_label.setText(base)
        cfg = self.active_config()
        if files and cfg.estimate:
            cancel = self.estimate_cancel = Event()
            estimate = cfg.estimate
            fmt = cfg.default_format if self.lossless else self.options.format.currentText()
            quality = self.options.quality.value()
            Task(lambda: estimate(files, fmt, quality, lambda: not cancel.is_set()),
                 lambda total: self.estimate_label.setText(f"{base} · ≈ {human(total)}")
                 if total and not cancel.is_set() else None).start()

    def update_preview(self):
        self.preview_token += 1
        token = self.preview_token
        self.picture.clear()
        self.caption.clear()
        has_cover = self.options.cover is not None and bool(self.options.cover.text().strip())
        self.preview_panel.setVisible(bool(self.sources) or has_cover)
        if self.preview_panel.isHidden():
            return
        if self.options.cover is not None:
            cover = self.options.cover.text().strip()
            size = self.options.size.currentText()

            def preview():
                image, caption = build_cover_preview(cover, size)
                return image, caption, False
        elif self.sources:
            selection = self.table.selected_rows()
            path = self.sources[selection[0] if selection else 0]
            preview = partial(load_preview, path)
        else:
            return
        Task(preview, lambda result: self.show_preview(token, result),
             lambda error: self.show_preview(token, (None, error, False))).start()

    def show_preview(self, token, result):
        if token != self.preview_token:
            return
        picture, caption, audio = result
        if picture:
            pixmap = QPixmap.fromImage(ImageQt(picture))
            self.picture.setPixmap(pixmap.scaled(self.picture.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation))
        elif audio:
            self.picture.setText("♪")
        self.caption.setText(caption)

    def active_config(self):
        if self.lossless and not self.options.lossless.isChecked():
            return CONVERSIONS["aud" if self.cfg is LOSSLESS["lossless_audio"] else "vid"]
        return self.cfg

    def start(self):
        if self.batch.worker is not None or not self.sources:
            return
        if self.cfg.needs_ffmpeg and not locate_ffmpeg(self):
            self.batch.status.setText("FFmpeg не найден")
            return
        cfg = self.active_config()
        fmt = cfg.default_format if self.lossless else self.options.format.currentText()
        convert = cfg.convert
        if self.options.cover is not None:
            convert = partial(convert, size=SIZES[self.options.size.currentText()],
                              cover=self.options.cover.text().strip())
        work = partial(convert_file, options=convert, fmt=fmt, quality=self.options.quality.value(),
                       folder=self.options.folder.text().strip(), extension=cfg.formats[fmt][0],
                       suffix=("-lossless" if self.options.lossless.isChecked() else "-compressed")
                       if self.lossless else "")
        for row in range(self.table.rowCount()):
            self.table.set_value(row, 1, "В очереди")
        self.batch.start(self.sources, work, "Сжатие…" if self.lossless else "Конвертация…",
                         self.set_row_status, reveal_file=self.options.reveal_file.isChecked())
        self.refresh_controls()

    def set_row_status(self, row, status):
        self.table.set_value(row, 1, status)
