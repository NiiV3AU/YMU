"""Unit tests for the modularized core.game subsystem (launcher, commandline)."""

import ctypes
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.config import get_config
from core.game.commandline import (
    ELEVATED_DISABLE_FLAG,
    ELEVATED_ENABLE_FLAG,
    _elevated_set_nobattleye,
    is_nobattleye_enabled,
    run_elevated_commandline_cli,
    set_nobattleye_enabled,
)
from core.game.launcher import (
    LauncherKind,
    get_gta_directory,
    invalidate_gta_dir_cache,
    launch_game,
    start_game_from_dir,
)
from core.menu_modes import MODES, get_mode
from core.win32.api import WAIT_TIMEOUT
from core.win32.process import explorer_path


@pytest.fixture(autouse=True)
def unelevated():
    """Pin the admin state so results do not depend on the test runner's rights."""
    with patch("core.game.launcher.is_admin", return_value=False) as mock_admin:
        yield mock_admin


def test_launcher_kinds() -> None:
    assert LauncherKind.STEAM == "steam"
    assert LauncherKind.EPIC == "epic"
    assert LauncherKind.ROCKSTAR == "rockstar"
    assert LauncherKind.CUSTOM == "custom"


def test_launch_game_steam() -> None:
    mode = get_mode("legacy")
    with patch("os.startfile") as mock_open:
        res = launch_game(LauncherKind.STEAM, mode)
        assert "Launch command sent" in res
        mock_open.assert_called_once_with(mode.steam_uri)


@pytest.mark.parametrize(
    ("mode_key", "app_id"),
    [
        ("legacy", "9d2d0eb64d5c44529cece33fe2a46482"),
        ("enhanced", "8769e24080ea413b8ebca3f1b8c50951"),
    ],
)
def test_launch_game_epic_opens_the_selected_edition(
    mode_key: str, app_id: str
) -> None:
    """Epic sells both editions as separate products with their own app ID."""
    with patch("os.startfile") as mock_open:
        res = launch_game(LauncherKind.EPIC, get_mode(mode_key))
    assert "Launch command sent" in res
    mock_open.assert_called_once()
    assert mock_open.call_args.args[0].endswith(f"{app_id}?action=launch&silent=true")


def test_store_uri_that_cannot_be_opened_reports_launch_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No web browser may take over a store link that Windows refuses to open."""
    monkeypatch.setenv("BROWSER", "C:\\Tools\\browser.exe")
    with (
        patch("os.startfile", side_effect=OSError(1155, "No application")) as mock_open,
        patch("subprocess.Popen") as mock_popen,
        pytest.raises(RuntimeError, match=r"^launch_failed$"),
    ):
        launch_game(LauncherKind.STEAM, get_mode("legacy"))
    mock_open.assert_called_once()
    mock_popen.assert_not_called()


def test_launch_game_custom_missing_dir() -> None:
    mode = get_mode("legacy")
    with pytest.raises(FileNotFoundError, match="custom_path_invalid"):
        launch_game(LauncherKind.CUSTOM, mode, custom_dir="Z:\\NonExistentPath")


def test_launch_game_unhandled() -> None:
    mode = get_mode("legacy")
    with pytest.raises(ValueError, match="Unhandled launcher"):
        launch_game("unknown_store", mode)


def test_start_game_from_dir_success(tmp_path: Path) -> None:
    mode = get_mode("legacy")
    exe_file = tmp_path / "PlayGTAV.exe"
    exe_file.touch()

    with patch("os.startfile") as mock_start:
        res = start_game_from_dir(str(tmp_path), mode)
        assert res == "Success"
        mock_start.assert_called_once_with(str(exe_file))


def test_elevated_ymu_launches_game_and_store_through_shell(
    tmp_path: Path, unelevated: MagicMock
) -> None:
    """An elevated YMU must never hand its administrator token to the game."""
    unelevated.return_value = True
    mode = get_mode("legacy")
    exe_file = tmp_path / "PlayGTAV.exe"
    exe_file.touch()

    with (
        patch("os.startfile") as mock_start,
        patch("core.win32.process.subprocess.Popen") as mock_popen,
    ):
        assert start_game_from_dir(str(tmp_path), mode) == "Success"
        launch_game(LauncherKind.STEAM, mode)

    mock_start.assert_not_called()
    targets = [call.args[0] for call in mock_popen.call_args_list]
    assert targets == [
        f'"{explorer_path()}" "{exe_file}"',
        f'"{explorer_path()}" "{mode.steam_uri}"',
    ]


def test_explorer_path_ignores_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SystemRoot", "C:\\Planted")
    monkeypatch.setenv("windir", "C:\\Planted")
    assert os.path.isfile(explorer_path())
    assert "planted" not in explorer_path().lower()


def test_start_game_from_dir_no_exe(tmp_path: Path) -> None:
    mode = get_mode("legacy")
    with pytest.raises(FileNotFoundError, match="no_exe_found"):
        start_game_from_dir(str(tmp_path), mode)


@pytest.mark.parametrize(
    ("files", "usable_for"),
    [
        (["PlayGTAV.exe", "GTA5.exe"], {"legacy"}),
        (["PlayGTAV.exe", "GTA5_Enhanced.exe"], {"enhanced"}),
        (["GTA5.exe", "GTA5_Enhanced.exe"], {"legacy", "enhanced"}),
        (["PlayGTAV.exe"], {"legacy", "enhanced"}),
    ],
)
def test_custom_folder_of_the_other_edition_is_not_used(
    tmp_path: Path, files: list[str], usable_for: set[str]
) -> None:
    for name in files:
        (tmp_path / name).touch()
    get_config().set("paths.gta_dir", str(tmp_path))
    with (
        patch("core.game.launcher.find_gta_pid", return_value=None),
        patch("core.menu_modes.get_install_dir", return_value=None),
        patch("os.startfile") as mock_start,
    ):
        for mode in MODES.values():
            mock_start.reset_mock()
            if mode.key in usable_for:
                assert get_gta_directory(mode) == str(tmp_path)
                launch_game(LauncherKind.CUSTOM, mode, str(tmp_path))
                mock_start.assert_called_once()
            else:
                assert get_gta_directory(mode) is None
                with pytest.raises(FileNotFoundError, match="no_exe_found"):
                    launch_game(LauncherKind.CUSTOM, mode, str(tmp_path))
                mock_start.assert_not_called()


def test_get_gta_directory_and_invalidation() -> None:
    invalidate_gta_dir_cache()
    mode = get_mode("legacy")

    with (
        patch("core.config.get_config") as mock_cfg,
        patch("core.game.launcher.find_gta_pid", return_value=None),
        patch("core.menu_modes.get_install_dir", return_value="C:\\FakeGTA"),
        patch("os.path.isdir", return_value=True),
    ):
        mock_cfg.return_value.get_gta_dir.return_value = None
        mock_cfg.return_value.get_mode_key.return_value = "legacy"
        mock_cfg.return_value.get.return_value = None
        d1 = get_gta_directory(mode)
        assert d1 == "C:\\FakeGTA"

        # Second call should hit the cache without calling get_install_dir again
        with patch("core.menu_modes.get_install_dir") as mock_inst:
            d2 = get_gta_directory(mode)
            assert d2 == "C:\\FakeGTA"
            mock_inst.assert_not_called()

        invalidate_gta_dir_cache()


def test_get_gta_directory_prefers_running_game_over_cache(tmp_path: Path) -> None:
    mode = get_mode("legacy")
    registry_dir = tmp_path / "registry"
    running_dir = tmp_path / "running"
    registry_dir.mkdir()
    running_dir.mkdir()
    exe = running_dir / "GTA5.exe"
    exe.touch()

    invalidate_gta_dir_cache()
    with (
        patch("core.game.launcher.get_config") as mock_cfg,
        patch("core.game.launcher.find_gta_pid", return_value=None) as mock_pid,
        patch("core.game.launcher._get_process_image_path", return_value=str(exe)),
        patch("core.menu_modes.get_install_dir", return_value=str(registry_dir)),
    ):
        mock_cfg.return_value.get_gta_dir.return_value = None
        assert get_gta_directory(mode) == str(registry_dir)

        mock_pid.return_value = 4242
        assert get_gta_directory(mode) == str(running_dir)

        mock_pid.return_value = None
        assert get_gta_directory(mode) == str(running_dir)
    invalidate_gta_dir_cache()


def test_cache_can_be_cleared_while_the_cached_folder_does_not_answer(
    tmp_path: Path,
) -> None:
    """The GUI thread clears the cache and must not wait for a sleeping disk."""
    mode = get_mode("legacy")
    waiting, answer = threading.Event(), threading.Event()
    isdir = os.path.isdir

    def slow_isdir(path: str) -> bool:
        if threading.current_thread() is not threading.main_thread():
            waiting.set()
            answer.wait(5)
        return isdir(path)

    with (
        patch("core.game.launcher.find_gta_pid", return_value=None),
        patch("core.menu_modes.get_install_dir", return_value=str(tmp_path)),
    ):
        assert get_gta_directory(mode) == str(tmp_path)
        with patch("os.path.isdir", side_effect=slow_isdir):
            lookup = threading.Thread(target=get_gta_directory, args=(mode,))
            lookup.start()
            assert waiting.wait(2)
            clear = threading.Thread(target=invalidate_gta_dir_cache)
            clear.start()
            clear.join(1)
            blocked = clear.is_alive()
            answer.set()
            lookup.join(5)
            clear.join(5)
    assert not blocked


def test_commandline_nobattleye_roundtrip(tmp_path: Path) -> None:
    gta_dir = str(tmp_path)
    assert is_nobattleye_enabled(gta_dir) is False

    assert set_nobattleye_enabled(gta_dir, enable=True) is True
    assert is_nobattleye_enabled(gta_dir) is True

    assert set_nobattleye_enabled(gta_dir, enable=False) is True
    assert is_nobattleye_enabled(gta_dir) is False


def test_disabling_without_the_flag_writes_nothing(tmp_path: Path) -> None:
    target = tmp_path / "commandline.txt"
    target.write_bytes(b"\xef\xbb\xbf-a -b")
    elevate = MagicMock(return_value=False)
    with patch(
        "core.game.commandline._write_temp_and_replace", side_effect=PermissionError
    ):
        assert set_nobattleye_enabled(str(tmp_path), False, elevated_func=elevate)
    elevate.assert_not_called()
    assert target.read_bytes() == b"\xef\xbb\xbf-a -b"


def test_elevated_cli_ignores_normal_flags() -> None:
    assert run_elevated_commandline_cli([]) is None
    assert run_elevated_commandline_cli(["--wait-for-pid", "1234"]) is None


def test_elevated_cli_enable_and_disable_roundtrip(tmp_path: Path) -> None:
    dst = tmp_path / "commandline.txt"
    own_args = b"-argument=\xd0\xa2\xd0\xb5\xd1\x81\xd1\x82\r\n"
    dst.write_bytes(own_args)
    enable = [ELEVATED_ENABLE_FLAG, "--target", str(dst)]
    disable = [ELEVATED_DISABLE_FLAG, "--target", str(dst)]

    assert run_elevated_commandline_cli(enable) == 0
    assert dst.read_bytes() == own_args + b"-nobattleye\r\n"
    assert run_elevated_commandline_cli(disable) == 0
    assert dst.read_bytes() == own_args

    dst.unlink()
    assert run_elevated_commandline_cli(enable) == 0
    assert dst.read_bytes() == b"-nobattleye\n"
    assert run_elevated_commandline_cli(disable) == 0
    assert not dst.exists()
    assert run_elevated_commandline_cli(disable) == 0


def test_elevated_cli_rejects_unsafe_targets_and_bad_args(tmp_path: Path) -> None:
    target = tmp_path / "commandline.txt"
    evil = tmp_path / "evil.dll"
    rejected = [
        [ELEVATED_ENABLE_FLAG],
        [ELEVATED_ENABLE_FLAG, "--target"],
        [ELEVATED_ENABLE_FLAG, "--target", ""],
        [ELEVATED_ENABLE_FLAG, "--target", "C:\\a\x00\\commandline.txt"],
        [ELEVATED_ENABLE_FLAG, "--target", str(evil)],
        [ELEVATED_DISABLE_FLAG, "--target", str(evil)],
        [ELEVATED_ENABLE_FLAG, "--target", str(tmp_path / "no" / "commandline.txt")],
        [ELEVATED_ENABLE_FLAG, "--source", str(evil), "--target", str(target)],
        [ELEVATED_DISABLE_FLAG, "--target", str(target), "--extra", "1"],
    ]
    for argv in rejected:
        assert run_elevated_commandline_cli(argv) == 2, argv
    assert list(tmp_path.iterdir()) == []


def test_elevated_cli_rejects_oversized_commandline(tmp_path: Path) -> None:
    target = tmp_path / "commandline.txt"
    target.write_bytes(b"x" * (1024 * 1024 + 1))
    argv = [ELEVATED_ENABLE_FLAG, "--target", str(target)]
    assert run_elevated_commandline_cli(argv) == 2


def test_undecodable_commandline_is_left_alone(tmp_path: Path) -> None:
    target = tmp_path / "commandline.txt"
    raw = b"\xff\xfe" + "-width 1\r\n".encode("utf-16-le") + b"-nobattleye\r\n"
    target.write_bytes(raw)
    elevate = MagicMock(return_value=False)

    assert is_nobattleye_enabled(str(tmp_path)) is False
    for enable in (True, False):
        assert not set_nobattleye_enabled(str(tmp_path), enable, elevated_func=elevate)
    elevate.assert_not_called()
    assert target.read_bytes() == raw


def test_elevated_cli_reports_failure_without_write_access(tmp_path: Path) -> None:
    argv = [ELEVATED_ENABLE_FLAG, "--target", str(tmp_path / "commandline.txt")]
    with patch(
        "core.game.commandline._write_temp_and_replace", side_effect=PermissionError
    ):
        assert run_elevated_commandline_cli(argv) == 1


@pytest.mark.parametrize(
    ("before", "enable", "after"),
    [
        (b"-width 1\r\n", True, b"-width 1\r\n-nobattleye\r\n"),
        (b"-width 1\r\n-nobattleye\r\n", False, b"-width 1\r\n"),
        (b"-nobattleye\r\n", False, None),
    ],
)
def test_read_only_commandline_changes_without_elevation(
    tmp_path: Path, before: bytes, enable: bool, after: bytes | None
) -> None:
    target = tmp_path / "commandline.txt"
    target.write_bytes(before)
    target.chmod(stat.S_IREAD)
    elevate = MagicMock(return_value=False)
    try:
        assert set_nobattleye_enabled(str(tmp_path), enable, elevated_func=elevate)
        elevate.assert_not_called()
        assert [p.name for p in tmp_path.iterdir()] == (
            ["commandline.txt"] if after is not None else []
        )
        if after is not None:
            assert target.read_bytes() == after
            assert not target.stat().st_mode & stat.S_IWRITE
    finally:
        if target.exists():
            target.chmod(stat.S_IWRITE)


def test_read_only_attribute_survives_a_refused_replace(tmp_path: Path) -> None:
    target = tmp_path / "commandline.txt"
    target.write_bytes(b"-width 1\r\n")
    target.chmod(stat.S_IREAD)
    try:
        with patch("core.game.commandline.os.replace", side_effect=PermissionError):
            assert not set_nobattleye_enabled(
                str(tmp_path), True, elevated_func=lambda _path, _enable: False
            )
        assert not target.stat().st_mode & stat.S_IWRITE
        assert [p.name for p in tmp_path.iterdir()] == ["commandline.txt"]
    finally:
        target.chmod(stat.S_IWRITE)


def test_elevated_toggle_uses_self_elevation_and_restore_nuitka_env(
    tmp_path: Path,
) -> None:
    target = tmp_path / "commandline.txt"

    def invoke_mocked(action, side_effect) -> tuple[bool, dict[str, object]]:
        captured: dict[str, object] = {}

        def fake_shell_execute(ptr: object) -> bool:
            sei = ctypes.cast(ptr, ctypes.POINTER(type(ptr._obj))).contents  # type: ignore[attr-defined]
            captured["lpVerb"] = sei.lpVerb
            captured["lpFile"] = sei.lpFile
            captured["lpParameters"] = sei.lpParameters
            captured["env_during_call"] = os.environ.get("NUITKA_ONEFILE_TEST")
            sei.hProcess = 1234
            side_effect()
            return True

        def fake_get_exit_code(_h: object, code_ptr: object) -> int:
            code_ptr._obj.value = 0  # type: ignore[attr-defined]
            return 1

        with (
            patch(
                "core.win32.api.shell32.ShellExecuteExW",
                side_effect=fake_shell_execute,
            ),
            patch("core.win32.api.kernel32.WaitForSingleObject", return_value=0),
            patch(
                "core.win32.api.kernel32.GetExitCodeProcess",
                side_effect=fake_get_exit_code,
            ),
            patch("core.win32.api.kernel32.CloseHandle"),
        ):
            return action(), captured

    os.environ["NUITKA_ONEFILE_TEST"] = "parent_val"
    try:
        ok, write_cap = invoke_mocked(
            lambda: _elevated_set_nobattleye(str(target), True),
            lambda: target.write_bytes(b"-nobattleye\r\n"),
        )
        assert ok is True
        assert os.environ.get("NUITKA_ONEFILE_TEST") == "parent_val"
        assert write_cap["env_during_call"] is None
        assert write_cap["lpVerb"] == "runas"
        lp_params = str(write_cap["lpParameters"])
        assert "powershell" not in str(write_cap["lpFile"]).lower()
        assert "powershell" not in lp_params.lower()
        assert "-encodedcommand" not in lp_params.lower()
        assert ELEVATED_ENABLE_FLAG in lp_params

        ok_del, del_cap = invoke_mocked(
            lambda: _elevated_set_nobattleye(str(target), False),
            target.unlink,
        )
        assert ok_del is True
        assert os.environ.get("NUITKA_ONEFILE_TEST") == "parent_val"
        assert del_cap["env_during_call"] is None
        assert del_cap["lpVerb"] == "runas"
        del_params = str(del_cap["lpParameters"])
        assert "powershell" not in del_params.lower()
        assert "-encodedcommand" not in del_params.lower()
        assert ELEVATED_DISABLE_FLAG in del_params
    finally:
        os.environ.pop("NUITKA_ONEFILE_TEST", None)


def test_slow_elevated_child_is_not_terminated(tmp_path: Path) -> None:
    """hProcess is the onefile bootstrap; ending it would not stop the writing child."""

    def fake_shell_execute(ptr: object) -> bool:
        ptr._obj.hProcess = 1234  # type: ignore[attr-defined]
        return True

    with (
        patch("core.win32.api.shell32.ShellExecuteExW", side_effect=fake_shell_execute),
        patch(
            "core.win32.api.kernel32.WaitForSingleObject", return_value=WAIT_TIMEOUT
        ) as wait,
        patch("core.win32.api.kernel32.TerminateProcess") as terminate,
        patch("core.win32.api.kernel32.CloseHandle"),
    ):
        assert not _elevated_set_nobattleye(str(tmp_path / "commandline.txt"), True)
    assert wait.call_args.args[1] >= 60_000
    terminate.assert_not_called()


def test_main_entrypoint_executes_elevated_cli_without_gui(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    main_py = repo_root / "src" / "main.py"
    dst_file = tmp_path / "commandline.txt"

    res = subprocess.run(
        [
            sys.executable,
            str(main_py),
            ELEVATED_ENABLE_FLAG,
            "--target",
            str(dst_file),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert res.returncode == 0
    assert dst_file.read_bytes() == b"-nobattleye\n"

    res_del = subprocess.run(
        [
            sys.executable,
            str(main_py),
            ELEVATED_DISABLE_FLAG,
            "--target",
            str(dst_file),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert res_del.returncode == 0
    assert not dst_file.exists()
