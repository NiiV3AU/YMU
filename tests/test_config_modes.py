"""Unit tests for YMU configuration (core/config.py), settings.py, and MenuMode definitions (core/menu_modes.py)."""

import builtins
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from core import menu_modes, process_manager, settings
from core.config import CONFIG_VERSION, DEFAULTS, YmuConfig
from core.menu_modes import ENHANCED, LEGACY, get_mode


def test_default_config_creation(tmp_path: Path) -> None:
    """When no config file exists, YmuConfig creates one with default values."""
    config_file = str(tmp_path / "config.json")
    cfg = YmuConfig(config_path=config_file)
    assert os.path.isfile(config_file)
    assert cfg.get("theme") == "dark"
    assert cfg.get("locale") == "en_US"
    assert cfg.get("mode") == "legacy"
    assert cfg.get("config_version") == CONFIG_VERSION
    assert cfg.get("inject.auto_close") is False
    assert cfg.get("inject.sound_feedback") is True


def test_get_and_set_nested(tmp_path: Path) -> None:
    """Setting and getting nested keys via dot notation works and persists to disk."""
    config_file = str(tmp_path / "config.json")
    cfg = YmuConfig(config_path=config_file)
    cfg.set("paths.gta_dir", r"C:\Games\GTA V")
    assert cfg.get("paths.gta_dir") == r"C:\Games\GTA V"

    with open(config_file, encoding="utf-8") as f:
        disk_data = json.load(f)
    assert disk_data["paths"]["gta_dir"] == r"C:\Games\GTA V"


def test_changed_signal_emitted(tmp_path: Path) -> None:
    """The changed signal is emitted when a value is set."""
    config_file = str(tmp_path / "config.json")
    cfg = YmuConfig(config_path=config_file)
    received: list[tuple[str, object]] = []
    cfg.changed.connect(lambda key, val: received.append((key, val)))

    cfg.set("theme", "light")
    assert received == [("theme", "light")]


def test_null_optional_paths_do_not_reset_config(tmp_path: Path) -> None:
    """Configs with unset (null) gta_dir/custom_dll keep locale, theme, and mode."""
    config_file = str(tmp_path / "config.json")
    seed = {
        "config_version": CONFIG_VERSION,
        "theme": "light",
        "locale": "de_DE",
        "mode": "enhanced",
        "mode_user_set": True,
        "paths": {"gta_dir": None, "custom_dll": None},
        "inject": {
            "launcher": None,
            "dll_choice": None,
            "auto_close": False,
            "sound_feedback": True,
        },
    }
    with open(config_file, "w", encoding="utf-8") as f:
        json.dump(seed, f)
    cfg = YmuConfig(config_path=config_file)
    assert cfg.get("locale") == "de_DE"
    assert cfg.get("theme") == "light"
    assert cfg.get("mode") == "enhanced"
    assert cfg.get("mode_user_set") is True
    assert not os.path.exists(config_file + ".bak")


def test_write_failure_emits_save_failed_and_rolls_back(tmp_path: Path) -> None:
    """When disk write fails, save_failed is emitted and in-memory state is rolled back."""
    config_file = str(tmp_path / "config.json")
    cfg = YmuConfig(config_path=config_file)
    assert cfg.get("theme") == "dark"

    failures: list[tuple[str, str]] = []
    changes: list[tuple[str, object]] = []
    cfg.save_failed.connect(lambda key, msg: failures.append((key, msg)))
    cfg.changed.connect(lambda key, val: changes.append((key, val)))

    with patch.object(cfg, "_write_locked", return_value=False):
        res = cfg.set("theme", "light")

    assert res is False
    assert len(failures) == 1
    assert failures[0][0] == "theme"
    assert len(changes) == 0
    assert cfg.get("theme") == "dark"


def test_corrupt_config_recovery(tmp_path: Path) -> None:
    """Corrupt JSON is backed up to .bak and reset to clean defaults."""
    config_file = str(tmp_path / "config.json")
    with open(config_file, "w", encoding="utf-8") as f:
        f.write("{ invalid json syntax ...")

    cfg = YmuConfig(config_path=config_file)
    assert cfg.get("theme") == "dark"
    assert os.path.isfile(config_file + ".bak")


def test_config_unicode_decode_error_backs_up_and_resets(tmp_path: Path) -> None:
    """Invalid UTF-8 bytes in config.json must not crash YmuConfig._load."""
    cfg_path = str(tmp_path / "config.json")
    with open(cfg_path, "wb") as f:
        f.write(b'{"theme": "dark", "locale": "de_\xff\xfe"}')

    cfg = YmuConfig(cfg_path)
    assert cfg.get("theme") == "dark"
    assert os.path.isfile(cfg_path + ".bak")


def test_migration_merges_missing_keys(tmp_path: Path) -> None:
    """Legacy flat config without new sections gets updated with missing defaults."""
    config_file = str(tmp_path / "config.json")
    old_data = {
        "config_version": 1,
        "theme": "light",
        "locale": "de_DE",
    }
    with open(config_file, "w", encoding="utf-8") as f:
        json.dump(old_data, f)

    cfg = YmuConfig(config_path=config_file)
    assert cfg.get("theme") == "light"
    assert cfg.get("locale") == "de_DE"
    assert cfg.get("inject.sound_feedback") is True
    assert cfg.get("config_version") == CONFIG_VERSION


@pytest.mark.parametrize(
    ("dot_key", "bad_value"),
    [
        ("theme", []),
        ("theme", {}),
        ("theme", 5),
        ("theme", True),
        ("locale", []),
        ("locale", {}),
        ("locale", 5),
        ("locale", True),
        ("mode", []),
        ("mode", {}),
        ("mode", 5),
        ("mode", True),
        ("paths", []),
        ("paths", 5),
        ("paths", True),
        ("paths.gta_dir", {"truthy": 1}),
        ("paths.gta_dir", [1, 2]),
        ("paths.gta_dir", 5),
        ("paths.gta_dir", True),
        ("paths.custom_dll", {"truthy": 1}),
        ("paths.custom_dll", [1, 2]),
        ("paths.custom_dll", 5),
        ("paths.custom_dll", True),
    ],
)
def test_wrong_typed_keys_backed_up_and_defaulted(
    tmp_path: Path, dot_key: str, bad_value: object
) -> None:
    """Wrong-typed keys are backed up and restored to their default values."""
    cfg_path = str(tmp_path / "config.json")
    bak_path = cfg_path + ".bak"

    if "." in dot_key:
        p, c = dot_key.split(".")
        payload = {"config_version": 1, p: {c: bad_value}}
    else:
        payload = {"config_version": 1, dot_key: bad_value}

    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(payload, f)

    cfg = YmuConfig(config_path=cfg_path)
    assert os.path.isfile(bak_path)
    assert cfg.get("theme") == DEFAULTS["theme"]
    assert cfg.get("locale") == DEFAULTS["locale"]
    assert cfg.get("mode") == DEFAULTS["mode"]
    assert cfg.get("paths.gta_dir") == DEFAULTS["paths"]["gta_dir"]


def test_invalid_key_does_not_reset_valid_settings(tmp_path: Path) -> None:
    """One malformed entry must not discard unrelated, valid user settings."""
    cfg_path = str(tmp_path / "config.json")
    seed = {
        "config_version": CONFIG_VERSION,
        "theme": "light",
        "locale": "de_DE",
        "mode": "enhanced",
        "mode_user_set": True,
        "paths": {
            "gta_dir": r"D:\Games\GTA V",
            "custom_dll": r"D:\Tools\Menu.dll",
        },
        "inject": {
            "launcher": "steam",
            "dll_choice": "custom",
            "auto_close": "yes",
            "sound_feedback": False,
        },
    }
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(seed, f)

    cfg = YmuConfig(config_path=cfg_path)

    assert os.path.isfile(cfg_path + ".bak")
    assert cfg.get("theme") == "light"
    assert cfg.get("locale") == "de_DE"
    assert cfg.get("mode") == "enhanced"
    assert cfg.get("mode_user_set") is True
    assert cfg.get("paths.gta_dir") == r"D:\Games\GTA V"
    assert cfg.get("paths.custom_dll") == r"D:\Tools\Menu.dll"
    assert cfg.get("inject.launcher") == "steam"
    assert cfg.get("inject.dll_choice") == "custom"
    assert cfg.get("inject.sound_feedback") is False
    assert cfg.get("inject.auto_close") is DEFAULTS["inject"]["auto_close"]


def test_settings_unicode_decode_error_mbcs_fallback(tmp_path: Path) -> None:
    """Non-UTF8 JSON falls back to mbcs; unparsable JSON returns None safely."""
    settings_path = str(tmp_path / "settings.json")
    with open(settings_path, "wb") as f:
        f.write(b'{"lua": {"auto": "\xff\xfe"}}')

    data = settings._read_json_safely(settings_path)
    assert data is not None

    corrupt_path = str(tmp_path / "corrupt.json")
    with open(corrupt_path, "wb") as f:
        f.write(b'{"bad": \xff\xfe')
    assert settings._read_json_safely(corrupt_path) is None


def test_mbcs_encoded_settings_json_loads_successfully(tmp_path: Path) -> None:
    """CP1252/ANSI encoded settings.json loads via mbcs fallback without creating a spurious .bak."""
    settings_file = str(tmp_path / "settings.json")
    content_dict = {"general": {"user_note": "café", "value": 42}}
    raw_ansi = json.dumps(content_dict).encode("cp1252")
    with open(settings_file, "wb") as f:
        f.write(raw_ansi)

    val = settings.get_setting("general.value", settings_file=settings_file)
    assert val == 42
    assert not os.path.exists(settings_file + ".bak")


def test_set_setting_corrupt_v2_refuses_write(tmp_path: Path) -> None:
    """When create_if_missing=False, a corrupt file must not be overwritten with an empty schema."""
    settings_path = str(tmp_path / "settings.json")
    with open(settings_path, "wb") as f:
        f.write(b'{"lua": {"enable_auto_reload": true, truncated...')

    res = settings.set_setting(
        "lua.enable_auto_reload_changed_scripts",
        False,
        settings_file=settings_path,
        create_if_missing=False,
    )
    assert res is False
    assert os.path.isfile(settings_path + ".bak")


def test_set_setting_refuses_to_overwrite_corrupt_file(tmp_path: Path) -> None:
    """Writing a setting refuses to wipe corrupt settings JSON, preserving data for manual recovery."""
    settings_file = str(tmp_path / "settings.json")
    with open(settings_file, "w", encoding="utf-8") as f:
        f.write("{ invalid json corrupted content")

    result = settings.set_setting("test_key", "test_value", settings_file=settings_file)
    assert result is False

    with open(settings_file, encoding="utf-8") as f:
        content = f.read()
    assert content == "{ invalid json corrupted content"


def test_write_yim_setting_failure_reverts_toggle(
    qtbot, dark_theme, worker_manager, loc_manager
) -> None:
    """Failed settings writes notify via AppBus and revert toggle with QSignalBlocker."""
    from PySide6.QtWidgets import QCheckBox

    from ui.app_bus import AppBus
    from ui.pages.settings.base_card import SettingsCard

    bus = AppBus()
    notifications: list[str] = []
    bus.notify_requested.connect(
        lambda _title, _msg, icon_type="info", **_kw: notifications.append(icon_type)
    )
    mock_mode = SimpleNamespace(key="legacy", settings_file="dummy.json")
    card = SettingsCard(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: mock_mode,  # type: ignore[arg-type]
        app_bus=bus,
    )
    qtbot.addWidget(card)

    toggle = QCheckBox(card)
    toggle.setChecked(True)
    reverted_signals: list[bool] = []
    toggle.toggled.connect(reverted_signals.append)

    with patch(
        "ui.pages.settings.base_card.settings_manager.set_setting", return_value=False
    ):
        ok = card._write_yim_setting(
            "lua.enable_auto_reload_changed_scripts",
            True,
            toggle=toggle,
        )

    assert ok is False
    assert notifications == ["error"]
    assert toggle.isChecked() is False
    assert reverted_signals == []


def test_get_mode_legacy_and_enhanced() -> None:
    """get_mode returns accurate LEGACY and ENHANCED singletons and falls back on unknown keys."""
    mode_leg = get_mode("legacy")
    assert mode_leg == LEGACY
    assert mode_leg.key == "legacy"
    assert mode_leg.display_name == "YimMenu (Legacy)"
    assert mode_leg.dll_name == "YimMenu.dll"
    assert mode_leg.repo == "Mr-X-GTA/YimMenu"
    assert "gta5.exe" in mode_leg.target_executables
    assert mode_leg.scripts_dir.endswith("scripts")
    assert mode_leg.disabled_scripts_dir.endswith("disabled")

    mode_enh = get_mode("enhanced")
    assert mode_enh == ENHANCED
    assert mode_enh.key == "enhanced"
    assert mode_enh.display_name == "YimMenuV2 (Enhanced)"
    assert mode_enh.dll_name == "YimMenuV2.dll"
    assert mode_enh.repo == "YimMenu/YimMenuV2"
    assert "gta5_enhanced.exe" in mode_enh.target_executables

    for bad_key in ("unknown_edition", "totally_bogus_key", [], {}, 5, True, None):
        assert get_mode(bad_key) == LEGACY  # type: ignore[arg-type]


def test_get_gta_directory_wrong_typed_custom_dir() -> None:
    """process_manager.get_gta_directory ignores non-string paths.gta_dir values cleanly."""
    for bad_val in ({"truthy": "dict"}, [1, 2], 5, True):
        with patch("core.config.get_config") as mock_get_cfg:
            cfg_mock = MagicMock()
            cfg_mock.get.side_effect = lambda k, default=None, _v=bad_val: (
                _v if k == "paths.gta_dir" else default
            )
            cfg_mock.get_gta_dir.side_effect = lambda _v=bad_val: (
                _v if isinstance(_v, str) else None
            )
            mock_get_cfg.return_value = cfg_mock
            dummy_mode = SimpleNamespace(
                key="legacy",
                target_executables=["GTA5.exe"],
                registry_subkeys=[],
            )
            with (
                patch("core.game.launcher.find_gta_pid", return_value=None),
                patch("core.menu_modes.get_install_dir", return_value=None),
            ):
                res = process_manager.get_gta_directory(dummy_mode)
                assert res is None


def test_menu_modes_get_install_dir_type_guard() -> None:
    """get_install_dir handles non-string registry values (e.g. REG_DWORD) without AttributeError."""
    mode = SimpleNamespace(
        display_name="Test",
        registry_subkeys=["SOFTWARE\\Test"],
        key="test",
    )
    with (
        patch("winreg.OpenKey"),
        patch("winreg.QueryValueEx", return_value=(12345, 4)),
    ):
        assert menu_modes.get_install_dir(mode) is None  # type: ignore[arg-type]


def test_config_typed_accessors(tmp_path: Path) -> None:
    """Typed accessor methods correctly retrieve and store typed config values."""
    config_file = str(tmp_path / "config.json")
    cfg = YmuConfig(config_path=config_file)

    assert cfg.get_theme() == "dark"
    cfg.set_theme("light")
    assert cfg.get_theme() == "light"

    assert cfg.get_locale() == "en_US"
    cfg.set_locale("de_DE")
    assert cfg.get_locale() == "de_DE"

    assert cfg.get_mode_key() == "legacy"
    cfg.set_mode_key("enhanced")
    assert cfg.get_mode_key() == "enhanced"

    assert cfg.get_mode_user_set() is False
    cfg.set_mode_user_set(True)
    assert cfg.get_mode_user_set() is True

    assert cfg.get_gta_dir() is None
    cfg.set_gta_dir(r"C:\Games\GTA5")
    assert cfg.get_gta_dir() == r"C:\Games\GTA5"

    assert cfg.get_custom_dll() is None
    cfg.set_custom_dll(r"C:\Mods\menu.dll")
    assert cfg.get_custom_dll() == r"C:\Mods\menu.dll"

    assert cfg.get_launcher() is None
    cfg.set_launcher("steam")
    assert cfg.get_launcher() == "steam"

    assert cfg.get_dll_choice() is None
    cfg.set_dll_choice("custom")
    assert cfg.get_dll_choice() == "custom"

    assert cfg.get_auto_close() is False
    cfg.set_auto_close(True)
    assert cfg.get_auto_close() is True

    assert cfg.get_sound_feedback() is True
    cfg.set_sound_feedback(False)
    assert cfg.get_sound_feedback() is False


def test_config_signal_disconnect_and_error_handling(tmp_path: Path) -> None:
    """ConfigSignal handles listener disconnect and catches exceptions without breaking callers."""
    config_file = str(tmp_path / "config.json")
    cfg = YmuConfig(config_path=config_file)

    events: list[tuple[str, object]] = []

    def good_listener(k: str, v: object) -> None:
        events.append((k, v))

    def bad_listener(k: str, v: object) -> None:
        raise RuntimeError("boom")

    cfg.changed.connect(bad_listener)
    cfg.changed.connect(good_listener)

    # Setting value should execute bad_listener (which logs error) and good_listener successfully
    cfg.set("theme", "light")
    assert events == [("theme", "light")]

    # Disconnect listener
    cfg.changed.disconnect(good_listener)
    cfg.set("theme", "dark")
    assert events == [("theme", "light")]


def test_config_non_serializable_value_rolls_back_and_emits_save_failed(
    tmp_path: Path,
) -> None:
    """Non-JSON-serializable values in YmuConfig.set roll back state, emit save_failed, and leave no .tmp files."""
    config_file = str(tmp_path / "config.json")
    cfg = YmuConfig(config_path=config_file)
    assert cfg.get("theme") == "dark"

    failures: list[tuple[str, str]] = []
    changes: list[tuple[str, object]] = []
    cfg.save_failed.connect(lambda key, msg: failures.append((key, msg)))
    cfg.changed.connect(lambda key, val: changes.append((key, val)))

    assert cfg.set("theme", {1, 2, 3}) is False
    assert cfg.get("theme") == "dark"
    assert len(failures) == 1
    assert failures[0][0] == "theme"
    assert changes == []

    with open(config_file, encoding="utf-8") as f:
        disk_data = json.load(f)
    assert disk_data["theme"] == "dark"
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_settings_read_race_does_not_overwrite_newer_write_cache(
    tmp_path: Path,
) -> None:
    """A slow concurrent _read_json_safely must not overwrite _cache with stale data after set_setting."""
    import io
    import threading

    settings_file = str(tmp_path / "settings.json")
    assert settings.set_setting("k", "old", settings_file=settings_file) is True
    settings._cache.clear()

    reader_read_done = threading.Event()
    writer_finished = threading.Event()
    real_open = open

    def slow_reader_open(file, *args, **kwargs):
        f = real_open(file, *args, **kwargs)
        mode = args[0] if args else kwargs.get("mode", "r")
        if (
            os.path.abspath(str(file)) == os.path.abspath(settings_file)
            and "r" in mode
            and not reader_read_done.is_set()
        ):
            content = f.read()
            f.close()
            reader_read_done.set()
            writer_finished.wait(2.0)
            return io.StringIO(content)
        return f

    reader_result: list[object] = []

    def reader_thread() -> None:
        with patch("builtins.open", side_effect=slow_reader_open):
            reader_result.append(settings.get_setting("k", settings_file=settings_file))

    t = threading.Thread(target=reader_thread)
    t.start()
    assert reader_read_done.wait(2.0) is True
    assert settings.set_setting("k", "new", settings_file=settings_file) is True
    writer_finished.set()
    t.join(2.0)

    cached_entries = list(settings._cache.values())
    assert len(cached_entries) == 1
    assert cached_entries[0][-1]["k"] == "new"
    assert settings.get_setting("k", settings_file=settings_file) == "new"


def test_settings_cache_is_bounded_and_rejects_non_serializable_values(
    tmp_path: Path,
) -> None:
    """settings._cache enforces an LRU max size, and non-serializable writes do not corrupt disk files."""
    settings._cache.clear()
    for i in range(25):
        p = str(tmp_path / f"s_{i}.json")
        assert settings.set_setting("idx", i, settings_file=p) is True

    assert len(settings._cache) <= settings._MAX_CACHE_ENTRIES

    target = str(tmp_path / "s_0.json")
    assert settings.set_setting("bad", object(), settings_file=target) is False
    assert settings.get_setting("idx", settings_file=target) == 0
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


_STORED_CONFIG = {
    "theme": "light",
    "locale": "de_DE",
    "paths": {"gta_dir": "D:\\Games\\GTAV"},
}


class _BlockedFile:
    """Lets open() fail for one file like another program without file sharing does."""

    def __init__(self, path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.failures_left = 0
        real_open, real_replace = builtins.open, os.replace

        def fake_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            if self.failures_left > 0 and str(file) == str(path):
                self.failures_left -= 1
                raise PermissionError(13, "Permission denied", str(path))
            return real_open(file, *args, **kwargs)

        def fake_replace(src: Any, dst: Any) -> None:
            if self.failures_left > 0 and str(path) in (str(src), str(dst)):
                raise PermissionError(13, "Permission denied", str(path))
            real_replace(src, dst)

        monkeypatch.setattr(builtins, "open", fake_open)
        monkeypatch.setattr(os, "replace", fake_replace)
        monkeypatch.setattr("core.config._READ_RETRY_SECONDS", 0)


def test_config_blocked_for_a_moment_is_still_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read error at startup is retried and never treated as a damaged file."""
    path = tmp_path / "config.json"
    path.write_text(json.dumps(_STORED_CONFIG), encoding="utf-8")
    _BlockedFile(path, monkeypatch).failures_left = 2

    cfg = YmuConfig(str(path))

    assert (cfg.get_theme(), cfg.get_locale()) == ("light", "de_DE")
    assert not os.path.exists(f"{path}.bak")


def test_blocked_config_is_never_overwritten_with_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the file is blocked nothing is saved. Later changes keep the stored values."""
    path = tmp_path / "config.json"
    content = json.dumps(_STORED_CONFIG)
    path.write_text(content, encoding="utf-8")
    blocked = _BlockedFile(path, monkeypatch)
    blocked.failures_left = 1000

    cfg = YmuConfig(str(path))
    assert cfg.get_theme() == "dark"
    assert not cfg.set("inject.auto_close", True)
    assert not cfg.get_auto_close()
    assert path.read_bytes().decode() == content

    blocked.failures_left = 0
    assert cfg.set("inject.auto_close", True)
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["inject"]["auto_close"] is True
    assert stored["locale"] == "de_DE"
    assert stored["paths"]["gta_dir"] == "D:\\Games\\GTAV"


def test_config_without_read_permission_is_kept_as_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file that stays unreadable but is not in use moves to .bak, so saving works again."""
    path = tmp_path / "config.json"
    content = json.dumps(_STORED_CONFIG)
    path.write_text(content, encoding="utf-8")

    def unreadable(_self: YmuConfig, _attempts: int) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(YmuConfig, "_read_file", unreadable)
    cfg = YmuConfig(str(path))

    assert (tmp_path / "config.json.bak").read_text(encoding="utf-8") == content
    assert cfg.set("theme", "light")
