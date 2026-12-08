import os
import re
from dataclasses import dataclass
from functools import partial
from itertools import count
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QSplitter, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from core.download import fetch_image_bytes
from core.images import IMG_IN
from core.settings import SETTINGS, save_settings
from core.tags import (
    HAS_MUTAGEN, KEEP, TAG_EXT, TAG_FIELDS, TAG_KEYS, cover_bytes, img_mime,
    name_from_tags, pattern_to_regex, read_cover, read_tags, write_tags,
)
from core.util import plural, unique_path
from ui_qt.file_table import FileTable, choose_files, collect_files
from ui_qt.jobs import Task


DEFAULT_PATTERN = "%artist% - %title%"
COLUMNS = ("file", "title", "artist", "album", "date", "tracknumber")


@dataclass
class Track:
    path: str
    info: str
    tags: dict
    original: dict
    cover_op: tuple | None = None

    def changes(self):
        return {key: value for key, value in self.tags.items() if value != self.original.get(key, "")}

    @property
    def dirty(self):
        return self.cover_op is not None or bool(self.changes())


class TagCell(QTableWidgetItem):
    def __init__(self, column):
        super().__init__()
        self.column = column
        self.sort_value = ""

    def set_value(self, value, display=None):
        if self.column in ("date", "tracknumber"):
            leading = re.match(r"\d+", value)
            self.sort_value = (0, int(leading.group())) if leading else (1, 0)
        else:
            self.sort_value = value.casefold()
        self.setText(value if display is None else display)

    def __lt__(self, other):
        return self.sort_value < other.sort_value


def load_tracks(paths):
    tracks, errors = [], []
    for path in paths:
        try:
            data = read_tags(path)
        except Exception as exc:
            errors.append(f"{Path(path).name}: {exc}")
        else:
            tracks.append(Track(path, data["info"], data["tags"], data["tags"].copy()))
    return tracks, errors


def write_tracks(snapshots):
    saved, errors = [], []
    for uid, path, changes, cover_op in snapshots:
        try:
            unsupported = write_tags(path, changes, cover_op)
        except Exception as exc:
            errors.append(f"{Path(path).name}: {exc}")
        else:
            saved.append((uid, changes, unsupported))
    return saved, errors


class TagsPage(QWidget):
    save_finished = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tracks = {}
        self.cells = {}
        self.cover_cache = {}
        self.cover_generation = 0
        self.identifiers = count()
        self.busy = False
        self.fields = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        body = QSplitter()
        listing = QWidget()
        listing_layout = QVBoxLayout(listing)
        listing_layout.setContentsMargins(0, 0, 8, 0)
        tools = QHBoxLayout()
        self.add = QPushButton("Добавить…", objectName="tagTool")
        self.remove = QPushButton("Убрать", objectName="tagTool")
        self.clear = QPushButton("Очистить", objectName="tagTool")
        self.add.clicked.connect(lambda: self.add_paths(choose_files(self, "Выберите аудиофайлы", TAG_EXT)))
        self.remove.clicked.connect(self.remove_selected)
        self.clear.clicked.connect(self.clear_tracks)
        for button in (self.add, self.remove, self.clear):
            tools.addWidget(button)
        tools.addStretch()
        listing_layout.addLayout(tools)
        self.table = FileTable(["Файл", "Название", "Исполнитель", "Альбом", "Год", "№"])
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, Qt.SortOrder.AscendingOrder)
        for index, width in enumerate((145, 110, 110, 105, 52, 48)):
            self.table.setColumnWidth(index, width)
        self.table.paths_dropped.connect(self.add_paths)
        self.table.itemSelectionChanged.connect(self.selection_changed)
        listing_layout.addWidget(self.table, 1)
        body.addWidget(listing)

        panel = QWidget(objectName="page")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(8, 0, 6, 8)
        self.info = QLabel(wordWrap=True, objectName="imageSecondary")
        panel_layout.addWidget(self.info)
        form = QFormLayout()
        for key, label in TAG_FIELDS:
            field = QLineEdit()
            field.setAccessibleName(label)
            field.textEdited.connect(lambda value, name=key: self.edit_field(name, value))
            self.fields[key] = field
            form.addRow(label, field)
        panel_layout.addLayout(form)

        cover = QHBoxLayout()
        self.art = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, objectName="tagArtwork")
        self.art.setFixedSize(112, 112)
        cover.addWidget(self.art)
        cover_tools = QVBoxLayout()
        self.cover_buttons = []
        for label, action in (
            ("Заменить…", self.choose_cover), ("Из ссылки…", self.cover_from_url),
            ("Убрать", self.remove_cover), ("Сохранить…", self.save_cover),
        ):
            button = QPushButton(label)
            button.clicked.connect(action)
            self.cover_buttons.append(button)
            cover_tools.addWidget(button)
        cover.addLayout(cover_tools, 1)
        panel_layout.addLayout(cover)
        self.cover_note = QLabel(wordWrap=True, objectName="imageSecondary")
        panel_layout.addWidget(self.cover_note)
        panel_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(250)
        scroll.setWidget(panel)
        body.addWidget(scroll)
        body.setSizes([500, 300])
        layout.addWidget(body, 1)

        pattern_row = QHBoxLayout()
        self.pattern = QLineEdit(str(SETTINGS.get("tag_pattern") or DEFAULT_PATTERN))
        self.pattern.setAccessibleName("Шаблон имени файла")
        self.pattern.setToolTip(" ".join(f"%{key}%" for key in TAG_KEYS))
        self.pattern.editingFinished.connect(self.persist_pattern)
        pattern_row.addWidget(QLabel("Шаблон"))
        pattern_row.addWidget(self.pattern, 1)
        self.from_name = QPushButton("Имя → теги")
        self.to_name = QPushButton("Теги → имя")
        self.from_name.clicked.connect(self.name_to_tags)
        self.to_name.clicked.connect(self.tags_to_name)
        pattern_row.addWidget(self.from_name)
        pattern_row.addWidget(self.to_name)
        layout.addLayout(pattern_row)

        bottom = QHBoxLayout()
        self.save = QPushButton("Сохранить изменения")
        self.save.setProperty("accent", True)
        self.save.clicked.connect(self.save_changes)
        self.status = QLabel(objectName="imageSecondary")
        bottom.addWidget(self.save)
        bottom.addWidget(self.status, 1)
        layout.addLayout(bottom)
        self.delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.table)
        self.delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.delete_shortcut.activated.connect(self.remove_selected)
        self.save_shortcut = QShortcut(QKeySequence.StandardKey.Save, self)
        self.save_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.save_shortcut.activated.connect(self.save_changes)
        self.selection_changed()
        if not HAS_MUTAGEN:
            self.status.setText("Для редактирования тегов нужен mutagen")

    def selected_ids(self):
        return [self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in self.table.selected_rows()]

    def targets(self):
        return self.selected_ids() or list(self.tracks)

    def set_busy(self, busy, message=""):
        self.busy = busy
        self.update_controls()
        if message:
            self.status.setText(message)

    def update_controls(self):
        ids = self.selected_ids()
        selected = bool(ids)
        has_tracks = bool(self.tracks)
        idle = not self.busy
        self.table.setEnabled(idle)
        self.add.setEnabled(idle and HAS_MUTAGEN)
        self.remove.setEnabled(idle and selected)
        for widget in (self.clear, self.from_name, self.to_name):
            widget.setEnabled(idle and has_tracks)
        for widget in (*self.fields.values(), *self.cover_buttons[:-1]):
            widget.setEnabled(idle and selected)
        self.cover_buttons[-1].setEnabled(idle and selected and bool(self.cover_data(ids[0])))
        self.save.setEnabled(idle and self.has_unsaved())

    def has_unsaved(self):
        return any(track.dirty for track in self.tracks.values())

    def can_leave(self, *, closing=False):
        if self.busy:
            return False
        if not self.has_unsaved():
            return True
        message = ("Закрыть приложение без сохранения тегов?" if closing else
                   "Вернуться в меню? Изменения тегов останутся в редакторе до сохранения.")
        return self.confirm(message)

    def confirm(self, message):
        return QMessageBox.question(self, "Несохранённые изменения", message,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def show_errors(self, title, errors):
        if errors:
            dialog = QMessageBox(QMessageBox.Icon.Warning, title, f"Ошибок: {len(errors)}", parent=self)
            dialog.setDetailedText("\n".join(errors))
            dialog.exec()

    def refresh_rows(self, ids):
        self.table.setSortingEnabled(False)
        for uid in ids:
            track = self.tracks[uid]
            filename = Path(track.path).name
            for column, cell in zip(COLUMNS, self.cells[uid]):
                if column == "file":
                    cell.set_value(filename, f"● {filename}" if track.dirty else filename)
                    cell.setToolTip(track.path)
                else:
                    value = track.tags.get(column, "")
                    cell.set_value(value)
                    cell.setToolTip(value)
        self.table.setSortingEnabled(True)
        dirty = sum(track.dirty for track in self.tracks.values())
        change = f" · Изменено: {dirty}" if dirty else ""
        count = len(self.tracks)
        self.status.setText(f"{count} {plural(count)}{change}" if count else "")
        self.update_controls()

    def add_paths(self, paths):
        if self.busy or not HAS_MUTAGEN:
            return
        known = {os.path.normcase(track.path) for track in self.tracks.values()}
        new = [path for path in collect_files(paths, TAG_EXT) if os.path.normcase(path) not in known]
        if new:
            self.set_busy(True, f"Читаю теги… ({len(new)})")
            Task(partial(load_tracks, new), self.loaded, self.operation_failed).start()

    def loaded(self, result):
        tracks, errors = result
        ids = []
        self.table.setSortingEnabled(False)
        for track in tracks:
            uid = next(self.identifiers)
            ids.append(uid)
            self.tracks[uid] = track
            row = self.table.rowCount()
            self.table.insertRow(row)
            cells = self.cells[uid] = [TagCell(column) for column in COLUMNS]
            cells[0].setData(Qt.ItemDataRole.UserRole, uid)
            for index, cell in enumerate(cells):
                self.table.setItem(row, index, cell)
        self.set_busy(False)
        self.refresh_rows(ids)
        if ids and not self.selected_ids():
            self.table.selectRow(self.cells[ids[0]][0].row())
        self.show_errors("Не удалось прочитать теги", errors)

    def remove_selected(self):
        if self.busy:
            return
        rows = self.table.selected_rows()
        ids = self.selected_ids()
        with QSignalBlocker(self.table):
            for row, uid in reversed(list(zip(rows, ids))):
                self.table.removeRow(row)
                self.cells.pop(uid)
                self.tracks.pop(uid)
                self.cover_cache.pop(uid, None)
        self.refresh_rows([])
        self.selection_changed()

    def clear_tracks(self):
        if self.busy or (self.has_unsaved() and not self.confirm("Очистить список и сбросить изменения?")):
            return
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.cells.clear()
            self.tracks.clear()
            self.cover_cache.clear()
        self.refresh_rows([])
        self.selection_changed()

    def selection_changed(self):
        ids = self.selected_ids()
        for key, field in self.fields.items():
            values = {self.tracks[uid].tags.get(key, "") for uid in ids}
            field.setText(next(iter(values)) if len(values) == 1 else "")
            field.setPlaceholderText(KEEP if len(values) > 1 else "")
        if len(ids) == 1:
            self.info.setText(self.tracks[ids[0]].info)
        else:
            self.info.setText(f"Выбрано файлов: {len(ids)}" if ids else "")
        self.update_controls()
        self.update_cover()

    def edit_field(self, key, value):
        ids = self.selected_ids()
        for uid in ids:
            self.tracks[uid].tags[key] = value
        self.refresh_rows(ids)

    def cover_data(self, uid):
        op = self.tracks[uid].cover_op
        if op:
            return op[1] if op[0] == "set" else None
        return self.cover_cache.get(uid)

    def update_cover(self):
        self.cover_generation += 1
        generation = self.cover_generation
        ids = self.selected_ids()
        self.art.clear()
        self.cover_note.clear()
        self.cover_buttons[-1].setEnabled(False)
        if not ids:
            return
        uid = ids[0]
        track = self.tracks[uid]
        if track.cover_op is None and uid not in self.cover_cache:
            Task(partial(read_cover, track.path),
                 lambda data: self.cover_loaded(uid, generation, data),
                 lambda _: self.cover_loaded(uid, generation, None)).start()
        else:
            self.show_cover(uid, len(ids))

    def cover_loaded(self, uid, generation, data):
        if uid in self.tracks and generation == self.cover_generation:
            self.cover_cache[uid] = data
            self.show_cover(uid, len(self.selected_ids()))

    def show_cover(self, uid, count):
        data = self.cover_data(uid)
        details = []
        self.art.clear()
        if data:
            image = QPixmap()
            if image.loadFromData(data):
                details.append(f"{image.width()}×{image.height()}")
                self.art.setPixmap(image.scaled(self.art.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
            else:
                self.art.setText("Нет превью")
        else:
            self.art.setText("Нет обложки")
        self.cover_buttons[-1].setEnabled(bool(data) and not self.busy)
        op = self.tracks[uid].cover_op
        if op:
            details.append("Будет заменена" if op[0] == "set" else "Будет удалена")
        if count > 1:
            details.append(f"Показана первая из {count}")
        self.cover_note.setText(" · ".join(details))

    def set_cover(self, ids, operation):
        for uid in ids:
            if uid in self.tracks:
                self.tracks[uid].cover_op = operation
        self.refresh_rows([uid for uid in ids if uid in self.tracks])
        self.update_cover()

    def choose_cover(self):
        ids = self.selected_ids()
        if not ids:
            return
        paths = choose_files(self, "Выберите обложку", IMG_IN)
        if paths:
            self.load_cover(ids, Path(paths[0]).read_bytes)

    def cover_from_url(self):
        ids = self.selected_ids()
        if not ids:
            return
        clipboard = QApplication.clipboard().text().strip()
        initial = clipboard if re.fullmatch(r"https?://\S+", clipboard, re.I) else ""
        url, ok = QInputDialog.getText(self, "Обложка по ссылке", "Ссылка на изображение", text=initial)
        if ok and url.strip():
            self.load_cover(ids, partial(fetch_image_bytes, url.strip()))

    def load_cover(self, ids, read):
        def loaded(data):
            self.set_busy(False)
            self.set_cover(ids, ("set", data))
        self.set_busy(True, "Загружаю обложку…")
        Task(lambda: cover_bytes(read()), loaded, self.operation_failed).start()

    def remove_cover(self):
        self.set_cover(self.selected_ids(), ("del",))

    def save_cover(self):
        ids = self.selected_ids()
        data = self.cover_data(ids[0]) if ids else None
        if not data:
            return
        ext = ".png" if img_mime(data) == "image/png" else ".jpg"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить обложку", f"cover{ext}", f"Изображение (*{ext})")
        if path:
            try:
                Path(path).write_bytes(data)
            except OSError as exc:
                self.show_errors("Не удалось сохранить обложку", [str(exc)])

    def persist_pattern(self):
        SETTINGS["tag_pattern"] = self.pattern.text()
        self.save_finished.emit(save_settings())

    def name_to_tags(self):
        pattern = self.pattern.text().strip()
        if not pattern or self.busy:
            return
        self.persist_pattern()
        regex = pattern_to_regex(pattern)
        hits = []
        ids = self.targets()
        for uid in ids:
            track = self.tracks[uid]
            match = regex.match(Path(track.path).stem)
            if match:
                track.tags.update({key: value.strip() for key, value in match.groupdict().items()})
                hits.append(uid)
        self.refresh_rows(hits)
        self.selection_changed()
        self.status.setText(f"Заполнено: {len(hits)} · Не подошло: {len(ids) - len(hits)}")

    def tags_to_name(self):
        pattern = self.pattern.text().strip()
        if not pattern or self.busy:
            return
        self.persist_pattern()
        renamed, errors, skipped = [], [], 0
        for uid in self.targets():
            track = self.tracks[uid]
            stem = name_from_tags(pattern, track.tags)
            if stem is None:
                skipped += 1
                continue
            old = Path(track.path)
            new = old.with_name(stem + old.suffix)
            if os.path.normcase(old) != os.path.normcase(new):
                target = unique_path(new)
                try:
                    old.rename(target)
                except OSError as exc:
                    errors.append(f"{old.name}: {exc}")
                else:
                    track.path = str(target)
                    renamed.append(uid)
        self.refresh_rows(renamed)
        self.status.setText(f"Переименовано: {len(renamed)} · Пропущено: {skipped}")
        self.show_errors("Не удалось переименовать", errors)

    def save_changes(self):
        if self.busy:
            return
        snapshots = [(uid, track.path, track.changes(), track.cover_op)
                     for uid, track in self.tracks.items() if track.dirty]
        if snapshots:
            self.set_busy(True, "Сохраняю изменения…")
            Task(partial(write_tracks, snapshots), self.saved, self.operation_failed).start()

    def saved(self, result):
        saved, errors = result
        ids = []
        labels = dict(TAG_FIELDS)
        for uid, changes, unsupported in saved:
            track = self.tracks[uid]
            for key, value in changes.items():
                if key in unsupported:
                    track.tags[key] = track.original.get(key, "")
                    errors.append(f"{Path(track.path).name}: поле «{labels[key]}» не принято форматом")
                else:
                    track.original[key] = value
            track.cover_op = None
            self.cover_cache.pop(uid, None)
            ids.append(uid)
        self.set_busy(False)
        self.refresh_rows(ids)
        self.selection_changed()
        self.status.setText(f"Сохранено файлов: {len(ids)}")
        self.show_errors("Ошибки сохранения", errors)

    def operation_failed(self, error):
        self.set_busy(False)
        self.status.setText(error)
