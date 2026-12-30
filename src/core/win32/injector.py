# injector.py - Native Win32 DLL injection engine and memory module verification.

import ctypes
import logging
import os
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
    PROCESS_QUERY_LIMITED_INFORMATION,
    PROCESS_VM_READ,
    REMOTE_THREAD_WAIT_MS,
    STILL_ACTIVE,
    SYNCHRONIZE,
    get_last_win32_error,
    kernel32,
    psapi,
    win32_error_message,
)
from core.win32.handles import WinHandle
from core.win32.process import pid_exists, query_image_path

logger = logging.getLogger(__name__)

# PE COFF machine types. GTA V (both Legacy and Enhanced) is 64-bit only, so a
# YimMenu DLL must be AMD64; a 32-bit (I386) DLL cannot load into the game.
IMAGE_FILE_MACHINE_AMD64 = 0x8664

PROCESS_EXIT_CHECK_MS = 100


class InjectionFailureReason(StrEnum):
    DLL_MISSING = "dll_missing"
    DLL_CHANGED = "dll_changed"
    NOT_A_DLL = "not_a_dll"
    BAD_ARCHITECTURE = "bad_architecture"
    PROCESS_GONE = "process_gone"
    MODULE_NOT_FOUND = "module_not_found"
    MODULE_NOT_LOADED = "module_not_loaded"
    VERIFICATION_FAILED = "verification_failed"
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
        logger.info(
            f"Remote DLL load returned thread exit code=0x{result_val:08X} "
            f"(low 32 bits of HMODULE) for PID {pid}."
        )
        return

    if status == _ymu_inject.STATUS_WIN32_ERROR:
        if stage in ("WaitForSingleObject", "GetExitCodeThread"):
            logger.warning(
                f"Skipping remote memory release for PID {pid} because {stage} failed (err={win32_err})."
            )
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
                "verification_failed",
                f"Remote loader thread {result_val} timed out after {REMOTE_THREAD_WAIT_MS}ms for PID {pid}",
            )
        raise InjectionError(
            "verification_failed",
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
    _check_pid = pid_exists_func if pid_exists_func is not None else pid_exists
    if not _check_pid(pid):
        logger.warning(f"Process PID {pid} is not running. Cannot verify module.")
        return False

    target = os.path.basename(dll_name_or_path).lower()
    start = time.monotonic()
    can_query_modules = False

    def _wait_poll_interval() -> bool:
        if cancel_event is not None:
            if cancel_event.wait(0.2):
                logger.info(
                    f"Module verification for PID {pid} cancelled cooperatively."
                )
                return False
            return True
        time.sleep(0.2)
        return True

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
            if time.monotonic() - start >= timeout:
                break
            if not _wait_poll_interval():
                return False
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
                            if time.monotonic() - start >= timeout:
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
                            if timeout > 0:
                                logger.info(
                                    f"Verified module '{target}' in memory of PID {pid}: {buf.value}"
                                )
                            return True
            except (OSError, IndexError) as e:
                logger.debug(f"Could not inspect modules for PID {pid}: {e}")

        if time.monotonic() - start >= timeout:
            break
        if not _wait_poll_interval():
            return False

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


def _open_verified_target(pid: int, expected_executables: tuple[str, ...]) -> WinHandle:
    """Pin the target process and confirm its executable name.

    Windows cannot reuse the PID while the returned handle is open. The handle
    is empty when Windows denies the query; injection then proceeds unverified.
    """
    target = WinHandle(
        kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid
        )
    )
    if target.handle is None:
        logger.debug("Could not open PID %s to verify its executable.", pid)
        return target
    image_path = query_image_path(target.handle)
    if image_path and os.path.basename(image_path).lower() not in expected_executables:
        target.close()
        logger.error("PID %s no longer belongs to the game: %s", pid, image_path)
        raise InjectionError("process_gone", f"PID {pid} is {image_path}")
    return target


def _raise_if_exited(target: WinHandle, pid: int) -> None:
    """Raise process_gone if the pinned target has ended or is being torn down.

    Windows still lists a dying process and its modules until its memory is
    released, but sets its exit code as soon as the last thread has ended.
    """
    if target.handle is None:
        return
    kernel32.WaitForSingleObject(target.handle, PROCESS_EXIT_CHECK_MS)
    exit_code = wintypes.DWORD()
    if (
        kernel32.GetExitCodeProcess(target.handle, ctypes.byref(exit_code))
        and exit_code.value != STILL_ACTIVE
    ):
        raise InjectionError(
            "process_gone", f"PID {pid} ended with exit code 0x{exit_code.value:08X}"
        )


def inject_dll(
    pid: int,
    dll_path: str,
    *,
    expected_executables: tuple[str, ...] = (),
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
    :param expected_executables: Lower-case executable names the PID must belong to.
    :return: True on success. Known failures raise InjectionError (or
        PermissionError for access-denied) carrying a stable `reason` the UI
        turns into actionable guidance.
    """
    _check_pid = pid_exists_func if pid_exists_func is not None else pid_exists
    _get_machine = (
        get_dll_machine_func if get_dll_machine_func is not None else get_dll_machine
    )
    _do_inject = (
        native_inject_func if native_inject_func is not None else _native_inject
    )
    _do_verify = verify_func if verify_func is not None else is_dll_loaded_in_process

    def _run_verify(timeout_val: float) -> bool | None:
        if _do_verify is is_dll_loaded_in_process:
            return is_dll_loaded_in_process(
                pid,
                dll_path,
                timeout=timeout_val,
                cancel_event=cancel_event,
                pid_exists_func=pid_exists_func,
            )
        if cancel_event is not None:
            try:
                return _do_verify(
                    pid, dll_path, timeout=timeout_val, cancel_event=cancel_event
                )
            except TypeError:
                return _do_verify(pid, dll_path, timeout=timeout_val)
        return _do_verify(pid, dll_path, timeout=timeout_val)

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

    target = (
        _open_verified_target(pid, expected_executables)
        if expected_executables
        else WinHandle(None)
    )
    try:
        logger.info(f"Attempting to inject '{dll_path}' into PID {pid}...")
        try:
            _do_inject(pid, dll_path)
        except PermissionError:
            _raise_if_exited(target, pid)
            raise
        except InjectionError as exc:
            _raise_if_exited(target, pid)
            # GetExitCodeThread truncates 64-bit HMODULEs to 32 bits; if ASLR
            # maps the DLL with zero low-32 bits, confirm via module snapshot
            # before treating STATUS_REMOTE_NULL as a failed library load.
            # A loader thread that timed out may have loaded the DLL as well.
            if (
                exc.reason in ("module_not_found", "verification_failed")
                and _run_verify(0.0) is True
            ):
                logger.info(
                    f"Remote loader reported '{exc}', but '{os.path.basename(dll_path)}' "
                    f"is verified loaded in PID {pid}."
                )
                return True
            raise

        logger.info(
            f"Remote-thread injection completed for PID {pid}. Verifying module in memory..."
        )

        verification = _run_verify(2.5)
        _raise_if_exited(target, pid)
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
    finally:
        target.close()
