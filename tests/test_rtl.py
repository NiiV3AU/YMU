"""RTL / BiDi behaviour contracts and direction switching tests."""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

from _harness import apply, drain, themed_manager
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from core.worker_manager import WorkerManager
from ui.i18n.localization_manager import LocalizationManager
from ui.main_window import MainWindow
from ui.widgets.dialogs import AboutDialog
from ui.widgets.toggle_switch import ToggleSwitch

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot

_ARABIC_FALLBACK = {
    "meta": {"name": "العربية", "direction": "rtl"},
    "Sidebar": {
        "Risks": "Risks",
        "Download": "Download",
        "Inject": "Inject",
        "Settings": "Settings",
        "Tooltip": {"Risks": "Risks tooltip"},
        "Mode": {
            "Legacy": "Legacy",
            "Enhanced": "E&E",
            "Tooltip": "Mode switch",
        },
    },
}


def test_arabic_is_rtl(loc_manager: LocalizationManager) -> None:
    assert loc_manager.is_rtl("ar_SA")
    assert loc_manager.get_layout_direction("ar_SA") == Qt.LayoutDirection.RightToLeft


def test_shipped_locales_are_ltr_except_arabic(
    loc_manager: LocalizationManager,
) -> None:
    locales = loc_manager.get_available_locales()
    assert "en_US" in locales
    assert "de_DE" in locales
    for code in locales:
        if code == "ar_SA":
            continue
        assert not loc_manager.is_rtl(code), f"Expected {code} to be LTR"
        assert loc_manager.get_layout_direction(code) == Qt.LayoutDirection.LeftToRight


def test_unknown_locale_defaults_to_ltr(loc_manager: LocalizationManager) -> None:
    assert not loc_manager.is_rtl("xx_YY")
    assert loc_manager.get_layout_direction("xx_YY") == Qt.LayoutDirection.LeftToRight


def test_set_locale_emits_both_signals(loc_manager: LocalizationManager) -> None:
    locales: list[str] = []
    directions: list[Qt.LayoutDirection] = []
    loc_manager.locale_changed.connect(locales.append)
    loc_manager.layout_direction_changed.connect(directions.append)

    loc_manager.set_locale("ar_SA")
    assert locales[-1] == "ar_SA"
    assert directions[-1] == Qt.LayoutDirection.RightToLeft

    loc_manager.set_locale("en_US")
    assert locales[-1] == "en_US"
    assert directions[-1] == Qt.LayoutDirection.LeftToRight


def test_ltr_has_no_rtl_overrides(dark_theme) -> None:
    apply(dark_theme, "dark")
    qss = dark_theme.get_stylesheet("dark")
    assert "/* --- RTL Overrides --- */" not in qss


def test_rtl_appends_overrides_with_theme_border_colour(dark_theme) -> None:
    rtl = themed_manager("dark", is_rtl=True)
    try:
        dark = rtl.get_stylesheet("dark")
        assert "/* --- RTL Overrides --- */" in dark
        assert "border-left: 1px solid #333333;" in dark
        assert "border-right: none;" in dark
        assert "QLabel#DisabledListHeader" in dark

        light = rtl.get_stylesheet("light")
        assert "/* --- RTL Overrides --- */" in light
        assert "border-left: 1px solid #E3E6EA;" in light
    finally:
        apply(dark_theme, "dark")


def test_set_rtl_toggles_overrides_on_the_application(app, dark_theme) -> None:
    dark_theme.set_rtl(True)
    assert "/* --- RTL Overrides --- */" in app.styleSheet()
    dark_theme.set_rtl(False)
    assert "/* --- RTL Overrides --- */" not in app.styleSheet()


def test_rtl_qss_has_no_text_align_overrides() -> None:
    """rtl.qss must not contain text-align rules that break Qt QLabel alignment."""
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
    rtl_qss = os.path.join(repo_root, "src", "ui", "styles", "rtl.qss")
    with open(rtl_qss, encoding="utf-8") as f:
        content = f.read()
    assert "text-align" not in content


def test_toggle_knob_mirrors_with_layout_direction(qtbot: QtBot) -> None:
    switch = ToggleSwitch()
    qtbot.addWidget(switch)

    switch.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    switch.setChecked(False)
    ltr_off = switch._target_knob_position(False)

    switch.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    switch.setChecked(False)
    rtl_off = switch._target_knob_position(False)
    assert ltr_off != rtl_off

    span = float(switch.width() - switch.height())
    assert abs(rtl_off - (ltr_off + span)) < 1e-6


def test_toggle_knob_follows_checked_state_after_direction_change(
    qtbot: QtBot, app
) -> None:
    switch = ToggleSwitch()
    qtbot.addWidget(switch)
    switch.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    switch.setChecked(True)
    ltr_on = switch.knob_animation.endValue()

    switch.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    drain(app)
    assert switch.knob_animation.endValue() != ltr_on


def test_switch_to_rtl_and_back(qtbot: QtBot, app) -> None:
    loc = LocalizationManager()
    loc.data["ar_SA"] = _ARABIC_FALLBACK
    tm = themed_manager("dark", is_rtl=loc.is_rtl())
    workers = WorkerManager()
    window = MainWindow(
        theme_manager=tm,
        worker_manager=workers,
        loc_manager=loc,
        auto_check=False,
    )
    qtbot.addWidget(window)
    try:
        assert window.layoutDirection() == Qt.LayoutDirection.LeftToRight
        assert not tm.is_rtl
        assert "/* --- RTL Overrides --- */" not in app.styleSheet()

        loc.set_locale("ar_SA")
        drain(app)
        assert app.layoutDirection() == Qt.LayoutDirection.RightToLeft
        assert window.layoutDirection() == Qt.LayoutDirection.RightToLeft
        assert tm.is_rtl
        assert "/* --- RTL Overrides --- */" in app.styleSheet()
        assert window.mode_toggle.isRightToLeft()

        loc.set_locale("en_US")
        drain(app)
        assert app.layoutDirection() == Qt.LayoutDirection.LeftToRight
        assert window.layoutDirection() == Qt.LayoutDirection.LeftToRight
        assert not tm.is_rtl
        assert "/* --- RTL Overrides --- */" not in app.styleSheet()
        assert not window.mode_toggle.isRightToLeft()
    finally:
        workers.cleanup()
        window.close()


def test_about_dialog_ltr(qtbot: QtBot) -> None:
    loc = LocalizationManager()
    loc.data["ar_SA"] = _ARABIC_FALLBACK
    loc.set_locale("en_US")
    tm = themed_manager("dark", is_rtl=False)
    dialog = AboutDialog(parent=None, theme_manager=tm, loc_manager=loc)
    qtbot.addWidget(dialog)

    assert dialog.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert "external-link.svg" in str(dialog.btn_website.icon_path)
    assert "external-link.svg" in str(dialog.btn_github.icon_path)

    scroll = dialog.content_stack.widget(0)
    assert scroll.layoutDirection() == Qt.LayoutDirection.LeftToRight
    container = scroll.widget()
    assert container.layoutDirection() == Qt.LayoutDirection.LeftToRight

    label = container.findChild(QLabel)
    assert label is not None
    assert "dir='ltr'" in label.text()
    assert "align='left'" in label.text()
    assert "text-align:left" not in label.text()
    assert re.search(r"<td[^>]*>YMU Version:</td>\s*<td[^>]*>", label.text())


def test_about_dialog_rtl(qtbot: QtBot, dark_theme) -> None:
    loc = LocalizationManager()
    loc.data["ar_SA"] = _ARABIC_FALLBACK
    loc.set_locale("ar_SA")
    tm = themed_manager("dark", is_rtl=True)
    try:
        dialog = AboutDialog(parent=None, theme_manager=tm, loc_manager=loc)
        qtbot.addWidget(dialog)

        assert dialog.layoutDirection() == Qt.LayoutDirection.RightToLeft
        assert "external-link.svg" in str(dialog.btn_website.icon_path)
        assert "external-link.svg" in str(dialog.btn_github.icon_path)

        scroll = dialog.content_stack.widget(0)
        assert scroll.layoutDirection() == Qt.LayoutDirection.RightToLeft
        container = scroll.widget()
        assert container.layoutDirection() == Qt.LayoutDirection.RightToLeft

        label = container.findChild(QLabel)
        assert label is not None
        assert "dir='rtl'" in label.text()
        assert "align='right'" in label.text()
        assert "text-align:right" not in label.text()
        assert re.search(
            r"<td[^>]*>[^<]*&lrm;</td>\s*<td[^>]*>YMU Version:&lrm;</td>",
            label.text(),
        )
    finally:
        loc.set_locale("en_US")
        apply(dark_theme, "dark")


def test_sidebar_buttons_never_clip_across_all_16_locales(qtbot: QtBot, app) -> None:
    """SidebarButton geometry accommodates sizeHint (unchecked & :checked) in all 16 locales."""
    import json

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(repo_root, "translations.json"), encoding="utf-8") as f:
        locales = list(json.load(f).keys())

    workers = WorkerManager()
    loc = LocalizationManager()
    tm = themed_manager("dark", is_rtl=False)
    window = MainWindow(
        theme_manager=tm,
        worker_manager=workers,
        loc_manager=loc,
        auto_check=False,
    )
    qtbot.addWidget(window)
    try:
        window.show()
        for loc_code in locales:
            loc.set_locale(loc_code)
            tm.set_rtl(loc.is_rtl(loc_code))
            drain(app)
            for attr in ("btn_risks", "btn_download", "btn_inject", "btn_settings"):
                btn = getattr(window, attr)
                btn.setChecked(False)
                drain(app)
                assert btn.width() >= btn.sizeHint().width(), (
                    f"{loc_code} {attr} (unchecked) clipped: {btn.width()} < {btn.sizeHint().width()}"
                )
                btn.setChecked(True)
                drain(app)
                assert btn.width() >= btn.sizeHint().width(), (
                    f"{loc_code} {attr} (checked) clipped: {btn.width()} < {btn.sizeHint().width()}"
                )
    finally:
        loc.set_locale("en_US")
        apply(tm, "dark")
        workers.cleanup()
        window.close()


def test_lua_carets_and_fsl_arrow_flip_on_live_rtl_switch(
    qtbot: QtBot, app, worker_manager: WorkerManager, tmp_path
) -> None:
    """Lua row action carets and Settings FSL help arrow flip live on LTR <-> RTL switch."""
    from dataclasses import replace

    from core import menu_modes
    from ui.pages.settings_page import SettingsPage

    scripts_dir = tmp_path / "scripts"
    disabled_dir = scripts_dir / "disabled"
    disabled_dir.mkdir(parents=True)
    (scripts_dir / "en_script.lua").write_text("-- enabled", encoding="utf-8")
    (disabled_dir / "dis_script.lua").write_text("-- disabled", encoding="utf-8")
    mode = replace(
        menu_modes.LEGACY,
        appdata_dir=str(tmp_path),
        scripts_dir=str(scripts_dir),
        disabled_scripts_dir=str(disabled_dir),
    )

    loc = LocalizationManager()
    loc.data["ar_SA"] = {
        **loc.data["en_US"],
        "meta": {"name": "العربية", "direction": "rtl"},
    }
    tm = themed_manager("dark", is_rtl=False)
    page = SettingsPage(
        theme_manager=tm,
        worker_manager=worker_manager,
        loc_manager=loc,
        get_mode=lambda: mode,
    )
    loc.layout_direction_changed.connect(page.setLayoutDirection)
    qtbot.addWidget(page)
    page.show()
    qtbot.waitUntil(
        lambda: (
            page.lua_card.disabled_scripts_list.script_model.rowCount() == 1
            and page.lua_card.enabled_scripts_list.script_model.rowCount() == 1
        ),
        timeout=1500,
    )

    def _first_action_icon(lst) -> str:
        return str(lst.script_delegate.icon_path(lst.layoutDirection()))

    try:
        assert "chevron-right.svg" in _first_action_icon(
            page.lua_card.disabled_scripts_list
        )
        assert "chevron-left.svg" in _first_action_icon(
            page.lua_card.enabled_scripts_list
        )
        assert "arrow-right.svg" in str(page.btn_fsl_help.icon_path)

        loc.set_locale("ar_SA")
        drain(app)
        assert page.lua_card.disabled_scripts_list.script_model.rowCount() == 1
        assert page.lua_card.enabled_scripts_list.script_model.rowCount() == 1
        assert "chevron-left.svg" in _first_action_icon(
            page.lua_card.disabled_scripts_list
        )
        assert "chevron-right.svg" in _first_action_icon(
            page.lua_card.enabled_scripts_list
        )
        assert "arrow-left.svg" in str(page.btn_fsl_help.icon_path)

        loc.set_locale("en_US")
        drain(app)
        assert page.lua_card.disabled_scripts_list.script_model.rowCount() == 1
        assert page.lua_card.enabled_scripts_list.script_model.rowCount() == 1
        assert "chevron-right.svg" in _first_action_icon(
            page.lua_card.disabled_scripts_list
        )
        assert "arrow-right.svg" in str(page.btn_fsl_help.icon_path)
    finally:
        loc.set_locale("en_US")
        apply(tm, "dark")
