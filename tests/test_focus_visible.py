"""Tests that focus rings appear for keyboard focus only, plus the colors reported next to them."""

from collections.abc import Generator

import pytest
from _harness import themed_manager
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)
from pytestqt.qtbot import QtBot

from ui.i18n.localization_manager import LocalizationManager
from ui.styles.theme_manager import ThemeManager
from ui.styles.tokens import PALETTES, get_theme_palette
from ui.utils import FocusStealingFilter
from ui.widgets.buttons import StatefulButton
from ui.widgets.dialogs import AboutDialog, LicenseViewerDialog
from ui.widgets.lua_item import LuaScriptListView

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture(params=["dark", "light"])
def theme(request: pytest.FixtureRequest, dark_theme: ThemeManager) -> ThemeManager:
    return themed_manager(request.param, is_rtl=False)


@pytest.fixture(autouse=True)
def focus_filter(app: QApplication) -> Generator[FocusStealingFilter, None, None]:
    flt = FocusStealingFilter()
    app.installEventFilter(flt)
    yield flt
    app.removeEventFilter(flt)


class Form(QWidget):
    def __init__(self, theme: ThemeManager) -> None:
        super().__init__()
        card = QFrame(self)
        card.setObjectName("CardFrame")
        QVBoxLayout(self).addWidget(card)
        layout = QVBoxLayout(card)
        self.edit = QLineEdit("text")
        self.combo = QComboBox()
        self.combo.addItems(["one", "two"])
        self.scripts = LuaScriptListView("enable", theme)
        self.scripts.set_scripts(["test.lua", "other.lua"])
        self.button = StatefulButton("Button", theme_manager=theme)
        for widget in (self.edit, self.combo, self.scripts, self.button):
            layout.addWidget(widget)


@pytest.fixture
def form(qtbot: QtBot, theme: ThemeManager) -> Form:
    form = Form(theme)
    qtbot.addWidget(form)
    form.resize(400, 400)
    form.show()
    form.activateWindow()
    qtbot.waitUntil(form.isActiveWindow)
    qtbot.wait(10)
    if (focused := QApplication.focusWidget()) is not None:
        focused.clearFocus()
    return form


def _image(widget: QWidget) -> QImage:
    return widget.grab().toImage()


def _border(widget: QWidget) -> str:
    image = _image(widget)
    return image.pixelColor(image.width() // 2, 0).name()


def _hex(color: str) -> str:
    return QColor(color).name()


def _row_point(view: LuaScriptListView, row: int = 0) -> QPoint:
    rect = view.visualRect(view.script_model.index(row))
    return QPoint(rect.left() + 30, rect.center().y())


def _has_row_ring(view: LuaScriptListView) -> bool:
    image = view.viewport().grab(view.visualRect(view.currentIndex())).toImage()
    column = [image.pixelColor(image.width() // 2, y) for y in range(image.height())]
    return any(color.green() > color.red() + 30 for color in column)


def test_combo_has_no_ring_after_popup_is_dismissed(qtbot: QtBot, form: Form) -> None:
    resting = _border(form.combo)
    qtbot.mousePress(form.combo, LEFT)
    qtbot.waitUntil(form.combo.view().isVisible)
    form.combo.hidePopup()
    form.activateWindow()
    qtbot.waitUntil(form.combo.hasFocus)
    assert _border(form.combo) == resting


def test_combo_and_list_show_ring_for_tab_focus(
    qtbot: QtBot, form: Form, theme: ThemeManager
) -> None:
    accent = _hex(get_theme_palette(theme.current_theme).accent_focus)
    form.edit.setFocus()
    QTest.keyClick(form.edit, Qt.Key.Key_Tab)
    assert form.combo.hasFocus()
    assert _border(form.combo) == accent

    QTest.keyClick(form.combo, Qt.Key.Key_Tab)
    assert form.scripts.hasFocus()
    assert _border(form.scripts) == accent
    QTest.keyClick(form.scripts, Qt.Key.Key_Down)
    assert _has_row_ring(form.scripts)


def test_clicked_list_gets_grey_border_and_no_row_ring(
    qtbot: QtBot, form: Form, theme: ThemeManager
) -> None:
    pal = get_theme_palette(theme.current_theme)
    qtbot.mouseClick(form.scripts.viewport(), LEFT, pos=_row_point(form.scripts))
    assert form.scripts.hasFocus()
    assert form.scripts.selected_scripts() == ["test.lua"]
    assert _border(form.scripts) == _hex(pal.border_hover)
    assert not _has_row_ring(form.scripts)


def test_click_inside_keyboard_focused_list_drops_the_ring(
    qtbot: QtBot, form: Form, theme: ThemeManager
) -> None:
    pal = get_theme_palette(theme.current_theme)
    form.scripts.setFocus(Qt.FocusReason.TabFocusReason)
    assert _border(form.scripts) == _hex(pal.accent_focus)
    qtbot.mouseClick(form.scripts.viewport(), LEFT, pos=_row_point(form.scripts))
    assert _border(form.scripts) == _hex(pal.border_hover)


def test_clicking_another_control_releases_list_focus(
    qtbot: QtBot, form: Form, theme: ThemeManager
) -> None:
    resting = _border(form.scripts)
    qtbot.mouseClick(form.scripts.viewport(), LEFT, pos=_row_point(form.scripts))
    qtbot.mouseClick(form.button, LEFT)
    assert not form.scripts.hasFocus()
    assert _border(form.scripts) == resting


def test_clicking_another_control_ends_text_input_first(
    qtbot: QtBot, form: Form
) -> None:
    """The control that was clicked must already work with the new text."""
    order: list[str] = []
    form.edit.editingFinished.connect(lambda: order.append("text finished"))
    form.button.clicked.connect(lambda: order.append("button clicked"))
    qtbot.mouseClick(form.edit, LEFT)
    qtbot.keyClicks(form.edit, "new")
    qtbot.mouseClick(form.button, LEFT)
    assert not form.edit.hasFocus()
    assert order == ["text finished", "button clicked"]


def test_text_input_survives_right_click_and_click_on_empty_space(
    qtbot: QtBot, form: Form
) -> None:
    """QLineEdit passes a right press on to its parents, like a click beside it."""
    finished: list[bool] = []
    form.edit.editingFinished.connect(lambda: finished.append(True))
    qtbot.mouseClick(form.edit, LEFT)
    qtbot.keyClicks(form.edit, "new")
    form.edit.selectAll()
    qtbot.mousePress(form.edit, Qt.MouseButton.RightButton)
    qtbot.mousePress(form, LEFT, pos=QPoint(2, 2))
    assert form.edit.hasFocus()
    assert form.edit.selectedText() == form.edit.text()
    assert finished == []


def _license(theme: ThemeManager, loc: LocalizationManager) -> LicenseViewerDialog:
    return LicenseViewerDialog("MIT", "Text\n" * 80, None, theme, loc)


def test_license_text_ring_only_for_keyboard(
    qtbot: QtBot, theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    pal = get_theme_palette(theme.current_theme)
    dialog = _license(theme, loc_manager)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.activateWindow()
    browser = dialog.text_browser
    qtbot.wait(20)
    assert _border(browser) == _hex(pal.border)

    qtbot.mouseClick(browser.viewport(), LEFT, pos=QPoint(40, 40))
    assert browser.hasFocus()
    assert _border(browser) == _hex(pal.border)

    browser.clearFocus()
    browser.setFocus(Qt.FocusReason.TabFocusReason)
    assert _border(browser) == _hex(pal.accent_focus)


def test_license_text_uses_about_panel_color(
    qtbot: QtBot, theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    dialog = _license(theme, loc_manager)
    about = AboutDialog(theme_manager=theme, loc_manager=loc_manager)
    qtbot.addWidget(dialog)
    qtbot.addWidget(about)
    dialog.show()
    about.show()
    panel = _image(about.content_stack).pixelColor(8, 8).name()
    image = _image(dialog.text_browser)
    assert image.pixelColor(6, 6).name() == panel
    assert image.pixelColor(image.width() // 2, image.height() // 2).name() == panel

    dialog.text_browser.setFocus(Qt.FocusReason.TabFocusReason)
    assert _image(dialog.text_browser).pixelColor(6, 6).name() == panel


def test_lua_action_hover_background_is_a_visible_grey(
    qtbot: QtBot, form: Form, theme: ThemeManager
) -> None:
    pal = get_theme_palette(theme.current_theme)
    view = form.scripts
    index = view.script_model.index(0)
    _, button = view.script_delegate.layout_rects(view._option_for_index(index))
    qtbot.mouseMove(view.viewport(), QPoint(2, 2))
    qtbot.mouseMove(view.viewport(), button.center())
    qtbot.waitUntil(lambda: view.script_delegate.hovered_action_row == 0)
    color = _image(view.viewport()).pixelColor(button.left() + 3, button.center().y())
    assert max(color.getRgb()[:3]) - min(color.getRgb()[:3]) <= 6
    row = QColor(pal.bg_hover_subtle)
    assert 10 <= abs(color.lightness() - row.lightness()) <= 40


def test_painted_lua_hover_color_is_a_valid_qcolor() -> None:
    for palette in PALETTES.values():
        assert QColor(palette.lua_item_hover_bg).isValid()
