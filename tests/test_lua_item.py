"""Unit tests for Lua script Model/View + Delegate rendering, RTL, A11y, and interactions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from _harness import drain
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QCursor, QFont, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

from core import lua_manager
from ui.widgets.lua_item import (
    LUA_ROW_MIN_HEIGHT,
    LuaScriptItemDelegate,
    LuaScriptListModel,
    LuaScriptListView,
    calc_lua_list_height,
    row_height_for_font,
)

if TYPE_CHECKING:
    from pathlib import Path

    from pytestqt.qtbot import QtBot


@pytest.fixture
def lua_view(qtbot: QtBot, app, dark_theme) -> LuaScriptListView:
    QCursor.setPos(QPoint(-2000, -2000))
    view = LuaScriptListView(
        direction="enable",
        theme_manager=dark_theme,
        action_tooltip="Enable script",
    )
    qtbot.addWidget(view)
    view.resize(300, 200)
    view.show()
    drain(app)
    return view


def _view_option(
    view: LuaScriptListView,
    *,
    rect: QRect | None = None,
    direction: Qt.LayoutDirection = Qt.LayoutDirection.LeftToRight,
    state: QStyle.StateFlag = QStyle.StateFlag.State_Enabled,
) -> QStyleOptionViewItem:
    opt = QStyleOptionViewItem()
    opt.rect = rect if rect is not None else QRect(0, 0, 280, 30)  # pyright: ignore[reportAttributeAccessIssue]
    opt.direction = direction
    opt.state = state
    opt.font = view.font()
    opt.widget = view
    return opt


def test_model_crud_and_case_insensitive_dedup() -> None:
    model = LuaScriptListModel()
    assert model.rowCount() == 0

    model.set_scripts(["zeta.lua", "Alpha.lua"])
    assert model.scripts() == ["zeta.lua", "Alpha.lua"]
    assert model.data(model.index(0), Qt.ItemDataRole.DisplayRole) == "zeta.lua"
    assert model.data(model.index(0), Qt.ItemDataRole.AccessibleTextRole) == "zeta.lua"

    # Sorted insertion & case-insensitive dedup
    idx_beta = model.add_script("beta.lua")
    assert idx_beta >= 0
    assert model.add_script("BETA.lua") == idx_beta
    assert model.rowCount() == 3

    assert model.index_of("ALPHA.LUA") >= 0
    assert model.remove_script("ALPHA.lua") is True
    assert model.remove_script("missing.lua") is False
    assert model.rowCount() == 2

    model.clear()
    assert model.rowCount() == 0


def test_moved_script_keeps_its_place_after_a_refresh(tmp_path: Path) -> None:
    """Inserting a script and reading the folder must give the same order."""
    model = LuaScriptListModel()
    for name in ("menu", "Zulu", "menu (2)", "Alpha", "bravo"):
        (tmp_path / f"{name}.lua").touch()
        model.add_script(name)

    scanned = lua_manager.get_scripts(str(tmp_path), str(tmp_path / "disabled"))

    assert scanned["enabled"] == model.scripts()
    assert model.scripts() == ["Alpha", "bravo", "menu", "menu (2)", "Zulu"]


def test_extended_selection_shift_click(
    qtbot: QtBot, lua_view: LuaScriptListView, app
) -> None:
    lua_view.set_scripts(["a.lua", "b.lua", "c.lua", "d.lua"])
    drain(app)

    idx0 = lua_view.script_model.index(0)
    idx2 = lua_view.script_model.index(2)
    pos0 = lua_view.visualRect(idx0).center()
    pos2 = lua_view.visualRect(idx2).center()
    # Click on leading side (far from trailing chevron)
    pos0.setX(20)
    pos2.setX(20)

    qtbot.mouseClick(lua_view.viewport(), Qt.MouseButton.LeftButton, pos=pos0)
    qtbot.mouseClick(
        lua_view.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier,
        pos=pos2,
    )
    drain(app)

    assert sorted(lua_view.selected_scripts()) == ["a.lua", "b.lua", "c.lua"]


def test_delegate_ltr_and_rtl_layout_and_icons(
    lua_view: LuaScriptListView, dark_theme
) -> None:
    enable_del = lua_view.script_delegate
    disable_del = LuaScriptItemDelegate("disable", dark_theme, "Disable script")

    assert "chevron-right.svg" in enable_del.icon_path(Qt.LayoutDirection.LeftToRight)
    assert "chevron-left.svg" in enable_del.icon_path(Qt.LayoutDirection.RightToLeft)
    assert "chevron-left.svg" in disable_del.icon_path(Qt.LayoutDirection.LeftToRight)
    assert "chevron-right.svg" in disable_del.icon_path(Qt.LayoutDirection.RightToLeft)

    ltr_opt = _view_option(lua_view, direction=Qt.LayoutDirection.LeftToRight)
    ltr_text, ltr_btn = enable_del.layout_rects(ltr_opt)
    assert ltr_btn.left() > ltr_text.right()

    rtl_opt = _view_option(lua_view, direction=Qt.LayoutDirection.RightToLeft)
    rtl_text, rtl_btn = enable_del.layout_rects(rtl_opt)
    assert rtl_btn.right() < rtl_text.left()


def test_rtl_hover_preserves_text_leading_edge(lua_view: LuaScriptListView) -> None:
    lua_view.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    lua_view.set_scripts(["rtl_hover.lua"])
    delegate = lua_view.script_delegate

    opt_normal = _view_option(
        lua_view,
        direction=Qt.LayoutDirection.RightToLeft,
        state=QStyle.StateFlag.State_Enabled,
    )
    opt_hover = _view_option(
        lua_view,
        direction=Qt.LayoutDirection.RightToLeft,
        state=QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_MouseOver,
    )
    text_normal, _ = delegate.layout_rects(opt_normal)
    text_hover, _ = delegate.layout_rects(opt_hover)
    assert text_normal.right() == text_hover.right()


def test_action_btn_vertical_centering(lua_view: LuaScriptListView) -> None:
    opt = _view_option(lua_view, rect=QRect(0, 0, 280, 30))
    _, btn_rect = lua_view.script_delegate.layout_rects(opt)
    top_clearance = btn_rect.top() - opt.rect.top()
    bottom_clearance = opt.rect.bottom() - btn_rect.bottom()
    assert top_clearance == bottom_clearance


def test_action_chevron_click_emits_without_changing_selection(
    qtbot: QtBot, lua_view: LuaScriptListView, app
) -> None:
    lua_view.set_scripts(["first.lua", "second.lua"])
    drain(app)

    idx0 = lua_view.script_model.index(0)
    idx1 = lua_view.script_model.index(1)

    # Select row 0 first
    pos0 = lua_view.visualRect(idx0).center()
    pos0.setX(20)
    qtbot.mouseClick(lua_view.viewport(), Qt.MouseButton.LeftButton, pos=pos0)
    assert lua_view.selected_scripts() == ["first.lua"]

    emitted: list[str] = []
    lua_view.actionTriggered.connect(emitted.append)

    opt1 = _view_option(lua_view, rect=lua_view.visualRect(idx1))
    _, btn_rect = lua_view.script_delegate.layout_rects(opt1)
    qtbot.mouseClick(
        lua_view.viewport(), Qt.MouseButton.LeftButton, pos=btn_rect.center()
    )

    assert emitted == ["second.lua"]
    # Selection must remain on row 0
    assert lua_view.selected_scripts() == ["first.lua"]


def test_double_click_and_keyboard_activation_emit_action(
    qtbot: QtBot, lua_view: LuaScriptListView, app
) -> None:
    lua_view.set_scripts(["double_click.lua", "key_activate.lua"])
    drain(app)

    emitted: list[str] = []
    lua_view.actionTriggered.connect(emitted.append)

    idx0 = lua_view.script_model.index(0)
    pos0 = lua_view.visualRect(idx0).center()
    pos0.setX(20)
    # A real mouse double-click begins with an initial click focusing the item.
    qtbot.mouseClick(lua_view.viewport(), Qt.MouseButton.LeftButton, pos=pos0)
    qtbot.mouseDClick(lua_view.viewport(), Qt.MouseButton.LeftButton, pos=pos0)
    drain(app)
    assert emitted == ["double_click.lua"]

    idx1 = lua_view.script_model.index(1)
    lua_view.setCurrentIndex(idx1)
    qtbot.keyClick(lua_view, Qt.Key.Key_Return)
    assert emitted == ["double_click.lua", "key_activate.lua"]

    qtbot.keyClick(lua_view, Qt.Key.Key_Space)
    assert emitted == ["double_click.lua", "key_activate.lua", "key_activate.lua"]


@pytest.mark.parametrize(
    ("key", "modifier"),
    [
        (Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier),
        (Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier),
        (Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier),
    ],
)
def test_held_key_moves_one_script_and_the_numeric_keypad_works(
    lua_view: LuaScriptListView, app, key: Qt.Key, modifier: Qt.KeyboardModifier
) -> None:
    from PySide6.QtGui import QKeyEvent

    lua_view.set_scripts(["first", "second"])
    lua_view.setCurrentIndex(lua_view.script_model.index(0))
    emitted: list[str] = []
    lua_view.actionTriggered.connect(emitted.append)

    for repeat in (False, True, True):
        app.sendEvent(
            lua_view, QKeyEvent(QEvent.Type.KeyPress, key, modifier, "", repeat)
        )

    assert emitted == ["first"]


def test_dynamic_row_height_and_list_height_calculation(
    lua_view: LuaScriptListView,
) -> None:
    assert row_height_for_font(lua_view.fontMetrics()) >= LUA_ROW_MIN_HEIGHT

    big_font = QFont(lua_view.font())
    big_font.setPointSize(24)
    lua_view.setFont(big_font)
    opt = _view_option(lua_view)
    opt.font = big_font
    hint = lua_view.script_delegate.sizeHint(opt, lua_view.script_model.index(0))
    assert hint.height() > LUA_ROW_MIN_HEIGHT

    assert calc_lua_list_height(0, 0, row_height=30) == 96
    assert calc_lua_list_height(1, 0, row_height=30) == 96
    assert calc_lua_list_height(0, 2, row_height=30) == 96
    assert calc_lua_list_height(3, 1, row_height=30) == 96
    assert calc_lua_list_height(4, 2, row_height=30) == 126
    assert calc_lua_list_height(1, 5, row_height=30) == 156
    assert calc_lua_list_height(6, 6, row_height=30) == 186
    assert calc_lua_list_height(7, 3, row_height=30) == 216
    assert calc_lua_list_height(8, 0, row_height=30) == 216
    assert calc_lua_list_height(20, 15, row_height=30) == 216


def test_delegate_paint_plain_text_and_states(
    lua_view: LuaScriptListView,
) -> None:
    lua_view.set_scripts(["<img src=x onerror=alert(1)>.lua"])
    idx = lua_view.script_model.index(0)
    assert idx.data(Qt.ItemDataRole.DisplayRole) == "<img src=x onerror=alert(1)>.lua"

    image = QImage(QSize(280, 30), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        for state in (
            QStyle.StateFlag.State_Enabled,
            QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_MouseOver,
            QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_Selected,
            QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_HasFocus,
            QStyle.StateFlag.State_None,
        ):
            lua_view.script_delegate.set_hovered_action_row(0)
            opt = _view_option(lua_view, state=state)
            lua_view.script_delegate.paint(painter, opt, idx)


def test_hover_leave_clears_delegate_action_row(
    lua_view: LuaScriptListView,
) -> None:
    lua_view.set_scripts(["hover.lua"])
    lua_view.script_delegate.set_hovered_action_row(0)
    assert lua_view.script_delegate.hovered_action_row == 0

    lua_view.leaveEvent(QEvent(QEvent.Type.Leave))
    assert lua_view.script_delegate.hovered_action_row is None


def test_editor_event_ignores_synthetic_invalid_index(
    lua_view: LuaScriptListView,
) -> None:
    lua_view.set_scripts(["a.lua"])
    opt = _view_option(lua_view)
    press_ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(5, 5),
        QPointF(5, 5),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    assert (
        lua_view.script_delegate.editorEvent(
            press_ev, lua_view.script_model, opt, lua_view.script_model.index(99)
        )
        is False
    )
