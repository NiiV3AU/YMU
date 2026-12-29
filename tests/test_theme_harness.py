"""Guards that widget tests run with theme + fonts and that ThemeManager syncs QStyleHints.colorScheme and app icons."""

from unittest.mock import patch

from _harness import (
    DEFAULT_THEME,
    apply,
    apply_default_theme,
    themed_manager,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from pytestqt.qtbot import QtBot

from ui.styles.theme_manager import ThemeManager
from ui.utils import update_app_icon


def test_app_carries_resolved_base_rules(app: QApplication) -> None:
    app.setStyleSheet("")
    apply_default_theme("dark")
    qss = app.styleSheet()
    assert len(qss) > 0
    assert "QPushButton#SidebarButton" in qss
    assert "font-family" in qss
    assert "{ASSET_PATH}" not in qss


def test_theme_switch_changes_stylesheet(app: QApplication) -> None:
    apply_default_theme("dark")
    dark = app.styleSheet()
    apply_default_theme("light")
    light = app.styleSheet()
    assert dark != light
    assert "E3E6EA" in light
    apply_default_theme(DEFAULT_THEME)


def test_invalid_theme_falls_back_to_dark(app: QApplication) -> None:
    with patch("ui.styles.theme_manager.get_config") as mock_cfg:
        mock_cfg.return_value.get.return_value = "non_existent_neon_theme"
        tm = ThemeManager(app)
        assert tm.current_theme == "dark"

    manager = themed_manager("dark")
    apply(manager, "definitely_not_a_theme")
    assert manager.current_theme == "dark"


def test_production_apply_theme_installs_stylesheet_and_syncs_color_scheme_and_icon(
    qtbot: QtBot, app: QApplication
) -> None:
    """Guard main.py's apply_theme(): installs QSS, syncs QStyleHints.setColorScheme, and updates app/window icons."""
    manager = ThemeManager(app)
    top_win = QWidget()
    qtbot.addWidget(top_win)
    hints = app.styleHints()
    with (
        patch.object(manager.config, "set"),
        patch.object(
            hints, "setColorScheme", wraps=hints.setColorScheme
        ) as mock_set_scheme,
    ):
        app.setStyleSheet("")
        manager.apply_theme("dark")
        assert manager.current_theme == "dark"
        mock_set_scheme.assert_called_with(Qt.ColorScheme.Dark)
        assert not app.windowIcon().isNull()
        assert not top_win.windowIcon().isNull()
        dark_taskbar_img = app.windowIcon().pixmap(32, 32).toImage()
        dark_title_img = top_win.windowIcon().pixmap(16, 16).toImage()
        dark_qss = app.styleSheet()
        assert len(dark_qss) > 0

        manager.apply_theme("light")
        assert manager.current_theme == "light"
        mock_set_scheme.assert_called_with(Qt.ColorScheme.Light)
        assert not app.windowIcon().isNull()
        assert not top_win.windowIcon().isNull()
        light_title_img = top_win.windowIcon().pixmap(16, 16).toImage()
        light_qss = app.styleSheet()
        assert dark_qss != light_qss
        # Window titlebar icon (<=24px) reflects the in-app theme
        assert dark_title_img != light_title_img
        # Taskbar icon (app.windowIcon, >=32px) strictly preserves the Windows system theme and does not flip on Qt theme change
        assert app.windowIcon().pixmap(32, 32).toImage() == dark_taskbar_img

        app.setStyleSheet("")
        manager.apply_theme("nonexistent_theme")
        assert manager.current_theme == "dark"
        mock_set_scheme.assert_called_with(Qt.ColorScheme.Dark)
        assert len(app.styleSheet()) > 0

    apply_default_theme(DEFAULT_THEME)


def test_rtl_overrides_only_when_active(app: QApplication) -> None:
    apply_default_theme("dark")
    assert "/* --- RTL Overrides --- */" not in app.styleSheet()

    themed_manager("dark", is_rtl=True)
    assert "/* --- RTL Overrides --- */" in app.styleSheet()
    apply_default_theme(DEFAULT_THEME)


def test_rubik_font_is_registered() -> None:
    assert "Rubik" in QFontDatabase.families()
    assert QFontInfo(QFont("Rubik", 16)).family() == "Rubik"


def test_sidebar_button_padding_is_applied(qtbot: QtBot, app: QApplication) -> None:
    app.setStyleSheet("")
    bare = QPushButton("Inject")
    qtbot.addWidget(bare)
    bare_hint = bare.sizeHint()

    apply_default_theme("dark")
    styled = QPushButton("Inject")
    styled.setObjectName("SidebarButton")
    generic_btn = QPushButton("Inject")
    qtbot.addWidget(styled)
    qtbot.addWidget(generic_btn)

    assert styled.sizeHint().height() > generic_btn.sizeHint().height()
    assert styled.sizeHint().width() > bare_hint.width()
    assert styled.sizeHint().height() > bare_hint.height()


def test_dead_ids_removed_from_dark_and_light_qss(app: QApplication) -> None:
    tm = ThemeManager(app)
    for theme_name in ("dark", "light"):
        content = tm.get_stylesheet(theme_name)
        assert "QLabel#ListHeaderLabel" not in content
        assert "QPushButton#EnableButton:focus" not in content
        assert "QPushButton#DisableButton:focus" not in content


def test_lua_header_action_token_is_26px_geometry(app: QApplication) -> None:
    tm = ThemeManager(app)
    for theme_name in ("dark", "light"):
        content = tm.get_stylesheet(theme_name)
        assert "min-width: 24px;" in content
        assert "max-width: 24px;" in content


def test_apply_current_theme_does_not_rewrite_config(app: QApplication) -> None:
    """Startup apply_current_theme() must not call config.set('theme', ...) when already loaded."""
    tm = ThemeManager(app)
    with patch.object(tm.config, "set") as mock_set:
        tm.apply_current_theme()
    mock_set.assert_not_called()
    apply_default_theme(DEFAULT_THEME)


def test_apply_theme_suppresses_color_scheme_cascade(app: QApplication) -> None:
    """Programmatic setColorScheme inside apply_theme runs with styleHints signals blocked."""
    tm = ThemeManager(app)
    hints = app.styleHints()
    blocked_during_set: list[bool] = []
    orig_set_color_scheme = hints.setColorScheme

    def spy_set_color_scheme(scheme):
        blocked_during_set.append(hints.signalsBlocked())
        return orig_set_color_scheme(scheme)

    with (
        patch.object(tm.config, "set"),
        patch.object(hints, "setColorScheme", side_effect=spy_set_color_scheme),
    ):
        tm.apply_theme("light")

    assert blocked_during_set == [True]
    assert hints.signalsBlocked() is False
    apply_default_theme(DEFAULT_THEME)


def test_taskbar_icon_strictly_follows_windows_theme(app: QApplication) -> None:
    """Verify that the taskbar icon strictly follows the Windows system theme and ignores Qt in-app theme."""
    with patch("ui.utils.is_windows_dark_theme", return_value=True):
        update_app_icon(app, theme="light")
        dark_taskbar_img = app.windowIcon().pixmap(32, 32).toImage()

    with patch("ui.utils.is_windows_dark_theme", return_value=False):
        update_app_icon(app, theme="dark")
        light_taskbar_img = app.windowIcon().pixmap(32, 32).toImage()

    assert dark_taskbar_img != light_taskbar_img
