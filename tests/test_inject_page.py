"""Tests for InjectPage launch logic, semantic error handling, and mode-stale guards."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from core import process_manager, release_service
from core.menu_modes import get_mode
from core.models import DownloadTaskResult
from core.worker_manager import WorkerManager
from ui.i18n.localization_manager import LocalizationManager
from ui.main_window import MainWindow
from ui.pages.inject_page import InjectPage
from ui.styles.theme_manager import ThemeManager


def _create_mock_inject_page(qtbot: QtBot) -> InjectPage:
    mock_theme = MagicMock()
    mock_worker = MagicMock()
    mock_loc = MagicMock()
    mock_loc.tr.side_effect = lambda key, default=None: default or key
    mock_mode = MagicMock()
    mock_mode.key = "legacy"
    mock_mode.display_name = "Legacy"
    mock_mode.launch_executables = ("PlayGTAV.exe", "GTA5.exe")

    page = InjectPage(
        theme_manager=mock_theme,
        worker_manager=mock_worker,
        loc_manager=mock_loc,
        get_mode=lambda: mock_mode,
    )
    qtbot.addWidget(page)
    return page


def test_launch_game_logic_raises_semantic_errors_without_worker_tr(
    qtbot: QtBot,
) -> None:
    """Launch worker thread must raise semantic exceptions without calling loc_manager.tr."""
    page = _create_mock_inject_page(qtbot)
    page.loc_manager.tr.reset_mock()

    with pytest.raises(FileNotFoundError) as ctx:
        page._launch_game_logic(
            InjectPage.LAUNCHER_CUSTOM, page.get_mode(), "C:\\nonexistent_dir_12345"
        )
    assert ctx.value.args[0] == "custom_path_invalid"
    page.loc_manager.tr.assert_not_called()

    with (
        patch("core.menu_modes.get_install_dir", return_value=None),
        pytest.raises(FileNotFoundError) as ctx,
    ):
        page._launch_game_logic(InjectPage.LAUNCHER_ROCKSTAR, page.get_mode(), None)
    assert ctx.value.args[0] == "no_rockstar_path"
    page.loc_manager.tr.assert_not_called()


def test_launch_error_message_translates_on_gui_thread(qtbot: QtBot) -> None:
    """_launch_error_message maps semantic launch exceptions to localized strings on GUI thread."""
    page = _create_mock_inject_page(qtbot)

    msg = page._launch_error_message(FileNotFoundError("custom_path_invalid"))
    assert "custom GTA V path" in msg

    msg = page._launch_error_message(FileNotFoundError("no_rockstar_path"))
    assert "Rockstar Games installation path" in msg

    msg = page._launch_error_message(FileNotFoundError("no_exe_found", "D:\\GTA"))
    assert "Executable not found" in msg

    msg = page._launch_error_message(RuntimeError("launch_failed"))
    assert "Error launching game" in msg


def test_inject_logic_semantic_behavior_and_result_tuple(qtbot: QtBot) -> None:
    """_inject_logic raises InjectionError without worker tr() and returns (mode, DLL)."""
    page = _create_mock_inject_page(qtbot)
    page.loc_manager.tr.reset_mock()

    with (
        patch("core.process_manager.is_process_running", return_value=True),
        pytest.raises(process_manager.InjectionError) as ctx,
    ):
        page._inject_logic(1234, "", "legacy")
    assert ctx.value.reason == "dll_missing"
    page.loc_manager.tr.assert_not_called()

    with (
        patch("core.process_manager.is_process_running", return_value=False),
        pytest.raises(process_manager.InjectionError) as ctx,
    ):
        page._inject_logic(1234, "C:\\test.dll", "legacy")
    assert ctx.value.reason == "process_gone"
    page.loc_manager.tr.assert_not_called()

    with (
        patch("core.process_manager.is_process_running", return_value=True),
        patch("core.process_manager.inject_dll", return_value=True),
    ):
        res = page._inject_logic(1234, "C:\\test.dll", "legacy")
        assert res == ("legacy", "C:\\test.dll")
        page.loc_manager.tr.assert_not_called()


def test_on_injection_complete_guards_against_stale_mode(qtbot: QtBot) -> None:
    """on_injection_complete must ignore completion callbacks from a previously active edition."""
    page = _create_mock_inject_page(qtbot)
    page.dll_to_inject = "C:\\test.dll"
    page.gta_pid = 1234
    page._state = InjectPage.STATE_INJECTING

    page.on_injection_complete(("enhanced", "C:\\test.dll"))
    assert page._state == InjectPage.STATE_APP_RUNNING

    with (
        patch.object(page, "_notify"),
        patch("ui.pages.inject_page.get_config") as mock_cfg,
    ):
        mock_cfg.return_value.get.return_value = False
        page.on_injection_complete(("legacy", "C:\\test.dll"))
        assert page._state == InjectPage.STATE_INJECTED


def test_handle_inject_click_starts_async_precheck_and_reverts_when_inject_exclusive_fails(
    qtbot: QtBot,
) -> None:
    """handle_inject_click runs precheck async; failed 'inject' run_exclusive reverts state."""
    page = _create_mock_inject_page(qtbot)
    page._state = InjectPage.STATE_APP_RUNNING
    page.gta_pid = 9999
    page.dll_to_inject = "C:\\test.dll"

    with (
        patch("core.process_manager.is_battleye_running") as mock_be,
        patch("core.process_manager.find_gta_pid") as mock_find,
    ):
        page.worker_manager.run_exclusive.return_value = True
        page.handle_inject_click()

    # Win32 snapshots must NOT run synchronously on the GUI thread
    mock_be.assert_not_called()
    mock_find.assert_not_called()
    assert page.worker_manager.run_exclusive.call_args.args[0] == "inject_precheck"
    assert page._inject_precheck_active is True
    assert page.inject_button.isEnabled() is False

    # Now simulate precheck finishing while 'inject' exclusivity fails
    page.worker_manager.run_exclusive.return_value = False
    with patch.object(page, "_notify") as mock_notify:
        page._on_inject_precheck_finished(("legacy", page._scan_serial, False, 9999))

    assert page._inject_precheck_active is False
    assert page._state == InjectPage.STATE_APP_RUNNING
    assert page.worker_manager.run_exclusive.call_args.args[0] == "inject"
    assert page.worker_manager.run_exclusive.call_args.args[2] == 9999
    mock_notify.assert_called_once()


def test_on_task_error_discards_stale_mode_error(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """Errors originating from a previous mode do not overwrite active mode UI state."""
    page = InjectPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: get_mode("legacy"),
    )
    qtbot.addWidget(page)
    page._set_state(page.STATE_APP_RUNNING)

    stale_err = process_manager.InjectionError("bad_architecture")
    stale_err.mode_key = "enhanced"

    with patch.object(page, "_notify") as mock_notify:
        page.on_task_error(stale_err)
        mock_notify.assert_not_called()
        assert page._state == page.STATE_APP_RUNNING


def test_stale_mode_error_does_not_leave_injection_locked(qtbot: QtBot) -> None:
    """A stale error must still release STATE_INJECTING and the edition switch."""
    page = _create_mock_inject_page(qtbot)
    page.gta_pid = 1234
    page._set_state(InjectPage.STATE_INJECTING)
    states: list[bool] = []
    page.injection_active_changed.connect(states.append)

    stale_err = process_manager.InjectionError("process_gone")
    stale_err.mode_key = "enhanced"
    with patch.object(page, "_notify") as mock_notify:
        page.on_task_error(stale_err)

    assert page._state == InjectPage.STATE_APP_RUNNING
    assert states == [False]
    mock_notify.assert_not_called()


def test_on_task_error_processes_matching_mode_error(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """Errors matching current mode are reported to the user."""
    page = InjectPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: get_mode("legacy"),
    )
    qtbot.addWidget(page)
    page._set_state(page.STATE_APP_RUNNING)

    active_err = process_manager.InjectionError("process_gone")
    active_err.mode_key = "legacy"

    with patch.object(page, "_notify") as mock_notify:
        page.on_task_error(active_err)
        mock_notify.assert_called_once()


def test_failed_launch_of_the_other_edition_is_reported(qtbot: QtBot) -> None:
    from core.models import ContextualError

    page = _create_mock_inject_page(qtbot)
    error = ContextualError(RuntimeError("launch_failed"), mode_key="enhanced")
    with patch.object(page, "_notify") as mock_notify:
        page.on_task_error(error)
    title, message = mock_notify.call_args.args
    assert title == get_mode("enhanced").display_name
    assert "Error launching game" in message
    assert "action_text" not in mock_notify.call_args.kwargs


def test_process_check_detects_already_injected_dll_and_grays_out_button(
    qtbot: QtBot,
) -> None:
    """When a process scan confirms the DLL is already in memory, button must be disabled."""
    page = _create_mock_inject_page(qtbot)
    page.dll_to_inject = "C:\\path\\to\\YimMenu.dll"
    page._update_ui_for_state()

    # Simulate scan result with is_injected=True
    page.update_inject_button_status(("legacy", 1234, True, page._scan_serial))

    assert page._state == InjectPage.STATE_INJECTED
    assert page.gta_pid == 1234
    assert page.inject_button.isEnabled() is False


def test_process_check_re_enables_button_when_dll_not_injected_in_new_process(
    qtbot: QtBot,
) -> None:
    """When a new game process runs without the DLL, STATE_INJECTED resets to APP_RUNNING."""
    page = _create_mock_inject_page(qtbot)
    page.dll_to_inject = "C:\\path\\to\\YimMenu.dll"
    page._set_state(InjectPage.STATE_INJECTED)
    assert page.inject_button.isEnabled() is False

    # Simulate scan result with is_injected=False on new PID
    page.update_inject_button_status(("legacy", 5678, False, page._scan_serial))

    assert page._state == InjectPage.STATE_APP_RUNNING
    assert page.gta_pid == 5678
    assert page.inject_button.isEnabled() is True


def test_process_check_keeps_injected_state_when_verification_is_unavailable(
    qtbot: QtBot,
) -> None:
    """None means 'could not verify', not 'DLL absent': STATE_INJECTED must survive."""
    page = _create_mock_inject_page(qtbot)
    page.dll_to_inject = "C:\\path\\to\\YimMenu.dll"
    page.gta_pid = 1234
    page._set_state(InjectPage.STATE_INJECTED)

    page.update_inject_button_status(("legacy", 1234, None, page._scan_serial))

    assert page._state == InjectPage.STATE_INJECTED
    assert page.inject_button.isEnabled() is False


def test_process_check_ignores_scan_started_before_injection(qtbot: QtBot) -> None:
    """A scan from an older generation must not override a completed injection."""
    page = _create_mock_inject_page(qtbot)
    page.gta_pid = 1234
    page._set_state(InjectPage.STATE_INJECTED)
    page._scan_serial = 8

    page.update_inject_button_status(("legacy", 5678, False, 7))

    assert page._state == InjectPage.STATE_INJECTED
    assert page.gta_pid == 1234


def test_process_check_keeps_injected_state_on_same_pid_absent_report(
    qtbot: QtBot,
) -> None:
    """A transient enumeration miss in the same process must not re-enable Inject."""
    page = _create_mock_inject_page(qtbot)
    page.gta_pid = 1234
    page._set_state(InjectPage.STATE_INJECTED)

    page.update_inject_button_status(("legacy", 1234, False, page._scan_serial))

    assert page._state == InjectPage.STATE_INJECTED


def test_process_check_does_not_pin_injected_state_for_another_dll(
    qtbot: QtBot,
) -> None:
    """A same-PID miss must only be tolerated for the DLL that was injected."""
    page = _create_mock_inject_page(qtbot)
    page.gta_pid = 1234
    page.dll_to_inject = "C:\\custom\\Mine.dll"
    page._injected_dll_name = "YimMenu.dll"
    page._set_state(InjectPage.STATE_INJECTED)

    page.update_inject_button_status(("legacy", 1234, False, page._scan_serial))

    assert page._state == InjectPage.STATE_APP_RUNNING


def test_dll_picker_is_disabled_while_injecting(qtbot: QtBot) -> None:
    """The DLL selection must not change while an injection is in flight."""
    page = _create_mock_inject_page(qtbot)

    page._set_state(InjectPage.STATE_INJECTING)
    assert page.dll_select.isEnabled() is False
    assert page.launcher_select.isEnabled() is False

    page._set_state(InjectPage.STATE_APP_RUNNING)
    assert page.dll_select.isEnabled() is True
    assert page.launcher_select.isEnabled() is True


def test_on_injection_complete_rejects_changed_dll_selection(qtbot: QtBot) -> None:
    """A completed injection must not mark a different selected DLL as injected."""
    page = _create_mock_inject_page(qtbot)
    page.gta_pid = 1234
    page.dll_to_inject = "C:\\custom\\Mine.dll"
    page._set_state(InjectPage.STATE_INJECTING)

    with patch.object(page, "_notify") as mock_notify:
        page.on_injection_complete(("legacy", "C:\\path\\to\\YimMenu.dll"))

    assert page._state == InjectPage.STATE_APP_RUNNING
    mock_notify.assert_not_called()


def test_dll_change_during_injection_cannot_pin_injected_state(qtbot: QtBot) -> None:
    """Changing the selection mid-injection must not leave Inject disabled forever."""
    from PySide6.QtCore import QSignalBlocker

    page = _create_mock_inject_page(qtbot)
    old_dll = "C:\\path\\to\\YimMenu.dll"
    new_dll = "C:\\custom\\Mine.dll"
    page.dll_to_inject = old_dll
    page.gta_pid = 1234
    page._set_state(InjectPage.STATE_INJECTING)

    page._dll_paths = {"YimMenu": old_dll, "Mine": new_dll}
    page._custom_dll_name = "Mine"
    with QSignalBlocker(page.dll_select):
        page.dll_select.addItems(["YimMenu", "Mine"])
        page.dll_select.setCurrentIndex(1)
    with patch("ui.pages.inject_page.get_config") as mock_cfg:
        mock_cfg.return_value.set.return_value = True
        page._on_dll_selection_changed(1)
    assert page.dll_to_inject == new_dll

    with patch.object(page, "_notify"):
        page.on_injection_complete(("legacy", old_dll))
    assert page._state == InjectPage.STATE_APP_RUNNING

    page.update_inject_button_status(("legacy", 1234, False, page._scan_serial))
    assert page._state == InjectPage.STATE_APP_RUNNING


def test_refused_reclick_cannot_corrupt_inflight_injection_result(
    qtbot: QtBot,
) -> None:
    """A refused second click must not erase the running task's DLL identity."""
    page = _create_mock_inject_page(qtbot)
    old_dll = "C:\\path\\to\\YimMenu.dll"
    new_dll = "C:\\custom\\Mine.dll"
    page.gta_pid = 1234
    page.dll_to_inject = old_dll
    page._state = InjectPage.STATE_APP_RUNNING
    page._inject_precheck_active = True
    page.worker_manager.run_exclusive.return_value = False

    with patch.object(page, "_notify") as mock_notify:
        page._on_inject_precheck_finished(("legacy", page._scan_serial, False, 1234))

    assert page._state == InjectPage.STATE_APP_RUNNING
    mock_notify.assert_called_once()

    page.dll_to_inject = new_dll
    with patch.object(page, "_notify") as mock_notify:
        page.on_injection_complete(("legacy", old_dll))

    assert page._state == InjectPage.STATE_APP_RUNNING
    mock_notify.assert_not_called()


def test_injection_active_signal_tracks_state(qtbot: QtBot) -> None:
    """MainWindow needs a reliable signal to lock the edition switch."""
    page = _create_mock_inject_page(qtbot)
    states: list[bool] = []
    page.injection_active_changed.connect(states.append)

    page._set_state(InjectPage.STATE_INJECTING)
    page._set_state(InjectPage.STATE_INJECTED)
    page._set_state(InjectPage.STATE_APP_RUNNING)

    assert states == [True, False]


def test_finished_download_fills_an_empty_dll_selection_only(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The page may be open while the download ends; a chosen DLL must stay chosen."""
    monkeypatch.setattr("ui.pages.inject_page.YMU_DLL_DIR", str(tmp_path))
    window = MainWindow(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        auto_check=False,
    )
    qtbot.addWidget(window)
    page = window.inject_page
    page._update_dll_selector()
    assert page.inject_button.text() == "No DLL found"

    mode = window.current_mode
    dll = tmp_path / mode.dll_name
    dll.touch()
    done = DownloadTaskResult(mode.key, success=True, is_verified=True)
    window.download_page._handle_download_result(done)
    assert page.dll_to_inject == str(dll)
    assert page.inject_button.text() == f"Inject {dll.stem}"

    page.dll_to_inject = "C:\\Mine.dll"
    window.download_page._handle_download_result(done)
    assert page.dll_to_inject == "C:\\Mine.dll"


def test_main_window_locks_edition_switch_during_injection(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """The sidebar edition switch must be inert while an injection is running."""
    window = MainWindow(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        auto_check=False,
    )
    qtbot.addWidget(window)
    original_mode = window.current_mode.key

    window.inject_page._set_state(InjectPage.STATE_INJECTING)
    assert window.mode_toggle.isEnabled() is False
    window.mode_toggle.setChecked(original_mode != "enhanced")
    assert window.current_mode.key == original_mode

    window.inject_page._set_state(InjectPage.STATE_APP_RUNNING)
    assert window.mode_toggle.isEnabled() is True


def test_battleye_cancel_does_not_restart_timer_on_hidden_page(qtbot: QtBot) -> None:
    """Navigating to Risks from the dialog must not revive the hidden page's timer."""
    page = _create_mock_inject_page(qtbot)
    page._state = InjectPage.STATE_APP_RUNNING
    page.gta_pid = 1234
    page.dll_to_inject = "C:\\test.dll"
    page._inject_precheck_active = True

    with patch.object(page, "_confirm_battleye_override", return_value=False):
        page._on_inject_precheck_finished(("legacy", page._scan_serial, True, None))

    assert page.process_checker_timer.isActive() is False
    assert page._inject_precheck_active is False


def test_run_process_check_probes_only_the_selected_dll(qtbot: QtBot) -> None:
    """A selected custom DLL must not inherit the edition DLL's injected status."""
    page = _create_mock_inject_page(qtbot)
    page.dll_to_inject = "C:\\custom\\MyMenu.dll"

    page._run_process_check()

    assert page.worker_manager.run_exclusive.call_args.args[4] == ("MyMenu.dll",)


def test_handle_inject_click_uses_pid_resolved_after_dialog(qtbot: QtBot) -> None:
    """The cached PID must be replaced by a fresh async lookup after BattlEye confirmation."""
    page = _create_mock_inject_page(qtbot)
    page._state = InjectPage.STATE_APP_RUNNING
    page.gta_pid = 1111
    page.dll_to_inject = "C:\\test.dll"
    page._inject_precheck_active = True
    page.worker_manager.run_exclusive.return_value = True

    with patch.object(page, "_confirm_battleye_override", return_value=True):
        page._on_inject_precheck_finished(("legacy", page._scan_serial, True, None))

    assert page.worker_manager.run_exclusive.call_args.args[0] == "inject_pid_resolve"

    page.worker_manager.run_exclusive.return_value = False
    page._on_inject_pid_resolved(("legacy", page._scan_serial, 2222))

    assert page.gta_pid == 2222
    assert page.worker_manager.run_exclusive.call_args.args[0] == "inject"
    assert page.worker_manager.run_exclusive.call_args.args[2] == 2222


def test_scan_process_for_mode_verifies_candidate_dlls(qtbot: QtBot) -> None:
    """_scan_process_for_mode checks candidate DLLs using non-blocking timeout."""
    page = _create_mock_inject_page(qtbot)

    with (
        patch("core.process_manager.find_gta_pid", return_value=1234),
        patch(
            "core.process_manager.is_dll_loaded_in_process", return_value=True
        ) as mock_loaded,
    ):
        mode_key, pid, is_injected, scan_serial = page._scan_process_for_mode(
            "legacy", ("GTA5.exe",), ("YimMenu.dll",), 7
        )
        assert mode_key == "legacy"
        assert pid == 1234
        assert is_injected is True
        assert scan_serial == 7
        mock_loaded.assert_called_once_with(1234, "YimMenu.dll", timeout=0.0)


def test_scan_process_for_mode_preserves_unverifiable_status(qtbot: QtBot) -> None:
    """is_dll_loaded_in_process returning None must stay None in the scan result."""
    page = _create_mock_inject_page(qtbot)

    with (
        patch("core.process_manager.find_gta_pid", return_value=1234),
        patch("core.process_manager.is_dll_loaded_in_process", return_value=None),
    ):
        _, _, is_injected, _ = page._scan_process_for_mode(
            "legacy", ("GTA5.exe",), ("YimMenu.dll",), 3
        )

    assert is_injected is None


def test_process_checker_timer_configured_for_responsive_scanning(
    qtbot: QtBot,
) -> None:
    """Timer interval must be 1000ms for fast process and injection detection."""
    page = _create_mock_inject_page(qtbot)
    assert page.process_checker_timer.interval() == 1000


def test_handle_start_gta_click_checks_pid_asynchronously(qtbot: QtBot) -> None:
    """handle_start_gta_click must dispatch PID check + game launch through WorkerManager."""
    page = _create_mock_inject_page(qtbot)
    page.launcher_select.setCurrentIndex(1)
    page._set_state(InjectPage.STATE_IDLE)
    page.worker_manager.run_exclusive.return_value = True

    with patch("core.process_manager.find_gta_pid") as mock_find:
        page.handle_start_gta_click()

    mock_find.assert_not_called()
    assert page._state == InjectPage.STATE_LAUNCHING
    assert page.worker_manager.run_exclusive.call_args.args[0] == "launch_gta_legacy"

    with patch("core.process_manager.find_gta_pid", return_value=4444):
        outcome = page._prepare_and_launch_game_logic(
            InjectPage.LAUNCHER_STEAM, page.get_mode(), None
        )
    assert outcome == ("already_running", "legacy", 4444)

    with patch.object(page, "_notify") as mock_notify:
        page.on_launch_attempt_finished(outcome)
    assert page._state == InjectPage.STATE_APP_RUNNING
    assert page.gta_pid == 4444
    mock_notify.assert_called_once()


def test_injected_state_ends_when_pid_no_longer_belongs_to_the_game(
    qtbot: QtBot,
) -> None:
    """A living PID is not enough: Windows can give it to another program."""
    page = _create_mock_inject_page(qtbot)
    page.gta_pid = 7777
    page.dll_to_inject = "C:\\YimMenu.dll"
    page._set_state(InjectPage.STATE_INJECTED)
    page._injected_dll_name = "YimMenu.dll"

    def run_now(_key, target, *args, context, on_finished, on_error, **kwargs):
        on_finished(target(*args, **kwargs))

    page.worker_manager.run_exclusive.side_effect = run_now
    with (
        patch("core.process_manager.pid_exists", return_value=True),
        patch("core.process_manager.find_gta_pid", return_value=None),
    ):
        page._run_process_check()

    assert page._state == InjectPage.STATE_IDLE


def test_repeated_misses_release_injected_state(qtbot: QtBot) -> None:
    """A menu that unloaded itself can be injected again; single misses do not count."""
    page = _create_mock_inject_page(qtbot)
    page.gta_pid = 1234
    page.dll_to_inject = "C:\\YimMenu.dll"
    page._set_state(InjectPage.STATE_INJECTED)

    def scan(is_injected: bool | None) -> str:
        page.update_inject_button_status(
            ("legacy", 1234, is_injected, page._scan_serial)
        )
        return page._state

    for is_injected in (False, False, True, False, None, False):
        assert scan(is_injected) == InjectPage.STATE_INJECTED
    assert scan(False) == InjectPage.STATE_APP_RUNNING
    assert page.inject_button.isEnabled() is True


def test_unreadable_new_process_does_not_inherit_injected_state(qtbot: QtBot) -> None:
    """INJECTED belongs to one process; a new PID starts over even without a module list."""
    page = _create_mock_inject_page(qtbot)
    page.gta_pid = 1234
    page._set_state(InjectPage.STATE_INJECTED)

    page.update_inject_button_status(("legacy", 5678, None, page._scan_serial))

    assert page._state == InjectPage.STATE_APP_RUNNING
    assert page.gta_pid == 5678


def test_auto_close_is_skipped_when_the_game_is_gone(qtbot: QtBot) -> None:
    """YMU stays open for another attempt when the game ended after the injection."""
    page = _create_mock_inject_page(qtbot)
    page.app_bus = MagicMock()

    page._set_state(InjectPage.STATE_IDLE)
    page._auto_close_app()
    page.app_bus.request_close.assert_not_called()

    page._set_state(InjectPage.STATE_INJECTED)
    page._auto_close_app()
    page.app_bus.request_close.assert_called_once_with()


def test_on_task_error_detects_access_denied_by_winerror_locale_independently(
    qtbot: QtBot,
) -> None:
    """Permission handling checks OSError.winerror == ERROR_ACCESS_DENIED regardless of OS language."""
    from core.win32.api import ERROR_ACCESS_DENIED

    page = _create_mock_inject_page(qtbot)
    page._set_state(InjectPage.STATE_APP_RUNNING)
    german_err = OSError("Zugriff verweigert")
    german_err.winerror = ERROR_ACCESS_DENIED

    with (
        patch("core.process_manager.is_admin", return_value=False),
        patch.object(page, "_notify") as mock_notify,
    ):
        page.on_task_error(german_err)

    mock_notify.assert_called_once()
    assert "Restart as Admin" in str(mock_notify.call_args.kwargs.get("action_text"))


def test_access_denied_with_battleye_running_offers_no_admin_restart(
    qtbot: QtBot,
) -> None:
    """A restart as administrator does not help while BattlEye runs (issue #17)."""
    page = _create_mock_inject_page(qtbot)
    denied = PermissionError("VirtualAllocEx failed [5]")

    def refused_injection(battleye: bool) -> dict:
        page.gta_pid = 4444
        page._set_state(InjectPage.STATE_APP_RUNNING)
        with (
            patch.object(page, "_confirm_battleye_override", return_value=True),
            patch("core.process_manager.is_admin", return_value=False),
            patch.object(page, "_notify") as mock_notify,
        ):
            page._on_inject_precheck_finished(
                ("legacy", page._scan_serial, battleye, None if battleye else 4444)
            )
            page.on_task_error(denied)
        mock_notify.assert_called_once()
        return mock_notify.call_args.kwargs

    targets: list[str] = []
    page.app_bus.navigate_requested.connect(targets.append)

    with_battleye = refused_injection(battleye=True)
    assert with_battleye["action_text"] == "How to disable"
    with_battleye["action_callback"]()
    assert targets == ["battleye"]

    assert refused_injection(battleye=False)["action_text"] == "Restart as Admin"


def test_selector_rollback_when_config_save_fails(qtbot: QtBot) -> None:
    """Launcher and DLL selectors revert cleanly when config.set returns False."""
    page = _create_mock_inject_page(qtbot)
    page._last_launcher_key = ""

    with patch("ui.pages.inject_page.get_config") as mock_cfg:
        mock_cfg.return_value.set.return_value = False
        page.launcher_select.setCurrentIndex(1)
    assert page.launcher_select.currentIndex() == 0

    page._dll_paths = {"YimMenu": "C:\\YimMenu.dll", "Mine": "C:\\Mine.dll"}
    page._custom_dll_name = "Mine"
    page._edition_dll_name = "YimMenu"
    page.dll_to_inject = "C:\\YimMenu.dll"
    page.dll_select.addItems(["YimMenu", "Mine"])
    page.dll_select.setCurrentIndex(0)

    with patch("ui.pages.inject_page.get_config") as mock_cfg:
        mock_cfg.return_value.set.return_value = False
        page.dll_select.setCurrentIndex(1)
    assert page.dll_to_inject == "C:\\YimMenu.dll"
    assert page.dll_select.currentText() == "YimMenu"


def test_risk_page_uses_open_external_url_and_plaintext_labels(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    loc_manager: LocalizationManager,
    monkeypatch,
) -> None:
    """RiskPage sets PlainText on its labels and opens links via open_external_url."""
    from PySide6.QtCore import Qt

    from ui.pages.risk_page import RiskPage

    page = RiskPage(theme_manager=dark_theme, loc_manager=loc_manager)
    qtbot.addWidget(page)

    assert page.title_label.textFormat() == Qt.TextFormat.PlainText
    assert page.info_label.textFormat() == Qt.TextFormat.PlainText

    opened: list[str] = []
    monkeypatch.setattr(
        "ui.pages.risk_page.open_external_url",
        lambda u: opened.append(u) or True,
    )
    page.yim_official_repo_button.click()
    assert opened == ["https://github.com/YimMenu/YimMenu"]


def test_changed_dll_asks_before_injecting_exactly_the_confirmed_file(
    qtbot: QtBot,
) -> None:
    """A changed DLL opens the dialog; only 'Inject anyway' retries, bound to the seen hash."""
    page = _create_mock_inject_page(qtbot)
    page.gta_pid = 1234
    page.dll_to_inject = "C:\\YimMenu.dll"
    error = process_manager.InjectionError("dll_changed", "ab" * 32, mode_key="legacy")

    def click(label: str):
        def run(box: QMessageBox) -> int:
            assert box.defaultButton().text() == "Cancel"
            next(b for b in box.buttons() if b.text() == label).click()
            return 0

        return patch.object(QMessageBox, "exec", run)

    for label in ("Cancel", "Re-download DLL"):
        page._state = InjectPage.STATE_INJECTING
        page.worker_manager.run_exclusive.reset_mock()
        with click(label), patch.object(page, "_navigate_to_download") as navigate:
            page.on_task_error(error)
        page.worker_manager.run_exclusive.assert_not_called()
        assert navigate.called == (label == "Re-download DLL")
        assert page._state == InjectPage.STATE_APP_RUNNING

    page.worker_manager.run_exclusive.return_value = True
    with click("Inject anyway"):
        page.on_task_error(error)
    args = page.worker_manager.run_exclusive.call_args.args
    assert args[0] == "inject"
    assert args[2:] == (1234, "C:\\YimMenu.dll", "legacy", "ab" * 32)
    assert page._state == InjectPage.STATE_INJECTING


def test_inject_logic_never_injects_a_changed_dll(
    qtbot: QtBot, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hash check runs before the injector is called."""
    page = _create_mock_inject_page(qtbot)
    monkeypatch.setattr("core.dll_integrity.YMU_DLL_DIR", str(tmp_path))
    dll = tmp_path / "YimMenu.dll"
    dll.write_bytes(b"MZ altered")
    release_service.remember_dll_hash("YimMenu.dll", "0" * 64)
    with (
        patch("core.process_manager.is_process_running", return_value=True),
        patch("core.process_manager.inject_dll", return_value=True) as inject,
    ):
        with pytest.raises(process_manager.InjectionError) as ctx:
            page._inject_logic(1234, str(dll), "legacy")
        assert ctx.value.reason == "dll_changed"
        inject.assert_not_called()

        page._inject_logic(1234, str(dll), "legacy", ctx.value.detail)
        inject.assert_called_once()
