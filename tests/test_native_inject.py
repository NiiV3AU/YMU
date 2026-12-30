"""Unit tests for the native Win32 C-extension injection engine and process_manager helpers."""

import ctypes
import os
from ctypes import wintypes
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core import process_manager
from core.game import commandline
from core.win32 import _ymu_inject, injector
from core.win32 import process as win32_process
from core.win32.api import STILL_ACTIVE
from core.win32.injector import _native_inject


def test_find_gta_pid_distinguishes_no_match_from_enumeration_error() -> None:
    """Callers can tell a missing game apart from a failed process snapshot."""
    with patch("core.win32.process._iter_processes", return_value=[(1, "other.exe")]):
        assert win32_process.find_gta_pid(("gta5.exe",)) is None

    with patch("core.win32.process._iter_processes", side_effect=OSError("snapshot")):
        assert win32_process.find_gta_pid(("gta5.exe",)) is None
        with pytest.raises(OSError, match="snapshot"):
            win32_process.find_gta_pid(("gta5.exe",), raise_on_error=True)


def test_access_denied_maps_to_permission_error() -> None:
    err = process_manager._classify_win32_error("OpenProcess", 5)
    assert isinstance(err, PermissionError)
    assert "OpenProcess" in str(err)


def test_other_error_maps_to_unknown_injection_error() -> None:
    err = process_manager._classify_win32_error("VirtualAllocEx", 8)
    assert isinstance(err, process_manager.InjectionError)
    assert err.reason == "unknown"
    assert "VirtualAllocEx" in err.detail


class TestNativeInject:
    def test_success_invokes_native_extension(self) -> None:
        with patch.object(
            _ymu_inject,
            "inject_dll",
            return_value=(_ymu_inject.STATUS_OK, 0, 0xDEADBEEF, "ok"),
        ) as mock_inject:
            _native_inject(1234, "C:\\test\\YimMenu.dll")
        mock_inject.assert_called_once_with(
            1234, "C:\\test\\YimMenu.dll", process_manager.REMOTE_THREAD_WAIT_MS
        )

    def test_open_process_access_denied_raises_permission_error(self) -> None:
        with (
            patch.object(
                _ymu_inject,
                "inject_dll",
                return_value=(_ymu_inject.STATUS_WIN32_ERROR, 5, 0, "OpenProcess"),
            ),
            pytest.raises(PermissionError, match="OpenProcess"),
        ):
            _native_inject(1234, "C:\\test\\YimMenu.dll")

    def test_virtual_alloc_failure_raises_unknown(self) -> None:
        with (
            patch.object(
                _ymu_inject,
                "inject_dll",
                return_value=(_ymu_inject.STATUS_WIN32_ERROR, 8, 0, "VirtualAllocEx"),
            ),
            pytest.raises(process_manager.InjectionError) as ctx,
        ):
            _native_inject(1234, "C:\\test\\YimMenu.dll")
        assert ctx.value.reason == "unknown"
        assert "VirtualAllocEx" in ctx.value.detail

    def test_remote_null_maps_to_module_not_found(self) -> None:
        with (
            patch.object(
                _ymu_inject,
                "inject_dll",
                return_value=(_ymu_inject.STATUS_REMOTE_NULL, 0, 0, "LoadLibraryW"),
            ),
            pytest.raises(process_manager.InjectionError) as ctx,
        ):
            _native_inject(1234, "C:\\test\\YimMenu.dll")
        assert ctx.value.reason == "module_not_found"
        assert ctx.value.detail == "YimMenu.dll"

    def test_wait_timeout_raises_verification_failed(self) -> None:
        with (
            patch.object(
                _ymu_inject,
                "inject_dll",
                return_value=(
                    _ymu_inject.STATUS_TIMEOUT,
                    0,
                    4242,
                    "WaitForSingleObject",
                ),
            ),
            pytest.raises(process_manager.InjectionError) as ctx,
        ):
            _native_inject(1234, "C:\\test\\YimMenu.dll")
        assert ctx.value.reason == "verification_failed"
        assert "timed out" in ctx.value.detail
        assert "4242" in ctx.value.detail

    def test_wait_still_active_raises_verification_failed(self) -> None:
        with (
            patch.object(
                _ymu_inject,
                "inject_dll",
                return_value=(
                    _ymu_inject.STATUS_TIMEOUT,
                    0,
                    4242,
                    "GetExitCodeThread",
                ),
            ),
            pytest.raises(process_manager.InjectionError) as ctx,
        ):
            _native_inject(1234, "C:\\test\\YimMenu.dll")
        assert ctx.value.reason == "verification_failed"
        assert "still active" in ctx.value.detail
        assert "4242" in ctx.value.detail

    def test_create_remote_thread_access_denied_raises_permission_error(self) -> None:
        with (
            patch.object(
                _ymu_inject,
                "inject_dll",
                return_value=(
                    _ymu_inject.STATUS_WIN32_ERROR,
                    5,
                    0,
                    "CreateRemoteThread",
                ),
            ),
            pytest.raises(PermissionError, match="CreateRemoteThread"),
        ):
            _native_inject(1234, "C:\\test\\YimMenu.dll")

    def test_partial_write_raises_unknown(self) -> None:
        with (
            patch.object(
                _ymu_inject,
                "inject_dll",
                return_value=(
                    _ymu_inject.STATUS_PARTIAL_WRITE,
                    24,
                    12,
                    "WriteProcessMemory",
                ),
            ),
            pytest.raises(process_manager.InjectionError) as ctx,
        ):
            _native_inject(1234, "C:\\test\\YimMenu.dll")
        assert ctx.value.reason == "unknown"
        assert "12/24" in ctx.value.detail

    def test_unexpected_status_raises_unknown(self) -> None:
        with (
            patch.object(
                _ymu_inject,
                "inject_dll",
                return_value=(99, 1, 0, "Unexpected"),
            ),
            pytest.raises(process_manager.InjectionError) as ctx,
        ):
            _native_inject(1234, "C:\\test\\YimMenu.dll")
        assert ctx.value.reason == "unknown"

    @pytest.mark.parametrize("stage", ["WaitForSingleObject", "GetExitCodeThread"])
    def test_remote_thread_wait_or_exit_code_win32_error_warns_and_raises(
        self,
        stage: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        with (
            patch.object(
                _ymu_inject,
                "inject_dll",
                return_value=(_ymu_inject.STATUS_WIN32_ERROR, 6, 0, stage),
            ),
            pytest.raises(process_manager.InjectionError) as ctx,
        ):
            _native_inject(1234, "C:\\test\\YimMenu.dll")
        assert ctx.value.reason == "unknown"
        assert stage in ctx.value.detail
        assert "Skipping remote memory release" in caplog.text


class TestYmuInjectNativeExtension:
    def test_extension_exports_expected_constants(self) -> None:
        assert _ymu_inject.STATUS_OK == 0
        assert _ymu_inject.STATUS_WIN32_ERROR == 1
        assert _ymu_inject.STATUS_PARTIAL_WRITE == 2
        assert _ymu_inject.STATUS_TIMEOUT == 3
        assert _ymu_inject.STATUS_REMOTE_NULL == 4

    def test_extension_rejects_invalid_arguments(self) -> None:
        with pytest.raises(ValueError, match="positive 32-bit process ID"):
            _ymu_inject.inject_dll(0, "C:\\test\\YimMenu.dll")
        with pytest.raises(ValueError, match="positive 32-bit process ID"):
            _ymu_inject.inject_dll(-1, "C:\\test\\YimMenu.dll")
        with pytest.raises(ValueError, match="positive 32-bit process ID"):
            _ymu_inject.inject_dll(0x1_0000_0000, "C:\\test\\YimMenu.dll")
        with pytest.raises(ValueError, match="non-empty"):
            _ymu_inject.inject_dll(1234, "")
        with pytest.raises(ValueError, match="embedded null"):
            _ymu_inject.inject_dll(1234, "C:\\bad\x00path.dll")
        with pytest.raises(TypeError):
            _ymu_inject.inject_dll(1234, 999)  # type: ignore[arg-type]
        for bad_timeout in (-1, -500, 0x1_0000_0000):
            with pytest.raises(ValueError, match="non-negative 32-bit"):
                _ymu_inject.inject_dll(1234, "C:\\test\\YimMenu.dll", bad_timeout)
        with pytest.raises(TypeError):
            _ymu_inject.inject_dll(1234, "C:\\test\\YimMenu.dll", "100")  # type: ignore[arg-type]

    def test_extension_zero_timeout_accepted(self) -> None:
        status, win32_err, result_val, stage = _ymu_inject.inject_dll(
            0xFFFFFFFE, "C:\\nonexistent\\YimMenu.dll", 0
        )
        assert status == _ymu_inject.STATUS_WIN32_ERROR
        assert win32_err != 0
        assert result_val == 0
        assert stage == "OpenProcess"

    def test_extension_nonexistent_pid_returns_win32_error(self) -> None:
        status, win32_err, result_val, stage = _ymu_inject.inject_dll(
            0xFFFFFFFE, "C:\\nonexistent\\YimMenu.dll", 100
        )
        assert status == _ymu_inject.STATUS_WIN32_ERROR
        assert win32_err != 0
        assert result_val == 0
        assert stage == "OpenProcess"

    def test_c_extension_matches_pyi_stub_and_c_exports(self) -> None:
        import ast
        import re

        repo_root = Path(__file__).resolve().parent.parent
        c_src = (repo_root / "native" / "_ymu_inject.c").read_text(encoding="utf-8")
        pyi_src = (repo_root / "src" / "core" / "win32" / "_ymu_inject.pyi").read_text(
            encoding="utf-8"
        )

        c_constants = set(
            re.findall(r'PyModule_AddIntConstant\(\s*mod,\s*"([^"]+)"', c_src)
        )
        methods_block = re.search(
            r"ymu_inject_methods\[\]\s*=\s*\{(.*?)\{NULL,\s*NULL", c_src, re.DOTALL
        )
        assert methods_block is not None
        c_methods = set(re.findall(r'\{\s*"([^"]+)",\s*ymu_', methods_block.group(1)))

        tree = ast.parse(pyi_src)
        pyi_constants: set[str] = set()
        pyi_funcs: dict[str, ast.FunctionDef] = {}
        for node in tree.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                pyi_constants.add(node.target.id)
                assert ast.unparse(node.annotation) == "int"
            elif isinstance(node, ast.FunctionDef):
                pyi_funcs[node.name] = node

        assert c_constants == pyi_constants
        assert c_methods == set(pyi_funcs)
        for const_name in c_constants:
            assert isinstance(getattr(_ymu_inject, const_name), int)
        for func_name in c_methods:
            assert callable(getattr(_ymu_inject, func_name))

        inject_fn = pyi_funcs["inject_dll"]
        assert [arg.arg for arg in inject_fn.args.args] == [
            "pid",
            "dll_path",
            "timeout_ms",
        ]
        assert 'Py_BuildValue("(ikKs)"' in c_src
        assert inject_fn.returns is not None
        assert ast.unparse(inject_fn.returns) == "tuple[int, int, int, str]"


@patch("core.win32.injector.pid_exists", return_value=True)
@patch(
    "core.win32.injector.get_dll_machine",
    return_value=injector.IMAGE_FILE_MACHINE_AMD64,
)
@patch("core.win32.injector.is_dll_loaded_in_process", return_value=True)
@patch("core.win32.injector._native_inject")
@patch("os.path.exists", return_value=True)
def test_unicode_path_passed_directly_without_staging(
    mock_exists: MagicMock,
    mock_native: MagicMock,
    mock_loaded: MagicMock,
    mock_machine: MagicMock,
    mock_pid: MagicMock,
) -> None:
    """Umlaut/CJK paths go straight to the native injector — no temp copy."""
    dll = "C:\\Spiele\\Müller_菜单\\YimMenu.dll"
    assert injector.inject_dll(1234, dll) is True
    mock_native.assert_called_once_with(1234, dll)


@patch("core.win32.injector.pid_exists", return_value=True)
@patch(
    "core.win32.injector.get_dll_machine",
    return_value=injector.IMAGE_FILE_MACHINE_AMD64,
)
@patch("core.win32.injector.is_dll_loaded_in_process")
@patch("core.win32.injector._native_inject")
@patch("os.path.exists", return_value=True)
def test_inject_dll_tri_state_verification(
    mock_exists: MagicMock,
    mock_inject: MagicMock,
    mock_is_loaded: MagicMock,
    mock_machine: MagicMock,
    mock_pid: MagicMock,
) -> None:
    """is_dll_loaded_in_process returning None (unverified) warns and returns True; False raises."""
    mock_is_loaded.return_value = None
    assert injector.inject_dll(1234, "C:\\test\\YimMenu.dll") is True

    mock_is_loaded.return_value = True
    assert injector.inject_dll(1234, "C:\\test\\YimMenu.dll") is True

    mock_is_loaded.return_value = False
    with pytest.raises(injector.InjectionError) as ctx:
        injector.inject_dll(1234, "C:\\test\\YimMenu.dll")
    assert ctx.value.reason == "module_not_loaded"


def test_inject_dll_raises_injection_error_without_blanket_exception() -> None:
    """InjectionError must be re-raised cleanly and not logged via logger.exception."""
    with (
        patch("core.win32.injector.pid_exists", return_value=True),
        patch("core.win32.injector.get_dll_machine", return_value=0x8664),
        patch("core.win32.injector._native_inject", return_value=None),
        patch("core.win32.injector.is_dll_loaded_in_process", return_value=False),
        patch("core.win32.injector.logger.exception") as mock_log_exc,
        pytest.raises(injector.InjectionError),
    ):
        injector.inject_dll(1234, "dummy.dll")
    mock_log_exc.assert_not_called()


@pytest.mark.parametrize(
    ("image_path", "expected"),
    [
        ("D:\\Games\\GTA5.exe", "injected"),
        ("C:\\Windows\\notepad.exe", "process_gone"),
        (None, "injected"),
    ],
)
def test_inject_dll_verifies_target_executable(
    tmp_path: Path, image_path: str | None, expected: str
) -> None:
    """A PID reused by another program is refused; an unreadable one is not."""
    dll_file = tmp_path / "YimMenu.dll"
    dll_file.write_bytes(b"MZ")
    native = MagicMock()

    def run() -> str:
        try:
            injector.inject_dll(
                1234,
                str(dll_file),
                expected_executables=("gta5.exe",),
                native_inject_func=native,
                verify_func=lambda *_a, **_k: True,
                pid_exists_func=lambda _p: True,
                get_dll_machine_func=lambda _p: injector.IMAGE_FILE_MACHINE_AMD64,
            )
        except injector.InjectionError as exc:
            return exc.reason
        return "injected"

    with (
        patch("core.win32.injector.kernel32.OpenProcess", return_value=77),
        patch("core.win32.injector.query_image_path", return_value=image_path),
        patch("core.win32.handles.kernel32.CloseHandle") as mock_close,
    ):
        assert run() == expected
    mock_close.assert_called_once_with(77)
    assert native.called is (expected == "injected")


def _inject_into_fake_target(
    tmp_path: Path, *, exit_code: int, native: Exception | None, loaded: bool | None
) -> bool:
    dll_file = tmp_path / "YimMenu.dll"
    dll_file.write_bytes(b"MZ")

    def fake_exit_code(_handle: int, out: object) -> int:
        ctypes.cast(out, ctypes.POINTER(wintypes.DWORD)).contents.value = exit_code  # type: ignore[arg-type]
        return 1

    with (
        patch("core.win32.injector.kernel32.OpenProcess", return_value=77),
        patch("core.win32.injector.kernel32.WaitForSingleObject"),
        patch(
            "core.win32.injector.kernel32.GetExitCodeProcess",
            side_effect=fake_exit_code,
        ),
        patch("core.win32.injector.query_image_path", return_value="C:\\GTA5.exe"),
        patch("core.win32.handles.kernel32.CloseHandle"),
    ):
        return injector.inject_dll(
            1234,
            str(dll_file),
            expected_executables=("gta5.exe",),
            native_inject_func=MagicMock(side_effect=native),
            verify_func=lambda *_a, **_k: loaded,
            pid_exists_func=lambda _p: True,
            get_dll_machine_func=lambda _p: injector.IMAGE_FILE_MACHINE_AMD64,
        )


@pytest.mark.parametrize(
    "native",
    [
        None,
        PermissionError("VirtualAllocEx failed"),
        injector.InjectionError("module_not_found", "YimMenu.dll"),
        injector.InjectionError("verification_failed", "timed out"),
    ],
)
@pytest.mark.parametrize("exit_code", [0, 1])
def test_inject_dll_reports_a_dying_target_as_gone(
    tmp_path: Path, native: Exception | None, exit_code: int
) -> None:
    """A dying process still counts as running and lists the DLL; its exit code tells."""
    with pytest.raises(injector.InjectionError) as ctx:
        _inject_into_fake_target(
            tmp_path, exit_code=exit_code, native=native, loaded=True
        )
    assert ctx.value.reason == "process_gone"


def test_inject_dll_keeps_real_permission_error(tmp_path: Path) -> None:
    """Refused access to a running game still leads to 'Restart as Admin'."""
    with pytest.raises(PermissionError, match="OpenProcess"):
        _inject_into_fake_target(
            tmp_path,
            exit_code=STILL_ACTIVE,
            native=PermissionError("OpenProcess failed"),
            loaded=None,
        )


def test_inject_dll_checks_the_module_after_a_loader_timeout(tmp_path: Path) -> None:
    """A slow loader is a success when the DLL is in memory, otherwise unconfirmed."""
    timeout = injector.InjectionError("verification_failed", "timed out")
    assert _inject_into_fake_target(
        tmp_path, exit_code=STILL_ACTIVE, native=timeout, loaded=True
    )
    with pytest.raises(injector.InjectionError) as ctx:
        _inject_into_fake_target(
            tmp_path, exit_code=STILL_ACTIVE, native=timeout, loaded=False
        )
    assert ctx.value.reason == "verification_failed"


def test_is_dll_loaded_in_process_clamps_dynamic_module_growth() -> None:
    """CORR-02: Dynamic module growth between EnumProcessModulesEx calls must not raise IndexError."""
    calls = 0

    def fake_enum(h_proc, modules, cb, cb_needed_ptr, flags):
        nonlocal calls
        calls += 1
        hmod_size = ctypes.sizeof(wintypes.HMODULE)
        cb_obj = ctypes.cast(cb_needed_ptr, ctypes.POINTER(wintypes.DWORD)).contents
        if calls == 1:
            cb_obj.value = 1050 * hmod_size
            return True
        else:
            cb_obj.value = 1100 * hmod_size
            return True

    with (
        patch("core.win32.injector.pid_exists", return_value=True),
        patch("core.win32.injector.kernel32.OpenProcess", return_value=123),
        patch("core.win32.injector.kernel32.CloseHandle"),
        patch(
            "core.win32.injector.psapi.EnumProcessModulesEx",
            side_effect=fake_enum,
        ),
        patch("core.win32.injector.psapi.GetModuleFileNameExW", return_value=0),
    ):
        res = injector.is_dll_loaded_in_process(999, "C:\\YimMenu.dll", timeout=0.05)
        assert res is False


def test_is_dll_loaded_in_process_retry_failure_is_unverifiable() -> None:
    """A failed buffer-growth enumeration must return None, not confirmed-absent."""
    calls = 0

    def fake_enum(h_proc, modules, cb, cb_needed_ptr, flags):
        nonlocal calls
        calls += 1
        hmod_size = ctypes.sizeof(wintypes.HMODULE)
        cb_obj = ctypes.cast(cb_needed_ptr, ctypes.POINTER(wintypes.DWORD)).contents
        if calls == 1:
            cb_obj.value = 2048 * hmod_size
            return True
        return False

    with (
        patch("core.win32.injector.pid_exists", return_value=True),
        patch("core.win32.injector.kernel32.OpenProcess", return_value=123),
        patch("core.win32.injector.kernel32.CloseHandle"),
        patch("core.win32.injector.psapi.EnumProcessModulesEx", side_effect=fake_enum),
    ):
        res = injector.is_dll_loaded_in_process(999, "C:\\YimMenu.dll", timeout=0.0)
        assert res is None


def test_is_dll_loaded_in_process_timeout_zero_non_blocking_returns_true_immediately() -> (
    None
):
    """timeout=0.0 must execute a single-shot check and return True when module is found."""

    def fake_enum(h_proc, modules, cb, cb_needed_ptr, flags):
        hmod_size = ctypes.sizeof(wintypes.HMODULE)
        cb_obj = ctypes.cast(cb_needed_ptr, ctypes.POINTER(wintypes.DWORD)).contents
        cb_obj.value = 1 * hmod_size
        return True

    def fake_get_name(h_proc, h_mod, buf, size):
        buf.value = "C:\\path\\to\\YimMenu.dll"
        return len(buf.value)

    with (
        patch("core.win32.injector.pid_exists", return_value=True),
        patch("core.win32.injector.kernel32.OpenProcess", return_value=123),
        patch("core.win32.injector.kernel32.CloseHandle"),
        patch("core.win32.injector.psapi.EnumProcessModulesEx", side_effect=fake_enum),
        patch(
            "core.win32.injector.psapi.GetModuleFileNameExW", side_effect=fake_get_name
        ),
    ):
        res = injector.is_dll_loaded_in_process(999, "YimMenu.dll", timeout=0.0)
        assert res is True


def test_elevated_write_fails_when_getexitcodeprocess_fails() -> None:
    """When GetExitCodeProcess returns 0 (API failure), elevated write must return False."""
    from core.win32.api import SHELLEXECUTEINFOW

    def fake_shell_exec(sei_ptr):
        ctypes.cast(sei_ptr, ctypes.POINTER(SHELLEXECUTEINFOW)).contents.hProcess = 123
        return True

    with (
        patch(
            "core.game.commandline.shell32.ShellExecuteExW", side_effect=fake_shell_exec
        ),
        patch("core.game.commandline.kernel32.WaitForSingleObject", return_value=0),
        patch("core.game.commandline.kernel32.GetExitCodeProcess", return_value=0),
        patch("core.win32.handles.kernel32.CloseHandle"),
    ):
        res = commandline._elevated_set_nobattleye("C:\\fake\\commandline.txt", True)
        assert res is False


def test_remove_nobattleye_token_preserves_double_dash() -> None:
    """--nobattleye or prefixed strings must not be partially mangled."""
    assert (
        process_manager._remove_nobattleye_token("cmd.exe --nobattleye some_arg")
        == "cmd.exe --nobattleye some_arg"
    )
    assert (
        process_manager._remove_nobattleye_token("cmd.exe -nobattleye some_arg")
        == "cmd.exe some_arg"
    )


def test_commandline_preserves_formatting(tmp_path: Path) -> None:
    """Disabling -nobattleye must preserve CRLF, tabs, and spaces in quoted paths."""
    gta_dir = str(tmp_path)
    cmd_path = os.path.join(gta_dir, "commandline.txt")

    original_content = '-nobattleye -script "C:\\My Scripts\\main.lua"\r\n-width 1920\t-height 1080\r\n'
    with open(cmd_path, "w", encoding="utf-8", newline="") as f:
        f.write(original_content)

    assert process_manager.is_nobattleye_enabled(gta_dir) is True

    success = process_manager.set_nobattleye_enabled(gta_dir, enable=False)
    assert success is True
    assert process_manager.is_nobattleye_enabled(gta_dir) is False

    with open(cmd_path, encoding="utf-8", newline="") as f:
        after = f.read()

    expected = '-script "C:\\My Scripts\\main.lua"\r\n-width 1920\t-height 1080\r\n'
    assert after == expected


def test_commandline_deletes_when_only_nobattleye(tmp_path: Path) -> None:
    """When -nobattleye is the only argument, disabling it removes commandline.txt."""
    gta_dir = str(tmp_path)
    cmd_path = os.path.join(gta_dir, "commandline.txt")

    with open(cmd_path, "w", encoding="utf-8", newline="") as f:
        f.write("-nobattleye\r\n")

    success = process_manager.set_nobattleye_enabled(gta_dir, enable=False)
    assert success is True
    assert not os.path.exists(cmd_path)


def test_cp1251_payload_preservation_and_no_truncation(tmp_path: Path) -> None:
    """set_nobattleye_enabled preserves non-UTF-8 (CP1251) bytes without truncation."""
    gta_dir = tmp_path / "GTA V Иван"
    gta_dir.mkdir()
    cmd_file = gta_dir / "commandline.txt"

    cp1251_text = "-argument=РусскийТекст -nobattleye\r\n"
    cmd_file.write_bytes(cp1251_text.encode("windows-1251"))

    ok = process_manager.set_nobattleye_enabled(str(gta_dir), False)
    assert ok is True
    assert cmd_file.is_file()
    after_disable = cmd_file.read_bytes()
    assert b"-nobattleye" not in after_disable
    assert "-argument=РусскийТекст".encode("windows-1251") in after_disable

    ok = process_manager.set_nobattleye_enabled(str(gta_dir), True)
    assert ok is True
    after_enable = cmd_file.read_bytes()
    assert b"-nobattleye" in after_enable
    assert "-argument=РусскийТекст".encode("windows-1251") in after_enable


def test_is_nobattleye_enabled_with_rlock_reentrancy(tmp_path: Path) -> None:
    """_commandline_lock is an RLock and allows re-entrant acquisition."""
    cmd_file = tmp_path / "commandline.txt"
    cmd_file.write_text("-nobattleye\n", encoding="utf-8")

    with process_manager._commandline_lock:
        assert process_manager.is_nobattleye_enabled(str(tmp_path)) is True


def test_commandline_lock_released_during_uac_elevation(tmp_path: Path) -> None:
    """_commandline_lock is not held while waiting on UAC elevation."""
    gta_dir = tmp_path / "gta"
    gta_dir.mkdir()
    cmd_file = gta_dir / "commandline.txt"
    cmd_file.write_text("-otherarg\n", encoding="utf-8")

    lock_held_during_elevation: bool | None = None

    def fake_elevated(path: str, enable: bool) -> bool:
        nonlocal lock_held_during_elevation
        acquired = commandline._commandline_lock.acquire(blocking=False)
        if acquired:
            commandline._commandline_lock.release()
            lock_held_during_elevation = False
        else:
            lock_held_during_elevation = True
        return True

    real_open = open

    def fake_open(file, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        if "w" in mode:
            raise PermissionError("Access denied")
        return real_open(file, *args, **kwargs)

    with (
        patch("builtins.open", side_effect=fake_open),
        patch(
            "core.game.commandline._elevated_set_nobattleye",
            side_effect=fake_elevated,
        ),
    ):
        success = commandline.set_nobattleye_enabled(str(gta_dir), True)
        assert success is True
        assert lock_held_during_elevation is False


def test_commandline_utf16_be_preserves_bom_when_toggling(tmp_path: Path) -> None:
    """UTF-16 BE commandline.txt preserves its leading BOM (FE FF) across read and toggle."""
    gta_dir = tmp_path / "gta_utf16be"
    gta_dir.mkdir()
    cmd_file = gta_dir / "commandline.txt"

    cmd_file.write_bytes(
        b"\xfe\xff" + "-nobattleye -width 1280\r\n".encode("utf-16-be")
    )
    assert commandline.is_nobattleye_enabled(str(gta_dir)) is True

    assert commandline.set_nobattleye_enabled(str(gta_dir), False) is True
    raw_after_disable = cmd_file.read_bytes()
    assert raw_after_disable.startswith(b"\xfe\xff")
    assert raw_after_disable[2:].decode("utf-16-be") == "-width 1280\r\n"

    assert commandline.set_nobattleye_enabled(str(gta_dir), True) is True
    raw_after_enable = cmd_file.read_bytes()
    assert raw_after_enable.startswith(b"\xfe\xff")
    assert "-nobattleye" in raw_after_enable[2:].decode("utf-16-be")


def test_inject_dll_recovers_when_remote_null_module_is_verified_loaded(
    tmp_path: Path,
) -> None:
    """STATUS_REMOTE_NULL (module_not_found) triggers immediate timeout=0 verification fallback."""
    dll_file = tmp_path / "YimMenu.dll"
    dll_file.write_bytes(b"MZ" + b"\x00" * 100)
    verify_calls: list[float] = []

    def fake_native_inject(pid: int, path: str) -> None:
        raise injector.InjectionError("module_not_found", "YimMenu.dll")

    def fake_verify(pid: int, path: str, timeout: float = 2.5) -> bool:
        verify_calls.append(timeout)
        return True

    assert (
        injector.inject_dll(
            1234,
            str(dll_file),
            pid_exists_func=lambda _p: True,
            get_dll_machine_func=lambda _p: injector.IMAGE_FILE_MACHINE_AMD64,
            native_inject_func=fake_native_inject,
            verify_func=fake_verify,
        )
        is True
    )
    assert verify_calls == [0.0]


def test_is_dll_loaded_in_process_uses_monotonic_clock() -> None:
    """Wall-clock jumps in time.time() must not prematurely expire is_dll_loaded_in_process."""
    enum_calls = 0

    def fake_enum(h_proc, modules, cb, cb_needed_ptr, flags):
        nonlocal enum_calls
        enum_calls += 1
        hmod_size = ctypes.sizeof(wintypes.HMODULE)
        cb_obj = ctypes.cast(cb_needed_ptr, ctypes.POINTER(wintypes.DWORD)).contents
        cb_obj.value = 1 * hmod_size
        return True

    def fake_get_name(h_proc, h_mod, buf, size):
        if enum_calls >= 2:
            buf.value = "C:\\path\\to\\YimMenu.dll"
            return len(buf.value)
        buf.value = "C:\\Windows\\System32\\ntdll.dll"
        return len(buf.value)

    monotonic_vals = iter([100.0, 100.1, 100.2, 100.3])
    wall_vals = iter([1000.0, 9999.0, 19999.0])

    with (
        patch("core.win32.injector.pid_exists", return_value=True),
        patch("core.win32.injector.kernel32.OpenProcess", return_value=123),
        patch("core.win32.injector.kernel32.CloseHandle"),
        patch("core.win32.injector.psapi.EnumProcessModulesEx", side_effect=fake_enum),
        patch(
            "core.win32.injector.psapi.GetModuleFileNameExW", side_effect=fake_get_name
        ),
        patch(
            "core.win32.injector.time.monotonic",
            side_effect=lambda: next(monotonic_vals),
        ),
        patch("core.win32.injector.time.time", side_effect=lambda: next(wall_vals)),
        patch("core.win32.injector.time.sleep"),
    ):
        assert (
            injector.is_dll_loaded_in_process(999, "YimMenu.dll", timeout=1.0) is True
        )
    assert enum_calls == 2


def test_commandline_enable_reads_file_only_once(tmp_path: Path) -> None:
    """_apply_nobattleye_direct opens commandline.txt at most once when enabling -nobattleye."""
    cmd_file = tmp_path / "commandline.txt"
    cmd_file.write_text("-width 1920\r\n", encoding="utf-8")

    read_opens = 0
    real_open = open

    def counting_open(file, *args, **kwargs):
        nonlocal read_opens
        mode = args[0] if args else kwargs.get("mode", "r")
        if os.path.abspath(str(file)) == str(cmd_file) and "r" in mode:
            read_opens += 1
        return real_open(file, *args, **kwargs)

    with patch("builtins.open", side_effect=counting_open):
        assert commandline.set_nobattleye_enabled(str(tmp_path), True) is True

    assert read_opens == 1
    assert "-nobattleye" in cmd_file.read_text(encoding="utf-8")
