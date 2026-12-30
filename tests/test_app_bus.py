"""Tests for AppBus decoupled event hub and modular SettingsPage card integration."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from core import menu_modes
from ui.app_bus import AppBus, get_app_bus, reset_app_bus
from ui.pages.settings import (
    AppearanceCard,
    InjectionCard,
    LuaManagerCard,
    MaintenanceCard,
    PathsCard,
    SettingsCard,
    SettingsPage,
)

if TYPE_CHECKING:
    import pytest
    from PySide6.QtCore import Qt
    from pytestqt.qtbot import QtBot

    from core.worker_manager import WorkerManager
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager


def test_app_bus_singleton() -> None:
    """get_app_bus returns the same instance until reset_app_bus is called."""
    reset_app_bus()
    bus1 = get_app_bus()
    bus2 = get_app_bus()
    assert bus1 is bus2

    reset_app_bus()
    bus3 = get_app_bus()
    assert bus3 is not bus1


def test_app_bus_navigate_signal() -> None:
    """navigate() emits navigate_requested with the target page name."""
    bus = AppBus()
    received: list[str] = []
    bus.navigate_requested.connect(received.append)

    bus.navigate("inject")
    assert received == ["inject"]

    bus.navigate("settings")
    assert received == ["inject", "settings"]


def test_app_bus_notify_signal() -> None:
    """notify() emits notify_requested with correct parameters."""
    bus = AppBus()
    notifications: list[tuple] = []

    def on_notify(
        title, message, icon_type, duration, action_text, action_callback, tag
    ):
        notifications.append(
            (title, message, icon_type, duration, action_text, action_callback, tag)
        )

    bus.notify_requested.connect(on_notify)

    mock_cb = MagicMock()
    bus.notify(
        title="Test Title",
        message="Test Message",
        icon_type="success",
        duration=3000,
        action_text="Action",
        action_callback=mock_cb,
        tag="custom_tag",
    )

    assert len(notifications) == 1
    assert notifications[0] == (
        "Test Title",
        "Test Message",
        "success",
        3000,
        "Action",
        mock_cb,
        "custom_tag",
    )


def test_app_bus_config_save_failed_signal() -> None:
    """config_save_failed emits key_path and error_msg."""
    bus = AppBus()
    received: list[tuple[str, str]] = []
    bus.config_save_failed.connect(lambda k, e: received.append((k, e)))

    bus.config_save_failed.emit("test.key", "disk write error")
    assert received == [("test.key", "disk write error")]


def test_app_bus_gta_dir_changed_signal() -> None:
    """gta_dir_changed signal emits and connects properly."""
    bus = AppBus()
    fired = []
    bus.gta_dir_changed.connect(lambda: fired.append(True))

    bus.gta_dir_changed.emit()
    assert len(fired) == 1


def test_app_bus_close_requested_and_parent_lifecycle(app) -> None:
    """AppBus exposes close_requested signal, request_close() slot, and optional parent ownership."""
    reset_app_bus()
    bus = get_app_bus(parent=app)
    assert bus.parent() is app

    closed: list[bool] = []
    bus.close_requested.connect(lambda: closed.append(True))
    bus.request_close()
    assert closed == [True]

    reset_app_bus()
    bus2 = get_app_bus()
    assert bus2 is not bus
    assert bus2.parent() is None


def test_modular_settings_page_cards_composition(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """SettingsPage must compose all 5 distinct SettingsCard subclasses."""
    page = SettingsPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
    )
    qtbot.addWidget(page)

    assert isinstance(page.appearance_card, AppearanceCard)
    assert isinstance(page.lua_card, LuaManagerCard)
    assert isinstance(page.paths_card, PathsCard)
    assert isinstance(page.injection_card, InjectionCard)
    assert isinstance(page.maintenance_card, MaintenanceCard)
    assert len(page.cards) == 5

    # Check that all cards inherit from SettingsCard
    for card in page.cards:
        assert isinstance(card, SettingsCard)
        assert card.objectName() == "CardFrame"

    assert not hasattr(page, "_cached_gta_dir")
    assert not hasattr(page.paths_card, "_cached_gta_dir")
    assert not hasattr(page, "btn_check_updates")
    assert not hasattr(page.maintenance_card, "btn_check_updates")


def test_settings_card_focusable_widgets(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """Each SettingsCard must return its focusable widgets in logical reading order."""
    page = SettingsPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
    )
    qtbot.addWidget(page)

    app_focus = page.appearance_card.focusable_widgets()
    assert len(app_focus) >= 3  # dark_theme, light_theme, lang_combo

    inj_focus = page.injection_card.focusable_widgets()
    assert len(inj_focus) >= 2  # auto_close_toggle, sound_feedback_toggle

    paths_focus = page.paths_card.focusable_widgets()
    assert (
        len(paths_focus) >= 5
    )  # gta_edit, browse_gta, dll_edit, browse_dll, nobattleye


def test_lua_card_incremental_transfer(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """Transferring a script between enabled and disabled lists updates models incrementally."""
    lua_card = LuaManagerCard(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
    )
    qtbot.addWidget(lua_card)

    lua_card.enabled_scripts_list.set_scripts(["script_a.lua", "script_b.lua"])
    lua_card.disabled_scripts_list.set_scripts(["script_c.lua"])

    assert lua_card.enabled_scripts_list.script_model.rowCount() == 2
    assert lua_card.disabled_scripts_list.script_model.rowCount() == 1

    # Move script_a from enabled to disabled
    success = lua_card._transfer_script_between_lists(
        "script_a.lua",
        lua_card.enabled_scripts_list,
        lua_card.disabled_scripts_list,
    )
    assert success is True
    assert lua_card.enabled_scripts_list.script_model.rowCount() == 1
    assert lua_card.disabled_scripts_list.script_model.rowCount() == 2
    assert lua_card.disabled_scripts_list.script_model.script_at(0) == "script_a.lua"
    assert lua_card.disabled_scripts_list.script_model.script_at(1) == "script_c.lua"


def test_lua_card_refresh_during_running_scan_shows_newest_state(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refresh requested during a scan is not dropped, and the older result never wins."""
    release_first = threading.Event()
    first_running = threading.Event()

    def scan(
        mode_key: str, _appdata: str, _scripts: str, _disabled: str, seq: int
    ) -> tuple[str, int, bool, list[str], list[str]]:
        if seq == 1:
            first_running.set()
            release_first.wait(5)
            return (mode_key, seq, True, [], ["old.lua"])
        return (mode_key, seq, True, ["new.lua"], [])

    monkeypatch.setattr(LuaManagerCard, "_scan_lua_scripts_worker", staticmethod(scan))
    card = LuaManagerCard(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
    )
    qtbot.addWidget(card)
    card._refresh_seq = 0
    try:
        card._refresh_lua_lists(animate=False)
        assert first_running.wait(2)
        card.btn_enable_all_scripts.setEnabled(False)
        card._refresh_lua_lists(animate=False)
        qtbot.waitUntil(
            lambda: card.disabled_scripts_list.script_model.rowCount() == 1,
            timeout=3000,
        )
    finally:
        release_first.set()
    assert worker_manager._pool.waitForDone(3000)
    qtbot.wait(50)
    assert card.disabled_scripts_list.script_model.script_at(0) == "new.lua"
    assert card.enabled_scripts_list.script_model.rowCount() == 0
    assert card.btn_enable_all_scripts.isEnabled()
    assert not card._refresh_worker_pending


def test_battleye_target_shows_the_switch_on_the_settings_page(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """The switch sits below the fold, so the page has to scroll to it."""
    from ui.main_window import MainWindow

    bus = AppBus()
    window = MainWindow(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        auto_check=False,
        app_bus=bus,
    )
    qtbot.addWidget(window)
    window.show()
    bus.navigate("battleye")

    toggle = window.settings_page.nobattleye_toggle
    qtbot.waitUntil(
        lambda: (
            window.content_stack.currentWidget() is window.settings_page
            and toggle.visibleRegion().boundingRect().size() == toggle.size()
        )
    )


def test_main_window_mode_toggle_emits_app_bus_mode_changed(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """Toggling the edition in MainWindow publishes the new MenuMode on AppBus.mode_changed."""
    from unittest.mock import patch

    from ui.main_window import MainWindow

    bus = AppBus()
    emitted: list[str] = []
    bus.mode_changed.connect(lambda mode: emitted.append(mode.key))

    window = MainWindow(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        auto_check=False,
        app_bus=bus,
    )
    qtbot.addWidget(window)

    target_checked = window.current_mode.key != "enhanced"
    expected_key = "enhanced" if target_checked else "legacy"
    with patch.object(window.download_page, "trigger_update_check"):
        window._on_mode_toggled(target_checked)

    assert emitted == [expected_key]


def test_appearance_card_flushes_language_on_hide_without_live_rtl_flip(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """Hiding AppearanceCard commits pending debounced locale to config without half-flipping live UI."""
    from core.config import get_config

    loc_manager.data["ar_SA"] = {
        **loc_manager.data["en_US"],
        "meta": {"name": "العربية", "direction": "rtl"},
    }
    bus = AppBus()
    notifications: list[str] = []
    bus.notify_requested.connect(
        lambda title, *_args, **_kw: notifications.append(title)
    )
    directions: list[Qt.LayoutDirection] = []
    loc_manager.layout_direction_changed.connect(directions.append)

    card = AppearanceCard(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
        app_bus=bus,
    )
    qtbot.addWidget(card)
    card.show()

    ar_index = card.lang_combo.findData("ar_SA")
    assert ar_index >= 0
    card.lang_combo.setCurrentIndex(ar_index)
    assert card._lang_debounce_timer.isActive()

    card.hide()
    assert not card._lang_debounce_timer.isActive()
    assert get_config().get_locale() == "ar_SA"
    assert directions == []
    assert len(notifications) == 1


def test_appearance_card_reverts_theme_buttons_on_config_save_failure(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
    monkeypatch,
) -> None:
    """If theme config save fails, AppearanceCard rolls back checked button state."""
    bus = AppBus()
    card = AppearanceCard(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
        app_bus=bus,
    )
    qtbot.addWidget(card)
    assert card.btn_dark_theme.isChecked() is True

    monkeypatch.setattr(dark_theme.config, "set", lambda *_args, **_kwargs: False)
    card.btn_light_theme.click()

    assert card.btn_dark_theme.isChecked() is True
    assert card.btn_light_theme.isChecked() is False
    assert dark_theme.current_theme == "dark"


def test_injection_card_reverts_toggle_on_config_save_failure(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
    monkeypatch,
) -> None:
    """InjectionCard rolls back Auto-Close toggle when config.set returns False."""
    from core.config import get_config

    card = InjectionCard(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
        app_bus=AppBus(),
    )
    qtbot.addWidget(card)
    assert card.auto_close_toggle.isChecked() is False

    monkeypatch.setattr(get_config(), "set", lambda *_args, **_kwargs: False)
    card.auto_close_toggle.setChecked(True)
    assert card.auto_close_toggle.isChecked() is False
