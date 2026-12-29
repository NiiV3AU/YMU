"""Tests for press feedback, the sliding tab underline, and the theme crossfade."""

from collections.abc import Callable
from unittest.mock import patch

import pytest
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QTabBar, QVBoxLayout, QWidget
from pytestqt.qtbot import QtBot

from core.worker_manager import WorkerManager
from ui.app_bus import get_app_bus
from ui.i18n.localization_manager import LocalizationManager
from ui.main_window import MainWindow
from ui.styles.theme_manager import ThemeManager
from ui.utils import FocusStealingFilter, paused_focus_filter
from ui.widgets.animated_tab_bar import AnimatedTabBar
from ui.widgets.buttons import AnimatedButton, StatefulButton, pressed_scale
from ui.widgets.dialogs import AboutDialog, InfoDialog
from ui.widgets.theme_crossfade import ThemeCrossfade

REDUCED_MOTION = "ui.utils.prefers_reduced_motion"


def test_pressed_scale_depends_on_size() -> None:
    icon_button = pressed_scale(38, 38)
    theme_button = pressed_scale(282, 44)
    wide_button = pressed_scale(532, 44)
    assert 0.90 <= icon_button < theme_button < wide_button < 1.0
    assert 282 * (1 - theme_button) == pytest.approx(4.0)
    assert pressed_scale(0, 0) == pytest.approx(0.90)
    assert pressed_scale(4000, 4000) == pytest.approx(0.99)


@pytest.mark.parametrize("button_class", [StatefulButton, AnimatedButton])
def test_button_gives_way_while_pressed_and_keeps_geometry(
    qtbot: QtBot, dark_theme: ThemeManager, button_class: type[StatefulButton]
) -> None:
    button = button_class("Inject", theme_manager=dark_theme)
    qtbot.addWidget(button)
    button.resize(150, 44)
    button.show()
    geometry, hint = button.geometry(), button.sizeHint()
    resting = button.grab().toImage()

    qtbot.mousePress(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: button._press_scale == pytest.approx(1 - 4 / 150))
    assert button.geometry() == geometry
    assert button.sizeHint() == hint
    assert button.grab().toImage() != resting

    qtbot.mouseRelease(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: button._press_scale == 1.0)


def test_button_recovers_when_disabled_while_pressed(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    button = StatefulButton("Inject", theme_manager=dark_theme)
    qtbot.addWidget(button)
    button.show()
    qtbot.mousePress(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: button._press_scale < 1.0)
    button.setEnabled(False)
    qtbot.waitUntil(lambda: button._press_scale == 1.0)


def test_reduced_motion_disables_press_feedback(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    button = StatefulButton("Inject", theme_manager=dark_theme)
    qtbot.addWidget(button)
    button.show()
    with patch(REDUCED_MOTION, return_value=True):
        qtbot.mousePress(button, Qt.MouseButton.LeftButton)
        qtbot.wait(120)
        assert button._press_scale == 1.0


def _about(theme: ThemeManager, loc: LocalizationManager) -> AboutDialog:
    return AboutDialog(theme_manager=theme, loc_manager=loc)


def _info(theme: ThemeManager, _loc: LocalizationManager) -> InfoDialog:
    return InfoDialog("Info", {"Legacy": "a", "Enhanced": "b", "More": "c"}, theme)


def _tab_rects(bar: QTabBar) -> list[tuple[int, int, int, int]]:
    return [bar.tabRect(i).getRect() for i in range(bar.count())]


@pytest.mark.parametrize("make_dialog", [_about, _info])
@pytest.mark.parametrize("theme_fixture", ["dark_theme", "light_theme", "rtl_theme"])
def test_selecting_a_tab_moves_only_the_underline(
    qtbot: QtBot,
    request: pytest.FixtureRequest,
    loc_manager: LocalizationManager,
    make_dialog: Callable[
        [ThemeManager, LocalizationManager], AboutDialog | InfoDialog
    ],
    theme_fixture: str,
) -> None:
    dialog = make_dialog(request.getfixturevalue(theme_fixture), loc_manager)
    qtbot.addWidget(dialog)
    dialog.show()
    bar = dialog.tab_bar
    assert isinstance(bar, AnimatedTabBar)
    rects, geometry = _tab_rects(bar), bar.geometry()

    for index in (1, 2, 0):
        start = bar.underline_rect()
        bar.setCurrentIndex(index)
        assert bar.is_animating()
        assert bar.underline_rect() == start
        qtbot.waitUntil(lambda: not bar.is_animating())
        tab = bar.tabRect(index)
        underline = bar.underline_rect()
        assert (underline.left(), underline.width()) == (tab.left(), tab.width())
        assert _tab_rects(bar) == rects
        assert bar.geometry() == geometry


def test_tab_underline_snaps_under_reduced_motion(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    dialog = _about(dark_theme, loc_manager)
    qtbot.addWidget(dialog)
    dialog.show()
    with patch(REDUCED_MOTION, return_value=True):
        dialog.tab_bar.setCurrentIndex(2)
    assert not dialog.tab_bar.is_animating()
    assert dialog.tab_bar.underline_rect().left() == dialog.tab_bar.tabRect(2).left()


class _CountingFilter(FocusStealingFilter):
    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.style_changes = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.StyleChange:
            self.style_changes += 1
        return super().eventFilter(watched, event)


def test_theme_switch_bypasses_focus_filter_and_restores_it(
    qtbot: QtBot, app: QApplication, dark_theme: ThemeManager
) -> None:
    widget = QWidget()
    qtbot.addWidget(widget)
    counter = _CountingFilter(app)
    app.installEventFilter(counter)
    try:
        dark_theme.apply_theme("light", save=False)
        assert counter.style_changes == 0
        QApplication.sendEvent(widget, QEvent(QEvent.Type.StyleChange))
        assert counter.style_changes == 1

        with pytest.raises(ValueError, match="boom"), paused_focus_filter(app):
            raise ValueError("boom")
        QApplication.sendEvent(widget, QEvent(QEvent.Type.StyleChange))
        assert counter.style_changes == 2
    finally:
        app.removeEventFilter(counter)
        counter.setParent(None)


def test_crossfade_covers_window_then_removes_itself(
    qtbot: QtBot, dark_theme: ThemeManager
) -> None:
    window = QWidget()
    qtbot.addWidget(window)
    QVBoxLayout(window).addWidget(StatefulButton("A", theme_manager=dark_theme))
    assert ThemeCrossfade.cover(window) is None

    window.show()
    before = window.grab().toImage()
    overlay = ThemeCrossfade.cover(window)
    assert overlay is not None
    assert overlay.geometry() == window.rect()
    dark_theme.apply_theme("light", save=False)
    assert window.grab().toImage() == before

    overlay.fade_out()
    qtbot.waitUntil(lambda: not window.findChildren(ThemeCrossfade))
    assert window.grab().toImage() != before

    with patch(REDUCED_MOTION, return_value=True):
        assert ThemeCrossfade.cover(window) is None


def test_theme_button_click_crossfades_once(
    qtbot: QtBot, dark_theme: ThemeManager, loc_manager: LocalizationManager
) -> None:
    workers = WorkerManager()
    window = MainWindow(
        theme_manager=dark_theme,
        worker_manager=workers,
        loc_manager=loc_manager,
        auto_check=False,
        app_bus=get_app_bus(),
    )
    qtbot.addWidget(window)
    window.show()
    card = window.settings_page.appearance_card

    card.btn_dark_theme.click()
    assert not window.findChildren(ThemeCrossfade)

    card.btn_light_theme.click()
    assert dark_theme.current_theme == "light"
    assert len(window.findChildren(ThemeCrossfade)) == 1

    card.btn_dark_theme.click()
    qtbot.waitUntil(lambda: not window.findChildren(ThemeCrossfade))
    assert dark_theme.current_theme == "dark"
    workers.cleanup(timeout_ms=1000)
