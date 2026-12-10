"""Рабочая область редактора: масштабируемый холст с прокруткой и инструментами рисования."""

import math
from types import SimpleNamespace

from PySide6.QtCore import QPoint, QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QAbstractScrollArea

from ui_qt.editor_document import FORMAT, Selection, draw_shape, with_alpha
from ui_qt.theme import COLORS

ZOOM_STEPS = (0.05, 0.1, 0.125, 0.25, 0.33, 0.5, 0.66, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0,
              6.0, 8.0, 12.0, 16.0, 24.0, 32.0, 48.0, 64.0)
MARGIN = 28
HANDLE_RADIUS = 6

SELECT_TOOLS = ("select_rect", "select_ellipse")
SHAPE_TOOLS = ("line", "rect", "ellipse")
PAINT_LABELS = {"pencil": "Карандаш", "brush": "Кисть", "eraser": "Ластик"}
SHAPE_LABELS = {"line": "Линия", "rect": "Прямоугольник", "ellipse": "Эллипс"}
HANDLES = ((-1, -1), (0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0))
HANDLE_CURSORS = {
    (-1, -1): Qt.CursorShape.SizeFDiagCursor, (1, 1): Qt.CursorShape.SizeFDiagCursor,
    (1, -1): Qt.CursorShape.SizeBDiagCursor, (-1, 1): Qt.CursorShape.SizeBDiagCursor,
    (0, -1): Qt.CursorShape.SizeVerCursor, (0, 1): Qt.CursorShape.SizeVerCursor,
    (-1, 0): Qt.CursorShape.SizeHorCursor, (1, 0): Qt.CursorShape.SizeHorCursor,
}


def snap_center(point):
    return QPointF(math.floor(point.x()) + 0.5, math.floor(point.y()) + 0.5)


def snap_grid(point):
    return QPointF(round(point.x()), round(point.y()))


def constrain(kind, a, b):
    """Shift: линия — шаг 45°, прямоугольник/эллипс — квадрат/круг."""
    dx, dy = b.x() - a.x(), b.y() - a.y()
    if kind == "line":
        angle = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
        length = math.hypot(dx, dy)
        return QPointF(a.x() + length * math.cos(angle), a.y() + length * math.sin(angle))
    side = max(abs(dx), abs(dy))
    return QPointF(a.x() + math.copysign(side, dx or 1), a.y() + math.copysign(side, dy or 1))


class EditorCanvas(QAbstractScrollArea):
    zoom_changed = Signal(float)
    cursor_moved = Signal(object)          # QPoint | None
    open_requested = Signal()
    color_picked = Signal(object, bool)    # QColor, основной ли цвет
    text_requested = Signal(object, bool)  # QPointF, основной ли цвет

    def __init__(self, options):
        super().__init__()
        self.setObjectName("editorCanvas")
        self.options = options
        self.doc = None
        self.zoom = 1.0
        self.tool = "brush"
        self.show_grid = False
        self.preview = None            # QImage с предпросмотром коррекции
        self.gesture = None
        self.hover = None
        self.space_down = False
        self.fit_pending = False
        self.ants = 0
        self.prepare = lambda keep_float=False: None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self.viewport().setAutoFillBackground(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.horizontalScrollBar().valueChanged.connect(lambda _: self.viewport().update())
        self.verticalScrollBar().valueChanged.connect(lambda _: self.viewport().update())
        self.tile = QPixmap(16, 16)
        self.tile.fill(QColor("#ffffff"))
        painter = QPainter(self.tile)
        for x, y in ((0, 0), (8, 8)):
            painter.fillRect(x, y, 8, 8, QColor("#cfd3da"))
        painter.end()
        self.ants_timer = QTimer(self, interval=110)
        self.ants_timer.timeout.connect(self.march)
        self.update_cursor()

    # ---------------------------------------------------------- документ
    def set_document(self, doc):
        if self.doc is not None:
            self.doc.changed.disconnect(self.on_doc_changed)
        self.doc = doc
        self.gesture = None
        self.preview = None
        if doc is not None:
            doc.changed.connect(self.on_doc_changed)
        self.on_doc_changed()
        self.update_cursor()

    def on_doc_changed(self):
        self.update_scrollbars()
        if self.doc is not None and self.doc.selection is not None:
            if not self.ants_timer.isActive():
                self.ants_timer.start()
        else:
            self.ants_timer.stop()
        self.viewport().update()

    def march(self):
        self.ants = (self.ants + 1) % 8
        self.viewport().update()

    def set_preview(self, image):
        self.preview = image
        self.viewport().update()

    def set_tool(self, tool):
        self.tool = tool
        self.gesture = None
        self.update_cursor()
        self.viewport().update()

    def set_grid(self, enabled):
        self.show_grid = enabled
        self.viewport().update()

    @property
    def dragging(self):
        return self.gesture is not None

    # ---------------------------------------------------------- геометрия
    def content_size(self):
        if self.doc is None:
            return 0, 0
        return (int(self.doc.image.width() * self.zoom) + 2 * MARGIN,
                int(self.doc.image.height() * self.zoom) + 2 * MARGIN)

    def update_scrollbars(self):
        width, height = self.content_size()
        view = self.viewport().size()
        for bar, content, page in ((self.horizontalScrollBar(), width, view.width()),
                                   (self.verticalScrollBar(), height, view.height())):
            bar.setRange(0, max(0, content - page))
            bar.setPageStep(page)
            bar.setSingleStep(40)

    def origin(self):
        if self.doc is None:
            return 0.0, 0.0
        view = self.viewport().size()
        width, height = self.content_size()
        ox = (view.width() - self.doc.image.width() * self.zoom) / 2 if width <= view.width() \
            else MARGIN - self.horizontalScrollBar().value()
        oy = (view.height() - self.doc.image.height() * self.zoom) / 2 if height <= view.height() \
            else MARGIN - self.verticalScrollBar().value()
        return ox, oy

    def to_image(self, point):
        ox, oy = self.origin()
        return QPointF((point.x() - ox) / self.zoom, (point.y() - oy) / self.zoom)

    def to_view_transform(self):
        ox, oy = self.origin()
        transform = QTransform()
        transform.translate(ox, oy)
        transform.scale(self.zoom, self.zoom)
        return transform

    def visible_top_left(self):
        point = self.to_image(QPointF(0, 0))
        return QPoint(max(0, math.floor(point.x())), max(0, math.floor(point.y())))

    def clamp(self, point):
        return QPointF(min(max(point.x(), 0), self.doc.image.width()),
                       min(max(point.y(), 0), self.doc.image.height()))

    # ---------------------------------------------------------- масштаб
    def set_zoom(self, zoom, anchor=None):
        if self.doc is None:
            return
        zoom = min(max(zoom, ZOOM_STEPS[0]), ZOOM_STEPS[-1])
        if abs(zoom - self.zoom) < 1e-9:
            return
        view = self.viewport().size()
        anchor = QPointF(view.width() / 2, view.height() / 2) if anchor is None else QPointF(anchor)
        anchor_image = self.to_image(anchor)
        self.zoom = zoom
        self.update_scrollbars()
        width, height = self.content_size()
        if width > view.width():
            self.horizontalScrollBar().setValue(round(MARGIN - (anchor.x() - anchor_image.x() * zoom)))
        if height > view.height():
            self.verticalScrollBar().setValue(round(MARGIN - (anchor.y() - anchor_image.y() * zoom)))
        self.zoom_changed.emit(zoom)
        self.viewport().update()

    def zoom_in(self, anchor=None):
        self.set_zoom(next((s for s in ZOOM_STEPS if s > self.zoom * 1.001), ZOOM_STEPS[-1]), anchor)

    def zoom_out(self, anchor=None):
        self.set_zoom(next((s for s in reversed(ZOOM_STEPS) if s < self.zoom * 0.999), ZOOM_STEPS[0]), anchor)

    def zoom_fit(self, upscale=True):
        if self.doc is None:
            return
        view = self.viewport().size()
        fit = min((view.width() - 2 * MARGIN) / self.doc.image.width(),
                  (view.height() - 2 * MARGIN) / self.doc.image.height())
        fit = max(ZOOM_STEPS[0], fit if upscale else min(1.0, fit))
        self.zoom = -1  # принудительно пересчитать, даже если значение совпало
        self.set_zoom(fit)
        self.horizontalScrollBar().setValue(0)
        self.verticalScrollBar().setValue(0)

    def request_fit(self):
        self.fit_pending = True
        self.apply_pending_fit()

    def apply_pending_fit(self):
        if self.fit_pending and self.doc is not None and self.viewport().width() > 200:
            self.fit_pending = False
            self.zoom_fit(upscale=False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_scrollbars()
        self.apply_pending_fit()

    def showEvent(self, event):
        super().showEvent(event)
        self.apply_pending_fit()

    # ---------------------------------------------------------- отрисовка
    def paint_empty(self, painter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.viewport().rect()).adjusted(8, 8, -8, -8)
        painter.setPen(QPen(QColor(COLORS["flag_border"]), 1.5, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(COLORS["surface"]))
        painter.drawRoundedRect(rect, 10, 10)
        title = QFont(self.font())
        title.setPointSizeF(13)
        title.setBold(True)
        painter.setFont(title)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(rect.adjusted(0, -22, 0, 0), Qt.AlignmentFlag.AlignCenter, "Перетащите изображение")
        hint = QFont(self.font())
        hint.setPointSizeF(10)
        painter.setFont(hint)
        painter.setPen(QColor(COLORS["hint"]))
        painter.drawText(rect.adjusted(0, 26, 0, 0), Qt.AlignmentFlag.AlignCenter,
                         "или нажмите, чтобы выбрать файл  ·  Ctrl+N — создать новое")

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), QColor(COLORS["editor_canvas"]))
        doc = self.doc
        if doc is None:
            self.paint_empty(painter)
            return
        z = self.zoom
        ox, oy = self.origin()
        width, height = doc.image.width(), doc.image.height()
        area = QRectF(ox, oy, width * z, height * z)
        painter.drawTiledPixmap(area.toAlignedRect(), self.tile)

        selection = doc.selection
        painter.save()
        painter.translate(ox, oy)
        painter.scale(z, z)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, z < 1)
        if self.preview is not None and selection is None:
            painter.drawImage(QRectF(0, 0, width, height), self.preview)
        else:
            painter.drawImage(0, 0, doc.image)
            if self.preview is not None:
                painter.save()
                painter.setClipPath(selection.path)
                painter.drawImage(QRectF(0, 0, width, height), self.preview)
                painter.restore()
        if doc.floating is not None:
            painter.drawImage(doc.floating.pos, doc.floating.image)
        self.paint_gesture(painter, selection)
        painter.restore()

        painter.setPen(QColor(COLORS["flag_border"]))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(area.adjusted(-0.5, -0.5, 0.5, 0.5))
        if self.show_grid and z >= 6:
            self.paint_grid(painter, area)
        if selection is not None:
            self.paint_selection(painter, selection)
        self.paint_brush_cursor(painter)

    def paint_gesture(self, painter, selection):
        gesture = self.gesture
        if gesture is None:
            return
        if gesture.kind == "paint" and gesture.layer is not None:
            painter.save()
            if selection is not None:
                painter.setClipPath(selection.path)
            painter.setOpacity(gesture.opacity)
            painter.drawImage(0, 0, gesture.layer)
            painter.restore()
        elif gesture.kind == "shape":
            painter.save()
            if selection is not None:
                painter.setClipPath(selection.path)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, self.options.antialias)
            draw_shape(painter, gesture.shape, gesture.a, gesture.b, gesture.main, gesture.alt,
                       gesture.width, self.options.fill_mode, gesture.opacity)
            painter.restore()

    def paint_grid(self, painter, area):
        view = self.viewport().rect()
        painter.setPen(QPen(QColor(255, 255, 255, 38), 1))
        z = self.zoom
        first = max(0, math.floor((view.left() - area.left()) / z))
        last = min(self.doc.image.width(), math.ceil((view.right() - area.left()) / z))
        for column in range(first, last + 1):
            x = round(area.left() + column * z) + 0.5
            painter.drawLine(QPointF(x, max(area.top(), view.top())), QPointF(x, min(area.bottom(), view.bottom())))
        first = max(0, math.floor((view.top() - area.top()) / z))
        last = min(self.doc.image.height(), math.ceil((view.bottom() - area.top()) / z))
        for row in range(first, last + 1):
            y = round(area.top() + row * z) + 0.5
            painter.drawLine(QPointF(max(area.left(), view.left()), y), QPointF(min(area.right(), view.right()), y))

    def paint_selection(self, painter, selection):
        transform = self.to_view_transform()
        path = transform.map(selection.path)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillPath(path, QColor(108, 140, 255, 34))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255), 1))
        painter.drawPath(path)
        dashed = QPen(QColor(0, 0, 0), 1, Qt.PenStyle.CustomDashLine)
        dashed.setDashPattern([4, 4])
        dashed.setDashOffset(self.ants)
        painter.setPen(dashed)
        painter.drawPath(path)
        if self.tool in SELECT_TOOLS and selection.rect is not None and self.doc.floating is None:
            for handle in self.handle_rects(selection).values():
                painter.setPen(QPen(QColor(COLORS["handle_border"]), 1))
                painter.setBrush(QColor(COLORS["handle"]))
                painter.drawRect(handle)

    def handle_points(self, selection):
        rect = selection.rect
        points = {}
        for hx, hy in HANDLES:
            x = rect.left() if hx < 0 else rect.right() if hx > 0 else rect.center().x()
            y = rect.top() if hy < 0 else rect.bottom() if hy > 0 else rect.center().y()
            points[(hx, hy)] = self.to_view_transform().map(QPointF(x, y))
        return points

    def handle_rects(self, selection):
        return {key: QRectF(point.x() - 3.5, point.y() - 3.5, 7, 7)
                for key, point in self.handle_points(selection).items()}

    def handle_at(self, view_point):
        selection = self.doc.selection
        if selection is None or selection.rect is None or self.doc.floating is not None:
            return None
        for key, point in self.handle_points(selection).items():
            if abs(point.x() - view_point.x()) <= HANDLE_RADIUS and abs(point.y() - view_point.y()) <= HANDLE_RADIUS:
                return key
        return None

    def paint_brush_cursor(self, painter):
        if self.hover is None or self.gesture is not None and self.gesture.kind in ("pan", "select"):
            return
        if self.tool not in ("brush", "eraser") or self.space_down:
            return
        radius = self.options.width * self.zoom / 2
        if radius < 2:
            return
        center = self.to_view_transform().map(self.hover)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
        painter.drawEllipse(center, radius + 0.7, radius + 0.7)
        painter.setPen(QPen(QColor(255, 255, 255, 220), 1))
        painter.drawEllipse(center, radius - 0.3, radius - 0.3)

    # ---------------------------------------------------------- курсор
    def update_cursor(self, handle=None):
        if self.gesture is not None and self.gesture.kind == "pan":
            shape = Qt.CursorShape.ClosedHandCursor
        elif self.doc is None:
            shape = Qt.CursorShape.PointingHandCursor
        elif self.space_down or self.tool == "pan":
            shape = Qt.CursorShape.OpenHandCursor
        elif handle is not None:
            shape = HANDLE_CURSORS[handle]
        elif self.tool == "move":
            shape = Qt.CursorShape.SizeAllCursor
        elif self.tool == "zoom":
            shape = Qt.CursorShape.PointingHandCursor
        elif self.tool in ("brush", "eraser") and self.options.width * self.zoom >= 5:
            shape = Qt.CursorShape.CrossCursor
        elif self.tool == "text":
            shape = Qt.CursorShape.IBeamCursor
        else:
            shape = Qt.CursorShape.CrossCursor
        self.viewport().setCursor(shape)

    # ---------------------------------------------------------- мышь
    def mousePressEvent(self, event):
        self.setFocus()
        if self.doc is None:
            if event.button() == Qt.MouseButton.LeftButton:
                self.open_requested.emit()
            return
        button = event.button()
        if self.gesture is not None:
            return
        if button == Qt.MouseButton.MiddleButton or (
                button == Qt.MouseButton.LeftButton and (self.tool == "pan" or self.space_down)):
            self.gesture = SimpleNamespace(kind="pan", start=event.position(), button=button,
                                           h=self.horizontalScrollBar().value(),
                                           v=self.verticalScrollBar().value())
            self.update_cursor()
            event.accept()
            return
        if button not in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            return
        left = button == Qt.MouseButton.LeftButton
        position = self.to_image(event.position())
        self.hover = position
        tool = self.tool
        if tool in SELECT_TOOLS:
            self.press_select(event, position)
        elif tool == "move":
            self.press_move(position, left)
        elif tool == "zoom":
            (self.zoom_in if left else self.zoom_out)(event.position())
        elif tool in PAINT_LABELS:
            self.press_paint(position, left)
        elif tool == "fill":
            self.prepare()
            color = self.options.primary if left else self.options.secondary
            self.doc.flood_fill(math.floor(position.x()), math.floor(position.y()), color,
                                self.options.tolerance, self.options.opacity)
        elif tool == "picker":
            self.gesture = SimpleNamespace(kind="pick", primary=left, button=button)
            self.pick(position)
        elif tool in SHAPE_TOOLS:
            self.press_shape(position, left)
        elif tool == "text":
            self.prepare()
            self.text_requested.emit(position, left)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.doc is None:
            return
        position = self.to_image(event.position())
        self.hover = position
        point = QPoint(math.floor(position.x()), math.floor(position.y()))
        inside = 0 <= point.x() < self.doc.image.width() and 0 <= point.y() < self.doc.image.height()
        self.cursor_moved.emit(point if inside else None)
        gesture = self.gesture
        if gesture is None:
            handle = self.handle_at(event.position()) if self.tool in SELECT_TOOLS else None
            self.update_cursor(handle)
            if self.tool in ("brush", "eraser"):
                self.viewport().update()
            return
        kind = gesture.kind
        if kind == "pan":
            delta = event.position() - gesture.start
            self.horizontalScrollBar().setValue(round(gesture.h - delta.x()))
            self.verticalScrollBar().setValue(round(gesture.v - delta.y()))
        elif kind == "paint":
            self.stroke_to(position)
        elif kind == "shape":
            end = snap_center(position)
            gesture.b = constrain(gesture.shape, gesture.a, end) \
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else end
            self.viewport().update()
        elif kind == "select":
            self.drag_select(position, event.modifiers())
        elif kind == "move":
            delta = QPoint(round(position.x() - gesture.start.x()), round(position.y() - gesture.start.y()))
            self.doc.move_float_to(gesture.origin + delta)
        elif kind == "move_selection":
            dx, dy = round(position.x() - gesture.start.x()), round(position.y() - gesture.start.y())
            self.doc.set_selection_live(gesture.base.translated(dx, dy))
        elif kind == "pick":
            self.pick(position)

    def mouseReleaseEvent(self, event):
        gesture = self.gesture
        if gesture is None:
            return
        if event.button() != gesture.button:
            return
        self.gesture = None
        kind = gesture.kind
        if kind == "paint":
            self.finish_paint(gesture)
        elif kind == "shape":
            self.finish_shape(gesture)
        elif kind == "select":
            self.finish_select(gesture)
        elif kind == "move_selection":
            if self.doc.selection is not gesture.base:
                self.doc.push("Перемещение выделения")
        self.update_cursor()
        self.viewport().update()
        event.accept()

    def leaveEvent(self, event):
        self.hover = None
        self.cursor_moved.emit(None)
        self.viewport().update()
        super().leaveEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x()
        if self.doc is not None and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            (self.zoom_in if delta > 0 else self.zoom_out)(event.position())
            event.accept()
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - delta)
            event.accept()
        else:
            super().wheelEvent(event)

    # ---------------------------------------------------------- клавиатура
    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.space_down = True
            self.update_cursor()
            event.accept()
            return
        floating = self.doc.floating if self.doc is not None else None
        arrows = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if floating is not None and event.key() in arrows:
            step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            dx, dy = arrows[event.key()]
            self.doc.move_float_to(floating.pos + QPoint(dx * step, dy * step))
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.space_down = False
            self.update_cursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self.space_down = False
        self.update_cursor()
        super().focusOutEvent(event)

    # ---------------------------------------------------------- рисование
    def press_paint(self, position, left):
        self.prepare()
        options, tool = self.options, self.tool
        opacity = options.opacity
        direct = tool == "eraser" or opacity >= 0.999
        layer = None
        if not direct:
            layer = QImage(self.doc.image.size(), FORMAT)
            layer.fill(0)
        self.gesture = SimpleNamespace(
            kind="paint", tool=tool, button=Qt.MouseButton.LeftButton if left else Qt.MouseButton.RightButton,
            color=QColor(options.primary if left else options.secondary), opacity=opacity, layer=layer,
            width=1 if tool == "pencil" else options.width,
            antialias=options.antialias and tool != "pencil", last=None)
        self.stroke_to(position)

    def stroke_to(self, position):
        gesture, doc = self.gesture, self.doc
        point = snap_center(position) if gesture.tool == "pencil" else position
        target = gesture.layer if gesture.layer is not None else doc.image
        painter = QPainter(target)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, gesture.antialias)
        if gesture.layer is None and doc.selection is not None:
            painter.setClipPath(doc.selection.path)
        if gesture.tool == "eraser":
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
            color = QColor(0, 0, 0, round(255 * gesture.opacity))
        else:
            color = QColor(gesture.color)
            if gesture.layer is None:
                color = with_alpha(color, gesture.opacity)
        cap = Qt.PenCapStyle.SquareCap if gesture.tool == "pencil" else Qt.PenCapStyle.RoundCap
        painter.setPen(QPen(color, gesture.width, Qt.PenStyle.SolidLine, cap, Qt.PenJoinStyle.RoundJoin))
        if gesture.last is None:
            painter.drawPoint(point)
            dirty = QRectF(point, point)
        else:
            painter.drawLine(gesture.last, point)
            dirty = QRectF(gesture.last, point).normalized()
        painter.end()
        gesture.last = point
        pad = gesture.width + 2
        view = self.to_view_transform().mapRect(dirty.adjusted(-pad, -pad, pad, pad))
        self.viewport().update(view.toAlignedRect())

    def finish_paint(self, gesture):
        doc = self.doc
        if gesture.layer is not None:
            painter = QPainter(doc.image)
            if doc.selection is not None:
                painter.setClipPath(doc.selection.path)
            painter.setOpacity(gesture.opacity)
            painter.drawImage(0, 0, gesture.layer)
            painter.end()
        doc.push(PAINT_LABELS[gesture.tool])

    def press_shape(self, position, left):
        self.prepare()
        options = self.options
        main, alt = (options.primary, options.secondary) if left else (options.secondary, options.primary)
        start = snap_center(position)
        self.gesture = SimpleNamespace(
            kind="shape", shape=self.tool, a=start, b=QPointF(start), main=QColor(main), alt=QColor(alt),
            width=options.width, opacity=options.opacity,
            button=Qt.MouseButton.LeftButton if left else Qt.MouseButton.RightButton)

    def finish_shape(self, gesture):
        if gesture.a == gesture.b:
            return
        options = self.options

        def draw(painter):
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, options.antialias)
            draw_shape(painter, gesture.shape, gesture.a, gesture.b, gesture.main, gesture.alt,
                       gesture.width, options.fill_mode, gesture.opacity)
        self.doc.paint(SHAPE_LABELS[gesture.shape], draw, antialias=options.antialias)

    def pick(self, position):
        color = self.doc.sample(math.floor(position.x()), math.floor(position.y()))
        if color is not None:
            self.color_picked.emit(color, self.gesture.primary)

    # ---------------------------------------------------------- выделение
    def press_select(self, event, position):
        doc = self.doc
        left = event.button() == Qt.MouseButton.LeftButton
        if not left:
            return
        self.prepare(keep_float=False)
        handle = self.handle_at(event.position())
        if handle is not None and not event.modifiers():
            self.gesture = SimpleNamespace(kind="select", mode="resize", handle=handle, base=doc.selection,
                                           rect=QRectF(doc.selection.rect), button=event.button(),
                                           shape=doc.selection.shape, start=None, moved=True)
            return
        modifiers = event.modifiers()
        mode = "add" if modifiers & Qt.KeyboardModifier.ControlModifier else \
            "subtract" if modifiers & Qt.KeyboardModifier.AltModifier else "replace"
        start = snap_grid(self.clamp(position))
        self.gesture = SimpleNamespace(kind="select", mode=mode, base=doc.selection, start=start, moved=False,
                                       shape="ellipse" if self.tool == "select_ellipse" else "rect",
                                       button=event.button(), rect=QRectF(start, start))

    def drag_select(self, position, modifiers):
        gesture = self.gesture
        point = snap_grid(self.clamp(position))
        if gesture.mode == "resize":
            hx, hy = gesture.handle
            rect = QRectF(gesture.rect)
            if hx < 0:
                rect.setLeft(point.x())
            elif hx > 0:
                rect.setRight(point.x())
            if hy < 0:
                rect.setTop(point.y())
            elif hy > 0:
                rect.setBottom(point.y())
        else:
            end = constrain("rect", gesture.start, point) if modifiers & Qt.KeyboardModifier.ShiftModifier else point
            end = self.clamp(end)
            rect = QRectF(gesture.start, end)
            gesture.moved = gesture.moved or (abs(end.x() - gesture.start.x()) >= 1
                                              or abs(end.y() - gesture.start.y()) >= 1)
        rect = rect.normalized()
        gesture.rect = rect
        if rect.width() < 1 or rect.height() < 1:
            self.doc.set_selection_live(None if gesture.mode in ("replace", "resize") else gesture.base)
            return
        fresh = Selection.from_rect(rect, gesture.shape)
        if gesture.mode == "add" and gesture.base is not None:
            fresh = gesture.base.united(fresh)
        elif gesture.mode == "subtract" and gesture.base is not None:
            fresh = gesture.base.subtracted(fresh)
        self.doc.set_selection_live(fresh)

    def finish_select(self, gesture):
        doc = self.doc
        if gesture.mode != "resize" and not gesture.moved:
            doc.set_selection_live(gesture.base)
            if gesture.mode == "replace" and gesture.base is not None:
                doc.deselect()
            return
        if doc.selection is gesture.base:
            return
        doc.push("Выделение" if gesture.mode != "resize" else "Изменение выделения")

    # ---------------------------------------------------------- перемещение
    def press_move(self, position, left):
        doc = self.doc
        if left:
            self.prepare(keep_float=True)
            selection = doc.selection
            if doc.floating is not None:
                area = QRectF(doc.floating.pos, doc.floating.image.size())
                inside = area.contains(position) and (selection is None or selection.path.contains(position))
            else:
                inside = selection is None or selection.path.contains(position)
            if not inside or not doc.lift_selection():
                return
            self.gesture = SimpleNamespace(kind="move", start=position, origin=QPoint(doc.floating.pos),
                                           button=Qt.MouseButton.LeftButton)
        elif doc.selection is not None and doc.floating is None:
            self.gesture = SimpleNamespace(kind="move_selection", start=position, base=doc.selection,
                                           button=Qt.MouseButton.RightButton)
