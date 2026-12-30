# process.py - Win32 process enumeration, state inspection, and single-instance locking.

import ctypes
import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable
from ctypes import wintypes

from core.change_log import ChangeLog
from core.win32.api import (
    ERROR_ACCESS_DENIED,
    ERROR_ALREADY_EXISTS,
    INVALID_HANDLE_VALUE,
    MB_ICONERROR,
    MB_ICONINFORMATION,
    PROCESS_QUERY_LIMITED_INFORMATION,
    PROCESSENTRY32W,
    STILL_ACTIVE,
    SW_RESTORE,
    SW_SHOW,
    SYNCHRONIZE,
    TH32CS_SNAPPROCESS,
    WAIT_OBJECT_0,
    WAIT_TIMEOUT,
    WNDENUMPROC,
    get_last_win32_error,
    kernel32,
    set_last_win32_error,
    shell32,
    user32,
)
from core.win32.handles import WinHandle

logger = logging.getLogger(__name__)
_scan_log = ChangeLog(logger)

BATTLEYE_EXECUTABLES = ("beservice.exe", "beservice_x64.exe")
MUTEX_NAME = "Local\\YMU_SingleInstance_Mutex"


def is_admin() -> bool:
    """True if the current process runs with Administrator privileges."""
    try:
        set_last_win32_error(0)
        res = shell32.IsUserAnAdmin()
        err = get_last_win32_error()
        if not res and err != 0:
            logger.warning(f"IsUserAnAdmin API call failed with winerror={err}")
        return bool(res)
    except (AttributeError, OSError) as e:
        logger.warning(f"Could not determine admin status: {e}")
        return False


def explorer_path() -> str:
    """Return the absolute path of the Windows shell executable.

    Resolved through the Win32 API because a bare "explorer" is searched in the
    program and working directories first, and %SystemRoot% can be overridden.
    """
    buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
    length = kernel32.GetSystemWindowsDirectoryW(buf, len(buf))
    if not length or length >= len(buf):
        raise OSError("GetSystemWindowsDirectoryW failed")
    return os.path.join(buf.value, "explorer.exe")


def open_via_shell(target: str) -> None:
    """Open a file or URI through the signed-in user's desktop shell.

    An elevated YMU would otherwise pass its administrator token on to the
    started program. Explorer hands the request to the running, unelevated shell.
    """
    if '"' in target:
        raise ValueError("Shell target must not contain quotes")
    explorer = explorer_path()
    subprocess.Popen(f'"{explorer}" "{target}"', executable=explorer)


def reveal_in_explorer(path: str) -> None:
    """Open the containing folder of a file with the file selected."""
    explorer = explorer_path()
    subprocess.Popen([explorer, "/select,", path], executable=explorer)


def _iter_processes() -> list[tuple[int, str]]:
    """Return (pid, exe_name) for all active processes via Toolhelp32 snapshot.

    Eagerly materializes the process list and closes the snapshot handle immediately
    using WinHandle RAII, preventing handle leaks when callers break or return early.
    """
    h_snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not h_snap or h_snap in (-1, INVALID_HANDLE_VALUE):
        raise OSError("CreateToolhelp32Snapshot failed")
    processes: list[tuple[int, str]] = []
    with WinHandle(h_snap):
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(h_snap, ctypes.byref(pe)):
            raise OSError(f"Process32FirstW failed ({get_last_win32_error()})")
        while True:
            processes.append((pe.th32ProcessID, pe.szExeFile))
            if not kernel32.Process32NextW(h_snap, ctypes.byref(pe)):
                break
    return processes


def query_image_path(h_proc: int) -> str | None:
    """Return the full executable image path behind an open process handle."""
    buf = ctypes.create_unicode_buffer(1024)
    size = wintypes.DWORD(len(buf))
    if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
        return buf.value
    return None


def _get_process_image_path(pid: int) -> str | None:
    """Return the full executable image path for a PID using QueryFullProcessImageNameW."""
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h_proc:
        return None
    with WinHandle(h_proc):
        return query_image_path(h_proc)


def pid_exists(pid: int) -> bool:
    """Checks whether a process with the given PID is currently running."""
    if pid <= 0:
        return False

    h_proc = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid
    )
    if not h_proc:
        # ERROR_ACCESS_DENIED (5) indicates the process exists but is protected
        return get_last_win32_error() == ERROR_ACCESS_DENIED
    with WinHandle(h_proc):
        res = kernel32.WaitForSingleObject(h_proc, 0)
        if res == WAIT_TIMEOUT:
            return True
        if res == WAIT_OBJECT_0:
            return False
        exit_code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(h_proc, ctypes.byref(exit_code)):
            return exit_code.value == STILL_ACTIVE
        logger.debug(
            "pid_exists(%s): WaitForSingleObject=%s and GetExitCodeProcess failed (winerror=%s); assuming dead.",
            pid,
            res,
            get_last_win32_error(),
        )
        return False


def is_process_running(pid: int) -> bool:
    """Checks if a process with the given PID is still running."""
    return pid_exists(pid)


def find_gta_pid(
    target_executables: tuple[str, ...],
    *,
    raise_on_error: bool = False,
    iter_func: Callable[[], list[tuple[int, str]]] | None = None,
) -> int | None:
    """Scans for a GTA5 process matching one of the given executable names and
    returns its PID.

    Matching is strictly by executable name (gta5.exe / gta5_enhanced.exe).
    :param raise_on_error: Re-raise enumeration failures instead of treating
        them as "no matching process", so callers can distinguish the two.
    :param iter_func: Optional override for process enumeration (useful for testing).
    :return: The process ID (PID) if found, otherwise None.
    """
    targets = tuple(t.lower() for t in target_executables)
    fn = iter_func if iter_func is not None else _iter_processes
    try:
        for pid, name in fn():
            if name and name.lower() in targets:
                _scan_log.log(
                    logging.INFO,
                    targets,
                    f"Found process by name: '{name}' with PID: {pid}",
                )
                return pid
    except Exception:
        logger.exception(
            "An unexpected error occurred while searching for the game process"
        )
        if raise_on_error:
            raise

    _scan_log.log(logging.DEBUG, targets, f"No process matching {targets} found.")
    return None


def is_battleye_running(
    iter_func: Callable[[], list[tuple[int, str]]] | None = None,
) -> bool:
    """True if a BattlEye service process is currently running.

    Fails open (returns False) on any scan error so a flaky check can never
    block an otherwise valid injection.
    """
    fn = iter_func if iter_func is not None else _iter_processes
    try:
        for _pid, name in fn():
            if name and name.lower() in BATTLEYE_EXECUTABLES:
                logger.info(f"BattlEye process detected: {name}")
                return True
    except OSError as e:
        logger.debug(f"BattlEye check failed, assuming not running: {e}")
    return False


def _is_ymu_qt_window(hwnd: int) -> bool:
    """Verify a window handle belongs to a Qt top-level window of another process."""
    if not hwnd:
        return False
    class_buf = ctypes.create_unicode_buffer(64)
    class_len = user32.GetClassNameW(hwnd, class_buf, len(class_buf))
    if not class_len or not class_buf.value.startswith("Qt"):
        return False
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value != os.getpid()


def _find_existing_instance_window(window_title: str) -> int:
    """Locate an existing YMU Qt window by title without matching unrelated apps."""
    hwnd = user32.FindWindowW(None, window_title)
    if not hwnd:
        return 0
    if _is_ymu_qt_window(hwnd):
        return int(hwnd)

    matched_hwnd = 0

    @WNDENUMPROC
    def _enum_cb(candidate: int, _lparam: int) -> bool:
        nonlocal matched_hwnd
        if not _is_ymu_qt_window(candidate):
            return True
        text_len = user32.GetWindowTextLengthW(candidate)
        if text_len <= 0:
            return True
        text_buf = ctypes.create_unicode_buffer(text_len + 1)
        if (
            user32.GetWindowTextW(candidate, text_buf, len(text_buf))
            and text_buf.value == window_title
        ):
            matched_hwnd = candidate
            return False
        return True

    user32.EnumWindows(_enum_cb, 0)
    return matched_hwnd


def _try_create_mutex() -> tuple[int | None, bool]:
    """Return (handle, False) as the only instance, otherwise (None, protected).

    `protected` is True if the lock belongs to an elevated YMU: its mutex exists,
    but a normal process may not open it.
    """
    set_last_win32_error(0)
    h_mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    err = get_last_win32_error()
    if not h_mutex or h_mutex in (-1, INVALID_HANDLE_VALUE):
        if err == ERROR_ACCESS_DENIED:
            return None, True
        raise OSError(f"CreateMutexW failed (winerror={err})")
    if err == ERROR_ALREADY_EXISTS:
        WinHandle(h_mutex).close()
        return None, False
    return h_mutex, False


def _runs_other_executable(hwnd: int) -> bool:
    """True if the window belongs to another version of YMU.

    Every release build runs from the runtime folder of its version, wherever the
    downloaded YMU.exe lies.
    """
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    theirs = _get_process_image_path(pid.value)
    ours = _get_process_image_path(os.getpid())
    if not theirs or not ours:
        return False
    return os.path.normcase(theirs) != os.path.normcase(ours)


def _switch_to_running_instance(hwnd: int, protected: bool) -> None:
    """Bring the running YMU to the front, with a message where that is not enough."""
    message = None
    if _runs_other_executable(hwnd):
        message = (
            "Another copy of YMU is still open.\nClose it, then start this one again."
        )
    elif protected:
        message = "Another instance of YMU is already running."
    if message:
        user32.MessageBoxW(0, message, "YMU Already Running", MB_ICONINFORMATION)
    user32.ShowWindow(hwnd, SW_RESTORE if user32.IsIconic(hwnd) else SW_SHOW)
    user32.SetForegroundWindow(hwnd)


def acquire_single_instance_mutex(window_title: str) -> int | None:
    """Ensures only a single instance of YMU runs using a Win32 Mutex.

    If another instance is active, raises existing window to foreground and exits.
    If that instance is still closing or starting, waits for it for up to 10 s.
    If restarting, synchronously waits for the previous process to exit first.
    Returns the raw mutex handle (or None on non-Windows) to keep the lock held.
    """
    if sys.platform != "win32":
        return None

    is_restart = "--wait-for-pid" in sys.argv
    if is_restart:
        try:
            pid_idx = sys.argv.index("--wait-for-pid") + 1
            if pid_idx < len(sys.argv):
                old_pid = int(sys.argv[pid_idx])
                if old_pid > 0:
                    h_proc = kernel32.OpenProcess(SYNCHRONIZE, False, old_pid)
                    if h_proc:
                        with WinHandle(h_proc):
                            wait_res = kernel32.WaitForSingleObject(h_proc, 10000)
                            if wait_res == WAIT_TIMEOUT:
                                logger.warning(
                                    "Timed out waiting for previous PID %s to exit.",
                                    old_pid,
                                )
                    else:
                        time.sleep(0.05)
        except (ValueError, OSError, AttributeError) as e:
            logger.debug(f"Error waiting for old PID: {e}")

    try:
        # Without a visible window, the other YMU is still closing or starting.
        # Keep trying until it releases the lock or shows its window.
        for _ in range(200 if is_restart else 100):
            h_mutex, protected = _try_create_mutex()
            if h_mutex:
                return h_mutex
            hwnd = _find_existing_instance_window(window_title)
            if hwnd and user32.IsWindowVisible(hwnd):
                _switch_to_running_instance(hwnd, protected)
                sys.exit(0)
            time.sleep(0.1)

        if is_restart:
            user32.MessageBoxW(
                0,
                "Previous YMU instance could not be replaced within the timeout.\n"
                "Please verify in Task Manager that no other YMU processes are running.",
                "YMU Restart Error",
                MB_ICONERROR,
            )
            sys.exit(1)
        user32.MessageBoxW(
            0,
            "Another instance of YMU is already running.",
            "YMU Already Running",
            MB_ICONINFORMATION,
        )
        sys.exit(0)
    except Exception as e:
        logger.error(f"Error during instance check: {e}")
        try:
            user32.MessageBoxW(
                0,
                f"Failed to initialize application lock:\n{e}",
                "YMU Initialization Error",
                MB_ICONERROR,
            )
        except Exception:
            pass
        sys.exit(1)
