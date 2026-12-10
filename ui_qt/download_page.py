from functools import partial
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from core.download import default_downloads, dl_audio, dl_image, parse_urls
from ui_qt.anim import FadeStack
from ui_qt.file_table import FileTable, locate_ffmpeg
from ui_qt.jobs import BatchControls, BatchOutput
from ui_qt.options import OptionsForm


def download_file(url, job, progress, status, *, mode, folder, fmt, quality):
    folder.mkdir(parents=True, exist_ok=True)
    if mode == "Аудио":
        path = dl_audio(url, folder, fmt, quality, job, progress, status)
    else:
        path = dl_image(url, folder, fmt, quality, job, progress)
    path = Path(path)
    return BatchOutput(path, path.name)


class DownloadPage(QWidget):
    save_finished = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.content = FadeStack()
        self.urls = QPlainTextEdit(objectName="downloadInput")
        self.urls.setAccessibleName("Ссылки для загрузки")
        self.urls.setPlaceholderText("Вставьте одну или несколько ссылок, каждую с новой строки")
        self.table = FileTable(["Ссылка", "Статус"])
        self.table.setAcceptDrops(False)
        self.table.setColumnWidth(0, 330)
        self.content.addWidget(self.urls)
        self.content.addWidget(self.table)
        layout.addWidget(self.content, 1)
        self.options = OptionsForm("dl", self)
        self.options.save_finished.connect(self.save_finished)
        layout.addWidget(self.options)
        self.batch = BatchControls("Скачать")
        self.batch.start_button.clicked.connect(self.start)
        self.batch.finished.connect(self.finished)
        self.new_links = QPushButton("Изменить ссылки")
        self.new_links.hide()
        self.new_links.clicked.connect(self.edit_links)
        self.batch.action_row.insertWidget(2, self.new_links)
        layout.addWidget(self.batch)

    def start(self):
        if self.batch.worker is not None:
            return
        urls = parse_urls(self.urls.toPlainText())
        if not urls:
            self.batch.status.setText("Добавьте ссылку HTTP или HTTPS")
            return
        mode = self.options.mode.currentText()
        if mode == "Аудио" and not locate_ffmpeg(self):
            self.batch.status.setText("FFmpeg не найден")
            return
        work = partial(download_file, mode=mode, folder=Path(self.options.folder.text().strip() or default_downloads()),
                       fmt=self.options.format.currentText(), quality=self.options.quality.value())
        self.table.setRowCount(len(urls))
        for row, url in enumerate(urls):
            self.table.set_value(row, 0, url)
            self.table.set_value(row, 1, "В очереди")
        self.content.setCurrentWidget(self.table)
        self.options.setEnabled(False)
        self.new_links.hide()
        self.batch.start(urls, work, "Скачивание…", self.set_row_status,
                         reveal_file=self.options.reveal_file.isChecked())

    def set_row_status(self, row, status):
        self.table.set_value(row, 1, status)

    def finished(self):
        self.options.setEnabled(True)
        self.new_links.show()

    def edit_links(self):
        self.content.setCurrentWidget(self.urls)
        self.urls.setFocus()
        self.batch.progress.hide()
        self.batch.status.clear()
        self.batch.start_button.setEnabled(True)
        self.new_links.hide()
