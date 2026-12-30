"""Tests for SettingsPage path editing, manual input, and validation."""

from __future__ import annotations

import dataclasses
import os
import threading
from typing import TYPE_CHECKING

import pytest
from _harness import drain
from PySide6.QtCore import Qt

from core import menu_modes, process_manager
from core.config import get_config
from core.maintenance import FslStatus
from ui.pages.settings_page import SettingsPage

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytestqt.qtbot import QtBot


@pytest.fixture
def settings_page(
    qtbot: QtBot, dark_theme, worker_manager, loc_manager
) -> SettingsPage:
    get_config().set("paths.gta_dir", None)
    get_config().set("paths.custom_dll", None)
    page = SettingsPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
    )
    qtbot.addWidget(page)
    return page


def test_apply_valid_gta_dir(settings_page: SettingsPage, tmp_path: Path) -> None:
    """A valid directory containing GTA5.exe is saved to config and normalized."""
    gta_dir = str(tmp_path / "GTA5_Dir")
    os.makedirs(gta_dir, exist_ok=True)
    with open(os.path.join(gta_dir, "GTA5.exe"), "w", encoding="utf-8") as f:
        f.write("mock")

    assert settings_page._apply_gta_dir(f'"{gta_dir}"')
    assert get_config().get("paths.gta_dir") == gta_dir
    assert settings_page.gta_dir_edit.text() == gta_dir


def test_apply_gta_exe_path_auto_resolves_to_directory(
    settings_page: SettingsPage, tmp_path: Path
) -> None:
    """If user pastes path to GTA5.exe, it auto-resolves to its parent folder."""
    gta_dir = str(tmp_path / "GTA5_Dir")
    os.makedirs(gta_dir, exist_ok=True)
    exe_path = os.path.join(gta_dir, "gta5_enhanced.exe")
    with open(exe_path, "w", encoding="utf-8") as f:
        f.write("mock")

    assert settings_page._apply_gta_dir(f'  "{exe_path}"  ')
    assert get_config().get("paths.gta_dir") == gta_dir
    assert settings_page.gta_dir_edit.text() == gta_dir


def test_reject_invalid_gta_dir_missing(
    settings_page: SettingsPage, tmp_path: Path
) -> None:
    """Non-existent directory is rejected and returns False."""
    fake_path = str(tmp_path / "non_existent")
    assert not settings_page._apply_gta_dir(fake_path)
    assert get_config().get("paths.gta_dir") is None


def test_reject_gta_dir_without_executable(
    settings_page: SettingsPage, tmp_path: Path
) -> None:
    """Directory without GTA V executables is rejected."""
    empty_dir = str(tmp_path / "empty_folder")
    os.makedirs(empty_dir, exist_ok=True)
    assert not settings_page._apply_gta_dir(empty_dir)
    assert get_config().get("paths.gta_dir") is None


def test_apply_valid_custom_dll(settings_page: SettingsPage, tmp_path: Path) -> None:
    """A valid existing .dll file is accepted."""
    dll_path = str(tmp_path / "custom.dll")
    with open(dll_path, "w", encoding="utf-8") as f:
        f.write("mock dll")

    assert settings_page._apply_custom_dll(f'"{dll_path}"')
    assert get_config().get("paths.custom_dll") == dll_path
    assert settings_page.custom_dll_edit.text() == dll_path


def test_battleye_switch_uses_a_folder_that_was_only_pasted(
    settings_page: SettingsPage,
    qtbot: QtBot,
    app,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clicking the switch right after pasting must not write into the old folder."""
    from core import process_manager
    from ui.utils import FocusStealingFilter

    for name in ("old", "new"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "GTA5.exe").touch()
    written: list[str] = []
    monkeypatch.setattr(
        process_manager,
        "set_nobattleye_enabled",
        lambda gta_dir, _enabled: written.append(gta_dir) is None,
    )
    assert settings_page._apply_gta_dir(str(tmp_path / "old"))
    settings_page.show()
    settings_page.activateWindow()
    qtbot.waitUntil(settings_page.isActiveWindow)

    focus_filter = FocusStealingFilter()
    app.installEventFilter(focus_filter)
    try:
        settings_page.gta_dir_edit.setFocus()
        settings_page.gta_dir_edit.selectAll()
        qtbot.keyClicks(settings_page.gta_dir_edit, str(tmp_path / "new"))
        qtbot.mouseClick(settings_page.nobattleye_toggle, Qt.MouseButton.LeftButton)
    finally:
        app.removeEventFilter(focus_filter)

    qtbot.waitUntil(lambda: bool(written))
    assert written == [str(tmp_path / "new")]


def test_reject_custom_dll_not_dll_extension(
    settings_page: SettingsPage, tmp_path: Path
) -> None:
    """A file not ending in .dll is rejected."""
    txt_path = str(tmp_path / "custom.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("mock txt")

    assert not settings_page._apply_custom_dll(txt_path)
    assert get_config().get("paths.custom_dll") is None


def test_editing_finished_reverts_on_failure(
    settings_page: SettingsPage, tmp_path: Path
) -> None:
    """When user types invalid path, editingFinished resets the edit to prior value."""
    valid_dir = str(tmp_path / "valid_gta")
    os.makedirs(valid_dir, exist_ok=True)
    with open(os.path.join(valid_dir, "playgtav.exe"), "w", encoding="utf-8") as f:
        f.write("mock")

    settings_page._apply_gta_dir(valid_dir)
    assert settings_page.gta_dir_edit.text() == valid_dir

    settings_page.gta_dir_edit.setText("invalid_garbage_path")
    settings_page._on_gta_dir_editing_finished()

    assert settings_page.gta_dir_edit.text() == valid_dir
    assert get_config().get("paths.gta_dir") == valid_dir


def test_editing_finished_clears_on_empty(
    settings_page: SettingsPage, tmp_path: Path
) -> None:
    """Emptying the line edit clears the configured path."""
    valid_dir = str(tmp_path / "valid_gta")
    os.makedirs(valid_dir, exist_ok=True)
    with open(os.path.join(valid_dir, "playgtav.exe"), "w", encoding="utf-8") as f:
        f.write("mock")

    settings_page._apply_gta_dir(valid_dir)
    settings_page.gta_dir_edit.setText("")
    settings_page._on_gta_dir_editing_finished()

    assert settings_page.gta_dir_edit.text() == ""
    assert get_config().get("paths.gta_dir") is None


@pytest.mark.parametrize("key", ["gta_dir", "custom_dll"])
def test_emptied_path_field_comes_back_when_saving_fails(
    settings_page: SettingsPage, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    """An empty field would claim that the path is no longer in use."""
    card = settings_page.paths_card
    edit = getattr(card, f"{key}_edit")
    get_config().set(f"paths.{key}", "D:\\stored")
    edit.setText("D:\\stored")
    monkeypatch.setattr("core.config.YmuConfig._write_locked", lambda *_a: False)

    edit.clear()
    edit.editingFinished.emit()

    assert get_config().get(f"paths.{key}") == "D:\\stored"
    assert edit.text() == "D:\\stored"


def test_refresh_buttons_geometry(settings_page: SettingsPage) -> None:
    """Verify the Lua refresh and language update buttons are 44x44 and icons are 20x20."""
    assert settings_page.btn_refresh_luas.width() == 44
    assert settings_page.btn_refresh_luas.height() == 44
    assert settings_page.btn_refresh_luas.iconSize().width() == 20
    assert settings_page.btn_refresh_luas.iconSize().height() == 20

    assert settings_page.btn_update_lang.width() == 44
    assert settings_page.btn_update_lang.height() == 44
    assert settings_page.btn_update_lang.iconSize().width() == 20
    assert settings_page.btn_update_lang.iconSize().height() == 20


def test_semantic_icon_paths(settings_page: SettingsPage) -> None:
    """Verify semantic icons: external link for discovery/FSL, folder-open for directories, search icons for browse."""
    assert "external-link.svg" in str(settings_page.btn_discover_luas.icon_path)
    assert "arrow-right.svg" in str(settings_page.btn_fsl_help.icon_path)
    assert "file-text.svg" in str(settings_page.btn_open_log.icon_path)
    assert "folder-open.svg" in str(settings_page.btn_open_scripts_folder.icon_path)
    assert "folder-open.svg" in str(settings_page.btn_open_folder.icon_path)
    assert "folder-open.svg" in str(settings_page.btn_open_ymu_folder.icon_path)
    assert "folder-search.svg" in str(settings_page.btn_browse_gta.icon_path)
    assert "file-search.svg" in str(settings_page.btn_browse_dll.icon_path)
    assert "database-zap.svg" in str(settings_page.btn_reset_caches.icon_path)
    assert settings_page.gta_dir_edit.browse_icon == "folder-search.svg"
    assert settings_page.custom_dll_edit.browse_icon == "file-search.svg"
    assert settings_page.btn_open_log.iconSize().width() == 20
    assert settings_page.btn_open_log.iconSize().height() == 20
    assert settings_page.btn_reset_caches.iconSize().width() == 20
    assert settings_page.btn_reset_caches.iconSize().height() == 20
    assert settings_page.btn_fsl_help.iconSize().width() == 20
    assert settings_page.btn_fsl_help.iconSize().height() == 20


def test_lua_header_action_geometry(settings_page: SettingsPage, app) -> None:
    """Lua header action buttons ('Enable All' / 'Disable All') retain 26x26 square geometry."""
    settings_page.show()
    drain(app)
    b_enable = settings_page.btn_enable_all_scripts
    b_disable = settings_page.btn_disable_all_scripts
    assert b_enable.width() == 26
    assert b_enable.height() == 26
    assert b_disable.width() == 26
    assert b_disable.height() == 26


def test_refused_language_change_is_reported_only_once(
    settings_page: SettingsPage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MainWindow reports every failed save, so the card stays silent."""
    card = settings_page.appearance_card
    reports: list[object] = []
    monkeypatch.setattr(card, "notify", lambda *args, **_kw: reports.append(args))
    monkeypatch.setattr("core.config.YmuConfig._write_locked", lambda *_a: False)
    get_config().save_failed.connect(lambda *args: reports.append(args))
    before = card.lang_combo.currentIndex()

    card.lang_combo.setCurrentIndex(before + 1)
    card.flush_pending_language_change()

    assert [report[0] for report in reports] == ["locale"]
    assert card.lang_combo.currentIndex() == before


def test_fsl_help_navigates_to_risks_page(settings_page: SettingsPage) -> None:
    """Clicking FSL Info button emits navigate_requested('risks') on AppBus."""
    from ui.app_bus import get_app_bus

    navigated: list[str] = []
    bus = get_app_bus()
    bus.navigate_requested.connect(navigated.append)
    try:
        settings_page.btn_fsl_help.click()
    finally:
        bus.navigate_requested.disconnect(navigated.append)
    assert navigated == ["risks"]


def test_legacy_only_settings_and_mode_labels(
    qtbot: QtBot,
    dark_theme,
    worker_manager,
    loc_manager,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy-only settings lock with ForbiddenCursor in Enhanced mode and read debug.external_console."""
    legacy_settings = tmp_path / "legacy_settings.json"
    legacy_settings.write_text(
        '{"debug": {"external_console": true}}', encoding="utf-8"
    )
    enhanced_settings = tmp_path / "enhanced_settings.json"
    enhanced_settings.write_text(
        '{"debug": {"external_console": true}}', encoding="utf-8"
    )

    legacy_mode = menu_modes.MenuMode(
        **{
            **{
                f.name: getattr(menu_modes.LEGACY, f.name)
                for f in menu_modes.LEGACY.__dataclass_fields__.values()
            },
            "settings_file": str(legacy_settings),
        }
    )
    enhanced_mode = menu_modes.MenuMode(
        **{
            **{
                f.name: getattr(menu_modes.ENHANCED, f.name)
                for f in menu_modes.ENHANCED.__dataclass_fields__.values()
            },
            "settings_file": str(enhanced_settings),
        }
    )

    current_mode = [legacy_mode]
    page = SettingsPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: current_mode[0],
    )
    qtbot.addWidget(page)

    # Legacy state
    assert page.auto_reload_toggle.isInteractive() is True
    assert page.debug_console_toggle.isInteractive() is True
    assert page.debug_console_toggle.isChecked() is True
    assert page.lua_card.auto_reload_label.property("unsupported") != "true"
    assert page.maintenance_card.debug_console_label.property("unsupported") != "true"
    assert (
        page.lua_card.auto_reload_label.cursor().shape() == Qt.CursorShape.ArrowCursor
    )
    assert (
        page.maintenance_card.debug_console_label.cursor().shape()
        == Qt.CursorShape.ArrowCursor
    )
    assert "Open YimMenu Folder" in page.btn_open_folder.text()
    assert "Open YimMenu Log" in page.btn_open_log.text()

    # Switch to Enhanced -> locked, greyed out, ForbiddenCursor, V2 button labels
    current_mode[0] = enhanced_mode
    page.on_mode_changed(enhanced_mode)

    assert page.auto_reload_toggle.isInteractive() is False
    assert page.debug_console_toggle.isInteractive() is False
    assert page.auto_reload_toggle.isChecked() is False
    assert page.debug_console_toggle.isChecked() is False
    assert page.auto_reload_toggle.cursor().shape() == Qt.CursorShape.ForbiddenCursor
    assert page.debug_console_toggle.cursor().shape() == Qt.CursorShape.ForbiddenCursor
    assert page.lua_card.auto_reload_label.property("unsupported") == "true"
    assert page.maintenance_card.debug_console_label.property("unsupported") == "true"
    assert (
        page.lua_card.auto_reload_label.cursor().shape()
        == Qt.CursorShape.ForbiddenCursor
    )
    assert (
        page.maintenance_card.debug_console_label.cursor().shape()
        == Qt.CursorShape.ForbiddenCursor
    )
    assert "Legacy only" in page.lua_card.auto_reload_label.text()
    assert "Legacy only" in page.maintenance_card.debug_console_label.text()
    assert (
        "Only available in YimMenu Legacy" in page.lua_card.auto_reload_label.toolTip()
    )
    assert (
        "Only available in YimMenu Legacy"
        in page.maintenance_card.debug_console_label.toolTip()
    )
    assert "Open YimMenuV2 Folder" in page.btn_open_folder.text()
    assert "Open YimMenuV2 Log" in page.btn_open_log.text()

    # Guard against writes when in Enhanced mode
    page.lua_card._on_auto_reload_toggled(True)
    page.maintenance_card._on_debug_console_toggled(True)
    assert "enable_auto_reload_changed_scripts" not in enhanced_settings.read_text(
        encoding="utf-8"
    )

    # Writes in Legacy mode hit debug.external_console (not logging.external_console)
    current_mode[0] = legacy_mode
    page.on_mode_changed(legacy_mode)
    assert page.auto_reload_toggle.isInteractive() is True
    assert page.debug_console_toggle.isInteractive() is True
    assert page.debug_console_toggle.isChecked() is True
    assert page.lua_card.auto_reload_label.property("unsupported") == "false"
    assert page.maintenance_card.debug_console_label.property("unsupported") == "false"
    assert (
        page.lua_card.auto_reload_label.cursor().shape() == Qt.CursorShape.ArrowCursor
    )
    assert (
        page.maintenance_card.debug_console_label.cursor().shape()
        == Qt.CursorShape.ArrowCursor
    )
    assert "Open YimMenu Folder" in page.btn_open_folder.text()

    opened_urls: list[str] = []
    monkeypatch.setattr(
        "ui.pages.settings.maintenance_card.open_external_url",
        lambda u: opened_urls.append(u) or True,
    )
    page.btn_report_bug.click()
    page.btn_request_feature.click()
    assert opened_urls == [
        "https://github.com/NiiV3AU/YMU/issues/new?template=bug_report.yaml",
        "https://github.com/NiiV3AU/YMU/issues/new?template=feature_request.yaml",
    ]


@pytest.mark.parametrize("content", [None, "{}", '{"debug": {"logs": {}}}'])
def test_console_switch_shows_the_menu_default(
    qtbot: QtBot,
    dark_theme,
    worker_manager,
    loc_manager,
    tmp_path: Path,
    content: str | None,
) -> None:
    """YimMenu opens its console unless settings.json says otherwise."""
    settings_file = tmp_path / "settings.json"
    if content is not None:
        settings_file.write_text(content, encoding="utf-8")
    mode = dataclasses.replace(menu_modes.LEGACY, settings_file=str(settings_file))
    page = SettingsPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: mode,
    )
    qtbot.addWidget(page)

    assert page.debug_console_toggle.isChecked() is True
    assert page.auto_reload_toggle.isChecked() is False


def test_settings_page_starts_locked_in_enhanced_mode(
    qtbot: QtBot,
    dark_theme,
    worker_manager,
    loc_manager,
    tmp_path: Path,
) -> None:
    """Initializing SettingsPage directly in Enhanced mode locks Legacy-only controls immediately."""
    enhanced_settings = tmp_path / "enhanced_settings.json"
    enhanced_settings.write_text(
        '{"debug": {"external_console": true}}', encoding="utf-8"
    )
    enhanced_mode = menu_modes.MenuMode(
        **{
            **{
                f.name: getattr(menu_modes.ENHANCED, f.name)
                for f in menu_modes.ENHANCED.__dataclass_fields__.values()
            },
            "settings_file": str(enhanced_settings),
        }
    )
    page = SettingsPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: enhanced_mode,
    )
    qtbot.addWidget(page)

    assert page.auto_reload_toggle.isInteractive() is False
    assert page.debug_console_toggle.isInteractive() is False
    assert page.lua_card.auto_reload_label.property("unsupported") == "true"
    assert page.maintenance_card.debug_console_label.property("unsupported") == "true"
    assert (
        page.lua_card.auto_reload_label.cursor().shape()
        == Qt.CursorShape.ForbiddenCursor
    )
    assert (
        page.maintenance_card.debug_console_label.cursor().shape()
        == Qt.CursorShape.ForbiddenCursor
    )
    assert "Open YimMenuV2 Folder" in page.btn_open_folder.text()


def test_lua_refresh_button_animates_across_refresh(
    qtbot: QtBot, settings_page: SettingsPage
) -> None:
    """Startup sync avoids spinning the refresh button; manual clicks animate across refresh."""
    assert settings_page.btn_refresh_luas.isEnabled() is True
    assert settings_page.btn_refresh_luas._is_animating is False

    settings_page.btn_refresh_luas.click()

    assert settings_page.btn_refresh_luas.isEnabled() is False
    assert settings_page.btn_refresh_luas._is_animating is True

    qtbot.waitUntil(
        lambda: (
            settings_page.btn_refresh_luas.isEnabled()
            and not settings_page.btn_refresh_luas._is_animating
        ),
        timeout=1500,
    )


def test_reopened_page_shows_files_changed_outside_of_ymu(
    qtbot: QtBot, two_editions
) -> None:
    page, dirs, _select = two_editions
    page.show()
    qtbot.waitUntil(lambda: "Not found" in page.fsl_status_label.text(), timeout=1500)
    page.hide()

    (dirs["legacy"] / "WINMM.dll").touch()
    (dirs["legacy"] / "commandline.txt").write_text("-nobattleye\n", encoding="utf-8")
    page.show()
    qtbot.waitUntil(page.nobattleye_toggle.isChecked, timeout=1500)
    assert "Detected" in page.fsl_status_label.text()


def test_lua_transfer_prevents_duplicate_rows_and_runs_bulk_toggle_async(
    qtbot: QtBot,
    settings_page: SettingsPage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Moving an existing item avoids duplicates and bulk toggle/moves delegate asynchronously."""
    settings_page.lua_card.enabled_scripts_list.set_scripts(["demo.lua", "fresh.lua"])
    settings_page.lua_card.disabled_scripts_list.set_scripts(["Demo.lua"])

    assert (
        settings_page.lua_card._transfer_script_between_lists(
            "demo.lua",
            settings_page.lua_card.enabled_scripts_list,
            settings_page.lua_card.disabled_scripts_list,
        )
        is False
    )
    assert settings_page.lua_card.disabled_scripts_list.script_model.rowCount() == 1

    assert (
        settings_page.lua_card._transfer_script_between_lists(
            "fresh.lua",
            settings_page.lua_card.enabled_scripts_list,
            settings_page.lua_card.disabled_scripts_list,
        )
        is True
    )
    assert settings_page.lua_card.disabled_scripts_list.script_model.rowCount() == 2

    calls: list[str] = []
    monkeypatch.setattr(
        settings_page.worker_manager,
        "run_exclusive",
        lambda key, fn, *a, **kw: calls.append(key) or True,
    )
    settings_page.lua_card._start_bulk_toggle(disable=True)
    assert calls == ["lua_bulk_legacy"]


def _hold_scan(
    scan: Callable[..., dict[str, list[str]]],
    dirs: tuple[str, ...],
    scanned: threading.Event,
    release: threading.Event,
    scan_after_release: bool,
) -> dict[str, list[str]]:
    """Runs a script scan before or after `release` and returns only after it."""
    result = {} if scan_after_release else scan(*dirs)
    scanned.set()
    release.wait(5)
    return scan(*dirs) if scan_after_release else result


@pytest.mark.parametrize("scan_sees_move", [False, True])
def test_lua_move_during_a_running_scan_ends_with_correct_lists(
    qtbot: QtBot,
    settings_page: SettingsPage,
    monkeypatch: pytest.MonkeyPatch,
    scan_sees_move: bool,
) -> None:
    """A scan that started before a move must not bring the old lists back."""
    from core import lua_manager

    card = settings_page.lua_card
    mode = card.get_mode()
    os.makedirs(mode.disabled_scripts_dir, exist_ok=True)
    script = os.path.join(mode.scripts_dir, "racer.lua")
    with open(script, "w", encoding="utf-8") as f:
        f.write("-- lua")

    def shown() -> tuple[bool, bool]:
        return (
            "racer" in card.enabled_scripts_list.script_model.scripts(),
            "racer" in card.disabled_scripts_list.script_model.scripts(),
        )

    try:
        card._refresh_lua_lists(animate=False)
        qtbot.waitUntil(lambda: shown() == (True, False), timeout=1500)

        scanned, release = threading.Event(), threading.Event()
        real_get_scripts = lua_manager.get_scripts
        monkeypatch.setattr(
            "ui.pages.settings.lua_card.lua_manager.get_scripts",
            lambda *dirs: _hold_scan(
                real_get_scripts, dirs, scanned, release, scan_sees_move
            ),
        )
        card._refresh_lua_lists(animate=False)
        assert scanned.wait(2)
        monkeypatch.setattr(
            "ui.pages.settings.lua_card.lua_manager.get_scripts", real_get_scripts
        )

        moves: list[object] = []
        real_finished = card._on_move_scripts_finished
        monkeypatch.setattr(
            card,
            "_on_move_scripts_finished",
            lambda result: (real_finished(result), moves.append(result)),
        )
        card._disable_single_script("racer")
        qtbot.waitUntil(lambda: bool(moves), timeout=1500)
        release.set()
        qtbot.waitUntil(
            lambda: card.worker_manager._pool.activeThreadCount() == 0, timeout=1500
        )
        qtbot.wait(50)
        assert shown() == (False, True)
        assert not card._refresh_worker_pending
    finally:
        for folder in (mode.scripts_dir, mode.disabled_scripts_dir):
            path = os.path.join(folder, "racer.lua")
            if os.path.exists(path):
                os.remove(path)


def test_lua_single_move_failure_notifies_error(
    qtbot: QtBot,
    settings_page: SettingsPage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failed script enable/disable notifies user via AppBus."""
    from ui.app_bus import get_app_bus

    notified: list[tuple[str, str]] = []
    bus = get_app_bus()
    bus.notify_requested.connect(
        lambda title, msg, icon_type="info", **_kw: notified.append((icon_type, msg))
    )
    try:
        monkeypatch.setattr(
            "ui.pages.settings.lua_card.lua_manager.enable_script",
            lambda *_a, **_kw: False,
        )
        settings_page.lua_card._enable_single_script("broken.lua")
        qtbot.waitUntil(lambda: len(notified) >= 1, timeout=1500)
        assert notified[-1][0] == "error"
        assert "broken.lua" in notified[-1][1]
    finally:
        bus.notify_requested.disconnect()


def test_lua_bulk_toggle_names_scripts_that_stayed(
    qtbot: QtBot,
    settings_page: SettingsPage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Safe Mode reports a script it could not move next to the number of moved ones."""
    from ui.app_bus import get_app_bus

    notified: list[tuple[str, str]] = []
    bus = get_app_bus()
    bus.notify_requested.connect(
        lambda title, msg, icon_type="info", **_kw: notified.append((icon_type, msg))
    )
    try:
        monkeypatch.setattr(
            "ui.pages.settings.lua_card.bulk_toggle_scripts",
            lambda *_a, **_kw: (2, ["locked", *(f"script_{i}" for i in range(60))]),
        )
        settings_page.lua_card._start_bulk_toggle(disable=True)
        qtbot.waitUntil(lambda: len(notified) >= 2, timeout=1500)
        assert [icon_type for icon_type, _ in notified] == ["info", "error"]
        assert "2" in notified[0][1]
        assert "locked" in notified[1][1]
        assert "script_59" not in notified[1][1]
        assert "+53" in notified[1][1]
    finally:
        bus.notify_requested.disconnect()


def test_paths_card_alignment_and_nobattleye_check_race_guard(
    qtbot: QtBot,
    settings_page: SettingsPage,
) -> None:
    """PathsCard uses AlignLeading for labels, QSignalBlocker, and guards against stale toggle results."""
    from PySide6.QtCore import QSignalBlocker

    paths_card = settings_page.paths_card
    assert bool(paths_card.fsl_status_label.alignment() & Qt.AlignmentFlag.AlignLeading)

    with QSignalBlocker(paths_card.nobattleye_toggle):
        paths_card.nobattleye_toggle.setChecked(True)
    paths_card._active_nobattleye_toggles.add("legacy")

    paths_card._on_nobattleye_check_finished(
        ("legacy", None, False, FslStatus.MISSING, 0)
    )
    assert paths_card.nobattleye_toggle.isChecked() is True

    paths_card._active_nobattleye_toggles.discard("legacy")
    paths_card._on_nobattleye_check_finished(
        ("legacy", None, False, FslStatus.MISSING, 0)
    )
    assert paths_card.nobattleye_toggle.isChecked() is False


def test_outcome_of_the_other_edition_is_reported_without_an_action(
    two_editions,
) -> None:
    from ui.app_bus import get_app_bus

    page, _dirs, select = two_editions
    select(menu_modes.ENHANCED)
    toasts: list[tuple] = []
    get_app_bus().notify_requested.connect(lambda *args: toasts.append(args))

    page.paths_card._on_nobattleye_toggle_finished(
        ("legacy", True, "C:\\G", False, False)
    )
    page.paths_card._on_nobattleye_toggle_finished(
        ("legacy", True, "C:\\G", True, True)
    )
    page.maintenance_card._on_reset_caches_finished(("legacy", 3, []))

    assert [toast[0] for toast in toasts] == [menu_modes.LEGACY.display_name] * 3
    assert [toast[2] for toast in toasts] == ["error", "success", "success"]
    assert all(toast[4] is None for toast in toasts)
    assert not page.nobattleye_toggle.isChecked()


def test_new_gta_dir_is_checked_while_the_old_check_still_runs(
    qtbot: QtBot,
    settings_page: SettingsPage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow folder, such as a dead network share, must not hide the state of the new one."""
    slow_dir, new_dir = tmp_path / "slow", tmp_path / "new"
    for directory in (slow_dir, new_dir):
        directory.mkdir()
        (directory / "GTA5.exe").touch()

    slow_check_started, answer = threading.Event(), threading.Event()
    slow_check_done = threading.Event()

    def is_nobattleye_enabled(gta_dir: str) -> bool:
        if gta_dir != str(slow_dir):
            return True
        slow_check_started.set()
        answer.wait(5)
        slow_check_done.set()
        return False

    monkeypatch.setattr(
        "ui.pages.settings.paths_card.get_gta_directory",
        lambda _mode: get_config().get_gta_dir(),
    )
    monkeypatch.setattr(
        "ui.pages.settings.paths_card.process_manager.is_nobattleye_enabled",
        is_nobattleye_enabled,
    )
    toggle = settings_page.paths_card.nobattleye_toggle
    try:
        assert settings_page._apply_gta_dir(str(slow_dir))
        qtbot.waitUntil(slow_check_started.is_set, timeout=1500)
        assert not toggle.isChecked()

        assert settings_page._apply_gta_dir(str(new_dir))
        qtbot.waitUntil(toggle.isChecked, timeout=1500)
    finally:
        answer.set()

    qtbot.waitUntil(slow_check_done.is_set, timeout=1500)
    qtbot.wait(50)
    assert toggle.isChecked()


@pytest.fixture
def slow_write(monkeypatch: pytest.MonkeyPatch):
    """Holds the write of commandline.txt like a UAC prompt; `started` and `finish` steer it."""
    write = process_manager.set_nobattleye_enabled
    started, finish = threading.Event(), threading.Event()

    def blocked_write(gta_dir: str, enable: bool) -> bool:
        started.set()
        finish.wait(5)
        return write(gta_dir, enable)

    monkeypatch.setattr(process_manager, "set_nobattleye_enabled", blocked_write)
    yield started, finish
    finish.set()


@pytest.fixture
def two_editions(
    qtbot: QtBot,
    dark_theme,
    worker_manager,
    loc_manager,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """A page whose edition can change, with one folder per edition."""
    dirs = {key: tmp_path / key for key in menu_modes.MODES}
    for directory in dirs.values():
        directory.mkdir()
    monkeypatch.setattr(
        "ui.pages.settings.paths_card.get_gta_directory",
        lambda mode: get_config().get_gta_dir() or str(dirs[mode.key]),
    )
    current = [menu_modes.LEGACY]
    page = SettingsPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: current[0],
    )
    qtbot.addWidget(page)

    def select(mode: menu_modes.MenuMode) -> None:
        current[0] = mode
        page.on_mode_changed(mode)

    return page, dirs, select


def test_switch_shows_the_file_after_an_edition_change_during_the_write(
    qtbot: QtBot, two_editions, slow_write
) -> None:
    page, _dirs, select = two_editions
    started, finish = slow_write
    toggle = page.nobattleye_toggle
    toggle.setChecked(True)
    qtbot.waitUntil(started.is_set, timeout=1500)

    select(menu_modes.ENHANCED)
    qtbot.waitUntil(lambda: not toggle.isChecked(), timeout=1500)
    select(menu_modes.LEGACY)
    qtbot.wait(50)  # the check during the write ends first and is ignored
    finish.set()
    qtbot.waitUntil(toggle.isChecked, timeout=1500)


def test_switch_shows_the_new_folder_after_a_folder_change_during_the_write(
    qtbot: QtBot, two_editions, slow_write, tmp_path: Path
) -> None:
    page, dirs, _select = two_editions
    started, finish = slow_write
    toggle = page.nobattleye_toggle
    toggle.setChecked(True)
    qtbot.waitUntil(started.is_set, timeout=1500)

    other = tmp_path / "other"
    other.mkdir()
    (other / "GTA5.exe").touch()
    assert page._apply_gta_dir(str(other))
    qtbot.wait(50)  # the check during the write ends first and is ignored
    finish.set()
    qtbot.waitUntil(lambda: not toggle.isChecked(), timeout=1500)
    assert (dirs["legacy"] / "commandline.txt").exists()


def test_check_from_during_the_write_does_not_block_the_one_after_it(
    qtbot: QtBot, two_editions, slow_write, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, _dirs, select = two_editions
    started, finish = slow_write
    toggle = page.nobattleye_toggle
    toggle.setChecked(True)
    qtbot.waitUntil(started.is_set, timeout=1500)
    select(menu_modes.ENHANCED)
    qtbot.waitUntil(lambda: not toggle.isChecked(), timeout=1500)

    check_started, answer = threading.Event(), threading.Event()

    def slow_status(_gta_dir: str) -> FslStatus:
        check_started.set()
        answer.wait(5)
        return FslStatus.MISSING

    monkeypatch.setattr("ui.pages.settings.paths_card.get_fsl_status", slow_status)
    try:
        select(menu_modes.LEGACY)
        qtbot.waitUntil(check_started.is_set, timeout=1500)
        finish.set()
        qtbot.waitUntil(
            lambda: not page.paths_card._active_nobattleye_toggles, timeout=1500
        )
    finally:
        answer.set()
    qtbot.waitUntil(toggle.isChecked, timeout=1500)


def test_check_from_before_the_write_does_not_reset_the_switch(
    qtbot: QtBot, two_editions, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, dirs, _select = two_editions
    # A second check is refused as long as the first one of the new page is open.
    qtbot.waitUntil(lambda: bool(page.fsl_status_label.text()), timeout=1500)
    check_started, answer = threading.Event(), threading.Event()

    def slow_status(_gta_dir: str) -> FslStatus:
        check_started.set()
        answer.wait(5)
        return FslStatus.MISSING

    monkeypatch.setattr("ui.pages.settings.paths_card.get_fsl_status", slow_status)
    toggle = page.nobattleye_toggle
    try:
        page.paths_card._update_nobattleye_toggle_state()
        qtbot.waitUntil(check_started.is_set, timeout=1500)
        toggle.setChecked(True)
        qtbot.waitUntil((dirs["legacy"] / "commandline.txt").exists, timeout=1500)
        qtbot.wait(50)
    finally:
        answer.set()
    qtbot.wait(100)
    assert toggle.isChecked()


def test_switch_keeps_the_keyboard_focus_during_the_write(
    qtbot: QtBot, two_editions, slow_write
) -> None:
    page, dirs, _select = two_editions
    started, finish = slow_write
    toggle = page.nobattleye_toggle
    page.show()
    page.activateWindow()
    toggle.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(toggle.hasFocus, timeout=1500)

    qtbot.keyClick(toggle, Qt.Key.Key_Space)
    qtbot.waitUntil(started.is_set, timeout=1500)
    qtbot.keyClick(toggle, Qt.Key.Key_Space)
    assert toggle.isChecked()
    finish.set()
    qtbot.waitUntil(toggle.isInteractive, timeout=1500)
    assert toggle.hasFocus()

    qtbot.keyClick(toggle, Qt.Key.Key_Space)
    qtbot.waitUntil(
        lambda: not (dirs["legacy"] / "commandline.txt").exists(), timeout=1500
    )
