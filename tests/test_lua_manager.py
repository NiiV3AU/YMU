"""Unit tests for Lua script management, path traversal guards, and cache clearing."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest

from core import lua_manager, maintenance
from core.menu_modes import MenuMode

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def lua_dirs(tmp_path: Path) -> tuple[str, str, str]:
    appdata_dir = str(tmp_path)
    scripts_dir = os.path.join(appdata_dir, "scripts")
    disabled_dir = os.path.join(scripts_dir, "disabled")
    return appdata_dir, scripts_dir, disabled_dir


def test_scripts_available(lua_dirs: tuple[str, str, str]) -> None:
    """scripts_available checks for existence of the edition AppData directory."""
    appdata_dir, _, _ = lua_dirs
    assert lua_manager.scripts_available(appdata_dir)
    non_existent = os.path.join(appdata_dir, "nonexistent")
    assert not lua_manager.scripts_available(non_existent)


def test_get_scripts_empty(lua_dirs: tuple[str, str, str]) -> None:
    """get_scripts returns empty lists when no .lua files exist."""
    _, scripts_dir, disabled_dir = lua_dirs
    os.makedirs(scripts_dir, exist_ok=True)
    res = lua_manager.get_scripts(scripts_dir, disabled_dir)
    assert res == {"enabled": [], "disabled": []}


def test_get_scripts_filters_and_strips_extension(
    lua_dirs: tuple[str, str, str],
) -> None:
    """get_scripts only picks .lua files, strips the extension, and sorts them."""
    _, scripts_dir, disabled_dir = lua_dirs
    os.makedirs(scripts_dir, exist_ok=True)
    os.makedirs(disabled_dir, exist_ok=True)

    with open(os.path.join(scripts_dir, "zebra.lua"), "w", encoding="utf-8") as f:
        f.write("-- lua")
    with open(os.path.join(scripts_dir, "alpha.lua"), "w", encoding="utf-8") as f:
        f.write("-- lua")
    with open(os.path.join(scripts_dir, "readme.txt"), "w", encoding="utf-8") as f:
        f.write("text file")

    with open(os.path.join(disabled_dir, "beta.lua"), "w", encoding="utf-8") as f:
        f.write("-- lua")
    with open(os.path.join(disabled_dir, ".gitkeep"), "w", encoding="utf-8") as f:
        f.write("")

    res = lua_manager.get_scripts(scripts_dir, disabled_dir)
    assert res["enabled"] == ["alpha", "zebra"]
    assert res["disabled"] == ["beta"]


def test_disable_and_enable_script(lua_dirs: tuple[str, str, str]) -> None:
    """Disabling moves file to disabled_dir, enabling moves it back."""
    _, scripts_dir, disabled_dir = lua_dirs
    os.makedirs(scripts_dir, exist_ok=True)
    script_file = os.path.join(scripts_dir, "myscript.lua")
    with open(script_file, "w", encoding="utf-8") as f:
        f.write("-- test")

    assert lua_manager.disable_script(scripts_dir, disabled_dir, "myscript")
    assert not os.path.exists(script_file)
    assert os.path.exists(os.path.join(disabled_dir, "myscript.lua"))

    assert lua_manager.enable_script(scripts_dir, disabled_dir, "myscript")
    assert os.path.exists(script_file)
    assert not os.path.exists(os.path.join(disabled_dir, "myscript.lua"))


def test_disable_non_existent_script(lua_dirs: tuple[str, str, str]) -> None:
    """Attempting to disable a missing script returns False cleanly."""
    _, scripts_dir, disabled_dir = lua_dirs
    os.makedirs(scripts_dir, exist_ok=True)
    assert not lua_manager.disable_script(scripts_dir, disabled_dir, "ghost")


def test_bulk_toggle_scripts(lua_dirs: tuple[str, str, str]) -> None:
    """bulk_toggle_scripts moves all scripts between active and disabled directories."""
    _, scripts_dir, disabled_dir = lua_dirs
    os.makedirs(scripts_dir, exist_ok=True)
    for name in ("s1.lua", "s2.lua", "s3.lua"):
        with open(os.path.join(scripts_dir, name), "w", encoding="utf-8") as f:
            f.write("-- lua")

    mock_mode = MagicMock(spec=MenuMode)
    mock_mode.scripts_dir = scripts_dir
    mock_mode.disabled_scripts_dir = disabled_dir

    moved = maintenance.bulk_toggle_scripts(mock_mode, disable=True)
    assert moved == 3
    assert len(os.listdir(disabled_dir)) == 3

    moved = maintenance.bulk_toggle_scripts(mock_mode, disable=False)
    assert moved == 3
    assert len(os.listdir(scripts_dir)) == 4  # 3 lua files + 1 disabled folder


def test_path_traversal_rejected(lua_dirs: tuple[str, str, str]) -> None:
    """Script names containing path separators or '..' must be rejected."""
    _, scripts_dir, disabled_dir = lua_dirs
    os.makedirs(scripts_dir, exist_ok=True)
    os.makedirs(disabled_dir, exist_ok=True)

    malicious_names = [
        "../../etc/passwd",
        "..\\outside",
        "sub/script",
        "sub\\script",
        ".",
        "..",
        "",
    ]
    for bad in malicious_names:
        assert not lua_manager.enable_script(scripts_dir, disabled_dir, bad)
        assert not lua_manager.disable_script(scripts_dir, disabled_dir, bad)


def test_move_oserror_returns_false_cleanly(
    lua_dirs: tuple[str, str, str],
) -> None:
    """Enabling or disabling a script returns False cleanly if shutil.move raises OSError."""
    _, scripts_dir, disabled_dir = lua_dirs
    os.makedirs(scripts_dir, exist_ok=True)
    os.makedirs(disabled_dir, exist_ok=True)

    active_file = os.path.join(scripts_dir, "dup.lua")
    disabled_file = os.path.join(disabled_dir, "dup.lua")
    with open(active_file, "w", encoding="utf-8") as f:
        f.write("-- active version")
    with open(disabled_file, "w", encoding="utf-8") as f:
        f.write("-- disabled version")

    with patch("core.lua_manager.shutil.move", side_effect=OSError("locked")):
        assert not lua_manager.disable_script(scripts_dir, disabled_dir, "dup")
        assert not lua_manager.enable_script(scripts_dir, disabled_dir, "dup")


def test_bulk_toggle_continues_when_single_move_fails(
    lua_dirs: tuple[str, str, str],
) -> None:
    """bulk_toggle_scripts logs and skips a file that fails to move while moving the rest."""
    _, scripts_dir, disabled_dir = lua_dirs
    os.makedirs(scripts_dir, exist_ok=True)
    os.makedirs(disabled_dir, exist_ok=True)

    with open(os.path.join(scripts_dir, "conflict.lua"), "w", encoding="utf-8") as f:
        f.write("-- active")
    with open(os.path.join(scripts_dir, "clean.lua"), "w", encoding="utf-8") as f:
        f.write("-- clean")

    mock_mode = MagicMock(spec=MenuMode)
    mock_mode.scripts_dir = scripts_dir
    mock_mode.disabled_scripts_dir = disabled_dir

    real_move = lua_manager.shutil.move

    def flaky_move(src: str, dst: str) -> str:
        if src.endswith("conflict.lua"):
            raise OSError("File in use")
        return real_move(src, dst)

    with patch("core.lua_manager.shutil.move", side_effect=flaky_move):
        moved = maintenance.bulk_toggle_scripts(mock_mode, disable=True)

    assert moved == 1
    assert os.path.exists(os.path.join(scripts_dir, "conflict.lua"))
    assert os.path.exists(os.path.join(disabled_dir, "clean.lua"))


def test_get_lua_files_handles_oserror() -> None:
    """_get_lua_files catches OSError if directory vanishes or denies permission."""
    with (
        patch("core.lua_manager.os.path.isdir", return_value=True),
        patch(
            "core.lua_manager.os.listdir", side_effect=PermissionError("Access denied")
        ),
    ):
        res = lua_manager._get_lua_files("C:\\fake\\scripts")
        assert res == []


def test_clear_legacy_cache(tmp_path: Path) -> None:
    """Legacy cache clearing deletes all *.bin files in cache/ subfolder."""
    appdata_dir = str(tmp_path)
    cache_dir = os.path.join(appdata_dir, "cache")
    os.makedirs(cache_dir, exist_ok=True)

    for name in ("offsets.bin", "patterns.bin", "settings.json"):
        with open(os.path.join(cache_dir, name), "w", encoding="utf-8") as f:
            f.write("data")

    mock_mode = MagicMock(spec=MenuMode)
    mock_mode.key = "legacy"
    mock_mode.appdata_dir = appdata_dir

    count, deleted = maintenance.clear_menu_caches(mock_mode)
    assert count == 2
    assert "offsets.bin" in deleted
    assert "patterns.bin" in deleted
    assert os.path.isfile(os.path.join(cache_dir, "settings.json"))


def test_clear_enhanced_cache(tmp_path: Path) -> None:
    """Enhanced cache clearing deletes specific .bin files directly in appdata dir."""
    appdata_dir = str(tmp_path)
    for name in ("pattern_cache.bin", "tunables.bin", "other.bin", "settings.json"):
        with open(os.path.join(appdata_dir, name), "w", encoding="utf-8") as f:
            f.write("data")

    mock_mode = MagicMock(spec=MenuMode)
    mock_mode.key = "enhanced"
    mock_mode.appdata_dir = appdata_dir

    count, deleted = maintenance.clear_menu_caches(mock_mode)
    assert count == 2
    assert "pattern_cache.bin" in deleted
    assert "tunables.bin" in deleted
    assert os.path.isfile(os.path.join(appdata_dir, "other.bin"))
    assert os.path.isfile(os.path.join(appdata_dir, "settings.json"))


def test_clear_menu_caches_handles_oserror(tmp_path: Path) -> None:
    """clear_menu_caches handles listdir OSError gracefully without crashing."""
    appdata_dir = str(tmp_path)
    cache_dir = os.path.join(appdata_dir, "cache")
    os.makedirs(cache_dir, exist_ok=True)

    mock_mode = MagicMock(spec=MenuMode)
    mock_mode.key = "legacy"
    mock_mode.appdata_dir = appdata_dir

    with patch("core.maintenance.os.listdir", side_effect=OSError("I/O error")):
        count, deleted = maintenance.clear_menu_caches(mock_mode)
        assert count == 0
        assert deleted == []


def test_clear_menu_caches_rejects_unknown_mode() -> None:
    """clear_menu_caches returns (0, []) cleanly on unrecognized mode.key."""
    bad_mode = MagicMock(spec=MenuMode)
    bad_mode.key = "unknown_edition"
    bad_mode.appdata_dir = "C:\\nonexistent"
    count, deleted = maintenance.clear_menu_caches(bad_mode)
    assert count == 0
    assert deleted == []
