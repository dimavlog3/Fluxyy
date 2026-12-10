"""Редактор изображений в стиле Paint.NET: холст с масштабом, инструменты, выделение, журнал, коррекция."""

from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QGuiApplication, QImage, QKeySequence, QPainter, QTransform
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFontComboBox, QFrame, QGridLayout,
    QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from core import image_edit
from core.image_edit import Adjustments, adjust, open_image, save_image
from core.images import IMG_FORMATS, IMG_IN, Image, ImageOps
from ui_qt.conversion_controls import FormatButtons, QualitySlider
from ui_qt.editor_canvas import ZOOM_STEPS, EditorCanvas
from ui_qt.editor_dialogs import CanvasSizeDialog, NewImageDialog, ParamDialog, ResizeDialog
from ui_qt.editor_document import (
    FILL_MODES, FORMAT, Document, new_image, pil_from_qimage, qimage_from_pil, with_alpha,
)
from ui_qt.editor_widgets import ColorSwatches, PaletteGrid, ToolOptions, tool_icon
from ui_qt.jobs import Task

EXPORT_FORMATS = {label: IMG_FORMATS[key] for label, key in
                  (("PNG", "PNG"), ("JPEG", "JPG"), ("WebP", "WEBP"))}
SUFFIX_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
ADJUSTMENTS = (
    ("brightness", "Яркость"), ("contrast", "Контраст"), ("saturation", "Насыщенность"),
    ("sharpness", "Резкость"), ("blur", "Размытие"),
)

# id, название, клавиша, подсказка в строке состояния
TOOLS = (
    ("select_rect", "Выделение прямоугольником", "S",
     "Тяните мышью. Ctrl — добавить к выделению, Alt — вычесть, Shift — квадрат. Щелчок снимает выделение."),
    ("select_ellipse", "Выделение эллипсом", "S",
     "Тяните мышью. Ctrl — добавить, Alt — вычесть, Shift — круг."),
    ("move", "Перемещение выделенного", "M",
     "Тяните выделенную область. Правая кнопка — переместить только рамку. Стрелки сдвигают на 1 пиксель."),
    ("pan", "Рука", "H", "Тяните, чтобы прокручивать. Работает и колёсиком мыши или пробелом."),
    ("zoom", "Масштаб", "Z", "Левая кнопка — приблизить, правая — отдалить. Ctrl + колесо — масштаб в любом режиме."),
    ("picker", "Пипетка", "K", "Левая кнопка — основной цвет, правая — дополнительный."),
    ("pencil", "Карандаш", "P", "Рисует линию в 1 пиксель. Левая кнопка — основной цвет, правая — дополнительный."),
    ("brush", "Кисть", "B", "Левая кнопка — основной цвет, правая — дополнительный."),
    ("eraser", "Ластик", "E", "Стирает до прозрачности."),
    ("fill", "Заливка", "F", "Щёлкните по области. Допуск задаёт, насколько близкие цвета считать одной областью."),
    ("line", "Линия", "L", "Тяните мышью. Shift — угол кратный 45°."),
    ("rect", "Прямоугольник", "R", "Тяните мышью. Shift — квадрат."),
    ("ellipse", "Эллипс", "O", "Тяните мышью. Shift — круг."),
    ("text", "Текст", "T", "Щёлкните в месте, где должен начинаться текст."),
)
TOOL_INFO = {tool: (label, key, hint) for tool, label, key, hint in TOOLS}

# какие параметры показывать на панели параметров инструмента
TOOL_OPTIONS = {
    "pencil": ("opacity",),
    "brush": ("width", "opacity", "antialias"),
    "eraser": ("width", "opacity"),
    "fill": ("tolerance", "opacity"),
    "line": ("width", "opacity", "antialias"),
    "rect": ("width", "fill", "opacity", "antialias"),
    "ellipse": ("width", "fill", "opacity", "antialias"),
    "text": ("font", "opacity", "antialias"),
}


class ImageEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.doc = None
        self.path = None
        self.save_path = None
        self.busy = False
        self.adj = Adjustments()
        self.adjust_cache = None
        self.options = ToolOptions()
        self.tool = "brush"
        self.setAcceptDrops(True)
        self.preview_timer = QTimer(self, singleShot=True, interval=35)
        self.preview_timer.timeout.connect(self.refresh_preview)

        self.canvas = EditorCanvas(self.options)
        self.canvas.prepare = self.prepare
        self.canvas.open_requested.connect(self.choose_image)
        self.canvas.color_picked.connect(self.on_color_picked)
        self.canvas.text_requested.connect(self.place_text)
        self.canvas.cursor_moved.connect(self.show_cursor)
        self.canvas.zoom_changed.connect(self.on_zoom_changed)

        self.make_actions()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.build_command_bar())
        layout.addWidget(self.build_options_bar())
        workspace = QHBoxLayout()
        workspace.setSpacing(6)
        workspace.addWidget(self.build_tool_rail())
        workspace.addWidget(self.canvas, 1)
        workspace.addWidget(self.build_side_panel())
        layout.addLayout(workspace, 1)
        layout.addWidget(self.build_bottom_bar())

        self.options.colors_changed.connect(self.on_colors_changed)
        self.set_tool("brush")
        self.set_document(None, None)

    # ================================================================ действия
    def act(self, text, shortcut, slot, *extra):
        action = QAction(text, self)
        keys = [QKeySequence(shortcut)] if isinstance(shortcut, str) and shortcut else []
        keys += [QKeySequence(item) for item in extra]
        if keys:
            action.setShortcuts(keys)
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        action.triggered.connect(lambda _checked=False: slot())
        self.addAction(action)
        return action

    def make_actions(self):
        a = self.act
        self.a_new = a("Новое изображение…", "Ctrl+N", self.new_document)
        self.a_open = a("Открыть…", "Ctrl+O", self.choose_image)
        self.a_save = a("Сохранить", "Ctrl+S", self.save)
        self.a_save_as = a("Сохранить как…", "Ctrl+Shift+S", self.choose_destination)
        self.a_undo = a("Отменить", "Ctrl+Z", self.undo)
        self.a_redo = a("Повторить", "Ctrl+Y", self.redo, "Ctrl+Shift+Z")
        self.a_cut = a("Вырезать", "Ctrl+X", self.cut)
        self.a_copy = a("Копировать", "Ctrl+C", self.copy)
        self.a_paste = a("Вставить", "Ctrl+V", self.paste)
        self.a_paste_new = a("Вставить как новое изображение", "Ctrl+Alt+V", self.paste_as_new)
        self.a_delete = a("Удалить выделенное", "Delete", self.delete_selection)
        self.a_fill = a("Залить выделение основным цветом", "Backspace", self.fill_selection)
        self.a_select_all = a("Выделить всё", "Ctrl+A", self.select_all)
        self.a_deselect = a("Снять выделение", "Ctrl+D", self.deselect)
        self.a_invert = a("Инвертировать выделение", "Ctrl+I", self.invert_selection)
        self.a_crop = a("Обрезать по выделению", "Ctrl+Shift+X", self.crop)
        self.a_resize = a("Размер изображения…", "Ctrl+R", self.resize_image)
        self.a_canvas = a("Размер холста…", "Ctrl+Shift+R", self.resize_canvas)
        self.a_rot_left = a("Повернуть влево на 90°", "Ctrl+Shift+Left", partial(self.rotate, -1))
        self.a_rot_right = a("Повернуть вправо на 90°", "Ctrl+Shift+Right", partial(self.rotate, 1))
        self.a_rot_180 = a("Повернуть на 180°", "", partial(self.rotate, 2))
        self.a_flip_h = a("Отразить по горизонтали", "", partial(self.flip, True))
        self.a_flip_v = a("Отразить по вертикали", "", partial(self.flip, False))
        self.effects = (
            a("Негатив", "Ctrl+Shift+I", partial(self.run_effect, "Негатив", image_edit.negative)),
            a("Чёрно-белое", "Ctrl+Shift+G", partial(self.run_effect, "Чёрно-белое", image_edit.grayscale)),
            a("Сепия", "", partial(self.run_effect, "Сепия", image_edit.sepia)),
            a("Автоуровни", "Ctrl+Shift+L", partial(self.run_effect, "Автоуровни", image_edit.auto_levels)),
            None,
            a("Размытие…", "", self.effect_blur),
            a("Резкость", "", partial(self.run_effect, "Резкость", image_edit.sharpen)),
            a("Контуры", "", partial(self.run_effect, "Контуры", image_edit.edges)),
            a("Рельеф", "", partial(self.run_effect, "Рельеф", image_edit.emboss)),
            a("Пикселизация…", "", self.effect_pixelate),
        )
        self.a_zoom_in = a("Приблизить", "Ctrl+=", self.canvas_zoom_in, "Ctrl++")
        self.a_zoom_out = a("Отдалить", "Ctrl+-", self.canvas_zoom_out)
        self.a_fit = a("По размеру окна", "Ctrl+B", self.canvas_fit, "Ctrl+0")
        self.a_actual = a("Реальный размер (100 %)", "Ctrl+1", partial(self.canvas_zoom, 1.0))
        self.a_grid = a("Сетка пикселей", "Ctrl+G", self.toggle_grid)
        self.a_grid.setCheckable(True)
        self.a_swap = a("Поменять цвета местами", "X", self.options.swap_colors)
        self.a_select_toggle = a("Выделение", "S", self.cycle_selection_tool)
        for tool, _label, key, _hint in TOOLS:
            if key != "S":
                self.act(TOOL_INFO[tool][0], key, partial(self.set_tool, tool))

        self.needs_doc = (self.a_save, self.a_save_as, self.a_copy, self.a_select_all, self.a_resize,
                          self.a_canvas, self.a_rot_left, self.a_rot_right, self.a_rot_180, self.a_flip_h,
                          self.a_flip_v, self.a_zoom_in, self.a_zoom_out, self.a_fit, self.a_actual,
                          self.a_grid, *[e for e in self.effects if e is not None])
        self.needs_selection = (self.a_cut, self.a_delete, self.a_fill, self.a_deselect, self.a_invert, self.a_crop)

    def menu_button(self, title, actions):
        button = QPushButton(f"{title} ▾")
        menu = QMenu(button)
        for action in actions:
            menu.addSeparator() if action is None else menu.addAction(action)
        button.setMenu(menu)
        return button

    # ================================================================ интерфейс
    def build_command_bar(self):
        bar = QFrame(objectName="imageEditorPanel")
        row = QHBoxLayout(bar)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(6)
        self.new_button = QPushButton("Новое")
        self.new_button.setToolTip("Новое изображение (Ctrl+N)")
        self.new_button.clicked.connect(self.a_new.trigger)
        self.open_button = QPushButton("Открыть…")
        self.open_button.setToolTip("Открыть изображение (Ctrl+O)")
        self.open_button.clicked.connect(self.a_open.trigger)
        self.undo_button = QPushButton("Отменить")
        self.undo_button.setToolTip("Отменить (Ctrl+Z)")
        self.undo_button.clicked.connect(self.a_undo.trigger)
        self.redo_button = QPushButton("Повторить")
        self.redo_button.setToolTip("Повторить (Ctrl+Y)")
        self.redo_button.clicked.connect(self.a_redo.trigger)
        for widget in (self.new_button, self.open_button, self.undo_button, self.redo_button):
            row.addWidget(widget)
        row.addSpacing(10)
        self.menu_buttons = [
            self.menu_button("Правка", (self.a_cut, self.a_copy, self.a_paste, self.a_paste_new, None,
                                        self.a_delete, self.a_fill, None, self.a_select_all,
                                        self.a_deselect, self.a_invert)),
            self.menu_button("Изображение", (self.a_crop, None, self.a_resize, self.a_canvas, None,
                                             self.a_rot_left, self.a_rot_right, self.a_rot_180, None,
                                             self.a_flip_h, self.a_flip_v)),
            self.menu_button("Эффекты", self.effects),
            self.menu_button("Вид", (self.a_zoom_in, self.a_zoom_out, self.a_fit, self.a_actual, None, self.a_grid)),
        ]
        for button in self.menu_buttons:
            row.addWidget(button)
        row.addStretch()
        self.reset_button = QPushButton("Сбросить")
        self.reset_button.setToolTip("Вернуть изображение к исходному виду (можно повторить)")
        self.reset_button.clicked.connect(self.reset)
        self.save_button = QPushButton("Сохранить")
        self.save_button.setToolTip("Сохранить (Ctrl+S)")
        self.save_button.clicked.connect(self.a_save.trigger)
        self.save_as_button = QPushButton("Сохранить как…")
        self.save_as_button.setProperty("accent", True)
        self.save_as_button.setToolTip("Сохранить как… (Ctrl+Shift+S)")
        self.save_as_button.clicked.connect(self.a_save_as.trigger)
        for widget in (self.reset_button, self.save_button, self.save_as_button):
            row.addWidget(widget)
        return bar

    def build_options_bar(self):
        bar = QFrame(objectName="imageEditorPanel")
        bar.setMinimumHeight(40)
        row = QHBoxLayout(bar)
        row.setContentsMargins(10, 4, 10, 4)
        row.setSpacing(12)
        self.tool_icon_label = QLabel()
        self.tool_name_label = QLabel(objectName="imageEditorSection")
        row.addWidget(self.tool_icon_label)
        row.addWidget(self.tool_name_label)
        self.option_groups = {}

        def group(key, label, *widgets):
            holder = QWidget()
            inner = QHBoxLayout(holder)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.setSpacing(6)
            if label:
                inner.addWidget(QLabel(label))
            for widget in widgets:
                inner.addWidget(widget)
            row.addWidget(holder)
            self.option_groups[key] = holder

        def slider(low, high, value, suffix, setter):
            control = QSlider(Qt.Orientation.Horizontal)
            control.setRange(low, high)
            control.setValue(value)
            control.setFixedWidth(120)
            readout = QLabel(f"{value}{suffix}")
            readout.setMinimumWidth(50)

            def changed(amount):
                readout.setText(f"{amount}{suffix}")
                setter(amount)
            control.valueChanged.connect(changed)
            return control, readout

        self.width_slider, width_readout = slider(1, 200, self.options.width, " px",
                                                  lambda v: setattr(self.options, "width", v) or self.canvas.update_cursor())
        group("width", "Ширина:", self.width_slider, width_readout)
        self.opacity_slider, opacity_readout = slider(
            1, 100, round(self.options.opacity * 100), " %", lambda v: setattr(self.options, "opacity", v / 100))
        group("opacity", "Непрозрачность:", self.opacity_slider, opacity_readout)
        self.tolerance_slider, tolerance_readout = slider(
            0, 100, self.options.tolerance, " %", lambda v: setattr(self.options, "tolerance", v))
        group("tolerance", "Допуск:", self.tolerance_slider, tolerance_readout)
        self.fill_combo = QComboBox()
        for key, label in FILL_MODES:
            self.fill_combo.addItem(label, key)
        self.fill_combo.currentIndexChanged.connect(
            lambda _: setattr(self.options, "fill_mode", self.fill_combo.currentData()))
        group("fill", "Фигура:", self.fill_combo)
        self.antialias_box = QCheckBox("Сглаживание")
        self.antialias_box.setChecked(self.options.antialias)
        self.antialias_box.toggled.connect(lambda checked: setattr(self.options, "antialias", checked))
        group("antialias", "", self.antialias_box)

        self.font_box = QFontComboBox()
        self.font_box.setCurrentFont(QFont(self.options.font_family))
        self.font_box.setFixedWidth(170)
        self.font_box.currentFontChanged.connect(lambda font: setattr(self.options, "font_family", font.family()))
        self.font_size = QSpinBox()
        self.font_size.setRange(6, 500)
        self.font_size.setSuffix(" px")
        self.font_size.setValue(self.options.font_size)
        self.font_size.setFixedWidth(72)
        self.font_size.valueChanged.connect(lambda value: setattr(self.options, "font_size", value))
        bold = QPushButton("Ж", checkable=True, objectName="imageEditorTool")
        bold.setToolTip("Полужирный")
        bold.toggled.connect(lambda checked: setattr(self.options, "bold", checked))
        italic = QPushButton("К", checkable=True, objectName="imageEditorTool")
        italic.setToolTip("Курсив")
        italic.toggled.connect(lambda checked: setattr(self.options, "italic", checked))
        for button in (bold, italic):
            button.setFixedSize(28, 28)
        group("font", "Шрифт:", self.font_box, self.font_size, bold, italic)

        row.addStretch()
        self.crop_button = QPushButton("Обрезать по выделению")
        self.crop_button.setToolTip("Обрезать по выделению (Ctrl+Shift+X)")
        self.crop_button.clicked.connect(self.a_crop.trigger)
        row.addWidget(self.crop_button)
        return bar

    def build_tool_rail(self):
        rail = QFrame(objectName="imageEditorPanel")
        self.tools = rail
        grid = QGridLayout(rail)
        grid.setContentsMargins(5, 6, 5, 6)
        grid.setSpacing(4)
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tool_buttons = {}
        for index, (tool, label, key, _hint) in enumerate(TOOLS):
            button = QPushButton(objectName="imageEditorTool", checkable=True)
            button.setIcon(tool_icon(tool))
            button.setIconSize(QSize(22, 22))
            button.setFixedSize(34, 34)
            button.setAccessibleName(label)
            button.setToolTip(f"{label} ({key})")
            button.clicked.connect(partial(self.set_tool, tool))
            self.tool_group.addButton(button)
            self.tool_buttons[tool] = button
            grid.addWidget(button, index // 2, index % 2)
        grid.setRowStretch(len(TOOLS) // 2 + 1, 1)
        rail.setFixedWidth(84)
        return rail

    def build_side_panel(self):
        self.controls = QWidget(objectName="imageEditorControls")
        side = QVBoxLayout(self.controls)
        side.setContentsMargins(10, 10, 10, 10)
        side.setSpacing(6)
        side.addWidget(QLabel("Журнал", objectName="imageEditorSection"))
        self.history = QListWidget(objectName="imageEditorHistory")
        self.history.setAccessibleName("Журнал правок")
        self.history.setToolTip("Щёлкните по записи, чтобы вернуться к этому шагу")
        self.history.setFixedHeight(190)
        self.history.clicked.connect(lambda index: self.jump_history(index.row()))
        side.addWidget(self.history)

        side.addWidget(QLabel("Коррекция", objectName="imageEditorSection"))
        self.sliders, self.readouts = {}, {}
        for key, label in ADJUSTMENTS:
            title = QLabel(label)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setAccessibleName(label)
            slider.setRange(0, 20 if key == "blur" else 200)
            slider.setValue(0 if key == "blur" else 100)
            slider.valueChanged.connect(partial(self.on_adjust, key))
            readout = QLabel("0 px" if key == "blur" else "100 %")
            readout.setMinimumWidth(44)
            readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            top = QHBoxLayout()
            top.addWidget(title, 1)
            top.addWidget(readout)
            side.addLayout(top)
            side.addWidget(slider)
            self.sliders[key], self.readouts[key] = slider, readout
        buttons = QHBoxLayout()
        self.apply_adjust_button = QPushButton("Применить")
        self.apply_adjust_button.setProperty("accent", True)
        self.apply_adjust_button.clicked.connect(self.commit_adjustments)
        self.zero_adjust_button = QPushButton("Обнулить")
        self.zero_adjust_button.clicked.connect(self.reset_sliders)
        buttons.addWidget(self.apply_adjust_button)
        buttons.addWidget(self.zero_adjust_button)
        side.addLayout(buttons)

        side.addWidget(QLabel("Сохранение", objectName="imageEditorSection"))
        self.formats = FormatButtons(EXPORT_FORMATS)
        side.addWidget(self.formats)
        self.quality = QualitySlider()
        self.quality.setValue(90)
        self.quality.setDisabled(True)
        self.formats.currentTextChanged.connect(lambda label: self.quality.setEnabled(label != "PNG"))
        side.addWidget(self.quality)
        side.addStretch()
        scroll = QScrollArea(objectName="imageEditorScroll")
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.controls)
        scroll.setFixedWidth(264)
        self.side_scroll = scroll
        return scroll

    def build_bottom_bar(self):
        bar = QFrame(objectName="imageEditorPanel")
        row = QHBoxLayout(bar)
        row.setContentsMargins(8, 5, 10, 5)
        row.setSpacing(10)
        row.addWidget(ColorSwatches(self.options))
        row.addWidget(PaletteGrid(self.options))
        row.addSpacing(8)
        self.status = QLabel(objectName="imageSecondary")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.status, 1)
        self.selection_label = QLabel(objectName="imageSecondary")
        self.size_label = QLabel(objectName="imageSecondary")
        self.cursor_label = QLabel(objectName="imageSecondary")
        for label, width in ((self.selection_label, 120), (self.size_label, 110), (self.cursor_label, 92)):
            label.setMinimumWidth(width)
            row.addWidget(label)
        zoom_out = QPushButton("−", objectName="imageEditorTool")
        zoom_out.setFixedSize(28, 28)
        zoom_out.setToolTip("Отдалить (Ctrl+−)")
        zoom_out.clicked.connect(self.a_zoom_out.trigger)
        zoom_in = QPushButton("+", objectName="imageEditorTool")
        zoom_in.setFixedSize(28, 28)
        zoom_in.setToolTip("Приблизить (Ctrl++)")
        zoom_in.clicked.connect(self.a_zoom_in.trigger)
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(0, len(ZOOM_STEPS) - 1)
        self.zoom_slider.setFixedWidth(120)
        self.zoom_slider.valueChanged.connect(lambda index: self.canvas_zoom(ZOOM_STEPS[index]))
        self.zoom_button = QPushButton("100 %")
        self.zoom_button.setFixedWidth(74)
        menu = QMenu(self.zoom_button)
        menu.addAction(self.a_fit)
        for percent in (25, 50, 100, 200, 400, 800, 1600):
            menu.addAction(f"{percent} %", partial(self.canvas_zoom, percent / 100))
        self.zoom_button.setMenu(menu)
        for widget in (zoom_out, self.zoom_slider, zoom_in, self.zoom_button):
            row.addWidget(widget)
        self.bottom_bar = bar
        return bar

    # ================================================================ состояние
    @property
    def state(self):
        return (self.doc.uid if self.doc is not None else None, self.adj)

    @property
    def saved_state(self):
        return (self.doc.saved_uid if self.doc is not None else None, Adjustments())

    def ready(self):
        return self.doc is not None and not self.busy

    def set_busy(self, busy):
        self.busy = busy
        self.update_state()

    def update_state(self):
        has = self.ready()
        self.new_button.setEnabled(not self.busy)
        self.open_button.setEnabled(not self.busy)
        for widget in (self.tools, self.controls, self.reset_button, self.save_button, self.save_as_button,
                       *self.menu_buttons, self.crop_button):
            widget.setEnabled(has)
        self.canvas.setEnabled(not self.busy)
        selected = has and self.doc.selection is not None
        for action in self.needs_doc:
            action.setEnabled(has)
        for action in self.needs_selection:
            action.setEnabled(selected)
        self.crop_button.setEnabled(selected)
        self.a_paste.setEnabled(not self.busy)
        self.a_paste_new.setEnabled(not self.busy)
        self.a_new.setEnabled(not self.busy)
        self.a_open.setEnabled(not self.busy)
        pending = not self.adj.neutral
        can_undo = has and (pending or self.doc.can_undo)
        can_redo = has and self.doc.can_redo and not pending
        self.a_undo.setEnabled(can_undo)
        self.a_redo.setEnabled(can_redo)
        self.undo_button.setEnabled(can_undo)
        self.redo_button.setEnabled(can_redo)
        self.apply_adjust_button.setEnabled(has and pending)
        self.zero_adjust_button.setEnabled(has and pending)
        self.reset_button.setEnabled(has and self.doc.index > 0)

    def set_document(self, doc, path):
        if self.doc is not None:
            self.doc.history_changed.disconnect(self.refresh_history)
            self.doc.changed.disconnect(self.on_doc_changed)
        self.doc = doc
        self.path = path
        self.save_path = None
        self.reset_sliders(refresh=False)
        self.canvas.set_document(doc)
        if doc is not None:
            doc.history_changed.connect(self.refresh_history)
            doc.changed.connect(self.on_doc_changed)
            self.canvas.request_fit()
        self.refresh_history()
        self.on_doc_changed()
        self.update_state()

    def on_doc_changed(self):
        doc = self.doc
        if doc is None:
            self.size_label.setText("")
            self.selection_label.setText("")
            self.status.setText("Откройте изображение или создайте новое (Ctrl+N)")
            self.status.setToolTip("")
        else:
            image = doc.image
            self.size_label.setText(f"{image.width()} × {image.height()} px")
            if doc.selection is not None:
                bounds = doc.selection.bounds()
                self.selection_label.setText(f"Выделено: {round(bounds.width())} × {round(bounds.height())}")
            else:
                self.selection_label.setText("")
            self.update_status_text()
        self.update_state()

    def update_status_text(self):
        if self.doc is None:
            return
        name = self.path.name if self.path else "Без имени"
        self.status.setText(f"{name}{' •' if self.doc.modified else ''}  ·  {TOOL_INFO[self.tool][2]}")
        self.status.setToolTip(str(self.path) if self.path else "")

    def refresh_history(self):
        doc = self.doc
        self.history.clear()
        if doc is not None:
            for number, entry in enumerate(doc.entries):
                item = QListWidgetItem(entry.label)
                if number > doc.index:
                    item.setForeground(QColor("#6d7587"))
                self.history.addItem(item)
            self.history.setCurrentRow(doc.index)
            self.history.scrollToItem(self.history.item(doc.index))
        self.update_state()
        self.update_status_text()

    def jump_history(self, row):
        if not self.ready() or self.canvas.dragging:
            return
        self.reset_sliders()
        self.doc.goto(row)

    def show_cursor(self, point):
        self.cursor_label.setText("" if point is None else f"{point.x()}, {point.y()}")

    def on_zoom_changed(self, zoom):
        self.zoom_button.setText(f"{round(zoom * 100)} %")
        index = min(range(len(ZOOM_STEPS)), key=lambda i: abs(ZOOM_STEPS[i] - zoom))
        with QSignalBlocker(self.zoom_slider):
            self.zoom_slider.setValue(index)
        self.canvas.update_cursor()

    def on_colors_changed(self):
        pass

    def on_color_picked(self, color, primary):
        (self.options.set_primary if primary else self.options.set_secondary)(color)

    # ================================================================ инструменты
    def set_tool(self, tool):
        if self.doc is not None and not self.busy:
            self.prepare(keep_float=tool == "move")
        self.tool = tool
        self.canvas.set_tool(tool)
        label, key, hint = TOOL_INFO[tool]
        with QSignalBlocker(self.tool_group):
            self.tool_buttons[tool].setChecked(True)
        self.tool_icon_label.setPixmap(tool_icon(tool).pixmap(20, 20))
        self.tool_name_label.setText(label)
        visible = TOOL_OPTIONS.get(tool, ())
        for key_name, holder in self.option_groups.items():
            holder.setVisible(key_name in visible)
        self.update_status_text()
        if self.doc is not None:
            self.status.setText(f"{label}: {hint}")

    def cycle_selection_tool(self):
        self.set_tool("select_ellipse" if self.tool == "select_rect" else "select_rect")

    def prepare(self, keep_float=False):
        """Фиксирует отложенные действия (коррекцию и плавающий фрагмент) перед правкой."""
        if self.doc is None:
            return
        self.commit_adjustments()
        if not keep_float:
            self.doc.commit_float()

    # ================================================================ файлы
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
        if self.doc is None or not self.doc.modified and self.adj.neutral:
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
        if self.doc is not None and (self.doc.modified or not self.adj.neutral):
            self.set_document(None, None)
        return True

    def new_document(self):
        if self.busy or not self.can_discard():
            return
        dialog = NewImageDialog(self)
        if not dialog.exec():
            return
        width, height, background = dialog.values()
        color = {"white": QColor("white"), "transparent": None,
                 "primary": self.options.primary, "secondary": self.options.secondary}[background]
        self.set_document(Document(new_image(width, height, color), "Новое изображение"), None)

    def choose_image(self):
        if self.busy:
            return
        patterns = " ".join(f"*{extension}" for extension in IMG_IN)
        start = str(self.path.parent) if self.path else ""
        path, _ = QFileDialog.getOpenFileName(self, "Открыть изображение", start, f"Изображения ({patterns})")
        if path:
            self.open_paths([path])

    def open_paths(self, paths):
        if self.busy or not paths or not self.can_discard():
            return
        path = Path(paths[0])
        self.set_busy(True)
        self.status.setText("Открываю изображение…")

        def load():
            return qimage_from_pil(open_image(path))

        def loaded(image):
            self.set_document(Document(image), path)
            self.set_busy(False)

        Task(load, loaded, partial(self.task_failed, "Не удалось открыть изображение")).start()

    def task_failed(self, title, message):
        self.set_busy(False)
        self.status.setText(title)
        QMessageBox.warning(self, title, message)

    def default_save_name(self, extension):
        if self.path:
            return self.path.with_name(f"{self.path.stem}-edited{extension}")
        pictures = Path.home() / "Pictures"
        return (pictures if pictures.is_dir() else Path.home()) / f"Без имени{extension}"

    def save(self):
        if not self.ready():
            return
        if self.save_path is not None and self.save_path.suffix.lower() in SUFFIX_FORMATS:
            self.save_to(self.save_path, SUFFIX_FORMATS[self.save_path.suffix.lower()], self.quality.value())
        else:
            self.choose_destination()

    def choose_destination(self):
        if not self.ready():
            return
        label = self.formats.currentText()
        extension, fmt = EXPORT_FORMATS[label]
        extensions = (extension, ".jpeg") if fmt == "JPEG" else (extension,)
        dialog = QFileDialog(self, "Сохранить изображение")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter(f"{label} ({' '.join('*' + suffix for suffix in extensions)})")
        dialog.setDefaultSuffix(extension.lstrip("."))
        dialog.selectFile(str(self.save_path if self.save_path else self.default_save_name(extension)))
        if not dialog.exec():
            return
        destination = Path(dialog.selectedFiles()[0])
        if destination.suffix.lower() not in extensions:
            QMessageBox.warning(self, "Сохранение", f"Укажите расширение {extension}.")
            return
        self.save_to(destination, fmt, self.quality.value())

    def save_to(self, destination, fmt, quality):
        self.prepare()
        doc = self.doc
        uid = doc.uid
        picture = pil_from_qimage(doc.image)
        self.set_busy(True)
        self.status.setText("Сохраняю изображение…")

        def saved(_):
            doc.mark_saved(uid)
            self.save_path = destination
            self.set_busy(False)
            self.status.setText(f"Сохранено · {destination.name}")
            self.status.setToolTip(str(destination))

        Task(partial(save_image, picture, destination, fmt, quality),
             saved, partial(self.task_failed, "Не удалось сохранить изображение")).start()

    # ================================================================ правка
    def undo(self):
        if not self.ready() or self.canvas.dragging:
            return
        if not self.adj.neutral:
            self.reset_sliders()
            return
        self.doc.commit_float()
        if self.doc.can_undo:
            self.doc.undo()

    def redo(self):
        if self.ready() and not self.canvas.dragging and self.adj.neutral:
            self.doc.redo()

    def reset(self):
        if self.ready() and not self.canvas.dragging:
            self.reset_sliders()
            self.doc.goto(0)

    def select_all(self):
        if self.ready():
            self.prepare()
            self.doc.select_all()

    def deselect(self):
        if self.ready():
            self.prepare()
            self.doc.deselect()

    def invert_selection(self):
        if self.ready():
            self.prepare()
            self.doc.invert_selection()

    def delete_selection(self):
        if not self.ready() or self.doc.selection is None:
            return
        if self.doc.floating is not None:
            self.doc.discard_float("Удалить выделенное")
        else:
            self.prepare()
            self.doc.clear_selection_pixels()

    def fill_selection(self):
        if self.ready() and self.doc.selection is not None:
            self.prepare()
            self.doc.fill_selection(self.options.primary)

    def copy(self):
        if not self.ready():
            return False
        self.prepare(keep_float=True)
        QGuiApplication.clipboard().setImage(self.doc.extract())
        self.status.setText("Скопировано в буфер обмена")
        return True

    def cut(self):
        if self.ready() and self.doc.selection is not None and self.copy():
            self.delete_selection()

    def paste(self):
        if self.busy:
            return
        image = QGuiApplication.clipboard().image()
        if image.isNull():
            self.status.setText("В буфере обмена нет изображения")
            return
        if self.doc is None:
            self.set_document(Document(image.convertToFormat(FORMAT), "Вставка"), None)
            return
        self.prepare()
        self.set_tool("move")
        self.doc.paste_image(image, self.canvas.visible_top_left())
        self.status.setText("Вставлено. Перетащите фрагмент на место; он закрепится при смене инструмента.")

    def paste_as_new(self):
        if self.busy:
            return
        image = QGuiApplication.clipboard().image()
        if image.isNull():
            self.status.setText("В буфере обмена нет изображения")
        elif self.can_discard():
            self.set_document(Document(image.convertToFormat(FORMAT), "Вставка"), None)

    def place_text(self, position, primary):
        text, accepted = QInputDialog.getMultiLineText(self, "Текст", "Введите текст:")
        if not accepted or not text.strip():
            return
        options = self.options
        font = QFont(options.font_family)
        font.setPixelSize(options.font_size)
        font.setBold(options.bold)
        font.setItalic(options.italic)
        color = with_alpha(options.primary if primary else options.secondary, options.opacity)
        origin = QPoint(int(position.x()), int(position.y()))

        def draw(painter):
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, options.antialias)
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(QRectF(origin.x(), origin.y(), 100000, 100000),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextDontClip),
                             text)
        self.doc.paint("Текст", draw, antialias=options.antialias)

    # ================================================================ изображение
    def crop(self):
        if self.ready() and self.doc.selection is not None:
            self.prepare()
            if self.doc.crop_to_selection():
                self.canvas.request_fit()

    def resize_image(self):
        if not self.ready():
            return
        self.prepare()
        image = self.doc.image
        dialog = ResizeDialog(self, image.width(), image.height())
        if dialog.exec():
            width, height = dialog.values()
            if (width, height) != (image.width(), image.height()):
                scaled = image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
                self.doc.replace_image(scaled, "Размер изображения")

    def resize_canvas(self):
        if not self.ready():
            return
        self.prepare()
        image = self.doc.image
        dialog = CanvasSizeDialog(self, image.width(), image.height())
        if not dialog.exec():
            return
        width, height, (column, row), fill = dialog.values()
        if (width, height) == (image.width(), image.height()):
            return
        result = new_image(width, height, self.options.secondary if fill == "secondary" else None)
        painter = QPainter(result)
        painter.drawImage((width - image.width()) * column // 2, (height - image.height()) * row // 2, image)
        painter.end()
        self.doc.replace_image(result, "Размер холста")

    def rotate(self, turns):
        if not self.ready():
            return
        self.prepare()
        image = self.doc.image.transformed(QTransform().rotate(90 * turns))
        label = {-1: "Поворот влево", 1: "Поворот вправо", 2: "Поворот на 180°"}[turns]
        self.doc.replace_image(image, label)
        if turns != 2:
            self.canvas.request_fit()

    def flip(self, horizontal):
        if not self.ready():
            return
        self.prepare()
        self.doc.replace_image(self.doc.image.mirrored(horizontal, not horizontal),
                               "Отражение по горизонтали" if horizontal else "Отражение по вертикали")

    # ================================================================ эффекты
    def run_effect(self, label, function, *args):
        if not self.ready():
            return
        self.prepare()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = qimage_from_pil(function(pil_from_qimage(self.doc.image), *args))
            self.doc.merge_result(result, label)
        finally:
            QApplication.restoreOverrideCursor()

    def effect_blur(self):
        dialog = ParamDialog(self, "Размытие", "Радиус:", 1, 100, 5)
        if self.ready() and dialog.exec():
            self.run_effect("Размытие", image_edit.blur, dialog.value())

    def effect_pixelate(self):
        dialog = ParamDialog(self, "Пикселизация", "Размер ячейки:", 2, 200, 10)
        if self.ready() and dialog.exec():
            self.run_effect("Пикселизация", image_edit.pixelate, dialog.value())

    # ================================================================ коррекция
    def on_adjust(self, key, value):
        self.readouts[key].setText(f"{value} px" if key == "blur" else f"{value} %")
        if self.doc is not None and self.doc.floating is not None:
            self.doc.commit_float()
        self.adj = replace(self.adj, **{key: float(value) if key == "blur" else value / 100})
        self.preview_timer.start()
        self.update_state()

    def reset_sliders(self, refresh=True):
        self.adj = Adjustments()
        for key, slider in self.sliders.items():
            with QSignalBlocker(slider):
                slider.setValue(0 if key == "blur" else 100)
            self.readouts[key].setText("0 px" if key == "blur" else "100 %")
        self.preview_timer.stop()
        self.canvas.set_preview(None)
        if refresh:
            self.update_state()

    def preview_source(self):
        image = self.doc.image
        key = image.cacheKey()
        if self.adjust_cache is None or self.adjust_cache[0] != key:
            picture = pil_from_qimage(image)
            if max(picture.size) > 1500:
                picture = ImageOps.contain(picture, (1500, 1500), Image.Resampling.LANCZOS)
            self.adjust_cache = (key, picture)
        return self.adjust_cache[1]

    def refresh_preview(self):
        if self.doc is None or self.adj.neutral:
            self.canvas.set_preview(None)
            return
        source = self.preview_source()
        ratio = source.width / self.doc.image.width()
        preview = adjust(source, replace(self.adj, blur=self.adj.blur * ratio))
        self.canvas.set_preview(qimage_from_pil(preview))

    def commit_adjustments(self):
        if self.doc is None or self.adj.neutral:
            return
        names = {"brightness": "яркость", "contrast": "контраст", "saturation": "насыщенность",
                 "sharpness": "резкость", "blur": "размытие"}
        default = Adjustments()
        changed = [names[key] for key in names if getattr(self.adj, key) != getattr(default, key)]
        adjustments = self.adj
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.doc.commit_float()
            result = qimage_from_pil(adjust(pil_from_qimage(self.doc.image), adjustments))
            self.reset_sliders(refresh=False)
            self.doc.merge_result(result, f"Коррекция: {', '.join(changed)}")
        finally:
            QApplication.restoreOverrideCursor()

    # ================================================================ вид
    def canvas_zoom(self, zoom):
        self.canvas.set_zoom(zoom)

    def canvas_zoom_in(self):
        self.canvas.zoom_in()

    def canvas_zoom_out(self):
        self.canvas.zoom_out()

    def canvas_fit(self):
        self.canvas.zoom_fit(upscale=True)

    def toggle_grid(self):
        self.canvas.set_grid(self.a_grid.isChecked())
