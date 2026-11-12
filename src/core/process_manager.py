# process_manager.py - Backward-compatible facade for Win32 and game subsystem operations.

import logging
import threading

from core.game import commandline as _commandline
from core.game import launcher as _launcher
from core.win32 import api as _api
from core.win32 import injector as _injector
from core.win32 import process as _process

logger = logging.getLogger(__name__)

# Re-exported Win32 API DLL Instances, Constants, and Structures
kernel32 = _api.kernel32
shell32 = _api.shell32
psapi = _api.psapi
user32 = _api.user32

TH32CS_SNAPPROCESS = _api.TH32CS_SNAPPROCESS
PROCESS_QUERY_INFORMATION = _api.PROCESS_QUERY_INFORMATION
PROCESS_QUERY_LIMITED_INFORMATION = _api.PROCESS_QUERY_LIMITED_INFORMATION
PROCESS_VM_READ = _api.PROCESS_VM_READ
SYNCHRONIZE = _api.SYNCHRONIZE
WAIT_TIMEOUT = _api.WAIT_TIMEOUT
WAIT_OBJECT_0 = _api.WAIT_OBJECT_0
WAIT_FAILED = _api.WAIT_FAILED
STILL_ACTIVE = _api.STILL_ACTIVE
LIST_MODULES_ALL = _api.LIST_MODULES_ALL
INVALID_HANDLE_VALUE = _api.INVALID_HANDLE_VALUE
SEE_MASK_NOCLOSEPROCESS = _api.SEE_MASK_NOCLOSEPROCESS
REMOTE_THREAD_WAIT_MS = _api.REMOTE_THREAD_WAIT_MS
ERROR_ACCESS_DENIED = _api.ERROR_ACCESS_DENIED

PROCESSENTRY32W = _api.PROCESSENTRY32W
SHELLEXECUTEINFOW = _api.SHELLEXECUTEINFOW

# Exceptions and Error Classifiers
InjectionError = _injector.InjectionError
_win32_error_message = _api.win32_error_message
_classify_win32_error = _injector._classify_win32_error

# Process Inspection and Admin Status
BATTLEYE_EXECUTABLES = _process.BATTLEYE_EXECUTABLES
is_admin = _process.is_admin
_iter_processes = _process._iter_processes
_get_process_image_path = _process._get_process_image_path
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
        iter_func=_iter_processes,
    )


def is_battleye_running() -> bool:
    """True if a BattlEye service process is currently running."""
    return _process.is_battleye_running(iter_func=_iter_processes)


# Native DLL Injection and Module Verification
IMAGE_FILE_MACHINE_AMD64 = _injector.IMAGE_FILE_MACHINE_AMD64
_native_inject = _injector._native_inject
get_dll_machine = _injector.get_dll_machine
is_dll_loaded_in_process = _injector.is_dll_loaded_in_process


def inject_dll(
    pid: int,
    dll_path: str,
    cancel_event: threading.Event | None = None,
) -> bool:
    """Injects a DLL into a process with the given PID."""
    return _injector.inject_dll(
        pid,
        dll_path,
        cancel_event=cancel_event,
        native_inject_func=_native_inject,
        verify_func=is_dll_loaded_in_process,
        pid_exists_func=pid_exists,
        get_dll_machine_func=get_dll_machine,
    )


# GTA V Directory Resolution and Commandline Management
get_gta_directory = _launcher.get_gta_directory
_commandline_lock = _commandline._commandline_lock
_detect_encoding = _commandline._detect_encoding
_remove_nobattleye_token = _commandline._remove_nobattleye_token
is_nobattleye_enabled = _commandline.is_nobattleye_enabled
_elevated_write_file = _commandline._elevated_write_file
_elevated_delete_file = _commandline._elevated_delete_file


def set_nobattleye_enabled(gta_dir: str, enable: bool) -> bool:
    """Adds or removes -nobattleye in commandline.txt inside gta_dir."""
    return _commandline.set_nobattleye_enabled(
        gta_dir,
        enable,
        elevated_write_func=_elevated_write_file,
        elevated_delete_func=_elevated_delete_file,
    )


__all__ = [
    "BATTLEYE_EXECUTABLES",
    "ERROR_ACCESS_DENIED",
    "IMAGE_FILE_MACHINE_AMD64",
    "INVALID_HANDLE_VALUE",
    "LIST_MODULES_ALL",
    "PROCESSENTRY32W",
    "PROCESS_QUERY_INFORMATION",
    "PROCESS_QUERY_LIMITED_INFORMATION",
    "PROCESS_VM_READ",
    "REMOTE_THREAD_WAIT_MS",
    "SEE_MASK_NOCLOSEPROCESS",
    "SHELLEXECUTEINFOW",
    "STILL_ACTIVE",
    "SYNCHRONIZE",
    "TH32CS_SNAPPROCESS",
    "WAIT_FAILED",
    "WAIT_OBJECT_0",
    "WAIT_TIMEOUT",
    "InjectionError",
    "_classify_win32_error",
    "_commandline_lock",
    "_detect_encoding",
    "_elevated_delete_file",
    "_elevated_write_file",
    "_get_process_image_path",
    "_iter_processes",
    "_native_inject",
    "_remove_nobattleye_token",
    "_win32_error_message",
    "find_gta_pid",
    "get_dll_machine",
    "get_gta_directory",
    "inject_dll",
    "is_admin",
    "is_battleye_running",
    "is_dll_loaded_in_process",
    "is_nobattleye_enabled",
    "is_process_running",
    "kernel32",
    "pid_exists",
    "psapi",
    "set_nobattleye_enabled",
    "shell32",
    "user32",
]
