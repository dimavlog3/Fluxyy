"""Плавные анимации интерфейса: переходы страниц, hover, прогресс, появление."""

from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QPoint, QPropertyAnimation, QTimer,
    QVariantAnimation, Qt,
)
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame, QGraphicsOpacityEffect, QProgressBar, QPushButton, QStackedWidget, QWidget,
)

PAGE_MS = 220
HOVER_MS = 140


def fade_in(widget, duration=PAGE_MS, slide=14, delay=0):
    """Плавное появление виджета: прозрачность 0→1 и лёгкий сдвиг справа."""
    old = getattr(widget, "_fade_anim", None)
    if old is not None:
        old.stop()
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    end = widget.pos()
    group = QVariantAnimation(widget)
    group.setDuration(duration)
    group.setStartValue(0.0)
    group.setEndValue(1.0)
    group.setEasingCurve(QEasingCurve.Type.OutCubic)

    def step(value):
        effect.setOpacity(float(value))
        if slide:
            widget.move(end + QPoint(round(slide * (1.0 - float(value))), 0))

    def finish():
        widget.setGraphicsEffect(None)
        if slide:
            widget.move(end)
        widget._fade_anim = None

    group.valueChanged.connect(step)
    group.finished.connect(finish)
    widget._fade_anim = group
    if delay:
        QTimer.singleShot(delay, lambda: group.start() if widget._fade_anim is group else None)
    else:
        group.start()


def stagger(widgets, step=35, duration=260, slide=0):
    for index, widget in enumerate(widgets):
        fade_in(widget, duration=duration, slide=slide, delay=index * step)


class FadeStack(QStackedWidget):
    """QStackedWidget, который плавно показывает новую страницу."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(self._animate)
        self._ready = False
        QTimer.singleShot(0, lambda: setattr(self, "_ready", True))

    def _animate(self, _index):
        widget = self.currentWidget()
        if widget is not None and self._ready and self.isVisible():
            # вход на страницу: сдвиг справа; возврат на первую страницу (меню): слева
            fade_in(widget, slide=-14 if self.currentIndex() == 0 else 14)


class Glow(QWidget):
    """Полупрозрачная подсветка поверх кнопки или карточки с плавным hover/pressed."""

    def __init__(self, owner, radius):
        super().__init__(owner)
        self.owner = owner
        self.radius = radius
        self.hover = 0.0
        self.press = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.hover_anim = self._make("hover")
        self.press_anim = self._make("press")
        owner.installEventFilter(self)
        self.setGeometry(owner.rect())
        self.raise_()
        self.show()

    def _make(self, name):
        anim = QVariantAnimation(self)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.valueChanged.connect(lambda v: (setattr(self, name, float(v)), self.update()))
        return anim

    def _go(self, anim, current, target, ms):
        anim.stop()
        anim.setDuration(ms)
        anim.setStartValue(current)
        anim.setEndValue(target)
        anim.start()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.Resize:
            self.setGeometry(self.owner.rect())
        elif kind == QEvent.Type.Enter:
            self._go(self.hover_anim, self.hover, 1.0, HOVER_MS)
        elif kind == QEvent.Type.Leave:
            self._go(self.hover_anim, self.hover, 0.0, HOVER_MS * 2)
            self._go(self.press_anim, self.press, 0.0, HOVER_MS)
        elif kind == QEvent.Type.MouseButtonPress:
            self._go(self.press_anim, self.press, 1.0, 70)
        elif kind == QEvent.Type.MouseButtonRelease:
            self._go(self.press_anim, self.press, 0.0, 200)
        elif kind == QEvent.Type.EnabledChange and not self.owner.isEnabled():
            self.hover = self.press = 0.0
            self.update()
        elif kind in (QEvent.Type.ChildAdded, QEvent.Type.Show):
            self.raise_()
        return False

    def paintEvent(self, _event):
        if not self.owner.isEnabled():
            return
        accent = bool(self.owner.property("accent"))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if self.hover > 0.001:
            painter.setBrush(QColor(255, 255, 255, round(self.hover * (30 if accent else 16))))
            painter.drawRoundedRect(self.rect(), self.radius, self.radius)
        if self.press > 0.001:
            painter.setBrush(QColor(0, 0, 0, round(self.press * 46)))
            painter.drawRoundedRect(self.rect(), self.radius, self.radius)


class GlowInstaller(QWidget):
    """Глобальный фильтр: сам подключает Glow ко всем кнопкам и карточкам навигации."""

    def __init__(self, app):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        app.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and not obj.property("_glow"):
            if isinstance(obj, QPushButton) and obj.objectName() not in ("imageRemove",):
                obj.setProperty("_glow", True)
                Glow(obj, 8)
            elif isinstance(obj, QFrame) and obj.objectName() == "navigationCard":
                obj.setProperty("_glow", True)
                Glow(obj, 12)
        return False


class SmoothProgressBar(QProgressBar):
    """Прогресс-бар, который плавно догоняет значение, а не прыгает."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._target = 0
        self._anim = QPropertyAnimation(self, b"shown", self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_shown(self):
        return super().value()

    def _set_shown(self, value):
        super().setValue(int(value))

    from PySide6.QtCore import Property as _Property
    shown = _Property(int, _get_shown, _set_shown)

    def value(self):
        return self._target

    def setValue(self, value):
        value = int(value)
        current = super().value()
        self._target = value
        self._anim.stop()
        if value <= current or not self.isVisible():
            super().setValue(value)
            return
        span = max(1, self.maximum() - self.minimum())
        self._anim.setDuration(int(180 + 320 * min(1.0, (value - current) / span)))
        self._anim.setStartValue(current)
        self._anim.setEndValue(value)
        self._anim.start()

    def reset(self):
        self._anim.stop()
        self._target = 0
        super().reset()

    def setRange(self, low, high):
        self._anim.stop()
        super().setRange(low, high)
