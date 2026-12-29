# animated_tab_bar.py - Tab bar with stable tab widths and a sliding underline.
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Slot,
)
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QStyle, QStyleOptionTab, QTabBar

from ui import utils as ui_utils
from ui.styles.tokens import get_theme_palette

if TYPE_CHECKING:
    from PySide6.QtGui import QPaintEvent
    from PySide6.QtWidgets import QWidget

    from ui.styles.theme_manager import ThemeManager

_UNDERLINE_HEIGHT = 2.0
_SLIDE_DURATION_MS = 240


class AnimatedTabBar(QTabBar):
    """A QTabBar whose underline slides to the selected tab.

    Every tab reserves the width of its bold selected label, so selecting a tab
    does not move its neighbours.
    """

    def __init__(
        self, theme_manager: ThemeManager, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.theme_manager = theme_manager
        self._underline = QRectF()

        self._slide = QVariantAnimation(self)
        self._slide.setDuration(_SLIDE_DURATION_MS)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.valueChanged.connect(self._on_slide_value)

        self.currentChanged.connect(self._on_current_changed)

    def underline_rect(self) -> QRectF:
        return QRectF(self._underline)

    def is_animating(self) -> bool:
        return self._slide.state() == QAbstractAnimation.State.Running

    def _target_underline(self) -> QRectF:
        tab = QRectF(self.tabRect(self.currentIndex()))
        if tab.isEmpty():
            return QRectF()
        return QRectF(
            tab.left(),
            tab.bottom() - _UNDERLINE_HEIGHT,
            tab.width(),
            _UNDERLINE_HEIGHT,
        )

    def _tab_width(self, index: int, *, selected: bool) -> int:
        option = QStyleOptionTab()
        option.initFrom(self)
        option.shape = self.shape()
        option.text = self.tabText(index)
        option.state &= ~QStyle.StateFlag.State_HasFocus
        if selected:
            option.state |= QStyle.StateFlag.State_Selected
        return (
            self.style()
            .sizeFromContents(
                QStyle.ContentsType.CT_TabBarTab, option, QSize(0, 0), self
            )
            .width()
        )

    def tabSizeHint(self, index: int) -> QSize:
        hint = super().tabSizeHint(index)
        if index != self.currentIndex():
            reserve = self._tab_width(index, selected=True) - self._tab_width(
                index, selected=False
            )
            hint.setWidth(hint.width() + max(0, reserve))
        return hint

    def tabLayoutChange(self) -> None:
        super().tabLayoutChange()
        self._slide.stop()
        self._underline = self._target_underline()
        self.update()

    @Slot(int)
    def _on_current_changed(self, _index: int) -> None:
        target = self._target_underline()
        self._slide.stop()
        if (
            not self.isVisible()
            or self._underline.isEmpty()
            or ui_utils.prefers_reduced_motion()
        ):
            self._underline = target
            self.update()
            return
        self._slide.setStartValue(QRectF(self._underline))
        self._slide.setEndValue(target)
        self._slide.start()

    @Slot(object)
    def _on_slide_value(self, value: object) -> None:
        if isinstance(value, QRectF):
            self._underline = QRectF(value)
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._underline.isEmpty():
            return
        palette = get_theme_palette(self.theme_manager.current_theme)
        radius = _UNDERLINE_HEIGHT / 2
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(palette.accent))
            painter.drawRoundedRect(self._underline, radius, radius)
