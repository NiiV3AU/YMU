# settings.py - Manages reading and writing to YimMenu's settings.json.
# This module only ever touches YimMenu's own settings files; YMU's own
# settings live in core/config.py.
import copy
import json
import logging
import os
import shutil
import tempfile
import threading
from collections import OrderedDict
from typing import Any

from core.paths import YIMMENU_SETTINGS_FILE_PATH

logger = logging.getLogger(__name__)

SETTINGS_FILE_PATH = YIMMENU_SETTINGS_FILE_PATH
_MAX_CACHE_ENTRIES = 16

# Serializes the read-modify-write in set_setting so parallel writers cannot
# lose each other's changes or collide on the shared temp write.
_write_lock = threading.Lock()

# Thread-safe synchronization for the bounded in-memory cache.
_cache_lock = threading.Lock()

# Bounded LRU cache keyed by normalized settings_file path: (mtime_ns, size, data_dict)
_cache: OrderedDict[str, tuple[int, int, dict[str, Any]]] = OrderedDict()
_cache_generation = 0


def _cache_key(settings_file: str) -> str:
    return os.path.normcase(os.path.abspath(settings_file))


def _store_cache_locked(
    cache_key: str, mtime_ns: int, size: int, data: dict[str, Any]
) -> None:
    _cache[cache_key] = (mtime_ns, size, copy.deepcopy(data))
    _cache.move_to_end(cache_key)
    while len(_cache) > _MAX_CACHE_ENTRIES:
        _cache.popitem(last=False)


def _read_json_safely(settings_file: str) -> dict | None:
    """Reads the JSON file with bounded LRU caching based on file stat.

    Returns {} if missing, dict if valid, or None if malformed/unreadable.
    Reads as utf-8-sig so a stray UTF-8 BOM (e.g. from a hand edit in some
    editors) is tolerated rather than treated as corruption; writes stay plain
    utf-8 so YMU never introduces a BOM of its own."""
    global _cache_generation
    cache_key = _cache_key(settings_file)
    with _cache_lock:
        gen_before = _cache_generation
        cached_entry = _cache.get(cache_key)

    try:
        stat_res = os.stat(settings_file)
    except FileNotFoundError:
        with _cache_lock:
            if _cache_generation == gen_before:
                _cache.pop(cache_key, None)
                _cache_generation += 1
        return {}
    except OSError as e:
        logger.warning(f"Failed to read {settings_file}: {e}")
        return None

    with _cache_lock:
        if _cache_generation == gen_before and cached_entry is not None:
            c_mtime_ns, c_size, c_data = cached_entry
            if c_mtime_ns == stat_res.st_mtime_ns and c_size == stat_res.st_size:
                _cache.move_to_end(cache_key)
                return copy.deepcopy(c_data)

    try:
        try:
            with open(settings_file, encoding="utf-8-sig") as f:
                data = json.load(f)
        except UnicodeDecodeError:
            with open(settings_file, encoding="mbcs") as f:
                data = json.load(f)
        if not isinstance(data, dict):
            raise TypeError("settings root is not a JSON object")
    except (json.JSONDecodeError, TypeError, OSError, UnicodeDecodeError) as e:
        logger.warning(f"Failed to read {settings_file}: {e}")
        return None

    with _cache_lock:
        if _cache_generation == gen_before:
            _store_cache_locked(cache_key, stat_res.st_mtime_ns, stat_res.st_size, data)
            return copy.deepcopy(data)
        newer = _cache.get(cache_key)
        if newer is not None:
            _cache.move_to_end(cache_key)
            return copy.deepcopy(newer[2])
        return copy.deepcopy(data)


def get_setting(key_path: str, default=None, settings_file: str = SETTINGS_FILE_PATH):
    """
    Reads a nested setting.
    Example: get_setting("lua.enable_auto_reload_changed_scripts")
    """
    data = _read_json_safely(settings_file)
    if data is None:
        return default

    keys = key_path.split(".")
    value = data
    try:
        for key in keys:
            value = value[key]
        return value
    except (KeyError, TypeError):
        return default


def set_setting(
    key_path: str,
    value,
    settings_file: str = SETTINGS_FILE_PATH,
    create_if_missing: bool = True,
) -> bool:
    """Writes a nested setting. Ensures parent keys exist.
    With create_if_missing=False the file is never created from scratch and
    corrupt unreadable files are not overwritten — used for YimMenuV2, whose
    settings schema YMU does not own.
    """
    global _cache_generation
    with _write_lock:
        if not create_if_missing and not os.path.exists(settings_file):
            logger.warning(
                f"Refusing to create '{settings_file}' — it does not exist yet."
            )
            return False

        data = _read_json_safely(settings_file)
        if data is None and os.path.exists(settings_file):
            # File exists but is corrupt. Create a .bak before refusing to overwrite.
            try:
                shutil.copyfile(settings_file, settings_file + ".bak")
                logger.info(f"Corrupt settings backed up to {settings_file}.bak")
            except OSError as e:
                logger.error(f"Could not back up corrupt settings: {e}")
            logger.error(
                f"Refusing to overwrite unreadable settings in '{settings_file}' to prevent data loss."
            )
            return False
        elif data is None:
            data = {}

        keys = key_path.split(".")
        d = data
        try:
            for key in keys[:-1]:
                if key not in d or not isinstance(d[key], dict):
                    d[key] = {}
                d = d[key]

            d[keys[-1]] = value
        except (TypeError, KeyError, IndexError) as e:
            logger.error(f"Error traversing settings dict: {e}")
            return False

        parent_dir = os.path.dirname(os.path.abspath(settings_file))
        cache_key = _cache_key(settings_file)
        temp_file: str | None = None
        try:
            os.makedirs(parent_dir, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=parent_dir,
                prefix=f".{os.path.basename(settings_file)}.",
                suffix=".tmp",
                delete=False,
            ) as f:
                temp_file = f.name
                json.dump(data, f, indent=4, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())

            os.replace(temp_file, settings_file)
            temp_file = None
            stat_res = os.stat(settings_file)
            with _cache_lock:
                _cache_generation += 1
                _store_cache_locked(
                    cache_key, stat_res.st_mtime_ns, stat_res.st_size, data
                )
            logger.info(
                f"Successfully set '{key_path}' to '{value}' in {settings_file}"
            )
            return True
        except (OSError, TypeError, ValueError) as e:
            logger.error(f"Failed to write settings file: {e}")
            return False
        finally:
            if temp_file is not None:
                try:
                    os.remove(temp_file)
                except OSError:
                    pass
