# theme_crossfade.py - Fades the previous look out after a theme switch.
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, Qt, QVariantAnimation, Slot
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from ui import utils as ui_utils

if TYPE_CHECKING:
    from PySide6.QtGui import QPaintEvent, QPixmap

_FADE_DURATION_MS = 180


class ThemeCrossfade(QWidget):
    """Covers a window with a snapshot of its current look and fades it out on demand."""

    def __init__(self, window: QWidget, snapshot: QPixmap) -> None:
        super().__init__(window)
        self._snapshot = snapshot
        self._opacity = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(window.rect())

        self._fade = QVariantAnimation(self)
        self._fade.setDuration(_FADE_DURATION_MS)
        self._fade.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.valueChanged.connect(self._on_fade_value)
        self._fade.finished.connect(self.discard)

    @classmethod
    def cover(cls, window: QWidget) -> ThemeCrossfade | None:
        """Freezes the current look on top of the window, or returns None if no fade is wanted."""
        if not window.isVisible() or ui_utils.prefers_reduced_motion():
            return None
        snapshot = window.grab()
        for running in window.findChildren(ThemeCrossfade):
            running.discard()
        overlay = cls(window, snapshot)
        overlay.show()
        overlay.raise_()
        return overlay

    def fade_out(self) -> None:
        self._fade.start()

    @Slot()
    def discard(self) -> None:
        if self._fade.state() == QAbstractAnimation.State.Running:
            self._fade.stop()
        self.hide()
        self.deleteLater()

    @Slot(object)
    def _on_fade_value(self, value: object) -> None:
        if isinstance(value, float):
            self._opacity = value
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        with QPainter(self) as painter:
            painter.setOpacity(self._opacity)
            painter.drawPixmap(0, 0, self._snapshot)
