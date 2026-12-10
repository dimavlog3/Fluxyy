from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from ui_qt.theme import COLORS


class TrimTimeline(QWidget):
    range_changed = Signal(float, float)
    position_chosen = Signal(float)
    margin = 10

    def __init__(self):
        super().__init__()
        self.setFixedHeight(34)
        self.setAccessibleName("Временная шкала GIF")
        self.setToolTip("Перетащите границы отрезка или нажмите на шкалу для просмотра.")
        self.duration = self.start = self.end = self.position = 0.0
        self.handle = None

    def set_range(self, duration, start, end):
        self.duration, self.start, self.end = duration, start, end
        self.update()

    def set_position(self, position):
        self.position = position
        self.update()

    def x_at(self, seconds):
        return self.margin + (self.width() - 2 * self.margin) * (seconds / self.duration if self.duration else 0)

    def time_at(self, x):
        relative = (x - self.margin) / max(1, self.width() - 2 * self.margin)
        return round(max(0, min(1, relative)) * self.duration, 2)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(self.margin, 12, self.width() - 2 * self.margin, 10)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["surface_raised"]))
        painter.drawRoundedRect(track, 5, 5)
        if self.duration and self.isEnabled():
            left, right = self.x_at(self.start), self.x_at(self.end)
            painter.setBrush(QColor(COLORS["accent"]))
            painter.drawRect(QRectF(left, 12, max(0, right - left), 10))
            for x in (left, right):
                painter.drawRoundedRect(QRectF(x - 5, 7, 10, 20), 3, 3)
            cursor = self.x_at(min(self.position, self.duration))
            painter.setPen(QPen(QColor(COLORS["text"]), 2))
            painter.drawLine(QPointF(cursor, 3), QPointF(cursor, 31))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self.duration:
            return
        x = event.position().x()
        start_distance, end_distance = abs(x - self.x_at(self.start)), abs(x - self.x_at(self.end))
        if min(start_distance, end_distance) <= 9:
            self.handle = "start" if start_distance < end_distance else "end"
        else:
            self.position_chosen.emit(self.time_at(x))
        event.accept()

    def mouseMoveEvent(self, event):
        if self.handle is not None:
            self.move_handle(event.position().x())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.handle is not None:
            self.move_handle(event.position().x())
            self.handle = None

    def move_handle(self, x):
        seconds = self.time_at(x)
        if self.handle == "start":
            self.range_changed.emit(min(seconds, max(0, round(self.end - .01, 2))), self.end)
        else:
            self.range_changed.emit(self.start, max(seconds, min(self.duration, round(self.start + .01, 2))))


@dataclass(frozen=True)
class ResizeDrag:
    direction: tuple[int, int]
    origin: QPointF
    anchor: QPointF
    size: tuple[int, int]
    scale: float


class GifPreview(QLabel):
    crop_drawn = Signal(int, int, int, int)
    crop_started = Signal()
    resize_started = Signal()
    size_dragged = Signal(int, int)
    corners = ((-1, -1), (1, -1), (-1, 1), (1, 1))

    def __init__(self):
        super().__init__("Откройте GIF для просмотра", alignment=Qt.AlignmentFlag.AlignCenter,
                         objectName="gifPreview")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMouseTracking(True)
        self.frame = QPixmap()
        self.frame_size = None
        self.crop = None
        self.drag_origin = self.drag_current = None
        self.resize_size = None
        self.resize_crop = None
        self.rotation = 0
        self.mirror = False
        self.resize_scale = None
        self.resize_drag = None

    def set_frame(self, pixmap=None):
        self.frame = QPixmap() if pixmap is None else pixmap
        self.update_frame()

    def update_frame(self):
        if self.resize_size is None:
            self.setPixmap(self.frame.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))
        else:
            self.clear()
            self.update()

    def set_crop(self, crop):
        self.crop = crop
        if crop is None:
            self.drag_origin = self.drag_current = None
        if self.resize_size is None:
            self.setCursor(Qt.CursorShape.CrossCursor if crop is not None else Qt.CursorShape.ArrowCursor)
        self.update()

    def set_resize(self, size, *, crop=None, rotation=0, mirror=False):
        was_resizing = self.resize_size is not None
        self.resize_size = size
        self.resize_crop, self.rotation, self.mirror = crop, rotation, mirror
        if was_resizing != (size is not None):
            self.resize_scale = self.resize_drag = None
            self.setCursor(Qt.CursorShape.CrossCursor if size is None and self.crop else Qt.CursorShape.ArrowCursor)
            self.setToolTip("Перетащите угол рамки, чтобы изменить размер GIF." if size else "")
            self.update_frame()
        else:
            self.update()

    def resize_rect(self):
        width, height = self.resize_size
        if self.resize_drag is not None:
            drag = self.resize_drag
            dx, dy = drag.direction
            handle = drag.anchor + QPointF(dx * width * drag.scale, dy * height * drag.scale)
            return QRectF(drag.anchor, handle).normalized()
        fit = min(max(1, self.width() - 24) / width, max(1, self.height() - 24) / height)
        if self.resize_scale is None or self.resize_scale > fit or max(width, height) * self.resize_scale < 24:
            self.resize_scale = fit * .72
        rect = QRectF(0, 0, width * self.resize_scale, height * self.resize_scale)
        rect.moveCenter(QPointF(self.width() / 2, self.height() / 2))
        return rect

    @staticmethod
    def corner_point(rect, direction):
        dx, dy = direction
        return QPointF(rect.left() if dx < 0 else rect.right(), rect.top() if dy < 0 else rect.bottom())

    def resize_handle_at(self, position):
        if self.resize_size is None or self.frame.isNull():
            return None
        rect = self.resize_rect()
        distances = [(self.corner_point(rect, direction) - position).manhattanLength() for direction in self.corners]
        closest = min(range(len(distances)), key=distances.__getitem__)
        return self.corners[closest] if distances[closest] <= 12 else None

    def update_resize_drag(self, position):
        drag = self.resize_drag
        delta = position - drag.origin
        dx, dy = drag.direction
        width, height = drag.size
        self.size_dragged.emit(
            max(1, min(65535, round(width + dx * delta.x() / drag.scale))),
            max(1, min(65535, round(height + dy * delta.y() / drag.scale))),
        )

    def paint_resize(self):
        rect = self.resize_rect()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.save()
        painter.translate(rect.center())
        if self.mirror:
            painter.scale(-1, 1)
        painter.rotate(self.rotation)
        width, height = rect.width(), rect.height()
        if self.rotation in (90, 270):
            width, height = height, width
        target = QRectF(-width / 2, -height / 2, width, height)
        source = QRectF(*self.resize_crop) if self.resize_crop else QRectF(self.frame.rect())
        painter.drawPixmap(target, self.frame, source)
        painter.restore()
        accent = QColor(COLORS["accent"])
        painter.setPen(QPen(accent, 1))
        painter.drawRect(rect)
        painter.setBrush(accent)
        painter.setPen(QPen(QColor(COLORS["editor_canvas"]), 1))
        for direction in self.corners:
            point = self.corner_point(rect, direction)
            painter.drawRect(QRectF(point.x() - 4, point.y() - 4, 8, 8))

    def image_rect(self):
        pixmap = self.pixmap()
        size = pixmap.deviceIndependentSize()
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def image_point(self, pos):
        rect = self.image_rect()
        width, height = self.frame_size
        return QPointF(max(0, min(width, (pos.x() - rect.left()) * width / rect.width())),
                       max(0, min(height, (pos.y() - rect.top()) * height / rect.height())))

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.resize_size is not None and not self.frame.isNull():
            self.paint_resize()
            return
        if self.crop is None or self.frame_size is None or self.pixmap().isNull():
            return
        image_rect = self.image_rect()
        width, height = self.frame_size
        if self.drag_origin is not None:
            crop = QRectF(self.drag_origin, self.drag_current).normalized()
        else:
            x, y, w, h = self.crop
            crop = QRectF(x, y, w, h)
        scale_x, scale_y = image_rect.width() / width, image_rect.height() / height
        selection = QRectF(image_rect.x() + crop.x() * scale_x, image_rect.y() + crop.y() * scale_y,
                           crop.width() * scale_x, crop.height() * scale_y)
        painter = QPainter(self)
        shade = QPainterPath()
        shade.addRect(image_rect)
        shade.addRect(selection.intersected(image_rect))
        painter.fillPath(shade, QColor(0, 0, 0, 112))
        painter.setPen(QPen(QColor(COLORS["accent"]), 2, Qt.PenStyle.DashLine))
        painter.drawRect(selection.intersected(image_rect))

    def mousePressEvent(self, event):
        direction = self.resize_handle_at(event.position()) if event.button() == Qt.MouseButton.LeftButton else None
        if direction is not None:
            dx, dy = direction
            anchor = self.corner_point(self.resize_rect(), (-dx, -dy))
            self.resize_drag = ResizeDrag(direction, event.position(), anchor, self.resize_size, self.resize_scale)
            self.resize_started.emit()
            event.accept()
        elif (event.button() == Qt.MouseButton.LeftButton and self.crop is not None and self.frame_size
                and not self.pixmap().isNull() and self.image_rect().contains(event.position())):
            self.drag_origin = self.drag_current = self.image_point(event.position())
            self.crop_started.emit()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.resize_drag is not None:
            self.update_resize_drag(event.position())
        elif self.resize_size is not None:
            direction = self.resize_handle_at(event.position())
            cursor = Qt.CursorShape.ArrowCursor
            if direction is not None:
                cursor = Qt.CursorShape.SizeFDiagCursor if direction[0] == direction[1] else Qt.CursorShape.SizeBDiagCursor
            self.setCursor(cursor)
        elif self.drag_origin is not None:
            self.drag_current = self.image_point(event.position())
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.resize_drag is not None:
            self.update_resize_drag(event.position())
            self.resize_drag = None
            self.update()
        elif event.button() == Qt.MouseButton.LeftButton and self.drag_origin is not None:
            crop = QRectF(self.drag_origin, self.image_point(event.position())).normalized()
            self.drag_origin = self.drag_current = None
            x, y, right, bottom = map(round, (crop.left(), crop.top(), crop.right(), crop.bottom()))
            if right > x and bottom > y:
                self.crop_drawn.emit(x, y, right - x, bottom - y)
            self.update()
        else:
            super().mouseReleaseEvent(event)
