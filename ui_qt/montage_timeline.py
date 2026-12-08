import json
import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QMenu

from core.timeline_model import EditError
from ui_qt.theme import COLORS


MEDIA_MIME = "application/x-converter-media"
GUTTER = 112
RULER = 30


class TimelineWidget(QAbstractScrollArea):
    cursor_changed = Signal(float)
    selection_changed = Signal()
    interaction_started = Signal()
    edited = Signal()
    preview_changed = Signal()
    status = Signal(str)
    media_dropped = Signal(list, object, float)
    delete_track = Signal(object)

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.cursor = 0.0
        self.selected = None
        self.marked = set()
        self.fps = 30
        self.snap = True
        self.zoom = 85
        self.snap_at = None
        self.drag = None
        self.scrubbing = False
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.viewport().setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Таймлайн")
        self.setMinimumHeight(155)
        self.update_extents()

    def tracks(self):
        top = RULER
        for track in self.project.lanes("V") + self.project.lanes("A"):
            height = 28 if track in self.project.collapsed_tracks else 49
            yield track, top - self.verticalScrollBar().value(), height
            top += height

    def x_at(self, seconds):
        return GUTTER + seconds * self.zoom - self.horizontalScrollBar().value()

    def time_at(self, x):
        return max(0.0, (x - GUTTER + self.horizontalScrollBar().value()) / self.zoom)

    def update_extents(self):
        width = max(self.viewport().width() - GUTTER, 1)
        duration = max(self.project.duration() + 2, self.cursor + 1)
        self.horizontalScrollBar().setPageStep(width)
        self.horizontalScrollBar().setRange(0, max(0, round(duration * self.zoom) - width))
        height = sum(row[2] for row in self.tracks())
        available = max(self.viewport().height() - RULER, 1)
        self.verticalScrollBar().setPageStep(available)
        self.verticalScrollBar().setRange(0, max(0, height - available))
        self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_extents()

    def scrollContentsBy(self, dx, dy):
        self.viewport().update()

    def clip_rect(self, clip, top, height):
        return QRectF(self.x_at(clip.start), top + 4, max(2, clip.length * self.zoom), height - 8)

    def paintEvent(self, event):
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.viewport().width(), self.viewport().height()
        p.fillRect(self.viewport().rect(), QColor(COLORS["timeline"]))
        rows = list(self.tracks())
        locations = {track: (top, height) for track, top, height in rows}
        enabled = self.project.audible_tracks()
        p.save()
        p.setClipRect(QRectF(GUTTER, RULER, max(0, w - GUTTER), max(0, h - RULER)))
        for i, (_, top, height) in enumerate(rows):
            p.fillRect(QRectF(GUTTER, top, w - GUTTER, height),
                       QColor(COLORS["track_even" if i % 2 == 0 else "track_odd"]))
            p.setPen(QColor(COLORS["divider"]))
            p.drawLine(QPointF(GUTTER, top + height), QPointF(w, top + height))
        for index, clip in enumerate(self.project.clips):
            track = (clip.kind, clip.lane)
            rect = self.clip_rect(clip, *locations[track])
            if not rect.intersects(QRectF(GUTTER, RULER, w - GUTTER, h - RULER)):
                continue
            color = "muted" if track not in enabled or clip.muted else "video" if clip.kind == "V" else "audio"
            border = "accent" if index == self.selected else "marquee" if index in self.marked else color
            p.setPen(QPen(QColor(COLORS[border]), 1.5))
            p.setBrush(QColor(COLORS[color]))
            p.drawRoundedRect(rect, 5, 5)
            if rect.width() > 19:
                p.setPen(QColor(COLORS["track_text"]))
                label = p.fontMetrics().elidedText(clip.title or Path(clip.path).name,
                                                   Qt.TextElideMode.ElideRight, int(rect.width() - 16))
                p.drawText(rect.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, label)
            if rect.width() > 34:
                p.setPen(QColor(COLORS["trim"]))
                for x in (rect.left() + 4, rect.right() - 4):
                    p.drawLine(QPointF(x, rect.center().y() - 4), QPointF(x, rect.center().y() + 4))
                p.setPen(QColor(COLORS["fade"]))
                p.drawLine(QPointF(rect.left()+2, rect.top()+8),
                           QPointF(rect.left()+min(rect.width()/2, clip.fade_in*self.zoom+8), rect.top()+2))
                p.drawLine(QPointF(rect.right()-min(rect.width()/2, clip.fade_out*self.zoom+8), rect.top()+2),
                           QPointF(rect.right()-2, rect.top()+8))
            p.setPen(QPen(QColor(COLORS["keyframe"]), 4))
            for time in {key[1] for key in clip.keys}:
                if 0 <= time - clip.effect_offset <= clip.length:
                    p.drawPoint(QPointF(self.x_at(clip.start + time - clip.effect_offset), rect.bottom() - 6))
        p.restore()
        p.fillRect(QRectF(0, 0, w, RULER), QColor(COLORS["ruler"]))
        p.save()
        p.setClipRect(QRectF(GUTTER, 0, w - GUTTER, h))
        tick = next((v for v in (.25, .5, 1, 2, 5, 10, 30) if v * self.zoom >= 72), 60)
        first = math.floor(self.time_at(GUTTER) / tick)
        for i in range(first, math.ceil(self.time_at(w) / tick) + 1):
            sec = i * tick
            x = self.x_at(sec)
            p.setPen(QColor(COLORS["tick"]))
            p.drawLine(QPointF(x, RULER-7), QPointF(x, RULER))
            text = f"{int(sec)//60}:{sec%60:04.1f}" if tick < 1 else f"{int(sec)//60}:{int(sec)%60:02d}"
            p.drawText(QPointF(x + 4, 17), text)
        marks = [(value, "◆", "marker") for value in self.project.markers]
        marks.extend(((self.project.in_point, "In", "range"), (self.project.out_point, "Out", "range"),
                      (self.snap_at, "", "snap"), (self.cursor, "", "playhead")))
        for value, label, color in marks:
            if value is not None:
                x = self.x_at(value)
                p.setPen(QPen(QColor(COLORS[color]), 2 if color == "playhead" else 1))
                p.drawLine(QPointF(x, 20), QPointF(x, h))
                if label:
                    p.drawText(QPointF(x + 3, 26), label)
        p.restore()
        p.fillRect(QRectF(0, RULER, GUTTER, max(0, h-RULER)), QColor(COLORS["track_header"]))
        p.save()
        p.setClipRect(QRectF(0, RULER, GUTTER, max(0, h-RULER)))
        for track, top, height in rows:
            p.setPen(QColor(COLORS["header_text"]))
            p.drawText(QRectF(8, top, 36, height), Qt.AlignmentFlag.AlignVCenter, f"{track[0]}{track[1]}")
            for i, flag in enumerate("MSL"):
                rect = QRectF(43 + i * 22, top + (height - 20)/2, 19, 20)
                p.setBrush(QColor(COLORS["flag_on" if flag in self.project.track_flags.get(track, ()) else "flag_off"]))
                p.setPen(QColor(COLORS["flag_border"]))
                p.drawRoundedRect(rect, 4, 4)
                p.setPen(QColor(COLORS["flag_text"]))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, flag)
        p.restore()

    def track_at(self, y):
        return next((track for track, top, height in self.tracks() if RULER <= y and top <= y < top+height), None)

    def hit(self, point):
        for track, top, height in self.tracks():
            if top <= point.y() < top + height:
                for index in reversed(range(len(self.project.clips))):
                    c = self.project.clips[index]
                    if (c.kind, c.lane) == track and self.clip_rect(c, top, height).contains(point):
                        return index, self.clip_rect(c, top, height)
        return None, None

    def select(self, index=None, keep=False):
        self.selected = index
        if not keep:
            self.marked = set() if index is None else set(self.project.members(index, self.project.clips))
        self.selection_changed.emit()
        self.viewport().update()

    def set_cursor(self, value):
        self.cursor = max(0, value)
        self.cursor_changed.emit(self.cursor)
        self.update_extents()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.interaction_started.emit()
        point = event.position()
        self.setFocus()
        if point.x() < GUTTER:
            track = self.track_at(point.y())
            column = int((point.x() - 43) // 22)
            if track and 0 <= column < 3:
                flag = "MSL"[column]
                self.project.toggle_track(track, flag, flag not in self.project.track_flags.get(track, ()))
                self.edited.emit()
            return
        if point.y() < RULER:
            self.scrubbing = True
            self.set_cursor(self.time_at(point.x()))
            return
        index, rect = self.hit(point)
        if index is None:
            self.select()
            self.set_cursor(self.time_at(point.x()))
            return
        members = set(self.project.members(index, self.project.clips))
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.marked.symmetric_difference_update(members)
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.marked.update(members)
        elif index not in self.marked:
            self.marked = members
        if index not in self.marked:
            self.select(next(iter(self.marked), None), keep=True)
            return
        self.select(index, keep=True)
        left, right = point.x()-rect.left(), rect.right()-point.x()
        handle = min(8, rect.width()/4)
        mode = "left" if left < handle else "right" if right < handle else "move"
        if rect.width() > 34 and point.y() <= rect.top()+9:
            if left < 15:
                mode = "fade_in"
            elif right < 15:
                mode = "fade_out"
        target = sorted(self.marked if mode == "move" else members)
        try:
            self.project.require_editable(target)
        except EditError as error:
            self.status.emit(str(error))
            return
        original = self.project.clips.copy()
        copied = mode == "move" and bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if copied:
            self.project.duplicate_for_drag(target)
            index = len(original) + target.index(index)
            target = list(range(len(original), len(self.project.clips)))
            self.marked = set(target)
            self.select(index, keep=True)
        self.drag = (index, point.x(), mode, self.project.clips.copy(), target, original, copied)

    def mouseMoveEvent(self, event):
        point = event.position()
        if self.scrubbing:
            self.set_cursor(self.time_at(point.x()))
        if self.drag is None:
            return
        index, x, mode, before, members, _, _ = self.drag
        delta = (point.x() - x) / self.zoom
        clip = before[index]
        self.snap_at = None
        if self.snap and mode in ("left", "right", "move") and abs(point.x()-x) >= 1:
            targets = [self.cursor, *self.project.markers]
            targets.extend(edge for i, c in enumerate(before) if i not in members for edge in (c.start, c.end))
            edges = (clip.start, clip.end) if mode == "move" else (clip.end if mode == "right" else clip.start,)
            offset, at = min(((at - (edge+delta), at) for at in targets for edge in edges), key=lambda item: abs(item[0]))
            if abs(offset)*self.zoom <= 8:
                delta += offset
                self.snap_at = at
            else:
                self.snap_at = round((edges[0]+delta)*self.fps)/self.fps
                delta = self.snap_at - edges[0]
        actual = self.project.drag_clips(index, mode, before, members, delta, self.fps, self.track_at(point.y()))
        if abs(actual-delta) > 1e-6:
            self.snap_at = None
        self.viewport().update()
        self.preview_changed.emit()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mouseReleaseEvent(event)
        self.scrubbing = False
        if self.drag:
            _, _, _, before, _, original, copied = self.drag
            self.drag = None
            self.snap_at = None
            if copied and before == self.project.clips:
                self.project.restore_clips(original)
                self.select()
            elif self.project.commit(original):
                self.edited.emit()
            self.update_extents()

    def set_zoom(self, value, anchor=None):
        anchor = GUTTER if anchor is None else max(GUTTER, anchor)
        at = self.time_at(anchor)
        self.zoom = min(500, max(20, value))
        self.update_extents()
        self.horizontalScrollBar().setValue(round(GUTTER + at*self.zoom - anchor))

    zoom_changed = Signal(int)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            steps = event.angleDelta().y()/120
            self.set_zoom(round(self.zoom * 1.2**steps), event.position().x())
            self.zoom_changed.emit(self.zoom)
            event.accept()
        else:
            super().wheelEvent(event)

    def contextMenuEvent(self, event):
        track = self.track_at(event.pos().y()) if event.pos().x() < GUTTER else None
        if track:
            menu = QMenu(self)
            collapse = menu.addAction("Свернуть / развернуть")
            delete = menu.addAction("Удалить дорожку")
            chosen = menu.exec(event.globalPos())
            if chosen == collapse:
                self.project.toggle_collapsed(track)
                self.edited.emit()
            elif chosen == delete:
                self.delete_track.emit(track)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MEDIA_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasFormat(MEDIA_MIME):
            try:
                paths = json.loads(bytes(event.mimeData().data(MEDIA_MIME)))
            except (ValueError, TypeError):
                return
            if isinstance(paths, list) and all(isinstance(path, str) for path in paths):
                self.media_dropped.emit(paths, self.track_at(event.position().y()), self.time_at(event.position().x()))
                event.acceptProposedAction()
