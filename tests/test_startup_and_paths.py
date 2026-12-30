"""Tests for application startup invariants, compilation detection, and runtime directory cleanup."""

import builtins
import logging
import os
import sys
from collections.abc import Generator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core import paths, process_manager, release_service
from core.paths import WINDOW_TITLE
from ui.utils import _strip_nuitka_env, restart_as_admin


def test_main_import_has_no_side_effects() -> None:
    """Importing main must not execute single-instance checks, mutate sys.argv, or exit."""
    with patch("sys.exit") as mock_exit:
        import main

        mock_exit.assert_not_called()
        assert callable(main.main)
        assert callable(main._acquire_single_instance)


def test_main_does_not_use_bare_assert_for_font() -> None:
    """src/main.py uses logger.warning instead of bare assert for Rubik font check."""
    main_path = Path(__file__).resolve().parent.parent / "src" / "main.py"
    source = main_path.read_text(encoding="utf-8")
    assert 'assert "Rubik" in QFontDatabase.families()' not in source


def test_window_title_is_centralized_constant() -> None:
    """WINDOW_TITLE constant must match between paths and UI."""
    assert WINDOW_TITLE == "YimMenuUpdater | NV3"


def test_is_compiled_detection(tmp_path: Path) -> None:
    """is_compiled relies strictly on __compiled__ and sys.frozen, never on sys.argv[0].endswith('.exe')."""
    # 1. Dev python environment
    with (
        patch.object(sys, "argv", [str(tmp_path / "main.py")]),
        patch("sys.frozen", False, create=True),
    ):
        assert paths.is_compiled() is False

    # 2. Frozen via PyInstaller
    with (
        patch.object(sys, "argv", [str(tmp_path / "main.py")]),
        patch("sys.frozen", True, create=True),
    ):
        assert paths.is_compiled() is True

    # 3. Unfrozen .exe in argv (e.g. arbitrary dev/test runner or unfrozen exe wrapper) must NOT be treated as compiled
    with (
        patch.object(sys, "argv", [str(tmp_path / "YMU.exe")]),
        patch("sys.frozen", False, create=True),
    ):
        assert paths.is_compiled() is False

    # 4. Nuitka simulated via builtins.__compiled__
    with (
        patch.object(sys, "argv", [str(tmp_path / "main.py")]),
        patch("sys.frozen", False, create=True),
        patch.object(builtins, "__compiled__", True, create=True),
    ):
        assert paths.is_compiled() is True


def test_is_compiled_excludes_python_and_pytest_executables() -> None:
    """is_compiled() returns False for python.exe, pytest.exe, and arbitrary .exe runners when not frozen/compiled."""
    for exe_name in (
        "C:\\Python312\\python.exe",
        "C:\\venv\\Scripts\\pytest.exe",
        "C:\\tools\\tox.exe",
        "C:\\tools\\custom_runner.exe",
    ):
        with (
            patch.object(sys, "argv", [exe_name]),
            patch("sys.frozen", False, create=True),
        ):
            assert paths.is_compiled() is False


def test_legacy_cleanup_skips_unfrozen(tmp_path: Path) -> None:
    """Legacy cleanup must be a no-op in dev mode (when not compiled)."""
    import main as main_module

    old_ymu_dir = tmp_path / "ymu"
    old_ymu_dir.mkdir()
    victim_file = old_ymu_dir / "victim.txt"
    victim_file.write_text("important project", encoding="utf-8")

    with (
        patch("sys.frozen", False, create=True),
        patch("sys.argv", [str(tmp_path / "main.py")]),
    ):
        main_module.cleanup_legacy_ymu_dir()

    assert victim_file.is_file()


def test_legacy_cleanup_leaves_unmarked_folder_untouched(tmp_path: Path) -> None:
    """In frozen mode, a folder named ymu without .ymu-marker belongs to the user."""
    import main as main_module

    old_ymu_dir = tmp_path / "ymu"
    old_ymu_dir.mkdir()
    victim_file = old_ymu_dir / "victim.txt"
    victim_file.write_text("important project", encoding="utf-8")

    fake_exe = str(tmp_path / "YMU.exe")
    with patch("sys.frozen", True, create=True), patch("sys.argv", [fake_exe]):
        main_module.cleanup_legacy_ymu_dir()

    assert victim_file.is_file()
    assert os.listdir(tmp_path) == ["ymu"]


def test_cleanup_legacy_ymu_dir_runs_under_nuitka_compiled(tmp_path: Path) -> None:
    """Simulated Nuitka build (__compiled__ present, sys.frozen=False) runs legacy cleanup."""
    import main as main_module

    old_ymu_dir = tmp_path / "ymu"
    old_ymu_dir.mkdir()
    (old_ymu_dir / ".ymu-marker").touch()

    with (
        patch.object(sys, "argv", [str(tmp_path / "main.py")]),
        patch("sys.frozen", False, create=True),
        patch.object(builtins, "__compiled__", True, create=True),
    ):
        main_module.cleanup_legacy_ymu_dir()

    assert os.listdir(tmp_path) == []


def test_cleanup_old_runtime_dirs_preserves_active_version(tmp_path: Path) -> None:
    """cleanup_old_runtime_dirs purges old version folders while strictly protecting current version."""
    base_dir = tmp_path / "YMU" / "YMU"
    base_dir.mkdir(parents=True)

    active_ver = paths.LOCAL_VERSION.lstrip("v")
    active_dir = base_dir / active_ver
    old_dir = base_dir / "0.9.0"
    unrelated_dir = base_dir / "custom_user_folder"

    active_dir.mkdir()
    old_dir.mkdir()
    unrelated_dir.mkdir()

    with patch.object(paths, "YMU_LOCAL_DIR", str(tmp_path / "YMU")):
        paths.cleanup_old_runtime_dirs()

    assert active_dir.exists(), "Active version dir must be preserved"
    assert not old_dir.exists(), "Old version dir must be removed"
    assert unrelated_dir.exists(), "Non-version dir must be untouched"
    assert base_dir.exists(), "Parent runtime dir must not be deleted"


def _make_junction(link: Path, target: Path) -> None:
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


def test_cleanup_old_runtime_dirs_ignores_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A redirected cache folder must not delete version folders elsewhere."""
    foreign = tmp_path / "foreign"
    (foreign / "8.0.1").mkdir(parents=True)
    local_dir = tmp_path / "YMU"
    local_dir.mkdir()
    _make_junction(local_dir / "YMU", foreign)
    monkeypatch.setattr(paths, "YMU_LOCAL_DIR", str(local_dir))

    paths.cleanup_old_runtime_dirs()

    assert (foreign / "8.0.1").is_dir()


@pytest.mark.parametrize("redirected", ["source", "target", None])
def test_migrate_legacy_dll_dir_ignores_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, redirected: str | None
) -> None:
    """Legacy DLLs move only between real folders, never through a junction."""
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    source = tmp_path / "Roaming" / "YMU" / "dll"
    target = tmp_path / "Local" / "YMU" / "dll"
    for name, folder in (("source", source), ("target", target)):
        folder.parent.mkdir(parents=True)
        if name == redirected:
            _make_junction(folder, foreign)
        else:
            folder.mkdir()
    (source / "YimMenu.dll").write_bytes(b"MZ")
    monkeypatch.setattr(paths, "YMU_APPDATA_DIR", str(source.parent))
    monkeypatch.setattr(paths, "YMU_LOCAL_DIR", str(target.parent))
    monkeypatch.setattr(paths, "YMU_DLL_DIR", str(target))

    paths.migrate_legacy_dll_dir()

    moved = redirected is None
    assert source.is_dir() is not moved
    assert (target / "YimMenu.dll").is_file() is moved


def test_strip_loader_env_keeps_only_scaling_in_release_builds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM_PLUGIN_PATH", "C:\\Planted")
    monkeypatch.setenv("QT_PLUGIN_PATH", "C:\\Planted")
    monkeypatch.setenv("QML2_IMPORT_PATH", "C:\\Planted")
    monkeypatch.setenv("OPENSSL_CONF", "C:\\Planted\\openssl.cnf")
    monkeypatch.setenv("OPENSSL_MODULES", "C:\\Planted")
    monkeypatch.setenv("QT_SCALE_FACTOR", "1.5")

    paths.strip_loader_env()
    assert os.environ["QT_PLUGIN_PATH"] == "C:\\Planted"

    with (
        patch.dict(os.environ),
        patch.object(paths, "is_compiled", return_value=True),
    ):
        paths.strip_loader_env()
        left = {k for k in os.environ if k.startswith(("QT_", "QML", "OPENSSL_"))}
    assert left == {"QT_SCALE_FACTOR"}


def test_release_builds_ignore_path_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YMU_LOCAL_DIR", "C:\\Planted")
    assert paths._dev_override("YMU_LOCAL_DIR") == "C:\\Planted"
    with patch.object(paths, "is_compiled", return_value=True):
        assert paths._dev_override("YMU_LOCAL_DIR") is None


def test_dead_symbols_removed() -> None:
    """Verified removal of dead code inventory items from paths, release_service, and process_manager."""
    assert not hasattr(paths, "_migrate_legacy_dll_dir")
    assert not hasattr(release_service, "download_and_verify_dll")
    assert not hasattr(process_manager, "IMAGE_FILE_MACHINE_I386")


def test_strip_nuitka_env_returns_removed_mapping() -> None:
    """_strip_nuitka_env returns removed NUITKA_* key-value pairs and strips them from os.environ."""
    test_key = "NUITKA_ONEFILE_TEST_VAR"
    os.environ[test_key] = "test_val_123"
    try:
        custom_dict = {"NUITKA_CUSTOM": "abc", "OTHER_VAR": "keep"}
        removed = _strip_nuitka_env(custom_dict)
        assert test_key in removed
        assert removed[test_key] == "test_val_123"
        assert removed.get("NUITKA_CUSTOM") == "abc"
        assert test_key not in os.environ
        assert "NUITKA_CUSTOM" not in custom_dict
        assert custom_dict["OTHER_VAR"] == "keep"
    finally:
        os.environ.pop(test_key, None)


def test_restart_as_admin_restores_env_on_failure() -> None:
    """When ShellExecuteW returns <= 32 (e.g. UAC cancellation code 5), NUITKA env vars are restored."""
    test_key = "NUITKA_ONEFILE_PARENT"
    os.environ[test_key] = "99999"
    try:
        mock_shell32 = MagicMock()
        mock_shell32.ShellExecuteW.return_value = (
            5  # SE_ERR_ACCESSDENIED / user cancelled UAC
        )

        with (
            patch("core.win32.api.shell32", mock_shell32),
            patch("ctypes.windll.shell32", mock_shell32),
            patch("ui.utils.IS_WINDOWS", True),
        ):
            restart_as_admin()

        mock_shell32.ShellExecuteW.assert_called_once()
        assert os.environ.get(test_key) == "99999", (
            "NUITKA_ONEFILE_PARENT must be restored in os.environ"
        )
    finally:
        os.environ.pop(test_key, None)


def test_cleanup_old_runtime_dirs_preserves_four_part_version_and_exe_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """cleanup_old_runtime_dirs preserves 4-part Nuitka version dirs and the active executable dir."""
    base_dir = tmp_path / "YMU" / "YMU"
    base_dir.mkdir(parents=True)

    active_ver = paths.LOCAL_VERSION.lstrip("v")
    four_part_dir = base_dir / f"{active_ver}.0"
    running_old_dir = base_dir / "1.1.0"
    stale_dir = base_dir / "1.0.9"
    four_part_dir.mkdir()
    running_old_dir.mkdir()
    stale_dir.mkdir()
    active_exe = running_old_dir / "YMU.exe"
    active_exe.write_bytes(b"")

    monkeypatch.setattr(paths, "YMU_LOCAL_DIR", str(tmp_path / "YMU"))
    monkeypatch.setattr(paths.sys, "executable", str(active_exe))

    paths.cleanup_old_runtime_dirs()

    assert four_part_dir.exists()
    assert running_old_dir.exists()
    assert not stale_dir.exists()


def test_is_compiled_rejects_dev_runners(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dev/tooling .exe entrypoints must not spoof compiled mode."""
    import builtins

    if hasattr(builtins, "__compiled__"):
        pytest.skip("Running under Nuitka compiled build")
    monkeypatch.setattr(paths.sys, "frozen", False, raising=False)
    for runner in (
        "pytest.exe",
        "uv.exe",
        "ruff.exe",
        "ty.exe",
        "pyrefly.exe",
        "tox.exe",
        "mypy.exe",
    ):
        monkeypatch.setattr(paths.sys, "argv", [f"C:\\venv\\Scripts\\{runner}"])
        assert paths.is_compiled() is False


def test_legacy_cleanup_skips_arbitrary_exe_when_not_compiled(tmp_path: Path) -> None:
    """cleanup_legacy_ymu_dir must not touch ./ymu when invoked via an arbitrary .exe test runner."""
    import main as main_module

    old_ymu_dir = tmp_path / "ymu"
    old_ymu_dir.mkdir()
    victim_file = old_ymu_dir / "victim.txt"
    victim_file.write_text("important project", encoding="utf-8")

    with (
        patch("sys.frozen", False, create=True),
        patch("sys.argv", [str(tmp_path / "custom_runner.exe")]),
    ):
        main_module.cleanup_legacy_ymu_dir()

    assert victim_file.is_file()


def test_main_single_elevated_cli_helper_and_app_metadata() -> None:
    """src/main.py uses a single elevated CLI helper before Qt imports and sets QApplication metadata."""
    main_path = Path(__file__).resolve().parent.parent / "src" / "main.py"
    source = main_path.read_text(encoding="utf-8")
    assert source.count("run_elevated_commandline_cli(") == 1
    assert source.index("    _strip_loader_env()\n") < source.index("from PySide6")
    assert 'setOrganizationName("YMU")' in source
    assert 'setApplicationName("YimMenuUpdater")' in source
    assert "setApplicationVersion(LOCAL_VERSION)" in source
    assert "WorkerManager(app)" in source
    assert "window.show()" in source
    assert "QTimer.singleShot(0, window, window.finalize_startup_ui)" in source
    assert "show_when_ready" not in source


def test_restart_application_quits_without_sys_exit_and_restores_env(
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """restart_application spawns detached child without NUITKA vars, restores parent env, and uses QApplication.quit()."""
    from ui.utils import restart_application

    os.environ["NUITKA_ONEFILE_TEMP"] = "temp_dir_123"
    spawned: list[dict] = []

    def fake_popen(args, **kwargs):
        spawned.append({"args": args, "env": kwargs.get("env", {})})
        return MagicMock()

    try:
        with (
            patch("ui.utils.subprocess.Popen", side_effect=fake_popen),
            patch("ui.utils.QApplication.quit") as mock_quit,
            patch("sys.exit") as mock_exit,
        ):
            restart_application()

        assert len(spawned) == 1
        assert "NUITKA_ONEFILE_TEMP" not in spawned[0]["env"]
        assert os.environ.get("NUITKA_ONEFILE_TEMP") == "temp_dir_123"
        mock_quit.assert_called_once()
        mock_exit.assert_not_called()
    finally:
        os.environ.pop("NUITKA_ONEFILE_TEMP", None)


def test_restart_as_admin_uses_list2cmdline_quits_cleanly_and_restores_env(
    app,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """restart_as_admin uses subprocess.list2cmdline, restores env on success, and quits without sys.exit."""
    test_key = "NUITKA_ONEFILE_PARENT"
    os.environ[test_key] = "99999"
    captured_env_during_call: list[str | None] = []

    def fake_shell_execute(*args):
        captured_env_during_call.append(os.environ.get(test_key))
        return 42  # > 32 => success

    mock_shell32 = MagicMock()
    mock_shell32.ShellExecuteW.side_effect = fake_shell_execute

    try:
        with (
            patch("core.win32.api.shell32", mock_shell32),
            patch("ui.utils.IS_WINDOWS", True),
            patch("ui.utils.is_compiled", return_value=False),
            patch.object(sys, "argv", ["C:\\Path With Spaces\\src\\main.py"]),
            patch("ui.utils.QApplication.quit") as mock_quit,
            patch("sys.exit") as mock_exit,
        ):
            restart_as_admin()

        assert captured_env_during_call == [None]
        assert os.environ.get(test_key) == "99999"
        params = mock_shell32.ShellExecuteW.call_args[0][3]
        assert '"C:\\Path With Spaces\\src\\main.py"' in params
        assert f"--wait-for-pid {os.getpid()}" in params
        mock_quit.assert_called_once()
        mock_exit.assert_not_called()
    finally:
        os.environ.pop(test_key, None)


def test_focus_stealing_filter_preserves_line_edit_cursor_and_sync(
    qtbot, app, dark_theme, loc_manager
) -> None:
    """FocusStealingFilter must not clear focus on MouseButtonPress in PathLineEdit or swallow FocusIn."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QFocusEvent, QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    from ui.utils import FocusStealingFilter
    from ui.widgets.buttons import StatefulButton
    from ui.widgets.path_line_edit import PathLineEdit

    container = QWidget()
    qtbot.addWidget(container)
    layout = QVBoxLayout(container)
    edit = PathLineEdit(theme_manager=dark_theme, loc_manager=loc_manager)
    edit.setText("C:/Games/GTA V")
    btn = StatefulButton("Click", theme_manager=dark_theme)
    layout.addWidget(edit)
    layout.addWidget(btn)
    container.show()
    app.processEvents()

    flt = FocusStealingFilter(app)
    app.installEventFilter(flt)
    try:
        edit.setFocus()
        edit.setCursorPosition(3)
        edit.deselect()
        app.processEvents()

        editing_finished_calls: list[bool] = []
        edit.editingFinished.connect(lambda: editing_finished_calls.append(True))

        # Mouse press inside focused PathLineEdit must NOT clear focus or fire editingFinished
        press = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(15, 10),
            QPointF(15, 10),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        app.sendEvent(edit, press)
        app.processEvents()
        assert edit.hasFocus() is True
        assert editing_finished_calls == []

        # TabFocus button keeps stale focus cleared on mouse press elsewhere
        btn.setFocus(Qt.FocusReason.TabFocusReason)
        app.processEvents()
        assert btn.hasFocus() is True
        bg_press = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(2, 2),
            QPointF(2, 2),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        app.sendEvent(container, bg_press)
        app.processEvents()
        assert btn.hasFocus() is False

        # Arrow/Enter/Space activate keyboard navigation
        for key in (
            Qt.Key.Key_Down,
            Qt.Key.Key_Up,
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Space,
        ):
            flt._keyboard_nav_active = False
            key_ev = QKeyEvent(
                QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier
            )
            app.sendEvent(btn, key_ev)
            assert flt._keyboard_nav_active is True

        # ActiveWindowFocusReason when mouse-only must NOT swallow FocusIn, and clears focus safely
        flt._keyboard_nav_active = False
        btn.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        focus_ev = QFocusEvent(
            QEvent.Type.FocusIn, Qt.FocusReason.ActiveWindowFocusReason
        )
        assert flt.eventFilter(btn, focus_ev) is False
        app.processEvents()
        assert btn.hasFocus() is False
    finally:
        app.removeEventFilter(flt)


def test_fractional_hidpi_pixmap_and_icon_rounding(app) -> None:
    """create_colored_pixmap and create_colored_icon support fractional Windows DPRs with round()."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor

    from core.paths import icon
    from ui.utils import clear_icon_cache, create_colored_icon, create_colored_pixmap

    clear_icon_cache()
    svg_path = icon("circle-check.svg")

    # 15 * 1.25 = 18.75 -> round() gives 19 (whereas int() truncated to 18)
    pm125 = create_colored_pixmap(svg_path, QColor("#28A745"), QSize(15, 15), dpr=1.25)
    assert pm125.size() == QSize(19, 19)
    assert pm125.devicePixelRatio() == 1.25

    pm150 = create_colored_pixmap(svg_path, QColor("#28A745"), QSize(16, 16), dpr=1.5)
    assert pm150.size() == QSize(24, 24)
    assert pm150.devicePixelRatio() == 1.5

    pm175 = create_colored_pixmap(svg_path, QColor("#28A745"), QSize(16, 16), dpr=1.75)
    assert pm175.size() == QSize(28, 28)
    assert pm175.devicePixelRatio() == 1.75

    ic = create_colored_icon(svg_path, QColor("#28A745"), QSize(16, 16))
    for dpr in (1.0, 1.25, 1.5, 1.75, 2.0):
        px = ic.pixmap(QSize(16, 16), dpr)
        assert px.size() == QSize(round(16 * dpr), round(16 * dpr))


def test_prefers_reduced_motion_and_open_external_url(app) -> None:
    """prefers_reduced_motion reads motionPreference safely and open_external_url validates schemes."""
    from PySide6.QtCore import Qt, QUrl

    from ui.utils import open_external_url, prefers_reduced_motion

    assert prefers_reduced_motion() is False
    mock_acc = MagicMock()
    mock_acc.motionPreference.return_value = Qt.MotionPreference.ReducedMotion
    mock_hints = MagicMock()
    mock_hints.accessibility.return_value = mock_acc
    with patch("ui.utils.QGuiApplication.styleHints", return_value=mock_hints):
        assert prefers_reduced_motion() is True

    with patch("ui.utils.QDesktopServices.openUrl", return_value=True) as mock_open:
        assert open_external_url("https://example.com") is True
        mock_open.assert_called_once_with(QUrl("https://example.com"))

    with patch("ui.utils.QDesktopServices.openUrl") as mock_open:
        assert open_external_url("javascript:alert(1)") is False
        mock_open.assert_not_called()


def test_main_window_shows_opaque_without_paint_opacity_hack(
    qtbot, dark_theme, worker_manager, loc_manager
) -> None:
    """MainWindow starts at full opacity without hidden-window timer hacks."""
    from ui.main_window import MainWindow

    window = MainWindow(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        auto_check=False,
    )
    qtbot.addWidget(window)

    assert window.windowOpacity() == 1.0
    assert not hasattr(window, "show_when_ready")
    assert not hasattr(window, "_is_ready_to_show")
    assert not hasattr(window, "mode_changed")
    window.finalize_startup_ui()


def test_main_window_clamps_size_to_available_screen_geometry(
    qtbot, dark_theme, worker_manager, loc_manager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MainWindow clamps size to screen.availableGeometry() so small/scaled screens never clip."""
    from PySide6.QtCore import QRect

    from ui.main_window import MainWindow

    fake_screen = MagicMock()
    fake_screen.availableGeometry.return_value = QRect(0, 0, 760, 460)
    monkeypatch.setattr(MainWindow, "screen", lambda self: fake_screen)

    window = MainWindow(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        auto_check=False,
    )
    qtbot.addWidget(window)

    assert window.width() <= 760
    assert window.height() <= 460


def test_main_window_mode_toggle_rollback_and_non_redundant_flag(
    qtbot, dark_theme, worker_manager, loc_manager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failed mode config save rolls back toggle/mode; mode_user_set is written once."""
    from ui.app_bus import AppBus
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
    window.config.set("mode_user_set", True)
    prev_mode = window.current_mode.key

    set_calls: list[tuple[str, object]] = []

    def fail_mode_write(key_path: str, value: object) -> bool:
        set_calls.append((key_path, value))
        return key_path != "mode"

    monkeypatch.setattr(window.config, "set", fail_mode_write)
    with patch.object(window.download_page, "trigger_update_check"):
        window.mode_toggle.setChecked(prev_mode != "enhanced")

    assert window.current_mode.key == prev_mode
    assert window.mode_toggle.isChecked() == (prev_mode == "enhanced")
    assert emitted == []
    assert all(key != "mode_user_set" for key, _ in set_calls)


def test_main_window_autodetect_runs_async_and_respects_user_toggle_race(
    qtbot, dark_theme, loc_manager
) -> None:
    """Edition autodetection runs via WorkerManager and ignores late results after manual toggle."""
    from ui.app_bus import AppBus
    from ui.main_window import MainWindow

    mock_workers = MagicMock()
    mock_workers.cleanup.return_value = True
    bus = AppBus()
    emitted: list[str] = []
    bus.mode_changed.connect(lambda mode: emitted.append(mode.key))

    window = MainWindow(
        theme_manager=dark_theme,
        worker_manager=mock_workers,
        loc_manager=loc_manager,
        auto_check=False,
        app_bus=bus,
    )
    qtbot.addWidget(window)
    assert any(
        call.args[0] == "autodetect_edition"
        for call in mock_workers.run_exclusive.call_args_list
    )

    window._user_toggled_mode = True
    initial_key = window.current_mode.key
    window._on_autodetect_finished(
        ["enhanced" if initial_key == "legacy" else "legacy"]
    )
    assert window.current_mode.key == initial_key
    assert emitted == []


def test_main_window_light_theme_skips_drop_shadow_on_animated_and_scrolling_cards(
    qtbot, dark_theme, worker_manager, loc_manager
) -> None:
    """Drop shadow in light theme only applies to static non-scrolling cards without animations."""
    from PySide6.QtWidgets import QGraphicsDropShadowEffect

    from ui.main_window import MainWindow

    window = MainWindow(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        auto_check=False,
    )
    qtbot.addWidget(window)

    dark_theme.apply_theme("light", save=False)
    try:
        risk_effect = window.risk_page.card_frame.graphicsEffect()
        assert isinstance(risk_effect, QGraphicsDropShadowEffect)
        assert risk_effect.isEnabled() is True

        for excluded in (
            window.download_page.card_frame,
            window.inject_page.controls_frame,
            window.settings_page.appearance_card,
            window.settings_page.lua_card,
        ):
            eff = excluded.graphicsEffect()
            assert eff is None or not eff.isEnabled()
    finally:
        dark_theme.apply_theme("dark", save=False)


@pytest.mark.parametrize("widget_name", ["QComboBox", "QLineEdit"])
def test_focus_stealing_filter_click_keeps_stale_activation_focus_cleared(
    qtbot, app, dark_theme, widget_name
) -> None:
    """A click that activates the window must not cancel the pending focus reset."""
    from PySide6 import QtWidgets
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from ui.utils import FocusStealingFilter

    container = QtWidgets.QWidget()
    qtbot.addWidget(container)
    layout = QtWidgets.QVBoxLayout(container)
    first = getattr(QtWidgets, widget_name)()
    body = QtWidgets.QLabel("body")
    layout.addWidget(first)
    layout.addWidget(body)
    container.show()
    container.activateWindow()
    qtbot.wait(20)
    first.clearFocus()

    flt = FocusStealingFilter(app)
    app.installEventFilter(flt)
    try:
        first.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        QTest.mousePress(body, Qt.MouseButton.LeftButton)
        qtbot.wait(20)
        assert first.hasFocus() is False
    finally:
        app.removeEventFilter(flt)


def test_focus_stealing_filter_click_leaves_no_ring_on_strong_focus_button(
    qtbot, app, dark_theme
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton

    from ui.utils import FocusStealingFilter

    button = QPushButton("x")
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    qtbot.addWidget(button)
    button.show()
    button.activateWindow()
    qtbot.wait(20)
    button.clearFocus()

    flt = FocusStealingFilter(app)
    app.installEventFilter(flt)
    try:
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        qtbot.wait(20)
        assert button.hasFocus() is False
    finally:
        app.removeEventFilter(flt)


@pytest.fixture
def release_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[Path, None, None]:
    """Run the real logging setup against a temporary ymu.log and undo it afterwards."""
    import main

    log_file = tmp_path / "ymu.log"
    monkeypatch.setattr(main, "YMU_LOG_FILE_PATH", str(log_file))
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    main.setup_logging()
    yield log_file
    for handler in root.handlers[:]:
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)


def test_exception_in_result_callback_reaches_the_log_file(
    qtbot, worker_manager, release_log: Path
) -> None:
    """The release build has no console, ymu.log is the only trace of such an error."""

    def broken_callback(_result: object) -> None:
        raise KeyError("callback failed")

    worker_manager.run_task(lambda: "payload", on_finished=broken_callback)
    qtbot.waitUntil(
        lambda: "callback failed" in release_log.read_text(encoding="utf-8"),
        timeout=3000,
    )

    log = release_log.read_text(encoding="utf-8")
    assert "Unhandled exception" in log
    assert "Traceback" in log
    assert "in broken_callback" in log


def test_keyboard_interrupt_keeps_the_default_hook(
    release_log: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
    assert "KeyboardInterrupt" in capsys.readouterr().err
    assert "KeyboardInterrupt" not in release_log.read_text(encoding="utf-8")
