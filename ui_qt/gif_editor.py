from bisect import bisect_right
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QSignalBlocker, Qt, QTimer, Slot
from PySide6.QtGui import QMovie
from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStyle, QVBoxLayout, QWidget,
)

from core.ffmpeg import find_ffmpeg
from core.gif_edit import DITHER_MODES, GifOptions, estimate_gif_size, probe_gif, render_gif_preview, save_gif
from core.job import Job
from core.util import human
from ui_qt.file_table import locate_ffmpeg
from ui_qt.gif_editor_widgets import GifPreview, TrimTimeline
from ui_qt.jobs import BatchControls, Task
from ui_qt.reveal_output import reveal_output


def spin(minimum, maximum, value, *, decimals=0, suffix=""):
    box = QDoubleSpinBox() if decimals else QSpinBox()
    if decimals:
        box.setDecimals(decimals)
    box.setRange(minimum, maximum)
    box.setValue(value)
    box.setSuffix(suffix)
    box.setKeyboardTracking(False)
    box.setSizePolicy(QSizePolicy.Policy.Ignored, box.sizePolicy().verticalPolicy())
    box.setMinimumWidth(76)
    return box


def field_row(*widgets):
    row = QHBoxLayout()
    row.setSpacing(5)
    for widget in widgets:
        row.addWidget(widget)
    return row


def icon_button(parent, icon, title):
    button = QPushButton(parent.style().standardIcon(icon), "", accessibleName=title, toolTip=title)
    button.setFixedWidth(32)
    return button


def dropped_gif(event):
    for url in event.mimeData().urls():
        if url.isLocalFile():
            path = Path(url.toLocalFile())
            if path.suffix.lower() == ".gif" and path.is_file():
                return path
    return None


class GifEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent, objectName="gifEditor")
        self.setAcceptDrops(True)
        self.source = self.info = self.output = None
        self.loading = False
        self.movie = None
        self.movie_buffer = None
        self.showing_output = False
        self.showing_live = False
        self.resize_preview_active = False
        self.playing = False
        self.export_destination = None
        self.output_bytes = None
        self.export_error = ""
        self.saved_state = self.export_state = None
        self.preview_request = self.preview_job = self.preview_data = None
        self.frame_order = []
        self.frame_changes = False
        self.current_frame = 0
        self.play_timer = QTimer(self, singleShot=True)
        self.play_timer.timeout.connect(self.advance_preview)
        self.render_timer = QTimer(self, singleShot=True, interval=400)
        self.render_timer.timeout.connect(self.render_live_preview)

        self.open_button = QPushButton("Открыть GIF…")
        self.open_button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.open_button.setMinimumWidth(106)
        self.open_button.clicked.connect(self.choose_source)
        self.source_info = QLabel(objectName="imageSecondary")
        self.source_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.picture = GifPreview()
        self.picture.installEventFilter(self)
        self.picture.crop_started.connect(self.pause_preview)
        self.picture.crop_drawn.connect(self.apply_crop)
        self.picture.resize_started.connect(self.pause_preview)
        self.picture.size_dragged.connect(self.apply_dragged_size)
        self.preview_name = QLabel(objectName="gifPreviewName")
        self.preview_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.play_button = icon_button(self, QStyle.StandardPixmap.SP_MediaPlay, "Воспроизвести")
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(self.toggle_playback)
        self.previous_frame = icon_button(self, QStyle.StandardPixmap.SP_MediaSkipBackward, "Предыдущий кадр")
        self.next_frame = icon_button(self, QStyle.StandardPixmap.SP_MediaSkipForward, "Следующий кадр")
        self.previous_frame.clicked.connect(lambda: self.step_frame(-1))
        self.next_frame.clicked.connect(lambda: self.step_frame(1))
        self.live_button = QPushButton("Предпросмотр", toolTip="Уменьшенная копия первых трёх секунд результата.")
        self.live_button.setEnabled(False)
        self.live_button.clicked.connect(self.switch_live_preview)
        self.switch_button = QPushButton("Готовый GIF")
        self.switch_button.setEnabled(False)
        self.switch_button.clicked.connect(self.switch_preview)
        for button in (self.live_button, self.switch_button):
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setMinimumWidth(102)

        preview = QVBoxLayout()
        preview.setSpacing(5)
        preview.addWidget(self.open_button, alignment=Qt.AlignmentFlag.AlignLeft)
        preview.addWidget(self.source_info)
        preview.addWidget(self.picture, 1)
        playback = field_row(self.previous_frame, self.play_button, self.next_frame)
        playback.addWidget(self.preview_name, 1)
        preview.addLayout(playback)
        self.frame_label = QLabel("Кадр", objectName="imageSecondary")
        self.frame_delay = spin(10, 655350, 100, suffix=" мс")
        self.frame_delay.setMinimumWidth(91)
        self.frame_delay.setSingleStep(10)
        self.frame_delay.setAccessibleName("Задержка кадра")
        self.frame_delay.installEventFilter(self)
        self.frame_delay.editingFinished.connect(self.change_delay)
        self.delete_frame = icon_button(self, QStyle.StandardPixmap.SP_TrashIcon, "Удалить кадр")
        self.delete_frame.clicked.connect(self.remove_frame)
        self.frame_tools = QWidget()
        frame_row = field_row(self.frame_label, self.frame_delay, self.delete_frame)
        frame_row.setContentsMargins(0, 0, 0, 0)
        self.frame_tools.setLayout(frame_row)
        preview.addWidget(self.frame_tools)
        self.timeline = TrimTimeline()
        self.timeline.range_changed.connect(self.trim_from_timeline)
        self.timeline.position_chosen.connect(self.seek_preview)
        preview.addWidget(self.timeline)

        self.start = spin(0, 0, 0, decimals=2, suffix=" с")
        self.end = spin(0, 0, 0, decimals=2, suffix=" с")
        self.start.valueChanged.connect(self.trim_from_fields)
        self.end.valueChanged.connect(self.trim_from_fields)
        self.trim_fields = QWidget()
        trim_row = field_row(QLabel("От"), self.start, QLabel("До"), self.end)
        trim_row.setContentsMargins(0, 0, 0, 0)
        self.trim_fields.setLayout(trim_row)
        self.start.setAccessibleName("Начало отрезка")
        self.end.setAccessibleName("Конец отрезка")
        preview.addWidget(self.trim_fields)
        preview.addLayout(field_row(self.live_button, self.switch_button))
        self.fps = spin(0.002, 100, 15, decimals=3)
        self.keep_delays = QCheckBox("Сохранить задержки кадров")
        self.speed = spin(0.05, 20, 1, decimals=2, suffix="×")
        self.speed.setSingleStep(0.25)
        self.reverse = QCheckBox("Обратный порядок")
        self.mirror = QCheckBox("По горизонтали")
        self.rotation = QComboBox()
        for angle in (0, 90, 180, 270):
            self.rotation.addItem(f"{angle}°", angle)
        self.crop = QPushButton("Кадрировать", checkable=True, objectName="gifCropButton",
                                toolTip="Выделите прямоугольник мышью на исходном кадре.")
        self.crop.toggled.connect(self.crop_toggled)
        self.crop.toggled.connect(self.update_options)
        self.crop_x, self.crop_y = spin(0, 0, 0), spin(0, 0, 0)
        self.crop_width, self.crop_height = spin(1, 1, 1), spin(1, 1, 1)
        self.resize_output = QCheckBox("Изменить размер")
        self.resize_output.setToolTip("Размер можно менять за углы рамки на исходном кадре.")
        self.resize_output.toggled.connect(self.resize_toggled)
        self.width, self.height = spin(1, 65535, 1), spin(1, 65535, 1)
        self.lock_size = QCheckBox("Сохранять пропорции")
        self.percent = spin(0.1, 10000, 100, decimals=1, suffix=" %")
        self.size_preset = QComboBox()
        self.size_preset.addItem("Выбрать пресет")
        for percent in (25, 50, 75, 100, 150, 200):
            self.size_preset.addItem(f"{percent} %", ("percent", percent))
        for length in (320, 480, 720, 1080):
            self.size_preset.addItem(f"{length} px по длинной стороне", ("length", length))
        self.size_preset.activated.connect(self.apply_preset)
        self.percent.valueChanged.connect(lambda value: self.apply_percent(value, show_handles=True))
        self.width.valueChanged.connect(lambda: self.dimension_changed(by_width=True))
        self.height.valueChanged.connect(lambda: self.dimension_changed(by_width=False))
        self.lock_size.toggled.connect(self.lock_changed)
        self.rotation.currentIndexChanged.connect(self.base_dimensions_changed)
        self.crop.toggled.connect(self.base_dimensions_changed)
        self.crop_width.valueChanged.connect(self.base_dimensions_changed)
        self.crop_height.valueChanged.connect(self.base_dimensions_changed)
        self.resize_output.toggled.connect(self.base_dimensions_changed)
        self.colors = spin(4, 256, 256)
        self.dither = QComboBox()
        for code, label in DITHER_MODES.items():
            self.dither.addItem(label, code)
        self.loop = QComboBox()
        for label, count in (("Как у исходника", None), ("Без повторов", -1),
                             ("Бесконечно", 0), ("Задать повторы", 1)):
            self.loop.addItem(label, count)
        self.repeats = spin(1, 65535, 1)

        fields = QWidget()
        form = QFormLayout(fields)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow("Кадров в секунду", self.fps)
        form.addRow(self.keep_delays)
        form.addRow("Скорость", self.speed)
        form.addRow(self.reverse)
        form.addRow("Поворот", self.rotation)
        form.addRow("Отразить", self.mirror)
        form.addRow(self.crop)
        form.addRow("Смещение X / Y", field_row(self.crop_x, self.crop_y))
        form.addRow("Ширина / высота кадра", field_row(self.crop_width, self.crop_height))
        form.addRow(self.resize_output)
        form.addRow("Ширина / высота GIF", field_row(self.width, self.height))
        form.addRow(self.lock_size)
        form.addRow("Масштаб", self.percent)
        form.addRow("Пресеты", self.size_preset)
        form.addRow("Цветов в палитре", self.colors)
        form.addRow("Дизеринг", self.dither)
        form.addRow("Зацикливание", field_row(self.loop, self.repeats))
        self.settings = QScrollArea(widgetResizable=True)
        self.settings.setFrameShape(QScrollArea.Shape.NoFrame)
        self.settings.setWidget(fields)
        self.settings.setEnabled(False)
        for child in fields.findChildren(QAbstractSpinBox):
            child.valueChanged.connect(self.update_options)
        for child in fields.findChildren(QComboBox):
            child.currentIndexChanged.connect(self.update_options)
            child.setSizePolicy(QSizePolicy.Policy.Ignored, child.sizePolicy().verticalPolicy())
            child.setMinimumWidth(88)
        for child in fields.findChildren(QCheckBox):
            child.toggled.connect(self.update_options)

        self.estimate = QLabel(wordWrap=True, objectName="gifEstimate")
        self.batch = BatchControls("Сохранить как…")
        self.batch.start_button.setEnabled(False)
        self.batch.start_button.clicked.connect(self.choose_destination)
        self.batch.succeeded.connect(self.export_succeeded)
        self.batch.finished.connect(self.export_finished)
        self.batch.status.setWordWrap(True)
        self.folder_button = QPushButton("Открыть папку", objectName="gifFolderButton")
        self.folder_button.setEnabled(False)
        self.folder_button.clicked.connect(self.open_output_folder)
        self.batch.action_row.insertWidget(2, self.folder_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        workspace = QHBoxLayout()
        workspace.setSpacing(12)
        workspace.addLayout(preview, 1)
        workspace.addWidget(self.settings, 1)
        self.settings.setMinimumWidth(226)
        layout.addLayout(workspace, 1)
        layout.addWidget(self.estimate)
        layout.addWidget(self.batch)
        self.update_frame_controls()

    def can_open_source(self):
        return not self.loading and self.batch.worker is None

    def document_state(self):
        if self.info is not None:
            order = tuple(self.frame_order) if self.frame_changes else None
            return self.options(), order, self.info.delays

    def has_unsaved(self):
        return self.info is not None and self.document_state() != self.saved_state

    def can_discard(self):
        if not self.has_unsaved():
            return True
        dialog = QMessageBox(QMessageBox.Icon.Question, "Редактор GIF",
                             "Отбросить несохранённые изменения?", parent=self)
        discard = dialog.addButton("Отбросить", QMessageBox.ButtonRole.DestructiveRole)
        cancel = dialog.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        return dialog.clickedButton() is discard

    def can_leave(self):
        if not self.can_open_source() or not self.can_discard():
            return False
        if self.has_unsaved():
            self.close_movie()
            self.source = self.info = self.output = self.saved_state = self.output_bytes = None
            self.showing_output = self.showing_live = False
            self.invalidate_preview()
            self.picture.set_crop(None)
            self.picture.set_resize(None)
            self.picture.set_frame()
            self.picture.setText("Откройте GIF для просмотра")
            for label in (self.source_info, self.preview_name, self.estimate, self.batch.status):
                label.clear()
                label.setToolTip("")
            self.batch.progress.hide()
            self.settings.setEnabled(False)
            self.batch.start_button.setEnabled(False)
            self.folder_button.setEnabled(False)
            self.switch_button.setEnabled(False)
            self.update_frame_controls()
        return True

    def dragEnterEvent(self, event):
        if self.can_open_source() and dropped_gif(event) is not None:
            event.acceptProposedAction()

    def dropEvent(self, event):
        if self.can_open_source() and (path := dropped_gif(event)) is not None:
            event.acceptProposedAction()
            self.open_source(path)

    def choose_source(self):
        start = str(self.source.parent) if self.source else ""
        path, _ = QFileDialog.getOpenFileName(self, "Открыть GIF", start, "GIF (*.gif)")
        if path:
            self.open_source(Path(path))

    def open_source(self, path):
        if not self.can_open_source() or not self.can_discard():
            return
        self.loading = True
        self.invalidate_preview()
        self.update_frame_controls()
        self.open_button.setEnabled(False)
        self.settings.setEnabled(False)
        self.batch.start_button.setEnabled(False)
        self.batch.status.setText("Открываю GIF…")
        self.batch.status.setToolTip("")

        def loaded(info):
            self.source, self.info, self.output = path, info, None
            self.output_bytes = None
            self.folder_button.setEnabled(False)
            self.frame_order = list(range(info.frames))
            self.frame_changes = False
            self.set_trim(0, info.duration)
            self.fps.setValue(info.fps)
            self.keep_delays.setChecked(False)
            self.speed.setValue(1)
            self.rotation.setCurrentIndex(0)
            self.reverse.setChecked(False)
            self.mirror.setChecked(False)
            self.crop.setChecked(False)
            self.crop_x.setRange(0, info.width - 1)
            self.crop_y.setRange(0, info.height - 1)
            self.crop_x.setValue(0)
            self.crop_y.setValue(0)
            self.crop_width.setRange(1, info.width)
            self.crop_height.setRange(1, info.height)
            self.crop_width.setValue(info.width)
            self.crop_height.setValue(info.height)
            self.resize_output.setChecked(False)
            self.width.setValue(info.width)
            self.height.setValue(info.height)
            self.lock_size.setChecked(True)
            self.set_percent_value(100)
            self.size_preset.setCurrentIndex(0)
            self.colors.setValue(256)
            self.dither.setCurrentIndex(0)
            self.loop.setCurrentIndex(0)
            self.repeats.setValue(1)
            self.update_source_info()
            self.saved_state = self.document_state()
            self.show_preview(path, output=False)
            self.batch.progress.hide()
            self.batch.status.clear()
            self.finish_loading()

        def failed(message):
            self.batch.status.clear()
            self.finish_loading()
            if self.isVisible():
                QMessageBox.warning(self, "Не удалось открыть GIF", message)

        Task(lambda: probe_gif(path), loaded, failed).start()

    def finish_loading(self):
        self.loading = False
        self.open_button.setEnabled(True)
        self.settings.setEnabled(self.info is not None)
        self.update_frame_controls()
        self.update_options()

    def options(self):
        crop = None
        if self.crop.isChecked():
            crop = (self.crop_x.value(), self.crop_y.value(), self.crop_width.value(), self.crop_height.value())
        loop = self.loop.currentData()
        if loop is None:
            loop = self.info.loop
        elif loop == 1:
            loop = self.repeats.value()
        return GifOptions(
            self.start.value(), self.end.value(), None if self.keep_delays.isChecked() else self.fps.value(),
            self.speed.value(),
            reverse=self.reverse.isChecked(), rotation=self.rotation.currentData(), mirror=self.mirror.isChecked(),
            crop=crop, size=(self.width.value(), self.height.value()) if self.resize_output.isChecked() else None,
            colors=self.colors.value(), dither=self.dither.currentData(), loop=loop,
        )

    def update_options(self):
        if self.info is None or self.loading:
            return
        for field in (self.crop_x, self.crop_y, self.crop_width, self.crop_height):
            field.setEnabled(self.crop.isChecked())
        for field in (self.width, self.height, self.lock_size, self.percent, self.size_preset):
            field.setEnabled(self.resize_output.isChecked())
        self.fps.setEnabled(not self.keep_delays.isChecked())
        self.repeats.setEnabled(self.loop.currentData() == 1)
        opts = self.options()
        interactive = not self.showing_output and self.batch.worker is None
        resize = opts.size if interactive and self.resize_preview_active else None
        self.picture.set_crop(opts.crop if interactive and resize is None else None)
        self.picture.set_resize(resize, crop=opts.crop, rotation=opts.rotation, mirror=opts.mirror)
        try:
            estimated = estimate_gif_size(self.info, opts)
        except ValueError as exc:
            self.estimate.setText(str(exc))
            self.batch.start_button.setEnabled(False)
            self.invalidate_preview()
        else:
            self.queue_live_preview()
            if self.preview_data is not None:
                estimated = estimate_gif_size(self.info, opts, sample_size=len(self.preview_data))
            width, height = opts.output_size(self.info)
            actual = f" · сохранено {human(self.output_bytes)}" if self.output_bytes is not None and not self.has_unsaved() else ""
            self.estimate.setText(
                f"Результат · {width} × {height} · {opts.duration:.2f} с · оценка {human(estimated)}{actual}"
            )
            self.batch.start_button.setEnabled(self.batch.worker is None)

    def choose_destination(self):
        if not locate_ffmpeg(self):
            return
        dialog = QFileDialog(self, "Сохранить GIF")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter("GIF (*.gif)")
        dialog.setDefaultSuffix("gif")
        dialog.selectFile(str(self.source.with_name(f"{self.source.stem}_edit.gif")))
        if dialog.exec():
            destination = Path(dialog.selectedFiles()[0])
            if destination.suffix.lower() != ".gif":
                QMessageBox.warning(self, "Сохранение GIF", "Укажите расширение .gif.")
                return
            self.start_export(destination)

    def start_export(self, destination):
        opts, info = self.options(), self.info
        frame_order = tuple(self.frame_order) if self.frame_changes else None
        source = self.source
        self.export_state = self.document_state()
        self.export_destination = destination
        self.export_error = ""
        self.batch.status.setToolTip("")
        self.open_button.setEnabled(False)
        self.settings.setEnabled(False)
        if self.showing_output and not self.showing_live:
            self.show_preview(self.source, output=False)
        self.switch_button.setEnabled(False)

        def work(job, progress):
            save_gif(source, destination, info, opts, job, progress, frame_order=frame_order)

        self.invalidate_preview()
        self.batch.start_task(work, "Сохраняю GIF…", self.export_failed)
        self.update_frame_controls()
        self.update_options()

    def export_failed(self, message):
        self.export_error = message

    @Slot()
    def export_succeeded(self):
        self.output = self.export_destination
        self.saved_state = self.export_state
        try:
            self.output_bytes = self.output.stat().st_size
        except OSError:
            self.output_bytes = None
        self.folder_button.setEnabled(True)
        self.batch.progress.setValue(1000)
        self.batch.status.setText(f"Сохранено · {self.output.name}")
        self.show_preview(self.output, output=True)

    @Slot()
    def export_finished(self):
        if self.export_error:
            self.batch.status.setText("Не удалось сохранить GIF")
            self.batch.status.setToolTip(self.export_error)
            if self.isVisible() and self.isEnabled():
                QMessageBox.warning(self, "Не удалось сохранить GIF", self.export_error)
        self.open_button.setEnabled(True)
        self.settings.setEnabled(True)
        self.switch_button.setEnabled(self.output is not None)
        self.update_frame_controls()
        self.update_options()

    def open_output_folder(self):
        if self.output is not None:
            try:
                reveal_output(self.output)
            except OSError as exc:
                QMessageBox.warning(self, "Не удалось открыть папку", str(exc))

    def update_source_info(self):
        info = self.info
        text = (
            f"{info.width} × {info.height} · {info.frames} кадр. · "
            f"{info.duration:.2f} с · {info.fps:.2f} FPS · {human(info.size)}"
        )
        self.source_info.setText(text)
        self.source_info.setToolTip(text)

    def set_trim(self, start, end):
        with QSignalBlocker(self.start), QSignalBlocker(self.end):
            for field, value in ((self.start, start), (self.end, end)):
                field.setMaximum(self.info.duration)
                field.setValue(value)
        self.trim_from_fields()

    def trim_from_fields(self):
        if self.info is not None:
            self.timeline.set_range(self.info.duration, self.start.value(), self.end.value())
            self.update_options()

    def trim_from_timeline(self, start, end):
        position = start if start != self.start.value() else max(start, round(end - .01, 2))
        self.set_trim(start, end)
        self.seek_preview(position)

    def seek_preview(self, seconds):
        if self.movie is None or self.showing_output:
            return
        self.pause_preview()
        self.display_frame(max(0, bisect_right(self.info.frame_starts, seconds) - 1))

    def update_frame_controls(self):
        valid = self.movie is not None and self.movie.isValid()
        count = self.preview_count() if valid else 0
        editable = valid and not self.showing_output and self.can_open_source()
        self.timeline.setEnabled(editable)
        self.trim_fields.setEnabled(editable)
        self.frame_delay.setEnabled(editable)
        self.delete_frame.setEnabled(editable and count > 1)
        self.previous_frame.setEnabled(count > 1 and self.current_frame > 0)
        self.next_frame.setEnabled(self.current_frame + 1 < count)
        self.play_button.setEnabled(count > 1)
        self.frame_label.setText(f"Кадр {self.current_frame + 1}/{count}" if count else "Кадр")
        if valid and not self.showing_output:
            with QSignalBlocker(self.frame_delay):
                self.frame_delay.setValue(self.info.delays[self.current_frame])

    def change_delay(self):
        if not self.frame_delay.isEnabled():
            return
        delays = list(self.info.delays)
        delay = max(10, ((self.frame_delay.value() + 5) // 10) * 10)
        self.frame_delay.setValue(delay)
        if delays[self.current_frame] != delay:
            delays[self.current_frame] = delay
            self.apply_frame_changes(delays)

    def remove_frame(self):
        if not self.delete_frame.isEnabled():
            return
        delays = list(self.info.delays)
        del delays[self.current_frame]
        del self.frame_order[self.current_frame]
        self.apply_frame_changes(delays)

    def apply_frame_changes(self, delays):
        self.pause_preview()
        previous_end = self.info.duration
        self.info = self.info.with_delays(delays)
        start = min(self.start.value(), self.info.duration - .01)
        end = self.info.duration if self.end.value() == previous_end else min(self.end.value(), self.info.duration)
        if not self.frame_changes:
            self.keep_delays.setChecked(True)
        self.frame_changes = True
        self.set_trim(round(max(0, start), 2), round(max(start + .01, end), 2))
        self.update_source_info()
        self.display_frame(min(self.current_frame, self.info.frames - 1))

    def crop_toggled(self, checked):
        if self.loading:
            return
        self.resize_preview_active = not checked and self.resize_output.isChecked()
        if checked and self.showing_output:
            self.show_preview(self.source, output=False)

    def resize_toggled(self, checked):
        self.resize_preview_active = checked
        if checked and self.showing_output and not self.loading:
            self.show_preview(self.source, output=False)

    def apply_crop(self, x, y, width, height):
        for field, value in ((self.crop_x, x), (self.crop_y, y), (self.crop_width, width), (self.crop_height, height)):
            with QSignalBlocker(field):
                field.setValue(value)
        self.base_dimensions_changed()
        self.update_options()

    def base_dimensions(self):
        width, height = (self.crop_width.value(), self.crop_height.value()) if self.crop.isChecked() else (
            self.info.width, self.info.height
        )
        return (height, width) if self.rotation.currentData() in (90, 270) else (width, height)

    def set_percent_value(self, value):
        with QSignalBlocker(self.percent):
            self.percent.setValue(value)

    def apply_percent(self, percent, *, show_handles=False):
        if self.info is None or self.loading:
            return
        if show_handles:
            self.resize_toggled(self.resize_output.isChecked())
        width, height = self.base_dimensions()
        ratio = min(percent / 100, 65535 / max(width, height))
        with QSignalBlocker(self.width), QSignalBlocker(self.height):
            self.width.setValue(max(1, round(width * ratio)))
            self.height.setValue(max(1, round(height * ratio)))
        self.set_percent_value(100 * ratio)
        self.update_options()

    def apply_dragged_size(self, width, height):
        base_width, base_height = self.base_dimensions()
        if self.lock_size.isChecked():
            ratio = (width * base_width + height * base_height) / (base_width ** 2 + base_height ** 2)
            ratio = min(ratio, 65535 / max(base_width, base_height))
            width, height = max(1, round(base_width * ratio)), max(1, round(base_height * ratio))
        if (width, height) == (self.width.value(), self.height.value()):
            return
        with QSignalBlocker(self.width), QSignalBlocker(self.height):
            self.width.setValue(width)
            self.height.setValue(height)
        self.set_percent_value(100 * width / base_width)
        self.size_preset.setCurrentIndex(0)
        self.update_options()

    def dimension_changed(self, *, by_width):
        if self.info is None or self.loading:
            return
        width, height = self.base_dimensions()
        ratio = self.width.value() / width if by_width else self.height.value() / height
        self.resize_toggled(self.resize_output.isChecked())
        if self.lock_size.isChecked():
            self.apply_percent(100 * ratio)
        else:
            self.set_percent_value(100 * ratio)
        self.size_preset.setCurrentIndex(0)

    def lock_changed(self, checked):
        if checked:
            self.dimension_changed(by_width=True)

    def base_dimensions_changed(self):
        if self.resize_output.isChecked() and self.lock_size.isChecked():
            self.apply_percent(self.percent.value())

    def apply_preset(self, index):
        item = self.size_preset.itemData(index)
        if item is not None:
            kind, value = item
            self.apply_percent(value if kind == "percent" else 100 * value / max(self.base_dimensions()),
                               show_handles=True)

    def invalidate_preview(self):
        self.render_timer.stop()
        if self.preview_job is not None:
            self.preview_job.cancel()
            self.preview_job = None
        self.preview_request = self.preview_data = None
        self.live_button.setEnabled(self.showing_live)

    def queue_live_preview(self):
        if not self.isVisible() or not self.can_open_source():
            return
        request = self.source, self.document_state()
        if request == self.preview_request:
            return
        self.invalidate_preview()
        self.preview_request = request
        self.live_button.setToolTip("Обновляю предпросмотр…")
        self.render_timer.start()

    def render_live_preview(self):
        if not self.isVisible() or not self.can_open_source():
            return
        source, info, opts = self.source, self.info, self.options()
        order = tuple(self.frame_order) if self.frame_changes else None
        job = self.preview_job = Job()

        def render():
            if not find_ffmpeg():
                raise RuntimeError("Для предпросмотра нужен FFmpeg.")
            return render_gif_preview(source, info, opts, job, frame_order=order)

        def ready(data):
            if self.preview_job is not job:
                return
            self.preview_job = None
            self.preview_data = data
            self.live_button.setEnabled(True)
            self.live_button.setToolTip("Уменьшенная копия первых трёх секунд результата.")
            if self.showing_live:
                self.show_preview(source, output=True, data=data)
            else:
                self.update_options()

        def failed(message):
            if self.preview_job is job:
                self.preview_job = None
                self.live_button.setToolTip(f"Предпросмотр недоступен. {message}")

        Task(render, ready, failed).start()

    def close_movie(self):
        self.pause_preview()
        if self.movie is not None:
            self.movie.stop()
            if self.movie_buffer is None:
                self.movie.setFileName("")
            self.movie.deleteLater()
            self.movie = None
        if self.movie_buffer is not None:
            self.movie_buffer.deleteLater()
            self.movie_buffer = None

    def show_preview(self, path, *, output, data=None):
        self.close_movie()
        if data is not None:
            self.movie_buffer = QBuffer(self)
            self.movie_buffer.setData(QByteArray(data))
            self.movie_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            self.movie = QMovie(self.movie_buffer, QByteArray(b"gif"), self)
            self.movie.setCacheMode(QMovie.CacheMode.CacheAll)
        else:
            self.movie = QMovie(str(path), parent=self)
            if not output and self.info.width * self.info.height * (self.frame_order[-1] + 1) * 4 <= 128 * 1024 ** 2:
                self.movie.setCacheMode(QMovie.CacheMode.CacheAll)
        self.picture.set_frame()
        self.showing_output = output
        self.showing_live = data is not None
        self.picture.frame_size = None if output else (self.info.width, self.info.height)
        if self.showing_live:
            self.preview_name.setText("Предпросмотр · до 3 с")
        else:
            self.preview_name.setText(f"{'Результат' if output else 'Исходник'} · {path.name}")
        self.preview_name.setToolTip(str(path))
        self.switch_button.setEnabled(self.output is not None)
        self.switch_button.setText("Исходник" if output and not self.showing_live else "Готовый GIF")
        self.live_button.setText("Исходник" if self.showing_live else "Предпросмотр")
        self.live_button.setEnabled(self.showing_live or self.preview_data is not None)
        self.current_frame = 0
        if self.movie.isValid():
            self.display_frame(0)
        self.playing = self.movie.isValid() and self.preview_count() > 1
        self.update_frame_controls()
        self.update_options()
        self.update_play_button()
        self.schedule_preview()

    def switch_preview(self):
        if self.showing_output and not self.showing_live:
            self.show_preview(self.source, output=False)
        elif self.output is not None:
            self.show_preview(self.output, output=True)

    def switch_live_preview(self):
        if self.showing_live:
            self.show_preview(self.source, output=False)
        elif self.preview_data is not None:
            self.show_preview(self.source, output=True, data=self.preview_data)

    def toggle_playback(self):
        if self.playing:
            self.pause_preview()
        else:
            self.playing = True
            if not self.showing_output:
                first, last = self.play_range()
                if not first <= self.current_frame <= last:
                    self.display_frame(first)
            self.update_play_button()
            self.schedule_preview()

    def pause_preview(self):
        self.play_timer.stop()
        self.playing = False
        self.update_play_button()

    def update_play_button(self):
        title = "Пауза" if self.playing else "Воспроизвести"
        icon = QStyle.StandardPixmap.SP_MediaPause if self.playing else QStyle.StandardPixmap.SP_MediaPlay
        self.play_button.setIcon(self.style().standardIcon(icon))
        self.play_button.setAccessibleName(title)
        self.play_button.setToolTip(title)

    def preview_count(self):
        return self.movie.frameCount() if self.showing_output else self.info.frames

    def display_frame(self, index):
        original = index if self.showing_output else self.frame_order[index]
        if self.movie.cacheMode() == QMovie.CacheMode.CacheAll:
            self.movie.jumpToFrame(original)
        else:
            if original < self.movie.currentFrameNumber():
                path = self.movie.fileName()
                self.movie.setFileName("")
                self.movie.setFileName(path)
            for _ in range(self.movie.currentFrameNumber() + 1, original + 1):
                if not self.movie.jumpToNextFrame():
                    break
        if self.movie.currentFrameNumber() == original:
            self.current_frame = index
            self.render_frame()
            if not self.showing_output:
                self.timeline.set_position(self.info.frame_starts[index])
            self.update_frame_controls()

    def step_frame(self, offset):
        self.pause_preview()
        self.display_frame(max(0, min(self.preview_count() - 1, self.current_frame + offset)))

    def play_range(self):
        first = max(0, bisect_right(self.info.frame_starts, self.start.value()) - 1)
        seconds = max(self.start.value(), round(self.end.value() - .01, 2))
        return first, max(first, bisect_right(self.info.frame_starts, seconds) - 1)

    def schedule_preview(self):
        if self.playing and self.isVisible():
            delay = self.movie.nextFrameDelay() if self.showing_output else self.info.delays[self.current_frame]
            self.play_timer.start(max(10, delay))

    def advance_preview(self):
        first, last = (0, self.preview_count() - 1) if self.showing_output else self.play_range()
        next_index = self.current_frame + 1
        self.display_frame(next_index if first <= next_index <= last else first)
        self.schedule_preview()

    def render_frame(self):
        if self.movie is not None:
            self.picture.set_frame(self.movie.currentPixmap())

    def eventFilter(self, watched, event):
        if watched is self.picture and event.type() == QEvent.Type.Resize:
            self.render_frame()
        if watched is getattr(self, "frame_delay", None) and event.type() == QEvent.Type.FocusIn:
            self.pause_preview()
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.play_timer.stop()
        self.invalidate_preview()

    def showEvent(self, event):
        super().showEvent(event)
        self.schedule_preview()
        self.update_options()
