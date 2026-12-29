"""Unit tests for PathLineEdit focus and context menu behavior."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from _harness import drain
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QFocusEvent, QMouseEvent
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from ui.widgets.path_line_edit import PathLineEdit

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot


@pytest.fixture
def path_edit_env(
    qtbot: QtBot, app, dark_theme, loc_manager
) -> tuple[QWidget, QPushButton, PathLineEdit]:
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    btn = QPushButton("Dummy")
    edit = PathLineEdit(
        theme_manager=dark_theme,
        loc_manager=loc_manager,
    )
    edit.setText("C:/Program Files/Rockstar Games/GTA V")
    layout.addWidget(btn)
    layout.addWidget(edit)
    window.show()
    btn.setFocus()
    drain(app)
    return window, btn, edit


def test_single_click_selects_all_when_unfocused(path_edit_env, app) -> None:
    _, _, edit = path_edit_env
    assert not edit.hasFocus()
    assert edit.selectedText() == ""

    pos = QPointF(20, 10)
    press = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    release = QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    edit.mousePressEvent(press)
    edit.mouseReleaseEvent(release)
    drain(app)

    assert edit.hasFocus()
    assert edit.selectedText() == edit.text()


def test_single_click_does_not_reselect_when_already_focused(
    path_edit_env, app
) -> None:
    _, _, edit = path_edit_env
    edit.setFocus()
    edit.setCursorPosition(5)
    edit.deselect()
    assert edit.hasFocus()
    assert edit.selectedText() == ""

    pos = QPointF(30, 10)
    press = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    release = QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    edit.mousePressEvent(press)
    edit.mouseReleaseEvent(release)
    drain(app)

    assert edit.selectedText() == ""


def test_tab_focus_selects_all(path_edit_env, app) -> None:
    _, btn, edit = path_edit_env
    btn.setFocus()
    drain(app)
    assert not edit.hasFocus()

    tab_evt = QFocusEvent(QFocusEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason)
    edit.setFocus(Qt.FocusReason.TabFocusReason)
    edit.focusInEvent(tab_evt)
    drain(app)

    assert edit.selectedText() == edit.text()


def test_drag_selection_preserved(path_edit_env, app) -> None:
    _, btn, edit = path_edit_env
    btn.setFocus()
    drain(app)
    assert not edit.hasFocus()

    pos = QPointF(0, 10)
    press = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    edit.mousePressEvent(press)
    edit.setSelection(0, 5)
    release_pos = QPointF(40, 10)
    release = QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease,
        release_pos,
        release_pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    edit.mouseReleaseEvent(release)
    drain(app)

    assert edit.selectedText() == edit.text()[:5]


def test_context_menu_contains_lucide_actions(path_edit_env) -> None:
    _, _, edit = path_edit_env
    menu = edit._create_context_menu()
    action_texts = [a.text() for a in menu.actions() if not a.isSeparator()]

    assert action_texts == ["Cut", "Copy", "Paste", "Show in Explorer"]

    for action in menu.actions():
        if not action.isSeparator():
            assert not action.icon().isNull(), f"Action {action.text()} missing icon"


def test_context_menu_rtl_direction(path_edit_env) -> None:
    _, _, edit = path_edit_env
    edit.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    menu = edit._create_context_menu()
    assert menu.layoutDirection() == Qt.LayoutDirection.RightToLeft


def test_custom_browse_icon(qtbot: QtBot, dark_theme, loc_manager) -> None:
    edit_file = PathLineEdit(
        theme_manager=dark_theme,
        loc_manager=loc_manager,
        browse_icon="file-search.svg",
    )
    qtbot.addWidget(edit_file)
    assert edit_file.browse_icon == "file-search.svg"


def test_context_menu_uses_standard_key_list_shortcuts(path_edit_env) -> None:
    """Cut/Copy/Paste use setShortcuts(StandardKey) to expose all platform shortcuts."""
    from PySide6.QtGui import QKeySequence

    _, _, edit = path_edit_env
    menu = edit._create_context_menu()
    by_text = {a.text(): a for a in menu.actions() if not a.isSeparator()}
    assert by_text["Cut"].shortcuts() == QKeySequence.keyBindings(
        QKeySequence.StandardKey.Cut
    )
    assert by_text["Copy"].shortcuts() == QKeySequence.keyBindings(
        QKeySequence.StandardKey.Copy
    )
    assert by_text["Paste"].shortcuts() == QKeySequence.keyBindings(
        QKeySequence.StandardKey.Paste
    )


def test_open_in_explorer_selects_files_with_absolute_explorer_path(
    path_edit_env, tmp_path
) -> None:
    """A bare "explorer" would run a planted explorer.exe from the working directory."""
    from unittest.mock import patch

    from core.win32.process import explorer_path

    _, _, edit = path_edit_env
    file = tmp_path / "YimMenu.dll"
    file.touch()
    edit.setText(str(file))

    with patch("core.win32.process.subprocess.Popen") as mock_popen:
        edit._open_in_explorer()
    mock_popen.assert_called_once_with(
        [explorer_path(), "/select,", str(file)], executable=explorer_path()
    )


def test_open_in_explorer_uses_qdesktopservices_for_folders(
    path_edit_env, tmp_path
) -> None:
    """_open_in_explorer opens folders cleanly via QDesktopServices.openUrl."""
    from unittest.mock import patch

    from PySide6.QtCore import QUrl

    _, _, edit = path_edit_env
    folder = tmp_path / "gta_folder"
    folder.mkdir()
    edit.setText(str(folder))

    with patch(
        "ui.widgets.path_line_edit.QDesktopServices.openUrl", return_value=True
    ) as mock_open:
        edit._open_in_explorer()
        mock_open.assert_called_once_with(QUrl.fromLocalFile(str(folder)))
