from pathlib import Path

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from ui_qt.theme import COLORS


class DropArea(QWidget):
    files_dropped = Signal(list)
    browse_requested = Signal()

    def __init__(self, title, extensions, *, accept_folders=False):
        super().__init__()
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.hot = False
        self.extensions = extensions
        self.accept_folders = accept_folders
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(3)
        title = QLabel(title)
        title.setObjectName("imageDropTitle")
        hint = QLabel("или нажмите, чтобы выбрать файлы")
        hint.setObjectName("imageSecondary")
        for label in (title, hint):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(label, alignment=Qt.AlignmentFlag.AlignHCenter)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        border = COLORS["accent"] if self.hot or self.hasFocus() else COLORS["flag_border"]
        painter.setPen(QPen(QColor(border), 1.5, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(COLORS["surface_raised"] if self.hot else COLORS["surface"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 9, 9)

    def candidate_paths(self, event):
        return [
            path for url in event.mimeData().urls() if url.isLocalFile()
            and (path := url.toLocalFile()) and (
                (Path(path).suffix.lower() in self.extensions and Path(path).is_file())
                or (self.accept_folders and Path(path).is_dir())
            )
        ]

    def dragEnterEvent(self, event):
        if self.candidate_paths(event):
            self.hot = True
            self.update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.hot = False
        self.update()
        event.accept()

    def dropEvent(self, event):
        self.hot = False
        self.update()
        paths = self.candidate_paths(event)
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
        else:
            event.ignore()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.browse_requested.emit()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self.browse_requested.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class FormatButtons(QWidget):
    currentTextChanged = Signal(str)

    def __init__(self, names):
        super().__init__()
        self.setAccessibleName("Формат")
        self.group = QButtonGroup(self)
        self.buttons = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        for name in names:
            button = QPushButton(name, objectName="imageFormat", checkable=True)
            self.group.addButton(button)
            self.buttons[name] = button
            row.addWidget(button, 1)
        next(iter(self.buttons.values())).setChecked(True)
        self.group.buttonToggled.connect(self.report_selection)

    def report_selection(self, button, checked):
        if checked:
            self.currentTextChanged.emit(button.text())

    def currentText(self):
        return self.group.checkedButton().text()

    def setCurrentText(self, name):
        if name in self.buttons:
            self.buttons[name].setChecked(True)


class QualitySlider(QWidget):
    valueChanged = Signal(int)

    def __init__(self):
        super().__init__()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName("Качество")
        self.slider.setRange(1, 100)
        self.slider.setTracking(False)
        self.readout = QLabel(alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.readout.setMinimumWidth(42)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.slider, 1)
        row.addWidget(self.readout)
        self.slider.sliderMoved.connect(self.show_value)
        self.slider.valueChanged.connect(self.update_value)
        self.show_value(self.value())

    def show_value(self, value):
        self.readout.setText(f"{value} %")

    def update_value(self, value):
        self.show_value(value)
        self.valueChanged.emit(value)

    def value(self):
        return self.slider.value()

    def setValue(self, value):
        self.slider.setValue(value)
