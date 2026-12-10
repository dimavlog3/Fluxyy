from dataclasses import replace
from functools import partial
from pathlib import Path

from PIL.ImageQt import ImageQt
from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QFrame, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QListWidget, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QStackedWidget, QVBoxLayout, QWidget,
)

from core.image_edit import ImageEditState, apply, open_image, save_image
from core.images import IMG_FORMATS, IMG_IN, Image, ImageOps
from ui_qt.conversion_controls import DropArea, FormatButtons, QualitySlider
from ui_qt.jobs import Task
from ui_qt.theme import COLORS


EXPORT_FORMATS = {label: IMG_FORMATS[key] for label, key in
                  (("PNG", "PNG"), ("JPEG", "JPG"), ("WebP", "WEBP"))}
ADJUSTMENTS = (
    ("brightness", "Яркость"), ("contrast", "Контраст"), ("saturation", "Насыщенность"),
    ("sharpness", "Резкость"), ("blur", "Размытие"),
)
FULL_CROP = (0.0, 0.0, 1.0, 1.0)


class ImageCanvas(QWidget):
    crop_changed = Signal(tuple)
    crop_drag_started = Signal()
    crop_drag_finished = Signal()

    def __init__(self):
        super().__init__()
        self.pixmap = QPixmap()
        self.crop = None
        self.drag_origin = None
        self.drag_crop = None
        self.setMinimumSize(120, 110)
        self.setAccessibleName("Предпросмотр изображения")
        self.transparent_tile = QPixmap(20, 20)
        self.transparent_tile.fill(QColor(COLORS["surface_raised"]))
        painter = QPainter(self.transparent_tile)
        for x, y in ((0, 0), (10, 10)):
            painter.fillRect(x, y, 10, 10, QColor(COLORS["hover"]))
        painter.end()

    def image_rect(self):
        available = QRectF(self.rect()).adjusted(16, 16, -16, -16)
        if self.pixmap.isNull() or available.isEmpty():
            return QRectF()
        scale = min(available.width() / self.pixmap.width(), available.height() / self.pixmap.height())
        rect = QRectF(0, 0, self.pixmap.width() * scale, self.pixmap.height() * scale)
        rect.moveCenter(available.center())
        return rect

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(COLORS["editor_canvas"]))
        rect = self.image_rect()
        if rect.isEmpty():
            return
        painter.drawTiledPixmap(rect, self.transparent_tile)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(rect, self.pixmap, QRectF(self.pixmap.rect()))
        painter.setPen(QColor(COLORS["border"]))
        painter.drawRect(rect.adjusted(-1, -1, 1, 1))
        if self.crop is None:
            return
        left, top, right, bottom = self.crop
        frame = QRectF(rect.x() + left * rect.width(), rect.y() + top * rect.height(),
                       (right - left) * rect.width(), (bottom - top) * rect.height())
        shade = QPainterPath()
        shade.addRect(rect)
        shade.addRect(frame)
        painter.fillPath(shade, QColor(0, 0, 0, 148))
        painter.setPen(QPen(QColor(COLORS["marquee"]), 1.5))
        painter.drawRect(frame)
        for corner in (frame.topLeft(), frame.topRight(), frame.bottomLeft(), frame.bottomRight()):
            painter.fillRect(QRectF(corner.x() - 3, corner.y() - 3, 6, 6), QColor(COLORS["handle"]))

    def normalized_point(self, position):
        rect = self.image_rect()
        return QPointF(min(1.0, max(0.0, (position.x() - rect.x()) / rect.width())),
                       min(1.0, max(0.0, (position.y() - rect.y()) / rect.height())))

    def mousePressEvent(self, event):
        rect = self.image_rect()
        position = event.position()
        if (self.crop is None or rect.isEmpty() or event.button() != Qt.MouseButton.LeftButton
                or not rect.adjusted(-7, -7, 7, 7).contains(position)):
            super().mousePressEvent(event)
            return
        left, top, right, bottom = self.crop
        point = self.normalized_point(position)
        self.crop_drag_started.emit()
        self.drag_crop = None
        for x, opposite_x in ((left, right), (right, left)):
            for y, opposite_y in ((top, bottom), (bottom, top)):
                if abs(point.x() - x) * rect.width() <= 7 and abs(point.y() - y) * rect.height() <= 7:
                    self.drag_origin = QPointF(opposite_x, opposite_y)
                    event.accept()
                    return
        self.drag_origin = point
        if left <= point.x() <= right and top <= point.y() <= bottom:
            self.drag_crop = self.crop
        event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_origin is None or self.image_rect().isEmpty():
            super().mouseMoveEvent(event)
            return
        point = self.normalized_point(event.position())
        if self.drag_crop is None:
            left, right = sorted((self.drag_origin.x(), point.x()))
            top, bottom = sorted((self.drag_origin.y(), point.y()))
        else:
            left, top, right, bottom = self.drag_crop
            dx = min(1.0 - right, max(-left, point.x() - self.drag_origin.x()))
            dy = min(1.0 - bottom, max(-top, point.y() - self.drag_origin.y()))
            left, top, right, bottom = left + dx, top + dy, right + dx, bottom + dy
        if right > left and bottom > top:
            self.crop_changed.emit((left, top, right, bottom))
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.drag_origin is not None:
            self.mouseMoveEvent(event)
            self.drag_origin = None
            self.drag_crop = None
            self.crop_drag_finished.emit()
        else:
            super().mouseReleaseEvent(event)


class ImageEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = self.preview_source = self.path = None
        self.state = self.saved_state = ImageEditState()
        self.undo_stack = []
        self.redo_stack = []
        self.gesture_start = None
        self.busy = False
        self.setAcceptDrops(True)
        self.preview_timer = QTimer(self, singleShot=True, interval=35)
        self.preview_timer.timeout.connect(self.refresh_preview)
        self.shortcuts = []
        for key, action in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
            self.shortcuts.append(shortcut)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        command_bar = QFrame(objectName="imageEditorPanel")
        toolbar = QHBoxLayout(command_bar)
        toolbar.setContentsMargins(8, 6, 8, 6)
        self.open_button = QPushButton("Открыть…")
        self.open_button.clicked.connect(self.choose_image)
        toolbar.addWidget(self.open_button)
        self.undo_button = QPushButton("Отменить")
        self.undo_button.setToolTip("Отменить (Ctrl+Z)")
        self.undo_button.clicked.connect(self.undo)
        toolbar.addWidget(self.undo_button)
        self.redo_button = QPushButton("Повторить")
        self.redo_button.setToolTip("Повторить (Ctrl+Y)")
        self.redo_button.clicked.connect(self.redo)
        toolbar.addWidget(self.redo_button)
        toolbar.addStretch()
        self.reset_button = QPushButton("Сбросить")
        self.reset_button.clicked.connect(self.reset)
        toolbar.addWidget(self.reset_button)
        self.save_button = QPushButton("Сохранить как…")
        self.save_button.setProperty("accent", True)
        self.save_button.clicked.connect(self.choose_destination)
        toolbar.addWidget(self.save_button)
        layout.addWidget(command_bar)

        workspace = QHBoxLayout()
        rail = QFrame(objectName="imageEditorPanel")
        self.tools = rail
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(5, 6, 5, 6)
        rail_layout.setSpacing(5)
        self.crop_enabled = QPushButton("⌗", objectName="imageEditorTool", checkable=True)
        self.crop_enabled.setAccessibleName("Обрезка")
        self.crop_enabled.setToolTip("Обрезка")
        self.crop_enabled.toggled.connect(self.toggle_crop)
        rail_layout.addWidget(self.crop_enabled)
        for glyph, label, action in (
            ("↶", "Повернуть влево", partial(self.rotate, -1)),
            ("↷", "Повернуть вправо", partial(self.rotate, 1)),
            ("↔", "Отразить по горизонтали", partial(self.flip, True)),
            ("↕", "Отразить по вертикали", partial(self.flip, False)),
        ):
            button = QPushButton(glyph, objectName="imageEditorTool")
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(action)
            rail_layout.addWidget(button)
        rail_layout.addStretch()
        workspace.addWidget(rail)
        self.preview_stack = QStackedWidget()
        drop = DropArea("Перетащите изображение", IMG_IN)
        drop.files_dropped.connect(self.open_paths)
        drop.browse_requested.connect(self.choose_image)
        self.canvas = ImageCanvas()
        self.canvas.crop_changed.connect(self.set_crop)
        self.canvas.crop_drag_started.connect(self.begin_gesture)
        self.canvas.crop_drag_finished.connect(self.end_gesture)
        self.preview_stack.addWidget(drop)
        self.preview_stack.addWidget(self.canvas)
        workspace.addWidget(self.preview_stack, 1)

        self.controls = QWidget(objectName="imageEditorControls")
        side = QVBoxLayout(self.controls)
        side.setContentsMargins(10, 10, 10, 10)
        side.setSpacing(6)
        side.addWidget(QLabel("Коррекция", objectName="imageEditorSection"))
        self.crop_hint = QLabel("Потяните за угол рамки или перетащите её целиком.",
                                wordWrap=True, objectName="imageSecondary")
        self.crop_hint.hide()
        side.addWidget(self.crop_hint)
        self.sliders = {}
        self.readouts = {}
        form = QFormLayout()
        form.setVerticalSpacing(4)
        for key, label in ADJUSTMENTS:
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setAccessibleName(label)
            slider.setRange(0, 20 if key == "blur" else 200)
            slider.setValue(0 if key == "blur" else 100)
            slider.valueChanged.connect(partial(self.adjust, key))
            slider.sliderPressed.connect(self.begin_gesture)
            slider.sliderReleased.connect(self.end_gesture)
            readout = QLabel("0 px" if key == "blur" else "100 %")
            readout.setMinimumWidth(44)
            row = QHBoxLayout()
            row.addWidget(slider, 1)
            row.addWidget(readout)
            form.addRow(label, row)
            self.sliders[key] = slider
            self.readouts[key] = readout
        side.addLayout(form)
        side.addWidget(QLabel("Сохранение", objectName="imageEditorSection"))
        self.formats = FormatButtons(EXPORT_FORMATS)
        side.addWidget(self.formats)
        self.quality = QualitySlider()
        self.quality.setValue(90)
        self.quality.setDisabled(True)
        self.formats.currentTextChanged.connect(lambda label: self.quality.setEnabled(label != "PNG"))
        side.addWidget(self.quality)
        side.addWidget(QLabel("Журнал правок", objectName="imageEditorSection"))
        self.history = QListWidget(objectName="imageEditorHistory")
        self.history.setAccessibleName("Журнал правок")
        self.history.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.history.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.history.setFixedHeight(86)
        side.addWidget(self.history)
        side.addStretch()
        scroll = QScrollArea(objectName="imageEditorScroll")
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.controls)
        scroll.setFixedWidth(248)
        workspace.addWidget(scroll)
        layout.addLayout(workspace, 1)

        self.status = QLabel(objectName="imageSecondary")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.status)
        self.set_busy(False)

    def set_busy(self, busy):
        self.busy = busy
        self.open_button.setEnabled(not busy)
        self.preview_stack.setEnabled(not busy)
        for widget in (self.tools, self.controls, self.reset_button, self.save_button):
            widget.setEnabled(not busy and self.image is not None)
        for shortcut in self.shortcuts:
            shortcut.setEnabled(not busy and self.image is not None)
        self.refresh_history()

    def refresh_history(self):
        available = self.image is not None and not self.busy
        self.undo_button.setEnabled(available and bool(self.undo_stack))
        self.redo_button.setEnabled(available and bool(self.redo_stack))
        self.history.clear()
        if self.image is None:
            return
        states = [*self.undo_stack, self.state]
        self.history.addItem("Изображение открыто")
        fields = (*ADJUSTMENTS, ("rotation", "Поворот"), ("crop", "Обрезка"),
                  ("flip_horizontal", "Отражение по горизонтали"), ("flip_vertical", "Отражение по вертикали"))
        for before, after in zip(states, states[1:]):
            changed = [label for key, label in fields if getattr(before, key) != getattr(after, key)]
            self.history.addItem(changed[0] if len(changed) == 1 else "Изменено несколько параметров")
        self.history.scrollToBottom()

    def drop_paths(self, event):
        return [path for url in event.mimeData().urls() if url.isLocalFile()
                and (path := Path(url.toLocalFile())).suffix.lower() in IMG_IN and path.is_file()]

    def dragEnterEvent(self, event):
        if not self.busy and self.drop_paths(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if not self.busy and (paths := self.drop_paths(event)):
            event.acceptProposedAction()
            self.open_paths(paths)

    def can_discard(self):
        if self.state == self.saved_state:
            return True
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle("Редактор изображений")
        dialog.setText("Удалить несохранённые правки?")
        discard = dialog.addButton("Удалить правки", QMessageBox.ButtonRole.DestructiveRole)
        cancel = dialog.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        return dialog.clickedButton() is discard

    def can_leave(self):
        if self.busy or not self.can_discard():
            return False
        if self.state != self.saved_state:
            self.undo_stack.clear()
            self.redo_stack.clear()
            self.gesture_start = None
            self.show_state(self.saved_state, sync_controls=True)
            self.refresh_history()
        return True

    def choose_image(self):
        patterns = " ".join(f"*{extension}" for extension in IMG_IN)
        path, _ = QFileDialog.getOpenFileName(self, "Открыть изображение",
                                              str(self.path.parent) if self.path else "",
                                              f"Изображения ({patterns})")
        if path:
            self.open_paths([path])

    def open_paths(self, paths):
        if self.busy or not paths or not self.can_discard():
            return
        path = Path(paths[0])
        self.set_busy(True)
        self.status.setText("Открываю изображение…")

        def load():
            image = open_image(path)
            preview = (ImageOps.contain(image, (1500, 1500), Image.Resampling.LANCZOS)
                       if max(image.size) > 1500 else image)
            return image, preview

        def loaded(result):
            self.image, self.preview_source = result
            self.path = path
            self.undo_stack.clear()
            self.redo_stack.clear()
            self.gesture_start = None
            self.saved_state = ImageEditState()
            self.show_state(self.saved_state, sync_controls=True)
            self.preview_timer.stop()
            self.refresh_preview()
            self.preview_stack.setCurrentWidget(self.canvas)
            self.set_busy(False)
            self.status.setText(f"{path.name} · {self.image.width} × {self.image.height}")
            self.status.setToolTip(str(path))

        Task(load, loaded, partial(self.task_failed, "Не удалось открыть изображение")).start()

    def task_failed(self, title, message):
        self.set_busy(False)
        self.status.setText(title)
        QMessageBox.warning(self, title, message)

    def reset(self):
        self.change_state(ImageEditState(), sync_controls=True)

    def adjust(self, key, value):
        self.readouts[key].setText(f"{value} px" if key == "blur" else f"{value} %")
        self.change_state(replace(self.state, **{key: value if key == "blur" else value / 100}))

    def rotate(self, turns):
        crop = self.state.crop
        if crop is not None:
            left, top, right, bottom = crop
            crop = ((1 - bottom, left, 1 - top, right) if turns > 0 else
                    (top, 1 - right, bottom, 1 - left))
        self.change_state(replace(self.state, rotation=(self.state.rotation + turns) % 4,
                                  flip_horizontal=self.state.flip_vertical,
                                  flip_vertical=self.state.flip_horizontal, crop=crop))

    def flip(self, horizontal):
        field = "flip_horizontal" if horizontal else "flip_vertical"
        crop = self.state.crop
        if crop is not None:
            left, top, right, bottom = crop
            crop = ((1 - right, top, 1 - left, bottom) if horizontal else
                    (left, 1 - bottom, right, 1 - top))
        self.change_state(replace(self.state, crop=crop, **{field: not getattr(self.state, field)}))

    def toggle_crop(self, enabled):
        self.set_crop(FULL_CROP if enabled else None)

    def set_crop(self, crop):
        self.change_state(replace(self.state, crop=crop))

    def begin_gesture(self):
        self.gesture_start = self.state

    def end_gesture(self):
        if self.gesture_start is not None and self.gesture_start != self.state:
            self.undo_stack.append(self.gesture_start)
            self.redo_stack.clear()
        self.gesture_start = None
        self.refresh_history()

    def change_state(self, state, *, sync_controls=False):
        if state == self.state:
            return
        if self.gesture_start is None:
            self.undo_stack.append(self.state)
            self.redo_stack.clear()
        self.show_state(state, sync_controls=sync_controls)
        if self.gesture_start is None:
            self.refresh_history()

    def undo(self):
        if not self.busy and self.gesture_start is None and self.undo_stack:
            self.redo_stack.append(self.state)
            self.show_state(self.undo_stack.pop(), sync_controls=True)
            self.refresh_history()

    def redo(self):
        if not self.busy and self.gesture_start is None and self.redo_stack:
            self.undo_stack.append(self.state)
            self.show_state(self.redo_stack.pop(), sync_controls=True)
            self.refresh_history()

    def show_state(self, state, *, sync_controls=False):
        if replace(state, crop=None) != replace(self.state, crop=None):
            self.preview_timer.start()
        self.state = state
        if sync_controls:
            with QSignalBlocker(self.crop_enabled):
                self.crop_enabled.setChecked(state.crop is not None)
            for key, slider in self.sliders.items():
                value = getattr(state, key)
                amount = round(value if key == "blur" else value * 100)
                with QSignalBlocker(slider):
                    slider.setValue(amount)
                self.readouts[key].setText(f"{amount} px" if key == "blur" else f"{amount} %")
        self.crop_hint.setVisible(state.crop is not None)
        self.canvas.crop = state.crop
        self.canvas.update()

    def refresh_preview(self):
        if self.preview_source is not None:
            blur = self.state.blur * self.preview_source.width / self.image.width
            preview = apply(self.preview_source, replace(self.state, crop=None, blur=blur))
            self.canvas.pixmap = QPixmap.fromImage(ImageQt(preview))
            self.canvas.update()

    def choose_destination(self):
        label = self.formats.currentText()
        extension, fmt = EXPORT_FORMATS[label]
        extensions = (extension, ".jpeg") if fmt == "JPEG" else (extension,)
        dialog = QFileDialog(self, "Сохранить изображение")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter(f"{label} ({' '.join('*' + suffix for suffix in extensions)})")
        dialog.setDefaultSuffix(extension.lstrip("."))
        dialog.selectFile(str(self.path.with_name(f"{self.path.stem}-edited{extension}")))
        if not dialog.exec():
            return
        destination = Path(dialog.selectedFiles()[0])
        if destination.suffix.lower() not in extensions:
            QMessageBox.warning(self, "Сохранение", f"Укажите расширение {extension}.")
            return
        self.save_to(destination, fmt, self.quality.value())

    def save_to(self, destination, fmt, quality):
        self.set_busy(True)
        state = self.state
        self.status.setText("Сохраняю изображение…")

        def saved(_):
            self.saved_state = state
            self.set_busy(False)
            self.status.setText(f"Сохранено · {destination.name}")
            self.status.setToolTip(str(destination))

        Task(partial(save_image, self.image, state, destination, fmt, quality),
             saved, partial(self.task_failed, "Не удалось сохранить изображение")).start()
