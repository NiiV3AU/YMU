"""Unit tests for Phase R3: design tokens, SVG icon caching, and Qt dynamic properties."""

import os
import re

from PySide6.QtCore import QEvent, QPointF, QSize, Qt
from PySide6.QtGui import QColor, QEnterEvent, QFocusEvent, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QLabel
from pytestqt.qtbot import QtBot

from core.paths import resource_path
from ui.styles.theme_manager import ThemeManager
from ui.styles.tokens import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    SPACE_LG,
    SPACE_MD,
    SPACE_SM,
    SPACE_XL,
    SPACE_XS,
    ThemePalette,
    get_theme_palette,
)
from ui.utils import (
    _cached_colored_icon,
    _cached_colored_pixmap,
    clear_icon_cache,
    create_colored_icon,
    create_colored_pixmap,
)
from ui.widgets.buttons import StatefulButton


def test_theme_palette_tokens_structure() -> None:
    """Verify palettes are frozen dataclasses with valid hex colors."""
    for pal in (DARK_PALETTE, LIGHT_PALETTE):
        assert isinstance(pal, ThemePalette)
        for field_name in (
            "bg_primary",
            "bg_card",
            "text_primary",
            "text_muted",
            "accent",
            "accent_hover",
            "danger",
            "warning",
            "border",
        ):
            val = getattr(pal, field_name)
            assert isinstance(val, str)
            assert val.startswith("#")

    assert DARK_PALETTE != LIGHT_PALETTE
    assert get_theme_palette("dark") is DARK_PALETTE
    assert get_theme_palette("light") is LIGHT_PALETTE
    assert get_theme_palette("unknown") is DARK_PALETTE


def test_spacing_constants() -> None:
    """Verify progressive layout spacing scale."""
    assert SPACE_XS < SPACE_SM < SPACE_MD < SPACE_LG < SPACE_XL
    assert SPACE_XS == 4
    assert SPACE_SM == 8
    assert SPACE_MD == 16
    assert SPACE_LG == 24
    assert SPACE_XL == 32


def test_theme_manager_palette_tokens(app: QApplication) -> None:
    """ThemeManager exposes typed palette_tokens matching active theme."""
    tm = ThemeManager(app)
    tm.apply_theme("dark")
    assert tm.palette_tokens is DARK_PALETTE

    tm.apply_theme("light")
    assert tm.palette_tokens is LIGHT_PALETTE


def test_svg_icon_and_pixmap_lru_caching() -> None:
    """create_colored_icon and create_colored_pixmap use LRU cache effectively."""
    clear_icon_cache()
    icon_path = resource_path(os.path.join("assets", "icons", "circle-check.svg"))
    assert os.path.exists(icon_path)

    # Initial calls populate the cache
    info_icon_before = _cached_colored_icon.cache_info()
    icon1 = create_colored_icon(icon_path, QColor("#4CAF50"), QSize(16, 16))
    assert not icon1.isNull()
    info_icon_after1 = _cached_colored_icon.cache_info()
    assert info_icon_after1.misses == info_icon_before.misses + 1

    # Second call must hit the cache
    icon2 = create_colored_icon(icon_path, QColor("#4CAF50"), QSize(16, 16))
    assert not icon2.isNull()
    info_icon_after2 = _cached_colored_icon.cache_info()
    assert info_icon_after2.hits == info_icon_after1.hits + 1

    # Pixmap cache
    info_pix_before = _cached_colored_pixmap.cache_info()
    pix1 = create_colored_pixmap(icon_path, QColor("#4CAF50"), QSize(16, 16), dpr=1.0)
    assert not pix1.isNull()
    pix2 = create_colored_pixmap(icon_path, QColor("#4CAF50"), QSize(16, 16), dpr=1.0)
    assert not pix2.isNull()
    info_pix_after = _cached_colored_pixmap.cache_info()
    assert info_pix_after.hits == info_pix_before.hits + 1

    # Clear cache resets entries
    clear_icon_cache()
    assert _cached_colored_icon.cache_info().currsize == 0
    assert _cached_colored_pixmap.cache_info().currsize == 0


def test_stateful_button_preserves_manual_icon_when_icon_path_is_none(
    qtbot: QtBot, app: QApplication
) -> None:
    """LSP check: Calling setIcon on a StatefulButton with icon_path=None must preserve the manual icon."""
    tm = ThemeManager(app)
    btn = StatefulButton(theme_manager=tm, icon_path=None)
    qtbot.addWidget(btn)

    manual_icon = QIcon()
    pix = QPixmap(16, 16)
    pix.fill(Qt.GlobalColor.red)
    manual_icon.addPixmap(pix)

    btn.setIcon(manual_icon)
    assert not btn.icon().isNull()

    # Trigger hover / focus / check events
    btn.setChecked(True)
    assert not btn.icon().isNull()

    btn.setChecked(False)
    assert not btn.icon().isNull()


def test_dynamic_properties_toggle_focus_and_labels(qtbot: QtBot) -> None:
    """Dynamic properties set on labels reflect state changes."""
    label = QLabel("Test Label")
    qtbot.addWidget(label)

    label.setProperty("toggle_focused", "true")
    assert label.property("toggle_focused") == "true"

    label.setProperty("toggle_focused", "false")
    assert label.property("toggle_focused") == "false"

    label.setProperty("status", "detected")
    assert label.property("status") == "detected"


def test_disabled_stateful_button_ignores_hover_and_focus(
    qtbot: QtBot, app: QApplication, monkeypatch
) -> None:
    """Disabled StatefulButton keeps its normal icon on hover/focus and clears pointing-hand cursor."""
    tm = ThemeManager(app)
    icon_path = resource_path(os.path.join("assets", "icons", "x.svg"))
    btn = StatefulButton(
        "",
        theme_manager=tm,
        icon_path=icon_path,
        color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
        color_hover=(DARK_PALETTE.danger, LIGHT_PALETTE.danger),
    )
    qtbot.addWidget(btn)
    btn.show()

    normal_key = btn._icon_normal.cacheKey()
    hover_key = btn._icon_hover.cacheKey()
    assert normal_key != hover_key

    hovered = [True]
    monkeypatch.setattr(btn, "underMouse", lambda: hovered[0])

    btn.setEnabled(False)
    assert btn.cursor().shape() != Qt.CursorShape.PointingHandCursor
    assert btn.icon().cacheKey() == normal_key

    enter_evt = QEnterEvent(QPointF(5.0, 5.0), QPointF(5.0, 5.0), QPointF(5.0, 5.0))
    btn.enterEvent(enter_evt)
    focus_evt = QFocusEvent(QEvent.Type.FocusIn)
    btn.focusInEvent(focus_evt)
    btn.updateIcon()
    assert btn.icon().cacheKey() == normal_key

    btn.setEnabled(True)
    assert btn.cursor().shape() == Qt.CursorShape.PointingHandCursor
    assert btn.icon().cacheKey() == hover_key

    hovered[0] = False
    btn.updateIcon()
    assert btn.icon().cacheKey() == normal_key


def test_lua_header_action_disabled_preserves_border_in_qss(
    app: QApplication,
) -> None:
    """Empty Lua list bulk-action buttons keep a visible muted border in dark and light QSS."""
    tm = ThemeManager(app)
    for theme_name, expected_border in (
        ("dark", "#333333"),
        ("light", "#E3E6EA"),
    ):
        qss = tm.get_stylesheet(theme_name)
        match = re.search(
            r"QPushButton#LuaHeaderAction:disabled\s*\{([^}]*)\}",
            qss,
            re.DOTALL,
        )
        assert match is not None, f"Missing :disabled block in {theme_name}"
        block = match.group(1)
        assert "border-color: transparent" not in block
        assert expected_border in block
        assert "background-color: transparent" in block


def test_qss_tokens_disabled_states_and_no_ineffective_properties(
    app: QApplication,
) -> None:
    """Generated stylesheets resolve all tokens, omit dead QSS properties, and style :disabled states."""
    from ui.styles.tokens import FONT_FAMILY_LTR, FONT_FAMILY_MONO, FONT_FAMILY_RTL

    assert "Rubik" in FONT_FAMILY_LTR
    assert "Rubik" in FONT_FAMILY_RTL
    assert "Consolas" in FONT_FAMILY_MONO

    tm = ThemeManager(app)
    for theme_name in ("dark", "light"):
        qss = tm.get_stylesheet(theme_name)
        assert "QWidget" in qss
        # No unresolved placeholders
        assert not re.search(r"\{[A-Z0-9_]+\}", qss)
        # Ineffective QSS properties removed
        assert not re.search(
            r"QPushButton#(?:SidebarButton|LinkButton)\s*\{[^}]*spacing:",
            qss,
            re.DOTALL,
        )
        assert not re.search(r"QTabBar::tab[^}]*qproperty-alignment", qss, re.DOTALL)
        # Required :disabled selectors present
        for selector in (
            "QComboBox:disabled",
            "QLineEdit:disabled",
            "QFrame#CardFrame QListView#LuaScriptsList:disabled",
            "QPushButton#LinkButton:disabled",
            "QPushButton#RefreshButton:disabled",
            "QPushButton#InfoButton:disabled",
            "QPushButton#SidebarButton:disabled",
            "QPushButton#ThemeButton:disabled",
        ):
            assert selector in qss, f"Missing {selector} in {theme_name} QSS"
