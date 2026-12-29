# buttons.py - Stateful and animated UI buttons.
from typing import TYPE_CHECKING

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QColor,
    QEnterEvent,
    QFocusEvent,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPainterStateGuard,
    QPaintEvent,
    QPixmap,
)
from PySide6.QtWidgets import QPushButton, QStyle, QStyleOptionButton

from ui import utils as ui_utils
from ui.styles.tokens import RADIUS_MD, get_theme_palette
from ui.utils import create_colored_icon

if TYPE_CHECKING:
    from ui.styles.theme_manager import ThemeManager

_PRESS_TRAVEL_PX = 4.0
_PRESS_SHRINK_MIN = 0.01
_PRESS_SHRINK_MAX = 0.10
_PRESS_DURATION_MS = 90
_RELEASE_DURATION_MS = 160


def pressed_scale(width: int, height: int) -> float:
    """Returns the scale of a pressed control of the given size.

    The longer side gives way by a fixed number of pixels, so large controls
    shrink by a smaller percentage than small ones.
    """
    shrink = _PRESS_TRAVEL_PX / max(width, height, 1)
    return 1.0 - min(max(shrink, _PRESS_SHRINK_MIN), _PRESS_SHRINK_MAX)


class StatefulButton(QPushButton):
    """A button that receives its icon colors as tuples (dark, light) and reacts to a signal from the ThemeManager.

    It gives way slightly while pressed, without affecting the layout.
    """

    def __init__(
        self,
        *args,
        theme_manager: "ThemeManager",
        icon_path=None,
        color_normal: tuple | None = None,
        color_hover: tuple | None = None,
        color_checked: tuple | None = None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.theme_manager = theme_manager
        self.icon_path = icon_path

        self.color_tuples = {
            "normal": color_normal,
            "hover": color_hover,
            "checked": color_checked,
        }

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._press_scale = 1.0
        self._press_animation = QVariantAnimation(self)
        self._press_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._press_animation.valueChanged.connect(self._on_press_scale_value)
        self.pressed.connect(self._on_pressed)
        self.released.connect(self._on_released)

        self._has_manual_icon = False
        self.theme_manager.themeChanged.connect(self.updateThemeColors)
        self.updateThemeColors(self.theme_manager.current_theme)

    @Slot()
    def _on_pressed(self) -> None:
        self._animate_press_scale(
            pressed_scale(self.width(), self.height()), _PRESS_DURATION_MS
        )

    @Slot()
    def _on_released(self) -> None:
        self._animate_press_scale(1.0, _RELEASE_DURATION_MS)

    def _animate_press_scale(self, target: float, duration: int) -> None:
        self._press_animation.stop()
        if self._press_scale == target or ui_utils.prefers_reduced_motion():
            return
        self._press_animation.setDuration(duration)
        self._press_animation.setStartValue(self._press_scale)
        self._press_animation.setEndValue(target)
        self._press_animation.start()

    @Slot(object)
    def _on_press_scale_value(self, value: object) -> None:
        if isinstance(value, float) and value != self._press_scale:
            self._press_scale = value
            self.update()

    def _apply_press_scale(self, painter: QPainter) -> None:
        if self._press_scale == 1.0:
            return
        center = QRectF(self.rect()).center()
        painter.translate(center)
        painter.scale(self._press_scale, self._press_scale)
        painter.translate(-center)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._press_scale == 1.0:
            super().paintEvent(event)
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            self._apply_press_scale(painter)
            self.style().drawControl(
                QStyle.ControlElement.CE_PushButton, option, painter, self
            )

    def setIcon(self, icon: QIcon | QPixmap) -> None:
        """Sets a manual icon. If icon is not null, this manual icon is preserved across state changes."""
        self._has_manual_icon = not icon.isNull()
        super().setIcon(icon)

    def setIconPath(self, icon_path: str | None) -> None:
        """Updates the icon path and refreshes the themed icons."""
        self._has_manual_icon = False
        self.icon_path = icon_path
        if self.icon_path:
            self.updateThemeColors(self.theme_manager.current_theme)

    @Slot(str)
    def updateThemeColors(self, theme: str) -> None:
        """Selects the correct colors from the tuples and recreates the icons."""
        if not self.icon_path:
            return
        self._has_manual_icon = False

        idx = 1 if theme == "light" else 0

        c_normal = (
            self.color_tuples["normal"][idx] if self.color_tuples["normal"] else None
        )
        c_hover = (
            self.color_tuples["hover"][idx] if self.color_tuples["hover"] else c_normal
        )
        c_checked = (
            self.color_tuples["checked"][idx]
            if self.color_tuples["checked"]
            else c_hover
        )

        if not c_normal:
            return

        self._icon_normal = create_colored_icon(self.icon_path, QColor(c_normal))
        self._icon_hover = create_colored_icon(self.icon_path, QColor(c_hover))
        self._icon_checked = create_colored_icon(self.icon_path, QColor(c_checked))

        self.updateIcon()

    def updateIcon(self):
        if (
            self._has_manual_icon
            or not self.icon_path
            or not hasattr(self, "_icon_normal")
        ):
            return
        if not self.isEnabled():
            super().setIcon(
                self._icon_checked if self.isChecked() else self._icon_normal
            )
        elif self.isChecked():
            super().setIcon(self._icon_checked)
        elif self.underMouse() or self.hasFocus():
            super().setIcon(self._icon_hover)
        else:
            super().setIcon(self._icon_normal)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if self.isEnabled()
                else Qt.CursorShape.ArrowCursor
            )
            self.updateIcon()

    def enterEvent(self, event: QEnterEvent):
        super().enterEvent(event)
        self.updateIcon()

    def leaveEvent(self, event: QEvent):
        super().leaveEvent(event)
        self.updateIcon()

    def focusInEvent(self, event: QFocusEvent):
        super().focusInEvent(event)
        self.updateIcon()

    def focusOutEvent(self, event: QFocusEvent):
        super().focusOutEvent(event)
        self.updateIcon()

    def setChecked(self, checked):
        super().setChecked(checked)
        self.updateIcon()


class AnimatedButton(StatefulButton):
    """A QPushButton that can play a 'shimmer' animation over itself."""

    _offset_changed = Signal()
    _progress_changed = Signal(float)

    def __init__(self, *args, **kwargs):
        self._progress = 0.0
        self._offset = -0.5
        self._is_animating = False
        self._clip_rect = QRect()
        self._clip_path = QPainterPath()
        self._clip_path.setCachingEnabled(True)
        self._progress_fill_color = QColor()
        self._shimmer_transparent = QColor()
        self._shimmer_edge = QColor()
        self._shimmer_center = QColor()

        super().__init__(*args, **kwargs)
        self._apply_paint_palette(self.theme_manager.current_theme)
        self._rebuild_clip_path()

        self.progress_animation = QPropertyAnimation(self, b"progress", self)
        self.progress_animation.setDuration(200)
        self.progress_animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._shimmer_animation = QPropertyAnimation(self, b"offset", self)
        self._shimmer_animation.finished.connect(self.stop_animation)

    def _apply_paint_palette(self, theme: str) -> None:
        pal = get_theme_palette(theme)
        fill = QColor(pal.accent)
        fill.setAlphaF(0.3)
        self._progress_fill_color = fill

        base_color = QColor(0, 0, 0) if theme == "light" else QColor(255, 255, 255)
        self._shimmer_transparent = QColor(base_color)
        self._shimmer_transparent.setAlpha(0)
        self._shimmer_edge = QColor(base_color)
        self._shimmer_edge.setAlpha(pal.shimmer_edge_alpha)
        self._shimmer_center = QColor(base_color)
        self._shimmer_center.setAlpha(pal.shimmer_center_alpha)

    def _rebuild_clip_path(self) -> None:
        rect = self.rect()
        path = QPainterPath()
        path.setCachingEnabled(True)
        radius = float(RADIUS_MD)
        path.addRoundedRect(QRectF(rect), radius, radius)
        self._clip_path = path
        self._clip_rect = rect

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rebuild_clip_path()

    @Slot(str)
    def updateThemeColors(self, theme: str):
        """Sets the appropriate shimmer and progress colors based on the current theme."""
        self._apply_paint_palette(theme)
        super().updateThemeColors(theme)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._progress <= 0.0 and not self._is_animating:
            return
        if self._clip_rect != self.rect():
            self._rebuild_clip_path()

        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._apply_press_scale(painter)
            painter.setClipPath(self._clip_path)

            if self._progress > 0.0:
                fill_width = self.width() * self._progress
                fill_x = (
                    float(self.width() - fill_width) if self.isRightToLeft() else 0.0
                )
                fill_rect = QRectF(fill_x, 0.0, fill_width, float(self.height()))
                painter.setBrush(self._progress_fill_color)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRect(fill_rect)

            if self._is_animating:
                with QPainterStateGuard(painter):
                    shimmer_width = self.width()
                    x_pos = self.width() * self._offset - (shimmer_width / 2)
                    shimmer_rect = QRectF(x_pos, 0, shimmer_width, self.height())
                    gradient = QLinearGradient(
                        shimmer_rect.topLeft(), shimmer_rect.topRight()
                    )
                    gradient.setColorAt(0.0, self._shimmer_transparent)
                    gradient.setColorAt(0.33, self._shimmer_edge)
                    gradient.setColorAt(0.5, self._shimmer_center)
                    gradient.setColorAt(0.66, self._shimmer_edge)
                    gradient.setColorAt(1.0, self._shimmer_transparent)
                    painter.shear(-0.2, 0)
                    painter.setBrush(gradient)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawRect(shimmer_rect)

    def _get_progress(self) -> float:
        return self._progress

    def _set_progress(self, value: float):
        raw = float(value)
        clamped = max(0.0, min(1.0, raw / 100.0 if raw > 1.0 else raw))
        if clamped != self._progress:
            self._progress = clamped
            self._progress_changed.emit(clamped)
            self.update()

    progress = Property(float, _get_progress, _set_progress, notify=_progress_changed)

    def set_progress(self, value: float):
        """Animates the progress bar to the target value (or snaps under reduced motion)."""
        raw = float(value)
        target = max(0.0, min(1.0, raw / 100.0 if raw > 1.0 else raw))
        if self.progress_animation.state() == QPropertyAnimation.State.Running:
            self.progress_animation.stop()

        if ui_utils.prefers_reduced_motion():
            self._set_progress(target)
            return

        self.progress_animation.setStartValue(self.progress)
        self.progress_animation.setEndValue(target)
        self.progress_animation.start()

    def reset_progress(self):
        """Resets the progress bar instantly to 0."""
        if self.progress_animation.state() == QPropertyAnimation.State.Running:
            self.progress_animation.stop()
        self._set_progress(0.0)

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float):
        val = float(value)
        if val != self._offset:
            self._offset = val
            self._offset_changed.emit()
            self.update()

    offset = Property(float, _get_offset, _set_offset, notify=_offset_changed)

    def start_animation(self, duration: int | None = None):
        if ui_utils.prefers_reduced_motion():
            self.stop_animation()
            return

        if self._shimmer_animation.state() == QPropertyAnimation.State.Running:
            self._shimmer_animation.stop()

        if duration:
            self._shimmer_animation.setDuration(duration)
            self._shimmer_animation.setLoopCount(1)
            self._shimmer_animation.setEasingCurve(QEasingCurve.Type.OutQuad)
        else:
            self._shimmer_animation.setDuration(1200)
            self._shimmer_animation.setLoopCount(-1)
            self._shimmer_animation.setEasingCurve(QEasingCurve.Type.InOutCubic)

        self._shimmer_animation.setStartValue(-1.0)
        self._shimmer_animation.setEndValue(2.0)
        self._is_animating = True
        self._shimmer_animation.start()

    @Slot()
    def stop_animation(self):
        self._is_animating = False
        if self._shimmer_animation.state() == QPropertyAnimation.State.Running:
            self._shimmer_animation.stop()
        self.update()
