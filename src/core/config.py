# config.py - YMU's own settings store (%APPDATA%/YMU/config.json).
# Strictly separate from YimMenu's settings.json (see core/settings.py).
from __future__ import annotations

import copy
import json
import logging
import os
import shutil
import threading
import time
from typing import TYPE_CHECKING, Any

from core.atomic_file import atomic_write
from core.paths import YMU_CONFIG_FILE_PATH

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

CONFIG_VERSION = 2

_READ_ATTEMPTS = 5
_READ_RETRY_SECONDS = 0.1

DEFAULTS = {
    "config_version": CONFIG_VERSION,
    "theme": "dark",
    "locale": "en_US",
    "mode": "legacy",
    # True once the user has picked an edition via the sidebar toggle. Until
    # then, YMU may auto-select the edition based on what is installed.
    "mode_user_set": False,
    "paths": {
        "gta_dir": None,
        "custom_dll": None,
    },
    "inject": {
        "launcher": None,  # stable key: steam | epic | rockstar | custom
        "dll_choice": None,  # edition | custom
        "auto_close": False,
        "sound_feedback": True,
    },
}


class ConfigSignal:
    """Lightweight pure-Python signal for config change notifications."""

    def __init__(self) -> None:
        self._listeners: list[Callable[..., None]] = []
        self._lock = threading.Lock()

    def connect(self, callback: Callable[..., None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def disconnect(self, callback: Callable[..., None]) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def emit(self, *args: Any) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(*args)
            except Exception as e:
                logger.exception("Error in config listener %s: %s", cb, e)


class YmuConfig:
    """Thread-safe, crash-resistant JSON config store for all YMU-own settings."""

    changed: ConfigSignal
    save_failed: ConfigSignal

    def __init__(self, config_path: str = YMU_CONFIG_FILE_PATH):
        self._path = config_path
        self._lock = threading.RLock()
        self.changed = ConfigSignal()
        self.save_failed = ConfigSignal()
        # True while another program blocks the file. The defaults in memory must
        # not replace the settings in it, so nothing is saved until it was read.
        self._unread = False
        self._data = self._load(_READ_ATTEMPTS)

    # --- loading / migration ---

    def _read_file(self, attempts: int) -> Any:
        """Reads the file and waits a moment while another program blocks it."""
        while True:
            attempts -= 1
            try:
                with open(self._path, encoding="utf-8-sig") as f:
                    return json.load(f)
            except OSError:
                if attempts <= 0:
                    raise
            time.sleep(_READ_RETRY_SECONDS)

    def _load(self, attempts: int) -> dict:
        data = None
        sanitized = False
        self._unread = False
        if os.path.exists(self._path):
            try:
                data = self._read_file(attempts)
                if not isinstance(data, dict):
                    raise TypeError("config root is not a JSON object")
            except OSError as e:
                logger.error(f"Config file cannot be opened ({e}). Using defaults.")
                try:
                    # Works without read access, but not while the file is in use.
                    os.replace(self._path, self._path + ".bak")
                except OSError:
                    self._unread = True
                    return copy.deepcopy(DEFAULTS)
            except (json.JSONDecodeError, TypeError, UnicodeDecodeError) as e:
                logger.error(f"Config file unreadable ({e}). Backing up and resetting.")
                self._backup_corrupt_file()
                data = None
            else:
                sanitized = self._sanitize_schema(data)
                if sanitized:
                    self._backup_corrupt_file()

        if data is None:
            data = copy.deepcopy(DEFAULTS)
            self._write_locked(data)
            return data

        if self._migrate(data) or sanitized:
            self._write_locked(data)
        return data

    def _sanitize_schema(self, data: dict) -> bool:
        """Drops known settings with invalid types and restores their defaults.

        Returns True when at least one value was dropped. Unknown keys are kept
        untouched, and valid settings always survive a malformed entry. A truly
        unreadable file is still backed up and reset in `_load`.
        """
        dropped: list[str] = []

        def drop(container: dict, key: str, label: str) -> None:
            if key in container:
                del container[key]
                dropped.append(label)

        for key in ("theme", "locale", "mode"):
            if key in data and not isinstance(data[key], str):
                drop(data, key, key)
        if "mode_user_set" in data and not isinstance(data["mode_user_set"], bool):
            drop(data, "mode_user_set", "mode_user_set")
        if "config_version" in data and (
            not isinstance(data["config_version"], int)
            or isinstance(data["config_version"], bool)
        ):
            drop(data, "config_version", "config_version")

        if "paths" in data:
            paths = data["paths"]
            if not isinstance(paths, dict):
                drop(data, "paths", "paths")
            else:
                for key in ("gta_dir", "custom_dll"):
                    value = paths.get(key)
                    if value is not None and not isinstance(value, str):
                        drop(paths, key, f"paths.{key}")

        if "inject" in data:
            inject = data["inject"]
            if not isinstance(inject, dict):
                drop(data, "inject", "inject")
            else:
                for key in ("launcher", "dll_choice"):
                    value = inject.get(key)
                    if value is not None and not isinstance(value, str):
                        drop(inject, key, f"inject.{key}")
                for key in ("auto_close", "sound_feedback"):
                    if key in inject and not isinstance(inject[key], bool):
                        drop(inject, key, f"inject.{key}")

        if dropped:
            logger.warning(
                "Config contains invalid values; dropping %s and restoring defaults.",
                ", ".join(sorted(dropped)),
            )
        return bool(dropped)

    def _backup_corrupt_file(self):
        try:
            shutil.copyfile(self._path, self._path + ".bak")
            logger.info(f"Invalid config backed up to {self._path}.bak")
        except OSError as e:
            logger.error(f"Could not back up invalid config: {e}")

    def _migrate(self, data: dict) -> bool:
        """Fills in missing defaults (covers flat v1.1.6 configs with only
        'theme'/'locale'). Existing values always win. Returns True if changed."""

        def merge_defaults(target: dict, defaults: dict) -> bool:
            changed = False
            for key, default_value in defaults.items():
                if key not in target:
                    target[key] = copy.deepcopy(default_value)
                    changed = True
                elif isinstance(default_value, dict) and isinstance(target[key], dict):
                    changed = merge_defaults(target[key], default_value) or changed
            return changed

        changed = merge_defaults(data, DEFAULTS)
        if data.get("config_version") != CONFIG_VERSION:
            data["config_version"] = CONFIG_VERSION
            changed = True
        if changed:
            logger.info(f"Config migrated to version {CONFIG_VERSION}.")
        return changed

    # --- persistence ---

    def _write_locked(self, data: dict) -> bool:
        """Atomically writes configuration to disk with fsync durability. Caller must hold the lock (or be in __init__)."""
        try:
            with atomic_write(self._path) as f:
                json.dump(data, f, indent=4, allow_nan=False)
            return True
        except (OSError, TypeError, ValueError) as e:
            logger.error(f"Failed to write YMU config: {e}")
            return False

    # --- public API ---

    def get(self, key_path: str, default: Any = None) -> Any:
        """Reads a (nested) setting via dot notation, e.g. 'paths.gta_dir'."""
        with self._lock:
            value: Any = self._data
            try:
                for key in key_path.split("."):
                    value = value[key]
            except (KeyError, TypeError):
                return default
            return copy.deepcopy(value) if isinstance(value, (dict, list)) else value

    def set(self, key_path: str, value: Any) -> bool:
        """Writes a (nested) setting and persists atomically."""
        err_msg = ""
        with self._lock:
            if self._unread:
                self._data = self._load(attempts=1)
            backup_data = copy.deepcopy(self._data)
            keys = key_path.split(".")
            d = self._data
            for key in keys[:-1]:
                if key not in d or not isinstance(d[key], dict):
                    d[key] = {}
                d = d[key]
            d[keys[-1]] = value
            success = not self._unread and self._write_locked(self._data)
            if not success:
                self._data = backup_data
                err_msg = f"Failed to persist setting '{key_path}' to disk."
                logger.error(
                    f"YMU config: failed to persist '{key_path}' = '{value}'; reverted in-memory state."
                )
        if success:
            logger.info(f"YMU config: set '{key_path}' = '{value}'")
            self.changed.emit(key_path, value)
        else:
            self.save_failed.emit(key_path, err_msg)
        return success

    def get_all(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    # --- Typed Accessors ---

    def get_theme(self) -> str:
        val = self.get("theme", "dark")
        return val if isinstance(val, str) else "dark"

    def set_theme(self, theme: str) -> bool:
        return self.set("theme", theme)

    def get_locale(self) -> str:
        val = self.get("locale", "en_US")
        return val if isinstance(val, str) else "en_US"

    def set_locale(self, locale: str) -> bool:
        return self.set("locale", locale)

    def get_mode_key(self) -> str:
        val = self.get("mode", "legacy")
        return val if isinstance(val, str) else "legacy"

    def set_mode_key(self, mode_key: str) -> bool:
        return self.set("mode", mode_key)

    def get_mode_user_set(self) -> bool:
        return bool(self.get("mode_user_set", False))

    def set_mode_user_set(self, user_set: bool) -> bool:
        return self.set("mode_user_set", user_set)

    def get_gta_dir(self) -> str | None:
        val = self.get("paths.gta_dir")
        return val if isinstance(val, str) else None

    def set_gta_dir(self, path: str | None) -> bool:
        return self.set("paths.gta_dir", path)

    def get_custom_dll(self) -> str | None:
        val = self.get("paths.custom_dll")
        return val if isinstance(val, str) else None

    def set_custom_dll(self, path: str | None) -> bool:
        return self.set("paths.custom_dll", path)

    def get_launcher(self) -> str | None:
        val = self.get("inject.launcher")
        return val if isinstance(val, str) else None

    def set_launcher(self, launcher: str | None) -> bool:
        return self.set("inject.launcher", launcher)

    def get_dll_choice(self) -> str | None:
        val = self.get("inject.dll_choice")
        return val if isinstance(val, str) else None

    def set_dll_choice(self, choice: str | None) -> bool:
        return self.set("inject.dll_choice", choice)

    def get_auto_close(self) -> bool:
        return bool(self.get("inject.auto_close", False))

    def set_auto_close(self, auto_close: bool) -> bool:
        return self.set("inject.auto_close", auto_close)

    def get_sound_feedback(self) -> bool:
        return bool(self.get("inject.sound_feedback", True))

    def set_sound_feedback(self, sound_feedback: bool) -> bool:
        return self.set("inject.sound_feedback", sound_feedback)


_config: YmuConfig | None = None
_config_lock = threading.Lock()


def get_config() -> YmuConfig:
    """Returns the process-wide YmuConfig singleton."""
    global _config
    with _config_lock:
        if _config is None:
            _config = YmuConfig()
        return _config
