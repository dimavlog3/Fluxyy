from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget

from ui_qt.combobox import ComboBox

from core.catalog import CONVERSIONS, LOSSLESS
from core.download import default_downloads
from core.images import IMG_FORMATS, IMG_IN
from core.media import AUD_FORMATS, SIZES
from core.settings import SETTINGS, save_settings
from ui_qt.conversion_controls import FormatButtons, QualitySlider
from ui_qt.reveal_output import reveal_output_checkbox


DOWNLOAD_FORMATS = {
    "Изображения": ("fmt_img", IMG_FORMATS, "PNG"),
    "Аудио": ("fmt_aud", AUD_FORMATS, "MP3"),
}


class OptionsForm(QWidget):
    save_finished = Signal(bool)

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.cfg = CONVERSIONS.get(kind) or LOSSLESS.get(kind)
        stored = SETTINGS.get(kind)
        self.options = dict(stored) if isinstance(stored, dict) else {}
        self.mode = None
        self.lossless = None

        if kind == "dl":
            self.format = ComboBox()
            self.format.setAccessibleName("Формат")
        else:
            self.format = FormatButtons(self.cfg.formats)
        self.quality = QualitySlider()
        self.folder = QLineEdit()
        self.folder.setAccessibleName("Папка сохранения")
        self.folder.setPlaceholderText("Рядом с исходными файлами" if kind != "dl" else default_downloads())
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self.choose_folder)
        folder_row = QHBoxLayout()
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)

        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        if kind == "dl":
            self.mode = ComboBox()
            self.mode.setAccessibleName("Тип загрузки")
            self.mode.addItems(list(DOWNLOAD_FORMATS))
            stored_mode = self.options.get("mode")
            if isinstance(stored_mode, str) and stored_mode in DOWNLOAD_FORMATS:
                self.mode.setCurrentText(stored_mode)
            form.addRow("&Тип загрузки", self.mode)
            default_quality = 85
            folder_default = default_downloads()
        else:
            default_quality = self.cfg.default_quality
            folder_default = ""
        if kind in LOSSLESS:
            self.lossless = QCheckBox("Без потерь")
            self.lossless.setChecked(bool(self.options.get("lossless", False)))
            form.addRow(QLabel("Режим", objectName="imageFieldLabel"), self.lossless)
            self.output_format = QLabel()
            form.addRow(QLabel("Формат", objectName="imageFieldLabel"), self.output_format)
            profiles = QWidget()
            buttons = QHBoxLayout(profiles)
            buttons.setContentsMargins(0, 0, 0, 0)
            for label, value in (("Максимум сжатия", 20), ("Баланс", 65), ("Выше качество", 90)):
                button = QPushButton(label)
                button.clicked.connect(lambda checked=False, amount=value: self.quality.setValue(amount))
                buttons.addWidget(button, 1)
            form.addRow("", profiles)
            form.addRow(QLabel("Качество", objectName="imageFieldLabel"), self.quality)
            self.caption = QLabel(wordWrap=True, objectName="imageSecondary")
            form.addRow("", self.caption)
            self.compression_form, self.profiles = form, profiles
            self.lossless.toggled.connect(self.change_compression)
            default_quality = 65
            self.refresh_compression()
        else:
            form.addRow(QLabel("Формат", objectName="imageFieldLabel"), self.format)
            form.addRow(QLabel("Качество", objectName="imageFieldLabel"), self.quality)
        folder_label = QLabel("&Папка", objectName="imageFieldLabel")
        folder_label.setBuddy(self.folder)
        form.addRow(folder_label, folder_row)
        self.cover = self.size = None
        if kind == "a2v":
            self.size = ComboBox()
            self.size.addItems(list(SIZES))
            stored_size = self.options.get("size")
            if isinstance(stored_size, str) and stored_size in SIZES:
                self.size.setCurrentText(stored_size)
            self.cover = QLineEdit()
            self.cover.setPlaceholderText("Чёрный фон")
            self.cover.setAccessibleName("Обложка")
            stored_cover = self.options.get("cover")
            if isinstance(stored_cover, str):
                self.cover.setText(stored_cover)
            cover_browse = QPushButton("Выбрать…")
            cover_browse.clicked.connect(self.choose_cover)
            cover_row = QHBoxLayout()
            cover_row.addWidget(self.cover)
            cover_row.addWidget(cover_browse)
            form.addRow("Размер кадра", self.size)
            form.addRow("Обложка", cover_row)
            self.size.currentTextChanged.connect(self.persist)
            self.cover.editingFinished.connect(self.persist)

        self.load_formats()
        try:
            quality = int(self.options.get("q", default_quality))
        except (TypeError, ValueError, OverflowError):
            quality = default_quality
        self.quality.setValue(max(1, min(100, quality)))
        folder = self.options.get("out")
        self.folder.setText(folder if isinstance(folder, str) and folder else folder_default)

        self.reveal_file = reveal_output_checkbox(self.options)
        form.addRow(self.reveal_file)
        self.reveal_file.toggled.connect(self.persist)

        if self.mode is not None:
            self.mode.currentTextChanged.connect(self.change_mode)
        self.format.currentTextChanged.connect(self.persist)
        self.quality.valueChanged.connect(self.persist)
        self.folder.editingFinished.connect(self.persist)

    def format_options(self):
        if self.mode is not None:
            return DOWNLOAD_FORMATS[self.mode.currentText()]
        cfg = self.cfg
        return "fmt", cfg.formats, cfg.default_format

    def load_formats(self):
        key, formats, default = self.format_options()
        stored = self.options.get(key)
        with QSignalBlocker(self.format):
            if self.mode is not None:
                self.format.clear()
                self.format.addItems(list(formats))
            self.format.setCurrentText(stored if isinstance(stored, str) and stored in formats else default)

    def change_mode(self):
        self.load_formats()
        self.persist()

    def refresh_compression(self):
        lossless = self.lossless.isChecked()
        self.compression_form.setRowVisible(self.profiles, not lossless)
        self.compression_form.setRowVisible(self.quality, not lossless)
        audio = self.kind == "lossless_audio"
        self.output_format.setText(("WavPack / WV" if audio else "FFV1 / MKV") if lossless
                                   else ("MP3" if audio else "H.264 / MP4"))
        self.caption.setText("Сохраняет качество исходника. Размер может не уменьшиться." if lossless
                             else "Ниже качество — меньше файл.")

    def change_compression(self):
        self.refresh_compression()
        self.persist()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку сохранения", self.folder.text())
        if folder:
            self.folder.setText(folder)
            self.persist()

    def choose_cover(self):
        patterns = " ".join(f"*{ext}" for ext in IMG_IN)
        path, _ = QFileDialog.getOpenFileName(self, "Выберите обложку", "", f"Изображения ({patterns})")
        if path:
            self.cover.setText(path)
            self.persist()

    def persist(self):
        key, _, _ = self.format_options()
        self.options.update({key: self.format.currentText(), "q": self.quality.value(), "out": self.folder.text()})
        if self.mode is not None:
            self.options["mode"] = self.mode.currentText()
        if self.lossless is not None:
            self.options["lossless"] = self.lossless.isChecked()
        self.options["reveal_file"] = self.reveal_file.isChecked()
        if self.cover is not None:
            self.options.update(size=self.size.currentText(), cover=self.cover.text())
        SETTINGS[self.kind] = self.options.copy()
        self.save_finished.emit(save_settings())
