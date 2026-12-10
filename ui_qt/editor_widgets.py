"""Небольшие виджеты редактора: параметры инструментов, иконки, основной/дополнительный цвет, палитра."""

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QColorDialog, QWidget

from ui_qt.theme import COLORS


class ToolOptions(QObject):
    """Общие настройки инструментов: цвета, ширина, непрозрачность и т. д."""
    colors_changed = Signal()

    def __init__(self):
        super().__init__()
        self.primary = QColor("#000000")
        self.secondary = QColor("#ffffff")
        self.width = 6
        self.opacity = 1.0
        self.antialias = True
        self.fill_mode = "outline"
        self.tolerance = 20
        self.font_family = "Segoe UI"
        self.font_size = 36
        self.bold = False
        self.italic = False

    def set_primary(self, color):
        self.primary = QColor(color)
        self.colors_changed.emit()

    def set_secondary(self, color):
        self.secondary = QColor(color)
        self.colors_changed.emit()

    def swap_colors(self):
        self.primary, self.secondary = self.secondary, self.primary
        self.colors_changed.emit()


def pick_color(parent, initial, title):
    color = QColorDialog.getColor(initial, parent, title, QColorDialog.ColorDialogOption.ShowAlphaChannel)
    return color if color.isValid() else None


# ------------------------------------------------------------------- иконки

def _pts(*points):
    return QPolygonF([QPointF(x, y) for x, y in points])


def _dashed(painter):
    pen = QPen(painter.pen())
    pen.setStyle(Qt.PenStyle.CustomDashLine)
    pen.setDashPattern([2.2, 2])
    painter.setPen(pen)


def _arrow(painter, tip, a, b):
    painter.drawPolyline(_pts(a, tip, b))


def _draw_select_rect(p, ink):
    _dashed(p)
    p.drawRect(QRectF(4.5, 5.5, 15, 13))


def _draw_select_ellipse(p, ink):
    _dashed(p)
    p.drawEllipse(QRectF(4.5, 5, 15, 14))


def _draw_move(p, ink):
    p.drawLine(QPointF(12, 3.5), QPointF(12, 20.5))
    p.drawLine(QPointF(3.5, 12), QPointF(20.5, 12))
    _arrow(p, (12, 3), (9.5, 5.8), (14.5, 5.8))
    _arrow(p, (12, 21), (9.5, 18.2), (14.5, 18.2))
    _arrow(p, (3, 12), (5.8, 9.5), (5.8, 14.5))
    _arrow(p, (21, 12), (18.2, 9.5), (18.2, 14.5))


def _draw_pan(p, ink):
    path = QPainterPath()
    path.moveTo(7, 12.5)
    path.lineTo(7, 7.5)
    path.moveTo(10, 11)
    path.lineTo(10, 5)
    path.moveTo(13, 11)
    path.lineTo(13, 4.5)
    path.moveTo(16, 11.5)
    path.lineTo(16, 6.5)
    p.drawPath(path)
    palm = QPainterPath()
    palm.moveTo(7, 12.5)
    palm.lineTo(7, 14)
    palm.cubicTo(7, 19, 10, 20.5, 12.5, 20.5)
    palm.cubicTo(16, 20.5, 18.5, 17.5, 18.5, 14)
    palm.lineTo(18.5, 11)
    palm.lineTo(16, 11.5)
    palm.moveTo(7, 14)
    palm.lineTo(4.8, 11.5)
    p.drawPath(palm)


def _draw_zoom(p, ink):
    p.drawEllipse(QRectF(3.5, 3.5, 12, 12))
    p.drawLine(QPointF(13.5, 13.5), QPointF(20, 20))
    p.drawLine(QPointF(7, 9.5), QPointF(12, 9.5))
    p.drawLine(QPointF(9.5, 7), QPointF(9.5, 12))


def _draw_pencil(p, ink):
    p.drawPolygon(_pts((4.5, 19.5), (5.5, 15), (15.5, 5), (19, 8.5), (9, 18.5)))
    p.drawLine(QPointF(13.5, 7), QPointF(17, 10.5))
    p.drawLine(QPointF(5.5, 15), QPointF(9, 18.5))


def _draw_brush(p, ink):
    p.drawLine(QPointF(19.5, 4.5), QPointF(12.5, 11.5))
    head = QPainterPath()
    head.moveTo(11, 10)
    head.lineTo(14, 13)
    head.cubicTo(14, 17, 11, 19.5, 5, 19.5)
    head.cubicTo(7.5, 17.5, 7, 14.5, 8.5, 12.5)
    head.closeSubpath()
    p.drawPath(head)


def _draw_eraser(p, ink):
    p.save()
    p.translate(12, 12)
    p.rotate(-45)
    p.drawRoundedRect(QRectF(-8, -4.5, 16, 9), 2, 2)
    p.drawLine(QPointF(-2, -4.5), QPointF(-2, 4.5))
    p.restore()
    p.drawLine(QPointF(4, 20.5), QPointF(20, 20.5))


def _draw_fill(p, ink):
    p.drawPolygon(_pts((4, 12), (11, 5), (18, 12), (11, 19)))
    p.drawLine(QPointF(7.5, 8.5), QPointF(14.5, 15.5))
    p.drawLine(QPointF(11, 5), QPointF(11, 2.8))
    drop = QPainterPath()
    drop.moveTo(20, 13)
    drop.cubicTo(22, 16, 22.4, 17.4, 20, 19.2)
    drop.cubicTo(17.6, 17.4, 18, 16, 20, 13)
    p.save()
    p.setBrush(ink)
    p.drawPath(drop)
    p.restore()


def _draw_picker(p, ink):
    p.drawLine(QPointF(4.5, 19.5), QPointF(11.5, 12.5))
    p.drawPolygon(_pts((10, 11), (13, 14), (18.5, 8.5), (15.5, 5.5)))
    p.drawLine(QPointF(15.5, 3.5), QPointF(20.5, 8.5))
    p.drawLine(QPointF(13.5, 7.5), QPointF(16.5, 10.5))


def _draw_line(p, ink):
    p.drawLine(QPointF(5, 19), QPointF(19, 5))
    p.save()
    p.setBrush(ink)
    p.drawEllipse(QRectF(3, 17, 4, 4))
    p.drawEllipse(QRectF(17, 3, 4, 4))
    p.restore()


def _draw_rect(p, ink):
    p.drawRect(QRectF(4.5, 6.5, 15, 11))


def _draw_ellipse(p, ink):
    p.drawEllipse(QRectF(4.5, 6, 15, 12))


def _draw_text(p, ink):
    font = QFont("Segoe UI")
    font.setPixelSize(18)
    font.setBold(True)
    p.setFont(font)
    p.drawText(QRectF(0, 0, 24, 24), Qt.AlignmentFlag.AlignCenter, "T")


DRAWERS = {
    "select_rect": _draw_select_rect, "select_ellipse": _draw_select_ellipse, "move": _draw_move,
    "pan": _draw_pan, "zoom": _draw_zoom, "pencil": _draw_pencil, "brush": _draw_brush,
    "eraser": _draw_eraser, "fill": _draw_fill, "picker": _draw_picker, "line": _draw_line,
    "rect": _draw_rect, "ellipse": _draw_ellipse, "text": _draw_text,
}


def tool_icon(name, size=24):
    """Векторная иконка инструмента: светлая в обычном состоянии и тёмная, когда кнопка нажата."""
    icon = QIcon()
    variants = (
        (QIcon.Mode.Normal, QIcon.State.Off, COLORS["icon"]),
        (QIcon.Mode.Normal, QIcon.State.On, COLORS["accent_ink"]),
        (QIcon.Mode.Disabled, QIcon.State.Off, COLORS["muted_text"]),
        (QIcon.Mode.Disabled, QIcon.State.On, COLORS["muted_text"]),
    )
    for mode, state, color in variants:
        ratio = 2
        pixmap = QPixmap(size * ratio, size * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = QColor(color)
        painter.setPen(QPen(ink, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        DRAWERS[name](painter, ink)
        painter.end()
        icon.addPixmap(pixmap, mode, state)
    return icon


# --------------------------------------------------------- цвета и палитра

PALETTE = (
    "#000000", "#404040", "#ff0000", "#ff6a00", "#ffd800", "#b6ff00", "#4cff00", "#00ff21",
    "#00ff90", "#00ffff", "#0094ff", "#0026ff", "#4800ff", "#b200ff", "#ff00dc", "#ff006e",
    "#ffffff", "#808080", "#7f0000", "#7f3300", "#7f6a00", "#5b7f00", "#267f00", "#007f0e",
    "#007f46", "#007f7f", "#004a7f", "#00137f", "#21007f", "#57007f", "#7f006e", "#7f0037",
)
COLUMNS = 16
CELL = 20


def _checker(size=6):
    tile = QPixmap(size * 2, size * 2)
    tile.fill(QColor("#ffffff"))
    painter = QPainter(tile)
    for x, y in ((0, 0), (size, size)):
        painter.fillRect(x, y, size, size, QColor("#c8c8c8"))
    painter.end()
    return tile


class ColorSwatches(QWidget):
    """Основной (левая кнопка) и дополнительный (правая кнопка) цвет."""

    def __init__(self, options):
        super().__init__()
        self.options = options
        self.setFixedSize(54, 50)
        self.checker = _checker()
        self.setToolTip("Основной цвет · дополнительный цвет\nСтрелка в углу или клавиша X — поменять местами")
        options.colors_changed.connect(self.update)

    def primary_rect(self):
        return QRectF(2, 2, 30, 30)

    def secondary_rect(self):
        return QRectF(20, 18, 30, 30)

    def swap_rect(self):
        return QRectF(34, 2, 16, 16)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for rect, color in ((self.secondary_rect(), self.options.secondary), (self.primary_rect(), self.options.primary)):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawTiledPixmap(rect.toRect(), self.checker)
            painter.setBrush(color)
            painter.drawRect(rect)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(COLORS["handle"]), 1))
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
            painter.setPen(QPen(QColor(COLORS["window"]), 1))
            painter.drawRect(rect.adjusted(1.5, 1.5, -1.5, -1.5))
        painter.setPen(QPen(QColor(COLORS["hint"]), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        swap = self.swap_rect()
        painter.drawArc(swap.adjusted(3, 4, -3, -3), 20 * 16, 200 * 16)
        painter.drawLine(QPointF(swap.left() + 3, swap.top() + 8), QPointF(swap.left() + 3, swap.top() + 4.5))
        painter.drawLine(QPointF(swap.left() + 3, swap.top() + 8), QPointF(swap.left() + 6, swap.top() + 7.5))

    def mousePressEvent(self, event):
        position = event.position()
        if self.swap_rect().contains(position):
            self.options.swap_colors()
        elif self.primary_rect().contains(position):
            if color := pick_color(self, self.options.primary, "Основной цвет"):
                self.options.set_primary(color)
        elif self.secondary_rect().contains(position):
            if color := pick_color(self, self.options.secondary, "Дополнительный цвет"):
                self.options.set_secondary(color)


class PaletteGrid(QWidget):
    """Две строки готовых цветов. Левая кнопка — основной цвет, правая — дополнительный."""

    def __init__(self, options):
        super().__init__()
        self.options = options
        rows = (len(PALETTE) + COLUMNS - 1) // COLUMNS
        self.setFixedSize(COLUMNS * CELL + 1, rows * CELL + 1)
        self.setMouseTracking(True)
        self.setToolTip("Левая кнопка мыши — основной цвет, правая — дополнительный")

    def index_at(self, position):
        column, row = int(position.x() // CELL), int(position.y() // CELL)
        index = row * COLUMNS + column
        if 0 <= column < COLUMNS and 0 <= index < len(PALETTE):
            return index
        return None

    def paintEvent(self, event):
        painter = QPainter(self)
        for index, color in enumerate(PALETTE):
            rect = QRectF((index % COLUMNS) * CELL, (index // COLUMNS) * CELL, CELL, CELL).adjusted(1, 1, 0, 0)
            painter.fillRect(rect, QColor(color))
            painter.setPen(QPen(QColor(COLORS["border"]), 1))
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

    def mousePressEvent(self, event):
        index = self.index_at(event.position())
        if index is None:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.options.set_secondary(PALETTE[index])
        elif event.button() == Qt.MouseButton.LeftButton:
            self.options.set_primary(PALETTE[index])

    def mouseMoveEvent(self, event):
        index = self.index_at(event.position())
        self.setToolTip(PALETTE[index] if index is not None else
                        "Левая кнопка мыши — основной цвет, правая — дополнительный")
