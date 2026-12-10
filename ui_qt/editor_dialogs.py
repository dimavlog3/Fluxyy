"""Диалоги редактора: новое изображение, размер изображения, размер холста, параметр эффекта."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QHBoxLayout,
    QLabel, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

MAX_SIDE = 16000


def _buttons(dialog):
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    ok = box.button(QDialogButtonBox.StandardButton.Ok)
    ok.setText("ОК")
    ok.setProperty("accent", True)
    ok.setDefault(True)
    box.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


def _spin(value, minimum=1, maximum=MAX_SIDE, suffix=" px"):
    spin = QSpinBox()
    spin.setRange(minimum, maximum)
    spin.setValue(value)
    spin.setSuffix(suffix)
    spin.setMinimumWidth(110)
    spin.setAlignment(Qt.AlignmentFlag.AlignRight)
    return spin


class NewImageDialog(QDialog):
    BACKGROUNDS = (("white", "Белый"), ("transparent", "Прозрачный"),
                   ("primary", "Основной цвет"), ("secondary", "Дополнительный цвет"))

    def __init__(self, parent=None, width=800, height=600):
        super().__init__(parent)
        self.setWindowTitle("Новое изображение")
        self.width_spin = _spin(width)
        self.height_spin = _spin(height)
        self.background = QComboBox()
        for key, label in self.BACKGROUNDS:
            self.background.addItem(label, key)
        form = QFormLayout()
        form.addRow("Ширина:", self.width_spin)
        form.addRow("Высота:", self.height_spin)
        form.addRow("Фон:", self.background)
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.addLayout(form)
        layout.addWidget(_buttons(self))

    def values(self):
        return self.width_spin.value(), self.height_spin.value(), self.background.currentData()


class ResizeDialog(QDialog):
    """Размер изображения в пикселях или процентах, с сохранением пропорций."""

    def __init__(self, parent, width, height):
        super().__init__(parent)
        self.setWindowTitle("Размер изображения")
        self.base = (width, height)
        self.width_spin = _spin(width)
        self.height_spin = _spin(height)
        self.percent_spin = _spin(100, 1, 1000, " %")
        self.keep_ratio = QCheckBox("Сохранять пропорции")
        self.keep_ratio.setChecked(True)
        form = QFormLayout()
        form.addRow("В процентах:", self.percent_spin)
        form.addRow("Ширина:", self.width_spin)
        form.addRow("Высота:", self.height_spin)
        form.addRow("", self.keep_ratio)
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.addLayout(form)
        layout.addWidget(_buttons(self))
        self.width_spin.valueChanged.connect(lambda value: self.edited("w", value))
        self.height_spin.valueChanged.connect(lambda value: self.edited("h", value))
        self.percent_spin.valueChanged.connect(lambda value: self.edited("p", value))

    def edited(self, source, value):
        base_w, base_h = self.base
        scale = value / 100 if source == "p" else (value / base_w if source == "w" else value / base_h)
        if not self.keep_ratio.isChecked() and source != "p":
            return
        targets = {
            "w": (self.width_spin, max(1, min(MAX_SIDE, round(base_w * scale)))),
            "h": (self.height_spin, max(1, min(MAX_SIDE, round(base_h * scale)))),
            "p": (self.percent_spin, max(1, min(1000, round(scale * 100)))),
        }
        for key, (spin, amount) in targets.items():
            if key != source:
                with QSignalBlocker(spin):
                    spin.setValue(amount)

    def values(self):
        return self.width_spin.value(), self.height_spin.value()


class CanvasSizeDialog(QDialog):
    """Новый размер холста; содержимое привязывается к одной из девяти точек."""

    def __init__(self, parent, width, height):
        super().__init__(parent)
        self.setWindowTitle("Размер холста")
        self.width_spin = _spin(width)
        self.height_spin = _spin(height)
        self.fill = QComboBox()
        self.fill.addItem("Прозрачный", "transparent")
        self.fill.addItem("Дополнительный цвет", "secondary")
        self.anchor = (1, 1)
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        self.group = QButtonGroup(self)
        glyphs = (("↖", "↑", "↗"), ("←", "●", "→"), ("↙", "↓", "↘"))
        for row in range(3):
            for column in range(3):
                button = QPushButton(glyphs[row][column], checkable=True)
                button.setFixedSize(34, 30)
                button.setProperty("anchor", (column, row))
                button.setChecked((column, row) == self.anchor)
                self.group.addButton(button)
                grid.addWidget(button, row, column)
        self.group.buttonClicked.connect(lambda button: setattr(self, "anchor", button.property("anchor")))
        form = QFormLayout()
        form.addRow("Ширина:", self.width_spin)
        form.addRow("Высота:", self.height_spin)
        form.addRow("Привязка:", grid_host)
        form.addRow("Новая область:", self.fill)
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.addLayout(form)
        layout.addWidget(_buttons(self))

    def values(self):
        return self.width_spin.value(), self.height_spin.value(), self.anchor, self.fill.currentData()


class ParamDialog(QDialog):
    """Один числовой параметр эффекта (радиус размытия, размер ячейки…)."""

    def __init__(self, parent, title, label, minimum, maximum, value, suffix=" px"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.spin = _spin(value, minimum, maximum, suffix)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(minimum, maximum)
        self.slider.setValue(value)
        self.slider.setMinimumWidth(220)
        self.slider.valueChanged.connect(self.spin.setValue)
        self.spin.valueChanged.connect(self.slider.setValue)
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        row.addWidget(self.slider, 1)
        row.addWidget(self.spin)
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.addLayout(row)
        layout.addWidget(_buttons(self))

    def value(self):
        return self.spin.value()
