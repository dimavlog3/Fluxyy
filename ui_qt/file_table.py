import os
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QAbstractItemView, QFileDialog, QTableWidget, QTableWidgetItem

from core.ffmpeg import ensure_ffmpeg


class FileTable(QTableWidget):
    paths_dropped = Signal(list)

    def __init__(self, headings):
        super().__init__(0, len(headings))
        self.setHorizontalHeaderLabels(headings)
        self.verticalHeader().hide()
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setAcceptDrops(True)
        self.horizontalHeader().setStretchLastSection(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.paths_dropped.emit(paths)

    def selected_rows(self):
        return sorted(index.row() for index in self.selectionModel().selectedRows())

    def set_value(self, row, column, value, tooltip=None):
        item = self.item(row, column)
        if item is None:
            item = QTableWidgetItem()
            self.setItem(row, column, item)
        item.setText(value)
        item.setToolTip(tooltip or value)


def collect_files(paths, extensions):
    found = {}
    for path in paths:
        path = Path(path).absolute()
        candidates = ([path] if not path.is_dir() else
                      (Path(folder, name) for folder, dirs, names in os.walk(path)
                       for name in sorted(names)))
        for candidate in candidates:
            if candidate.suffix.lower() in extensions and candidate.is_file():
                found.setdefault(os.path.normcase(candidate), str(candidate))
    return list(found.values())


def choose_files(parent, title, extensions):
    patterns = " ".join(f"*{ext}" for ext in extensions)
    return QFileDialog.getOpenFileNames(parent, title, "", f"Поддерживаемые файлы ({patterns})")[0]


def locate_ffmpeg(parent):
    return ensure_ffmpeg(lambda: QFileDialog.getOpenFileName(
        parent, "Укажите расположение FFmpeg", "", "FFmpeg (ffmpeg.exe ffmpeg);;Все файлы (*)"
    )[0])
