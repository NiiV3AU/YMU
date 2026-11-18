# animated_stacked_widget.py - Smooth animated transitions for stacked widgets.
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtWidgets import QStackedWidget, QWidget
from shiboken6 import Shiboken

from ui import utils as ui_utils

if TYPE_CHECKING:
    from typing import Any


class AnimatedStackedWidget(QStackedWidget):
    """QStackedWidget that animates transitions between pages.

    Supports directional sliding (vertical or horizontal) with cubic easing.
    Handles rapid navigation, window resizing, and preserves geometry and
    layout hierarchy.
    """

    animationStarted = Signal(int, int)  # from_index, to_index
    animationFinished = Signal(int)  # current_index

    def __init__(
        self,
        parent: QWidget | None = None,
        duration: int = 240,
        orientation: Qt.Orientation = Qt.Orientation.Vertical,
        easing_curve: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
    ):
        super().__init__(parent)
        self._duration = duration
        self._orientation = orientation
        self._easing_curve = easing_curve

        self._anim_group = QParallelAnimationGroup(self)
        self._anim_group.finished.connect(self._on_animation_finished)

        self._anim_curr = QPropertyAnimation(self)
        self._anim_curr.setPropertyName(b"pos")
        self._anim_next = QPropertyAnimation(self)
        self._anim_next.setPropertyName(b"pos")
        self._anim_group.addAnimation(self._anim_curr)
        self._anim_group.addAnimation(self._anim_next)

        self._is_animating = False
        self._prev_widget: QWidget | None = None
        self._next_widget: QWidget | None = None

    @property
    def duration(self) -> int:
        return self._duration

    @duration.setter
    def duration(self, value: int):
        self._duration = max(50, value)

    @property
    def orientation(self) -> Qt.Orientation:
        return self._orientation

    @orientation.setter
    def orientation(self, value: Qt.Orientation):
        self._orientation = value

    @property
    def easing_curve(self) -> QEasingCurve.Type:
        return self._easing_curve

    @easing_curve.setter
    def easing_curve(self, value: QEasingCurve.Type):
        self._easing_curve = value

    def is_animating(self) -> bool:
        return self._is_animating

    def _compute_slide_positions(
        self, curr_idx: int, next_idx: int
    ) -> tuple[QPoint, QPoint]:
        width = self.width()
        height = self.height()
        if self._orientation == Qt.Orientation.Vertical:
            offset_y = height if next_idx > curr_idx else -height
            return QPoint(0, offset_y), QPoint(0, -offset_y)
        is_rtl = self.isRightToLeft()
        offset_x = (
            -width
            if (next_idx > curr_idx and is_rtl) or (next_idx < curr_idx and not is_rtl)
            else width
        )
        return QPoint(offset_x, 0), QPoint(-offset_x, 0)

    @Slot(QWidget)
    def setCurrentWidget(self, widget: QWidget):
        """Switches to the given widget, animating if visible."""
        index = self.indexOf(widget)
        if index != -1:
            self.setCurrentIndex(index)

    @Slot(int)
    def setCurrentIndex(self, index: int):
        """Switches to the page at index, animating if visible and motion is allowed."""
        if index < 0 or index >= self.count():
            return

        # Interrupted animation: cancel previous and finalize target
        if self._is_animating:
            self._anim_group.stop()
            self._cleanup_transition()

        if index == self.currentIndex():
            return

        # Instant switch when hidden, reduced motion, initial load, or single child
        if (
            not self.isVisible()
            or self.count() <= 1
            or ui_utils.prefers_reduced_motion()
        ):
            super().setCurrentIndex(index)
            return

        curr_idx = self.currentIndex()
        w_curr = self.currentWidget()
        w_next = self.widget(index)
        if (
            w_curr is None
            or w_next is None
            or not Shiboken.isValid(w_curr)
            or not Shiboken.isValid(w_next)
        ):
            super().setCurrentIndex(index)
            return

        self._prev_widget = w_curr
        self._next_widget = w_next
        self._is_animating = True

        w_next.setGeometry(0, 0, self.width(), self.height())
        start_pos_next, end_pos_curr = self._compute_slide_positions(curr_idx, index)

        w_next.move(start_pos_next)
        w_next.show()
        w_next.raise_()

        self._anim_curr.setTargetObject(w_curr)
        self._anim_curr.setDuration(self._duration)
        self._anim_curr.setEasingCurve(self._easing_curve)
        self._anim_curr.setStartValue(QPoint(0, 0))
        self._anim_curr.setEndValue(end_pos_curr)

        self._anim_next.setTargetObject(w_next)
        self._anim_next.setDuration(self._duration)
        self._anim_next.setEasingCurve(self._easing_curve)
        self._anim_next.setStartValue(start_pos_next)
        self._anim_next.setEndValue(QPoint(0, 0))

        self.animationStarted.emit(curr_idx, index)
        self._anim_group.start()

    @Slot()
    def _on_animation_finished(self):
        self._cleanup_transition()
        self.animationFinished.emit(self.currentIndex())

    def _cleanup_transition(self):
        next_widget = self._next_widget
        prev_widget = self._prev_widget
        self._next_widget = None
        self._prev_widget = None

        # PySide6 stubs omit Optional on setTargetObject even though Qt accepts nullptr.
        self._anim_curr.setTargetObject(cast("Any", None))
        self._anim_next.setTargetObject(cast("Any", None))

        if next_widget is not None and Shiboken.isValid(next_widget):
            target_idx = self.indexOf(next_widget)
            if target_idx != -1:
                super().setCurrentIndex(target_idx)

        if (
            prev_widget is not None
            and Shiboken.isValid(prev_widget)
            and prev_widget is not self.currentWidget()
        ):
            prev_widget.hide()
            prev_widget.move(0, 0)

        curr_widget = self.currentWidget()
        if curr_widget is not None and Shiboken.isValid(curr_widget):
            curr_widget.setGeometry(self.rect())

        self._is_animating = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._is_animating:
            curr = self.currentWidget()
            if curr is not None and Shiboken.isValid(curr):
                curr.setGeometry(self.rect())
            return

        prev_w = self._prev_widget
        next_w = self._next_widget
        if (
            prev_w is None
            or next_w is None
            or not Shiboken.isValid(prev_w)
            or not Shiboken.isValid(next_w)
        ):
            self._anim_group.stop()
            self._cleanup_transition()
            return

        prev_w.resize(self.size())
        next_w.resize(self.size())
        prev_idx = self.indexOf(prev_w)
        next_idx = self.indexOf(next_w)
        if prev_idx != -1 and next_idx != -1:
            start_pos_next, end_pos_curr = self._compute_slide_positions(
                prev_idx, next_idx
            )
            self._anim_curr.setEndValue(end_pos_curr)
            self._anim_next.setStartValue(start_pos_next)
