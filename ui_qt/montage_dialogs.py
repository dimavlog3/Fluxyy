import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QKeySequenceEdit, QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ui_qt.combobox import ComboBox

from core.montage_shortcuts import (
    SHORTCUT_DEFAULTS, SHORTCUT_GROUPS, SHORTCUT_KEYCODES, SHORTCUT_KEY_LABELS, SHORTCUT_LABELS,
    shortcut_label,
)
from core.timeline_model import ENCODERS, EXPORT_PRESETS


PORTABLE = {key: label for key, label in SHORTCUT_KEY_LABELS.items() if not label.isalpha()}
PORTABLE.update({"space": "Space", "Left": "Left", "Right": "Right", "Up": "Up", "Down": "Down",
                 "Page_Up": "PgUp", "Page_Down": "PgDown", "BackSpace": "Backspace",
                 "Delete": "Del", "Insert": "Ins"})


def qt_sequence(chord):
    prefix, _, key = chord.rpartition("+")
    text = PORTABLE.get(key, key.upper() if len(key) == 1 else key)
    return QKeySequence.fromString(f"{prefix}+{text}" if prefix else text,
                                   QKeySequence.SequenceFormat.PortableText)


def legacy_chord(sequence):
    if sequence.isEmpty():
        return ""
    combination = sequence[0]
    modifiers = combination.keyboardModifiers()
    if modifiers & ~(Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
        return None
    raw = QKeySequence(combination.key()).toString(QKeySequence.SequenceFormat.PortableText)
    translated = {value.casefold(): key for key, value in PORTABLE.items()}
    # Qt reports the resulting punctuation for some shifted keys.
    symbols = dict(zip("~!@#$%^&*()_+{}|:\"<>?", (
        "grave", "1", "2", "3", "4", "5", "6", "7", "8", "9", "0",
        "minus", "equal", "bracketleft", "bracketright", "backslash", "semicolon",
        "apostrophe", "comma", "period", "slash",
    )))
    key = translated.get(raw.casefold(), raw.lower() if len(raw) == 1 else raw)
    if raw in symbols:
        key = symbols[raw]
        modifiers |= Qt.KeyboardModifier.ShiftModifier
    if key not in SHORTCUT_KEYCODES.values():
        return None
    return ("Ctrl+" if modifiers & Qt.KeyboardModifier.ControlModifier else "") + (
        "Shift+" if modifiers & Qt.KeyboardModifier.ShiftModifier else "") + key


class ShortcutDialog(QDialog):
    def __init__(self, bindings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Быстрые клавиши")
        self.resize(680, 510)
        self.bindings = dict(bindings)
        layout = QVBoxLayout(self)
        self.search = QLineEdit(placeholderText="Найти команду или сочетание")
        self.search.textChanged.connect(self.refresh)
        layout.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Команда", "Основная", "Дополнительная"])
        self.tree.setColumnWidth(0, 330)
        self.tree.itemDoubleClicked.connect(self.double_click)
        layout.addWidget(self.tree, 1)
        tools = QHBoxLayout()
        for index, title in enumerate(("Основная…", "Дополнительная…")):
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, slot=index: self.capture(self.tree.currentItem(), slot))
            tools.addWidget(button)
        reset = QPushButton("Сбросить команду")
        reset.clicked.connect(self.reset_command)
        tools.addWidget(reset)
        reset_all = QPushButton("Сбросить все")
        reset_all.clicked.connect(self.reset_all)
        tools.addWidget(reset_all)
        layout.addLayout(tools)
        self.status = QLabel(wordWrap=True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Применить")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self):
        selected = self.tree.currentItem()
        previous = selected.data(0, Qt.ItemDataRole.UserRole) if selected else None
        self.tree.clear()
        query = self.search.text().strip().casefold()
        for label, rows in SHORTCUT_GROUPS:
            children = []
            for name, title, _ in rows:
                fields = [title, *(shortcut_label(chord) for chord in self.bindings[name])]
                if query in " ".join((label, *fields)).casefold():
                    item = QTreeWidgetItem(fields)
                    item.setData(0, Qt.ItemDataRole.UserRole, name)
                    children.append(item)
            if children:
                group = QTreeWidgetItem([label])
                self.tree.addTopLevelItem(group)
                group.addChildren(children)
                group.setExpanded(True)
                for child in children:
                    if child.data(0, Qt.ItemDataRole.UserRole) == previous:
                        self.tree.setCurrentItem(child)

    def double_click(self, item, column):
        if column in (1, 2):
            self.capture(item, column - 1)

    def capture(self, item, slot):
        name = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if not name:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(SHORTCUT_LABELS[name])
        layout = QVBoxLayout(dialog)
        edit = QKeySequenceEdit(qt_sequence(self.bindings[name][slot]) if self.bindings[name][slot] else QKeySequence())
        edit.setMaximumSequenceLength(1)
        edit.setClearButtonEnabled(True)
        layout.addWidget(edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        if dialog.exec():
            chord = legacy_chord(edit.keySequence())
            if chord is None:
                self.status.setText("Используйте букву, цифру или клавишу действия с Ctrl и Shift.")
                return
            proposed = list(self.bindings[name])
            if chord and chord == proposed[1-slot]:
                proposed[1-slot] = ""
            proposed[slot] = chord
            self.assign(name, proposed)

    def assign(self, name, chords):
        for other, existing in self.bindings.items():
            if name != other and any(chord and chord in existing for chord in chords):
                self.status.setText(f"Сочетание уже назначено команде «{SHORTCUT_LABELS[other]}».")
                return
        self.status.clear()
        self.bindings[name] = tuple(chords)
        self.refresh()

    def reset_command(self):
        item = self.tree.currentItem()
        name = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if name:
            self.assign(name, SHORTCUT_DEFAULTS[name])

    def reset_all(self):
        self.bindings = SHORTCUT_DEFAULTS.copy()
        self.status.clear()
        self.refresh()


class ExportDialog(QDialog):
    def __init__(self, project, size, fps, saved, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Экспорт")
        self.duration = project.duration()
        self.options = None
        self.fields = {}
        start, end = project.edit_range()
        layout = QVBoxLayout(self)
        form = QFormLayout()
        advanced_widget = QWidget()
        advanced = QFormLayout(advanced_widget)
        advanced.setContentsMargins(0, 0, 0, 0)
        rows = (
            ("profile", "Пресет", "Свой", ("Свой", *EXPORT_PRESETS)),
            ("format", "Формат", "MP4", ("MP4", "MP3", "WAV", "GIF")),
            ("in", "In, с", f"{start:.6f}", None),
            ("out", "Out, с", f"{end:.6f}", None),
            ("size", "Размер", size, ("854x480", "1280x720", "1920x1080", "1080x1920")),
            ("fps", "Кадров/с", fps, ("24", "25", "30", "60")),
            ("encoder", "Кодировщик", "ПО · H.264", tuple(ENCODERS)),
            ("mode", "Качество / битрейт", "CRF", ("CRF", "Битрейт")),
            ("quality", "CRF / CQ / QP", "20", None),
            ("bitrate", "Видео, кбит/с", "6000", None),
            ("preset", "Скорость кодирования", "medium", ("fast", "medium", "slow")),
            ("audio_rate", "Аудио, кбит/с", "192", ("96", "128", "160", "192", "256", "320")),
        )
        for i, (name, title, default, choices) in enumerate(rows):
            value = default if i in (0, 2, 3) else str(saved.get(name, default))
            if choices:
                field = ComboBox()
                field.addItems(list(dict.fromkeys((*choices, default))))
                field.setCurrentText(value if value in choices else default)
                field.currentTextChanged.connect(self.refresh_fields)
            else:
                field = QLineEdit(value)
                field.textChanged.connect(self.refresh_fields)
            self.fields[name] = field
            (form if i < 4 else advanced).addRow(title, field)
        layout.addLayout(form)
        more = QPushButton("Дополнительные настройки", checkable=True)
        more.toggled.connect(advanced_widget.setVisible)
        advanced_widget.hide()
        layout.addWidget(more)
        layout.addWidget(advanced_widget)
        self.status = QLabel(wordWrap=True)
        layout.addWidget(self.status)
        self.reveal_file = QCheckBox("Открыть папку и выделить файл после экспорта")
        self.reveal_file.setChecked(bool(saved.get("reveal_file", False)))
        layout.addWidget(self.reveal_file)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Экспортировать…")
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.fields["profile"].currentTextChanged.connect(self.apply_profile)
        self.refresh_fields()

    def values(self):
        return {key: field.currentText() if isinstance(field, ComboBox) else field.text()
                for key, field in self.fields.items()}

    def apply_profile(self, name):
        profile = EXPORT_PRESETS.get(name)
        if profile:
            self.fields["format"].setCurrentText("MP4")
            for key, value in zip(("size", "fps", "mode", "quality", "bitrate", "preset", "audio_rate"), profile):
                field = self.fields[key]
                if isinstance(field, ComboBox):
                    field.setCurrentText(value)
                else:
                    field.setText(value)

    def refresh_fields(self):
        if not hasattr(self, "status"):
            return
        options = self.values()
        fmt = options["format"]
        for key in ("size", "fps", "encoder", "mode", "preset", "audio_rate", "quality", "bitrate"):
            active = {
                "size": fmt in ("MP4", "GIF"), "fps": fmt in ("MP4", "GIF"),
                "audio_rate": fmt in ("MP4", "MP3"),
                "quality": fmt == "MP4" and options["mode"] == "CRF",
                "bitrate": fmt == "MP4" and options["mode"] == "Битрейт",
            }.get(key, fmt == "MP4")
            self.fields[key].setEnabled(active)
        try:
            length = float(options["out"].replace(",", "."))-float(options["in"].replace(",", "."))
            bitrate = {"WAV": 1536, "MP3": int(options["audio_rate"])}.get(fmt)
            if fmt == "MP4" and options["mode"] == "Битрейт":
                bitrate = int(options["bitrate"]) + int(options["audio_rate"])
            self.status.setText(f"Примерно {length*bitrate/8000:.2f} МБ" if bitrate and length > 0 else "")
        except ValueError:
            self.status.clear()

    def validate(self):
        data = self.values()
        try:
            start, end = (float(data[key].replace(",", ".")) for key in ("in", "out"))
            if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end <= self.duration+1e-6):
                raise ValueError("Проверьте диапазон In / Out.")
            if data["format"] == "MP4":
                if end-start < 1/int(data["fps"])-1e-6:
                    raise ValueError("Диапазон MP4 должен содержать хотя бы один кадр.")
                key = "quality" if data["mode"] == "CRF" else "bitrate"
                lo, hi = (1, 51) if key == "quality" else (100, 100000)
                if not lo <= int(data[key]) <= hi:
                    raise ValueError(f"Допустимый диапазон: {lo}–{hi}.")
            data.update({"in": start, "out": min(end, self.duration)})
        except ValueError as exc:
            self.status.setText(f"Проверьте параметры экспорта. {exc}")
            return
        data["reveal_file"] = self.reveal_file.isChecked()
        self.options = data
        self.accept()
