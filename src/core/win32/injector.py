# injector.py - Native Win32 DLL injection engine and memory module verification.

import ctypes
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from enum import StrEnum

from core.win32 import _ymu_inject
from core.win32.api import (
    ERROR_ACCESS_DENIED,
    LIST_MODULES_ALL,
    PROCESS_QUERY_INFORMATION,
    PROCESS_VM_READ,
    REMOTE_THREAD_WAIT_MS,
    get_last_win32_error,
    kernel32,
    psapi,
    win32_error_message,
)
from core.win32.handles import WinHandle
from core.win32.process import pid_exists

logger = logging.getLogger(__name__)

# PE COFF machine types. GTA V (both Legacy and Enhanced) is 64-bit only, so a
# YimMenu DLL must be AMD64; a 32-bit (I386) DLL cannot load into the game.
IMAGE_FILE_MACHINE_AMD64 = 0x8664


class InjectionFailureReason(StrEnum):
    DLL_MISSING = "dll_missing"
    NOT_A_DLL = "not_a_dll"
    BAD_ARCHITECTURE = "bad_architecture"
    PROCESS_GONE = "process_gone"
    MODULE_NOT_FOUND = "module_not_found"
    MODULE_NOT_LOADED = "module_not_loaded"
    UNKNOWN = "unknown"


class InjectionError(Exception):
    """A DLL injection failed for a known, user-actionable reason.

    `reason` is a stable key the UI maps to a localized, actionable message so a
    failure never dead-ends at a generic "see logs"; `detail` is the raw
    technical cause kept for the log.
    """

    def __init__(self, reason: str, detail: str = "", mode_key: str | None = None):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail
        self.mode_key = mode_key


def _classify_win32_error(api: str, err: int) -> Exception:
    """Map a failed Win32 API call to the UI error contract.

    Access-denied stays a PermissionError so the admin-aware UI branch
    (restart-as-admin vs. already-admin hint) keeps working; everything else
    becomes an InjectionError("unknown") with the API name and error code.
    """
    detail = f"{api} failed ({win32_error_message(err)} [{err}])"
    if err == ERROR_ACCESS_DENIED:
        return PermissionError(detail)
    return InjectionError("unknown", detail)


def get_dll_machine(dll_path: str) -> int | None:
    """Read the PE 'machine' field of dll_path.

    Returns the machine type (e.g. 0x8664 = x64, 0x14C = x86) for a valid PE,
    0 if the file is readable but not a PE image at all, or None if the header
    could not be read (the caller should fail open in that case).
    """
    try:
        with open(dll_path, "rb") as f:
            if f.read(2) != b"MZ":
                return 0
            f.seek(0x3C)
            pe_offset = int.from_bytes(f.read(4), "little")
            f.seek(pe_offset)
            if f.read(4) != b"PE\x00\x00":
                return 0
            return int.from_bytes(f.read(2), "little")
    except OSError as e:
        logger.debug(f"Could not read PE header of {dll_path}: {e}")
        return None


def _native_inject(pid: int, dll_path: str) -> None:
    """Inject dll_path into pid via the compiled native Win32 extension.

    Raises PermissionError on access-denied, InjectionError("module_not_found")
    when remote library loading returns NULL in the target, or
    InjectionError("unknown") with the failing Win32 stage + code for every
    other failure. All opened handles and remote allocations are released on
    every path inside the native extension.
    """
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        raise InjectionError(
            "bad_architecture", "YMU must run as 64-bit to inject into GTA V (x64)"
        )

    status, win32_err, result_val, stage = _ymu_inject.inject_dll(
        pid, dll_path, REMOTE_THREAD_WAIT_MS
    )

    if status == _ymu_inject.STATUS_OK:
        logger.info(f"Remote DLL load returned HMODULE=0x{result_val:X} for PID {pid}.")
        return

    if status == _ymu_inject.STATUS_WIN32_ERROR:
        raise _classify_win32_error(stage, win32_err)

    if status == _ymu_inject.STATUS_PARTIAL_WRITE:
        raise InjectionError(
            "unknown",
            f"{stage} wrote {result_val}/{win32_err} bytes for PID {pid}",
        )

    if status == _ymu_inject.STATUS_TIMEOUT:
        logger.warning(
            f"Skipping remote memory release for PID {pid} while remote loader thread {result_val} may still be running."
        )
        if stage == "WaitForSingleObject":
            raise InjectionError(
                "unknown",
                f"Remote loader thread {result_val} timed out after {REMOTE_THREAD_WAIT_MS}ms for PID {pid}",
            )
        raise InjectionError(
            "unknown",
            f"Remote loader thread {result_val} still active for PID {pid}",
        )

    if status == _ymu_inject.STATUS_REMOTE_NULL:
        dll_name = os.path.basename(dll_path)
        logger.error(f"Remote DLL load returned NULL for '{dll_name}' in PID {pid}.")
        raise InjectionError("module_not_found", dll_name)

    raise InjectionError(
        "unknown",
        f"Unexpected native injection status={status} stage={stage} err={win32_err} for PID {pid}",
    )


def _resolve_pid_exists(
    func: Callable[[int], bool] | None = None,
) -> Callable[[int], bool]:
    if func is not None:
        return func
    pm = sys.modules.get("core.process_manager")
    if pm is not None:
        pm_func = getattr(pm, "pid_exists", None)
        if pm_func is not None and (
            hasattr(pm_func, "assert_called")
            or hasattr(pm_func, "return_value")
            or type(pm_func).__name__ in ("Mock", "MagicMock")
        ):
            return pm_func
    return pid_exists


def _resolve_native_inject(
    func: Callable[[int, str], None] | None = None,
) -> Callable[[int, str], None]:
    if func is not None:
        return func
    pm = sys.modules.get("core.process_manager")
    if pm is not None:
        pm_func = getattr(pm, "_native_inject", None)
        if pm_func is not None and (
            hasattr(pm_func, "assert_called")
            or hasattr(pm_func, "return_value")
            or type(pm_func).__name__ in ("Mock", "MagicMock")
        ):
            return pm_func
    return _native_inject


def _resolve_dll_machine(
    func: Callable[[str], int | None] | None = None,
) -> Callable[[str], int | None]:
    if func is not None:
        return func
    pm = sys.modules.get("core.process_manager")
    if pm is not None:
        pm_func = getattr(pm, "get_dll_machine", None)
        if pm_func is not None and (
            hasattr(pm_func, "assert_called")
            or hasattr(pm_func, "return_value")
            or type(pm_func).__name__ in ("Mock", "MagicMock")
        ):
            return pm_func
    return get_dll_machine


def _resolve_verify_func(
    func: Callable[..., bool | None] | None = None,
) -> Callable[..., bool | None]:
    if func is not None:
        return func
    pm = sys.modules.get("core.process_manager")
    if pm is not None:
        pm_func = getattr(pm, "is_dll_loaded_in_process", None)
        if pm_func is not None and (
            hasattr(pm_func, "assert_called")
            or hasattr(pm_func, "return_value")
            or type(pm_func).__name__ in ("Mock", "MagicMock")
        ):
            return pm_func
    return is_dll_loaded_in_process


def is_dll_loaded_in_process(
    pid: int,
    dll_name_or_path: str,
    timeout: float = 2.5,
    cancel_event: threading.Event | None = None,
    *,
    pid_exists_func: Callable[[int], bool] | None = None,
) -> bool | None:
    """Checks via Windows API whether the specified DLL is loaded in the process's address space.

    Polls for up to `timeout` seconds to account for module load time during heavy game load.
    Returns:
        True: module is confirmed loaded in process memory.
        False: module is confirmed absent (timeout) or process died.
        None: verification impossible (e.g. ERROR_ACCESS_DENIED, restricted query rights).
    """
    _check_pid = _resolve_pid_exists(pid_exists_func)
    if not _check_pid(pid):
        logger.warning(f"Process PID {pid} is not running. Cannot verify module.")
        return False

    target = os.path.basename(dll_name_or_path).lower()
    start = time.time()
    can_query_modules = False

    while True:
        if cancel_event and cancel_event.is_set():
            logger.info(f"Module verification for PID {pid} cancelled cooperatively.")
            return False

        if not _check_pid(pid):
            if timeout > 0:
                logger.warning(
                    f"Process PID {pid} terminated during module verification."
                )
            else:
                logger.debug(
                    f"Process PID {pid} terminated during module verification."
                )
            return False

        h_proc = kernel32.OpenProcess(
            PROCESS_QUERY_INFORMATION | PROCESS_VM_READ,
            False,
            pid,
        )
        if not h_proc:
            err = get_last_win32_error()
            if err == ERROR_ACCESS_DENIED:
                if timeout > 0:
                    logger.warning(
                        f"OpenProcess for PID {pid} returned ERROR_ACCESS_DENIED; query rights restricted."
                    )
                else:
                    logger.debug(
                        f"OpenProcess for PID {pid} returned ERROR_ACCESS_DENIED; query rights restricted."
                    )
                return None
            if time.time() - start >= timeout:
                break
            time.sleep(0.2)
            continue

        with WinHandle(h_proc):
            try:
                cb_needed = wintypes.DWORD()
                initial_count = 1024
                modules = (wintypes.HMODULE * initial_count)()
                cb = ctypes.sizeof(modules)
                hmodule_size = ctypes.sizeof(wintypes.HMODULE)

                if psapi.EnumProcessModulesEx(
                    h_proc, modules, cb, ctypes.byref(cb_needed), LIST_MODULES_ALL
                ):
                    if cb_needed.value > cb:
                        mod_count = cb_needed.value // hmodule_size
                        modules = (wintypes.HMODULE * mod_count)()
                        cb = ctypes.sizeof(modules)
                        if not psapi.EnumProcessModulesEx(
                            h_proc,
                            modules,
                            cb,
                            ctypes.byref(cb_needed),
                            LIST_MODULES_ALL,
                        ):
                            if time.time() - start >= timeout:
                                break
                            continue

                    can_query_modules = True
                    count = min(cb_needed.value // hmodule_size, len(modules))
                    buf = ctypes.create_unicode_buffer(1024)
                    for i in range(count):
                        h_mod = modules[i]
                        if (
                            psapi.GetModuleFileNameExW(h_proc, h_mod, buf, len(buf))
                            and os.path.basename(buf.value).lower() == target
                        ):
                            logger.info(
                                f"Verified module '{target}' in memory of PID {pid}: {buf.value}"
                            )
                            return True
            except (OSError, IndexError) as e:
                logger.debug(f"Could not inspect modules for PID {pid}: {e}")

        if time.time() - start >= timeout:
            break
        time.sleep(0.2)

    if not can_query_modules:
        if not _check_pid(pid):
            return False

        if timeout > 0:
            logger.warning(
                f"Could not query modules for PID {pid} (insufficient query rights)."
            )
        else:
            logger.debug(
                f"Could not query modules for PID {pid} (insufficient query rights)."
            )
        return None

    if timeout > 0:
        logger.warning(
            f"Module verification timed out: '{target}' was NOT found in PID {pid}'s module list."
        )
    else:
        logger.debug(f"Module '{target}' was not found in PID {pid}'s module list.")
    return False


def inject_dll(
    pid: int,
    dll_path: str,
    *,
    cancel_event: threading.Event | None = None,
    native_inject_func: Callable[[int, str], None] | None = None,
    verify_func: Callable[..., bool | None] | None = None,
    pid_exists_func: Callable[[int], bool] | None = None,
    get_dll_machine_func: Callable[[str], int | None] | None = None,
) -> bool:
    """Injects a DLL into a process with the given PID.

    Uses the compiled native Win32 injection extension (UTF-16, so
    Umlaut/CJK/Arabic paths work directly with no temp staging copy).

    :param pid: The Process ID of the target process.
    :param dll_path: The absolute path to the DLL file.
    :return: True on success. Known failures raise InjectionError (or
        PermissionError for access-denied) carrying a stable `reason` the UI
        turns into actionable guidance.
    """
    _check_pid = _resolve_pid_exists(pid_exists_func)
    _get_machine = _resolve_dll_machine(get_dll_machine_func)
    _do_inject = _resolve_native_inject(native_inject_func)
    _do_verify = _resolve_verify_func(verify_func)

    if not os.path.isabs(dll_path):
        dll_path = os.path.abspath(dll_path)
    if not os.path.exists(dll_path):
        logger.error(f"DLL not found at inject time: {dll_path}")
        raise InjectionError("dll_missing", dll_path)
    machine = _get_machine(dll_path)
    if machine == 0:
        logger.error(f"Selected file is not a valid PE/DLL: {dll_path}")
        raise InjectionError("not_a_dll", dll_path)
    if machine is not None and machine != IMAGE_FILE_MACHINE_AMD64:
        logger.error(
            f"DLL is not 64-bit (machine=0x{machine:04x}); GTA V requires x64: "
            f"{dll_path}"
        )
        raise InjectionError("bad_architecture", f"machine=0x{machine:04x}")
    if not _check_pid(pid):
        logger.error(f"Target process (PID {pid}) is gone. Cannot inject.")
        raise InjectionError("process_gone", f"PID {pid}")

    try:
        logger.info(f"Attempting to inject '{dll_path}' into PID {pid}...")
        _do_inject(pid, dll_path)
        logger.info(
            f"Remote-thread injection completed for PID {pid}. Verifying module in memory..."
        )

        try:
            if cancel_event is not None:
                verification = _do_verify(
                    pid, dll_path, timeout=2.5, cancel_event=cancel_event
                )
            else:
                verification = _do_verify(pid, dll_path, timeout=2.5)
        except TypeError:
            verification = _do_verify(pid, dll_path, timeout=2.5)
        if verification is False:
            if not _check_pid(pid):
                logger.error(
                    f"Target process (PID {pid}) crashed during or after injection."
                )
                raise InjectionError("process_gone", f"PID {pid}")

            logger.error(
                f"In-memory verification failed: '{os.path.basename(dll_path)}' "
                f"was not found in memory of PID {pid}."
            )
            raise InjectionError("module_not_loaded", os.path.basename(dll_path))

        if verification is None:
            logger.warning(
                f"Native injection succeeded for PID {pid}, but in-memory verification "
                "could not be confirmed due to restricted query rights."
            )
        else:
            logger.info("Injection completed and verified in memory.")

        return True
    except (InjectionError, PermissionError):
        raise
    except Exception:
        logger.exception("An unexpected exception occurred during injection")
        raise
