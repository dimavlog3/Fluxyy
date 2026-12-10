import json
import math
import os
from functools import partial
from pathlib import Path

from PIL.ImageQt import ImageQt
from PySide6.QtCore import QElapsedTimer, QMimeData, QSignalBlocker, Qt, QThreadPool, QTimer
from PySide6.QtGui import QAction, QDrag, QIcon, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QDialog,
    QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QSlider, QSplitter, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ui_qt.combobox import ComboBox

from core.download import Stopped
from core.ffmpeg import probe
from core.images import Image
from core.media import AUDIO_EXT, VIDEO_EXT
from core.montage_shortcuts import load_shortcuts
from core.settings import SETTINGS, save_settings, settings_file
from core.timeline_io import collect_project, default_title_font, export_project, read_project, write_project
from core.timeline_model import EditError, Project
from core.editor_icons import toolbar_icon
from ui_qt.file_table import choose_files, collect_files, locate_ffmpeg
from ui_qt.jobs import BatchControls, Task
from ui_qt.montage_dialogs import ExportDialog, ShortcutDialog, qt_sequence
from ui_qt.montage_monitor import FrameSource, MonitorWidget, PlaybackWorker
from ui_qt.montage_timeline import MEDIA_MIME, TimelineWidget
from ui_qt.reveal_output import reveal_output
from ui_qt.theme import COLORS
from ui_qt.window_geometry import restore_geometry, save_geometry


MEDIA_EXTENSIONS = VIDEO_EXT + AUDIO_EXT + (".png", ".jpg", ".jpeg")


def media_info(path):
    if Path(path).suffix.lower() in (".png", ".jpg", ".jpeg"):
        with Image.open(path) as image:
            image.verify()
            width, height = image.size
        return {"dur": 5, "video": True, "audio": False, "still": True, "w": width, "h": height}
    return probe(path)


def import_media(paths):
    found, failed = [], []
    for path in paths:
        try:
            info = media_info(path)
        except (OSError, ValueError):
            info = {}
        if info.get("dur", 0) > 0 and (info.get("video") or info.get("audio")):
            found.append((path, info))
        else:
            failed.append(Path(path).name)
    return found, failed


def export_file(destination, job, progress, status, *, clips, options):
    if not export_project(clips, destination, options, job, progress):
        raise Stopped()
    return Path(destination).name


class MediaTree(QTreeWidget):
    def __init__(self):
        super().__init__()
        self.setHeaderLabels(["Файлы проекта", "Время"])
        self.setColumnWidth(0, 170)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)

    def paths(self):
        return [item.data(0, Qt.ItemDataRole.UserRole) for item in self.selectedItems()]

    def startDrag(self, actions):
        paths = self.paths()
        if paths:
            mime = QMimeData()
            mime.setData(MEDIA_MIME, json.dumps(paths).encode("utf-8"))
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.CopyAction)


class Inspector(QWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setObjectName("page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        self.title = QLabel("Инспектор")
        layout.addWidget(self.title)
        self.form = QFormLayout()
        layout.addLayout(self.form)
        self.fields = {}
        self.groups = {}
        definitions = (
            ("start", "Время начала", "", "all"), ("length", "Длительность", "", "all"),
            ("speed", "Скорость", "", "media"), ("reverse", "Реверс", False, "media"),
            ("fade_in", "Нарастание, с", "", "all"), ("fade_out", "Затухание, с", "", "all"),
            ("x", "Смещение X", "", "V"), ("y", "Смещение Y", "", "V"),
            ("scale", "Масштаб, %", "", "V"), ("opacity", "Прозрачность", "", "V"),
            ("freeze", "Стоп-кадр", False, "video"), ("rotate", "Поворот", ("0", "90", "180", "270"), "V"),
            ("flip", "Отражение", (("", "Нет"), ("hflip", "Горизонтально"), ("vflip", "Вертикально")), "V"),
            ("transition", "Переход", (("", "Нет"), ("dissolve", "Диссолв"),
                                        ("slide", "Слайд"), ("black", "Через чёрный")), "V"),
            ("brightness", "Яркость", "", "V"), ("contrast", "Контраст", "", "V"),
            ("saturation", "Насыщенность", "", "V"), ("gamma", "Гамма", "", "V"),
            ("blur", "Размытие", "", "V"), ("sharpen", "Резкость", "", "V"),
            ("blur_background", "Размытый фон", False, "V"), ("vignette", "Виньетка", False, "V"),
            ("stabilize", "Стабилизация", False, "video"), ("cover", "Заполнить кадр", False, "V"),
            ("ken_burns", "Плавное приближение", False, "V"),
            ("crop", "Обрезка W:H:X:Y", "", "video"), ("lut", "Путь к LUT", "", "video"),
            ("chroma", "Цвет хромакея", "", "video"),
            ("volume", "Громкость, %", "", "audio"), ("gain_db", "Усиление, дБ", "", "audio"),
            ("normalize", "Нормализация", False, "audio"), ("muted", "Без звука", False, "audio"),
            ("duck", "Приглушать другие", False, "audio"),
            ("title", "Текст", "", "title"), ("font", "Путь к шрифту", "", "title"),
            ("font_size", "Размер шрифта", "", "title"),
            ("color", "Цвет текста", "", "title"), ("outline", "Обводка", "", "title"),
            ("shadow", "Тень", "", "title"), ("text_box", "Подложка", False, "title"),
            ("align", "Выравнивание", (("left", "Слева"), ("center", "По центру"), ("right", "Справа")), "title"),
            ("title_motion", "Анимация титра", False, "title"),
        )
        for key, title, kind, group in definitions:
            if kind is False:
                field = QCheckBox()
                field.toggled.connect(lambda value, name=key: editor.change_effect(name, value))
            elif isinstance(kind, tuple):
                field = ComboBox()
                for item in kind:
                    value, label = item if isinstance(item, tuple) else (int(item), item)
                    field.addItem(label, value)
                field.currentIndexChanged.connect(lambda index, name=key, widget=field:
                                                  editor.change_effect(name, widget.itemData(index)))
            else:
                field = QLineEdit()
                field.editingFinished.connect(lambda name=key, widget=field: self.commit(name, widget.text()))
            field.setAccessibleName(title)
            self.fields[key] = field
            self.groups[key] = group
            self.form.addRow(title, field)
        layout.addStretch()

    def commit(self, key, text):
        try:
            if key in ("crop", "lut", "font", "chroma"):
                value = text.strip()
                if key == "crop" and value:
                    width, height, x, y = map(int, value.split(":"))
                    if min(width, height) <= 0 or min(x, y) < 0:
                        raise ValueError
                    value = f"{width}:{height}:{x}:{y}"
                if key in ("lut", "font") and value and not Path(value).is_file():
                    raise ValueError
            elif key not in ("title", "color", "start", "length", "x", "y", "font_size", "outline", "shadow"):
                value = float(text.replace(",", "."))
                if not math.isfinite(value) or (key == "speed" and not .25 <= value <= 4):
                    raise ValueError
                if key in ("fade_in", "fade_out", "volume", "blur") and value < 0:
                    raise ValueError
                ranges = {"scale": (1, 200), "opacity": (0, 1), "gamma": (.1, 10),
                          "contrast": (-2, 2), "brightness": (-1, 1), "saturation": (0, 3),
                          "sharpen": (0, 5), "blur": (0, 50)}
                if key in ranges and not ranges[key][0] <= value <= ranges[key][1]:
                    raise ValueError
            elif not text.strip():
                raise ValueError
            else:
                value = text
        except ValueError:
            self.editor.notice("Проверьте значение в инспекторе.")
            self.refresh()
            return
        self.editor.change_effect(key, value)

    def refresh(self):
        project, timeline = self.editor.project, self.editor.timeline
        index = timeline.selected
        clip = project.clips[index] if index is not None and index < len(project.clips) else None
        audio = None
        if clip is not None:
            audio = next((project.clips[i] for i in project.members(index, project.clips)
                          if project.clips[i].kind == "A"), None)
        self.title.setText("Инспектор" if clip else "Выберите клип на таймлайне")
        for key, field in self.fields.items():
            group = self.groups[key]
            visible = clip and (group == "all" or group == clip.kind or group == "audio" and audio is not None
                                or group == "media" and not clip.title
                                or group == "video" and clip.kind == "V" and not clip.title
                                or group == "title" and bool(clip.title))
            with QSignalBlocker(field):
                self.form.setRowVisible(field, bool(visible))
                if visible:
                    value = getattr(audio if group == "audio" else clip, key)
                    if isinstance(field, ComboBox):
                        field.setCurrentIndex(field.findData(value))
                    elif isinstance(field, QCheckBox):
                        field.setChecked(value)
                    else:
                        field.setText(f"{value:.5g}" if isinstance(value, float) else str(value))


class MontageWindow(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("Видеомонтаж")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(1240, 790)
        self.setMinimumSize(780, 560)
        self.project = Project()
        self.project_path = None
        self.autosave_path = Path(settings_file()).with_name("montage-qt-autosave.json")
        self.dirty = False
        self.owns_autosave = False
        self.closing_after_export = False
        self.clipboard = []
        self.source_ranges = {}
        self.importing = False
        self.collecting = False
        self.direction = 0
        self.playback = None
        self.playback_token = 0
        self.clock = QElapsedTimer()
        self.play_origin = 0
        self.play_timer = QTimer(self, interval=40)
        self.play_timer.timeout.connect(self.play_tick)
        self.autosave_timer = QTimer(self, interval=650, singleShot=True)
        self.autosave_timer.timeout.connect(self.autosave)
        self.actions = {}
        self.shortcuts = []
        self.timeline = TimelineWidget(self.project)
        self.monitor = MonitorWidget()
        self.frames = FrameSource(self)
        self.frames.frame_ready.connect(self.show_still)
        self.frames.failed.connect(self.notice)
        self.inspector = Inspector(self)
        self.media = MediaTree()
        self.media.itemDoubleClicked.connect(self.source_dialog)
        self.export_control = BatchControls("Экспорт…")
        self.export_control.start_button.hide()
        self.export_destination_to_reveal = None
        self.export_control.succeeded.connect(self.reveal_export)
        self.export_control.finished.connect(self.export_finished)
        self.build_layout()
        self.build_actions()
        self.timeline.cursor_changed.connect(self.cursor_changed)
        self.timeline.selection_changed.connect(self.inspector.refresh)
        self.timeline.interaction_started.connect(self.stop)
        self.timeline.edited.connect(self.edited)
        self.timeline.preview_changed.connect(self.request_frame)
        self.timeline.media_dropped.connect(self.drop_media)
        self.timeline.status.connect(self.notice)
        self.timeline.delete_track.connect(self.delete_track)
        QApplication.instance().focusChanged.connect(self.update_shortcut_focus)
        self.install_shortcuts()
        self.inspector.refresh()
        restore_geometry(self, "qt_montage_geometry")
        QTimer.singleShot(0, self.offer_recovery)

    def build_layout(self):
        body = QWidget(objectName="page")
        root = QVBoxLayout(body)
        upper = QSplitter(Qt.Orientation.Horizontal)
        upper.addWidget(self.media)
        upper.addWidget(self.monitor)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.inspector)
        scroll.setMinimumWidth(210)
        upper.addWidget(scroll)
        upper.setSizes([230, 640, 280])
        center = QSplitter(Qt.Orientation.Vertical)
        center.addWidget(upper)
        center.addWidget(self.timeline)
        center.setSizes([400, 245])
        root.addWidget(center, 1)
        root.addWidget(self.export_control)
        self.setCentralWidget(body)

    def action(self, name, title, command, icon=None, checkable=False):
        action = QAction(QIcon(QPixmap.fromImage(ImageQt(toolbar_icon(icon, COLORS["icon"])))) if icon else QIcon(),
                         title, self)
        action.setCheckable(checkable)
        action.triggered.connect(command)
        self.actions[name] = action
        return action

    def build_actions(self):
        project_menu = self.menuBar().addMenu("Проект")
        for name, title, command, icon in (
            ("new", "Новый", self.new_project, None), ("open", "Открыть…", self.open_project, None),
            ("save", "Сохранить", self.save_project, None), ("save_as", "Сохранить как…", self.save_project_as, None),
            ("import", "Добавить файлы…", self.choose_media, "add"),
            ("relink", "Перепривязать файл…", self.relink_media, "relink"),
            ("remove_media", "Убрать из проекта", self.remove_media, "delete"),
        ):
            project_menu.addAction(self.action(name, title, command, icon))
        project_menu.addSeparator()
        self.recent_menu = project_menu.addMenu("Недавние проекты")
        self.recent_menu.aboutToShow.connect(self.refresh_recent_menu)
        project_menu.addAction("Собрать проект в папку…", self.collect)
        project_menu.addAction(self.action("settings", "Быстрые клавиши…", self.shortcut_dialog))
        tools = self.addToolBar("Монтаж")
        tools.setMovable(False)
        for name, title, command, icon in (
            ("import", "", None, None), ("undo", "Отменить", lambda: self.history(False), "undo"),
            ("redo", "Повторить", lambda: self.history(True), "redo"),
            ("preview", "Воспроизведение / пауза", self.toggle_play, "play"),
            ("split", "Разрезать", self.split, "cut"), ("remove", "Удалить клипы", self.remove_clips, "delete"),
            ("title", "Добавить титр", self.add_title, "title"),
            ("add_video", "Дорожка V", lambda: self.add_track("V"), None),
            ("add_audio", "Дорожка A", lambda: self.add_track("A"), None),
        ):
            tools.addAction(self.actions[name] if name == "import" else self.action(name, title, command, icon))
        snap = self.action("snap", "Привязка", self.toggle_snap, "snap", True)
        snap.setChecked(True)
        tools.addAction(snap)
        tools.addAction(self.action("ripple", "Сдвиг", lambda: None, checkable=True))
        tools.addAction(self.action("crossfade", "Плавные стыки", self.edited, checkable=True))
        self.edit_mode = ComboBox()
        for label, mode in (("Наложение", "overlay"), ("Вставка", "insert"), ("Перезапись", "overwrite")):
            self.edit_mode.addItem(label, mode)
        self.edit_mode.setAccessibleName("Режим вставки")
        tools.addWidget(self.edit_mode)
        tools.addAction(self.action("export", "Экспорт…", self.export_dialog))
        edit_menu = self.menuBar().addMenu("Монтаж")
        for title, command in (("Отделить звук", self.detach_audio), ("Разгруппировать", self.ungroup),
                               ("Удалить промежуток", self.close_gap), ("Импорт SRT…", self.import_srt),
                               ("Поставить ключ", lambda: self.set_key(False)),
                               ("Удалить ключ", lambda: self.set_key(True)),
                               ("Очистить In / Out", self.clear_range)):
            edit_menu.addAction(title, command)

        transport = self.addToolBar("Просмотр")
        transport.setMovable(False)
        self.insertToolBarBreak(transport)
        for name, title, command, icon in (
            ("start", "В начало", lambda: self.seek(0), "first"),
            ("prev_frame", "На кадр назад", lambda: self.step(-1), "previous"),
            ("next_frame", "На кадр вперёд", lambda: self.step(1), "next"),
            ("end", "В конец", lambda: self.seek(self.project.duration()), "last"),
            ("marker", "Маркер", self.toggle_marker, None),
            ("in", "In", lambda: self.set_point("in"), None),
            ("out", "Out", lambda: self.set_point("out"), None),
        ):
            transport.addAction(self.action(name, title, command, icon))
        transport.addSeparator()
        self.time_label = QLabel("0:00.000")
        transport.addWidget(self.time_label)
        self.size = ComboBox()
        self.size.addItems(["854x480", "1280x720", "1920x1080", "1080x1920"])
        self.size.setCurrentText("1280x720")
        self.fps = ComboBox()
        self.fps.addItems(["24", "25", "30", "60"])
        self.fps.setCurrentText("30")
        self.size.setAccessibleName("Размер проекта")
        self.fps.setAccessibleName("Кадров в секунду")
        for widget in (self.size, self.fps):
            transport.addWidget(widget)
            widget.currentTextChanged.connect(self.format_changed)
        transport.addWidget(QLabel("Масштаб"))
        zoom = QSlider(Qt.Orientation.Horizontal)
        zoom.setRange(20, 500)
        zoom.setValue(self.timeline.zoom)
        zoom.setFixedWidth(130)
        zoom.setAccessibleName("Масштаб таймлайна")
        zoom.valueChanged.connect(self.timeline.set_zoom)
        self.timeline.zoom_changed.connect(lambda value: self.sync_zoom(zoom, value))
        transport.addWidget(zoom)

    def sync_zoom(self, slider, value):
        with QSignalBlocker(slider):
            slider.setValue(value)

    def notice(self, message):
        self.statusBar().showMessage(message, 6000)

    def install_shortcuts(self):
        for shortcut, _ in self.shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self.shortcuts.clear()
        self.bindings = load_shortcuts(SETTINGS.get("montage_shortcuts"))
        commands = {key: action.trigger for key, action in self.actions.items()}
        commands.update(reverse=lambda: self.play(-1), forward=lambda: self.play(1), stop=self.stop,
                        prev_second=lambda: self.step(-1, True), next_second=lambda: self.step(1, True),
                        trim_left=lambda: self.trim(True), trim_right=lambda: self.trim(False),
                        copy=self.copy, paste=self.paste, duplicate=self.duplicate)
        occupied = set()
        for name, chords in self.bindings.items():
            for chord in filter(None, chords):
                sequence = qt_sequence(chord)
                if sequence.isEmpty() or sequence in occupied:
                    continue
                occupied.add(sequence)
                shortcut = QShortcut(sequence, self)
                shortcut.setAutoRepeat(name in ("prev_frame", "next_frame", "prev_second", "next_second"))
                shortcut.activated.connect(commands[name])
                self.shortcuts.append((shortcut, name))
        self.update_shortcut_focus(None, QApplication.focusWidget())

    def update_shortcut_focus(self, old, current):
        editing = isinstance(current, (QLineEdit, ComboBox, QAbstractSpinBox, QSlider))
        for shortcut, name in self.shortcuts:
            shortcut.setEnabled(not editing or name in ("save", "settings"))

    def shortcut_dialog(self):
        dialog = ShortcutDialog(self.bindings, self)
        if dialog.exec():
            previous = SETTINGS.get("montage_shortcuts")
            SETTINGS["montage_shortcuts"] = dialog.bindings
            if save_settings():
                self.install_shortcuts()
            else:
                if previous is None:
                    SETTINGS.pop("montage_shortcuts")
                else:
                    SETTINGS["montage_shortcuts"] = previous
                self.notice("Не удалось сохранить сочетания.")

    def choose_media(self):
        self.add_paths(choose_files(self, "Файлы проекта", MEDIA_EXTENSIONS))

    def add_paths(self, paths):
        files = [p for p in collect_files(paths, MEDIA_EXTENSIONS) if p not in self.project.media]
        if files and not self.importing:
            self.importing = True
            self.notice("Читаю файлы…")
            Task(partial(import_media, files), self.media_loaded, self.import_failed).start()

    def import_failed(self, error):
        self.importing = False
        self.notice(error)

    def media_loaded(self, result):
        self.importing = False
        files, failed = result
        for path, info in files:
            self.project.add_media(path, info)
        self.refresh_media([p for p, _ in files])
        if files:
            self.edited()
        if failed:
            self.notice("Не удалось прочитать: " + ", ".join(failed))

    def refresh_media(self, selected=()):
        self.media.clear()
        for path, info in self.project.media.items():
            label = Path(path).name if Path(path).is_file() else f"⚠ {Path(path).name}"
            item = QTreeWidgetItem([label, f"{info['dur']:.2f} с"])
            item.setData(0, Qt.ItemDataRole.UserRole, path)
            item.setToolTip(0, path)
            self.media.addTopLevelItem(item)
            item.setSelected(path in selected)

    def source_dialog(self, item, column):
        path = item.data(0, Qt.ItemDataRole.UserRole)
        duration = self.project.media[path]["dur"]
        first, last = self.source_ranges.get(path, (0, duration))
        dialog = QDialog(self)
        dialog.setWindowTitle(Path(path).name)
        form = QFormLayout(dialog)
        start, end = QLineEdit(str(first)), QLineEdit(str(last))
        form.addRow("In, с", start)
        form.addRow("Out, с", end)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            try:
                first, last = (float(field.text().replace(",", ".")) for field in (start, end))
                if not 0 <= first < last <= duration:
                    raise ValueError
            except ValueError:
                return self.notice("Проверьте диапазон исходника.")
            self.source_ranges[path] = (first, last)
            self.drop_media([path], None, self.timeline.cursor)

    def relink_media(self):
        if self.importing:
            return
        paths = self.media.paths()
        if len(paths) != 1:
            return self.notice("Выберите один файл для перепривязки.")
        files = choose_files(self, "Выберите новый исходник", MEDIA_EXTENSIONS)
        if len(files) != 1:
            return
        old, path = paths[0], files[0]
        self.importing = True

        def loaded(info):
            self.importing = False
            try:
                self.project.relink_media(old, path, info)
            except EditError as error:
                self.notice(str(error))
                return
            self.source_ranges.pop(old, None)
            self.refresh_media([path])
            self.edited()
        Task(partial(media_info, path), loaded, self.notice).start()

    def remove_media(self):
        if self.importing:
            return
        try:
            paths = set(self.media.paths())
            self.project.remove_media(paths)
        except EditError as error:
            self.notice(str(error))
        else:
            for path in paths:
                self.source_ranges.pop(path, None)
            if paths:
                self.refresh_media()
                self.edited()

    def drop_media(self, paths, track, cursor):
        kind, lane = track or ("VA", 1)
        if kind == "V":
            kind = "VA"
        try:
            clips = self.project.source_clips(paths, kind, lane, cursor, self.source_ranges)
            placed = self.project.place_clips(clips, self.edit_mode.currentData(), self.actions["ripple"].isChecked())
        except EditError as error:
            return self.notice(str(error))
        self.select_placed(placed)

    def select_placed(self, placed):
        if placed:
            self.timeline.marked = set(placed)
            self.timeline.select(placed[-1], keep=True)
            self.edited()

    def edited(self):
        self.stop()
        self.dirty = True
        self.update_title()
        self.timeline.update_extents()
        self.inspector.refresh()
        self.request_frame()
        self.autosave_timer.start()

    def update_title(self):
        label = self.project_path.name if self.project_path else "Видеомонтаж"
        self.setWindowTitle(label + (" *" if self.dirty else ""))

    def attempt(self, command, *args):
        try:
            return command(*args)
        except (EditError, TypeError, ValueError, ZeroDivisionError) as error:
            self.notice(str(error))
            return None

    def change_effect(self, name, value):
        if self.attempt(self.project.change_effect, self.timeline.selected, name, value,
                        self.timeline.marked, self.timeline.cursor):
            self.edited()

    def split(self):
        if self.timeline.selected is None:
            return
        try:
            selected = self.project.split(self.timeline.cursor, self.timeline.selected)
        except EditError as error:
            return self.notice(str(error))
        self.timeline.select(selected)
        self.edited()

    def trim(self, left):
        if self.attempt(self.project.trim_at_cursor, left, self.timeline.cursor, self.timeline.marked,
                        self.actions["ripple"].isChecked()):
            self.edited()

    def remove_clips(self):
        if self.attempt(self.project.remove, self.timeline.marked, self.actions["ripple"].isChecked()):
            self.timeline.select()
            self.edited()

    def history(self, redo):
        if (self.project.redo if redo else self.project.undo)():
            self.timeline.select()
            self.edited()

    def copy(self):
        self.clipboard = [self.project.clips[i] for i in sorted(self.timeline.marked)]

    def paste(self):
        if self.clipboard and all(clip.title or clip.path in self.project.media for clip in self.clipboard):
            clips = self.project.copied_at(self.clipboard, self.timeline.cursor)
            self.select_placed(self.attempt(self.project.place_clips, clips, self.edit_mode.currentData(),
                                            self.actions["ripple"].isChecked()))

    def duplicate(self):
        clips = [self.project.clips[i] for i in sorted(self.timeline.marked)]
        if clips:
            copies = self.project.copied_at(clips, max(clip.end for clip in clips))
            self.select_placed(self.attempt(self.project.place_clips, copies))

    def detach_audio(self):
        if self.timeline.selected is not None:
            try:
                placed = self.project.detach_audio(self.timeline.selected)
            except EditError as error:
                return self.notice(str(error))
            if placed:
                self.select_placed(placed)
            else:
                self.edited()

    def ungroup(self):
        if self.attempt(self.project.ungroup, self.timeline.selected):
            self.edited()

    def close_gap(self):
        left = self.attempt(self.project.close_gap, self.timeline.cursor)
        if left is not None:
            self.seek(left)
            self.edited()

    def set_key(self, remove):
        if self.timeline.selected is not None and self.attempt(
                self.project.set_key, self.timeline.selected, self.timeline.cursor, remove):
            self.edited()

    def add_title(self):
        index = self.project.add_title(self.timeline.cursor, default_title_font())
        self.timeline.select(index)
        self.edited()

    def import_srt(self):
        path, _ = QFileDialog.getOpenFileName(self, "Импорт субтитров", "", "Субтитры (*.srt)")
        if path:
            try:
                raw = Path(path).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as error:
                return self.notice(str(error))
            height = int(self.size.currentText().split("x")[1])
            self.select_placed(self.attempt(self.project.add_subtitles, raw, height, default_title_font()))

    def add_track(self, kind):
        self.project.add_track(kind)
        self.edited()

    def delete_track(self, track):
        try:
            members = self.project.deletable_track(track)
            if members and QMessageBox.question(self, "Дорожка", "Удалить дорожку и её клипы?") != QMessageBox.StandardButton.Yes:
                return
            self.project.delete_track(track)
        except EditError as error:
            return self.notice(str(error))
        self.timeline.select()
        self.edited()

    def toggle_snap(self):
        self.timeline.snap = self.actions["snap"].isChecked()

    def toggle_marker(self):
        self.project.toggle_marker(self.timeline.cursor, self.timeline.fps)
        self.edited()

    def set_point(self, which):
        self.project.set_edit_point(which, self.timeline.cursor)
        self.edited()

    def clear_range(self):
        self.project.clear_edit_points()
        self.edited()

    def format_changed(self):
        self.timeline.fps = int(self.fps.currentText())
        self.edited()

    def cursor_changed(self, value):
        self.time_label.setText(f"{int(value)//60}:{value%60:06.3f}")
        if self.direction != 1:
            self.request_frame()

    def show_still(self, image):
        if self.direction != 1:
            self.monitor.set_frame(image)

    def request_frame(self):
        self.frames.request(self.project.output_clips(self.actions["crossfade"].isChecked()),
                            self.timeline.cursor, self.size.currentText(), self.timeline.fps)

    def seek(self, time):
        self.stop()
        self.timeline.set_cursor(max(0, min(time, self.project.duration())))

    def step(self, direction, seconds=False):
        self.seek(self.timeline.cursor + direction*(1 if seconds else 1/self.timeline.fps))

    def toggle_play(self):
        self.stop() if self.direction else self.play(1)

    def play(self, direction):
        duration = self.project.duration()
        if not duration:
            return
        self.stop()
        if direction > 0 and self.timeline.cursor >= duration:
            self.timeline.set_cursor(0)
        elif direction < 0 and self.timeline.cursor <= 0:
            self.timeline.set_cursor(max(0, duration - 1/self.timeline.fps))
        self.direction = direction
        self.play_origin = self.timeline.cursor
        if direction == 1:
            if not locate_ffmpeg(self):
                self.direction = 0
                return self.notice("FFmpeg не найден.")
            self.playback_token += 1
            clips = self.project.output_clips(self.actions["crossfade"].isChecked())
            self.playback = PlaybackWorker(self.playback_token, clips, self.play_origin, duration,
                                           self.size.currentText(), self.timeline.fps)
            self.playback.s.frame.connect(self.stream_frame, Qt.ConnectionType.QueuedConnection)
            self.playback.s.finished.connect(self.stream_finished, Qt.ConnectionType.QueuedConnection)
            self.playback.s.warning.connect(self.notice, Qt.ConnectionType.QueuedConnection)
            QThreadPool.globalInstance().start(self.playback)
        else:
            self.clock.start()
            self.play_timer.start()
        self.actions["preview"].setIcon(QIcon(QPixmap.fromImage(ImageQt(toolbar_icon("pause", COLORS["icon"])))))

    def stream_frame(self, token, cursor, image):
        if self.direction == 1 and token == self.playback_token:
            self.timeline.set_cursor(cursor)
            self.monitor.set_frame(image)

    def stream_finished(self, token, error):
        if token == self.playback_token and self.direction == 1:
            self.playback = None
            self.stop()
            if error:
                self.notice(error)

    def play_tick(self):
        duration = self.project.duration()
        cursor = self.play_origin + self.clock.elapsed() / 1000 * self.direction
        if cursor <= 0 or cursor >= duration:
            self.stop()
            cursor = min(max(cursor, 0), max(0, duration - 1/self.timeline.fps))
        self.timeline.set_cursor(cursor)

    def stop(self):
        if self.playback is not None:
            worker = self.playback
            self.playback = None
            worker.stop()
        if self.direction:
            self.direction = 0
            self.play_timer.stop()
            self.actions["preview"].setIcon(QIcon(QPixmap.fromImage(ImageQt(toolbar_icon("play", COLORS["icon"])))))

    def export_dialog(self):
        if not self.project.clips or self.export_control.worker is not None:
            return self.notice("Добавьте клипы на таймлайн или дождитесь экспорта.")
        if not locate_ffmpeg(self):
            return self.notice("FFmpeg не найден.")
        dialog = ExportDialog(self.project, self.size.currentText(), self.fps.currentText(),
                              SETTINGS.get("montage_export", {}), self)
        if not dialog.exec():
            return
        options = dialog.options
        extension = "." + options["format"].lower()
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт", "Монтаж" + extension,
                                              f"{options['format']} (*{extension})")
        if path:
            destination = Path(path)
            if not destination.suffix:
                destination = destination.with_suffix(extension)
            elif destination.suffix.lower() != extension:
                return self.notice(f"Для выбранного формата укажите расширение {extension}.")
            sources = [Path(p).resolve() for p in self.project.media]
            if self.project_path:
                sources.append(self.project_path.resolve())
            if destination.resolve() in sources:
                return self.notice("Выберите имя, отличное от исходного файла или проекта.")
            self.start_export(destination, options)

    def start_export(self, destination, options):
        saved = SETTINGS.get("montage_export", {}).copy()
        saved.update({key: value for key, value in options.items() if key not in ("in", "out", "profile")
                      and (options["format"] == "MP4" or key not in ("size", "fps"))})
        SETTINGS["montage_export"] = saved
        save_settings()
        clips = tuple(self.project.output_clips(self.actions["crossfade"].isChecked()))
        work = partial(export_file, clips=clips, options=options.copy())
        self.export_destination_to_reveal = destination.absolute() if options.get("reveal_file") else None
        self.actions["export"].setEnabled(False)
        self.export_control.start([destination], work, "Экспорт…", self.export_status)

    def export_status(self, row, message):
        self.notice(message)

    def reveal_export(self):
        destination = self.export_destination_to_reveal
        if destination is not None:
            try:
                reveal_output(destination)
            except OSError as exc:
                self.notice(f"Файл экспортирован. Не удалось открыть папку: {exc}")

    def export_finished(self):
        self.export_destination_to_reveal = None
        self.actions["export"].setEnabled(True)
        if self.closing_after_export:
            self.close()

    def can_replace(self):
        if self.importing or self.collecting:
            self.notice("Дождитесь завершения операции с файлами.")
            return False
        if not self.dirty:
            return True
        result = QMessageBox.question(self, "Видеомонтаж", "Сохранить изменения проекта?",
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                      QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        if result == QMessageBox.StandardButton.Save:
            return self.save_project()
        return result == QMessageBox.StandardButton.Discard

    def save_project(self):
        return self.save_to(self.project_path) if self.project_path else self.save_project_as()

    def save_project_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить проект", "Проект.json", "Проект монтажа (*.json)")
        if not path:
            return False
        path = Path(path)
        return self.save_to(path if path.suffix else path.with_suffix(".json"))

    def save_to(self, path):
        path = Path(path)
        try:
            write_project(path, self.project, self.size.currentText(), self.fps.currentText(),
                          self.timeline.cursor, crossfade=self.actions["crossfade"].isChecked())
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Сохранение проекта", str(error))
            return False
        self.project_path = path
        self.remember_project(path)
        self.dirty = False
        self.clear_autosave()
        self.update_title()
        self.notice(f"Сохранено · {path.name}")
        return True

    def new_project(self):
        if self.can_replace():
            self.clear_autosave()
            self.set_project(Project(), None, "1280x720", "30", 0, False, False)

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Открыть проект", "", "Проект монтажа (*.json)")
        if path and self.can_replace():
            self.load_from(Path(path))

    def remember_project(self, path):
        recent = SETTINGS.get("montage_recent", [])
        path = str(path.resolve())
        SETTINGS["montage_recent"] = [path, *(item for item in recent if item != path)][:9]
        save_settings()

    def refresh_recent_menu(self):
        self.recent_menu.clear()
        for path in SETTINGS.get("montage_recent", []):
            self.recent_menu.addAction(str(path), lambda checked=False, name=path: self.open_recent(name))
        if self.recent_menu.isEmpty():
            self.recent_menu.addAction("Нет недавних проектов").setEnabled(False)

    def open_recent(self, path):
        if self.can_replace():
            self.load_from(Path(path))

    def collect(self):
        if self.collecting:
            return
        directory = QFileDialog.getExistingDirectory(self, "Куда собрать проект")
        if not directory:
            return
        data = self.project.to_data()
        data.update(size=self.size.currentText(), fps=self.fps.currentText(), cursor=self.timeline.cursor)
        data["montage"]["crossfade"] = self.actions["crossfade"].isChecked()
        self.collecting = True
        self.notice("Собираю проект…")
        Task(partial(collect_project, directory, data),
             lambda path: self.collect_finished(f"Копия проекта · {path}"), self.collect_finished).start()

    def collect_finished(self, message):
        self.collecting = False
        self.notice(message)

    def load_from(self, path, recovery=False):
        try:
            project, size, fps, cursor, data = read_project(path)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            QMessageBox.warning(self, "Открытие проекта", str(error))
            return False
        if not recovery:
            self.clear_autosave()
        original = data.get("project_path") if recovery else path
        self.set_project(project, Path(original) if original else None, size, fps, cursor,
                         bool(data.get("montage", {}).get("crossfade")), recovery)
        self.owns_autosave = recovery
        if not recovery:
            self.remember_project(path)
        return True

    def set_project(self, project, path, size, fps, cursor, crossfade, dirty):
        self.stop()
        self.project = self.timeline.project = project
        self.project_path = path
        self.timeline.drag = None
        self.timeline.scrubbing = False
        self.timeline.snap_at = None
        self.clipboard.clear()
        self.source_ranges.clear()
        with QSignalBlocker(self.size), QSignalBlocker(self.fps):
            for combo, value in ((self.size, size), (self.fps, fps)):
                if combo.findText(value) < 0:
                    combo.addItem(value)
                combo.setCurrentText(value)
        self.actions["crossfade"].setChecked(crossfade)
        self.timeline.fps = int(fps)
        self.timeline.select()
        self.timeline.set_cursor(cursor)
        self.refresh_media()
        self.dirty = dirty
        self.update_title()

    def autosave(self):
        if not self.dirty:
            return
        try:
            write_project(self.autosave_path, self.project, self.size.currentText(), self.fps.currentText(),
                          self.timeline.cursor, crossfade=self.actions["crossfade"].isChecked(),
                          autosave=True, project_path=self.project_path)
            self.owns_autosave = True
        except (OSError, ValueError) as error:
            self.notice(f"Автосохранение: {error}")

    def clear_autosave(self):
        self.autosave_timer.stop()
        if self.owns_autosave:
            try:
                self.autosave_path.unlink(missing_ok=True)
                self.owns_autosave = False
            except OSError as error:
                self.notice(f"Автосохранение: {error}")

    def offer_recovery(self):
        if self.autosave_path.is_file() and not self.dirty:
            if QMessageBox.question(self, "Восстановление проекта",
                                    "Открыть последнее автосохранение?") == QMessageBox.StandardButton.Yes:
                self.load_from(self.autosave_path, recovery=True)

    def closeEvent(self, event):
        if not self.closing_after_export and not self.can_replace():
            event.ignore()
            return
        if self.export_control.worker is not None:
            self.closing_after_export = True
            self.export_control.cancel()
            event.ignore()
            return
        self.closing_after_export = False
        self.stop()
        self.frames.close()
        self.clear_autosave()
        save_geometry(self, "qt_montage_geometry")
        super().closeEvent(event)
