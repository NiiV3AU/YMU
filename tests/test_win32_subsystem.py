"""Unit tests for the modularized core.win32 subsystem (api, handles, process, injector)."""

from unittest.mock import MagicMock, patch

import pytest

from core.win32.api import (
    ERROR_ACCESS_DENIED,
    INVALID_HANDLE_VALUE,
    get_last_win32_error,
    set_last_win32_error,
    win32_error_message,
)
from core.win32.handles import WinHandle
from core.win32.injector import (
    InjectionError,
    InjectionFailureReason,
    _classify_win32_error,
)
from core.win32.process import (
    acquire_single_instance_mutex,
    find_gta_pid,
    is_admin,
    is_battleye_running,
    pid_exists,
)


class TestWinHandle:
    def test_valid_handle_lifecycle(self) -> None:
        mock_close = MagicMock(return_value=True)
        with patch("core.win32.handles.kernel32.CloseHandle", mock_close):
            wh = WinHandle(0x1234)
            assert bool(wh) is True
            assert wh.handle == 0x1234
            with wh as h:
                assert h == 0x1234
            mock_close.assert_called_once_with(0x1234)
            assert bool(wh) is False
            assert wh.handle is None

    def test_invalid_handle_values(self) -> None:
        for val in (None, 0, -1, INVALID_HANDLE_VALUE):
            wh = WinHandle(val)
            assert bool(wh) is False
            assert wh.handle is None
            with pytest.raises(OSError, match="Invalid Win32 handle"), wh:
                pass

    def test_detach_handle(self) -> None:
        mock_close = MagicMock(return_value=True)
        with patch("core.win32.handles.kernel32.CloseHandle", mock_close):
            wh = WinHandle(0xABCD)
            detached = wh.detach()
            assert detached == 0xABCD
            assert wh.handle is None
            wh.close()
            mock_close.assert_not_called()


class TestWin32ApiAndErrors:
    def test_get_last_win32_error_with_mock(self) -> None:
        import ctypes

        ctypes.set_last_error(0)
        with patch("core.win32.api.kernel32.GetLastError", lambda: 5):
            assert get_last_win32_error() == 5

    def test_set_last_win32_error(self) -> None:
        import ctypes

        try:
            set_last_win32_error(42)
            assert ctypes.get_last_error() == 42
            assert get_last_win32_error() == 42
        finally:
            ctypes.set_last_error(0)

    def test_win32_error_message(self) -> None:
        msg = win32_error_message(ERROR_ACCESS_DENIED)
        assert isinstance(msg, str)
        assert len(msg) > 0

    def test_classify_win32_error_access_denied(self) -> None:
        err = _classify_win32_error("OpenProcess", 5)
        assert isinstance(err, PermissionError)
        assert "OpenProcess" in str(err)

    def test_classify_win32_error_unknown(self) -> None:
        err = _classify_win32_error("VirtualAllocEx", 8)
        assert isinstance(err, InjectionError)
        assert err.reason == InjectionFailureReason.UNKNOWN
        assert "VirtualAllocEx" in err.detail


class TestWin32Process:
    def test_is_admin_success(self) -> None:
        with patch("core.win32.process.shell32.IsUserAnAdmin", return_value=1):
            assert is_admin() is True

    def test_is_admin_failure(self) -> None:
        with patch("core.win32.process.shell32.IsUserAnAdmin", return_value=0):
            assert is_admin() is False

    def test_pid_exists_invalid_pid(self) -> None:
        assert pid_exists(0) is False
        assert pid_exists(-1) is False

    def test_find_gta_pid_with_override(self) -> None:
        fake_procs = [(100, "notepad.exe"), (200, "gta5.exe")]
        pid = find_gta_pid(("gta5.exe",), iter_func=lambda: fake_procs)
        assert pid == 200

    def test_is_battleye_running_with_override(self) -> None:
        fake_procs = [(100, "notepad.exe"), (200, "beservice.exe")]
        assert is_battleye_running(iter_func=lambda: fake_procs) is True

        fake_procs_clean = [(100, "notepad.exe")]
        assert is_battleye_running(iter_func=lambda: fake_procs_clean) is False

    def test_acquire_single_instance_mutex_success(self) -> None:
        with (
            patch("core.win32.process.kernel32.CreateMutexW", return_value=0x9999),
            patch("core.win32.process.get_last_win32_error", return_value=0),
        ):
            h_mutex = acquire_single_instance_mutex("Test Title")
            assert h_mutex == 0x9999

    def test_acquire_single_instance_mutex_failure_raises_oserror(self) -> None:
        with (
            patch("core.win32.process.kernel32.CreateMutexW", return_value=0),
            patch("core.win32.process.get_last_win32_error", return_value=5),
            patch("core.win32.process.user32.MessageBoxW") as mock_msg,
            patch("sys.exit") as mock_exit,
        ):
            acquire_single_instance_mutex("Test Title")
            mock_msg.assert_called_once()
            assert "CreateMutexW failed (winerror=5)" in mock_msg.call_args[0][1]
            mock_exit.assert_called_once_with(1)

    def test_acquire_single_instance_mutex_restart_timeout_exits_1(self) -> None:
        with (
            patch("core.win32.process.sys.platform", "win32"),
            patch(
                "core.win32.process.sys.argv", ["YMU.exe", "--wait-for-pid", "99999"]
            ),
            patch("core.win32.process.kernel32.OpenProcess", return_value=0),
            patch("core.win32.process.time.sleep"),
            patch("core.win32.process.kernel32.CreateMutexW", return_value=0x9999),
            patch("core.win32.process.get_last_win32_error", return_value=183),
            patch("core.win32.process.kernel32.CloseHandle"),
            patch("core.win32.process.user32.FindWindowW", return_value=0),
            patch("core.win32.process.user32.MessageBoxW") as mock_msg,
            patch(
                "core.win32.process.sys.exit", side_effect=SystemExit(1)
            ) as mock_exit,
        ):
            with pytest.raises(SystemExit) as exc_info:
                acquire_single_instance_mutex("Test Title")
            assert exc_info.value.code == 1
            mock_msg.assert_called_once()
            assert "Restart Error" in mock_msg.call_args[0][2]
            mock_exit.assert_called_once_with(1)

    def test_api_does_not_mutate_global_ctypes_windll(self) -> None:
        """Importing core.win32.api must not overwrite global ctypes.windll DLL singletons."""
        import ctypes

        from core.win32 import api

        assert ctypes.windll.kernel32 is not api.kernel32
        assert ctypes.windll.user32 is not api.user32

    def test_pid_exists_returns_false_when_wait_and_exit_code_both_fail(self) -> None:
        """pid_exists must return False (not optimistic True) when WaitForSingleObject and GetExitCodeProcess both fail."""
        with (
            patch("core.win32.process.kernel32.OpenProcess", return_value=0x1111),
            patch(
                "core.win32.process.kernel32.WaitForSingleObject",
                return_value=0xFFFFFFFF,
            ),
            patch("core.win32.process.kernel32.GetExitCodeProcess", return_value=0),
            patch("core.win32.handles.kernel32.CloseHandle"),
        ):
            assert pid_exists(4321) is False

    def test_acquire_single_instance_ignores_non_qt_window_and_uses_enum_fallback(
        self,
    ) -> None:
        """FindWindowW match belonging to a non-Qt app is ignored; EnumWindows finds the real Qt window."""
        import ctypes

        def fake_get_class(hwnd, buf, _max_len):
            name = "Chrome_WidgetWin_1" if hwnd == 0x100 else "Qt6120QWindowIcon"
            buf.value = name
            return len(name)

        def fake_get_text_len(hwnd):
            return len("Test Title") if hwnd == 0x200 else 0

        def fake_get_text(hwnd, buf, _max_len):
            if hwnd == 0x200:
                buf.value = "Test Title"
                return len("Test Title")
            return 0

        def fake_get_pid(_hwnd, pid_ptr):
            ctypes.cast(pid_ptr, ctypes.POINTER(ctypes.c_ulong)).contents.value = 99999
            return 1

        def fake_enum_windows(cb, _lparam):
            cb(0x100, 0)
            cb(0x200, 0)
            return 1

        with (
            patch("core.win32.process.sys.platform", "win32"),
            patch("core.win32.process.sys.argv", ["YMU.exe"]),
            patch("core.win32.process.kernel32.CreateMutexW", return_value=0x9999),
            patch("core.win32.process.get_last_win32_error", return_value=183),
            patch("core.win32.handles.kernel32.CloseHandle"),
            patch("core.win32.process.user32.FindWindowW", return_value=0x100),
            patch(
                "core.win32.process.user32.EnumWindows", side_effect=fake_enum_windows
            ),
            patch(
                "core.win32.process.user32.GetClassNameW", side_effect=fake_get_class
            ),
            patch(
                "core.win32.process.user32.GetWindowTextLengthW",
                side_effect=fake_get_text_len,
            ),
            patch(
                "core.win32.process.user32.GetWindowTextW", side_effect=fake_get_text
            ),
            patch(
                "core.win32.process.user32.GetWindowThreadProcessId",
                side_effect=fake_get_pid,
            ),
            patch("core.win32.process.user32.IsIconic", return_value=1),
            patch("core.win32.process.user32.ShowWindow") as mock_show,
            patch("core.win32.process.user32.SetForegroundWindow") as mock_fg,
            patch(
                "core.win32.process.sys.exit", side_effect=SystemExit(0)
            ) as mock_exit,
        ):
            with pytest.raises(SystemExit) as exc_info:
                acquire_single_instance_mutex("Test Title")
            assert exc_info.value.code == 0
            mock_show.assert_called_once()
            assert mock_show.call_args[0][0] == 0x200
            mock_fg.assert_called_once_with(0x200)
            mock_exit.assert_called_once_with(0)

    def test_acquire_single_instance_does_not_foreground_non_qt_window_when_no_qt_exists(
        self,
    ) -> None:
        """If only a non-Qt window shares the title, show the already-running message instead of focusing it."""

        def fake_get_class(_hwnd, buf, _max_len):
            buf.value = "Chrome_WidgetWin_1"
            return len("Chrome_WidgetWin_1")

        def fake_enum_windows(cb, _lparam):
            cb(0x100, 0)
            return 1

        with (
            patch("core.win32.process.sys.platform", "win32"),
            patch("core.win32.process.sys.argv", ["YMU.exe"]),
            patch("core.win32.process.kernel32.CreateMutexW", return_value=0x9999),
            patch("core.win32.process.get_last_win32_error", return_value=183),
            patch("core.win32.handles.kernel32.CloseHandle"),
            patch("core.win32.process.user32.FindWindowW", return_value=0x100),
            patch(
                "core.win32.process.user32.EnumWindows", side_effect=fake_enum_windows
            ),
            patch(
                "core.win32.process.user32.GetClassNameW", side_effect=fake_get_class
            ),
            patch("core.win32.process.user32.SetForegroundWindow") as mock_fg,
            patch("core.win32.process.user32.MessageBoxW") as mock_msg,
            patch(
                "core.win32.process.sys.exit", side_effect=SystemExit(0)
            ) as mock_exit,
        ):
            with pytest.raises(SystemExit) as exc_info:
                acquire_single_instance_mutex("Test Title")
            assert exc_info.value.code == 0
            mock_fg.assert_not_called()
            mock_msg.assert_called_once()
            assert "Already Running" in mock_msg.call_args[0][2]
            mock_exit.assert_called_once_with(0)
