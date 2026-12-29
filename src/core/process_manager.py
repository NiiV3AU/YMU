# process_manager.py - Compatibility facade for Win32 and game subsystem operations.
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from core.game import commandline as _commandline
from core.game import launcher as _launcher
from core.win32 import api as _api
from core.win32 import injector as _injector
from core.win32 import process as _process

if TYPE_CHECKING:
    import threading

logger = logging.getLogger(__name__)

# Re-exported constants & classifiers retained for facade compatibility
REMOTE_THREAD_WAIT_MS = _api.REMOTE_THREAD_WAIT_MS
IMAGE_FILE_MACHINE_AMD64 = _injector.IMAGE_FILE_MACHINE_AMD64
InjectionError = _injector.InjectionError
_classify_win32_error = _injector._classify_win32_error

# Process inspection and admin status
is_admin = _process.is_admin
pid_exists = _process.pid_exists
is_process_running = _process.is_process_running


def find_gta_pid(
    target_executables: tuple[str, ...],
    *,
    raise_on_error: bool = False,
) -> int | None:
    """Scans for a GTA5 process matching one of the given executable names."""
    return _process.find_gta_pid(
        target_executables,
        raise_on_error=raise_on_error,
        iter_func=_process._iter_processes,
    )


def is_battleye_running() -> bool:
    """True if a BattlEye service process is currently running."""
    return _process.is_battleye_running(iter_func=_process._iter_processes)


# Native DLL injection and module verification
is_dll_loaded_in_process = _injector.is_dll_loaded_in_process


def inject_dll(
    pid: int,
    dll_path: str,
    cancel_event: threading.Event | None = None,
    expected_executables: tuple[str, ...] = (),
) -> bool:
    """Injects a DLL into a process with the given PID."""
    return _injector.inject_dll(
        pid,
        dll_path,
        cancel_event=cancel_event,
        expected_executables=expected_executables,
        native_inject_func=_injector._native_inject,
        verify_func=is_dll_loaded_in_process,
        pid_exists_func=pid_exists,
        get_dll_machine_func=_injector.get_dll_machine,
    )


# GTA V directory resolution and commandline management
get_gta_directory = _launcher.get_gta_directory
_commandline_lock = _commandline._commandline_lock
_remove_nobattleye_token = _commandline._remove_nobattleye_token
is_nobattleye_enabled = _commandline.is_nobattleye_enabled


def set_nobattleye_enabled(gta_dir: str, enable: bool) -> bool:
    """Adds or removes -nobattleye in commandline.txt inside gta_dir."""
    return _commandline.set_nobattleye_enabled(
        gta_dir,
        enable,
        elevated_func=_commandline._elevated_set_nobattleye,
    )


__all__ = [
    "IMAGE_FILE_MACHINE_AMD64",
    "REMOTE_THREAD_WAIT_MS",
    "InjectionError",
    "_classify_win32_error",
    "_commandline_lock",
    "_remove_nobattleye_token",
    "find_gta_pid",
    "get_gta_directory",
    "inject_dll",
    "is_admin",
    "is_battleye_running",
    "is_dll_loaded_in_process",
    "is_nobattleye_enabled",
    "is_process_running",
    "pid_exists",
    "set_nobattleye_enabled",
]
