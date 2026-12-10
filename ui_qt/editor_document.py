"""Модель документа редактора (без виджетов): растр, выделение, плавающий фрагмент, история."""

from array import array

from PIL import Image
from PySide6.QtCore import QLineF, QObject, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

FORMAT = QImage.Format.Format_ARGB32_Premultiplied
HISTORY_MAX = 100
HISTORY_BYTES = 900 * 1024 * 1024

FILL_MODES = (("outline", "Контур"), ("fill", "Заливка"), ("both", "Контур и заливка"))


# ------------------------------------------------------------ конвертеры

def new_image(width, height, color=None):
    image = QImage(width, height, FORMAT)
    image.fill(QColor(0, 0, 0, 0) if color is None else QColor(color))
    return image


def qimage_from_pil(img):
    img = img.convert("RGBA")
    width, height = img.size
    data = img.tobytes("raw", "RGBA")
    # convertToFormat делает копию, поэтому буфер data можно освободить
    return QImage(data, width, height, width * 4, QImage.Format.Format_RGBA8888).convertToFormat(FORMAT)


def pil_from_qimage(image):
    flat = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return Image.frombuffer("RGBA", (flat.width(), flat.height()), bytes(flat.constBits()),
                            "raw", "RGBA", flat.bytesPerLine(), 1)


def with_alpha(color, opacity):
    color = QColor(color)
    color.setAlphaF(color.alphaF() * opacity)
    return color


# --------------------------------------------------------------- выделение

class Selection:
    """Неизменяемое выделение: путь в координатах изображения + (для прямоугольника/эллипса) рамка."""
    __slots__ = ("path", "shape", "rect")

    def __init__(self, path, shape=None, rect=None):
        self.path = path
        self.shape = shape
        self.rect = rect

    @classmethod
    def from_rect(cls, rect, shape="rect"):
        path = QPainterPath()
        if shape == "ellipse":
            path.addEllipse(rect)
        else:
            path.addRect(rect)
        return cls(path, shape, QRectF(rect))

    def bounds(self):
        return self.path.boundingRect()

    def translated(self, dx, dy):
        path = QPainterPath(self.path)
        path.translate(dx, dy)
        rect = None if self.rect is None else self.rect.translated(dx, dy)
        return Selection(path, self.shape, rect)

    def united(self, other):
        return Selection(self.path.united(other.path))

    def subtracted(self, other):
        return Selection(self.path.subtracted(other.path))

    def inverted(self, size):
        full = QPainterPath()
        full.addRect(0, 0, size.width(), size.height())
        return Selection(full.subtracted(self.path))


# ------------------------------------------------------------------ фигуры

def draw_shape(painter, kind, a, b, main, alt, width, fill_mode, opacity):
    """Рисует линию / прямоугольник / эллипс. Используется и для предпросмотра, и для фиксации."""
    if kind == "line":
        painter.setPen(QPen(with_alpha(main, opacity), width, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawLine(QLineF(a, b))
        return
    rect = QRectF(a, b).normalized()
    outline = fill_mode in ("outline", "both")
    filled = fill_mode in ("fill", "both")
    painter.setPen(QPen(with_alpha(main, opacity), width, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.SquareCap, Qt.PenJoinStyle.MiterJoin) if outline else Qt.PenStyle.NoPen)
    painter.setBrush(with_alpha(main if fill_mode == "fill" else alt, opacity) if filled
                     else Qt.BrushStyle.NoBrush)
    if kind == "ellipse":
        painter.drawEllipse(rect)
    else:
        painter.drawRect(rect)


# ------------------------------------------------------------------ заливка

def flood_mask(image, x, y, tolerance, allowed_path=None):
    """Область заливки как QImage-маска (закрашенные пиксели = 0xFFFFFFFF) или None."""
    width, height = image.width(), image.height()
    if not (0 <= x < width and 0 <= y < height):
        return None
    source = memoryview(image.constBits()).cast("I")
    mask = QImage(width, height, FORMAT)
    mask.fill(0)
    done = mask.bits().cast("I")

    allowed = None
    if allowed_path is not None:
        area = QImage(width, height, FORMAT)
        area.fill(0)
        painter = QPainter(area)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255))
        painter.drawPath(allowed_path)
        painter.end()
        allowed = memoryview(area.constBits()).cast("I")
        if not allowed[y * width + x]:
            return None

    target = source[y * width + x]
    limit = round(tolerance * 2.55)
    ta, tr, tg, tb = target >> 24, (target >> 16) & 255, (target >> 8) & 255, target & 255

    def similar(value):
        if value == target:
            return True
        return bool(limit) and (abs((value >> 24) - ta) <= limit and abs(((value >> 16) & 255) - tr) <= limit
                                and abs(((value >> 8) & 255) - tg) <= limit and abs((value & 255) - tb) <= limit)

    if allowed is None and not limit:
        def fits(i):
            return not done[i] and source[i] == target
    elif allowed is None:
        def fits(i):
            return not done[i] and similar(source[i])
    else:
        def fits(i):
            return not done[i] and allowed[i] and similar(source[i])

    stack = [(x, y)]
    while stack:
        sx, sy = stack.pop()
        row = sy * width
        if not fits(row + sx):
            continue
        left = sx
        while left > 0 and fits(row + left - 1):
            left -= 1
        right = sx + 1
        while right < width and fits(row + right):
            right += 1
        done[row + left:row + right] = array("I", [0xFFFFFFFF]) * (right - left)
        for ny in (sy - 1, sy + 1):
            if not 0 <= ny < height:
                continue
            base = ny * width
            i = left
            while i < right:
                if fits(base + i):
                    stack.append((i, ny))
                    i += 1
                    while i < right and fits(base + i):
                        i += 1
                else:
                    i += 1
    return mask


# ------------------------------------------------------------------ документ

class Entry:
    __slots__ = ("uid", "label", "image", "selection")

    def __init__(self, uid, label, image, selection):
        self.uid, self.label, self.image, self.selection = uid, label, image, selection


class Floating:
    """Фрагмент, «оторванный» от изображения (перемещение) или вставленный из буфера."""
    __slots__ = ("image", "pos", "origin", "label", "lifted")

    def __init__(self, image, pos, label, lifted):
        self.image, self.pos, self.origin, self.label, self.lifted = image, QPoint(pos), QPoint(pos), label, lifted


class Document(QObject):
    changed = Signal()
    history_changed = Signal()

    def __init__(self, image, label="Изображение открыто"):
        super().__init__()
        self.image = image if image.format() == FORMAT else image.convertToFormat(FORMAT)
        self.selection = None
        self.floating = None
        self._uid = 0
        self.entries = [Entry(0, label, QImage(self.image), None)]
        self.index = 0
        self.saved_uid = 0

    # ---- состояние
    @property
    def uid(self):
        return self.entries[self.index].uid

    @property
    def modified(self):
        return self.floating is not None or self.uid != self.saved_uid

    def mark_saved(self, uid=None):
        self.saved_uid = self.uid if uid is None else uid
        self.history_changed.emit()

    @property
    def can_undo(self):
        return self.index > 0 or self.floating is not None

    @property
    def can_redo(self):
        return self.index < len(self.entries) - 1 and self.floating is None

    # ---- история
    def push(self, label):
        del self.entries[self.index + 1:]
        self._uid += 1
        self.entries.append(Entry(self._uid, label, QImage(self.image), self.selection))
        self.index = len(self.entries) - 1
        self._trim()
        self.changed.emit()
        self.history_changed.emit()

    def _trim(self):
        def used():
            sizes = {entry.image.cacheKey(): entry.image.sizeInBytes() for entry in self.entries}
            return sum(sizes.values())
        while len(self.entries) > 2 and (len(self.entries) > HISTORY_MAX or used() > HISTORY_BYTES):
            if self.index > 0:
                self.entries.pop(0)
                self.index -= 1
            else:
                self.entries.pop()

    def goto(self, index):
        self.commit_float()
        index = max(0, min(index, len(self.entries) - 1))
        entry = self.entries[index]
        self.index = index
        self.image = QImage(entry.image)
        self.selection = entry.selection
        self.changed.emit()
        self.history_changed.emit()

    def undo(self):
        self.goto(self.index - 1)

    def redo(self):
        self.goto(self.index + 1)

    # ---- общие операции над пикселями
    def paint(self, label, draw, *, clip=True, antialias=True):
        painter = QPainter(self.image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, antialias)
        if clip and self.selection is not None:
            painter.setClipPath(self.selection.path)
        draw(painter)
        painter.end()
        self.push(label)

    def replace_image(self, image, label, selection=None):
        self.image = image if image.format() == FORMAT else image.convertToFormat(FORMAT)
        self.selection = selection
        self.push(label)

    def merge_result(self, result, label):
        """Подменяет изображение результатом обработки (только внутри выделения, если оно есть)."""
        if self.selection is None:
            self.image = result
            self.push(label)
            return

        def draw(painter):
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.drawImage(0, 0, result)
        self.paint(label, draw, antialias=False)

    def fill_selection(self, color):
        def draw(painter):
            painter.fillRect(self.image.rect(), color)
        self.paint("Заливка выделения", draw, antialias=False)

    def clear_selection_pixels(self, label="Удалить выделенное"):
        def draw(painter):
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(self.image.rect(), Qt.GlobalColor.transparent)
        self.paint(label, draw, antialias=False)

    def flood_fill(self, x, y, color, tolerance, opacity=1.0):
        mask = flood_mask(self.image, x, y, tolerance,
                          None if self.selection is None else self.selection.path)
        if mask is None:
            return False
        layer = QImage(self.image.size(), FORMAT)
        layer.fill(with_alpha(color, opacity))
        painter = QPainter(layer)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        painter.drawImage(0, 0, mask)
        painter.end()
        painter = QPainter(self.image)
        painter.drawImage(0, 0, layer)
        painter.end()
        self.push("Заливка")
        return True

    def sample(self, x, y):
        if 0 <= x < self.image.width() and 0 <= y < self.image.height():
            return self.image.pixelColor(x, y)
        return None

    # ---- выделение
    def selection_rect(self):
        """Прямоугольник выделения (или всего изображения), обрезанный по границам изображения."""
        if self.selection is None:
            return self.image.rect()
        return self.selection.bounds().toAlignedRect().intersected(self.image.rect())

    def set_selection(self, selection, label="Выделение"):
        self.selection = selection
        self.push(label)

    def set_selection_live(self, selection):
        self.selection = selection
        self.changed.emit()

    def select_all(self):
        self.set_selection(Selection.from_rect(QRectF(self.image.rect())), "Выделить всё")

    def deselect(self):
        if self.selection is not None:
            self.set_selection(None, "Снять выделение")

    def invert_selection(self):
        if self.selection is not None:
            self.set_selection(self.selection.inverted(self.image.size()), "Инвертировать выделение")

    def extract(self):
        """Копия пикселей выделения (вне выделения — прозрачно)."""
        if self.floating is not None:
            return QImage(self.floating.image)
        bounds = self.selection_rect()
        result = QImage(bounds.size(), FORMAT)
        result.fill(0)
        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.selection is not None:
            clip = QPainterPath(self.selection.path)
            clip.translate(-bounds.x(), -bounds.y())
            painter.setClipPath(clip)
        painter.drawImage(0, 0, self.image, bounds.x(), bounds.y(), bounds.width(), bounds.height())
        painter.end()
        return result

    def crop_to_selection(self):
        if self.selection is None:
            return False
        bounds = self.selection_rect()
        if bounds.isEmpty():
            return False
        if self.selection.shape == "rect":
            cropped = self.image.copy(bounds)
        else:
            cropped = self.extract()
        self.replace_image(cropped, "Обрезать по выделению")
        return True

    # ---- плавающий фрагмент
    def lift_selection(self):
        if self.floating is not None:
            return True
        bounds = self.selection_rect()
        if bounds.isEmpty():
            return False
        fragment = self.extract()
        painter = QPainter(self.image)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        if self.selection is not None:
            painter.setClipPath(self.selection.path)
        painter.fillRect(bounds, Qt.GlobalColor.transparent)
        painter.end()
        if self.selection is None:
            self.selection = Selection.from_rect(QRectF(bounds))
        self.floating = Floating(fragment, bounds.topLeft(), "Перемещение выделенного", True)
        self.changed.emit()
        return True

    def paste_image(self, image, pos):
        self.commit_float()
        image = image if image.format() == FORMAT else image.convertToFormat(FORMAT)
        self.floating = Floating(image, pos, "Вставка", False)
        self.selection = Selection.from_rect(QRectF(QPoint(pos), image.size()))
        self.changed.emit()

    def move_float_to(self, pos):
        floating = self.floating
        if floating is None:
            return
        delta = pos - floating.pos
        if delta.isNull():
            return
        floating.pos = QPoint(pos)
        if self.selection is not None:
            self.selection = self.selection.translated(delta.x(), delta.y())
        self.changed.emit()

    def commit_float(self):
        floating = self.floating
        if floating is None:
            return False
        self.floating = None
        if floating.lifted and floating.pos == floating.origin:
            entry = self.entries[self.index]  # ничего не сдвинули — возвращаем как было
            self.image = QImage(entry.image)
            self.selection = entry.selection
            self.changed.emit()
            return False
        painter = QPainter(self.image)
        painter.drawImage(floating.pos, floating.image)
        painter.end()
        self.push(floating.label)
        return True

    def discard_float(self, label):
        if self.floating is None:
            return
        self.floating = None
        self.selection = None
        self.push(label)
