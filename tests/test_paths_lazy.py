"""Tests for lazy runtime directory creation in core.paths."""

from pathlib import Path

from core import paths


def test_ensure_runtime_directories_creates_folders(tmp_path: Path) -> None:
    test_appdata = tmp_path / "appdata" / "YMU"
    test_local = tmp_path / "local" / "YMU"
    test_dll = test_local / "dll"
    test_lang = test_appdata / "lang"

    orig_appdata = paths.YMU_APPDATA_DIR
    orig_local = paths.YMU_LOCAL_DIR
    orig_dll = paths.YMU_DLL_DIR
    orig_lang = paths.YMU_LANG_DIR

    try:
        paths.YMU_APPDATA_DIR = str(test_appdata)
        paths.YMU_LOCAL_DIR = str(test_local)
        paths.YMU_DLL_DIR = str(test_dll)
        paths.YMU_LANG_DIR = str(test_lang)

        assert not test_appdata.exists()
        assert not test_local.exists()
        assert not test_dll.exists()
        assert not test_lang.exists()

        paths.ensure_runtime_directories()

        assert test_appdata.is_dir()
        assert test_local.is_dir()
        assert test_dll.is_dir()
        assert test_lang.is_dir()
    finally:
        paths.YMU_APPDATA_DIR = orig_appdata
        paths.YMU_LOCAL_DIR = orig_local
        paths.YMU_DLL_DIR = orig_dll
        paths.YMU_LANG_DIR = orig_lang
