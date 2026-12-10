import os
import sys
from functools import partial
from pathlib import Path

from PIL.ImageQt import ImageQt
from PySide6.QtCore import Qt, QSize, QDir
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSlider,
    QStackedLayout, QMenu, QScrollArea, QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from core.settings import SETTINGS, save_settings
from core.catalog import CONVERSIONS
from core.preview import load_preview
from core.media import VID_FORMATS, convert_media
from core.util import human
from ui_qt.convert import convert_file
from ui_qt.file_table import choose_files, collect_files, locate_ffmpeg
from ui_qt.jobs import BatchControls, Task

ROOT = Path(__file__).resolve().parent
CENTER = Qt.AlignmentFlag.AlignCenter
QDir.addSearchPath("flux", str(ROOT / "converter_icons"))


def icon(name):
    return QIcon(f"flux:{name}.svg")


CODECS = {"MP4": ("H.264", "H.265"), "MOV": ("H.264", "H.265"),
          "MKV": ("H.264", "H.265"), "WEBM": ("VP9",), "AVI": ("MPEG-4",), "GIF": ("GIF",)}


def video_encoder(fmt, codec, height):
    extension, defaults = VID_FORMATS[fmt]

    def arguments(crf, quality):
        args = defaults(crf, quality)
        if codec == "H.265":
            args[args.index("libx264")] = "libx265"
        if height and fmt != "GIF":
            scale = f"scale=-2:{height}"
            if "-vf" in args:
                args[args.index("-vf") + 1] = scale
            else:
                args.extend(["-vf", scale])
        return args

    return partial(convert_media, formats={fmt: (extension, arguments)})


class StatusBadge(QFrame):
    states = {"В очереди": ("waiting", "clock"), "В процессе": ("running", "processing"),
              "Готово": ("done", "done"), "Ошибка": ("error", None)}

    def __init__(self):
        super().__init__(objectName="badge")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(6)
        self.symbol = QLabel()
        self.symbol.setFixedSize(17, 17)
        self.caption = QLabel()
        layout.addWidget(self.symbol)
        layout.addWidget(self.caption)
        self.update_status("В очереди")

    def update_status(self, message):
        caption = message.split(" · ")[0].split(":")[0]
        state, name = self.states.get(caption, ("idle", None))
        self.caption.setText(caption)
        self.setToolTip(message)
        self.symbol.setVisible(bool(name))
        if name:
            self.symbol.setPixmap(icon(name).pixmap(QSize(17, 17), self.devicePixelRatioF()))
        self.setProperty("state", state)
        self.style().unpolish(self)
        self.style().polish(self)


class FileRow(QWidget):
    def __init__(self, path, kind, remove):
        super().__init__()
        self.path = Path(path)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 8, 8)
        row.setSpacing(14)
        self.thumb = QLabel(objectName="thumb", alignment=CENTER)
        self.thumb.setPixmap(icon(kind).pixmap(28, 28))
        self.thumb.setFixedSize(92, 54)
        row.addWidget(self.thumb)
        labels = QVBoxLayout()
        name = QLabel(self.path.name, objectName="name")
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setMinimumWidth(0)
        name.setToolTip(path)
        labels.addWidget(name)
        self.meta = QLabel(objectName="muted")
        self.set_meta(human(self.path.stat().st_size))
        labels.addWidget(self.meta)
        row.addLayout(labels, 1)
        self.status = StatusBadge()
        row.addWidget(self.status, 0, Qt.AlignmentFlag.AlignVCenter)
        button = QPushButton(icon("menu"), "", objectName="remove")
        button.setAccessibleName("Действия с файлом")
        button.setToolTip("Действия с файлом")
        button.setFixedSize(32, 32)
        menu = QMenu(button)
        menu.addAction("Убрать из очереди", remove)
        button.setMenu(menu)
        row.addWidget(button)

    def set_meta(self, caption):
        self.meta.setText(f"{self.path.suffix[1:].upper()}  ·  {caption}")

    def preview(self, result):
        picture, caption, _ = result
        self.set_meta(caption)
        if picture:
            pix = QPixmap.fromImage(ImageQt(picture.convert("RGBA")))
            self.thumb.setPixmap(pix.scaled(self.thumb.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))


class Page(QWidget):
    def __init__(self, kind):
        super().__init__()
        self.kind = kind
        self.cfg = CONVERSIONS[kind]
        self.paths = []
        self.rows = {}
        self.setAcceptDrops(True)
        body = QHBoxLayout(self)
        body.setContentsMargins(16, 16, 16, 16)
        body.setSpacing(12)
        queue = QFrame(objectName="panel")
        left = QVBoxLayout(queue)
        left.setContentsMargins(20, 20, 20, 14)
        header = QHBoxLayout()
        header.addWidget(QLabel("Очередь", objectName="heading"), 1)
        self.add = QPushButton(icon("add"), "Добавить файлы", objectName="add")
        self.add.setIconSize(QSize(22, 22))
        self.add.clicked.connect(self.choose)
        header.addWidget(self.add)
        left.addLayout(header)
        self.stack = QStackedLayout()
        self.empty = QPushButton("Перетащите файлы сюда или нажмите для выбора", objectName="empty")
        self.empty.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.empty.clicked.connect(self.choose)
        empty_page = QWidget()
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.setContentsMargins(0, 12, 0, 0)
        empty_layout.addWidget(self.empty)
        self.stack.addWidget(empty_page)
        self.files = QListWidget()
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.stack.addWidget(self.files)
        left.addLayout(self.stack, 1)
        body.addWidget(queue, 2)

        panel = QFrame(objectName="panel")
        right = QVBoxLayout(panel)
        right.setContentsMargins(20, 20, 20, 18)
        right.setSpacing(12)
        right.addWidget(QLabel("Настройки вывода", objectName="heading"))
        self.fields = QWidget()
        form = QVBoxLayout(self.fields)
        form.setContentsMargins(0, 9, 0, 0)
        form.setSpacing(9)
        form.addWidget(QLabel("Формат"))
        self.fmt = QComboBox()
        self.fmt.addItems(self.cfg.formats)
        self.fmt.setCurrentText(self.cfg.default_format)
        form.addWidget(self.fmt)
        if kind == "vid":
            form.addWidget(QLabel("Кодек"))
            self.codec = QComboBox()
            form.addWidget(self.codec)
            form.addWidget(QLabel("Разрешение"))
            self.resolution = QComboBox()
            for label, height in (("Как у исходника", None), ("1080p", 1080), ("720p", 720), ("480p", 480)):
                self.resolution.addItem(label, height)
            form.addWidget(self.resolution)
            self.fmt.currentTextChanged.connect(self.update_video)
            self.update_video(self.fmt.currentText())
        form.addWidget(QLabel("Папка"))
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("Рядом с исходными файлами")
        self.folder.setToolTip(self.folder.text())
        browse = self.folder.addAction(icon("folder"), QLineEdit.ActionPosition.TrailingPosition)
        browse.setText("Выбрать папку")
        browse.setToolTip("Выбрать папку")
        browse.triggered.connect(self.choose_folder)
        form.addWidget(self.folder)
        self.more = QPushButton("Дополнительно", objectName="more")
        self.more.setCheckable(True)
        form.addWidget(self.more)
        self.details = QWidget()
        extras = QVBoxLayout(self.details)
        extras.setContentsMargins(0, 4, 0, 0)
        self.quality_label = QLabel()
        self.quality = QSlider(Qt.Orientation.Horizontal)
        self.quality.setRange(1, 100)
        self.quality.setValue(self.cfg.default_quality)
        self.quality.valueChanged.connect(self.update_options)
        extras.addWidget(self.quality_label)
        extras.addWidget(self.quality)
        self.ico = QComboBox()
        self.ico.addItems(["ICO · 16–256 px", "ICO · 32 px", "ICO · 256 px"])
        extras.addWidget(self.ico)
        self.reveal = QCheckBox("Показать готовый файл")
        extras.addWidget(self.reveal)
        form.addWidget(self.details)
        self.details.hide()
        self.more.toggled.connect(self.details.setVisible)
        self.fmt.currentTextChanged.connect(self.update_options)
        self.update_options()
        settings_scroll = QScrollArea(objectName="settingsScroll")
        settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form.addStretch()
        settings_scroll.setWidget(self.fields)
        right.addWidget(settings_scroll, 1)
        self.batch = BatchControls("Конвертировать")
        self.batch.action_row.removeWidget(self.batch.status)
        self.batch.layout().insertWidget(0, self.batch.status)
        self.batch.start_button.setObjectName("primary")
        self.batch.start_button.setIcon(icon("convert"))
        self.batch.start_button.setIconSize(QSize(24, 24))
        self.batch.stop_button.setObjectName("stop")
        for button in (self.batch.start_button, self.batch.stop_button):
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
        self.batch.start_button.clicked.connect(self.start)
        self.batch.finished.connect(self.refresh)
        right.addWidget(self.batch)
        body.addWidget(panel, 1)
        self.refresh()

        saved = SETTINGS.get(kind)
        self.saved = dict(saved) if isinstance(saved, dict) else {}
        self.fmt.setCurrentText(str(self.saved.get("fmt", self.cfg.default_format)))
        self.folder.setText(str(self.saved.get("out") or ""))
        try:
            self.quality.setValue(int(self.saved.get("q", self.cfg.default_quality)))
        except (ValueError, TypeError, OverflowError):
            pass
        self.reveal.setChecked(bool(self.saved.get("reveal_file")))
        if kind == "vid":
            self.codec.setCurrentText(str(self.saved.get("codec", "")))
            self.resolution.setCurrentText(str(self.saved.get("resolution", "")))
            self.codec.activated.connect(self.persist)
            self.resolution.activated.connect(self.persist)
        self.fmt.currentTextChanged.connect(self.persist)
        self.quality.valueChanged.connect(self.persist)
        self.folder.editingFinished.connect(self.persist)
        self.reveal.toggled.connect(self.persist)

    def persist(self, *_):
        self.saved.update(fmt=self.fmt.currentText(), q=self.quality.value(),
                          out=self.folder.text(), reveal_file=self.reveal.isChecked())
        if self.kind == "vid":
            self.saved.update(codec=self.codec.currentText(), resolution=self.resolution.currentText())
        SETTINGS[self.kind] = self.saved
        save_settings()

    def update_options(self, *_):
        fmt = self.fmt.currentText()
        uses_quality = fmt in {"JPG", "WEBP", "AVI", "MP4", "MOV", "MKV", "WEBM", "MP3", "OGG"}
        self.quality_label.setText(f"Качество   {self.quality.value()} %")
        self.quality_label.setVisible(uses_quality)
        self.quality.setVisible(uses_quality)
        self.ico.setVisible(fmt == "ICO")

    def update_video(self, fmt):
        self.codec.clear()
        self.codec.addItems(CODECS[fmt])
        if fmt == "GIF":
            self.resolution.addItem("480 px по ширине")
            self.resolution.setCurrentIndex(self.resolution.count() - 1)
        elif self.resolution.count() > 4:
            self.resolution.setCurrentIndex(0)
            self.resolution.removeItem(4)
        self.resolution.setEnabled(fmt != "GIF")

    def choose(self):
        self.add_paths(choose_files(self, self.cfg.title, self.cfg.extensions))

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Папка вывода", self.folder.text())
        if path:
            self.folder.setText(path)
            self.folder.setToolTip(path)
            self.persist()

    def refresh(self):
        idle = self.batch.worker is None
        self.add.setEnabled(idle)
        self.fields.setEnabled(idle)
        for row in self.rows.values():
            row.findChild(QPushButton, "remove").setEnabled(idle)
        self.batch.start_button.setEnabled(idle and bool(self.paths))
        self.stack.setCurrentIndex(int(bool(self.paths)))

    def dragEnterEvent(self, event):
        if self.batch.worker is None and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_paths([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])
        event.acceptProposedAction()

    def add_paths(self, paths):
        if self.batch.worker:
            return
        for path in collect_files(paths, self.cfg.extensions):
            key = os.path.normcase(path)
            if key in self.rows:
                continue
            row = FileRow(path, self.kind, partial(self.remove, path))
            item = QListWidgetItem(self.files)
            item.setSizeHint(QSize(0, 78))
            self.files.setItemWidget(item, row)
            self.paths.append(path)
            self.rows[key] = row
            Task(partial(load_preview, path), partial(self.display_preview, key, row)).start()
        self.refresh()

    def display_preview(self, key, row, result):
        if self.rows.get(key) is row:
            row.preview(result)

    def remove(self, path):
        if self.batch.worker:
            return
        index = self.paths.index(path)
        self.paths.pop(index)
        del self.rows[os.path.normcase(path)]
        self.files.takeItem(index)
        self.refresh()

    def row_status(self, index, message):
        self.rows[os.path.normcase(self.paths[index])].status.update_status(message)

    def start(self):
        if self.batch.worker or not self.paths:
            return
        if self.cfg.needs_ffmpeg and not locate_ffmpeg(self):
            self.batch.status.setText("FFmpeg не найден")
            return
        fmt = self.fmt.currentText()
        encoder = self.cfg.convert
        if self.kind == "vid":
            encoder = video_encoder(fmt, self.codec.currentText(), self.resolution.currentData())
        if fmt == "ICO":
            sizes = ((16, 24, 32, 48, 64, 128, 256), (32,), (256,))[self.ico.currentIndex()]
            encoder = partial(encoder, ico_sizes=sizes)
        work = partial(convert_file, options=encoder, fmt=fmt, quality=self.quality.value(),
                       folder=self.folder.text().strip(),
                       extension=self.cfg.formats[fmt][0])
        for index in range(len(self.paths)):
            self.row_status(index, "В очереди")
        self.batch.start(self.paths, work, "В процессе", self.row_status, reveal_file=self.reveal.isChecked())
        self.refresh()


class ConverterTabs(QTabWidget):
    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet((ROOT / "converters.qss").read_text(encoding="utf-8"))
        self.setIconSize(QSize(25, 25))
        for kind in ("img", "vid", "aud"):
            self.addTab(Page(kind), icon(kind), CONVERSIONS[kind].title)
        self.setCurrentIndex(1)
