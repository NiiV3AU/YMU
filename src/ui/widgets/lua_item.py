# lua_item.py - Model/View and styled delegate for Lua script lists.
from __future__ import annotations

import bisect
import contextlib
import html
import logging
from typing import TYPE_CHECKING, Protocol, cast

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QRect,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QHelpEvent,
    QMouseEvent,
    QPainter,
    QPainterStateGuard,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
)

from core.paths import icon
from ui.styles.tokens import RADIUS_SM, get_theme_palette
from ui.utils import FOCUS_VISIBLE_PROPERTY, create_colored_pixmap

if TYPE_CHECKING:
    from collections.abc import Sequence

    from PySide6.QtCore import (
        QAbstractItemModel,
        QObject,
        QPersistentModelIndex,
        QPoint,
    )
    from PySide6.QtGui import QKeyEvent, QPixmap
    from PySide6.QtWidgets import QWidget

    from ui.styles.theme_manager import ThemeManager

    class _StyleOptionViewItemAttrs(Protocol):
        rect: QRect
        direction: Qt.LayoutDirection
        state: QStyle.StateFlag
        font: QFont
        widget: QWidget | None


logger = logging.getLogger(__name__)

LUA_ACTION_BTN_SIZE = 22
LUA_ACTION_ICON_SIZE = 14
LUA_ROW_H_PADDING = 8
LUA_ROW_GAP = 6
LUA_ROW_MIN_HEIGHT = 30
LUA_ROW_V_PADDING = 10
LUA_LIST_FRAME_OVERHEAD = 6
LUA_LIST_MIN_ROWS = 3
LUA_LIST_MAX_ROWS = 7

_ROOT_INDEX = QModelIndex()

_CHEVRON_COLORS: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
    "enable": (("#28A745", "#28A745"), ("#34D399", "#218838")),
    "disable": (("#e84555", "#dc3545"), ("#ff6b7a", "#c82333")),
}


def _opt_attrs(option: QStyleOptionViewItem) -> _StyleOptionViewItemAttrs:
    """Expose PySide6 QStyleOptionViewItem C++ fields with explicit types for static checkers."""
    return cast("_StyleOptionViewItemAttrs", option)


def row_height_for_font(font_metrics: QFontMetrics) -> int:
    """Compute a readable item row height from active font metrics."""
    return max(LUA_ROW_MIN_HEIGHT, font_metrics.height() + LUA_ROW_V_PADDING)


def calc_lua_list_height(
    disabled_count: int,
    enabled_count: int,
    row_height: int = LUA_ROW_MIN_HEIGHT,
) -> int:
    """Return fixed height for Lua script lists based on visible row count."""
    visible_rows = max(
        LUA_LIST_MIN_ROWS, min(LUA_LIST_MAX_ROWS, max(disabled_count, enabled_count))
    )
    return visible_rows * row_height + LUA_LIST_FRAME_OVERHEAD


def _safe_tooltip_text(text: str) -> str:
    """Prevent QToolTip from parsing script filenames containing HTML-like tags."""
    if not text:
        return ""
    if "<" in text or ">" in text:
        return f"<qt>{html.escape(text)}</qt>"
    return text


class LuaScriptListModel(QAbstractListModel):
    """Typed list model storing Lua script filenames with case-insensitive deduplication."""

    def __init__(
        self,
        scripts: Sequence[str] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._scripts: list[str] = list(scripts) if scripts else []

    def rowCount(
        self, parent: QModelIndex | QPersistentModelIndex = _ROOT_INDEX
    ) -> int:
        if parent.isValid():
            return 0
        return len(self._scripts)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> object:
        if not index.isValid():
            return None
        row = index.row()
        if not (0 <= row < len(self._scripts)):
            return None
        if role in (
            int(Qt.ItemDataRole.DisplayRole),
            int(Qt.ItemDataRole.EditRole),
            int(Qt.ItemDataRole.AccessibleTextRole),
        ):
            return self._scripts[row]
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def set_scripts(self, scripts: Sequence[str]) -> None:
        new_items = list(scripts)
        if new_items == self._scripts:
            return
        self.beginResetModel()
        self._scripts = new_items
        self.endResetModel()

    def scripts(self) -> list[str]:
        return list(self._scripts)

    def script_at(self, row: int) -> str | None:
        if 0 <= row < len(self._scripts):
            return self._scripts[row]
        return None

    def index_of(self, script_name: str) -> int:
        target = script_name.lower()
        for idx, existing in enumerate(self._scripts):
            if existing.lower() == target:
                return idx
        return -1

    def add_script(self, script_name: str) -> int:
        existing_row = self.index_of(script_name)
        if existing_row >= 0:
            return existing_row
        lowered_keys = [s.lower() for s in self._scripts]
        insert_row = bisect.bisect_left(lowered_keys, script_name.lower())
        self.beginInsertRows(_ROOT_INDEX, insert_row, insert_row)
        self._scripts.insert(insert_row, script_name)
        self.endInsertRows()
        return insert_row

    def remove_script(self, script_name: str) -> bool:
        row = self.index_of(script_name)
        if row < 0:
            return False
        self.beginRemoveRows(_ROOT_INDEX, row, row)
        self._scripts.pop(row)
        self.endRemoveRows()
        return True

    def clear(self) -> None:
        self.set_scripts(())


class LuaScriptItemDelegate(QStyledItemDelegate):
    """Custom delegate rendering PlainText Lua filenames and an RTL-aware action chevron."""

    actionTriggered = Signal(str)

    def __init__(
        self,
        direction: str,
        theme_manager: ThemeManager,
        action_tooltip: str = "",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.direction = direction
        self.theme_manager = theme_manager
        self.action_tooltip = action_tooltip
        self._hovered_action_row: int | None = None
        self._pressed_action_row: int | None = None
        self._pixmap_cache: dict[tuple[str, str, bool, bool, float], QPixmap] = {}

    @property
    def hovered_action_row(self) -> int | None:
        return self._hovered_action_row

    def set_hovered_action_row(self, row: int | None) -> bool:
        if self._hovered_action_row == row:
            return False
        self._hovered_action_row = row
        return True

    def reset_interaction_state(self) -> None:
        self._hovered_action_row = None
        self._pressed_action_row = None

    def set_action_tooltip(self, tooltip: str) -> None:
        self.action_tooltip = tooltip

    def icon_path(self, layout_direction: Qt.LayoutDirection) -> str:
        is_rtl = layout_direction == Qt.LayoutDirection.RightToLeft
        is_enable = self.direction == "enable"
        use_left = (is_enable and is_rtl) or (not is_enable and not is_rtl)
        return icon("chevron-left.svg" if use_left else "chevron-right.svg")

    def _theme_name(self) -> str:
        try:
            current = getattr(self.theme_manager, "current_theme", "dark").lower()
            return "light" if current == "light" else "dark"
        except RuntimeError:
            return "dark"

    def _get_chevron_pixmap(
        self,
        layout_direction: Qt.LayoutDirection,
        *,
        hovered: bool,
        dpr: float,
    ) -> QPixmap:
        theme = self._theme_name()
        dpr_key = round(max(1.0, dpr), 2)
        cache_key = (
            theme,
            self.direction,
            layout_direction == Qt.LayoutDirection.RightToLeft,
            hovered,
            dpr_key,
        )
        cached = self._pixmap_cache.get(cache_key)
        if cached is not None:
            return cached

        normal_pair, hover_pair = _CHEVRON_COLORS.get(
            self.direction, _CHEVRON_COLORS["enable"]
        )
        color_pair = hover_pair if hovered else normal_pair
        color_hex = color_pair[1] if theme == "light" else color_pair[0]
        pixmap = create_colored_pixmap(
            self.icon_path(layout_direction),
            QColor(color_hex),
            QSize(LUA_ACTION_ICON_SIZE, LUA_ACTION_ICON_SIZE),
            dpr=dpr_key,
        )
        self._pixmap_cache[cache_key] = pixmap
        return pixmap

    def layout_rects(self, option: QStyleOptionViewItem) -> tuple[QRect, QRect]:
        """Return visual ``(text_rect, action_btn_rect)`` mirrored via QStyle.visualRect."""
        attrs = _opt_attrs(option)
        rect = attrs.rect
        btn_x = rect.left() + max(
            LUA_ROW_H_PADDING,
            rect.width() - LUA_ROW_H_PADDING - LUA_ACTION_BTN_SIZE,
        )
        btn_y = rect.top() + (rect.height() - LUA_ACTION_BTN_SIZE) // 2
        logical_btn = QRect(btn_x, btn_y, LUA_ACTION_BTN_SIZE, LUA_ACTION_BTN_SIZE)

        text_width = max(
            0,
            rect.width() - (2 * LUA_ROW_H_PADDING) - LUA_ACTION_BTN_SIZE - LUA_ROW_GAP,
        )
        logical_text = QRect(
            rect.left() + LUA_ROW_H_PADDING,
            rect.top(),
            text_width,
            rect.height(),
        )

        visual_text = QStyle.visualRect(attrs.direction, rect, logical_text)
        visual_btn = QStyle.visualRect(attrs.direction, rect, logical_btn)
        return visual_text, visual_btn

    def sizeHint(
        self,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> QSize:
        attrs = _opt_attrs(option)
        font = attrs.font if isinstance(attrs.font, QFont) else QFont()
        row_h = row_height_for_font(QFontMetrics(font))
        return QSize(attrs.rect.width(), row_h)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        if not index.isValid():
            return

        with QPainterStateGuard(painter):
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            attrs = _opt_attrs(opt)

            text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
            theme = self._theme_name()
            pal = get_theme_palette(theme)

            item_rect = attrs.rect.adjusted(0, 1, 0, -1)
            is_enabled = bool(attrs.state & QStyle.StateFlag.State_Enabled)
            is_selected = bool(attrs.state & QStyle.StateFlag.State_Selected)
            is_hovered = is_enabled and bool(
                attrs.state & QStyle.StateFlag.State_MouseOver
            )
            has_focus_ring = (
                is_enabled
                and bool(attrs.state & QStyle.StateFlag.State_HasFocus)
                and (
                    attrs.widget is None
                    or bool(attrs.widget.property(FOCUS_VISIBLE_PROPERTY))
                )
            )

            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if is_selected or is_hovered:
                bg_color = pal.bg_panel_alt if is_selected else pal.bg_hover_subtle
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(bg_color))
                painter.drawRoundedRect(item_rect, RADIUS_SM, RADIUS_SM)

            if has_focus_ring:
                painter.setPen(QPen(QColor(pal.accent_focus), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(
                    item_rect.adjusted(0, 0, -1, -1), RADIUS_SM, RADIUS_SM
                )

            text_rect, btn_rect = self.layout_rects(opt)
            painter.setFont(attrs.font)
            painter.setPen(
                QColor(pal.text_lua_label if is_enabled else pal.text_disabled)
            )
            fm = QFontMetrics(attrs.font)
            elided = fm.elidedText(
                text, Qt.TextElideMode.ElideRight, max(0, text_rect.width())
            )
            align = QStyle.visualAlignment(
                attrs.direction,
                Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter,
            )
            painter.drawText(text_rect, int(align), elided)

            if is_hovered:
                is_action_hovered = self._hovered_action_row == index.row()
                if is_action_hovered:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(pal.lua_item_hover_bg))
                    painter.drawRoundedRect(btn_rect, 4, 4)

                device = painter.device()
                dpr = device.devicePixelRatio() if device is not None else 1.0
                pixmap = self._get_chevron_pixmap(
                    attrs.direction, hovered=is_action_hovered, dpr=dpr
                )
                icon_x = (
                    btn_rect.left() + (btn_rect.width() - LUA_ACTION_ICON_SIZE) // 2
                )
                icon_y = (
                    btn_rect.top() + (btn_rect.height() - LUA_ACTION_ICON_SIZE) // 2
                )
                painter.drawPixmap(icon_x, icon_y, pixmap)

    def editorEvent(
        self,
        event: QEvent,
        model: QAbstractItemModel,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        attrs = _opt_attrs(option)
        if not index.isValid() or not (attrs.state & QStyle.StateFlag.State_Enabled):
            return False

        if not isinstance(event, QMouseEvent):
            return super().editorEvent(event, model, option, index)

        ev_type = event.type()
        pos = event.position().toPoint()
        _, btn_rect = self.layout_rects(option)

        if (
            ev_type == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
        ):
            if btn_rect.contains(pos):
                self._pressed_action_row = index.row()
                return True
            self._pressed_action_row = None
            return False

        if (
            ev_type == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            if self._pressed_action_row is not None:
                pressed_row = self._pressed_action_row
                self._pressed_action_row = None
                if pressed_row == index.row() and btn_rect.contains(pos):
                    script_name = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
                    if script_name:
                        self.actionTriggered.emit(script_name)
                return True
            return False

        if (
            ev_type == QEvent.Type.MouseButtonDblClick
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._pressed_action_row = None
            script_name = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
            if script_name:
                self.actionTriggered.emit(script_name)
                return True
            return False

        return False

    def cleanup(self) -> None:
        self._pixmap_cache.clear()
        self.reset_interaction_state()


class LuaScriptListView(QListView):
    """Virtual list view for Lua scripts with delegate action button and keyboard activation."""

    actionTriggered = Signal(str)
    batchActionTriggered = Signal(list)

    def __init__(
        self,
        direction: str,
        theme_manager: ThemeManager,
        action_tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("LuaScriptsList")
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._cleaned_up = False

        self.script_model = LuaScriptListModel(parent=self)
        self.script_delegate = LuaScriptItemDelegate(
            direction=direction,
            theme_manager=theme_manager,
            action_tooltip=action_tooltip,
            parent=self,
        )
        self.setModel(self.script_model)
        self.setItemDelegate(self.script_delegate)

        self.script_delegate.actionTriggered.connect(self.actionTriggered)
        self.script_model.modelReset.connect(self._on_model_changed)
        self.script_model.rowsRemoved.connect(self._on_model_changed)

    def _on_model_changed(self) -> None:
        self.script_delegate.reset_interaction_state()
        self.viewport().unsetCursor()

    def row_height(self) -> int:
        return row_height_for_font(self.fontMetrics())

    def set_scripts(self, scripts: Sequence[str]) -> None:
        self.script_model.set_scripts(scripts)

    def selected_scripts(self) -> list[str]:
        sel_model = self.selectionModel()
        if sel_model is None:
            return []
        result: list[str] = []
        for idx in sorted(sel_model.selectedRows(), key=lambda i: i.row()):
            name = self.script_model.script_at(idx.row())
            if name:
                result.append(name)
        return result

    def set_action_tooltip(self, tooltip: str) -> None:
        self.script_delegate.set_action_tooltip(tooltip)

    def _option_for_index(self, idx: QModelIndex) -> QStyleOptionViewItem:
        opt = QStyleOptionViewItem()
        opt.initFrom(self)
        attrs = _opt_attrs(opt)
        attrs.rect = self.visualRect(idx)
        attrs.direction = self.layoutDirection()
        attrs.font = self.font()
        attrs.widget = self
        return opt

    def _update_hover_state(self, viewport_pos: QPoint) -> None:
        if not self.isEnabled():
            self._clear_hover_state()
            return

        idx = self.indexAt(viewport_pos)
        new_hover_row: int | None = None
        if idx.isValid():
            opt = self._option_for_index(idx)
            _, btn_rect = self.script_delegate.layout_rects(opt)
            if btn_rect.contains(viewport_pos):
                new_hover_row = idx.row()

        old_row = self.script_delegate.hovered_action_row
        if self.script_delegate.set_hovered_action_row(new_hover_row):
            if old_row is not None:
                old_idx = self.script_model.index(old_row)
                if old_idx.isValid():
                    self.viewport().update(self.visualRect(old_idx))
            if new_hover_row is not None:
                self.viewport().update(self.visualRect(idx))

        if new_hover_row is not None:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().unsetCursor()

    def _clear_hover_state(self) -> None:
        old_row = self.script_delegate.hovered_action_row
        if self.script_delegate.set_hovered_action_row(None) and old_row is not None:
            old_idx = self.script_model.index(old_row)
            if old_idx.isValid():
                self.viewport().update(self.visualRect(old_idx))
        self.viewport().unsetCursor()

    def viewportEvent(self, event: QEvent) -> bool:
        ev_type = event.type()
        if ev_type == QEvent.Type.MouseMove and isinstance(event, QMouseEvent):
            self._update_hover_state(event.position().toPoint())
        elif ev_type in (QEvent.Type.Leave, QEvent.Type.HoverLeave):
            self._clear_hover_state()
        elif ev_type == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            pos = event.pos()
            idx = self.indexAt(pos)
            if not idx.isValid():
                QToolTip.hideText()
                return True
            opt = self._option_for_index(idx)
            text_rect, btn_rect = self.script_delegate.layout_rects(opt)
            if (
                self.isEnabled()
                and btn_rect.contains(pos)
                and self.script_delegate.action_tooltip
            ):
                QToolTip.showText(
                    event.globalPos(),
                    _safe_tooltip_text(self.script_delegate.action_tooltip),
                    self.viewport(),
                    btn_rect,
                )
                return True
            script_name = self.script_model.script_at(idx.row()) or ""
            if (
                script_name
                and self.fontMetrics().horizontalAdvance(script_name)
                > text_rect.width()
            ):
                QToolTip.showText(
                    event.globalPos(),
                    _safe_tooltip_text(script_name),
                    self.viewport(),
                    text_rect,
                )
                return True
            QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._clear_hover_state()
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Windows sends the Enter key of the numeric keypad with KeypadModifier.
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if (
            self.isEnabled()
            and modifiers == Qt.KeyboardModifier.NoModifier
            and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
        ):
            if event.isAutoRepeat():
                event.accept()
                return
            selected = self.selected_scripts()
            if len(selected) > 1:
                self.batchActionTriggered.emit(selected)
                event.accept()
                return
            if len(selected) == 1:
                self.actionTriggered.emit(selected[0])
                event.accept()
                return
            idx = self.currentIndex()
            if idx.isValid():
                script_name = self.script_model.script_at(idx.row())
                if script_name:
                    self.actionTriggered.emit(script_name)
                    event.accept()
                    return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.LayoutDirectionChange,
        ):
            self.scheduleDelayedItemsLayout()

    def cleanup(self) -> None:
        if self._cleaned_up:
            return
        self._cleaned_up = True
        with contextlib.suppress(RuntimeError, TypeError):
            self.script_delegate.actionTriggered.disconnect(self.actionTriggered)
        with contextlib.suppress(RuntimeError, TypeError):
            self.script_model.modelReset.disconnect(self._on_model_changed)
        with contextlib.suppress(RuntimeError, TypeError):
            self.script_model.rowsRemoved.disconnect(self._on_model_changed)
        self.script_delegate.cleanup()
