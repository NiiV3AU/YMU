# sidebar_indicator.py - Animated sliding indicator pill for the sidebar.
from typing import TYPE_CHECKING

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRectF,
    Qt,
    Slot,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent
from PySide6.QtWidgets import QAbstractButton, QWidget

from ui import utils as ui_utils
from ui.styles.tokens import RADIUS_MD, get_theme_palette

if TYPE_CHECKING:
    from ui.styles.theme_manager import ThemeManager


class SidebarIndicator(QWidget):
    """An animated pill-shaped indicator that slides along the Y-axis to highlight
    the currently active sidebar navigation button.

    Renders a subtle background capsule and a bright green accent pill on the
    leading edge (respecting LTR/RTL layout direction).
    """

    def __init__(
        self,
        parent: QWidget,
        theme_manager: "ThemeManager",
        duration: int = 240,
        easing_curve: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
    ):
        super().__init__(parent)
        self.setObjectName("SidebarIndicator")
        self.theme_manager = theme_manager
        self._duration = duration
        self._easing_curve = easing_curve
        self._current_button: QAbstractButton | None = None

        self._bg_color = QColor()
        self._accent_color = QColor()
        self._bg_path = QPainterPath()
        self._bg_path.setCachingEnabled(True)
        self._pill_rect = QRectF()
        self._apply_theme_colors(self.theme_manager.current_theme)
        self._rebuild_geometry_cache()

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(self._duration)
        self._anim.setEasingCurve(self._easing_curve)

        self.theme_manager.themeChanged.connect(self._on_theme_changed)

    def _apply_theme_colors(self, theme: str) -> None:
        pal = get_theme_palette(theme)
        self._bg_color = QColor(pal.bg_indicator)
        self._accent_color = QColor(pal.accent)

    def _rebuild_geometry_cache(self) -> None:
        path = QPainterPath()
        path.setCachingEnabled(True)
        path.addRoundedRect(QRectF(self.rect()), float(RADIUS_MD), float(RADIUS_MD))
        self._bg_path = path

        bar_w = 4.0
        bar_h = 24.0
        bar_y = (self.height() - bar_h) / 2.0
        bar_x = float(self.width() - bar_w - 4.0) if self.isRightToLeft() else 4.0
        self._pill_rect = QRectF(bar_x, bar_y, bar_w, bar_h)

    @Slot(str)
    def _on_theme_changed(self, theme: str):
        self._apply_theme_colors(theme)
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rebuild_geometry_cache()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LayoutDirectionChange:
            self._rebuild_geometry_cache()
            self.update()

    def is_animating(self) -> bool:
        return self._anim.state() == QPropertyAnimation.State.Running

    def current_button(self) -> QAbstractButton | None:
        return self._current_button

    def move_to_button(self, button: QAbstractButton | None, animate: bool = True):
        """Animates or instantly snaps the indicator to the target button's geometry."""
        if not button:
            return

        self._current_button = button
        geom = button.geometry()

        # Match size of target button
        self.resize(geom.size())

        target_pos = geom.topLeft()
        if (
            not animate
            or not self.isVisible()
            or self.pos() == target_pos
            or ui_utils.prefers_reduced_motion()
        ):
            self._anim.stop()
            self.move(target_pos)
            return

        self._anim.stop()
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(target_pos)
        self._anim.start()

    def sync_to_current(self):
        """Immediately snaps to the current button without animation."""
        if self._current_button:
            self.move_to_button(self._current_button, animate=False)

    def paintEvent(self, event: QPaintEvent):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

            # Capsule background
            painter.setBrush(self._bg_color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPath(self._bg_path)

            # Leading green accent pill
            painter.setBrush(self._accent_color)
            painter.drawRoundedRect(self._pill_rect, 2.0, 2.0)
